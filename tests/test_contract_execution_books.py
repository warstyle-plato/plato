"""One explicit native book, preserved source audit, and dated history."""
import copy
import datetime as dt
import io
import threading
from concurrent.futures import ThreadPoolExecutor

import openpyxl
import pytest

import developaid_contract_execution_books as books
import developaid_contract_fact as fact
import developaid_contract_identity_store as store
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from test_ks6_construction_lifetime import workbook as lifetime_book
from test_monitor_cumulative_ledgers import book as annual_book, archive
from test_contract_logical_ownership import pair, PROJECT as SOURCE_PROJECT, CUT as SOURCE_CUT

PROJECT = 'Source-specific execution fixture'
CUT = '2026-02-01'


def annual(number='А-1', *, name='Годовая строка', position='2.2'):
    w = openpyxl.load_workbook(io.BytesIO(annual_book()))
    s = w.active
    s['B3'] = number
    s['B4'] = dt.date(2025, 1, 1)
    s['B9'] = position
    s['C9'] = name
    out = io.BytesIO()
    w.save(out)
    return out.getvalue()


@pytest.fixture
def mixed(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path)
    monkeypatch.setattr(contracts, '_read_rss', lambda *_: ([], None, []))
    monkeypatch.setattr(books, '_today', lambda: CUT)
    monkeypatch.setattr(store, '_now', lambda: CUT+'T12:00:00+00:00')
    ledgers.store_archive(PROJECT, archive([('annual.xlsx', annual()),
        ('lifetime.xlsx', lifetime_book()), ('unrelated.xlsx', annual('OTHER'))]), CUT)
    original = contracts.build(PROJECT, CUT, include_history=False)
    row = next(r for r in original['rows'] if r['contract'] == 'А-1')
    return {'root': store.project_root(PROJECT), 'id': row['id'], 'original': original}


def prepare(mixed, *, scope='construction_lifetime', token=None, cut=CUT):
    checked = books.inventory(PROJECT, mixed['id'], cut)
    chosen = next(x for x in checked['candidates'] if x['period_scope'] == scope)
    preview = books.preview(PROJECT, mixed['id'], cut, book_token=chosen['token'] if token is None else token)
    args = dict(book_token=preview['preview']['book_token'], expected_revision=preview['revision'],
        expected_head=preview['head'], inventory_sha256=preview['inventory_sha256'],
        preview_sha256=preview['preview_sha256'], note='The exact source and its temporal scope were checked.', actor='a'*64)
    return preview, args


def test_native_mixed_choice_selects_one_book_without_changing_other_contracts(mixed):
    original = mixed['original']
    row = next(r for r in original['rows'] if r['id'] == mixed['id'])
    assert row['completed'] is None
    assert len(row['reported_performance_sources']) == 2
    preview, args = prepare(mixed)
    assert preview['preview']['applies_from'] == CUT
    assert len(preview['candidates']) == 2 and len(preview['content_tokens']) == 2
    assert not (mixed['root']/books.LOG).exists()
    saved = books.confirm(PROJECT, mixed['id'], CUT, **args)
    current = contracts.build(PROJECT, CUT, include_history=False)
    selected = next(r for r in current['rows'] if r['id'] == mixed['id'])
    assert selected['execution_book_choice']['decision_id'] == saved['event_id']
    assert selected['completed'] == 500
    assert len(selected['reported_performance_sources']) == 1
    assert len(selected['physical_items']) == 1
    assert len(selected['sources']) == 2  # Both original books remain inspectable.
    assert len(selected['execution_book_choice']['available_books']) == 2
    for key in ('amount', 'amount_basis', 'deadline', 'document_source_ids'):
        assert selected.get(key) == row.get(key)
    assert next(r for r in current['rows'] if r['contract'] == 'OTHER') == next(
        r for r in original['rows'] if r['contract'] == 'OTHER')
    assert not (mixed['root']/store.LOG).exists()


def test_prior_cut_and_no_choice_keep_conservative_native_history(mixed, monkeypatch):
    before = contracts.build(PROJECT, '2026-01-31', include_history=False)
    _, args = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **args)
    assert contracts.build(PROJECT, '2026-01-31', include_history=False) == before
    monkeypatch.setattr(books, '_today', lambda: '2026-02-02')
    with pytest.raises(books.BookProblem, match='задним числом'):
        prepare(mixed)


