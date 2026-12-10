"""Fresh recipient, scoped native jobs and complete document-card ownership.

All identities, sources and keys below are synthetic. Old editor APIs keep
their administrator gate; tests exercise the normal create → claim → viewer.
"""
import base64
import copy
import gzip
import json
import os
from pathlib import Path
import time

import pytest
from fastapi.testclient import TestClient

import main_registry
import developaid_demo_project_view as viewer
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
from tests.test_contract_relative_gpr_calendar import card, ROW, PROJECT, CUT

core = main_registry.core
KEY = 'synthetic-scope-owner-key'


@pytest.fixture
def fixture(card, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123456:synthetic-demo-scope')
    monkeypatch.setenv('DEVELOPAID_ADMIN_IDS', '777')
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    monkeypatch.setattr(contracts, 'build', lambda *a, **k: {'rows': [copy.deepcopy(ROW)], 'cut': CUT})
    core._DEMO_ALIVE_CACHE.clear()
    return TestClient(core.app), card


def issue(admin, blocks=('monitor',), project=PROJECT):
    result = admin.post('/access/admin/demo/create', json={
        'key': KEY, 'days': 5, 'blocks': list(blocks), 'monitor_project': project})
    assert result.status_code == 200, result.text
    return result.json()['code']


def recipient(code):
    client = TestClient(core.app)
    result = client.post('/demo/claim', json={'code': code})
    assert result.status_code == 200, result.text
    assert client.cookies.get(core.DEMO_COOKIE)
    return client, result.json()


def native(client, path, **body):
    return client.post('/demo-view/native/' + path, json=body)


def complete(client, start, path='contracts/result'):
    assert start.status_code in (200, 202), start.text
    ticket = start.json()['ticket']
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = native(client, path, ticket=ticket)
        if result.status_code != 202:
            assert result.status_code == 200, result.text
            return result.json()
        time.sleep(.005)
    pytest.fail('Bounded synthetic native job did not finish')


def card_bytes(client, start):
    assert start.status_code in (200, 202), start.text
    ticket, raw, offset = start.json()['ticket'], bytearray(), 0
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        response = native(client, 'contracts/card-v1/result-part', ticket=ticket, offset=offset, accept_gzip=True)
        if response.status_code == 202:
            time.sleep(.005)
            continue
        assert response.status_code == 200, response.text
        part = response.json()['result_part']
        data = base64.b64decode(part['content_base64']); raw.extend(data); offset += len(data)
        if offset == part['total_bytes']:
            return ticket, json.loads(gzip.decompress(raw) if part['encoding'] == 'gzip' else raw)
    pytest.fail('Bounded synthetic native card did not finish')


def test_fresh_recipient_uses_native_monitor_register_and_full_sealed_card(fixture, monkeypatch):
    admin, _ = fixture
    browser, claimed = recipient(issue(admin))
    assert claimed['sections'][0]['path'] == '/demo-view/monitor'
    page = browser.get(claimed['sections'][0]['path'])
    assert page.status_code == 200 and 'scoped-readonly' in page.text
    assert 'function adminKey(){return \'\'}' in page.text
    assert PROJECT in page.text and 'Только просмотр' in page.text
    assert 'demo-view/native/' in page.text and 'id="contractsTab"' in page.text
    monkeypatch.setattr(monitor, 'build', lambda project, **k: {'project': project, 'cut': CUT})
    view = complete(browser, native(browser, 'view', project=PROJECT, cut=CUT, background=True), 'view/result')
    assert view['snapshot']['project'] == PROJECT
    register = complete(browser, native(browser, 'contracts/build', project=PROJECT, cut=CUT))
    assert register['ok'] and register['register']['rows'][0]['id'] == ROW['id']
    ticket, value = card_bytes(browser, native(browser, 'contracts/card-v1/documents',
        project=PROJECT, cut=CUT, contract_id=ROW['id']))
    assert value['ok'] and value['contract_id'] == ROW['id']
    assert value['documents'] and value['gpr']['source']['sha256']
    assert all(key in value for key in ('plan', 'fact', 'control', 'comparison'))
    assert browser.post('/monitor/contracts/card-v1/result-part', json={'ticket': ticket, 'offset': 0}).status_code == 403
    stored = b''.join(p.read_bytes() for p in (monitor._SNAPSHOT_DIR/'.demo_contract_native_jobs').iterdir() if p.is_file())
    assert KEY.encode() not in stored and claimed['session'].encode() not in stored


def test_monitor_only_denies_other_sections_projects_writes_exports_and_admin(fixture, monkeypatch):
    admin, _ = fixture
    browser, claimed = recipient(issue(admin))
    assert browser.get('/demo-view/report').status_code == 403
    assert browser.post('/demo-view/api/report/snapshot', json={'date': CUT, 'period': 'week'}).status_code == 403
    assert browser.get('/reports/').status_code in (200, 303)
    assert browser.get('/reports/api/session').status_code != 200
    for path in ('contracts/build', 'view', 'gpr-view'):
        body = {'project': 'Foreign project', 'cut': CUT}
        if path == 'view': body['background'] = True
        assert native(browser, path, **body).status_code == 403
    for path in ('contracts/term', 'contracts/card-v1/document-upload', 'contracts/card-v1/document-confirm',
                 'contracts/gpr.xlsx', 'contracts/card-v1/gpr.xlsx', 'contracts/disk/apply',
                 'finance-management/apply', '../access/admin/demo/list'):
        assert native(browser, path, project=PROJECT, cut=CUT).status_code in (403, 404)
    for path in ('/access/admin/overview', '/access/admin/demo/list', '/monitor/view', '/monitor/report/projects'):
        assert browser.post(path, json={'session': claimed['session'], 'project': PROJECT, 'cut': CUT}).status_code == 403
    assert native(browser, 'contracts/build', project=PROJECT, cut=CUT, key=KEY).status_code == 400
    assert native(browser, 'contracts/build', project=PROJECT, cut=CUT, profile_stages=True).status_code == 400
    assert native(browser, 'contracts/build', project=PROJECT, cut=CUT, _readonly={}).status_code == 400
    assert native(browser, 'contracts/build', project=PROJECT, cut=CUT,
                  session=claimed['session']).status_code == 400


def test_ready_native_card_and_register_recheck_live_revoke_expiry_foreign_cookie_and_sources(fixture):
    admin, card = fixture
    code = issue(admin)
    browser, claimed = recipient(code)
    register = complete(browser, native(browser, 'contracts/build', project=PROJECT, cut=CUT))
    ticket, _ = card_bytes(browser, native(browser, 'contracts/card-v1/documents',
        project=PROJECT, cut=CUT, contract_id=ROW['id']))
    foreign, _ = recipient(issue(admin))
    assert native(foreign, 'contracts/result', ticket=register['ticket']).status_code == 404
    assert native(foreign, 'contracts/card-v1/result-part', ticket=ticket, offset=0).status_code == 404
    # Simulate another worker's authoritative revoke, keeping the old local
    # 60-second alive cache populated. New viewer must still refuse immediately.
    assert core.demo_session_info(claimed['chat_id'])[0]
    record = core._demo_read(code); record['revoked'] = True; core._demo_write(record)
    assert native(browser, 'contracts/result', ticket=register['ticket']).status_code == 403
    assert native(browser, 'contracts/card-v1/result-part', ticket=ticket, offset=0).status_code == 403
    assert browser.get('/demo-view/monitor').status_code == 403
    record['revoked'] = False; record['expires'] = time.time() - 1; core._demo_write(record)
    assert native(browser, 'contracts/result', ticket=register['ticket']).status_code == 403
    # A non-demo Telegram session, header/body token, or admin key never turns
    # the scoped surface into an administrative login.
    for cookie in ('invalid', core._telegram_session(12345, [])):
        clean = TestClient(core.app); clean.cookies.set(core.DEMO_COOKIE, cookie)
        assert clean.get('/demo-view/monitor').status_code == 403
    clean = TestClient(core.app)
    assert clean.get('/demo-view/monitor', headers={'X-Plato-Session': claimed['session']}).status_code == 403
    fresh, _ = recipient(issue(admin))
    fresh_ticket, _ = card_bytes(fresh, native(fresh, 'contracts/card-v1/documents',
        project=PROJECT, cut=CUT, contract_id=ROW['id']))
    source_path = card[0]/(card[1]+'.json')
    metadata = json.loads(source_path.read_text()); metadata['filename'] = 'Changed synthetic source.pdf'
    source_path.write_text(json.dumps(metadata), encoding='utf-8')
    stale = native(fresh, 'contracts/card-v1/result-part', ticket=fresh_ticket, offset=0)
    assert stale.status_code == 409, stale.text


def test_project_must_be_explicit_in_authoritative_invite_and_legacy_links_fail_closed(fixture):
    admin, _ = fixture
    for project in ('', 'Not a project', '../Other project'):
        response = admin.post('/access/admin/demo/create', json={'key': KEY, 'days': 5,
            'blocks': ['monitor'], 'monitor_project': project})
        assert response.status_code == 400
    code = issue(admin); record = core._demo_read(code); del record['monitor_project']; core._demo_write(record)
    browser, _ = recipient(code)
    response = browser.get('/demo-view/monitor')
    assert response.status_code == 403 and viewer.UNBOUND in response.text
    assert 'id="keyBtn"' not in response.text


def test_native_people_and_crew_reads_keep_cookie_project_and_live_grant_binding(fixture, monkeypatch):
    admin, _ = fixture
    code = issue(admin)
    client, _ = recipient(code)
    monkeypatch.setattr(monitor, 'build', lambda project, *a, **k: {'cut': CUT, 'schedule': {'rows': []}})
    for path, field in [('daily/summary', 'upto'), ('crew', 'date')]:
        url = '/demo-view/native-get/' + path
        params = {'project': PROJECT, field: CUT, 'session': ''}
        response = client.get(url, params=params)
        assert response.status_code == 200, response.text
        assert response.headers['cache-control'] == 'private, no-store'
        assert client.get(url, params=dict(params, project='Foreign')).status_code == 403
        assert client.get(url, params=dict(params, session='foreign-token')).status_code == 400
        assert client.get(url, params=[('project', PROJECT), ('project', 'Foreign'), (field, CUT)]).status_code == 400
        assert TestClient(core.app).get(url, params=params, headers={'X-Developaid-Admin-Key': KEY}).status_code == 403
    record = core._demo_read(code); record['revoked'] = True; core._demo_write(record)
    assert client.get('/demo-view/native-get/crew', params={'project': PROJECT, 'date': CUT}).status_code == 403


def test_owner_editor_access_stays_full_and_scope_cannot_be_submitted_to_legacy_routes(fixture, monkeypatch):
    admin, _ = fixture
    monkeypatch.setattr(monitor, 'build', lambda project, **k: {'project': project})
    assert admin.post('/monitor/view', json={'key': KEY, 'project': PROJECT, 'cut': CUT}).status_code == 200
    assert admin.post('/monitor/view', json={'project': PROJECT, 'cut': CUT, '_readonly': {'project': PROJECT}}).status_code == 403


def test_report_only_stores_selected_native_projection_and_redacts_legal_findings(fixture, monkeypatch):
    admin, _ = fixture
    client, _ = recipient(issue(admin, ['report']))
    private_marker = 'SYNTHETIC-CLOSED-LEGAL-MARKER'
    monkeypatch.setattr(viewer.management, 'build', lambda *a, **k: {
        'legal': {'state': 'ok', 'detail': private_marker},
        'findings': [{'topic': 'Споры', 'text': private_marker}, {'topic': 'Срок', 'text': 'Allowed'}]})
    def sections(report, *, finance_link):
        assert finance_link is False and report['legal']['state'] == 'closed'
        assert private_marker not in json.dumps(report)
        return {'report': {'state': 'ok', 'html': '<p>Allowed report</p>'},
                'budget': {'html': 'SYNTHETIC-OTHER-SECTION'}, 'gpr': {'html': 'SYNTHETIC-OTHER-GPR'}}
    monkeypatch.setattr(viewer.presentation, 'sections', sections)
    started = client.post('/demo-view/api/report/snapshot', json={'date': CUT, 'period': 'week'})
    assert started.status_code in (200, 202), started.text
    ticket = started.json()['ticket']
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = client.post('/demo-view/api/report/result', json={'ticket': ticket})
        if result.status_code != 202: break
        time.sleep(.005)
    assert result.status_code == 200 and result.json()['content']['html'] == '<p>Allowed report</p>'
    assert 'SYNTHETIC-OTHER-' not in result.text and private_marker not in result.text
    assert client.get('/demo-view/monitor').status_code == 403
    assert native(client, 'contracts/build', project=PROJECT, cut=CUT).status_code == 403
    assert client.post('/demo-view/api/report/snapshot', json={
        'date': CUT, 'period': 'week', 'project': 'Foreign project'}).status_code == 400
    assert client.post('/demo-view/api/report/snapshot', json={'date': CUT, 'period': 'week'},
        headers={'Origin': 'https://foreign.invalid'}).status_code == 403


def test_remote_scope_is_fresh_and_older_authority_without_project_fails_closed(fixture, monkeypatch):
    admin, _ = fixture
    client, claimed = recipient(issue(admin))
    calls = []
    grant = core._demo_info_local(claimed['chat_id'])
    monkeypatch.setattr(core, '_projects_remote_url', lambda path: 'https://authority.invalid'+path)
    def authority(url, body, timeout):
        assert set(body) == {'chat', 'sign'} and body['chat'] == claimed['chat_id']
        calls.append(url)
        return dict(grant)
    monkeypatch.setattr(core, '_core_post', authority)
    assert client.get('/demo-view/monitor').status_code == 200
    grant.pop('monitor_project')
    assert client.get('/demo-view/monitor').status_code == 403
    grant['alive'] = False
    assert client.get('/demo-view/monitor').status_code == 403
    assert len(calls) >= 3


@pytest.mark.parametrize('width', [390, 1280])
def test_native_admin_form_to_fresh_recipient_register_and_card_in_browser(fixture, width):
    from playwright.sync_api import sync_playwright, expect
    from tests import browser
    errors, dialogs, requests = [], [], []
    executable = browser.chromium_or_skip()
    with browser.serve(core.app, 19338) as base, sync_playwright() as pw:
        engine = pw.chromium.launch(executable_path=str(executable), args=['--no-sandbox'])
        owner = engine.new_context()
        owner.add_init_script("localStorage.setItem('developaid_web_session'," +
            json.dumps(core._telegram_session(777, [])) + ")")
        page = owner.new_page()
        page.goto(base, wait_until='domcontentloaded')
        page.click('#tariffsButton'); page.click('#cabTabAdmin')
        page.wait_for_selector('#demoInviteBlocks .demo-block')
        page.check('#demoInviteBlocks .demo-block[value="monitor"]')
        page.select_option('#demoInviteProject', PROJECT)
        with page.expect_response('**/access/admin/demo/create') as response:
            page.locator('#demoInviteDays button').first.click()
        assert response.value.status == 200
        code = response.value.json()['code']
        # A separate browser context starts with neither localStorage nor cookie.
        fresh = engine.new_context(viewport={'width': width, 'height': 844})
        page = fresh.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.on('dialog', lambda dialog: (dialogs.append(dialog.message), dialog.dismiss()))
        page.on('request', lambda request: requests.append(request.url))
        page.goto(base + '/demo/' + code, wait_until='domcontentloaded')
        assert page.evaluate('localStorage.length') == 0
        page.click('#demoEnter'); page.wait_for_url('**/demo-view/monitor')
        assert page.input_value('#project') == PROJECT
        assert page.locator('#project').get_attribute('readonly') is not None
        assert not page.locator('#loginBox').is_visible()
        page.click('#contractsTab')
        expect(page.locator('#contractsRows tr.contract-row')).to_have_count(1, timeout=15000)
        page.locator('#contractsRows .contract-open').click()
        expect(page.locator('#contractDialog')).to_be_visible()
        expect(page.locator('#contractDocuments [data-document-sha]')).to_have_count(1, timeout=15000)
        assert not page.locator('#contractUploadArea').is_visible()
        assert not page.locator('#dataTab').is_visible()
        assert not dialogs and not errors, (dialogs, errors)
        assert any('/demo-view/native/contracts/card-v1/result-part' in url for url in requests)
        assert not any('/monitor/contracts/' in url for url in requests)
        assert page.evaluate('adminKey()') == ''
        proof = os.getenv('DEMO_PROJECT_VIEW_PROOF_DIR')
        if proof:
            destination = Path(proof); destination.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(destination/f'recipient-card-{width}.png'))
        denied = page.evaluate("async()=> (await fetch('/demo-view/report')).status")
        assert denied == 403
        fresh.close(); owner.close(); engine.close()
