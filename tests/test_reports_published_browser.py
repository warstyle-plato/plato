"""The real PWA opens frozen output and rebuilds only on an explicit action."""
from __future__ import annotations

import copy
from pathlib import Path
import time
from urllib.parse import urlparse

import pytest

from tests.browser import chromium_or_skip

ROOT = Path(__file__).resolve().parents[1]
SECTIONS = ('report', 'gpr', 'budget', 'sales', 'market')
A, B = 'Учебный проект А', 'Учебный проект Б'


def report(project, date='2026-12-14', label='stored', quality='complete'):
    return {'project': project, 'date': date, 'period': 'week',
            'built_at': date + 'T09:00:00+03:00',
            'publication': {'date': date, 'built_at': 1797238800., 'quality': quality,
                            'failures': ['incomplete_sources'] if quality == 'partial' else []},
            'sections': {key: {'state': 'ok', 'html': '<p data-published-section="' + key + '">'
                               + label + ' · ' + project + '</p>'} for key in SECTIONS}}


@pytest.fixture
def published_viewer(request):
    from playwright.sync_api import sync_playwright, expect

    options = getattr(request, 'param', {})
    width = options.get('width', 390)
    broken = options.get('broken')
    state = {'calls': [], 'reports': {A: report(A), B: report(B, label='stored-b')},
             'authorized': True, 'refresh_ready': False, 'refresh_failure': None, 'refreshes': {}}
    source = (ROOT / 'frontend_reports/executive.js').read_text()
    if broken == 'snapshot_on_open':
        assert "api(refresh ? 'refresh' : 'prepared'" in source
        source = source.replace("api(refresh ? 'refresh' : 'prepared'", "api(refresh ? 'refresh' : 'snapshot'", 1)
    elif broken == 'clear_on_refresh':
        assert 'if (!keepResults) clearResults();' in source
        source = source.replace('if (!keepResults) clearResults();', 'clearResults();', 1)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()), args=['--no-sandbox'])
        context = browser.new_context(viewport={'width': width, 'height': 844},
                                      is_mobile=width < 700, has_touch=True, service_workers='block')
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def respond(route):
            path = urlparse(route.request.url).path
            if path == '/reports/':
                html = (ROOT / 'frontend_reports/executive.html').read_text()
                route.fulfill(body=html.replace('__REPORT_STYLE__', '').replace('__REPORT_VERSION__', 'test'),
                              content_type='text/html')
                return
            if path.startswith('/reports/assets/'):
                name = path.rsplit('/', 1)[1]
                if name in {'executive.js', 'executive.css', 'budget.js', 'budget.css'}:
                    route.fulfill(body=source if name == 'executive.js' else (ROOT / 'frontend_reports' / name).read_bytes(),
                                  content_type='text/javascript' if name.endswith('.js') else 'text/css')
                else:
                    route.fulfill(status=404)
                return
            if not path.startswith('/reports/api/'):
                route.fulfill(status=404)
                return
            name = path.removeprefix('/reports/api/')
            body = route.request.post_data_json if route.request.post_data else {}
            state['calls'].append((name, body))
            if name == 'session':
                route.fulfill(json={'authenticated': True, 'authorized': state['authorized'],
                                    'account': {'id': '123', 'name': 'Учебный руководитель'},
                                    'expires_at': time.time() + 3600, 'today': '2026-12-19',
                                    'projects': [{'project': A}, {'project': B}]})
            elif name == 'prepared':
                value = state['reports'].get(body.get('project'))
                if value is None:
                    route.fulfill(status=404, json={'code': 'not_prepared', 'detail': 'Сохранённый отчёт ещё не подготовлен.'})
                else:
                    route.fulfill(json={**copy.deepcopy(value), 'pending': False,
                                        'ticket': 'p_' + (('a' if body['project'] == A else 'b') * 32)})
            elif name == 'refresh':
                ticket = 'p_' + format(len(state['refreshes']) + 1, '032x')
                state['refreshes'][ticket] = copy.deepcopy(body)
                route.fulfill(status=202, json={'pending': True, 'ticket': ticket})
            elif name == 'result':
                ticket = body['ticket']
                if state['refresh_failure']:
                    route.fulfill(status=503, json={'code': 'storage_failed', 'detail': 'Не удалось подготовить новую версию.'})
                elif not state['refresh_ready']:
                    route.fulfill(status=202, json={'pending': True, 'ticket': ticket})
                else:
                    selected = state['refreshes'][ticket]
                    value = report(selected['project'], selected['date'], 'updated')
                    state['reports'][selected['project']] = value
                    route.fulfill(json={**value, 'pending': False, 'ticket': ticket})
            else:
                route.fulfill(status=503, json={'detail': 'Unexpected operation in read-only test.'})

        page.route('http://published.test/**', respond)
        page.clock.install()
        page.goto('http://published.test/reports/')
        expect(page.locator('#reportsWorkspace')).to_be_visible()
        page.locator('#reportsProject').select_option(A)
        yield page, expect, state
        assert not errors, errors
        context.close()
        browser.close()


