import math
import pytest
from datetime import date
from developaid_schedule_weighted_forecast import calculate

def row(id,weight,start,end,progress,group='СМР',fact='2027-02-01'):
    return dict(id=id,weight=weight,start=start,end=end,progress=progress,
                source_date=fact,origin='weekly_gpr',object='K1',group=group)

def test_completed_row_does_not_spend_earned_weight_of_future_row():
    rows=[row('A',1,'2027-01-01','2027-07-01',1),
          row('B',1,'2027-06-01','2027-07-01',0)]
    for target,pct in [('2027-02-01',.5),('2027-02-27',.5),('2027-05-31',.5),
                       ('2027-06-01',.5),('2027-06-16',.75),('2027-07-01',1)]:
        result=calculate(rows,'2027-02-01',target=target)
        assert result['fact']==pytest.approx(.5)
        assert result['finish']=='2027-07-01'
        assert result['at_target']==pytest.approx(pct)
        assert result['groups'][0]['plan_finish']=='2027-07-01'

def test_distinct_rows_remain_parallel_and_actual_is_not_reallocated():
    rows=[row('A',3,'2027-01-01','2027-03-02',.5),
          row('B',1,'2027-02-01','2027-04-02',0)]
    result=calculate(rows,'2027-02-01',target='2027-03-03')
    # A's 30 remaining days and B's 60 remaining days run concurrently.
    assert result['finish']=='2027-04-02'
    assert result['at_target']==pytest.approx(.875)

def test_late_unstarted_row_cannot_inherit_completed_predecessors_progress():
    rows=[row('done',9,'2026-01-01','2027-02-01',1),
          row('late',1,'2026-12-01','2027-01-30',0)]
    result=calculate(rows,'2027-02-01',target='2027-03-03')
    assert result['finish']=='2027-04-02'
    assert result['at_target']==pytest.approx(.95)

def test_future_row_with_early_measured_fact_retains_fact_but_no_extra_before_start():
    rows=[row('A',1,'2027-01-01','2027-07-01',1),
          row('B',1,'2027-06-01','2027-07-01',.2)]
    result=calculate(rows,'2027-02-01',target='2027-05-31')
    assert result['at_target']==pytest.approx(.6)
    assert result['finish']=='2027-06-25'

def test_completed_row_rate_does_not_accelerate_unstarted_future_work():
    rows=[row('A',1,'2027-01-01','2027-07-01',1),
          row('B',1,'2027-06-01','2027-07-01',0)]
    history={'A':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),1,'weekly_gpr')],
             'B':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),0,'weekly_gpr')]}
    result=calculate(rows,'2027-02-01',history=history,target='2027-05-31')
    assert result['finish']=='2027-07-01' and result['at_target']==pytest.approx(.5)
    assert result['calibrated_finish'] is None
    assert result['calibration_state']=='unavailable'
    assert result['calibration_required_weight']==1 and result['calibration_known_weight']==0
    group=result['groups'][0]
    assert group['calibrated_rate'] is None
    assert group['calibration_rows']==[dict(id='B', weight=1, rate=None,
        window=['2027-01-01','2027-02-01'], finish=None, reason='insufficient_own_plan_increment')]


def test_stalled_work_does_not_borrow_own_peer_rate():
    rows=[row('fast',3,'2027-01-01','2027-03-02',.5),
          row('stalled',1,'2027-01-01','2027-04-02',0)]
    history={'fast':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),.5,'weekly_gpr')],
             'stalled':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),0,'weekly_gpr')]}
    result=calculate(rows,'2027-02-01',history=history,target='2027-03-03')
    assert result['calibrated_finish'] is None and result['calibration_state']=='partial'
    assert result['known_weight']==4 and result['calibration_required_weight']==4
    assert result['calibration_known_weight']==4 and result['calibration_forecastable_weight']==3
    rows={r['id']:r for r in result['groups'][0]['calibration_rows']}
    assert rows['fast']['finish'] and rows['stalled']['rate']==0
    assert rows['stalled']['reason']=='stalled' and rows['stalled']['finish'] is None


def test_distinct_qualified_rates_calibrate_each_own_remaining_work():
    rows=[row('fast',3,'2027-01-01','2027-03-02',.5),
          row('slow',1,'2027-01-01','2027-03-02',.25)]
    history={'fast':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),.5,'weekly_gpr')],
             'slow':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),.25,'weekly_gpr')]}
    result=calculate(rows,'2027-02-01',history=history)
    group=result['groups'][0]
    assert result['calibration_state']=='complete' and result['calibration_forecastable_weight']==4
    assert group['calibrated_rate'] is None
    by_id={r['id']:r for r in group['calibration_rows']}
    assert by_id['fast']['finish']=='2027-03-04'
    assert by_id['slow']['finish']=='2027-05-05'
    assert result['calibrated_finish']=='2027-05-05'


def test_tiny_positive_measured_rate_safely_outside_horizon():
    r=row('tiny',1,'2027-01-01','2027-02-01',5e-324)
    hist={'tiny':[(date(2027,1,1),0,'weekly_gpr'),(date(2027,2,1),5e-324,'weekly_gpr')]}
    result=calculate([r],'2027-02-01',history=hist)
    assert result['finish']=='2027-03-04' and result['calibrated_finish'] is None
    diagnostic=result['groups'][0]['calibration_rows'][0]
    assert diagnostic['rate']==5e-324 and diagnostic['reason']=='outside_forecast_horizon'
    assert result['calibration_known_weight']==1 and result['calibration_forecastable_weight']==0

