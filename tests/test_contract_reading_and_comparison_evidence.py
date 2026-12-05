"""A comparison counter never claims that an already read GPR was unread."""
from __future__ import annotations

import copy
import json

import pytest

import developaid_monitor_page as page
from tests import page_blocks


def render(details, source=None):
    output, taken = page_blocks.run(
        'const details=' + json.dumps(details) + ';const before=JSON.stringify(details);',
        'console.log(JSON.stringify({html:contractScheduleCoverageHtml(details.control,details),'
        'unchanged:before===JSON.stringify(details)}))',
        page=source or page.MONITOR_PAGE,
    )
    assert 'contractScheduleCoverageHtml' in taken
    result = json.loads(output)
    assert result['unchanged']
    return result['html']


def source_shape(*, rows, fact_rows, calculated=0, source_works=4):
    return {
        'gpr': {'presentation': {'rows': rows}},
        'fact': {'source': 'ks6a', 'physical_source_rows': fact_rows,
                 'total': None, 'lines': []},
        'control': {'coverage': {'source_known': True, 'source_works': source_works,
                                'calculated': calculated, 'unknown': source_works-calculated,
                                'partial': calculated != source_works}},
    }


def assert_plan_read_without_fact(html):
    assert 'Количество работ в исходном ГПР: 4. Строк работ и поставок в расчёте: 0.' in html
    assert 'Это не означает нулевое выполнение.' in html
    assert 'В ГПР прочитаны календарные даты работ.' in html
    assert 'Физический факт по КС-6а к расчёту этого договора не подключён.' in html
    assert 'В расчёте 0 из' not in html
    assert '0 %' not in html and '0%' not in html


def test_dated_source_plan_and_unconnected_fact_are_named_separately():
    details = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}],
                           fact_rows=[])
    assert_plan_read_without_fact(render(details))


def test_counterexample_rejects_the_old_ambiguous_counter():
    details = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}],
                           fact_rows=[])
    mutated = page.MONITOR_PAGE.replace(
        "'Количество работ в исходном ГПР: '+c.source_works+'. Строк работ и поставок в расчёте: '+c.calculated+'.'",
        "'В расчёте '+c.calculated+' из '+c.source_works+' работ ГПР.'",
    )
    assert mutated != page.MONITOR_PAGE
    with pytest.raises(AssertionError):
        assert_plan_read_without_fact(render(details, mutated))


def test_undated_gpr_and_available_unmatched_statement_are_not_reported_as_missing_files():
    details = source_shape(rows=[{'start': None, 'finish': None}],
                           fact_rows=[{'quantity': 7}])
    html = render(details)
    assert 'Календарные даты работ ГПР пока не определены.' in html
    assert 'Данные КС-6а есть; для расчёта выполнения ещё требуется сопоставление с планом.' in html
    assert 'Физический факт по КС-6а к расчёту этого договора не подключён.' not in html
    assert 'В ГПР прочитаны календарные даты работ.' not in html


def test_unanchored_relative_schedule_is_not_called_an_unread_document():
    details = source_shape(rows=[{'start': None, 'finish': None,
                                 'relative_segments': [{'start': 0, 'finish': 8}]}],
                           fact_rows=[])
    html = render(details)
    assert 'В ГПР прочитаны относительные сроки.' in html
    assert 'Для календаря нужна подтверждённая дата начала.' in html
    assert 'Календарные даты работ ГПР пока не определены.' not in html


def test_a_measured_zero_keeps_its_matched_scope_and_financial_input_unchanged():
    details = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}],
                           fact_rows=[{'quantity': 0}], calculated=2)
    details['fact']['total'] = 0
    details['control'].update(readiness=0, planned=100, fact=0)
    before = copy.deepcopy(details)
    html = render(details)
    assert 'Количество работ в исходном ГПР: 4. Строк работ и поставок в расчёте: 2.' in html
    assert 'Проценты относятся к этим работам.' not in html
    assert 'Это не означает нулевое выполнение.' not in html
    assert 'не подключён' not in html
    assert details == before


