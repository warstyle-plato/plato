"""Weekly discovery owns metadata only; native source decisions stay untouched."""
import copy
import fcntl
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import threading

import pytest

import developaid_contract_disk_source as disk
import developaid_contract_disk_weekly as weekly
import developaid_monitor as monitor
import developaid_management_report_jobs as jobs
from tests.test_contract_disk_source import Client, source, URL

PROJECT='Fixture'
START=1800000000.0


@pytest.fixture
def setup(monkeypatch,tmp_path):
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    monitor._project_dir(PROJECT)
    secret=['synthetic-weekly-owner']
    epoch=lambda binding:weekly.authorization_epoch(secret[0],binding)
    for name in ('scan','stage','apply','rows','native_hashes'):
        monkeypatch.setattr(disk,name,lambda *a,**k:pytest.fail('native intake invoked by weekly'))
    yield epoch,secret,tmp_path
    assert weekly.stop_worker(timeout=2)


def configured(setup,enabled=True,**kw):
    epoch,_,_=setup
    return weekly.configure(PROJECT,URL,enabled,'',epoch=epoch,now=START,**kw)


def status(setup):
    return weekly.view(PROJECT,epoch=setup[0])


def run(setup,files=None,now=START+weekly.INTERVAL,**kw):
    return weekly.run_due(epoch=setup[0],now=now,client_factory=lambda:Client(source()if files is None else files),**kw)


def test_due_interval_success_and_unchanged_pending_are_durable(setup):
    first=configured(setup)
    assert first['last_success_at']is None and first['next_check_at']==weekly._stamp(START+weekly.INTERVAL)
    assert run(setup,now=START+weekly.INTERVAL-1)=={'checked':0}
    assert run(setup)=={'checked':1}
    baseline=status(setup)
    assert baseline['baseline']=='first'and len(baseline['pending'])==len(baseline['files'])==1
    assert baseline['pending'][0]['kind']=='baseline'
    assert not {'id','revision','stage_token','contract_id','row_guard'}&baseline.keys()
    assert all(not {'id','contract_id','row_guard','status'}&x.keys()for x in baseline['files'])
    assert run(setup,now=START+2*weekly.INTERVAL)=={'checked':1}
    later=status(setup)
    assert later['baseline']=='comparable'and later['pending'][0]['observation_id']==baseline['pending'][0]['observation_id']
    assert len(list((monitor._project_dir(PROJECT)/'.contract_disk_sources/weekly/manifests').glob('*.json')))==1
    assert not (monitor._project_dir(PROJECT)/'.contract_disk_sources/latest.json').exists()
    assert not (monitor._project_dir(PROJECT)/'.contract_disk_sources/catalogs').exists()


def test_explicit_ack_then_unchanged_week_does_not_resurrect_observations(setup):
    configured(setup);run(setup);before=status(setup)
    weekly.acknowledge(PROJECT,before['config_revision'],before['pending_revision'],
        [x['observation_id']for x in before['pending']],epoch=setup[0])
    run(setup,now=START+2*weekly.INTERVAL)
    assert status(setup)['pending']==[]


def test_changed_and_missing_versions_accumulate_without_source_removal(setup):
    retained={'/Юрист/Учебный подрядчик/A-12/Договор/retained.pdf':b'retained'}
    configured(setup);run(setup,dict(source(b'old'),**retained))
    run(setup,dict(source(b'new'),**retained),now=START+2*weekly.INTERVAL)
    view=status(setup)
    assert {x['kind']for x in view['pending']}=={'baseline','modified'}
    assert len(view['files'])==2
    run(setup,retained,now=START+3*weekly.INTERVAL)
    missing=status(setup)
    assert len(missing['files'])==1 and any(x['kind']=='missing'for x in missing['pending'])
    assert len(missing['pending'])==4


def test_url_switch_off_and_reenable_preserve_prior_pending(setup):
    configured(setup);run(setup);before=status(setup)
    off=weekly.configure(PROJECT,URL,False,before['config_revision'],epoch=setup[0],now=START+weekly.INTERVAL+1)
    assert off['pending']==before['pending']and off['next_check_at']is None
    assert run(setup,now=START+10*weekly.INTERVAL)=={'checked':0}
    new=weekly.configure(PROJECT,'https://disk.360.yandex.ru/d/new-fixture',True,off['config_revision'],epoch=setup[0],now=START+weekly.INTERVAL+2)
    assert new['source']=='https://disk.yandex.ru/d/new-fixture'and new['pending']==before['pending']
    assert new['last_success_at']is None
    assert run(setup,now=START+2*weekly.INTERVAL+2)=={'checked':1}
    assert len(status(setup)['pending'])==2


