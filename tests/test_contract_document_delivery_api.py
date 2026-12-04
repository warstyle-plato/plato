"""Closed card routes preserve native ownership and uncertain-write identity."""
import base64
import contextlib
import copy
import json
import time

import pytest

import developaid_contract_document_delivery as delivery
import developaid_contract_files as files
import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
from test_monitor_cumulative_api import api, post, core, KEY

ID = 'a'*64
BASE = {'project': 'Synthetic', 'cut': '2026-11-16', 'contract_id': ID}
OPERATIONS = {
    'documents': {},
    'document-upload': {'filename':'synthetic.pdf', 'content_base64':base64.b64encode(b'%PDF-test').decode()},
    'document-links': {'sha256':'b'*64,'estimate':0,'choices':[{'index':0}], 'clear':False},
    'document-confirm': {'sha256':'b'*64,'kind':'act','values':{}},
    'document-remove': {'sha256':'b'*64,'restore':False},
    'gpr-change': {'source_sha256':'b'*64,'expected_guard':'c'*64,'action':'anchor','note':'Synthetic native anchor.'},
}


def read(client, ticket, **kwargs):
    until = time.monotonic()+10
    while time.monotonic() < until:
        response = post(client, 'contracts/card-v1/result-part', ticket=ticket, **kwargs)
        if response.status_code != 202:
            return response
        time.sleep(.005)
    pytest.fail('Synthetic native card did not finish')


@pytest.mark.parametrize('name', sorted(OPERATIONS))
def test_each_full_card_wrapper_is_once_and_same_ticket_read_is_not_a_write(api, monkeypatch, name):
    client, root = api; calls = []
    def execute(operation, payload, archive):
        calls.append((operation, copy.deepcopy(payload), archive))
        delivery.capture_resolution(ID, {}, None)
        return {'ok': True, 'contract_id':ID, 'documents':[], 'plan':{}, 'fact':{}, 'control':{}, 'comparison':{}, 'native_receipt':len(calls)}
    monkeypatch.setattr(core, '_monitor_cumulative_execute', execute)
    ticket = '1'*32; data = dict(BASE, ticket=ticket, **OPERATIONS[name])
    first = post(client, 'contracts/card-v1/'+name, **data)
    assert first.status_code == 202
    # Lost initial acknowledgement is recovered by the exact ticket at offset0.
    result = read(client, ticket); assert result.status_code == 200, result.text
    part = result.json()['result_part']
    value = json.loads(base64.b64decode(part['content_base64']))
    assert value['native_receipt'] == 1 and part['purpose'] == delivery.PURPOSE
    duplicate = post(client, 'contracts/card-v1/'+name, **data)
    assert duplicate.status_code == 200 and duplicate.json() == {'pending':False,'ticket':ticket,'result_ready':True}
    assert len(calls) == 1
    assert post(client, 'contracts/card-v1/'+name, **dict(data, project='Other')).status_code == 409
    assert post(client, 'contracts/result', ticket=ticket).status_code == 404
    assert post(client, 'contracts/card-v1/result-part', ticket=ticket, session='other').status_code == 404
    private = b''.join(path.read_bytes() for path in (root/'monitor'/'.cumulative_jobs').glob('*') if path.is_file())
    assert KEY.encode() not in private


@pytest.mark.parametrize('path', sorted(delivery.PATHS))
def test_all_nine_paths_are_private_strict_and_capped_before_json(api, path):
    client, _ = api
    response = client.post(path, content=b'{"duplicate":1,"duplicate":2}')
    assert response.status_code == 422 and response.headers['cache-control'] == 'private, no-store'
    if path.endswith('document-upload') or path.endswith('document-links') or path.endswith('comparison.xlsx'):
        return
    response = client.post(path, content=b' '* (64*1024+1))
    assert response.status_code == 413 and response.headers['cache-control'] == 'private, no-store'


