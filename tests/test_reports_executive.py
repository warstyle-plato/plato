"""A verified Telegram account and an explicit reports flag are both required."""
from __future__ import annotations

import json
import hashlib
import time
import concurrent.futures
import threading
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from lxml import html
import pytest

import developaid_reports_access as access
import developaid_reports_results as results

ADMIN = 'executive-administrator-test'
VIEW = 'obsolete-view-password-test'
MARKET = 'executive-market-test'
USER = 610001
ADMIN_ID = 610099


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', ADMIN)
    monkeypatch.setenv('MARKET_CABINET_KEY', MARKET)
    monkeypatch.setenv('DEVELOPAID_ADMIN_IDS', str(ADMIN_ID))
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'synthetic-executive-bot-token')
    monkeypatch.setenv('TELEGRAM_BOT_USERNAME', 'developaid_test_bot')
    monkeypatch.setenv('DEVELOPAID_REPORTS_DIR', str(tmp_path / 'reports'))
    import main_registry
    import developaid_monitor as monitor
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path / 'monitor')
    monitor._project_dir('Учебный проект')
    monkeypatch.setattr(main_registry.core, 'COMMIT', 'a' * 40)
    monkeypatch.setattr(main_registry.core, '_PROJECTS_DIR', tmp_path / 'projects')
    monkeypatch.setattr(main_registry.core, '_MO_CALC_API_URL', '')
    monkeypatch.setattr(main_registry.core, '_monitor_report_projects', lambda: {
        'projects': [{'project': 'Учебный проект'}], 'sales_projects': []})
    from tests.reports_app_fixture import installed_reports_client
    with installed_reports_client(main_registry.app, main_registry.core, monkeypatch) as viewer:
        yield viewer


def begin_and_confirm(client, chat=USER):
    import main_registry
    started = client.post('/reports/api/auth/start', json={})
    assert started.status_code == 200, started.text
    data = started.json()
    assert set(data) == {'link', 'display_code', 'ttl_seconds'}
    code = parse_qs(urlsplit(data['link']).query)['start'][0].removeprefix('login_')
    confirmed = client.post('/auth/telegram/confirm', json={
        'code': code, 'chat_id': chat, 'name': 'Учебный руководитель',
        'sign': main_registry.core._web_login_sign(code, chat)})
    assert confirmed.status_code == 200, confirmed.text
    return started, code


def login(client, chat=USER, allow=True):
    begin_and_confirm(client, chat)
    claimed = client.post('/reports/api/auth/claim', json={})
    assert claimed.status_code == 200 and claimed.json()['ready']
    if allow:
        granted = client.post('/access/admin/reports', json={'key': ADMIN, 'chat': chat, 'allowed': True})
        assert granted.status_code == 200, granted.text
        assert client.get('/reports/api/session').json()['authorized'] is True
    return claimed


def test_missing_identity_is_closed_without_project_disclosure(client):
    response = client.get('/reports/api/session')
    assert response.status_code == 401 and 'Учебный проект' not in response.text
    assert 'no-store' in response.headers['cache-control']


def test_telegram_challenge_is_browser_bound_and_never_issues_general_session(client):
    started, code = begin_and_confirm(client)
    header = started.headers['set-cookie']
    assert all(flag in header for flag in ('HttpOnly', 'Secure', 'SameSite=strict', 'Path=/reports'))
    assert 'session' not in started.json()
    other = TestClient(client.app, base_url='https://testserver')
    assert other.post('/reports/api/auth/claim', json={}).status_code == 404
    assert client.post('/auth/telegram/claim', json={'code': code}).status_code == 403
    resumed = client.get('/reports/api/auth/pending')
    assert resumed.status_code == 200 and resumed.json()['display_code'] == started.json()['display_code']
    claimed = client.post('/reports/api/auth/claim', json={})
    assert claimed.status_code == 200 and claimed.json()['ready']
    assert 'session' not in claimed.json() and 'chat_id' not in claimed.json()
    assert client.post('/reports/api/auth/claim', json={}).status_code == 404


