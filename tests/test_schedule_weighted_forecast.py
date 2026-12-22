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
