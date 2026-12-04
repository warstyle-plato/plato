"""Both existing books show pending source values without adopting their scope."""
import copy
import io

import pytest
from openpyxl import Workbook, load_workbook

import developaid_contract_comparison_export as rds_export
import developaid_contract_estimate_discovery as discovery
import developaid_contract_gpr_export as gpr_export
import developaid_contract_pending_export as pending_export
from tests.contract_rds_fixtures import native_card, PROJECT, CUT, CONTRACT
from tests.test_contract_comparison_export_ui import _full_card
from tests.test_contract_new_estimate_stays_pending import held, owned_record


def with_pending():
    old, fresh = owned_record(), owned_record(active=True, positions=2)
    fresh['estimates'][0]['positions'][0]['name'] = '=1+1'
    fresh['estimates'][0]['positions'][0]['quantity'] = 0
    fresh['estimates'][0]['positions'][0]['unit_price']['material'] = 0
    fresh['estimates'][0]['source_notes'] = [{'page': 1, 'state': 'untyped_source_note',
        'quote': 'В том числе НДС: 17,00. Прочитано, но не распределено.'}]
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    record = held(old, fresh)
    cached = native_card()
    cached['documents'].append(record)
    cached['estimate_discoveries'] = discovery.previews([record])
    cached['comparison_export'] = rds_export.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {})
    return _full_card(cached, CONTRACT)


def render(cached, kind):
    if kind == 'rds':
        return rds_export.workbook(cached['comparison_export'], cached['rds_comparison'],
                                   cached['rds_comparison']['rows'])
    return gpr_export.workbook(cached['gpr_export'], cached)


@pytest.mark.parametrize('kind', ['rds', 'gpr'])
def test_native_books_keep_pending_values_citations_notes_and_active_values_separate(kind):
    cached = with_pending()
    before = copy.deepcopy(cached)
    book = load_workbook(io.BytesIO(render(cached, kind)), data_only=False)
    sheet = book[pending_export.TITLE]
    assert 'В действующий расчёт эти данные не включены' in sheet['A1'].value
    first, = [row for row in sheet if row[5].value == '=1+1']
    assert first[5].data_type == 's'
    assert first[1].value == 1 and first[7].value == 0 and first[8].value == 0
    assert first[10].value is None  # The source has no total unit price.
    assert first[13].value == 7  # Printed amount is never recalculated as quantity x price.
    assert 'SHA-256' in sheet['A4'].comment.text
    note, = [row for row in sheet if isinstance(row[5].value, str) and row[5].value.startswith('В том числе НДС')]
    assert all(cell.value is None for cell in note[7:14])
    assert 'Цитата' in note[14].value
    active = book['РДС — план и факт' if kind == 'rds' else 'Выполнение']
    assert not any(cell.value == '=1+1' for row in active for cell in row)
    assert len(cached['rds_comparison']['rows']) == 2
    assert cached == before


@pytest.mark.parametrize('defect', ['accepted', 'financial', 'not_excluded', 'source', 'removed', 'duplicate'])
def test_only_same_source_pending_observations_can_enter_export(defect):
    cached = with_pending()
    item = cached['estimate_discoveries'][0]
    if defect == 'accepted': item['state'] = 'accepted'
    elif defect == 'financial': item['financial_adoption'] = True
    elif defect == 'not_excluded': item['excluded_from_active_calculation'] = False
    elif defect == 'source': item['source']['sha256'] = 'f' * 64
    elif defect == 'removed': cached['documents'][-1]['removed_at'] = '2026-03-05'
    else: cached['documents'].append(copy.deepcopy(cached['documents'][-1]))
    assert discovery.visible_previews(cached) == []


@pytest.mark.parametrize('kind', ['rds', 'gpr'])
def test_pending_payload_changes_invalidate_bound_snapshot(kind):
    cached = with_pending()
    old = copy.deepcopy(cached[kind == 'rds' and 'comparison_export' or 'gpr_export'])
    cached['estimate_discoveries'][0]['estimates'][0]['positions'][0]['quantity'] = 999
    rebound = (rds_export.bind_snapshot if kind == 'rds' else gpr_export.bind_snapshot)(
        PROJECT, CUT, CONTRACT, cached, old['label'])
    assert rebound['revision'] != old['revision']


def test_repeated_source_captions_cannot_amplify_output_text_past_the_budget():
    record = owned_record(active=True, positions=300)
    record['estimates'][0]['annex'] = '9' * 10000
    preview = {'source': {'sha256': record['sha256'], 'filename': 'OWNED.pdf'},
               'estimates': record['estimates']}
    with pytest.raises(rds_export.ExportProblem, match='Текст листа'):
        pending_export.append_review_sheet(Workbook(), [preview], text=rds_export._text,
            number=rds_export._number, problem=rds_export.ExportProblem)