def test_pending_account_has_no_results_until_admin_checkbox_and_needs_no_new_login(client):
    login(client, allow=False)
    response = client.get('/reports/api/session')
    assert response.json()['authenticated'] is True and response.json()['authorized'] is False
    assert response.json()['account']['id'] == USER and 'projects' not in response.json()
    assert client.post('/reports/api/snapshot', json={}).status_code == 403
    assert client.post('/access/admin/reports', json={'chat': USER, 'allowed': True}).status_code == 403
    granted = client.post('/access/admin/reports', json={'key': ADMIN, 'chat': USER, 'allowed': True})
    assert granted.status_code == 200 and granted.json()['reports_access']['allowed']
    assert client.get('/reports/api/session').json()['projects'] == [{'project': 'Учебный проект'}]
    assert client.post('/monitor/notes', json={'project': 'Учебный проект', 'key': VIEW}).status_code == 403


def test_revoke_applies_to_other_workers_and_regrant_never_revives_old_cookie(client):
    login(client)
    cookie = client.cookies.get(access.COOKIE)
    other = TestClient(client.app, base_url='https://testserver')
    other.cookies.set(access.COOKIE, cookie, path='/reports')
    assert other.get('/reports/api/session').json()['authorized']
    assert client.post('/access/admin/reports', json={'key': ADMIN, 'chat': USER, 'allowed': False}).status_code == 200
    assert other.get('/reports/api/session').status_code == 401
    assert client.post('/access/admin/reports', json={'key': ADMIN, 'chat': USER, 'allowed': True}).status_code == 200
    assert other.get('/reports/api/session').status_code == 401
    login(other)
    assert other.get('/reports/api/session').json()['authorized']


@pytest.mark.parametrize('operation', ['/reports/api/logout', '/reports/api/auth/cancel', '/reports/api/auth/start'])
def test_late_claim_response_cannot_restore_login_after_cancel(client, monkeypatch, operation):
    import main_registry
    access.set_account_permission(USER, True, by=ADMIN_ID)
    begin_and_confirm(client)
    other = TestClient(client.app, base_url='https://testserver')
    other.cookies.set(access.CHALLENGE_COOKIE, client.cookies.get(access.CHALLENGE_COOKIE), path='/reports')
    consumed, resume = threading.Event(), threading.Event()
    native_claim = main_registry.core._reports_login_claim
    def held(*args):
        value = native_claim(*args)
        consumed.set()
        assert resume.wait(5)
        return value
    monkeypatch.setattr(main_registry.core, '_reports_login_claim', held)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        late = pool.submit(client.post, '/reports/api/auth/claim', json={})
        assert consumed.wait(5)
        canceled = pool.submit(other.post, operation, json={})
        resume.set()
        response = late.result(timeout=5)
        assert response.status_code == 200 and response.json()['ready']
        assert canceled.result(timeout=5).status_code in {200, 204}
    # Even a delayed HTTP Set-Cookie is now just a revoked selector.
    assert client.cookies.get(access.COOKIE)
    assert client.get('/reports/api/session').status_code == 401


def test_cookie_is_readonly_private_and_logout_revokes_it(client, monkeypatch):
    claimed = login(client)
    assert all(flag in claimed.headers['set-cookie'] for flag in ('HttpOnly', 'Secure', 'SameSite=strict', 'Path=/reports'))
    cookie = client.cookies.get(access.COOKIE)
    assert client.post('/reports/api/logout', json={}).status_code == 204
    client.cookies.set(access.COOKIE, cookie, domain='testserver.local', path='/reports')
    assert client.get('/reports/api/session').status_code == 401
    login(client)
    now = time.time()
    monkeypatch.setattr(access.time, 'time', lambda: now + access.SESSION_SECONDS + 1)
    assert client.get('/reports/api/session').status_code == 401


def test_password_paths_cannot_bypass_personal_permissions(client):
    root = access.directory(); root.mkdir(parents=True, exist_ok=True)
    root.joinpath('access.json').write_text(json.dumps({'password_hash': '0'*64, 'salt':'1'*64,
        'generation':'2'*32,'iterations':600000,'version':1}))
    old_cookie='A'*43
    sessions=root/'sessions';sessions.mkdir()
    sessions.joinpath(hashlib.sha256(old_cookie.encode()).hexdigest()+'.json').write_text(json.dumps({
        'scope':access.SCOPE,'generation':'2'*32,'expires':int(time.time())+86400}))
    client.cookies.set(access.COOKIE,old_cookie,path='/reports')
    assert client.post('/reports/api/login', json={'password': VIEW}).status_code == 410
    assert client.post('/reports/admin/access', headers={'X-Developaid-Admin-Key': ADMIN}, json={'password': VIEW}).status_code == 410
    assert client.get('/reports/api/session').status_code == 401