def test_epoch_rotation_latches_pause_even_after_old_key_restored(setup):
    configured(setup);epoch,secret,_=setup
    original=secret[0];secret[0]='different-synthetic-key'
    assert status(setup)['status']=='auth_paused'
    secret[0]=original
    assert run(setup)=={'checked':0}and status(setup)['status']=='auth_paused'
    old=status(setup)
    updated=weekly.configure(PROJECT,URL,True,old['config_revision'],epoch=epoch,now=START+5)
    assert updated['status']=='scheduled'and updated['next_check_at']==weekly._stamp(START+5+weekly.INTERVAL)


def test_failure_retains_success_and_backs_off_without_printing_provider_exception(setup):
    configured(setup);run(setup);before=status(setup)
    class Broken:
        def metadata(self,*a):
            raise RuntimeError('https://disk.yandex.ru/d/private-token synthetic-secret')
    result=weekly.run_due(epoch=setup[0],now=START+2*weekly.INTERVAL,client_factory=Broken)
    after=status(setup)
    assert result['error']and after['files']==before['files']and after['last_success_at']==before['last_success_at']
    assert after['next_check_at']==weekly._stamp(START+2*weekly.INTERVAL+weekly.RETRY)
    assert 'private-token'not in json.dumps(after)
    assert run(setup,now=START+2*weekly.INTERVAL+weekly.RETRY-1)=={'checked':0}


@pytest.mark.parametrize('bad',['sha','size','partial','totalchange'])
def test_invalid_or_partial_metadata_cannot_replace_success(setup,bad):
    configured(setup);run(setup);before=status(setup)
    class Bad(Client):
        def metadata(self,url,path='/',offset=0):
            value=super().metadata(url,path,offset)
            if bad=='sha':
                for item in value['_embedded']['items']:
                    if item['type']=='file':item['sha256']=None
            elif bad=='size':
                for item in value['_embedded']['items']:
                    if item['type']=='file':item['size']=None
            elif bad=='partial':value['_embedded']={'total':1,'items':[]}
            elif bad=='totalchange':value['_embedded']['total']=0
            return value
    result=weekly.run_due(epoch=setup[0],now=START+2*weekly.INTERVAL,client_factory=lambda:Bad(source(b'new')))
    assert result.get('error')
    after=status(setup)
    assert after['files']==before['files']and after['last_success_at']==before['last_success_at']


def test_coverage_change_is_explicit_new_baseline_and_keeps_old_pending(setup):
    configured(setup);run(setup)
    before=status(setup)
    run(setup,{'/Экономист/Учебный подрядчик/A-12/КС-6/KS.xlsx':b'data'},now=START+2*weekly.INTERVAL)
    later=status(setup)
    assert later['baseline']=='coverage_changed'
    assert len(later['pending'])==len(before['pending'])+1
    assert any(x['current']is None for x in later['pending'])


def test_ack_during_blocked_scan_merges_current_state_without_resurrection(setup):
    configured(setup);run(setup);before=status(setup)
    entered,release=threading.Event(),threading.Event();result=[]
    class Blocked(Client):
        def metadata(self,*a,**kw):
            if not entered.is_set():
                entered.set();assert release.wait(5)
            return super().metadata(*a,**kw)
    thread=threading.Thread(target=lambda:result.append(weekly.run_due(epoch=setup[0],now=START+2*weekly.INTERVAL,
        client_factory=lambda:Blocked(source()))))
    thread.start();assert entered.wait(5)
    weekly.acknowledge(PROJECT,before['config_revision'],before['pending_revision'],[x['observation_id']for x in before['pending']],epoch=setup[0])
    release.set();thread.join(5)
    assert not thread.is_alive()and result==[{'checked':1}]and not status(setup)['pending']


