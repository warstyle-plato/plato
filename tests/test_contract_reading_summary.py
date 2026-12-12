"""Read documents remain visible above calculation gaps in the native card."""
import copy
import json

import pytest

import developaid_monitor_page as monitor
from tests import page_blocks
from tests.test_contract_reading_and_comparison_evidence import source_shape


def render(value):
    out, _ = page_blocks.run(
        'const details=' + json.dumps(value) + ';const before=JSON.stringify(details);',
        'console.log(JSON.stringify({html:contractReadingEvidenceHtml(details),'
        'unchanged:before===JSON.stringify(details)}));', page=monitor.MONITOR_PAGE)
    result = json.loads(out)
    assert result['unchanged']
    return result['html']


def wait_for_native_card(page, contract_id):
    """The visible shell precedes the native response that replaces its summary."""
    page.wait_for_function(
        'id => contractDocumentsState.id === id && '
        'contractDocumentsState.deliveryMode === CONTRACT_CARD_DELIVERY.mode && '
        'contractDocumentTransfer === null', arg=contract_id)


def test_known_calendar_and_rds_counts_survive_a_missing_execution_fact():
    value = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}] * 7,
                         fact_rows=[], source_works=7)
    value['rds_comparison'] = {'available': True, 'rows': [{'number': str(i)} for i in range(12)]}
    html = render(value)
    assert 'ГПР прочитан: строк — 7; с календарными датами — 7.' in html
    assert 'РДС прочитана: позиций в выбранной редакции — 12.' in html
    assert 'Физический факт по КС-6а к расчёту этого договора не подключён.' in html
    assert '0 %' not in html and '0%' not in html


def test_relative_preview_is_read_without_inventing_an_anchor_or_active_plan():
    value = source_shape(rows=[], fact_rows=[{'quantity': 8}])
    value['gpr'].update(source=None, preview={'presentation': {'rows': [
        {'relative_segments': [{'start': 0, 'finish': 8}]}] * 3}})
    html = render(value)
    assert 'ГПР прочитан: строк — 3; с относительными сроками — 3.' in html
    assert 'редакция для расчёта ещё не выбрана' in html
    assert 'Для календаря нужна подтверждённая дата начала.' in html
    assert 'Данные КС-6а есть; для расчёта выполнения ещё требуется сопоставление с планом.' in html
    assert 'calendar-known' not in html and '1970' not in html


def test_rds_alternative_editions_are_not_summed_as_one_active_position_count():
    value = {'documents': [
        {'sha256': 'a' * 64, 'estimates': [{'positions': [{}] * 7}]},
        {'sha256': 'b' * 64, 'estimates': [{'positions': [{}] * 9}]}],
        'rds_comparison': {'available': False, 'rows': [{}] * 99}}
    html = render(value)
    assert 'В 2 файлах прочитаны позиции РДС. Редакции показаны отдельно.' in html
    assert 'позиций в выбранной редакции' not in html
    assert '16' not in html and '99' not in html


def test_pending_reads_never_become_an_active_calendar_or_estimate():
    value = {'gpr': {'read_observations': [{'candidate': {'schedule': {'lines': [{}] * 100}}}]},
             'estimate_discoveries': [{'estimates': [{'positions': [{}] * 100}]}]}
    html = render(value)
    assert 'Новый разбор ГПР показан отдельно; в действующий расчёт он не включён.' in html
    assert 'Новый разбор РДС показан отдельно; в действующий расчёт он не включён.' in html
    assert '100' not in html and 'calendar-known' not in html
    assert 'позиций в выбранной редакции' not in html


def test_missing_forecast_uses_the_canonical_comparison_reason():
    value = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}],
                         fact_rows=[{'quantity': 8}])
    value['control']['note'] = 'Источник выполнения не выбран. <Проверить источники>'
    html = render(value)
    assert 'Источник выполнения не выбран. &lt;Проверить источники&gt;' in html
    assert 'требуется сопоставление' not in html
    assert '<Проверить источники>' not in html


