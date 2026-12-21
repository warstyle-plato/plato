from copy import deepcopy

from developaid_contract_rds import _water_questions
from developaid_contract_schedule_links import _water_scope_review


def sample():
    section = 'Раздел 9. Монтаж системы внутреннего водоснабжения. Корпус 6'
    position = dict(number='9.5.7', name='Кран <тест>', section=section,
                    group=dict(number='9.5', name='Оборудование Т3 и Т4'))
    dates = dict(start='2026-03-01', finish='2026-03-12')
    line = dict(code='9.5', parent='9', name='Оборудование Т3 (Поставка и монтаж)', bar=dates, **dates)
    schedule = dict(lines=[line])
    binding = dict(number=position['number'], name=position['name'], status='review',
                   source_candidates=_water_scope_review(position, schedule))
    return ([dict(estimate=0, index=0, fact_quantity=2, number=position['number'], name=position['name'])], {(0, 0): binding},
            [dict(annex='1', positions=[position])], schedule, dict(lines=[dict(line, section=section)]))


def test_water_review_requires_same_operation_dates_area_and_unresolved_fact():
    args = sample()
    original = deepcopy(args)
    group, = _water_questions(*args)
    assert args == original
    assert group['area'] == 'Корпус 6' and group['operation']['code'] == '9.5'
    assert not _water_questions(*args[:4])
    for change in (dict(section='Другой корпус'), dict(code='9.6'), dict(corrected=True),
                   dict(finish='2026-04-12', bar=dict(start='2026-03-01', finish='2026-04-12'))):
        args = sample()
        args[-1]['lines'][0].update(change)
        assert not _water_questions(*args)
    for change in (dict(fact_quantity=0), dict(fact_quantity=None), dict(finish='2026-04-12')):
        args = sample()
        args[0][0].update(change)
        assert not _water_questions(*args)
    for change in (dict(status='confirmed'), dict(fix=True), dict(lines=['9.5']), dict(name='Другая строка')):
        args = sample()
        args[1][0, 0].update(change)
        assert not _water_questions(*args)


def test_water_review_only_visible_for_same_cut_and_active_schedule():
    from tests.test_monitor_cumulative_controls import browser_page
    with browser_page(390) as (page, _, errors):
        page.evaluate("""groups=>{
            document.body.innerHTML=contractComparisonShell();
            window.showWater=(extra={})=>{
              const cut='2026-05-01', fact={cut,source:'ks2'};
              renderContractComparison({cut,lines:[]},{},fact,{...fact,layout:'rds-plan-fact-v3',
                  available:true,rows:[],water_questions:groups,...extra});
            };
            showWater();
        }""", _water_questions(*sample()))
        node = page.locator('.contract-water-questions')
        assert 'Уточнить сроки Т4' in node.text_content()
        assert 'Кран <тест>' in node.text_content() and not node.locator('тест').count()
        for change in (dict(schedule_withdrawn=True), dict(cut='2025-01-01'), dict(source='ks6a')):
            page.evaluate("change=>showWater(change)", change)
            assert not node.count()
        assert not errors
