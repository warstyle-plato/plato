"""Only a rule reaching the chart header can split its calendar columns."""
import copy
import json

import pytest

import developaid_contract_documents as documents
import developaid_contract_gpr as gpr
from tests.test_contract_chart_with_dated_columns import pdf, minimal_pdf
from tests.test_contract_chart_with_month_intervals import pdf as month_pdf
from tests.test_contract_documents_are_read_from_their_tables import _text, pymupdf


def with_footer(raw, positions, *, dates=False):
    doc = pymupdf.open(stream=raw, filetype='pdf')
    for page in doc:
        for x in positions:
            page.draw_line((x, 500), (x, 570), color=(0, 0, 1), width=.5)
        if dates:
            _text(page, 400, 530, '01.01.2038 31.12.2038')
    return doc.tobytes()


def same_chart(actual, expected):
    # A changed PDF must carry its own fingerprint in personnel evidence.
    # This is provenance, not a change to the parsed rows or dates.
    actual, expected = copy.deepcopy(actual), copy.deepcopy(expected)
    for chart in (actual, expected):
        for item in (chart or {}).get('personnel_annotations') or []:
            assert len(item['source'].pop('sha256')) == 64
    assert actual == expected


@pytest.mark.parametrize('fixture', [pdf, minimal_pdf, month_pdf])
@pytest.mark.parametrize('positions', [
    (401.5,), (419, 443, 501.5),  # Calendar columns.
    (45, 205, 325, 360),  # Number/name/unit/quantity columns.
    (10, 585),  # Outside the table.
])
def test_bottom_only_frames_do_not_change_rows_dates_or_gaps(fixture, positions):
    raw = fixture()
    expected = documents.read(raw)['schedule']
    actual = documents.read(with_footer(raw, positions))['schedule']
    same_chart(actual, expected)


@pytest.mark.parametrize('fixture', [pdf, minimal_pdf, month_pdf])
def test_many_footer_boundaries_and_printed_dates_cannot_change_calendar(fixture):
    # Sweep through metadata and the calendar, including close neighbouring
    # rules. None of these lines reaches the real header.
    positions = tuple(40+i*7.37 for i in range(70))
    expected = documents.read(fixture())['schedule']
    actual = documents.read(with_footer(fixture(), positions, dates=True))['schedule']
    same_chart(actual, expected)


@pytest.mark.parametrize('fixture', [pdf, minimal_pdf])
@pytest.mark.parametrize('marks', [
    ('10.05.26', '', '30.05.26', '10.06.26'),
    ('10.05.26', '31.02.26', '30.05.26', '10.06.26'),
    ('10.05.26', '30.05.26', '20.05.26', '10.06.26'),
])
def test_footer_dates_do_not_repair_missing_invalid_or_reversed_header(fixture, marks):
    expected = documents.read(fixture(marks))['schedule']
    actual = documents.read(with_footer(fixture(marks), (401.5, 443, 501.5), dates=True))['schedule']
    same_chart(actual, expected)
    assert all(line['start'] is None and line['finish'] is None for line in actual['lines'])


def test_reader18_zero_dated_cache_refresh_keeps_the_exact_source_and_active_state(monkeypatch, tmp_path):
    import developaid_contract_files as files
    import developaid_monitor as monitor

    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    row = {'id': 'c'*64, 'contract': '8-ТСТ', 'contract_date': '2026-05-01'}
    raw = with_footer(pdf(), (401.5,))
    stored = files.store('Учебный', row, 'Учебный график.pdf', raw)
    folder = files._directory('Учебный', row['id'])
    path = folder/(stored['sha256']+'.json')
    old = files._stored(path)
    old['reader'] = 18
    old['schedule'] = copy.deepcopy(old['schedule'])
    old['schedule'].pop('reader_version', None)
    for line in old['schedule']['lines']:
        line.update(start=None, finish=None, bar=None)
        line.pop('segments', None)
    old['schedule']['warnings'].append('Сроки полос не прочитаны.')
    path.write_text(json.dumps(old, ensure_ascii=False))
    assert files._requires_refresh(old) and documents.READER_VERSION == 18
    old_links = files._choices(folder)
    old_events = gpr.events(folder)
    with monkeypatch.context() as scoped:
        scoped.setattr(files, '_current', lambda folder, sha: files._stored(folder/(sha+'.json')))
        baseline = files.listing('Учебный', row['id'], '2026-05-21')
    calls = []
    native = documents.read
    def observed(data, **kwargs):
        assert kwargs == {'native_only': True}
        calls.append(data)
        return native(data, **kwargs)
    monkeypatch.setattr(documents, 'read', observed)
    result = files.listing('Учебный', row['id'], '2026-05-21')
    fresh, = result['documents']
    assert fresh['reader'] == documents.READER_VERSION
    assert gpr._read_bytes(fresh['schedule']) == gpr._read_bytes(baseline['documents'][0]['schedule'])
    observation = fresh[gpr.READ_OBSERVATION]
    candidate = observation['candidate']['schedule']
    assert candidate['reader_version'] == documents.GPR_READER_VERSION
    assert [(line['start'], line['finish']) for line in candidate['lines']] == [
        ('2026-05-10', '2026-06-10'), ('2026-05-20', '2026-06-10')]
    assert observation['state'] == 'pending_source_review'
    assert observation['financial_adoption'] is False and observation['excluded_from_active_calculation'] is True
    assert observation['active_schedule_sha256'] == gpr._read_hash(gpr.retained_schedule(old))
    assert fresh['sha256'] == old['sha256'] and (folder/(fresh['sha256']+'.pdf')).read_bytes() == raw
    assert fresh.get('gpr_pending') == old.get('gpr_pending')
    assert fresh['signature_evidence'] == old['signature_evidence']
    assert fresh['contract'] == old['contract']
    assert files._choices(folder) == old_links
    assert gpr.events(folder) == old_events
    for key in ('plan', 'fact', 'control', 'comparison', 'price', 'terms'):
        assert gpr._read_bytes(result.get(key)) == gpr._read_bytes(baseline.get(key))
    for key in ('source', 'schedule', 'signature_evidence', 'pending', 'activation_candidate_set'):
        assert gpr._read_bytes(result['gpr'].get(key)) == gpr._read_bytes(baseline['gpr'].get(key))
    persisted = files._stored(path)
    assert gpr._read_bytes({k:v for k,v in persisted.items() if k != gpr.READ_OBSERVATION}) == gpr._read_bytes(old)
    assert gpr.read_observation_current(persisted) and files._requires_refresh(persisted) is False
    files.listing('Учебный', row['id'], '2026-05-21')
    assert calls == [raw]