@pytest.mark.parametrize('action',['off','source','rotate'])
def test_off_source_or_rotation_during_provider_cannot_publish_stale_catalog(setup,action):
    configured(setup);entered,release=threading.Event(),threading.Event();result=[]
    class Blocked(Client):
        def metadata(self,*a,**kw):
            entered.set();assert release.wait(5)
            return super().metadata(*a,**kw)
    thread=threading.Thread(target=lambda:result.append(weekly.run_due(epoch=setup[0],now=START+weekly.INTERVAL,
        client_factory=lambda:Blocked(source()))))
    thread.start();assert entered.wait(5)
    before=status(setup)
    if action=='rotate':setup[1][0]='rotated-key'
    else:weekly.configure(PROJECT,URL if action=='off'else'https://disk.yandex.ru/d/other-source',action!='off',before['config_revision'],epoch=setup[0],now=START+1)
    release.set();thread.join(5)
    assert not thread.is_alive()and status(setup)['last_success_at']is None
    assert not list((monitor._project_dir(PROJECT)/'.contract_disk_sources/weekly').glob('manifests/*.json'))


def test_manual_store_two_slots_remain_available_and_weekly_defers(setup):
    configured(setup);root=Path(monitor._SNAPSHOT_DIR)/'.cumulative_jobs';store=jobs.Store(root)
    release=threading.Event();entered=[threading.Event(),threading.Event()]
    def build(i):
        entered[i].set();assert release.wait(5);return {'ok':True}
    try:
        one=store.start('owner-a','manual',{'a':1},lambda:build(0));two=store.start('owner-b','manual',{'a':2},lambda:build(1))
        assert all(x.wait(5)for x in entered)
        before={p.name:p.read_bytes()for p in root.iterdir()if p.is_file()}
        assert run(setup)=={'checked':0,'deferred':True}
        after={p.name:p.read_bytes()for p in root.iterdir()if p.is_file()}
        assert before==after and one['pending']and two['pending']
        assert status(setup)['next_check_at']==weekly._stamp(START+weekly.INTERVAL+weekly.DEFER)
    finally:release.set()


def test_storage_private_modes_caps_and_future_schema_fail_closed(setup,monkeypatch):
    configured(setup);run(setup)
    folder=monitor._project_dir(PROJECT)/'.contract_disk_sources/weekly'
    assert all((p.stat().st_mode&0o777)==0o600 for p in folder.rglob('*')if p.is_file())
    assert all((p.stat().st_mode&0o777)==0o700 for p in folder.rglob('*')if p.is_dir())
    before=status(setup);monkeypatch.setattr(weekly,'MAX_PENDING',1)
    assert run(setup,source(b'changed'),now=START+2*weekly.INTERVAL)['error']=='capacity'
    assert status(setup)['files']==before['files']and status(setup)['last_success_at']==before['last_success_at']
    path=folder/'connection.json';data=json.loads(path.read_text());data['schema']='contract-disk-weekly-v999';weekly._write(path,data);raw=path.read_bytes()
    with pytest.raises(weekly.WeeklyProblem):status(setup)
    assert path.read_bytes()==raw


def test_key_and_session_never_enter_weekly_files(setup):
    configured(setup);run(setup)
    raw=b''.join(p.read_bytes()for p in Path(monitor._SNAPSHOT_DIR).rglob('*')if p.is_file())
    assert setup[1][0].encode()not in raw


def test_owned_worker_stops_and_does_not_duplicate_threads(setup):
    assert weekly.start_worker(epoch=setup[0],ready=lambda:True,client_factory=lambda:Client({}),interval=.01)
    assert not weekly.start_worker(epoch=setup[0],ready=lambda:True,client_factory=lambda:Client({}),interval=.01)
    assert weekly.stop_worker(timeout=2)
    assert not weekly.start_worker(epoch=setup[0],ready=lambda:False)


def test_two_processes_on_shared_store_have_one_global_traversal(setup):
    configured(setup)
    context=multiprocessing.get_context('fork')
    entered,release=context.Event(),context.Event();results=context.Queue()
    class Blocked(Client):
        def metadata(self,*args,**kwargs):
            entered.set()
            assert release.wait(5)
            return super().metadata(*args,**kwargs)
    def first():
        results.put(weekly.run_due(epoch=setup[0],now=START+weekly.INTERVAL,
                                  client_factory=lambda:Blocked(source())))
    process=context.Process(target=first);process.start()
    try:
        assert entered.wait(5)
        assert run(setup)=={'checked':0,'busy':True}
        release.set();process.join(5)
        assert process.exitcode==0 and results.get(timeout=2)=={'checked':1}
        assert len(status(setup)['pending'])==1
    finally:
        release.set();process.join(5)
        if process.is_alive():process.terminate();process.join(2)


