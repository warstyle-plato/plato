"""Negotiated register jobs preserve authorization, policy and native shape."""
import base64
import gzip
import json
import time

import pytest

import developaid_contract_wire as wire
import developaid_management_report_jobs as jobs
from test_monitor_cumulative_api import api,post,core

OWNER='synthetic-compact-owner'
PARAMS={'operation':'view','click':'compact-fixture'}


def start(store,payload,**kwargs):
    return store.start(OWNER,wire.PROFILE,PARAMS,lambda:payload,
        result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES,include_result=False,result_codec=wire.FORMAT,**kwargs)['ticket']


def terminal(store,ticket):
    until=time.monotonic()+10
    while time.monotonic()<until:
        result=store.poll(ticket,OWNER,wire.PROFILE)
        if not result['pending']:return result
        time.sleep(.005)
    pytest.fail('Synthetic compact job not completed')


def test_ordinary_poll_still_returns_full_native_shape_and_parts_are_bound_encoded_data(tmp_path):
    payload={'ok':True,'register':{'rows':[{'raw_observations':[{'quantity':0.0,'money':None}]}]*3}}
    store=jobs.Store(tmp_path/'jobs');ticket=start(store,payload,compress_result=True)
    assert terminal(store,ticket)==dict(pending=False,ticket=ticket,**payload)
    for compressed in (False,True):
        part=store.poll_part(ticket,OWNER,wire.PROFILE,accept_gzip=compressed)['result_part']
        assert part['wire_format']==wire.FORMAT
        raw=base64.b64decode(part['content_base64'])
        if part['encoding']=='gzip':raw=gzip.decompress(raw)
        assert wire.unpack(json.loads(raw))==payload
    for owner,profile in [('wrong',wire.PROFILE),(OWNER,'monitor-cumulative-v1:contracts')]:
        with pytest.raises(jobs.JobProblem)as bad:store.poll_part(ticket,owner,profile)
        assert bad.value.status==404
    metadata=store._meta(ticket);metadata.pop('result_codec');store._save(metadata)
    with pytest.raises(jobs.JobProblem)as bad:store.poll(ticket,OWNER,wire.PROFILE)
    assert bad.value.code=='storage_failed'


@pytest.mark.parametrize('bad',[False,'future'])
def test_codec_cannot_be_enabled_by_unsupported_policy(tmp_path,bad):
    store=jobs.Store(tmp_path/'jobs')
    with pytest.raises(ValueError):
        store.start(OWNER,wire.PROFILE,PARAMS,lambda:pytest.fail('invalid policy ran'),result_codec=bad)


def test_profile_cannot_upgrade_old_ticket_or_enable_mutation_compaction(tmp_path):
    store=jobs.Store(tmp_path/'jobs');ticket=store.start(OWNER,'legacy',PARAMS,lambda:{'ok':True})['ticket']
    with pytest.raises(jobs.JobProblem)as bad:
        store.start(OWNER,wire.PROFILE,PARAMS,lambda:pytest.fail('ticket upgraded'),ticket,
            result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES,include_result=False,result_codec=wire.FORMAT)
    assert bad.value.status==404
    with pytest.raises(ValueError):
        store.start(OWNER,wire.PROFILE,dict(operation='term'),lambda:pytest.fail('mutation compacted'),
            result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES,include_result=False,result_codec=wire.FORMAT)


def test_actual_route_capability_owner_and_legacy_default_are_independent(api,monkeypatch):
    client,_=api;seen=[];checked=[]
    original_guard=core._monitor_contract_gpr_current
    def observe_guard(value):
        if 'register'in value:
            checked.append('wire_format'not in value and isinstance(value['register'],dict))
        return original_guard(value)
    monkeypatch.setattr(core,'_monitor_contract_gpr_current',observe_guard)
    native={'ok':True,'register':{'rows':[{'history':[{'amount':1.0,'quantity':0}]}]}}
    monkeypatch.setattr(core,'_monitor_cumulative_execute',lambda *args:(seen.append(args),native)[1])
    ticket='8'*32
    params={'project':'Fixture','cut':'2026-11-16','ticket':ticket,'chunked':True,'wire_format':wire.FORMAT}
    response=post(client,'contracts/build',**params);assert response.status_code in (200,202)
    deadline=time.monotonic()+10
    while time.monotonic()<deadline:
        response=post(client,'contracts/result-part',ticket=ticket,offset=0,wire_format=wire.FORMAT)
        if response.status_code==202:time.sleep(.005);continue
        assert response.status_code==200,response.text
        part=response.json()['result_part'];break
    assert part['wire_format']==wire.FORMAT
    decoded=wire.unpack(json.loads(base64.b64decode(part['content_base64'])))
    assert decoded['register']==native['register']
    assert 'contract_calculation_revision'in decoded
    assert len(seen)==1 and 'wire_format'not in seen[0][1]
    assert checked and all(checked), 'Current-source/GPR guard must read ordinary decoded data.'
    assert post(client,'contracts/result-part',ticket=ticket,offset=0).status_code==404
    assert post(client,'contracts/result-part',ticket=ticket,offset=0,wire_format=wire.FORMAT,session='other').status_code==404
    assert post(client,'contracts/result-part',ticket=ticket,offset=0,wire_format=wire.FORMAT,key='wrong').status_code==403
    assert post(client,'contracts/build',**dict(params,chunked=False,ticket='7'*32)).status_code==400
    # Old requests keep the original plain JSON protocol and budget.
    legacy=dict(params,ticket='6'*32);legacy.pop('wire_format')
    assert post(client,'contracts/build',**legacy).status_code in (200,202)
    until=time.monotonic()+10
    while time.monotonic()<until:
        result=post(client,'contracts/result-part',ticket='6'*32,offset=0)
        if result.status_code==202:time.sleep(.005);continue
        assert result.status_code==200
        part=result.json()['result_part'];assert 'wire_format'not in part
        assert json.loads(base64.b64decode(part['content_base64']))['register']==native['register'];break


