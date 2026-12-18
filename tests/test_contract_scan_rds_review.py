"""Generated JSON/pure source constructors and in-memory writers only."""
import ast
import copy
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import Workbook, load_workbook

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_rds_candidates as pending
import developaid_contract_scan_rds_review as review
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_comparison_export as rds
import developaid_contract_gpr_export as gpr
import developaid_contract_scan_quote_export as source_export
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_words
from tests.contract_rds_fixtures import native_card, PROJECT, CUT, CONTRACT

ROOT = Path(__file__).resolve().parents[1]


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode()


def owned_record():
    words, geometry = owned(guide=None)
    words['provenance']['source_sha256'] = 'f'*64
    reseal_words(words)
    geometry['page']['source_sha256'] = 'f'*64
    marker = {'reader_version': cache.VERSION, 'financial_adoption': False,
              'header_approval': False, 'source_sha256': 'f'*64, 'total_pages': 1}
    return {'sha256': 'f'*64, 'pages': 1, 'scan': {}, 'title': 'OWNED scan',
            'filename': 'OWNED.pdf', **cache.component(marker,
                cache.pack([(words, candidate.construct(words, geometry))]))}


def card():
    result = native_card()
    result['documents'].append(owned_record())
    result['gpr'] = {'project': PROJECT, 'contract_id': CONTRACT, 'guard': 'c'*64,
        'source': {'sha256': 'b'*64, 'edition': 1}, 'schedule': result['documents'][1]['schedule'], 'overlays': {}}
    result[review.KEY] = review.prepare(result['documents'])
    bind(result)
    return result


def bind(result):
    result['comparison_export'] = rds.bind_snapshot(PROJECT, CUT, CONTRACT, result, {})
    result['gpr_export'] = gpr.bind_snapshot(PROJECT, CUT, CONTRACT, result, {})
    result['source_review_export'] = source_export.bindings(PROJECT, CUT, CONTRACT, result, {})


def all_meta(result):
    return [result['comparison_export'], result['gpr_export'],
            *result['source_review_export'].values()]


def assert_catalogue(book, result):
    sheet = book['Скан — каталог РДС']
    chunks = [row[2] for row in list(sheet.values)[2:]]
    actual = json.loads(''.join(chunks))
    assert canonical(actual) == canonical({'proposal': result[review.KEY]['sources'][0],
        'record': review._source(result['documents'][2])})
    assert all(cell.data_type == 's' for title in ('Скан — предложения РДС', 'Скан — каталог РДС')
               for row in book[title] for cell in row if cell.value is not None)
    assert all(len(str(cell.value)) <= 32767 for row in sheet for cell in row if cell.value is not None)
    component = result[review.KEY]['sources'][0]['component']
    rows = list(book['Скан — предложения РДС'].values)[2:]
    assert len(rows) == sum(len(component[key]) for key in ('positions', 'source_bands'))
    expected_rows = component['positions']+component['source_bands']
    assert [row[3] for row in rows] == [row['row_type'] for row in expected_rows]
    literal_fields = [json.loads(value) for row in rows for value in row[6:]]
    assert any(field['value'] == '=1+1' for field in literal_fields)
    assert any(field['value'] is None and field['state'] == 'unknown' for field in literal_fields)
    assert all(field['catalogue_ref'] is not None for field in literal_fields)


def test_complete_catalogue_is_shared_and_all_four_commitments_bind_it():
    result = card(); before = copy.deepcopy(result)
    assert result[review.KEY]['sources'][0]['source_document_index'] == 2
    expected = review.binding(result)
    for meta in all_meta(result):
        assert meta[review.KEY] == expected
        assert 'body_cache' not in canonical(meta[review.KEY]).decode()
        assert len(canonical(meta[review.KEY])) < 160
    assert result == before
    # Native source corruption cannot be hidden behind the old component stamp.
    changed = copy.deepcopy(result)
    changed['documents'][2]['scan_body']['body_cache']['nodes'][0] = ['OWNED corruption']
    with pytest.raises(pending.CandidateProblem): review.binding(changed)


