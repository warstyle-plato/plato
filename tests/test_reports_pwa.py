"""Exercise the installed navigation, real login and worker privacy boundary."""
from __future__ import annotations

from io import BytesIO
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from developaid_reports_pwa import SECTIONS, app_url


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv('MARKET_CABINET_KEY', 'pwa-cabinet-test')
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'pwa-admin-test')
    import main_registry
    return TestClient(main_registry.app)


def test_installation_metadata_points_to_the_real_reports(client):
    response = client.get('/reports/manifest.webmanifest')
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('application/manifest+json')
    manifest = response.json()
    assert manifest['display'] == 'standalone'
    assert manifest['scope'] == '/'
    assert manifest['id'] == manifest['start_url'] == '/reports/'
    assert {urlparse(x['url']).path for x in manifest['shortcuts']} == {
        '/report', '/monitor', '/cabinet/sales', '/cabinet/market'}
    assert len(manifest['shortcuts']) == 5
    budget = next(x for x in manifest['shortcuts'] if x['name'] == 'Бюджет: план и факт')
    assert budget['url'] == '/report?view=budget&app=reports'
    for entry in manifest['icons']:
        response = client.get(entry['src'])
        assert response.status_code == 200
        image = Image.open(BytesIO(response.content))
        assert 'x'.join(map(str, image.size)) == entry['sizes']


def test_existing_pages_keep_their_login_and_gain_app_navigation(client):
    for key, path, _label, _title, _access in SECTIONS:
        response = client.get(app_url(path))
        assert response.status_code == (401 if path.startswith('/cabinet/') else 200)
        assert f'content="{key}"' in response.text
        assert response.text.count('aria-label="Разделы приложения"') == 1
        assert 'no-store' in response.headers['cache-control']
        assert 'pwa-cabinet-test' not in response.text
        assert 'pwa-admin-test' not in response.text
    # A cabinet key still cannot read the administrator's construction data.
    response = client.get('/monitor/snapshots', params={'project': 'pwa-test', 'key': 'pwa-cabinet-test'})
    assert response.status_code == 403


@pytest.mark.parametrize('target', ['/cabinet/sales?app=reports', '/cabinet/market?app=reports'])
def test_login_returns_to_the_selected_report_without_bypassing_the_key(client, target):
    refused = client.post('/cabinet/login', data={'key': 'wrong-key', 'next': target}, follow_redirects=False)
    assert refused.status_code == 401
    assert 'Ключ не подошёл' in refused.text
    assert 'developaid-reports-page' in refused.text
    assert 'market_cabinet' not in refused.cookies
    accepted = client.post('/cabinet/login', data={'key': 'pwa-cabinet-test', 'next': target}, follow_redirects=False)
    assert accepted.status_code == 303
    assert accepted.headers['location'] == target
    assert accepted.cookies.get('market_cabinet') == 'pwa-cabinet-test'
    assert 'HttpOnly' in accepted.headers['set-cookie']
    page = client.get(target)
    assert page.status_code == 200


@pytest.mark.parametrize('target', ['https://example.com/', '//example.com/',
                                  '/report?key=pwa-cabinet-test', '/cabinet/sales?app=reports&key=x'])