def test_counted_lines_and_materials_are_not_claimed_as_known_source_work_execution():
    details = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}],
                           fact_rows=[{'quantity': None}], calculated=5, source_works=35)
    details['control']['coverage']['unknown'] = 35
    details['control']['readiness'] = None
    html = render(details)
    assert 'Количество работ в исходном ГПР: 35. Строк работ и поставок в расчёте: 5.' in html
    assert 'Есть работы или поставки без рассчитанного выполнения.' in html
    assert '5 из 35' not in html and 'остальных' not in html
    assert 'Проценты относятся' not in html and 'сопоставлено' not in html


def test_material_lines_may_outnumber_source_works_without_erasing_known_inventory():
    details = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}],
                           fact_rows=[], calculated=6, source_works=4)
    details['control']['coverage']['unknown'] = 4
    html = render(details)
    assert 'Количество работ в исходном ГПР: 4. Строк работ и поставок в расчёте: 6.' in html
    assert 'Полный состав работ по ГПР не подтверждён.' not in html


@pytest.mark.parametrize('bad_date', [None, '', 'not-a-date', '2026-02-30', '2026-99-99'])
def test_invalid_calendar_dates_are_not_promoted_to_a_read_calendar(bad_date):
    details = source_shape(rows=[None, {'start': bad_date, 'finish': bad_date}], fact_rows=[])
    assert 'calendar-known' not in render(details)


def test_unknown_source_coverage_is_not_formatted_as_a_numeric_zero():
    details = source_shape(rows=[], fact_rows=[])
    details['control']['coverage'] = {'source_known': False, 'calculated': None,
                                      'source_works': None, 'partial': True}
    html = render(details)
    assert 'Полный состав работ по ГПР не подтверждён.' in html
    assert 'None' not in html and 'null' not in html and '0 из' not in html


def test_missing_statement_metadata_is_not_called_an_unconnected_statement():
    details = source_shape(rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}], fact_rows=[])
    del details['fact']['physical_source_rows']
    assert 'не подключён' not in render(details)


@pytest.mark.parametrize('width', [390, 1440])
@pytest.mark.parametrize('calendar_known', [True, False])
def test_real_card_summary_visibly_separates_calendar_from_comparison(width, calendar_known):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT

    details = source_shape(
        rows=[{'start': '2026-03-01', 'finish': '2026-03-09'}] if calendar_known
        else [{'start': None, 'finish': None}],
        fact_rows=[] if calendar_known else [{'quantity': 7}],
    )
    with browser_page(width) as (browser, _, errors):
        browser.locator('#contractsTab').click()
        browser.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        browser.locator('#contractCardSummary').wait_for(state='visible')
        expect(browser.locator('#contractDocumentsMsg')).to_contain_text(
            'Документы этого договора ещё не загружены.')
        # The real card renderer receives an OWNED fixture. No source or plan
        # is imported or confirmed, and no separate presentation logic is used.
        browser.evaluate('''([id, details]) => {
            document.getElementById('contractCardSummary').innerHTML =
                contractCardSummary(contractById(id, false), details);
        }''', [CONTRACT, details])
        block = browser.locator('#contractCardSummary')
        expect(block).to_contain_text('Количество работ в исходном ГПР: 4. Строк работ и поставок в расчёте: 0.')
        expect(block).to_contain_text('Это не означает нулевое выполнение.')
        expected = ('В ГПР прочитаны календарные даты работ.' if calendar_known
                    else 'Календарные даты работ ГПР пока не определены.')
        expect(block.locator('[data-source-reading]')).to_have_text(expected)
        expect(block.locator('[data-source-reading]')).to_be_visible()
        expect(block).to_contain_text(
            'Физический факт по КС-6а к расчёту этого договора не подключён.'
            if calendar_known else
            'Данные КС-6а есть; для расчёта выполнения ещё требуется сопоставление с планом.')
        bounds = block.evaluate('''node => ({width: node.getBoundingClientRect().width,
            scrollWidth: node.scrollWidth, clientWidth: node.clientWidth})''')
        assert bounds['scrollWidth'] <= bounds['clientWidth'] + 1
        assert bounds['width'] <= width
        assert not errors
