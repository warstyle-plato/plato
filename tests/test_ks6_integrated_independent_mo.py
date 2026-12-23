import copy
import datetime as dt
import pytest
import developaid_schedule_gpr_physical as physical
import developaid_cumulative_progress as progress
from test_schedule_scope_revoke import archive, ledger, work, config, put, site, save, journal, PROJECT, OLD_DAY, TODAY, OLD_ID, NEW_ID

def with_facts(value, dates):
    assert len(value['ledgers']) == len(dates)
    value['taken_at']=value['snapshot_id'][:10]
    value['fact_dates']={}
    for i, (book, day) in enumerate(zip(value['ledgers'], dates)):
        book['file_sha256'] = str(i+1)*64
        value['fact_dates'][book['file_sha256']]=day
        for line in book['items']:
            line['periods'][0]['date_end']=day
    return value

def test_missing_late_fact_keeps_prior_only_evidence_and_no_historical_lookahead(site, monkeypatch):
    old=with_facts(archive(OLD_ID,[ledger([work('Монтаж','1',done=50)]),
                    ledger([work('Монтаж участка','2',done=40)],contract='Д-2')]),
                    ['2026-10-25','2026-10-30'])
    put(site,old)
    cfg=config()
    cfg['components'].append({'task_id':'1','component_id':'Участок','item_ids':['1:0']})
    save(OLD_DAY,cfg)
    before=journal(site)
    partial=with_facts(archive(NEW_ID,[ledger([work('Монтаж','1',done=70)])]),['2026-11-08'])
    put(site,old,partial)
    live=physical.catalog(PROJECT,TODAY)
    assert live['configuration']['components']==cfg['components'][:1]
    prior,=live['binding_prior_only_evidence']
    assert prior['snapshot_id']==OLD_ID
    assert prior['source_admission_date']=='2026-11-06'
    assert prior['observation_date']=='2026-10-30'
    assert prior['current_forecast'] is None
    assert live['model']['tasks'][0]['progress'] is None
    assert '1' not in live['model']['seeds']
    assert progress.quantity_views(partial,'2026-11-08')=={}
    assert journal(site)==before
    put(site,old)
    earlier=physical.catalog(PROJECT,OLD_DAY)
    assert earlier['configuration']==cfg

def test_partial_revoke_is_not_revived_by_same_day_archive_rollback(site,monkeypatch):
    old=archive(OLD_ID,[ledger([work('Монтаж','1',done=100)])])
    put(site,old)
    cfg=config()
    save(OLD_DAY,cfg)
    archive_a=archive(NEW_ID,[ledger([work('Монтаж','1',done=100)])])
    put(site,old,archive_a)
    monkeypatch.setattr(physical,'_now',lambda:dt.datetime(2026,11,9,10,tzinfo=dt.timezone.utc))
    save(TODAY,cfg)
    archive_b=archive(TODAY+'-'+'d'*64,[ledger([work('Кровля','1')],contract='Д-2')])
    put(site,old,archive_a,archive_b)
    monkeypatch.setattr(physical,'_now',lambda:dt.datetime(2026,11,9,11,tzinfo=dt.timezone.utc))
    # Owner explicitly removes the first mapped task but keeps the second planned-duration task.
    revoked=dict(cfg,tasks=cfg['tasks'][1:],components=[],note='Явно отозвана привязка работы 1.')
    save(TODAY,revoked)
    before=journal(site)
    put(site,old,archive_b,archive_a)
    state=physical.catalog(PROJECT,TODAY)
    assert not any(c['task_id']=='1' for c in state['configuration']['components'])
    assert not any(t['task_id']=='1' for t in state['configuration']['tasks'])
    assert '1' not in state['model']['seeds']
    assert journal(site)==before

@pytest.mark.parametrize('replace', [False, True])
def test_hidden_pending_origin_is_not_revived_after_explicit_task_revoke_or_replacement(site,monkeypatch,replace):
    old=archive(OLD_ID,[ledger([work('Монтаж','1',done=100)])])
    put(site,old)
    cfg=config()
    save(OLD_DAY,cfg)
    history=physical.catalog(PROJECT,OLD_DAY)
    partial=archive(NEW_ID,[ledger([work('Монтаж замена','1',done=30)],contract='Д-2')])
    put(site,old,partial)
    monkeypatch.setattr(physical,'_now',lambda:dt.datetime(2026,11,9,10,tzinfo=dt.timezone.utc))
    draft=physical.catalog(PROJECT,TODAY)
    assert draft['binding_pending_origins']
    save(TODAY,draft['configuration'])
    assert physical.catalog(PROJECT,TODAY)['binding_pending_origins']
    monkeypatch.setattr(physical,'_now',lambda:dt.datetime(2026,11,9,11,tzinfo=dt.timezone.utc))
    if replace:
        replacement=dict(cfg,tasks=[dict(cfg['tasks'][0],scope_confirmed=False),cfg['tasks'][1]],
                         components=[{'task_id':'1','component_id':'Монтаж','item_ids':['0:0']}])
    else:
        replacement=dict(cfg,tasks=cfg['tasks'][1:],components=[])
    save(TODAY,replacement)
    saved=physical.catalog(PROJECT,TODAY)
    assert not saved['binding_pending_origins']
    returned=archive(TODAY+'-'+'e'*64,[ledger([work('Монтаж','1',done=100)]),
                                        ledger([work('Монтаж замена','1',done=30)],contract='Д-2')])
    put(site,old,partial,returned)
    state=physical.catalog(PROJECT,TODAY)
    if replace:
        assert state['configuration']['components']==[{'task_id':'1','component_id':'Монтаж','item_ids':['1:0']}]
    else:
        assert not state['configuration']['components']
        assert not any(t['task_id']=='1' for t in state['configuration']['tasks'])
    assert not state['binding_pending_origins']
    assert '1' not in state['model']['seeds']
    assert not any(f['source_task_id']=='1' for f in state['model']['completed_facts']['qualified_task_completions'])
    put(site,old)
    earlier=physical.catalog(PROJECT,OLD_DAY)
    assert earlier['configuration']==history['configuration']
    assert earlier['model']['completed_facts']==history['model']['completed_facts']