@pytest.mark.parametrize('change', ['literal', 'catalogue', 'missing', 'source_index', 'adoption'])
def test_components_are_validated_before_digest_not_silently_upgraded(change):
    result = card(); value = result[review.KEY]; item = value['sources'][0]
    if change == 'literal':
        component = item['component']; group = 'positions' if component['positions'] else 'source_bands'
        component[group][0]['fields']['name'][1] = 'OWNED changed'
    elif change == 'catalogue': item['component']['source_catalogue']['authorities'][0]['frame_sha256'] = '0'*64
    elif change == 'missing': result.pop(review.KEY)
    elif change == 'source_index': item['source_document_index'] = 0
    else: value['financial_adoption'] = True
    for binder in (rds.bind_snapshot, gpr.bind_snapshot):
        with pytest.raises(rds.ExportProblem): binder(PROJECT, CUT, CONTRACT, result, {})
    refused = source_export.bind_snapshot(PROJECT, CUT, CONTRACT, result, {}, 'rds')
    assert refused['available'] is False and refused['reason'] == 'scan_rds_pending_validation_unavailable'


def test_source_correction_changes_every_revision_without_changing_component_or_finance():
    result = card(); before = copy.deepcopy(result); revisions = [meta['revision'] for meta in all_meta(result)]
    result['source_correction'] = {'input_guard': {'OWNED': 'new'}, 'read_guard': 'OWNED-new'}
    bind(result)
    assert all(meta['revision'] != previous for meta, previous in zip(all_meta(result), revisions))
    assert all(meta[review.KEY] == review.binding(before) for meta in all_meta(result))
    for key in ('documents', 'rds_comparison', 'plan', 'fact', 'gpr'):
        assert result[key] == before[key]


def test_financial_rds_keeps_full_ordered_tokens_and_review_requires_empty_selection():
    result = card(); meta = result['comparison_export']; tokens = meta['row_tokens']
    for selected in ([], tokens[:1], list(reversed(tokens)), tokens+tokens[:1]):
        with pytest.raises(rds.ExportProblem):
            rds.select_snapshot(result, PROJECT, CUT, CONTRACT, meta['revision'], selected)
    selected, comparison, rows = rds.select_snapshot(result, PROJECT, CUT, CONTRACT, meta['revision'], tokens)
    assert rows == result['rds_comparison']['rows'] and comparison == result['rds_comparison']
    assert review._resolved(selected) == review.visible(result)
    meta = result['source_review_export']['rds']
    with pytest.raises(rds.ExportProblem):
        rds.select_snapshot(result, PROJECT, CUT, CONTRACT, meta['revision'], tokens)
    selected, _, rows = rds.select_snapshot(result, PROJECT, CUT, CONTRACT, meta['revision'], [])
    assert selected['financial_available'] is False and rows == []
    assert list(__import__('inspect').signature(gpr.select_snapshot).parameters) == [
        'cached', 'project', 'cut', 'contract_id', 'revision']


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_both_source_review_books_use_common_literal_complete_appendix(variant):
    result = card(); meta = result['source_review_export'][variant]
    assert meta['available'] and meta['financial_available'] is False
    selected = source_export.select_snapshot(result, PROJECT, CUT, CONTRACT, meta['revision'], variant, rds.ExportProblem)
    raw = (rds.workbook(selected, result['rds_comparison'], []) if variant == 'rds'
           else gpr.workbook(selected, result))
    assert len(raw) <= rds.MAX_XLSX_BYTES
    assert_catalogue(load_workbook(io.BytesIO(raw)), result)


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_financial_books_inherit_same_appendix_without_changing_active_rows(variant):
    result = card(); before = copy.deepcopy(result)
    if variant == 'rds':
        meta = result['comparison_export']
        selected, comparison, rows = rds.select_snapshot(result, PROJECT, CUT, CONTRACT,
            meta['revision'], meta['row_tokens'])
        raw = rds.workbook(selected, comparison, rows)
    else:
        # Pure formatter context only: actual auth/source/workforce/ticket admission
        # is intentionally not executed or claimed by this generated OWN test.
        selected = review.resolve(result['gpr_export'], result)
        raw = gpr.workbook(selected, result)
    book = load_workbook(io.BytesIO(raw))
    assert len(raw) <= rds.MAX_XLSX_BYTES
    assert book.sheetnames.count('Скан — предложения РДС') == 1
    assert_catalogue(book, result)
    assert result == before


def test_writer_refuses_unresolved_or_changed_catalogue_and_never_truncates(monkeypatch):
    result = card(); meta = result['comparison_export']
    with pytest.raises(rds.ExportProblem, match='unresolved'):
        review.append_sheet(Workbook(), meta, text=rds._text, problem=rds.ExportProblem)
    resolved = review.resolve(meta, result)
    resolved['_scan_rds_pending_context']['records'][0]['pages'] = 2
    with pytest.raises(rds.ExportProblem, match='unresolved'):
        review.append_sheet(Workbook(), resolved, text=rds._text, problem=rds.ExportProblem)
    fresh = review.resolve(meta, result)
    monkeypatch.setattr(review.quotes, 'MAX_TEXT', 50)
    with pytest.raises(rds.ExportProblem, match='объём'):
        review.append_sheet(Workbook(), fresh, text=rds._text, problem=rds.ExportProblem)