@pytest.mark.parametrize('field,value', [('expected_revision', 9), ('expected_head', 'b'*64),
    ('inventory_sha256', 'b'*64), ('preview_sha256', 'b'*64), ('book_token', 'b'*64)])
def test_cas_and_foreign_book_cannot_write(mixed, field, value):
    _, args = prepare(mixed)
    with pytest.raises(books.BookProblem):
        books.confirm(PROJECT, mixed['id'], CUT, **{**args, field: value})
    assert not (mixed['root']/books.LOG).exists()


def test_new_material_with_bad_scope_invalidates_selection_instead_of_disappearing(mixed, monkeypatch):
    _, args = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **args)
    original = contracts._composition
    def changed(*a, **k):
        result = copy.deepcopy(original(*a, **k))
        native = next(x for x in result['primary'] if x.get('period_scope') == 'construction_lifetime')
        extra = copy.deepcopy(native)
        extra.update(file_sha256='f'*64, scope_proof={})
        extra['source']['filename'] = 'unqualified.xlsx'
        result['primary'].append(extra)
        return result
    monkeypatch.setattr(contracts, '_composition', changed)
    inventory = books.inventory(PROJECT, mixed['id'], CUT)
    assert len(inventory['candidates']) == 2
    assert len(inventory['content_tokens']) == 3
    assert len(inventory['unqualified_sources']) == 1
    row = next(r for r in contracts.build(PROJECT, CUT, include_history=False)['rows'] if r['id'] == mixed['id'])
    assert row['execution_book_choice']['state'] == 'stale' and row['completed'] is None
    blocked = fact.acts(row)
    assert blocked['execution_choice_blocked'] is True
    result = fact.build([], None, blocked, CUT, performed={})
    assert result['total'] is None and result['ks_reporting_context'] is None


def test_explicit_clear_is_another_event_and_restores_conservative_default(mixed):
    _, args = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **args)
    original = (mixed['root']/books.LOG).read_bytes()
    preview = books.preview(PROJECT, mixed['id'], CUT, book_token=None)
    clear = {**args, 'book_token': None, 'expected_revision': preview['revision'],
             'expected_head': preview['head'], 'inventory_sha256': preview['inventory_sha256'],
             'preview_sha256': preview['preview_sha256']}
    books.confirm(PROJECT, mixed['id'], CUT, **clear)
    assert (mixed['root']/books.LOG).read_bytes().startswith(original)
    assert books.load(PROJECT)['revision'] == 2
    row = next(r for r in contracts.build(PROJECT, CUT, include_history=False)['rows'] if r['id'] == mixed['id'])
    assert row['completed'] is None and 'execution_book_choice' not in row


def test_identical_book_copy_and_unrelated_new_contract_do_not_invalidate_choice(mixed):
    _, args = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **args)
    # Use the exact retained source bytes; a separately generated XLSX is not
    # guaranteed to be byte-identical merely because it has equal values.
    snapshot = ledgers.list_snapshots(PROJECT)[0]
    import zipfile
    with zipfile.ZipFile(io.BytesIO((ledgers._root(PROJECT)/(snapshot['snapshot_id']+'.zip')).read_bytes())) as z:
        native_bytes = z.read('lifetime.xlsx')
    ledgers.store_archive(PROJECT, archive([('same-source-renamed.xlsx', native_bytes),
        ('new-unrelated.xlsx', annual('NEW-CONTRACT'))]), '2026-02-02')
    row = next(r for r in contracts.build(PROJECT, '2026-02-02', include_history=False)['rows'] if r['id'] == mixed['id'])
    assert row['execution_book_choice']['state'] == 'selected' and row['completed'] == 500
    assert len(row['reported_performance_sources']) == 1