def test_auth_origins_schema_body_limits_and_shared_rate_limit(client):
    assert client.post('/reports/api/auth/start', headers={'Origin': 'https://other.invalid'}, json={}).status_code == 403
    assert client.post('/reports/api/auth/start', json={'chat': USER}).status_code == 422
    response = client.post('/reports/api/auth/start', content='{"private":"' + 'x'*20000 + '"}')
    assert response.status_code == 413 and 'x'*10 not in response.text
    for _ in range(20):
        assert client.post('/reports/api/auth/start', json={}).status_code == 200
    other = TestClient(client.app, base_url='https://testserver')
    assert other.post('/reports/api/auth/start', json={}).status_code == 429


def test_production_https_origin_survives_tls_proxy_without_trusting_forwarded_headers(client):
    proxy = TestClient(client.app, base_url='http://developaid.ru')
    assert proxy.post('/reports/api/auth/start', headers={'Origin': 'https://developaid.ru'}, json={}).status_code == 200
    assert proxy.post('/reports/api/auth/start', headers={'Origin': 'http://developaid.ru'}, json={}).status_code == 403
    assert proxy.post('/reports/api/auth/start', headers={'Origin': 'https://other.invalid'}, json={}).status_code == 403
    assert proxy.post('/reports/api/auth/start', headers={
        'Origin': 'https://developaid.ru', 'Sec-Fetch-Site': 'cross-site'}, json={}).status_code == 403
    assert client.post('/reports/api/auth/start', headers={
        'Origin': 'https://developaid.ru', 'X-Forwarded-Host': 'developaid.ru',
        'X-Forwarded-Proto': 'https'}, json={}).status_code == 403


def test_login_has_no_third_party_counter(client, monkeypatch):
    import yandex_metrika
    monkeypatch.setenv(yandex_metrika.ENV_NAME, '12345678')
    assert 'mc.yandex' not in client.get('/reports/').text


def test_native_sections_keep_numbers_and_remove_editor_topics(monkeypatch, tmp_path):
    import developaid_monitor as monitor
    import developaid_management_report as report
    from tests.test_management_report_budget_articles import _setup
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path / 'monitor')
    source = _setup()
    source['findings'] += [dict(topic='Продажи', text='DEDICATED_SALES_DETAIL'),
                           dict(topic='Бюджет месяца', text='DEDICATED_BUDGET_DETAIL'),
                           dict(topic='Открытые вопросы', text='UNIQUE_QUESTION')]
    native = html.fragment_fromstring(report.render_html(source), create_parent='div')
    sections = results.sections(source)
    assert set(sections) == {'report', 'gpr', 'budget', 'sales'}
    summary = sections['report']['html']
    assert 'UNIQUE_QUESTION' in summary
    assert 'DEDICATED_SALES_DETAIL' not in summary and 'DEDICATED_BUDGET_DETAIL' not in summary
    assert 'block-sales' not in summary and 'block-budget' not in summary and 'block-build' not in summary
    budget = html.fragment_fromstring(sections['budget']['html'], create_parent='div')
    assert [r.text_content() for r in native.xpath('.//table[contains(@class,"articles")]//tr')] == [r.text_content() for r in budget.xpath('.//table[contains(@class,"articles")]//tr')]
    for key, section in sections.items():
        node = html.fragment_fromstring(section['html'], create_parent='div')
        assert not node.xpath('.//script|.//form|.//input|.//textarea|.//select|.//button'), key
        assert not node.xpath('.//a[starts-with(@href,"/monitor") or starts-with(@href,"/cabinet")]'), key