@pytest.mark.parametrize('fixture,bottom', [(pdf,135), (minimal_pdf,120), (month_pdf,100)])
def test_real_header_boundary_without_a_label_remains_unknown(fixture, bottom):
    doc=pymupdf.open(stream=fixture(),filetype='pdf')
    doc[0].draw_line((401.5,bottom-5),(401.5,570),color=(0,0,1),width=.5)
    schedule=documents.read(doc.tobytes())['schedule']
    assert schedule and schedule['lines']
    assert all(line['start'] is None and line['finish'] is None for line in schedule['lines'])
    assert any('Сроки полос не прочитаны' in warning for warning in schedule['warnings'])


from tests.test_contract_logical_ownership import pair, PROJECT, CUT  # noqa:E402,F401


@pytest.mark.parametrize('origin',[17,18])
def test_schedule_only_refresh_preserves_native_price_approval_and_existing_witness(pair, monkeypatch, origin):
    import developaid_contract_files as files
    import developaid_contract_identity as identity
    import developaid_contract_identity_store as journal
    import developaid_contract_price_provenance as provenance
    import developaid_monitor_contracts as contracts
    from tests.test_contract_source_correction import confirm
    from tests.test_contract_price_follows_its_agreements import _pdf

    price=pymupdf.open(stream=_pdf('Договор подряда № SOURCE-B от 01.01.2026',
        '3.1. Цена Договора составляет 2 000 рублей с НДС.'),filetype='pdf')
    chart=pymupdf.open(stream=pdf(contract_number='SOURCE-B',contract_date='01.01.2026'),filetype='pdf')
    price.insert_pdf(chart)
    raw=price.tobytes()
    monkeypatch.setattr(documents,'READER_VERSION',origin)
    row=next(row for row in pair['before']['rows'] if row['id']==pair['new'])
    sha=files.store(PROJECT,row,'synthetic-price-and-chart.pdf',raw)['sha256']
    confirm(pair)
    monkeypatch.setattr(documents,'READER_VERSION',18)
    first,=contracts.build(PROJECT,CUT,include_history=False)['rows']
    assert first['source_correction']['fresh'] and first['amount']==2000
    folder=pair['root']/'contract_documents'/pair['new']
    path=folder/(sha+'.json')
    old=files._stored(path)
    if origin==17:
        assert old[provenance.FIELD]['from_reader']==17 and old[provenance.FIELD]['to_reader']==18
    else:
        assert provenance.FIELD not in old
    # Replay only the old derived geometry. The immutable approval, PDF and
    # complete price component remain genuine native fixture evidence.
    old['schedule'].pop('reader_version')
    for line in old['schedule']['lines']:
        line.update(start=None,finish=None,bar=None)
        line.pop('segments',None)
    files._json(path,old)
    before=copy.deepcopy(journal.load(PROJECT))
    evidence=identity.document_evidence(old,sha)
    calls=[]
    native=documents.read
    def observed(data, **kwargs):
        assert kwargs == {'native_only': True}
        calls.append(data)
        return native(data, **kwargs)
    monkeypatch.setattr(documents,'read',observed)
    for _ in range(2):
        current,=contracts.build(PROJECT,CUT,include_history=False)['rows']
        assert current['source_correction']['fresh'] and current['amount']==2000
    fresh=files._stored(path)
    assert len(calls)==1 and calls[0]==raw
    assert identity.document_evidence(fresh,sha)==evidence
    assert gpr._read_bytes({k:v for k,v in fresh.items()if k!=gpr.READ_OBSERVATION})==gpr._read_bytes(old)
    assert gpr._read_bytes(fresh['schedule'])==gpr._read_bytes(old['schedule'])
    observation=fresh[gpr.READ_OBSERVATION]
    assert observation['state']=='pending_source_review'and observation['financial_adoption']is False
    assert observation['excluded_from_active_calculation']is True and gpr.read_observation_current(fresh)
    assert observation['active_schedule_sha256']==gpr._read_hash(gpr.retained_schedule(old))
    assert observation['candidate']['schedule']['reader_version']==documents.GPR_READER_VERSION
    assert all(line['start']and line['finish']for line in observation['candidate']['schedule']['lines'])
    assert files._requires_refresh(fresh)is False
    assert journal.load(PROJECT)==before