def test_unavailable_source_is_typed_retained_and_never_an_active_row():
    record = owned_record(); record['scan_body']['body_cache']['nodes'][0] = ['OWNED corrupt']
    before = copy.deepcopy(record)
    value = review.prepare([record])
    assert value['state'] == 'unavailable' and value['sources'][0]['component'] is None
    assert value['sources'][0]['unavailable_reason']
    assert review.visible({'documents': [record], review.KEY: value})['records'][0] == review._source(record)
    assert record == before and all(value[key] is False for key in pending.FLAGS)


def test_final_source_correction_rebinds_review_and_gpr_even_without_financial_meta():
    result = card(); result['comparison_export'] = {}
    result['source_correction'] = {'read_guard': 'OWNED-old', 'input_guard': {}}
    bind(result); result['comparison_export'] = {}
    old = result['gpr_export']['revision'], result['source_review_export']['rds']['revision']
    tree = ast.parse((ROOT/'engine/monitor_cumulative.py').read_text())
    selected_if = next(node for node in ast.walk(tree) if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name) and node.test.id == 'selected'
        and node.body and isinstance(node.body[0], ast.Expr)
        and isinstance(node.body[0].value, ast.Call)
        and isinstance(node.body[0].value.func, ast.Attribute)
        and node.body[0].value.func.attr == 'update'
        and isinstance(node.body[0].value.func.value, ast.Name)
        and node.body[0].value.func.value.id == 'selected')
    module = ast.Module(body=selected_if.body, type_ignores=[])
    context = SimpleNamespace(pin=lambda: {'OWNED-current': True})
    env = {'result': result, 'payload': {'project': PROJECT, 'cut': CUT},
        'selected': result['source_correction'], 'context': context,
        'ownership': SimpleNamespace(store_guard=lambda value: 'OWNED-new')}
    exec(compile(ast.fix_missing_locations(module), '<OWNED-final-rebind>', 'exec'), env)
    # Supplemental downloads are now sealed by the outer operation after
    # the protected write. Exercise both stages, including the original pin.
    execute = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name == '_monitor_cumulative_execute')
    env.update(_CUMULATIVE_SOURCE_WRITES={'document-upload'},
               _monitor_cumulative_source_write=lambda *args: result)
    exec(compile(ast.Module(body=[execute], type_ignores=[]), '<OWNED-operation>', 'exec'), env)
    result['ok'] = True
    assert env['_monitor_cumulative_execute']('document-upload', env['payload']) is result
    assert result['comparison_export'] == {}
    assert result['source_correction']['input_guard'] == {'OWNED-current': True}
    assert result['gpr_export']['revision'] != old[0]
    assert result['source_review_export']['rds']['revision'] != old[1]
    assert result['gpr_export'] == gpr.bind_snapshot(PROJECT, CUT, CONTRACT, result, {})


def test_valid_source_catalogue_change_rebinds_every_digest_even_with_same_pending_summaries():
    result = card(); before = copy.deepcopy(result)
    previous = [meta['revision'] for meta in all_meta(result)]
    result['documents'][2]['scan']['OWNED_source_metadata'] = True
    bind(result)
    assert result[review.KEY] == before[review.KEY]
    assert all(meta['revision'] != old for meta, old in zip(all_meta(result), previous))
    assert all(meta[review.KEY] != old[review.KEY] for meta, old in zip(all_meta(result), all_meta(before)))


def test_removed_source_cannot_be_reused_as_a_current_pending_catalogue():
    result = card(); result['documents'][2]['removed_at'] = 'OWNED-removed'
    with pytest.raises(pending.CandidateProblem): review.binding(result)


def test_failed_source_does_not_restart_work_budget_for_later_catalogue_entries(monkeypatch):
    records = [owned_record() for _ in range(3)]
    calls = []
    def refuse(record, **kwargs):
        calls.append(kwargs)
        raise pending.CandidateLimit('OWNED_work_limit')
    monkeypatch.setattr(pending, 'propose_normalized', refuse)
    value = review.prepare(records)
    assert len(calls) == 1 and calls[0]['previous_work'] == 0 and calls[0]['deadline'] > 0
    assert [item['source_document_index'] for item in value['sources']] == [0, 1, 2]
    assert all(item['component'] is None and item['unavailable_reason'] for item in value['sources'])
    assert review.visible({'documents': records, review.KEY: value})['records'] == [review._source(r) for r in records]
