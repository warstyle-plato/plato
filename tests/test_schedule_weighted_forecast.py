from datetime import date
import pytest
from developaid_schedule_weighted_forecast import calculate, from_readiness


def row(id, weight, start, end, progress, fact='2026-12-17', group='Фасады'):
    return dict(id=id,weight=weight,start=start,end=end,progress=progress,source_date=fact,
                origin='weekly_gpr',object='Корпус 3',group=group)


def test_calendar_is_weighted_and_parallel_not_linear_portfolio_extrapolation():
    # The long early work carries a majority of the weight. The later two
    # fronts overlap each other and increase production capacity.
    rows=[row('early',60,'2026-09-01','2026-12-17',1),
          row('late-a',20,'2026-12-17','2027-03-17',0),
          row('late-b',20,'2026-12-17','2027-03-17',0)]
    result=calculate(rows,'2026-12-17',target='2027-03-17')
    assert result['fact']==pytest.approx(.6)
    assert result['finish']=='2027-03-17'
    assert result['at_target']==pytest.approx(1)
    assert result['groups'][0]['plan']==pytest.approx(.6)


def test_water_ahead_of_calendar_even_with_stalled_measured_rate():
    r=row('water',18,'2026-09-20','2027-03-20',.57,group='ВИС')
    hist={'water':[(date(2026,11,19),.57,'weekly_gpr'),(date(2026,12,17),.57,'weekly_gpr')]}
    result=calculate([r],'2026-12-17',history=hist,target='2027-03-20')
    assert result['plan']==pytest.approx(88/181)
    assert result['fact']==pytest.approx(.57)
    assert result['finish']=='2027-03-05'
    assert result['groups'][0]['calibrated_rate']==0
    assert result['calibrated_finish'] is None


def test_future_stage_does_not_start_early_or_use_historical_slow_group():
    r=row('future',5,'2027-02-25','2027-07-31',0)
    result=calculate([r],'2026-12-17',target='2027-02-01')
    assert result['finish']=='2027-07-31'
    assert result['at_target']==0


def test_overdue_scope_is_retimed_without_rewriting_original_plan():
    r=row('late',100,'2026-09-08','2026-12-17',.2)
    result=calculate([r],'2026-12-17',target='2027-03-07')
    assert result['plan']==1 and result['fact']==pytest.approx(.2)
    assert result['groups'][0]['plan_finish']=='2026-12-17'
    assert result['finish']=='2027-03-07'
    assert result['at_target']==pytest.approx(1)
    # A remaining 10% in the old calendar is not the entire 80% backlog.
    r=row('late',100,'2026-09-18','2026-12-27',.2)
    result=calculate([r],'2026-12-17')
    assert result['plan']==pytest.approx(.9)
    assert result['finish']=='2027-03-07'


def test_no_missing_weights_or_wrong_dates_silently_counted():
    rows=[row('good',5,'2026-10-01','2027-04-01',.5),
          row('bad-date',2,'2026-10-01','2027-06-31',.2),
          row('unknown-weight',None,'2026-10-01','2027-04-01',0)]
    result=calculate(rows,'2026-12-17')
    assert result['state']=='partial'
    assert result['weight_coverage']==pytest.approx(5/7)
    assert {g['reason'] for g in result['gaps']}=={'invalid_calendar','no_positive_weight'}


def test_readiness_identity_and_weights_are_required_and_pir_excluded():
    state=dict(profile_state='active',profile_revision=1,source_sha256='a',cut='2026-12-17',
               weighted_calendar_weights={'ref':40,'pir':60},forecast_identity=dict(source_sha256='a',remaining_ids={'ref':'work','pir':'project'}),project=dict(coverage=88))
    rows=[dict(id='work',construction_work=True,plan_start='2026-09-20',plan_finish='2027-03-20',display_progress=dict(value=.57,date='2026-12-17'),object='К3',section='ВИС'),
          dict(id='project',construction_work=False,plan_start='2026-01-01',plan_finish='2028-03-20',display_progress=dict(value=0,date='2026-12-17'))]
    result=from_readiness(state,rows,{},'2027-09-30')
    assert result['known_weight']==40
    assert result['finish']=='2027-03-05'
    assert result['state']=='partial' and result['readiness_weight_coverage']==88
    assert from_readiness(dict(state,weighted_calendar_weights={}),rows,{}) is None
    assert from_readiness(dict(state,source_sha256='b'),rows,{}) is None


