import copy
import pytest

import developaid_contract_gpr as gpr
import developaid_contract_rds as rds
from tests.test_contract_gpr_read_observation_pure import values


def bundle(change=None):
    old, parsed = values()
    old['schedule'] = None
    section = 'Раздел 3. Монтаж вентиляции. Корпус 2'
    position = dict(number='3.1',name='Монтаж воздуховода круглого с креплениями',
                    section=section,unit='м',quantity=3)
    line = dict(code='3.1',name=position['name'],unit='м',quantity=3,page=1,
                parent='3',level=2,start='2026-03-01',finish='2026-03-03',
                dates_from=dict(start='cells',finish='cells'))
    parsed['schedule']['lines'] = [dict(code='3',name=section,page=1,level=1),line]
    if change:
        change(parsed,position)
    old[gpr.READ_OBSERVATION] = gpr.observe_read(old,parsed)
    document = dict(sha256='a'*64,contract=old['contract'],
                    estimates=[dict(positions=[position],scope='full')])
    docs = [old,document]
    state = dict(read_observations=gpr.read_observation_previews(docs))
    return dict(documents=docs,gpr=state),document,dict(estimate_sha256=document['sha256'])


def test_preview_is_information_only():
    args = bundle()
    before = copy.deepcopy(args)
    note, flag = rds._pending_calendar_notes(*args)[0]
    assert flag=='calendar_review' and '01.03.2026–03.03.2026' in note
    assert args == before


@pytest.mark.parametrize('defect', ['quantity','unit','section','withdrawn','pending','old','tamper','agreement','other'])
def test_scope_conflicts_do_not_supply_dates(defect):
    def edit(parsed,position):
        if defect in ('unit','section','quantity'):
            position[defect] = 4 if defect=='quantity' else 'Другая'
        if defect=='other':
            parsed['contract']['number']='Another'
    card,document,current = bundle(edit)
    if defect=='withdrawn':
        card['gpr']['withdrawal_review']={'confirmed':True}
    if defect=='pending':
        card['gpr']['read_observations'] *= 2
    if defect=='old':
        current['schedule_sha256']='b'*64
    if defect=='tamper':
        card['gpr']['read_observations'][0]['candidate']['schedule']['lines'][1]['start']='2027-01-01'
    if defect=='agreement':
        document['agreement']={'number':'1'}
    assert not rds._pending_calendar_notes(card,document,current)


@pytest.mark.parametrize('defect', ['sign','parent','group','heading','chart_group'])
def test_calendar_does_not_conflate_specifications_and_hierarchy(defect):
    def edit(parsed,position):
        line = parsed['schedule']['lines'][1]
        if defect == 'sign':
            line['name'] += ' при −10 °C'
            position['name'] += ' при +10 °C'
        elif defect == 'parent':
            line['parent'] = '4'
        elif defect == 'group':
            position['is_group'] = True
        elif defect == 'heading':
            position['kind'] = 'heading'
        else:
            line['is_group'] = True
    assert not rds._pending_calendar_notes(*bundle(edit))


def test_review_window_is_only_returned_for_a_verified_source_match():
    windows = {}
    rds._pending_calendar_notes(*bundle(), windows=windows)
    assert windows == {0: dict(start='2026-03-01', finish='2026-03-03', page=1)}
    windows = {}
    changed = bundle(lambda parsed, position: position.update(quantity=9))
    assert not rds._pending_calendar_notes(*changed, windows=windows)
    assert not windows


def test_preview_groups_actuals_without_treating_missing_as_zero():
    from tests.test_monitor_cumulative_controls import browser_page
    with browser_page(390) as (page, response, errors):
        html, stale = page.evaluate("""() => {
          const rows=[0,0,0,null,2].map((q,i)=>({
            number:String(i),name:'<img src=x>',unit:'шт',fact_quantity:q,
            review_window:{finish:'2026-03-0'+(i+1)},comments:{start:'Срок на сверке'}
          }));
          const cut={cut:'2026-03-02',source:'ks2'};
          return [contractCalendarReviewHtml(rows,cut,cut),
                  contractCalendarReviewHtml(rows,cut,{...cut,cut:'2026-03-01'})];
        }""")
        assert 'срок по графику прошёл (1)' in html and 'срок сегодня или позже (2)' in html
        assert 'Нет данных об объёме (1)' in html and 'Есть объём по КС (1)' in html
        assert html.count('КС-2 · 0 шт') == 3 and 'КС-2 · 2 шт' in html
        assert '<img' not in html and not errors
        assert 'КС-2' not in stale and 'Ноль по КС' not in stale