def test_instant_milestone_is_not_division_by_zero():
    r=row('M',1,'2027-06-01','2027-06-01',0)
    assert calculate([r],'2027-02-01',target='2027-05-31')['at_target']==0
    assert calculate([r],'2027-02-01',target='2027-06-02')['at_target']==1

def test_no_fictional_completion_date_for_all_confirmed_finished():
    rows=[row('A',1,'2027-01-01','2027-07-01',1),
          row('B',1,'2027-06-01','2027-07-01',1)]
    result=calculate(rows,'2027-02-01',target='2027-03-01')
    assert result['fact']==1 and result['at_target']==1
    assert result['finish'] is None and result['calibrated_finish'] is None

def test_past_target_never_backfilled_and_bad_calendar_gap():
    rows=[row('A',1,'2027-01-01','2027-07-01',1),
          row('bad',1,'2027-06-01','2027-05-01',0),
          row('missing',None,'2027-06-01','2027-07-01',0)]
    result=calculate(rows,'2027-02-01',target='2027-01-31')
    assert result['target'] is None and result['at_target'] is None
    assert result['state']=='partial' and result['weight_coverage']==.5
    assert {g['reason'] for g in result['gaps']}=={'invalid_calendar','no_positive_weight'}

def test_unbounded_row_prevents_false_project_completion():
    rows=[row('A',1,'9999-12-29','9999-12-30',0,fact='9999-12-30'),
          row('B',1,'9999-12-30','9999-12-31',0,fact='9999-12-30'),
          row('late',1,'9999-01-01','9999-12-31',0,group='other',fact='9999-12-30')]
    result=calculate(rows,'9999-12-30',target='9999-12-31')
    assert result['finish'] is None
    assert result['at_target']<1

def test_zero_day_milestone_has_conservative_single_day_residual():
    r=row('M',1,'2027-06-01','2027-06-01',0)
    result=calculate([r],'2027-02-01',target='2027-06-01')
    assert result['finish']=='2027-06-02' and result['at_target']==0
    assert calculate([r],'2027-02-01',target='2027-06-02')['at_target']==1


def test_missing_classification_kept_as_known_weight_gap():
    from developaid_schedule_weighted_forecast import from_readiness
    state=dict(profile_state='active',profile_revision=1,source_sha256='a',cut='2026-12-17',
        weighted_calendar_weights={'ref':40,'amb':60},forecast_identity=dict(source_sha256='a',remaining_ids={'ref':'work','amb':'unknown'}),
        project=dict(coverage=40),full_scope_confirmed=True,forecast_scope={'amb':{'status':'gap'}})
    rows=[dict(id='work',construction_work=True,plan_start='2026-12-17',plan_finish='2027-03-20',
                display_progress=dict(value=0,date='2026-12-17'),object='К3',section='ВИС'),
          dict(id='unknown',construction_work=None,plan_start='2026-12-17',plan_finish='2027-03-20',
                display_progress=dict(value=0,date='2026-12-17'))]
    result=from_readiness(state,rows,{},'2027-03-20')
    assert result['total_mapped_weight']==100 and result['weight_coverage']==.4 and result['state']=='partial'
    assert result['gaps']==[dict(id='unknown',reason='unclassified_construction')]
    assert result['calibration_unmapped_weight']==60
    assert '40,0% заданного веса' in result['note'] and 'от известного веса' in result['note']
    assert '1 работ' in result['note']
    assert result['calibrated_finish'] is None
    rows[1]['construction_work']=False
    excluded=from_readiness(state,rows,{},'2027-03-20')
    assert excluded['total_mapped_weight']==40 and excluded['weight_coverage']==1


def test_own_measurement_before_cut_ignores_future_and_stale_or_mismatched_history():
    r=row('A',1,'2026-12-01','2027-04-01',.4,fact='2027-01-20')
    cut='2027-02-01'
    qualified=[(date(2026,12,20),.1,'weekly_gpr'),(date(2027,1,20),.4,'weekly_gpr')]
    current=calculate([r],cut,history={'A':qualified},target='2027-03-01')
    future=calculate([r],cut,history={'A':qualified+[(date(2027,2,2),1,'weekly_gpr')]},target='2027-03-01')
    assert current==future and current['calibrated_finish'] is not None
    assert current['groups'][0]['calibration_rows'][0]['window']==['2026-12-20','2027-01-20']
    for points, reason in [([(date(2026,11,15),.1,'weekly_gpr'),(date(2026,12,1),.4,'weekly_gpr')], 'insufficient_recent_history'),
                           ([(date(2026,12,20),.1,'weekly_gpr'),(date(2027,1,19),.4,'weekly_gpr')], 'history_fact_mismatch'),
                           ([(date(2026,12,20),.1,'weekly_gpr'),(date(2027,1,20),.3,'weekly_gpr')], 'history_fact_mismatch')]:
        result=calculate([r],cut,history={'A':points},target='2027-03-01')
        assert result['finish']==current['finish'] and result['at_target']==current['at_target']
        assert result['known_weight']==1 and result['calibrated_finish'] is None
        assert result['groups'][0]['calibration_rows'][0]['reason']==reason
    # Stale current fact itself is not a qualified weighted calendar input.
    stale=calculate([dict(r,source_date='2026-12-01')],cut,history={'A':qualified})
    assert stale['state']=='unavailable' and stale['gaps']==[dict(id='A',reason='unqualified_fact')]