@pytest.mark.parametrize('name', sorted(OPERATIONS))
def test_native_current_admin_gate_precedes_store_and_source_reads(api, monkeypatch, name):
    client, root = api
    monkeypatch.setattr(core, '_monitor_cumulative_execute', lambda *args:pytest.fail('unauthenticated native read'))
    response = post(client, 'contracts/card-v1/'+name, **BASE, **OPERATIONS[name], key='wrong')
    assert response.status_code == 403
    assert not (root/'monitor'/'.cumulative_jobs').exists()


@pytest.mark.parametrize('extra', [{'result_limit_bytes':64*1024*1024}, {'profile':'future'},
                                    {'wire_format':'contract-dictionary-v1'}, {'purpose':delivery.PURPOSE}])
def test_public_body_cannot_select_transport_policy(api, extra):
    client, _ = api
    response = post(client, 'contracts/card-v1/documents', **BASE, **extra)
    assert response.status_code == 422


def test_empty_folder_creation_invalidates_first_and_final_read(api, monkeypatch):
    client, _ = api
    def execute(*args):
        delivery.capture_resolution(ID, {'document_source_ids':['b'*64]}, None)
        return {'ok':True,'contract_id':ID,'documents':[], 'plan':{}, 'fact':{}, 'control':{}, 'comparison':{},'audit':'x'*400000}
    monkeypatch.setattr(core, '_monitor_cumulative_execute', execute)
    ticket = post(client,'contracts/card-v1/documents',**BASE,ticket='2'*32).json()['ticket']
    assert read(client,ticket).status_code == 200
    files._directory(BASE['project'],'b'*64).mkdir(parents=True)
    for offset in (0, 256*1024):
        response=post(client,'contracts/card-v1/result-part',ticket=ticket,offset=offset)
        assert response.status_code == 409 and response.headers['x-monitor-job-error'] == 'source_changed'


def test_no_gpr_result_cannot_bless_an_existing_folder_or_skip_native_resolution(api, monkeypatch):
    client, _ = api
    files._directory(BASE['project'],ID).mkdir(parents=True)
    def execute(*args):
        delivery.capture_resolution(ID, {}, None)
        return {'ok':True,'contract_id':ID,'documents':[], 'plan':{}, 'fact':{}, 'control':{}, 'comparison':{}}
    monkeypatch.setattr(core, '_monitor_cumulative_execute', execute)
    ticket=post(client,'contracts/card-v1/documents',**BASE).json()['ticket']
    assert read(client,ticket).status_code == 500


def test_operational_source_role_guard_uses_native_adoption_and_final_check(api, monkeypatch):
    import developaid_contract_ownership as ownership
    client, _ = api; calls=[]
    selected={'decision_id':'d'*64,'roles':{'documents_raw_id':ID,'execution_raw_id':'f'*64,'execution_token':'1'*64,'price_raw_id':None,'price_token':None},'input_guard':{'known':'native-pin'}}
    def execute(operation,payload,archive):
        delivery.capture_resolution(ID,{},selected)
        return {'ok':True,'contract_id':'e'*64,'documents':[], 'plan':{}, 'fact':{}, 'control':{}, 'comparison':{}, 'documents_raw_id':ID,'source_correction':selected}
    @contextlib.contextmanager
    def scope(project,cut):
        class Native:
            def adopt(self,value):calls.append(('adopt',value))
            def check(self):calls.append(('check',))
        yield Native()
        calls.append(('final',))
    monkeypatch.setattr(core,'_monitor_cumulative_execute',execute)
    monkeypatch.setattr(ownership,'read_scope',scope)
    ticket=post(client,'contracts/card-v1/documents',**BASE,view='operational',correction_id='d'*64,
        correction_guard='f'*64,logical_contract_id='e'*64).json()['ticket']
    assert read(client,ticket).status_code==200
    assert calls == [('adopt',{'logical_ownership':{'read_guard':{'known':'native-pin'}}}),('check',),('final',)]
