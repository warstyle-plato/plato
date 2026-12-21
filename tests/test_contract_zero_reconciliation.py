"""Differentiate a combined act's zero from unknown physical performance."""
import copy

import pytest

import developaid_contract_fact as fact


def sample():
    src = dict(file_sha256='a'*64, sheet='Акт', row=11)
    part = dict(name='Каркас', quantity=0, amount=0, amount_components={'work':0},
                start='2026-02-01', day='2026-02-28', preliminary=False, act='2',
                source=dict(src, current_act_group='F10'))
    performed = dict(positions=[dict(number='1', unit='м', name='Каркас', parts=[part])],
                     acts=[dict(number='2', day='2026-02-28')])
    period = dict(date_start='2026-02-01', date_end='2026-02-28', quantity=None,
                  work_amount=0, amount_split=True, source=dict(src))
    statement = dict(position='1', unit='м', name='Каркас', periods=[period],
                     completed_quantity=0, quantity_cut='2026-03-01',
                     period_scope='construction_lifetime', source=src)
    return performed, dict(physical_source_rows=[statement], acts=[
        dict(number='2', name='Стены', unit='м', quantity=2, end='2026-02-28')])


@pytest.mark.parametrize('period,reason', [
    ({}, 'empty_periods'), (dict(material_quantity=4), 'materials_only'),
    (dict(quantity=0), 'explicit_zero')])
def test_same_sheet_zero_is_a_review_not_confirmation(period, reason):
    performed, found = sample()
    found['physical_source_rows'][0]['periods'][0].update(period)
    original = copy.deepcopy(found)
    r = fact.reconcile(performed, found, '2026-03-01')
    assert found == original
    assert (r['same'], r['only_ks2'], r['only_ks6a'], r['zero_review']) == (0, 0, 1, 1)
    assert r['rows'][0]['zero_review'] == reason and r['rows'][0]['ks6a'] is None
    assert fact.confirmation(performed, found, '2026-03-01', r)['state'] == 'differs'
    r.update(only_ks6a=0)
    assert fact.confirmation(performed, found, '2026-03-01', r)['state'] == 'review'


@pytest.mark.parametrize('change', [
    dict(quantity=5), dict(work_amount=1), dict(amount_split=False),
    dict(date_end='2026-03-02'), dict(source={}), dict(date_start=None)])
def test_missing_or_conflicting_proof_keeps_the_discrepancy(change):
    performed, found = sample()
    found['physical_source_rows'][0]['periods'][0].update(change)
    r = fact.reconcile(performed, found, '2026-03-01')
    assert r['only_ks2'] == 1 and 'zero_review' not in r


def test_repeated_position_or_offsetting_work_cannot_disappear():
    performed, found = sample()
    found['physical_source_rows'] *= 2
    assert fact.reconcile(performed, found, '2026-03-01')['only_ks2'] == 1
    found['physical_source_rows'].pop()
    parts = performed['positions'][0]['parts']
    parts[:] = [dict(parts[0], quantity=q) for q in (4, -4)]
    assert fact.reconcile(performed, found, '2026-03-01')['only_ks2'] == 1


def test_zero_in_an_earlier_period_does_not_fill_the_current_period():
    performed, found = sample()
    periods = found['physical_source_rows'][0]['periods']
    periods.insert(0, dict(periods[0], date_start='2026-01-01', date_end='2026-01-31', quantity=0))
    r = fact.reconcile(performed, found, '2026-03-01')
    assert r['rows'][0]['zero_review'] == 'empty_periods'


def test_combined_zeros_render_separately_from_disagreements():
    from tests.test_monitor_cumulative_controls import browser_page
    from playwright.sync_api import expect
    with browser_page(390) as (browser, _, errors):
        browser.evaluate('''() => {
            document.body.innerHTML=contractReconcileHtml({differs:0,same:1,only_ks2:0,
              only_ks6a:0,zero_review:3,rows:['empty_periods','materials_only','explicit_zero']
              .map((zero_review,i)=>({zero_review,number:String(i),name:'Тест',unit:'м',ks2:0,ks6a:null}))});
        }''')
        expect(browser.locator('.contract-fact-reconcile-state')).to_contain_text('для сверки — 3')
        expect(browser.locator('body')).to_contain_text('Были поставки')
        expect(browser.locator('body')).to_contain_text('в КС-6а указан ноль')
        expect(browser.locator('.contract-plan-overdue')).to_have_count(0)
        assert not errors
