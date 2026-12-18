"""Only the visible register is used, with no attempt to merge or reprice."""
import copy
import pytest


@pytest.mark.parametrize('width', [390, 1440])
def test_review_different_prefixes_without_linking_or_closing(width):
    from test_monitor_cumulative_controls import browser_page
    with browser_page(width) as (page, response, errors):
        one = response.data['rows'][0]
        one.update(contract='ТТ-0801', customer='Заказчик',
                   contract_date='2026-03-04', source_kind='closing_summary',
                   schedule_control={'documents': 0})
        second = dict(copy.deepcopy(one), id='f'*64, contract='АБ-0801', source_kind='cumulative')
        response.data['rows'] = [one, second]
        page.locator('#contractsTab').click()
        page.locator('.contract-open').first.wait_for()
        assert page.locator('.contract-row').count() == 2
        assert page.locator('.contract-row').filter(has_text='титульном листе').count() == 2
        assert not page.locator('.contract-status-paid').count()
        assert page.evaluate("""() => {
          const [a,b]=contractRegister.rows, before=JSON.stringify(contractRegister);
          const badges=[contractReviewBadge(a).badge,contractReviewBadge(b).badge];
          return badges.some(x=>x.includes('КС-6а указан АБ-0801')) &&
            badges.some(x=>x.includes('сводной указан ТТ-0801')) && before===JSON.stringify(contractRegister);
        }""")
        for change in (dict(customer='Другой'), dict(contractor='Другой'), dict(contract_date='2026-03-05'),
                       dict(contract='АБ-801'), dict(schedule_control={'documents':1}),
                       dict(source_kind='closing_summary')):
            assert not page.evaluate("""change=>{
              const a=contractRegister.rows.find(r=>r.contract==='АБ-0801');
              return contractReviewBadge({...a,...change}).badge.includes('титульном листе')
            }""",change)
        assert not errors