def open_report(page, expect):
    page.locator('#reportsLoad').click()
    expect(page.locator('#reportsResults')).to_be_visible()


def assert_read_only(state):
    assert not [name for name, _ in state['calls'] if name in {'snapshot', 'refresh'}]
    assert all(set(body) == {'project', 'period'} for name, body in state['calls'] if name == 'prepared')


def assert_old_report_stays(page, expect):
    expect(page.locator('#reportsResults')).to_be_visible(timeout=1000)
    expect(page.locator('#reportsNavigation')).to_be_visible(timeout=1000)
    expect(page.locator('[data-published-section="report"]')).to_have_text('stored · ' + A, timeout=1000)


def test_open_twice_and_after_reload_only_reads_the_saved_cut(published_viewer):
    page, expect, state = published_viewer
    expect(page.locator('#reportsDate')).to_have_value('2026-12-19')
    open_report(page, expect)
    expect(page.locator('#reportsFreshness')).to_contain_text('14.12.2026')
    page.locator('#reportsChangeProject').click()
    open_report(page, expect)
    page.reload()
    expect(page.locator('#reportsWorkspace')).to_be_visible()
    page.locator('#reportsProject').select_option(A)
    open_report(page, expect)
    assert len([name for name, _ in state['calls'] if name == 'prepared']) == 3
    assert_read_only(state)
    assert not page.evaluate('localStorage.length || sessionStorage.length')


def test_partial_is_a_dated_qualified_output(published_viewer):
    page, expect, state = published_viewer
    state['reports'][A] = report(A, quality='partial')
    open_report(page, expect)
    expect(page.locator('#reportsFreshness')).to_contain_text('14.12.2026')
    expect(page.locator('#reportsFreshness')).to_contain_text('Часть данных не удалось подготовить')
    assert_read_only(state)


@pytest.mark.parametrize('published_viewer', [{'width': width} for width in (320, 390, 768)], indirect=True)
def test_explicit_refresh_keeps_old_report_and_navigation_visible(published_viewer, tmp_path):
    page, expect, state = published_viewer
    open_report(page, expect)
    page.locator('#reportsRefresh').click()
    expect(page.locator('#reportsLoading')).to_be_visible()
    assert_old_report_stays(page, expect)
    page.locator('#reportsNavigation a[data-section="gpr"]').click()
    expect(page.locator('#reportsPanel-gpr')).to_be_visible()
    expect(page.locator('[data-published-section="gpr"]')).to_have_text('stored · ' + A)
    page.locator('#reportsNavigation a[data-section="report"]').click()
    page.clock.fast_forward(120001)
    assert_old_report_stays(page, expect)
    assert len(state['refreshes']) == 1
    assert next(iter(state['refreshes'].values())) == {'project': A, 'date': '2026-12-19', 'period': 'week'}
    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
    page.screenshot(path=str(tmp_path / 'published-refresh.png'), full_page=True)
    state['refresh_ready'] = True
    page.clock.run_for(1201)
    expect(page.locator('[data-published-section="report"]')).to_have_text('updated · ' + A)
    expect(page.locator('#reportsFreshness')).to_contain_text('19.12.2026')


def test_failed_force_keeps_previous_report(published_viewer):
    page, expect, state = published_viewer
    open_report(page, expect)
    page.locator('#reportsRefresh').click()
    state['refresh_failure'] = True
    page.clock.run_for(1201)
    expect(page.locator('#reportsLoading')).to_be_hidden()
    assert_old_report_stays(page, expect)
    expect(page.locator('#reportsContextMessage')).to_contain_text('Показан сохранённый отчёт')