def test_selected_future_straddling_period_remains_unknown(mixed):
    w = openpyxl.load_workbook(io.BytesIO(lifetime_book(periods=(
        'Выполнение №1 (01.12.2025 - 31.12.2025)', 'Выполнение №2 (01.02.2026 - 03.02.2026)'))))
    out = io.BytesIO(); w.save(out)
    # Another real native book is an explicit new material version.
    ledgers.store_archive(PROJECT, archive([('future.xlsx', out.getvalue())]), '2026-02-02')
    checked = books.inventory(PROJECT, mixed['id'], '2026-02-02')
    token = next(x['token'] for x in checked['candidates'] if x['source']['filename'] == 'future.xlsx')
    preview = books.preview(PROJECT, mixed['id'], '2026-02-02', book_token=token)
    books.confirm(PROJECT, mixed['id'], '2026-02-02', book_token=token,
        expected_revision=preview['revision'], expected_head=preview['head'],
        inventory_sha256=preview['inventory_sha256'], preview_sha256=preview['preview_sha256'],
        note='The native future period is kept unknown.', actor='a'*64)
    row = next(r for r in contracts.build(PROJECT, '2026-02-02', include_history=False)['rows'] if r['id'] == mixed['id'])
    assert row['execution_book_choice']['state'] == 'selected'
    assert row['completed'] is None and row['physical_items'][0]['completed_quantity'] is None
    assert row['reported_performance_sources'][0]['completed'] is None


def test_midnight_between_preview_and_commit_cannot_backdate(mixed, monkeypatch):
    _, args = prepare(mixed)
    monkeypatch.setattr(store, '_now', lambda: '2026-02-02T00:00:00+00:00')
    with pytest.raises(books.BookProblem):
        books.confirm(PROJECT, mixed['id'], CUT, **args)
    assert not (mixed['root']/books.LOG).exists()


@pytest.mark.parametrize('change', ['missing', 'changed'])
def test_current_manifest_cannot_replace_hash_verified_original_zip_proof(mixed, change):
    _, args = prepare(mixed)
    snapshot = ledgers.list_snapshots(PROJECT)[0]
    original = ledgers._root(PROJECT)/(snapshot['snapshot_id']+'.zip')
    if change == 'missing':
        original.unlink()
    else:
        original.write_bytes(original.read_bytes()+b'changed')
    with pytest.raises(books.BookProblem, match='архив'):
        books.inventory(PROJECT, mixed['id'], CUT)
    with pytest.raises(books.BookProblem):
        books.confirm(PROJECT, mixed['id'], CUT, **args)
    assert not (mixed['root']/books.LOG).exists()


def test_missing_original_after_choice_withholds_it_without_ks2_fallback(mixed):
    _, args = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **args)
    snapshot = ledgers.list_snapshots(PROJECT)[0]
    (ledgers._root(PROJECT)/(snapshot['snapshot_id']+'.zip')).unlink()
    row = next(r for r in contracts.build(PROJECT, CUT, include_history=False)['rows'] if r['id'] == mixed['id'])
    assert row['execution_book_choice']['state'] == 'stale' and row['completed'] is None
    assert fact.acts(row)['execution_choice_blocked'] is True


def test_footer_conflict_is_not_approved_by_selecting_its_book(mixed):
    ledgers.store_archive(PROJECT, archive([('bad-footer.xlsx', lifetime_book(footer_difference=25))]), '2026-02-02')
    inv = books.inventory(PROJECT, mixed['id'], '2026-02-02')
    token = next(x['token'] for x in inv['candidates'] if x['source']['filename'] == 'bad-footer.xlsx')
    with pytest.raises(books.BookProblem, match='Общий итог'):
        books.preview(PROJECT, mixed['id'], '2026-02-02', book_token=token)
    assert not (mixed['root']/books.LOG).exists()