@pytest.mark.parametrize('action',['manual','stop','service_off','alias'])
def test_before_next_request_and_publish_rechecks_current_authority(setup,monkeypatch,action):
    configured(setup);stop=threading.Event();ready=[True];calls=[]
    original=weekly._storage
    runlock=None
    class Changed(Client):
        def metadata(self,*args,**kwargs):
            nonlocal runlock
            value=super().metadata(*args,**kwargs);calls.append(args)
            if action=='manual':
                folder=Path(monitor._SNAPSHOT_DIR)/'.cumulative_jobs';folder.mkdir(mode=0o700)
                runlock=(folder/('b'*32+'.run')).open('wb')
                fcntl.flock(runlock,fcntl.LOCK_EX)
            elif action=='stop':stop.set()
            elif action=='service_off':ready[0]=False
            else:monkeypatch.setattr(weekly,'_storage',lambda project:'different-storage')
            return value
    try:
        result=weekly.run_due(epoch=setup[0],now=START+weekly.INTERVAL,
            client_factory=lambda:Changed(source()),stop=stop,ready=lambda:ready[0])
        assert result=={'checked':0,'deferred':True} and len(calls)==1
        monkeypatch.setattr(weekly,'_storage',original)
        value=status(setup)
        assert value['last_success_at']is None and value['files']==[]
    finally:
        if runlock is not None:runlock.close()


def test_restart_marker_is_reported_then_retried_after_bounded_backoff(setup):
    configured(setup)
    with weekly._locked(PROJECT)as folder:
        bundle=weekly._read(folder,PROJECT)
        bundle['state'].update(running={'id':'c'*32,'started_at':START+weekly.INTERVAL},
                               last_attempt=START+weekly.INTERVAL)
        weekly._write(folder/'connection.json',bundle)
    assert run(setup,now=START+weekly.INTERVAL+1)=={'checked':0,'interrupted':True}
    view=status(setup)
    assert view['error']==weekly.ERRORS['interrupted']and not view['running']
    assert run(setup,now=START+weekly.INTERVAL+weekly.RETRY-1)=={'checked':0}
    assert run(setup,now=START+weekly.INTERVAL+weekly.RETRY)=={'checked':1}


def test_zero_size_and_oversized_files_are_discoveries_not_native_eligibility(setup):
    configured(setup)
    class Sizes(Client):
        def metadata(self,*args,**kwargs):
            value=super().metadata(*args,**kwargs)
            for item in value['_embedded']['items']:
                if item['type']=='file':item['size']=116068570 if item['name']=='large.pdf'else 0
            return value
    files={'/Юрист/Учебный подрядчик/A-12/Договор/large.pdf':b'large',
           '/Юрист/Учебный подрядчик/A-12/Договор/empty.pdf':b''}
    assert weekly.run_due(epoch=setup[0],now=START+weekly.INTERVAL,
                          client_factory=lambda:Sizes(files))=={'checked':1}
    items=status(setup)['files']
    assert {x['bytes']for x in items}=={0,116068570}
    assert all('status'not in x and 'id'not in x for x in items)


def test_manifest_capacity_failure_keeps_old_baseline_and_pending(setup,monkeypatch):
    configured(setup);run(setup);before=status(setup)
    monkeypatch.setattr(weekly,'MAX_MANIFESTS',1)
    assert run(setup,source(b'changed'),now=START+2*weekly.INTERVAL)=={'checked':0,'error':'capacity'}
    later=status(setup)
    assert later['files']==before['files']and later['pending']==before['pending']
    assert later['last_success_at']==before['last_success_at']


@pytest.mark.parametrize('kind',['symlink','hardlink','mode','malformed'])
def test_unsafe_private_connection_never_reads_or_overwrites_foreign_bytes(setup,kind):
    configured(setup)
    path=monitor._project_dir(PROJECT)/'.contract_disk_sources/weekly/connection.json'
    original=path.read_bytes();foreign=setup[2]/'foreign.json';foreign.write_bytes(original);foreign.chmod(0o600)
    if kind=='symlink':path.unlink();path.symlink_to(foreign)
    elif kind=='hardlink':path.unlink();os.link(foreign,path)
    elif kind=='mode':path.chmod(0o644)
    else:
        value=json.loads(original);value['state']['last_success']='not-a-time';weekly._write(path,value)
    with pytest.raises(weekly.WeeklyProblem):status(setup)
    assert foreign.read_bytes()==original