def test_full_scope_confirmed_outside_work_is_counted_only_with_qualified_construction_fact():
    from developaid_schedule_readiness import model
    cut = '2026-12-17'
    full = {
        'done': dict(id='done', construction_work=True, object='К3', section='Фасады',
                     start=date(2026, 9, 1), finish=date(2026, 12, 17)),
        'left': dict(id='left', construction_work=True, object='К3', section='Фасады',
                     start=date(2026, 12, 17), finish=date(2027, 3, 17)),
    }
    profile = dict(full_scope_confirmed=True, remaining_source_sha256='a', full_source_sha256='b',
                   effective_from=cut, scope_kind='construction', basis='estimated_elements',
                   label='Confirmed', source_reference='Source', included_ids=['done', 'left'],
                   excluded_ids=[], outside_completed_ids=['done'],
                   crosswalk=[dict(full_id='left', remaining_id='r')],
                   weights=[dict(full_id='done', value=60), dict(full_id='left', value=40)])
    facts = {'works': {'r': dict(primary=dict(value=0, date=cut))}}
    state = model(facts, cut=cut, baseline_scope='remaining_work', source_sha256='a',
                  profile=profile, full_rows=full)
    rows = [dict(id='r', construction_work=True, object='К3', section='Фасады',
                 plan_start=cut, plan_finish='2027-03-17', display_progress=dict(value=0, date=cut))]
    assert state['project']['progress']==pytest.approx(.6)
    result = from_readiness(state, rows, {}, '2027-03-17')
    assert result['fact']==pytest.approx(.6)
    assert result['at_target']==pytest.approx(1)
    assert result['weight_coverage']==pytest.approx(1)
    assert result['finish']=='2027-03-17'
    # Unknown construction classification is a gap; known nonconstruction is
    # excluded, and a contradicted outside completion cannot become a fact.
    outside = state['weighted_calendar_outside']['done']
    for value, blocked in [(None, False), (True, True)]:
        row = dict(outside, construction_work=value, display_progress=dict(
            value=None if blocked else 1, date=cut, requires_reconciliation=blocked))
        partial = from_readiness(dict(state, weighted_calendar_outside={'done': row}),
                                 rows, {}, '2027-03-17')
        assert partial['state']=='partial'
        assert partial['fact']==0 and partial['weight_coverage']==pytest.approx(.4)
        assert '40,0% заданного веса' in partial['note']
        assert 'от известного веса' in partial['note']
    excluded = from_readiness(dict(state, weighted_calendar_outside={'done':
                                  dict(outside, construction_work=False)}), rows, {}, '2027-03-17')
    assert excluded['weight_coverage']==pytest.approx(1)
    assert excluded['known_weight']==40


def test_monitor_weighted_tile_not_gated_by_old_finish_and_stale_bindings_rejected():
    # Exercise the actual embedded renderer and source/profile checks in JS.
    # This runs without a browser installation, with only external rendering
    # helpers stubbed. Full browser Monitor checks run separately.
    from pathlib import Path
    import shutil
    import subprocess
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is not available')
    source = (Path(__file__).resolve().parents[1] / 'developaid_monitor_page.py').read_text(encoding='utf-8')
    functions = 'function canonicalWorkState(v){' + source.split(
        'function canonicalWorkState(v){', 1)[1].split('function canonicalWorkHeadline(v){', 1)[0]
    harness = r"""
const assert=require('node:assert/strict'),cut='2026-12-17',sha='a'.repeat(64);
const $=()=>({value:cut}),gprWhyEvidence=()=>true,gprCalendarProjection=v=>v.calendar;
const toDate=x=>typeof x==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(x);
const dt=x=>x,pct=x=>String(x*100)+'%',esc=x=>String(x||'');
const kpi=(title,value,note)=>'<div class="kpi">'+title+' '+value+' '+note+'</div>';
function fixture(finish=null){
 const project={work_ids:[],progress:.4,coverage:100,forecast:{finish,comparison_plan_finish:null,delta_days:null}};
 const summary={progress:.4,coverage:100,plan_finish:null,finish,delta_days:null,cut,source_sha256:sha,
   weighted_construction_forecast:{cut,source_sha256:sha,profile_revision:3,finish:'2027-10-25',note:'условно',target:'2027-09-30',at_target:.979,known_weight:100,groups:[{object:'Корпус 3',group:'ВИС',weight:10,at_target:.79,finish:'2027-10-25',earned_date:'2026-10-01',plan_finish:'2027-08-01'}]}};
 const forecast={schema:1,basis:'gpr_work_forecast',cut,source_sha256:sha,state:'partial',
   profile_state:'active',profile_revision:3,profile_sha256:'p',profile_effective_from:cut,
   project,summary,source_order:[],ordered_members:[]};
 return {cut,calendar:{},schedule:{cut,approved_plan:{source_sha256:sha},rows:[],work_forecast:forecast,
   readiness:{cut,source_sha256:sha,profile_state:'active',profile_revision:3,profile_sha256:'p',
   profile_effective_from:cut,project}}};
}
const tile='Взвешенный прогноз СМР (условный)';
let v=fixture();
assert.ok(canonicalWorkKpis(v).includes(tile) && canonicalWorkKpis(v).includes('2027-10-25'));
assert.ok(canonicalWorkKpis(v).includes('Не определена'));
v=fixture('2029-05-17'); assert.ok(canonicalWorkKpis(v).includes(tile)&&canonicalWorkKpis(v).includes('2029-05-17'));
assert.ok(canonicalWorkKpis(v).includes('id="gprProjectAssessment">'+tile));
assert.ok(canonicalWorkKpis(v).includes('Поздний риск отдельных работ'));
assert.ok(canonicalWorkKpis(v).includes('Последняя группа сценария: Корпус 3 / ВИС'));
for(const [field,value] of [['cut','2026-11-19'],['source_sha256','b'.repeat(64)],['profile_revision',2]]) {
 v=fixture();v.schedule.work_forecast.summary.weighted_construction_forecast[field]=value;
 assert.ok(!canonicalWorkKpis(v).includes(tile));
}
v=fixture();v.schedule.approved_plan.source_sha256='b'.repeat(64);assert.ok(!canonicalWorkKpis(v).includes(tile));
v=fixture();v.calendar=null;assert.ok(!canonicalWorkKpis(v).includes(tile));
v=fixture();v.schedule.work_forecast.project.forecast.complete=true;
assert.ok(canonicalWorkKpis(v).includes('Отмечены выполненными')&&!canonicalWorkKpis(v).includes(tile));
"""
    result = subprocess.run([node, '-'], input=functions+harness, text=True, capture_output=True)
    assert result.returncode==0, result.stderr
