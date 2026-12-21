"""One volume on two floors is a discrepancy, never an automatic reassignment."""
import copy

import pytest

import developaid_contract_fact as fact


def evidence():
    period = dict(number='4.2', name='Монтаж плиты 2 этажа', unit='м3', quantity=7,
                  start='2026-03-01', end='2026-03-03', basis='work',
                  label='Выполнение № 8 (01.03.2026 - 03.03.2026)',
                  source={'quantity_cell': 'Q42', 'sheet': 'Лист <img src=x>'})
    act = dict(period, number='4.3', name='Монтаж плиты 3 этажа', label='акт КС-2 № 8', source={})
    return act, period


def test_period_conflict_keeps_both_original_positions_and_totals():
    act, period = evidence()
    performed = dict(positions=[dict(act, parts=[dict(act, day=act['end'], act='8',
                                                    preliminary=False, amount=42)])])
    original = copy.deepcopy((performed, period))
    result = fact.reconcile(performed, {'acts': [period]}, '2026-03-03')
    assert (performed, period) == original
    assert result['only_ks2'] == result['only_ks6a'] == 1 and not result['same']
    assert [(x['number'], x['ks2'], x['ks6a']) for x in result['rows']] == [
        ('4.3', 7, None), ('4.2', None, 7)]
    issue, = result['floor_conflicts']
    assert (issue['act'], issue['act_floor'], issue['statement_floor'], issue['cell']) == ('8','3','2','Q42')


@pytest.mark.parametrize('change', [
    {'number':'4.3'}, {'name':'Монтаж плиты 3 этажа'}, {'name':'Монтаж плиты 1-2 этажа'},
    {'name':'Монтаж стены 2 этажа'}, {'name':'Монтаж плиты 2 этажа корпус 1'},
    {'unit':'м2'}, {'quantity':0}, {'quantity':8}, {'basis':'material'}, {'preliminary':True},
    {'start':'2026-03-02'}, {'end':'2026-03-02'}, {'label':'акт КС-2 № 9'},
    {'source':{}}, {'label':'Выполнение № 8 (02.03.2026 - 03.03.2026)'}])
def test_floor_diagnostic_needs_consistent_unique_evidence(change):
    act, period = evidence()
    assert not fact._floor_conflicts([act], [dict(period, **change)], '2026-03-03')


def test_no_guessing_duplicate_or_future_periods():
    act, period = evidence()
    for a,b,cut in [([act,act],[period],'2026-03-03'), ([act],[period,period],'2026-03-03'),
                    ([act],[period],'2026-03-02')]:
        assert not fact._floor_conflicts(a,b,cut)


def test_card_reconciliation_shows_floor_source_safely():
    from tests.test_monitor_cumulative_controls import browser_page
    from playwright.sync_api import expect
    act, period = evidence()
    issues = fact._floor_conflicts([act], [period], '2026-03-03')
    with browser_page(390) as (browser, _, errors):
        browser.evaluate('''issues => {
            document.body.innerHTML=contractReconcileHtml({differs:1,only_ks2:0,only_ks6a:0,
              rows:[],floor_conflicts:issues});
        }''', issues)
        node = browser.locator('.contract-floor-conflict')
        expect(node).to_contain_text('КС-2 № 8, позиция 4.3 — этаж 3')
        expect(node).to_contain_text('КС-6а, позиция 4.2 — этаж 2')
        expect(node).to_contain_text('Q42')
        expect(node.locator('img')).to_have_count(0)
        assert not errors


@pytest.mark.parametrize('prefix', ['1 – ', '1, ', '1 и ', '1 / ', 'с 1 по ', 'этаж 1, '])
def test_floor_range_or_list_is_not_a_single_floor(prefix):
    act, period = evidence()
    act['name'] = 'Монтаж плиты ' + prefix + '3 этажа'
    period['name'] = 'Монтаж плиты ' + prefix + '2 этажа'
    assert not fact._floor_conflicts([act], [period], '2026-03-03')