def test_book_choice_is_separate_from_stale_price_and_later_explicit_same_family_review(pair, monkeypatch):
    import developaid_contract_correction as correction
    from test_contract_source_review_native import legacy_price
    from test_contract_source_correction import selection
    monkeypatch.setattr(books, '_today', lambda: SOURCE_CUT)
    monkeypatch.setattr(store, '_now', lambda: SOURCE_CUT+'T12:00:00+00:00')
    legacy_price(pair, monkeypatch)
    original_identity = (pair['root']/store.LOG).read_bytes()
    before, = contracts.build(SOURCE_PROJECT, SOURCE_CUT, include_history=False)['rows']
    assert before['source_correction']['role_freshness']['price'] is False
    w = openpyxl.load_workbook(io.BytesIO(lifetime_book(periods=(
        'Выполнение №1 (01.01.2026 - 31.01.2026)', 'Выполнение №2 (01.02.2026 - 28.02.2026)'))))
    s = w.active
    for cell, value in {'C1':'ООО «Учебный заказчик»','C2':'ООО «Учебный исполнитель»',
                        'B3':'SOURCE-A','B4':dt.date(2026,1,1)}.items():
        s[cell] = value
    out = io.BytesIO(); w.save(out)
    ledgers.store_archive(SOURCE_PROJECT, archive([('lifetime.xlsx', out.getvalue())]), SOURCE_CUT)
    inv = books.inventory(SOURCE_PROJECT, before['id'], SOURCE_CUT)
    token = next(x['token'] for x in inv['candidates'] if x['period_scope'] == 'construction_lifetime')
    p = books.preview(SOURCE_PROJECT, before['id'], SOURCE_CUT, book_token=token)
    receipt = books.confirm(SOURCE_PROJECT, before['id'], SOURCE_CUT, book_token=token,
        expected_revision=p['revision'], expected_head=p['head'], inventory_sha256=p['inventory_sha256'],
        preview_sha256=p['preview_sha256'], note='Only execution source was checked.', actor='a'*64)
    row, = contracts.build(SOURCE_PROJECT, SOURCE_CUT, include_history=False)['rows']
    assert row['completed'] == 500 and row['amount'] == before['amount'] == 2000
    assert row['source_correction']['role_freshness'] == {'execution':True,'price':False}
    assert row['deadline'] == before['deadline']
    assert (pair['root']/store.LOG).read_bytes() == original_identity
    assert row['execution_book_choice']['decision_id'] == receipt['event_id']
    # A *separate* explicit whole-source review may confirm the current price.
    checked, choices = selection(pair)
    supersedes = store.load(SOURCE_PROJECT)['active'][0]['event_id']
    review = correction.preview(SOURCE_PROJECT, checked['raw_ids'], SOURCE_CUT,
        **choices, supersedes_decision_id=supersedes)
    correction.confirm(SOURCE_PROJECT, checked['raw_ids'], SOURCE_CUT, **choices,
        supersedes_decision_id=supersedes, expected_revision=review['revision'],
        expected_decision_head=review['decision_head'], inventory_sha256=review['inventory_sha256'],
        preview_sha256=review['preview_sha256'], source_tokens=[x['source_token'] for x in review['source_versions']],
        note='Current price and sources explicitly checked in a separate review.', actor='a'*64)
    reviewed, = contracts.build(SOURCE_PROJECT, SOURCE_CUT, include_history=False)['rows']
    assert reviewed['execution_book_choice']['state'] == 'selected'
    assert reviewed['execution_book_choice']['decision_id'] == receipt['event_id']
    assert reviewed['completed'] == 500


def test_two_simultaneous_native_choices_have_only_one_winner(mixed):
    _, first = prepare(mixed)
    _, second = prepare(mixed, scope='annual')
    barrier = threading.Barrier(2)
    def save(arguments):
        barrier.wait(timeout=10)
        try:
            return books.confirm(PROJECT, mixed['id'], CUT, **arguments)['revision']
        except books.BookProblem as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(save, [first, second]))
    assert sorted(results) == [1, 409]
    assert books.load(PROJECT)['revision'] == 1


def test_failed_first_atomic_replace_leaves_no_partial_book_journal(mixed, monkeypatch):
    _, arguments = prepare(mixed)
    original = store.os.replace
    def fail(source, target, **kwargs):
        if target == books.LOG:
            raise OSError('synthetic atomic replacement failure')
        return original(source, target, **kwargs)
    monkeypatch.setattr(store.os, 'replace', fail)
    with pytest.raises(books.BookProblem) as failure:
        books.confirm(PROJECT, mixed['id'], CUT, **arguments)
    assert failure.value.status == 503
    assert not (mixed['root']/books.LOG).exists()
    assert not list(mixed['root'].glob('.'+books.LOG+'.*.tmp'))