def test_missing_publication_never_implicitly_refreshes(published_viewer):
    page, expect, state = published_viewer
    del state['reports'][A]
    page.locator('#reportsLoad').click()
    expect(page.locator('#reportsContextMessage')).to_contain_text('ещё не подготовлен')
    expect(page.locator('#reportsRebuild')).to_be_visible()
    expect(page.locator('#reportsResults')).to_be_hidden()
    assert_read_only(state)


def test_late_refresh_of_a_cannot_replace_the_opened_saved_project_b(published_viewer):
    page, expect, state = published_viewer
    open_report(page, expect)
    page.evaluate("""() => {
      const fetch = window.fetch;
      window.__latePublished = [];
      window.fetch = (input, options = {}) => {
        if (new URL(input, location.href).pathname !== '/reports/api/result') return fetch(input, options);
        // Deliberately ignore AbortSignal so only the real epoch fence protects B.
        return new Promise(resolve => window.__latePublished.push(value => resolve(new Response(JSON.stringify(value), {
          status: 200, headers: {'Content-Type': 'application/json'}}))));
      };
    }""")
    page.locator('#reportsRefresh').click()
    page.clock.run_for(1201)
    page.wait_for_function('window.__latePublished.length === 1')
    page.locator('#reportsChangeProject').click()
    page.locator('#reportsProject').select_option(B)
    open_report(page, expect)
    expect(page.locator('[data-published-section="report"]')).to_have_text('stored-b · ' + B)
    late = {**report(A, '2026-12-19', 'late-a'), 'pending': False,
            'ticket': next(iter(state['refreshes']))}
    page.evaluate('value => window.__latePublished.shift()(value)', late)
    page.clock.run_for(1)
    expect(page.locator('[data-published-section="report"]')).to_have_text('stored-b · ' + B)
    expect(page.locator('#reportsProjectName')).to_have_text(B)


def test_revocation_removes_published_data(published_viewer):
    page, expect, state = published_viewer
    open_report(page, expect)
    state['authorized'] = False
    page.clock.run_for(30001)
    expect(page.locator('#reportsAccessPending')).to_be_visible()
    expect(page.locator('#reportsResults')).to_be_hidden()
    expect(page.locator('[data-published-section]')).to_have_count(0)


def test_refresh_render_failure_restores_old_nodes_and_usable_navigation(published_viewer):
    page, expect, state = published_viewer
    open_report(page, expect)
    page.evaluate("""() => {
      window.__oldReportNode = document.querySelector('[data-published-section="report"]');
      window.__oldReportNode.addEventListener('click', () => { window.__oldClicks = (window.__oldClicks || 0) + 1; });
      window.setupReportsBudgetDashboard = () => { throw new TypeError('generated rendering failure'); };
    }""")
    page.locator('#reportsRefresh').click()
    state['refresh_ready'] = True
    page.clock.run_for(1201)
    expect(page.locator('#reportsContextMessage')).to_contain_text('Обновление не завершено')
    assert_old_report_stays(page, expect)
    expect(page.locator('#reportsFreshness')).to_contain_text('14.12.2026')
    assert page.evaluate('document.querySelector(\'[data-published-section="report"]\') === window.__oldReportNode')
    page.locator('[data-published-section="report"]').click()
    assert page.evaluate('window.__oldClicks') == 1
    page.locator('#reportsNavigation a[data-section="gpr"]').click()
    expect(page.locator('#reportsPanel-gpr')).to_be_visible()
    expect(page.locator('[data-published-section="gpr"]')).to_have_text('stored · ' + A)
    assert len(state['refreshes']) == 1


@pytest.mark.parametrize('published_viewer', [{'broken': 'snapshot_on_open'}], indirect=True)
def test_read_contract_rejects_an_implicit_snapshot_counterexample(published_viewer):
    page, expect, state = published_viewer
    page.locator('#reportsLoad').click()
    expect(page.locator('#reportsFailure')).to_be_visible()
    with pytest.raises(AssertionError):
        assert_read_only(state)


@pytest.mark.parametrize('published_viewer', [{'broken': 'clear_on_refresh'}], indirect=True)
def test_keep_report_contract_rejects_clear_on_refresh_counterexample(published_viewer):
    page, expect, _ = published_viewer
    open_report(page, expect)
    page.locator('#reportsRefresh').click()
    expect(page.locator('#reportsLoading')).to_be_visible()
    with pytest.raises(AssertionError):
        assert_old_report_stays(page, expect)
