"""The native bot confirms identity; the reports grant stays separate."""
from __future__ import annotations

import concurrent.futures
import json
import stat
import time

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

import main as wrapper
import developaid_reports_access as reports_access

core = wrapper.core
BINDING = 'a' * 64
OTHER_BINDING = 'b' * 64
CHAT = 51001
ADMIN = 52002
KEY = 'reports-owner-admin-test'


@pytest.fixture
def native(monkeypatch, tmp_path):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'synthetic-reports-telegram-token')
    monkeypatch.setenv('TELEGRAM_BOT_USERNAME', 'developaid_test_bot')
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    monkeypatch.setenv('DEVELOPAID_ADMIN_IDS', str(ADMIN))
    monkeypatch.setattr(core, '_PROJECTS_DIR', tmp_path / 'projects')
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    return core


def confirm(native, code, chat=CHAT, name='Учебный руководитель'):
    return TestClient(native.app).post('/auth/telegram/confirm', json={
        'code': code, 'chat_id': chat, 'name': name,
        'sign': native._web_login_sign(code, chat)})


def test_native_confirmation_issues_only_bound_reports_identity_and_registers_user(native, monkeypatch):
    pending = native._reports_login_start(BINDING)
    assert pending['link'] == f"https://t.me/developaid_test_bot?start=login_{pending['code']}"
    assert pending['display_code'] == native._web_login_display(pending['code'])
    assert pending['ttl_seconds'] == 300
    path = native._web_login_path(pending['code'])
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert native._reports_login_claim(pending['code'], BINDING) == {'ready': False}
    bad = TestClient(native.app).post('/auth/telegram/confirm', json={
        'code': pending['code'], 'chat_id': CHAT, 'sign': 'not-the-bot'})
    assert bad.status_code == 403
    assert confirm(native, pending['code']).status_code == 200
    monkeypatch.setattr(native, '_telegram_session', lambda *a, **k: pytest.fail('must not issue a general Telegram session'))
    assert native._reports_login_claim(pending['code'], BINDING) == {'ready': True, 'chat_id': CHAT}
    user = json.loads((native._users_dir() / f'{CHAT}.json').read_text())
    assert user['name'] == 'Учебный руководитель' and 'reports' in user['surfaces']
    assert not path.exists()
    with pytest.raises(HTTPException) as error:
        native._reports_login_claim(pending['code'], BINDING)
    assert error.value.status_code == 404


def test_generic_claim_and_wrong_browser_cannot_take_a_reports_login(native):
    pending = native._reports_login_start(BINDING)
    assert confirm(native, pending['code']).status_code == 200
    response = TestClient(native.app).post('/auth/telegram/claim', json={'code': pending['code']})
    assert response.status_code == 403 and 'session' not in response.json()
    with pytest.raises(HTTPException) as error:
        native._reports_login_claim(pending['code'], OTHER_BINDING)
    assert error.value.status_code == 403
    assert native._reports_login_claim(pending['code'], BINDING)['chat_id'] == CHAT


def test_cancel_is_bound_and_cannot_cancel_generic_site_login(native):
    pending = native._reports_login_start(BINDING)
    path = native._web_login_path(pending['code'])
    native._reports_login_cancel(pending['code'], OTHER_BINDING)
    assert path.exists()
    native._reports_login_cancel(pending['code'], BINDING)
    assert not path.exists()
    site = native.web_login_start()
    native._reports_login_cancel(site['code'], BINDING)
    assert native._web_login_path(site['code']).exists()


def test_reports_expiry_and_closed_binding_schema(native):
    for bad in ('', 'a'*63, 'A'*64, '../private', 5, None):
        with pytest.raises(HTTPException):native._reports_login_start(bad)
    pending = native._reports_login_start(BINDING)
    path = native._web_login_path(pending['code'])
    record = json.loads(path.read_text());record['created'] = time.time() - 301
    path.write_text(json.dumps(record))
    with pytest.raises(HTTPException) as error:
        native._reports_login_claim(pending['code'], BINDING)
    assert error.value.status_code == 410 and not path.exists()


def test_first_confirmed_account_wins_and_concurrent_claim_is_one_use(native):
    pending = native._reports_login_start(BINDING)
    def attempt(chat):
        try:native._web_login_confirm(pending['code'], chat);return (chat, 200)
        except HTTPException as error:return (chat, error.status_code)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, (CHAT, CHAT+1)))
    assert sorted(status for _,status in results) == [200,409]
    winner = next(chat for chat,status in results if status==200)
    assert native._web_login_confirm(pending['code'], winner) == {'ok': True}
    def take(_):
        try:return native._reports_login_claim(pending['code'], BINDING)
        except HTTPException as error:return {'status':error.status_code}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(take, (0,1)))
    assert {'ready':True,'chat_id':winner} in results and {'status':404} in results


def test_existing_site_login_still_returns_its_regular_owner_session(native):
    pending = native.web_login_start()
    assert native.web_login_claim(native.WebLoginClaimRequest(code=pending['code'])) == {'ready':False}
    assert confirm(native, pending['code']).status_code == 200
    claimed = native.web_login_claim(native.WebLoginClaimRequest(code=pending['code']))
    assert claimed['ready'] and native._project_owner(session=claimed['session']) == CHAT


