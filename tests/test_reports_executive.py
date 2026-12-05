"""A viewer is a separate identity, including on the server and after rotation."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import time

from fastapi.testclient import TestClient
from lxml import html
import pytest

import developaid_reports_access as access
import developaid_reports_results as results

ADMIN = 'executive-administrator-test'
VIEW = 'executive-view-only-test'
MARKET = 'executive-market-test'


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', ADMIN)
    monkeypatch.setenv('MARKET_CABINET_KEY', MARKET)
    monkeypatch.setenv('DEVELOPAID_REPORTS_DIR', str(tmp_path / 'reports'))
    import main_registry
    monkeypatch.setattr(main_registry.core, '_monitor_report_projects', lambda: {
        'projects': [{'project': 'Учебный проект'}], 'sales_projects': []})
    return TestClient(main_registry.app, base_url='https://testserver')


def configure(client, password=VIEW):
    return client.post('/reports/admin/access', headers={'X-Developaid-Admin-Key': ADMIN},
                       json={'password': password, 'confirmation': password})


def login(client):
    assert configure(client).status_code == 200
    response = client.post('/reports/api/login', json={'password': VIEW})
    assert response.status_code == 200, response.text
    return response


def test_unconfigured_and_missing_cookie_are_closed(client):
    response = client.get('/reports/api/session')
    assert response.status_code == 503
    assert response.json()['code'] == 'not_configured'
    assert 'Учебный проект' not in response.text
    assert configure(client).status_code == 200
    response = client.get('/reports/api/session')
    assert response.status_code == 401
    assert 'Учебный проект' not in response.text
    assert 'no-store' in response.headers['cache-control']


def test_setup_requires_current_admin_before_reading_body(client):
    for headers in ({}, {'X-Developaid-Admin-Key': VIEW}, {'X-Market-Key': MARKET}):
        response = client.post('/reports/admin/access', headers=headers, content='not JSON')
        assert response.status_code == 403
        assert not access.configured()
    assert configure(client).status_code == 200
    config = json.loads((access.directory() / 'access.json').read_text())
    assert config['password_hash'] != VIEW and VIEW not in json.dumps(config)
    assert (access.directory() / 'access.json').stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('bad', [ADMIN, MARKET, ' ' + ADMIN + ' ', '\t' + ADMIN + '\n',
                                ' ' + MARKET + ' ', 'short', 'x' * 257, None, {'secret': 'do-not-echo'}])
def test_setup_rejects_reused_or_invalid_password_without_echo(client, bad):
    response = configure(client, bad)
    assert response.status_code == 422
    assert 'do-not-echo' not in response.text and ADMIN not in response.text and MARKET not in response.text
    assert not access.configured()


def test_cookie_is_readonly_private_and_logout_revokes_it(client):
    response = login(client)
    cookie_header = response.headers['set-cookie']
    for flag in ('HttpOnly', 'Secure', 'SameSite=strict', 'Path=/reports'):
        assert flag in cookie_header
    cookie = client.cookies.get(access.COOKIE)
    response = client.get('/reports/api/session')
    assert response.status_code == 200
    assert response.json()['readonly'] is True
    assert response.json()['projects'] == [{'project': 'Учебный проект'}]
    assert 'no-store' in response.headers['cache-control']
    assert 'market_cabinet' not in client.cookies
    # Neither the viewer password nor its cookie is an administrator identity.
    refused = client.post('/monitor/notes', json={'project': 'Учебный проект', 'key': VIEW})
    assert refused.status_code == 403
    refused = client.post('/reports/admin/access', json={'password': VIEW, 'confirmation': VIEW})
    assert refused.status_code == 403
    assert client.post('/reports/api/logout').status_code == 204
    client.cookies.set(access.COOKIE, cookie, path='/reports')
    assert client.get('/reports/api/session').status_code == 401


def test_rotation_and_expiry_apply_to_other_workers(client, monkeypatch):
    login(client)
    cookie = client.cookies.get(access.COOKIE)
    other = TestClient(client.app, base_url='https://testserver')
    other.cookies.set(access.COOKIE, cookie, path='/reports')
    assert other.get('/reports/api/session').status_code == 200
    assert configure(client, VIEW + '-rotated').status_code == 200
    assert other.get('/reports/api/session').status_code == 401
    assert client.post('/reports/api/login', json={'password': VIEW}).status_code == 401
    assert client.post('/reports/api/login', json={'password': VIEW + '-rotated'}).status_code == 200
    now = time.time()
    monkeypatch.setattr(access.time, 'time', lambda: now + access.SESSION_SECONDS + 1)
    assert client.get('/reports/api/session').status_code == 401


def test_rate_limit_is_shared_and_secret_bodies_are_bounded(client):
    assert configure(client).status_code == 200
    response = client.post('/reports/api/login', content='{"password":"' + 'x' * 20000 + '"}')
    assert response.status_code == 413 and 'x' * 10 not in response.text
    for _ in range(20):
        assert client.post('/reports/api/login', json={'password': 'wrong'}).status_code == 401
    other = TestClient(client.app, base_url='https://testserver')
    assert other.post('/reports/api/login', json={'password': 'wrong'}).status_code == 429


def test_cross_origin_and_forged_roles_are_rejected(client):
    assert configure(client).status_code == 200
    assert client.post('/reports/api/login', headers={'Origin': 'https://other.invalid'}, json={'password': VIEW}).status_code == 403
    assert client.post('/reports/api/login', json={'password': VIEW, 'role': 'admin'}).status_code == 422
    assert client.post('/reports/api/login', json={'password': VIEW}, headers={'Origin': 'https://testserver'}).status_code == 200
    assert client.post('/reports/api/logout', headers={'Origin': 'null'}).status_code == 403
    assert client.get('/reports/api/session').status_code == 200


def test_no_third_party_scripts_on_password_pages(client, monkeypatch):
    import yandex_metrika
    monkeypatch.setenv(yandex_metrika.ENV_NAME, '12345678')
    page = client.get('/reports/access')
    assert page.status_code == 200
    assert 'mc.yandex' not in page.text
    assert 'no-store' in page.headers['cache-control']


def test_invalid_unicode_password_has_private_anonymous_errors(client):
    response = client.post('/reports/admin/access', headers={'X-Developaid-Admin-Key': ADMIN, 'Content-Type': 'application/json'},
                           content='{"password":"long-secret-\\ud800","confirmation":"long-secret-\\ud800"}')
    assert response.status_code == 422
    assert 'long-secret' not in response.text and 'no-store' in response.headers['cache-control']
    assert configure(client).status_code == 200
    response = client.post('/reports/api/login',headers={'Content-Type':'application/json'},content='{"password":"long-secret-\\ud800"}')
    assert response.status_code == 401
    assert 'long-secret' not in response.text and 'no-store' in response.headers['cache-control']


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
    def build(project, period, date):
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
    assert len(calls) == 2
    other = TestClient(client.app, base_url='https://testserver')
    assert other.post('/reports/api/login', json={'password': VIEW}).status_code == 200
    assert other.post('/reports/api/result', json={'ticket': ticket}).status_code == 404
    assert client.post('/reports/api/result', json={'ticket': ticket}).status_code == 200
    assert len(calls) == 2