def test_snapshot_is_a_single_owner_bound_read_of_all_sections(client, monkeypatch):
    import developaid_reports_executive as executive
    import developaid_management_report_jobs as jobs
    login(client)
    calls = []
    monkeypatch.setattr(executive.ledgers, 'snapshot_job_context', lambda project: {'project': project})
    monkeypatch.setattr(executive.ledgers, 'validate_snapshot_job_context', lambda context: None)
    def build(project, period, date, *, executive_photos=False, cache_failures=None):
        calls.append((project, period, date))
        return {'built': {'at': '2026-12-05T12:00+03:00'}}
    monkeypatch.setattr(executive.management, 'build', build)
    monkeypatch.setattr(executive.presentation, 'sections', lambda report: {key: {'html': '<p>REAL_' + key + '</p>', 'state': 'ok'} for key in ('report','gpr','budget','sales')})
    class Market:
        def build_report(self, project, **kwargs):
            calls.append(('market', project))
            return {'subject': {'project_id': '1', 'project_name': project}, 'blocks': []}
    monkeypatch.setattr(client.app.state, 'market_discovery_service', Market(), raising=False)
    started = client.post('/reports/api/snapshot', json={'project': 'Учебный проект', 'date': executive.today(), 'period': 'week'})
    assert started.status_code == 202, started.text
    ticket = started.json()['ticket']
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        response = client.post('/reports/api/result', json={'ticket': ticket})
        if response.status_code != 202: break
        time.sleep(.01)
    assert response.status_code == 200, response.text
    assert set(response.json()['sections']) == {'report','gpr','budget','sales','market'}
    assert response.json()['sections']['market']['state'] == 'loading'
    assert len(calls) == 1
    other = TestClient(client.app, base_url='https://testserver')
    login(other)
    assert other.post('/reports/api/result', json={'ticket': ticket}).status_code == 404
    assert client.post('/reports/api/result', json={'ticket': ticket}).status_code == 200
    assert len(calls) == 1
    assert client.get('/reports/api/session').json()['selected_project'] == 'Учебный проект'
    assert client.post('/reports/api/logout', json={}).status_code == 204
    login(client)
    assert client.get('/reports/api/session').json()['selected_project'] == 'Учебный проект'
    other = TestClient(client.app, base_url='https://testserver')
    login(other, chat=USER + 1, allow=False)
    assert 'selected_project' not in other.get('/reports/api/session').json()
    access.set_account_permission(USER + 1, True, by=ADMIN_ID)
    assert other.get('/reports/api/session').json()['selected_project'] == ''
    import main_registry
    monkeypatch.setattr(main_registry.core, '_monitor_report_projects', lambda: {'projects': [], 'sales_projects': []})
    assert client.get('/reports/api/session').json()['selected_project'] == ''


def test_slow_market_does_not_hold_project_snapshot(client, monkeypatch):
    from threading import Event
    import developaid_reports_executive as executive

    login(client)
    monkeypatch.setattr(executive, 'MARKET_WAIT_SECONDS', .1)
    monkeypatch.setattr(executive.ledgers, 'snapshot_job_context', lambda project: {})
    monkeypatch.setattr(executive.ledgers, 'validate_snapshot_job_context', lambda context: None)
    monkeypatch.setattr(executive.management, 'build',
                        lambda *a, **k: {'built': {'at': '2026-12-05T12:00+03:00'}})
    monkeypatch.setattr(executive.presentation, 'sections', lambda report: {
        key: {'html': '<p>Готово</p>', 'state': 'ok'}
        for key in ('report', 'gpr', 'budget', 'sales')
    })
    release, started = Event(), Event()

    class SlowMarket:
        def build_report(self, project, **kwargs):
            started.set()
            release.wait(5)
            return {}

    monkeypatch.setattr(client.app.state, 'market_discovery_service', SlowMarket(), raising=False)
    try:
        job = client.post('/reports/api/snapshot', json={
            'project': 'Учебный проект', 'date': executive.today(), 'period': 'week',
        })
        assert job.status_code == 202
        assert not started.is_set()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            response = client.post('/reports/api/result', json={'ticket': job.json()['ticket']})
            if response.status_code != 202:
                break
            time.sleep(.02)
        assert response.status_code == 200, response.text
        sections = response.json()['sections']
        assert all(sections[key]['state'] == 'ok' for key in ('report', 'gpr', 'budget', 'sales'))
        assert sections['market']['state'] == 'loading'
        market = client.post('/reports/api/market', json={'core_ticket': job.json()['ticket']})
        assert market.status_code == 202, market.text
        assert started.wait(1)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            result = client.post('/reports/api/market/result', json={
                'ticket': market.json()['ticket'], 'core_ticket': job.json()['ticket']})
            if result.status_code != 202: break
            time.sleep(.02)
        assert result.status_code == 200, result.text
        assert result.json()['market']['state'] == 'error'
        assert 'не ответил вовремя' in result.json()['market']['html']
    finally:
        release.set()