@pytest.fixture
def grants(native, monkeypatch):
    values, writes = {}, []
    def permission(chat):return dict(values.get(chat, {'allowed':False}))
    def setter(chat, allowed, *, by):
        writes.append((chat,allowed,by));values[chat]={'allowed':allowed,'updated_at':123.,'generation':'private-internal'}
        return permission(chat)
    monkeypatch.setattr(reports_access, 'account_permission', permission, raising=False)
    monkeypatch.setattr(reports_access, 'set_account_permission', setter, raising=False)
    native.users_touch(CHAT, name='Учебный руководитель')
    return TestClient(native.app), writes


def test_admin_checkbox_only_updates_reports_permission_not_paid_or_editor_rights(native, grants, monkeypatch):
    client, writes = grants
    before = native.access_status(CHAT)
    monkeypatch.setattr(native, 'access_grant', lambda *a,**k:pytest.fail('not a paid grant'))
    monkeypatch.setattr(native, 'access_grant_notify', lambda *a,**k:pytest.fail('no notification'))
    session = native._telegram_session(ADMIN, [])
    response = client.post('/access/admin/reports', json={'session':session,'chat':CHAT,'allowed':True})
    assert response.status_code == 200,response.text
    assert response.json() == {'ok':True,'chat':CHAT,'reports_access':{'allowed':True,'updated_at':123.}}
    assert 'no-store' in response.headers['cache-control']
    assert writes == [(CHAT,True,ADMIN)]
    overview = client.post('/access/admin/overview',json={'key':KEY}).json()
    person = next(p for p in overview['people'] if p['chat']==CHAT)
    assert person['reports_access'] == {'allowed':True,'updated_at':123.}
    assert 'private-internal' not in json.dumps(person)
    assert native.access_status(CHAT) == before
    response=client.post('/access/admin/reports',json={'key':KEY,'chat':CHAT,'allowed':False})
    assert response.status_code == 200 and response.json()['reports_access']['allowed'] is False
    assert not native.admin_key_allowed('viewer-password')


@pytest.mark.parametrize('non_personal_chat', [-10051001000, 2**63])
def test_real_reports_reader_does_not_break_native_overview_for_non_personal_chats(
        native, monkeypatch, tmp_path, non_personal_chat):
    monkeypatch.setenv('DEVELOPAID_REPORTS_DIR', str(tmp_path / 'reports'))
    native.users_touch(CHAT, name='Учебный руководитель')
    native.users_touch(non_personal_chat, name='Учебная запись другого типа')
    reports_access.set_account_permission(CHAT, True, by=ADMIN)
    before = native.access_status(CHAT)
    client = TestClient(native.app, raise_server_exceptions=False)
    response = client.post('/access/admin/overview', json={'key': KEY})
    assert response.status_code == 200
    people = {person['chat']: person for person in response.json()['people']}
    assert people[CHAT]['reports_access']['allowed'] is True
    assert people[non_personal_chat]['reports_access'] == {'allowed': False}
    assert native.access_status(CHAT) == before
    # Overview adapts a mixed native registry; the personal identity API stays strict.
    with pytest.raises(reports_access.AccessProblem):
        reports_access.account_permission(non_personal_chat)
    assert client.post('/access/admin/reports', json={
        'key': KEY, 'chat': non_personal_chat, 'allowed': True}).status_code == 400
    assert not (reports_access.directory() / 'people' / f'{non_personal_chat}.json').exists()


def test_ordinary_identity_or_viewer_cookie_cannot_check_their_own_box(native, grants):
    client,writes=grants
    ordinary=native._telegram_session(CHAT,[])
    client.cookies.set('developaid_reports_view','synthetic-viewer-cookie')
    for credentials in ({},{'session':ordinary},{'key':'wrong-owner-key'}):
        response=client.post('/access/admin/reports',json={**credentials,'chat':CHAT,'allowed':True})
        assert response.status_code==403 and 'no-store' in response.headers['cache-control']
    assert writes==[]


@pytest.mark.parametrize('bad', ['true',1,0,None,{},[]])
def test_checkbox_requires_an_actual_boolean(native,grants,bad):
    client,writes=grants
    response=client.post('/access/admin/reports',json={'key':KEY,'chat':CHAT,'allowed':bad})
    assert response.status_code==422 and 'no-store' in response.headers['cache-control']
    assert not writes


def test_unknown_account_and_extra_permissions_are_rejected(native,grants):
    client,writes=grants
    assert client.post('/access/admin/reports',json={'key':KEY,'chat':CHAT+100,'allowed':True}).status_code==400
    assert client.post('/access/admin/reports',json={'key':KEY,'chat':CHAT,'allowed':True,'admin':True}).status_code==422
    assert not writes


def test_admin_refusals_do_not_echo_secret_body_and_are_bounded(native,grants):
    client,writes=grants
    response=client.post('/access/admin/reports',content='{"key":"'+('private-canary-'*2000)+'"}')
    assert response.status_code==413 and 'private-canary' not in response.text
    assert 'no-store' in response.headers['cache-control']
    response=client.post('/access/admin/reports',content='{"key":"secret-\\ud800","chat":51001,"allowed":true}',
                         headers={'Content-Type':'application/json'})
    assert response.status_code==403 and 'secret-' not in response.text
    assert 'no-store' in response.headers['cache-control'] and not writes