def test_done_compact_decode_does_not_hold_shared_jobs_lock(tmp_path,monkeypatch):
    import threading
    store=jobs.Store(tmp_path/'jobs');ticket=start(store,{'ok':True,'register':{'rows':[]}})
    terminal(store,ticket)
    entered,release=threading.Event(),threading.Event();original=wire.unpack
    def held(value):
        entered.set();assert release.wait(5);return original(value)
    monkeypatch.setattr(wire,'unpack',held)
    answers=[]
    reader=threading.Thread(target=lambda:answers.append(store.poll(ticket,OWNER,wire.PROFILE)))
    reader.start()
    try:
        assert entered.wait(1)
        other=store.start('other','legacy',{'operation':'unrelated'},lambda:{'ok':True})
        assert other['ticket']!=ticket
    finally:
        release.set();reader.join(5)
    assert answers[0]['register']['rows']==[]


def test_reserved_profile_without_codec_and_bad_success_root_are_not_admitted(tmp_path):
    store=jobs.Store(tmp_path/'jobs')
    with pytest.raises(ValueError):
        store.start(OWNER,wire.PROFILE,PARAMS,lambda:pytest.fail('reserved profile ran'))
    for value in [None,[],{'ok':True},{'ok':True,'register':{'rows':None}}]:
        ticket=start(store,value)
        with pytest.raises(jobs.JobProblem):terminal(store,ticket)


def test_current_source_context_and_revision_are_enforced_on_compact_middle_pieces(tmp_path):
    current={'generation':'a'*64}
    def validate(context):
        if context!=current:raise jobs.JobProblem(409,jobs.SOURCE_CHANGED_DETAIL,code='source_changed')
    store=jobs.Store(tmp_path/'jobs',context_validator=validate)
    payload={'ok':True,'register':{'rows':[],'history':'abcdef'*60000}}
    ticket=start(store,payload,context=dict(current),result_revision='current-v1')
    terminal(store,ticket)
    store.poll_part(ticket,OWNER,wire.PROFILE,256,required_result_revision='current-v1')
    with pytest.raises(jobs.JobProblem)as bad:
        store.poll_part(ticket,OWNER,wire.PROFILE,256,required_result_revision='different-v2')
    assert bad.value.code=='calculation_changed'
    current['generation']='b'*64
    for offset in (0,256):
        with pytest.raises(jobs.JobProblem)as bad:store.poll_part(ticket,OWNER,wire.PROFILE,offset)
        assert bad.value.code=='source_changed'


def test_retained_ticket_reuse_cannot_change_captured_owner_artifact(tmp_path,monkeypatch):
    import threading
    store=jobs.Store(tmp_path/'jobs');first={'ok':True,'register':{'rows':[],'private':'owner-A'}}
    ticket=start(store,first);terminal(store,ticket)
    entered,release=threading.Event(),threading.Event();original=store._state
    def held(meta,**kwargs):
        if kwargs.get('compact_bytes')is not None:
            entered.set();assert release.wait(5)
        return original(meta,**kwargs)
    monkeypatch.setattr(store,'_state',held)
    answers=[]
    reader=threading.Thread(target=lambda:answers.append(store.poll(ticket,OWNER,wire.PROFILE)))
    reader.start()
    try:
        assert entered.wait(1)
        with store._locked():store._delete(store._meta(ticket))
        other=jobs.Store(store.root);second={'ok':True,'register':{'rows':[],'private':'owner-B'}}
        reused=other.start('owner-B',wire.PROFILE,dict(PARAMS,click='second'),lambda:second,ticket,
            result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES,include_result=False,result_codec=wire.FORMAT)
        assert reused['ticket']==ticket
        until=time.monotonic()+5
        while time.monotonic()<until:
            response=other.poll(ticket,'owner-B',wire.PROFILE)
            if not response['pending']:break
            time.sleep(.005)
        assert response['register']['private']=='owner-B'
    finally:
        release.set();reader.join(5)
    assert answers[0]['register']['private']=='owner-A'


def test_readback_requires_the_same_artifact_as_the_authenticated_part(tmp_path):
    store=jobs.Store(tmp_path/'jobs');ticket=start(store,{'ok':True,'register':{'rows':[]}})
    terminal(store,ticket)
    part=store.poll_part(ticket,OWNER,wire.PROFILE)['result_part']
    assert store.poll(ticket,OWNER,wire.PROFILE,required_result_sha256=part['wire_sha256'])['ok']
    with pytest.raises(jobs.JobProblem)as bad:
        store.poll(ticket,OWNER,wire.PROFILE,required_result_sha256='0'*64)
    assert bad.value.code=='calculation_changed'
    # A still-valid JSON file with altered data cannot be silently read as the
    # admitted source-checked artifact.
    raw=store._path(ticket,'result').read_bytes().replace(b'"ok"',b'"OK"')
    store._path(ticket,'result').write_bytes(raw)
    with pytest.raises(jobs.JobProblem)as bad:store.poll(ticket,OWNER,wire.PROFILE)
    assert bad.value.code=='storage_failed'
