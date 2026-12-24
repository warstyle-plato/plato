"""Admission and factual dates are independent for late and batched statements."""
import copy
import datetime as dt

import pytest

import developaid_cumulative_progress as progress
import developaid_schedule_gpr_physical as physical
from test_gpr_statement_observations import CUT, PROJECT, config, history, snapshot, source


def dated(admission, fact, done=40, *, token='b', sha='e'):
    value = snapshot(admission, done, token=token)
    value['fact_date'] = fact
    value['ledgers'][0]['file_sha256'] = sha*64
    return value


def evaluate_sources(monkeypatch, snapshots, configuration=None, tasks=None, cut=CUT):
    history(monkeypatch, snapshots)
    current = snapshots[-1]
    views = progress.quantity_views(current, cut)
    index = progress.observation_index(PROJECT, cut, current, [v['position_key'] for v in views.values()])
    return views, index, physical.evaluate(tasks or source(), current, configuration or config(), cut, observation_index=index)


def test_late_statement_progress_and_pace_use_fact_not_admission_and_preserve_historical_cut(monkeypatch):
    old = snapshot('2026-10-01', 20, token='c')
    current = dated(CUT, '2026-10-25')
    before = copy.deepcopy(current)
    views,index,model = evaluate_sources(monkeypatch, [old,current])
    view = views['0:0']
    assert view['source']['source_date'] == '2026-10-25'
    assert view['source']['snapshot_id'] == current['snapshot_id']
    assert view['source_admission_date'] == CUT
    task, = model['tasks']
    assert task['progress_date'] == '2026-10-25'
    component, = task['components']
    assert component['admission_date'] == CUT and component['observation_date'] == '2026-10-25'
    assert component['rate_per_day'] == pytest.approx(20/24)
    assert task['forecast_finish'] == '2027-01-17'
    point = task['observation_history']['points'][-1]
    assert point['date']=='2026-10-25' and point['admission_date']==CUT and point['snapshot_id']==current['snapshot_id']
    # The source was not visible on its fact day or any cut before admission.
    assert progress.quantity_views(current, '2026-10-30') == {}
    assert progress.observation_index(PROJECT, '2026-10-30', current, [view['position_key']]) == []
    earlier = physical.evaluate(source(), current, config(), '2026-10-30')['tasks'][0]
    assert earlier['progress'] is None and not earlier['known']
    assert current == before


def mixed(admission=CUT, *, old=False):
    a = dated(admission, '2026-10-01' if old else '2026-10-25', 20 if old else 40,
              token='c' if old else 'b', sha='d' if old else 'e')
    b = copy.deepcopy(a['ledgers'][0]); b['contract']='B-2'; b['file_sha256']='f'*64 if not old else 'a'*64
    a['ledgers'].append(b)
    a.pop('fact_date')
    a['fact_dates']={a['ledgers'][0]['file_sha256']:'2026-10-01' if old else '2026-10-25',
                     b['file_sha256']:'2026-10-01' if old else '2026-10-30'}
    for ledger in a['ledgers']:
        row=ledger['items'][0]; row.update(planned_work_amount=1000,planned_cost_split=True,planned_work_amount_basis='without_vat')
    return a


def test_mixed_fact_batch_preserves_per_contract_quantity_dates_and_does_not_invent_weighted_point(monkeypatch):
    old=mixed('2026-10-01',old=True);current=mixed()
    cfg=config()
    cfg['tasks'].append(dict(task_id='2',mode='quantities',scope_confirmed=True,actual_finish=''))
    cfg['components'].append(dict(component_id='Вторая работа',task_id='2',item_ids=['1:0']))
    model_source=source()
    model_source['tasks']['2']=dict(model_source['tasks']['1'],task_id='2')
    views,index,model=evaluate_sources(monkeypatch,[old,current],cfg,model_source)
    assert [(v['source']['source_date'],v['source_admission_date']) for v in views.values()]==[
        ('2026-10-25',CUT),('2026-10-30',CUT)]
    assert [t['progress_date'] for t in model['tasks']]==['2026-10-25','2026-10-30']
    assert [t['components'][0]['rate_per_day'] for t in model['tasks']]==pytest.approx([20/24,20/29])
    assert [t['observation_history']['points'][-1]['date'] for t in model['tasks']]==['2026-10-25','2026-10-30']
    cfg['tasks']=cfg['tasks'][:1]
    cfg['components'][1]['task_id']='1'
    task=physical.evaluate(source(),current,cfg,CUT,observation_index=index)['tasks'][0]
    assert task['quantity_metric']['ratio']==pytest.approx(.4)
    assert task['fact_date_range']==['2026-10-25','2026-10-30']
    assert task['progress'] is None and task['progress_date'] is None and not task['known']
    assert task['forecast_finish'] is None and task['observation_history']['state']=='mixed_dates'


@pytest.mark.parametrize('current_done,expected_state',[(40,'growing'),(45,'requires_reconciliation')])
def test_same_fact_date_repeated_admission_is_not_second_observation_and_conflict_is_review(monkeypatch,current_done,expected_state):
    old=snapshot('2026-10-01',20,token='c')
    first=dated('2026-11-01','2026-10-25',40,token='d',sha='a')
    current=dated(CUT,'2026-10-25',current_done,token='b',sha='e')
    _,_,model=evaluate_sources(monkeypatch,[old,first,current])
    task=model['tasks'][0]
    observed=task['observation_history']
    assert observed['state']==expected_state
    if current_done==40:
        assert len(observed['points'])==2
        assert observed['points'][-1]['admission_date']==CUT
        assert task['components'][0]['rate_per_day']==pytest.approx(20/24)
    else:
        assert observed['conflicting_fact_dates']==['2026-10-25']
        assert task['requires_reconciliation'] and task['forecast_finish'] is None
        assert not model['seeds'] and not observed['forecast_eligible']


def test_unrelated_admission_does_not_become_a_gap_in_the_other_contract_fact_timeline(monkeypatch):
    old=snapshot('2026-10-01',20,token='c')
    unrelated=dated('2026-10-18','2026-10-15',30,token='d',sha='a')
    unrelated['ledgers'][0]['contract']='B-2'
    current=dated(CUT,'2026-10-25',40)
    _,_,model=evaluate_sources(monkeypatch,[old,unrelated,current])
    task=model['tasks'][0]
    assert task['observation_history']['forecast_eligible']
    assert task['components'][0]['rate_per_day']==pytest.approx(20/24)


def test_missing_fact_date_for_a_mixed_original_fails_closed():
    current=mixed()
    current['fact_dates'].pop(current['ledgers'][0]['file_sha256'])
    with pytest.raises(progress.ledgers.LedgerProblem):
        progress.quantity_views(current,CUT)