def test_login_never_redirects_to_an_unlisted_target(client, target):
    response = client.post('/cabinet/login', data={'key': 'pwa-cabinet-test', 'next': target}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers['location'] == '/cabinet'


def test_static_paths_cannot_read_other_files_and_worker_is_revalidated(client):
    for path in ['/reports/assets/main.py', '/reports/icons/main.py']:
        assert client.get(path).status_code == 404
    worker = client.get('/reports/sw.js')
    assert worker.status_code == 200
    assert '__REPORTS_BUILD__' not in worker.text
    assert worker.headers['service-worker-allowed'] == '/'
    assert worker.headers['cache-control'] == 'no-cache'


def test_mobile_app_navigates_real_pages_and_returns_to_sales_after_login(client, monkeypatch):
    from playwright.sync_api import sync_playwright, expect
    import browser_launch
    from tests.browser import serve

    with serve(client.app, 18745) as base, sync_playwright() as playwright:
        browser = browser_launch.launch(playwright, args=['--no-sandbox'])
        context = browser.new_context(viewport={'width': 390, 'height': 844})
        page = context.new_page()
        page.goto(base + '/reports/')
        expect(page.get_by_role('heading', name='Проект под рукой.')).to_be_visible()
        expect(page.locator('.report-card')).to_have_count(5)
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button', name='Установить приложение').click()
        expect(page.get_by_role('dialog')).to_be_visible()
        page.get_by_role('button', name='Закрыть', exact=True).click()
        page.get_by_role('navigation', name='Разделы приложения').get_by_role('link', name='Сводка', exact=True).click()
        expect(page.locator('#loginBox')).to_be_visible()
        expect(page.locator('.reports-nav a[aria-current]')).to_have_text('Сводка')
        assert page.locator('.management-brand').get_attribute('href') == '/reports/'
        page.locator('a[data-monitor-view="monitor"]').click()
        page.wait_for_url(base + '/monitor?app=reports#tab=monitor')
        expect(page.locator('.reports-nav')).to_be_visible()
        page.get_by_role('navigation', name='Разделы приложения').get_by_role('link', name='Продажи').click()
        expect(page.locator('form[action="/cabinet/login"]')).to_be_visible()
        page.locator('input[name="key"]').fill('wrong-key')
        page.locator('form[action="/cabinet/login"] button').click()
        expect(page.get_by_text('Ключ не подошёл.', exact=True)).to_be_visible()
        expect(page.locator('.reports-nav')).to_be_visible()
        page.locator('input[name="key"]').fill('pwa-cabinet-test')
        # Only login/navigation is under test; do not start external-source reads.
        page.route('**/market/**', lambda route: route.fulfill(status=503, content_type='application/json',
                   body='{"detail":"В этой проверке внешние источники не загружаются."}'))
        page.locator('form[action="/cabinet/login"] button').click()
        page.wait_for_url(base + '/cabinet/sales?app=reports')
        expect(page.locator('.reports-nav a[aria-current]')).to_have_text('Продажи')
        expect(page.locator('.management-title')).to_be_visible()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        installed = browser.new_context(viewport={'width': 390, 'height': 844})
        installed.add_init_script("Object.defineProperty(navigator, 'standalone', {value: true})")
        installed_page = installed.new_page()
        installed_page.goto(base + '/reports/')
        expect(installed_page.get_by_role('button', name='Установить приложение')).to_be_hidden()
        browser.close()


def test_worker_offline_cache_contains_only_the_public_shell(client):
    from playwright.sync_api import sync_playwright, expect
    import browser_launch
    from tests.browser import serve

    with serve(client.app, 18746) as base, sync_playwright() as playwright:
        browser = browser_launch.launch(playwright, args=['--no-sandbox'])
        context = browser.new_context(viewport={'width': 390, 'height': 844})
        page = context.new_page()
        page.goto(base + '/reports/')
        page.evaluate('navigator.serviceWorker.ready')
        page.wait_for_function('navigator.serviceWorker.controller !== null')
        # Fetch private page/API URLs, including one with a credential-shaped query.
        page.evaluate("""async () => {
          await fetch('/report?app=reports');
          await fetch('/monitor/snapshots?project=pwa-test&key=pwa-private-test');
          await fetch('/reports/?key=pwa-private-test');
        }""")
        urls = page.evaluate("""async () => {
          const output = [];
          for (const name of await caches.keys()) {
            if (!name.startsWith('developaid-reports-')) continue;
            const cache = await caches.open(name);
            for (const request of await cache.keys()) output.push(request.url);
          }
          return output;
        }""")
        assert urls
        assert all(urlparse(url).path.startswith('/reports/') for url in urls)
        assert all(not urlparse(url).query for url in urls)
        assert not any('pwa-private-test' in url for url in urls)
        context.set_offline(True)
        page.goto(base + '/reports/')
        expect(page.get_by_role('heading', name='Проект под рукой.')).to_be_visible()
        expect(page.get_by_text('Нет подключения', exact=True)).to_be_visible()
        page.get_by_role('navigation', name='Разделы приложения').get_by_role('link', name='Сводка', exact=True).click()
        expect(page.get_by_role('heading', name='Нет подключения к интернету')).to_be_visible()
        expect(page.locator('#reportBox')).to_have_count(0)
        browser.close()


def test_budget_shows_the_existing_plan_fact_without_other_report_sections(client, monkeypatch, tmp_path):
    import json
    import main_registry
    import developaid_monitor as monitor
    import developaid_management_report as report
    from tests.test_management_report_budget_articles import _setup, PROJECT
    from playwright.sync_api import sync_playwright, expect
    from tests.browser import serve
    import browser_launch

    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path / 'monitor')
    monkeypatch.setenv('DATA_DIR', str(tmp_path / 'data'))
    built = _setup()
    complete_html = report.render_html(built)
    missing_html = report.render_html(report.build(PROJECT, 'week', '2026-10-09'))
    with monkeypatch.context() as absent_plan:
        absent_plan.setattr(report.monthly_budget, '_plan', lambda *args, **kwargs: None)
        partial = report.build(PROJECT, 'week', '2026-10-18')
        partial_html = report.render_html(partial)
    monkeypatch.setattr(main_registry.core, '_monitor_report_projects',
                        lambda: {'projects': [{'project': PROJECT}], 'sales_projects': []})

    with serve(client.app, 18748) as base, sync_playwright() as playwright:
        browser = browser_launch.launch(playwright, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        page.add_init_script("localStorage.setItem('plato_projects_key', 'pwa-admin-test')")
        def result(route):
            payload = route.request.post_data_json
            html = missing_html if payload.get('end') == '2026-10-09' else complete_html
            if payload.get('end') == '2026-10-17':
                html = complete_html.replace('>Оплачено</th>', '>Факт РСС</th>')
            if payload.get('end') == '2026-10-16':
                html = partial_html
            route.fulfill(status=200, content_type='application/json',
                          body=json.dumps({'html': html, 'pending': False}))
        page.route('**/monitor/report/build', result)
        page.goto(base + '/report?app=reports')
        expect(page.locator('#reportBox .articles')).to_be_visible(timeout=20000)
        native_table = page.locator('#reportBox .articles').text_content()
        native_cells = page.locator('#reportBox .articles td').all_text_contents()
        native_month_charts = page.locator('[data-budget-panel="months"] svg.chart').evaluate_all('(nodes) => nodes.map(node => node.outerHTML)')
        expected_total = page.locator('tr[data-budget-total="true"]')
        assert expected_total.count() == 1
        expected_plan = expected_total.locator('td').nth(2).text_content().strip()
        expected_fact = expected_total.locator('td').nth(3).text_content().strip()
        page.get_by_role('navigation', name='Разделы приложения').get_by_role('link', name='Бюджет', exact=True).click()
        page.wait_for_url(base + '/report?view=budget&app=reports')
        expect(page.locator('.management-title')).to_have_text('Бюджет: план и факт')
        expect(page.get_by_role('tab', name='Обзор', exact=True)).to_have_attribute('aria-selected', 'true')
        expect(page.locator('[data-budget-metric="plan"]')).to_have_text(expected_plan)
        expect(page.locator('[data-budget-metric="fact"]')).to_have_text(expected_fact)
        page.locator('.budget-overview .budget-detail-source summary').click()
        expect(page.locator('.budget-overview .budget-detail-source')).to_contain_text('Оплаты — из отчёта РСС')
        page.get_by_role('tab', name='По месяцам', exact=True).click()
        expect(page.locator('[data-budget-panel="months"]')).to_be_visible()
        assert page.locator('[data-budget-panel="months"] svg.chart').evaluate_all('(nodes) => nodes.map(node => node.outerHTML)') == native_month_charts
        assert native_month_charts
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('tab', name='Статьи', exact=True).click()
        expect(page.locator('#block-budget')).to_be_visible()
        expect(page.locator('#block-main')).to_be_hidden()
        expect(page.locator('#block-legal')).to_be_hidden()
        expect(page.locator('#notesCard')).to_be_hidden()
        expect(page.locator('.reports-nav a[aria-current]')).to_have_text('Бюджет')
        assert page.locator('#reportBox .articles').text_content() == native_table
        assert 'План месяца' in native_table and 'Оплачено' in native_table
        expect(page.locator('#reportBox .articles td[data-label="План месяца"]').first).to_be_visible()
        expect(page.locator('#reportBox .articles td[data-label="Оплачено"]').first).to_be_visible()
        page.locator('#reportBox .articles td[data-budget-field="fact"]').first.click()
        expect(page.get_by_role('dialog')).to_have_count(0)
        assert page.locator('#reportBox .articles').evaluate('(table) => table.scrollWidth <= table.clientWidth')
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        # Dense comparison keeps multiple articles aligned; secondary fields
        # remain available via a keyboard-accessible detail sheet and full table.
        page.get_by_role('button', name='Остатки', exact=True).click()
        expect(page.locator('#reportBox .articles td[data-budget-field="remaining"]').first).to_be_visible()
        expect(page.locator('#reportBox .articles td[data-budget-field="plan"]').first).to_be_hidden()
        page.get_by_role('button', name='План и факт', exact=True).click()
        search = page.get_by_role('searchbox', name='Найти статью бюджета')
        search.fill('Проектные')
        article = page.locator('#reportBox .budget-row-open').filter(has_text='Проектные').first
        expect(article).to_be_visible()
        expect(page.locator('#reportBox .budget-row-open').filter(has_text='Реклама')).to_be_hidden()
        plan = article.locator('xpath=ancestor::tr').locator('[data-budget-field="plan"]').text_content().strip()
        article.focus()
        page.keyboard.press('Enter')
        detail = page.get_by_role('dialog')
        expect(detail).to_be_visible()
        expect(detail.locator('dl>div').filter(has=page.get_by_text('План месяца', exact=True)).locator('dd')).to_have_text(plan)
        expect(detail).to_contain_text('Коды РСС')
        page.keyboard.press('Escape')
        expect(detail).to_have_count(0)
        search.fill('')
        page.get_by_role('button', name='Перерасход', exact=True).click()
        expect(page.locator('#reportBox .articles tr.over').first).to_be_visible()
        expect(page.locator('#reportBox .budget-row-open').filter(has_text='Реклама')).to_be_hidden()
        page.get_by_role('button', name='Перерасход', exact=True).click()
        page.get_by_role('button', name='Все столбцы', exact=True).click()
        expect(page.locator('#reportBox .articles th')).to_have_count(6)
        expect(page.locator('#reportBox .articles td[data-budget-field="codes"]').first).to_be_visible()
        assert page.locator('#reportBox .articles').text_content() == native_table
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        # If a future renderer changes its declared columns, show its intact
        # source table and explain the fallback instead of guessing money fields.
        page.locator('#cut').fill('2026-10-17')
        page.locator('#reportBtn').click()
        expect(page.get_by_text('У этой таблицы другой состав столбцов. Показан полный вид исходного отчёта.')).to_be_visible()
        expect(page.locator('#reportBox .budget-row-open')).to_have_count(0)
        assert page.locator('#reportBox .articles td').all_text_contents() == native_cells
        page.locator('#cut').fill('2026-10-16')
        page.locator('#reportBtn').click()
        page.get_by_role('tab', name='Обзор', exact=True).click()
        expect(page.locator('.budget-overview-warning')).to_have_text(partial['budget']['reason'])
        page.locator('#cut').fill('2026-10-09')
        page.locator('#reportBtn').click()
        expect(page.locator('#block-budget')).to_be_visible()
        expect(page.locator('#reportBox')).to_contain_text('Не загружен ни один отчёт РСС')
        expect(page.locator('#block-main')).to_be_hidden()
        expect(page.get_by_role('tab', name='По месяцам', exact=True)).to_be_disabled()
        page.get_by_role('navigation', name='Разделы приложения').get_by_role('link', name='Сводка', exact=True).click()
        expect(page.locator('#block-main')).to_be_visible()
        browser.close()