def test_authorization_epoch_is_bound_to_project_source_and_generation(setup):
    configured(setup)
    with weekly._locked(PROJECT)as folder:
        value=weekly._read(folder,PROJECT)
        binding=weekly._binding(PROJECT,value['config'])
    witness=setup[0](binding)
    for key in ('project_scope','storage_scope','source','generation','source_generation'):
        changed=dict(binding);changed[key]='different'
        assert setup[0](changed)!=witness


def test_shutdown_retains_ownership_until_blocked_request_returns(setup):
    entered,release=threading.Event(),threading.Event()
    weekly.configure(PROJECT,URL,True,'',epoch=setup[0],now=0)
    class Blocked(Client):
        def metadata(self,*args,**kwargs):
            entered.set();assert release.wait(5)
            return super().metadata(*args,**kwargs)
    try:
        assert weekly.start_worker(epoch=setup[0],ready=lambda:True,client_factory=lambda:Blocked(source()),interval=.01)
        assert entered.wait(5)
        assert weekly.stop_worker(timeout=0)is False
        assert not weekly.start_worker(epoch=setup[0],ready=lambda:True)
        release.set()
        assert weekly.stop_worker(timeout=2)
        assert status(setup)['last_success_at']is None
    finally:
        release.set()


def test_global_worker_error_is_visible_without_replacing_saved_catalog(setup,monkeypatch):
    configured(setup);run(setup);before=status(setup)
    monkeypatch.setattr(weekly,'_service_error',weekly.ERRORS['capacity'])
    after=status(setup)
    assert after['error']==weekly.ERRORS['capacity']
    assert after['files']==before['files']and after['last_success_at']==before['last_success_at']


def test_a_late_last_metadata_response_cannot_publish_after_time_budget(setup,monkeypatch):
    configured(setup);clock=[0.0]
    monkeypatch.setattr(weekly.time,'monotonic',lambda:clock[0])
    class LateEmpty:
        def metadata(self,*args,**kwargs):
            clock[0]=weekly.MAX_SECONDS+1
            return dict(type='dir',_embedded=dict(total=0,items=[]))
    result=weekly.run_due(epoch=setup[0],now=START+weekly.INTERVAL,client_factory=LateEmpty)
    assert result=={'checked':0,'error':'invalid'}
    assert status(setup)['last_success_at']is None and status(setup)['files']==[]


def test_metadata_call_budget_stops_before_request_which_exceeds_cap(monkeypatch):
    calls=[]
    class Empty:
        def metadata(self,*args,**kwargs):
            calls.append(args)
            return dict(type='dir',_embedded=dict(total=0,items=[]))
    monkeypatch.setattr(weekly,'MAX_CALLS',1)
    client=weekly._MetadataOnly(Empty(),lambda:None)
    client.metadata(URL)
    with pytest.raises(weekly.WeeklyProblem):client.metadata(URL)
    assert len(calls)==1


@pytest.mark.parametrize('action',['manual','stop','service_off'])
def test_actual_publish_lock_boundary_rechecks_stop_role_and_manual_activity(setup,monkeypatch,action):
    configured(setup);stop=threading.Event();ready=[True];runlock=None
    original=weekly._publish
    def interleaved(*args,**kwargs):
        nonlocal runlock
        if kwargs.get('manifest')is not None:
            if action=='manual':
                folder=Path(monitor._SNAPSHOT_DIR)/'.cumulative_jobs';folder.mkdir(mode=0o700)
                runlock=(folder/('b'*32+'.run')).open('wb');fcntl.flock(runlock,fcntl.LOCK_EX)
            elif action=='stop':stop.set()
            else:ready[0]=False
        return original(*args,**kwargs)
    monkeypatch.setattr(weekly,'_publish',interleaved)
    try:
        assert run(setup,stop=stop,ready=lambda:ready[0])=={'checked':0}
        view=status(setup)
        assert view['last_success_at']is None and view['files']==[] and not view['running']
        assert view['deferred']==('manual'if action=='manual'else'stopped')
    finally:
        if runlock is not None:runlock.close()
