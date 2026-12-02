"""Current-key-only weekly routes and core-only native image wiring."""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
import main as wrapper
import developaid_contract_disk_weekly as weekly
import developaid_monitor as monitor

KEY='synthetic-current-weekly-admin'
URL='https://disk.yandex.ru/d/weekly-fixture'


@pytest.fixture
def api(monkeypatch,tmp_path):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY',KEY)
    monkeypatch.setenv('DEVELOPAID_DISK_WEEKLY_WORKER','1')
    monkeypatch.setattr(wrapper.core,'_projects_remote_url',lambda path:'')
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor');monitor._project_dir('Fixture')
    return TestClient(wrapper.core.app),tmp_path


def post(client,path='',**fields):
    return client.post('/monitor/contracts/disk/weekly'+path,json=dict(project='Fixture',key=KEY,**fields))


@pytest.mark.parametrize('path,fields',[('',{}),('/settings',dict(source=URL,enabled=True,expected_revision='')),
    ('/reviewed',dict(expected_revision='a'*64,pending_revision='b'*64,observation_ids=['c'*64]))])
def test_current_key_before_private_storage_and_no_session_alternative(api,monkeypatch,path,fields):
    client,_=api
    monkeypatch.setattr(weekly,'_folder',lambda *a,**k:pytest.fail('storage before current key'))
    for key in ('','wrong','market-key'):
        response=client.post('/monitor/contracts/disk/weekly'+path,json=dict(project='Fixture',key=key,session='synthetic-valid-session',**fields))
        assert response.status_code==403 and response.headers['cache-control']=='private, no-store'


def test_settings_are_canonical_private_cas_and_not_a_native_source_receipt(api):
    client,root=api
    first=post(client).json()['disk_weekly'];assert first['configured']is False
    response=post(client,'/settings',source=URL.replace('disk.yandex','disk.360.yandex'),enabled=True,expected_revision='')
    assert response.status_code==200
    value=response.json()['disk_weekly']
    assert value['source']==URL and value['enabled']and value['service_ready']
    assert not {'revision','stage_token','auth_epoch','key','session'}&value.keys()
    stale=post(client,'/settings',source=URL,enabled=False,expected_revision='')
    assert stale.status_code==409
    saved=post(client,'/settings',source=URL,enabled=False,expected_revision=value['config_revision'])
    assert saved.status_code==200 and saved.json()['disk_weekly']['next_check_at']is None
    body=b''.join(p.read_bytes()for p in (root/'monitor').rglob('*')if p.is_file())
    assert KEY.encode()not in body
    assert not (root/'monitor/.cumulative_jobs').exists()


@pytest.mark.parametrize('field',['ticket','cut','namespace','auth_epoch','generation','source_policy','row_provider','owner'])
def test_request_cannot_supply_internal_or_native_authority_fields(api,field):
    response=post(api[0],'/settings',source=URL,enabled=True,expected_revision='',**{field:'forged'})
    assert response.status_code==422


@pytest.mark.parametrize('enabled',[1,'true',None])
def test_enable_boolean_is_strict(api,enabled):
    assert post(api[0],'/settings',source=URL,enabled=enabled,expected_revision='').status_code==422


@pytest.mark.parametrize('source',['http://disk.yandex.ru/d/weekly-fixture','https://evil.test/d/weekly-fixture',URL+'?private=secret'])
def test_bad_url_fails_without_echoing_share_query(api,source):
    result=post(api[0],'/settings',source=source,enabled=True,expected_revision='')
    assert result.status_code==400 and 'private=secret'not in result.text


def test_feature_off_or_proxy_cannot_enable_worker(api,monkeypatch):
    client,_=api
    monkeypatch.setenv('DEVELOPAID_DISK_WEEKLY_WORKER','0')
    assert post(client).json()['disk_weekly']['service_ready']is False
    assert post(client,'/settings',source=URL,enabled=True,expected_revision='').status_code==503
    monkeypatch.setenv('DEVELOPAID_DISK_WEEKLY_WORKER','1')
    monkeypatch.setattr(wrapper.core,'_projects_remote_url',lambda path:'https://synthetic-core'+path)
    assert wrapper.core._monitor_disk_weekly_ready()is False
    assert post(client,'/settings',source=URL,enabled=True,expected_revision='').status_code==503


def test_both_native_production_images_opt_in_while_docker_default_stays_off():
    root=Path(__file__).resolve().parents[1]
    docker=(root/'Dockerfile').read_text()
    assert 'ARG DEVELOPAID_DISK_WEEKLY_WORKER=0'in docker
    assert 'ENV DEVELOPAID_DISK_WEEKLY_WORKER=$DEVELOPAID_DISK_WEEKLY_WORKER'in docker
    for name in ('build-yandex.yml','guide-hotfix-yandex.yml'):
        text=(root/'.github/workflows'/name).read_text()
        assert 'DEVELOPAID_DISK_WEEKLY_WORKER=1'in text
    for path in (root/'.github/workflows').glob('*.yml'):
        if path.name not in ('build-yandex.yml','guide-hotfix-yandex.yml'):
            assert 'DEVELOPAID_DISK_WEEKLY_WORKER=1'not in path.read_text()


@pytest.mark.parametrize('path',['','/settings','/reviewed'])
def test_invalid_oversized_and_ambiguous_json_are_bounded_and_private(api,path):
    client,_=api
    malformed=post(client,path,cut='forbidden')
    assert malformed.status_code==422 and malformed.headers.get('cache-control')=='private, no-store'
    oversized=post(client,path,unexpected='x'*(70*1024))
    assert oversized.status_code==413 and oversized.headers.get('cache-control')=='private, no-store'
    assert len(oversized.content)<2048
    duplicate=client.post('/monitor/contracts/disk/weekly'+path,content=b'{"project":"Fixture","project":"Other"}',headers={'Content-Type':'application/json'})
    assert duplicate.status_code==422 and duplicate.headers.get('cache-control')=='private, no-store'
    assert len(duplicate.content)<2048