def test_an_unselected_statement_names_the_qualification_gap_instead_of_missing_data():
    value = source_shape(rows=[{'relative_segments': [{'start': 0, 'finish': 8}]}],
                         fact_rows=[{'quantity': 8}])
    value['control'].update(note='Нет факта.', statement_summary={'source_selection': {
        'state': 'unknown', 'reason': 'Пересекающиеся ведомости требуют выбора источника выполнения.'}})
    html = render(value)
    assert 'Пересекающиеся ведомости требуют выбора источника выполнения.' in html
    assert 'Нет факта.' not in html
    assert 'требуется сопоставление' not in html
    assert 'Для календаря нужна подтверждённая дата начала.' in html


def test_unknown_inputs_are_not_replaced_with_numeric_zero():
    assert render({}) == ''
    assert render({'gpr': {'presentation': {'rows': []}},
                   'rds_comparison': {'available': False, 'rows': []}}) == ''


def mixed_calendar():
    return source_shape(rows=[
        {'start': '2026-03-01', 'finish': '2026-03-09'},
        {'relative_segments': [{'start': 0, 'finish': 8}]},
        {'start': None, 'finish': None}], fact_rows=[])


def test_mixed_calendar_keeps_relative_and_unknown_rows_separate_from_known_dates():
    value = mixed_calendar()
    before = copy.deepcopy(value)
    html = render(value)
    assert 'ГПР прочитан: строк — 3; с календарными датами — 1; с относительными сроками — 1.' in html
    assert 'Также прочитаны относительные сроки; их календарные даты зависят от подтверждённой даты начала.' in html
    assert 'с календарными датами — 2' not in html
    assert '0 %' not in html and '0%' not in html
    assert value == before


def test_mixed_calendar_summary_wraps_inside_a_phone_card(tmp_path):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT
    value = mixed_calendar()
    before = copy.deepcopy(value)
    with browser_page(390) as (page, _, errors):
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractCardSummary').wait_for(state='visible')
        wait_for_native_card(page, CONTRACT)
        page.evaluate('''([id, details]) => {
            document.getElementById('contractCardSummary').innerHTML =
                contractCardSummary(contractById(id, false), details);
        }''', [CONTRACT, value])
        summary = page.locator('#contractCardSummary [data-contract-reading-summary]')
        expect(summary).to_have_count(1)
        expect(summary).to_be_visible()
        expect(summary).to_contain_text('с календарными датами — 1; с относительными сроками — 1.')
        expect(summary).to_contain_text('их календарные даты зависят от подтверждённой даты начала.')
        assert summary.evaluate('(node)=>node.scrollWidth<=node.clientWidth+1')
        summary.screenshot(path=str(tmp_path / 'mixed-summary-390.png'))
        assert not errors
    assert value == before


@pytest.mark.parametrize('width', [390, 1440])
def test_reading_summary_is_visible_once_above_the_native_calculation_tiles(width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT
    value = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}] * 7,
                         fact_rows=[], source_works=7)
    value['rds_comparison'] = {'available': True, 'rows': [{'number': str(i)} for i in range(12)]}
    before = copy.deepcopy(value)
    with browser_page(width) as (page, _, errors):
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractCardSummary').wait_for(state='visible')
        wait_for_native_card(page, CONTRACT)
        page.evaluate('''([id, details]) => {
            document.getElementById('contractCardSummary').innerHTML =
                contractCardSummary(contractById(id, false), details);
        }''', [CONTRACT, value])
        block = page.locator('#contractCardSummary')
        summary = block.locator('[data-contract-reading-summary]')
        expect(summary).to_have_count(1)
        expect(summary).to_be_visible()
        expect(summary).to_contain_text('ГПР прочитан: строк — 7; с календарными датами — 7.')
        expect(summary).to_contain_text('РДС прочитана: позиций в выбранной редакции — 12.')
        assert summary.bounding_box()['y'] < block.locator('.contract-card-pills').bounding_box()['y']
        assert summary.evaluate('(node)=>node.scrollWidth<=node.clientWidth+1')
        assert not errors
    assert value == before
