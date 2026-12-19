"""The real mobile shell keeps one complete snapshot through a long healthy job."""
from __future__ import annotations

from pathlib import Path
import re
from urllib.parse import urlparse

import pytest

from tests.browser import chromium_or_skip

ROOT = Path(__file__).resolve().parents[1]
SECTIONS = ('report', 'gpr', 'budget', 'sales', 'market')


@pytest.fixture
def viewer():
    from playwright.sync_api import sync_playwright, expect

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()), args=['--no-sandbox'])
        context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True,
                                      has_touch=True, service_workers='block')
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def asset(route):
            path = urlparse(route.request.url).path
            if path == '/reports/':
                source = (ROOT / 'frontend_reports/executive.html').read_text()
                route.fulfill(body=source.replace('__REPORT_STYLE__', '').replace('__REPORT_VERSION__', 'test'),
                              content_type='text/html')
            elif path.removeprefix('/reports/assets/') in {'executive.js', 'executive.css', 'budget.js', 'budget.css'}:
                name = path.rsplit('/', 1)[1]
                route.fulfill(body=(ROOT / 'frontend_reports' / name).read_bytes(),
                              content_type='text/javascript' if name.endswith('.js') else 'text/css')
            else:
                route.fulfill(status=404)

        page.route('http://reports.test/**', asset)
        page.add_init_script("""(() => {
          const nativeFetch = window.fetch;
          const state = window.__reportsJob = {readyAfter: 276000, starts: [], polls: [], held: [],
            holdResults: false, holdAdmission: false, authorized: true, sessionStatus: 200, failure: null, fault: null,
            lazyMarket: false, marketStarts: [], marketHeld: [], holdMarket: false, marketReady: false};
          const response = (data, status = 200) => new Response(JSON.stringify(data), {
            status, headers: {'Content-Type': 'application/json'}});
          const ready = (job) => {
            const result = {pending: false, ticket: job.ticket, ...job.body,
              built_at: '2026-12-12T12:00:00+03:00',
              publication: {date: job.body.date, built_at: 1797066000, quality: 'complete', failures: []}, sections: Object.fromEntries(
                ['report', 'gpr', 'budget', 'sales', 'market'].map(key => [key, {
                  state: 'ok', html: '<p data-ready-section="' + key + '">' + job.ticket + '_' + key + '</p>'}]))};
            if (state.fault === 'missing_section') delete result.sections.market;
            if (state.fault === 'unknown_pending') result.pending = null;
            if (state.fault === 'wrong_context') result.date = '2026-12-01';
            if (state.lazyMarket) result.sections.market = {state: 'loading', html: '<p>Рынок открывается отдельно</p>'};
            return result;
          };
          window.fetch = (input, options = {}) => {
            const path = new URL(input, location.href).pathname;
            if (!path.startsWith('/reports/api/')) return nativeFetch(input, options);
            const name = path.slice('/reports/api/'.length);
            const body = options.body ? JSON.parse(options.body) : {};
            if (name === 'session') {
              if (state.sessionStatus === 401) return Promise.resolve(response({detail: 'Войдите снова.'}, 401));
              return Promise.resolve(response({authenticated: true, authorized: state.authorized,
                account: {id: '123', name: 'Учебный руководитель'}, expires_at: Date.now() / 1000 + 3600,
                today: '2026-12-12', projects: [{project: 'Учебный проект'}, {project: 'Второй учебный'}]}));
            }
            if (name === 'refresh') {
              const job = {ticket: 'ticket-' + (state.starts.length + 1), body, at: Date.now()};
              state.starts.push(job);
              if (state.holdAdmission) return new Promise(resolve => {
                state.held.push(() => resolve(response({pending: true, ticket: job.ticket}, 202)));
              });
              return Promise.resolve(response(state.readyAfter === 0 ? ready(job)
                : {pending: true, ticket: job.ticket, detail: 'Собираю сводку.'}, state.readyAfter === 0 ? 200 : 202));
            }
            if (name === 'market') {
              const job = {ticket: 'market-' + (state.marketStarts.length + 1), core_ticket: body.core_ticket};
              state.marketStarts.push(job);
              return Promise.resolve(response({pending: true, ...job}, 202));
            }
            if (name === 'market/result') {
              const job = state.marketStarts.find(item => item.ticket === body.ticket);
              const value = {pending: false, ...job, market: {state: 'ok',
                html: '<p data-ready-market="' + job.ticket + '">' + job.core_ticket + '</p>'}};
              if (state.holdMarket) return new Promise(resolve => state.marketHeld.push(() => resolve(response(value))));
              return Promise.resolve(state.marketReady ? response(value) : response({pending: true, ...job}, 202));
            }
            if (name === 'result') {
              state.polls.push(body.ticket);
              const job = state.starts.find(item => item.ticket === body.ticket);
              if (state.holdResults) return new Promise(resolve => {
                // Deliberately ignore AbortSignal: late transports cannot regain the UI.
                state.held.push(() => resolve(response(ready(job))));
              });
              if (state.failure) {
                if (state.failure.status === 401) state.sessionStatus = 401;
                if (state.failure.status === 403) state.authorized = false;
                return Promise.resolve(response(state.failure.body, state.failure.status));
              }
              if (state.fault === 'wrong_ticket') return Promise.resolve(response({pending: true, ticket: 'other-ticket'}, 202));
              return Promise.resolve(Date.now() - job.at >= state.readyAfter ? response(ready(job))
                : response({pending: true, ticket: job.ticket, detail: 'Собираю сводку.'}, 202));
            }
            return Promise.resolve(response({}));
          };
        })();""")
        page.clock.install()
        page.goto('http://reports.test/reports/')
        expect(page.locator('#reportsWorkspace')).to_be_visible()
        page.locator('#reportsProject').select_option('Учебный проект')
        page.locator('#reportsDate').fill('2026-12-12')
        yield page, expect
        assert not errors, errors
        context.close()
        browser.close()


def start(page, expect):
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsProgressText')).to_have_text('Сервер готовит новую версию')
    assert not page.locator('#reportsProgress').evaluate("node => node.hasAttribute('value')")
    expect(page.locator('#reportsLoadingElapsed')).to_have_text('Прошло 0:00')
    expect(page.locator('#reportsNavigation')).to_be_hidden()


def soft_wait(page, expect):
    page.clock.fast_forward(120001)
    expect(page.locator('#reportsLoadingMessage')).to_contain_text('Новая версия ещё готовится на сервере')
    expect(page.locator('#reportsCancelLoading')).to_be_visible()
    expect(page.locator('#reportsCancelLoading')).to_be_enabled()
    expect(page.locator('#reportsLoadingElapsed')).to_have_text(re.compile(r'^Прошло 2:[0-5][0-9]$'))
    assert not page.locator('#reportsProgress').evaluate("node => node.hasAttribute('value')")
    expect(page.locator('#reportsProgressText')).to_have_text('Сервер готовит новую версию')
    expect(page.locator('#reportsFailure')).to_be_hidden()
    expect(page.locator('#reportsNavigation')).to_be_hidden()


def test_mobile_wait_keeps_one_ticket_until_all_five_sections_are_ready_after_276_seconds(viewer):
    page, expect = viewer
    start(page, expect)
    soft_wait(page, expect)
    page.clock.fast_forward(154000)
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    page.clock.fast_forward(3000)
    expect(page.locator('#reportsResults')).to_be_visible()
    expect(page.locator('#reportsProgressText')).to_have_text('100%')
    for key in SECTIONS:
        page.locator('#reportsNavigation a[data-section="' + key + '"]').click()
        expect(page.locator('[data-ready-section="' + key + '"]')).to_have_text('ticket-1_' + key)
    assert page.evaluate('window.__reportsJob.starts.length') == 1
    assert page.evaluate('window.__reportsJob.polls.every(ticket => ticket === "ticket-1")')
    assert page.evaluate('localStorage.length + sessionStorage.length') == 0
    elapsed = page.locator('#reportsLoadingElapsed').text_content()
    page.clock.fast_forward(600001)
    assert page.locator('#reportsLoadingElapsed').text_content() == elapsed


def test_fast_snapshot_does_not_leave_a_soft_warning_or_timeout(viewer):
    page, expect = viewer
    page.evaluate('window.__reportsJob.readyAfter = 0')
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsNavigation')).to_be_visible()
    page.clock.fast_forward(600001)
    expect(page.locator('#reportsNavigation')).to_be_visible()
    expect(page.locator('#reportsLoading')).to_be_hidden()
    expect(page.locator('#reportsFailure')).to_be_hidden()
    assert page.evaluate('window.__reportsJob.starts.length') == 1


@pytest.mark.parametrize(('fault', 'message'), [
    ('fetch', 'Нет связи с сервером.'),
    ('body', 'Нет связи с сервером.'),
    ('render', 'Не удалось отобразить данные.'),
    ('invalid_json', 'Сервер вернул некорректный ответ.'),
])
def test_transport_body_and_render_failures_have_distinct_visible_reasons(viewer, fault, message):
    page, expect = viewer
    page.evaluate("""fault => {
      window.__reportsJob.readyAfter = 0;
      if (fault === 'render') {
        window.setupReportsBudgetDashboard = () => { throw new TypeError('private renderer detail'); };
        return;
      }
      const fetch = window.fetch;
      window.fetch = (input, options) => {
        if (new URL(input, location.href).pathname !== '/reports/api/refresh') return fetch(input, options);
        if (fault === 'fetch') return Promise.reject(new TypeError('private transport detail'));
        if (fault === 'body') return Promise.resolve({ok: true, status: 200,
          json: () => Promise.reject(new TypeError('private body detail'))});
        return Promise.resolve(new Response('Internal Server Error', {status: 200}));
      };
    }""", fault)
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsFailureMessage')).to_contain_text(message)
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    expect(page.locator('[data-ready-section]')).to_have_count(0)
    expect(page.locator('#reportsFailureMessage')).not_to_contain_text('private')
    assert page.evaluate('window.__reportsJob.starts.length') == (1 if fault == 'render' else 0)


def test_ready_bundle_does_not_require_object_hasown(viewer):
    page, expect = viewer
    page.evaluate('Object.hasOwn = undefined; window.__reportsJob.readyAfter = 0')
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsNavigation')).to_be_visible()
    expect(page.locator('#reportsProgressText')).to_have_text('100%')
    for key in SECTIONS:
        expect(page.locator('[data-ready-section="' + key + '"]')).to_have_count(1)


def test_inherited_section_and_overridden_hasownproperty_cannot_pass_completeness(viewer):
    page, expect = viewer
    page.evaluate("""() => {
      window.__reportsJob.readyAfter = 0; Object.hasOwn = undefined;
      const fetch = window.fetch;
      window.fetch = async (input, options) => {
        const response = await fetch(input, options);
        if (new URL(input, location.href).pathname !== '/reports/api/refresh') return response;
        const data = await response.json();
        const market = data.sections.market; delete data.sections.market;
        Object.setPrototypeOf(data.sections, {market});
        data.sections.hasOwnProperty = () => true;
        return {ok: true, status: 200, json: async () => data};
      };
    }""")
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsFailureMessage')).to_contain_text('не соответствует выбранному проекту, периоду или сохранённой дате')
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    expect(page.locator('[data-ready-section]')).to_have_count(0)


@pytest.mark.parametrize('status', [401, 403, 409])
@pytest.mark.parametrize('body_failure', ['unreadable', 'null'])
def test_http_access_and_source_status_survive_an_unreadable_error_body(viewer, status, body_failure):
    page, expect = viewer
    page.evaluate("""({status, bodyFailure}) => {
      const fetch = window.fetch;
      window.fetch = (input, options) => {
        if (new URL(input, location.href).pathname !== '/reports/api/refresh') return fetch(input, options);
        if (status === 401) window.__reportsJob.sessionStatus = 401;
        if (status === 403) window.__reportsJob.authorized = false;
        return Promise.resolve({ok: false, status, json: () => bodyFailure === 'null'
          ? Promise.resolve(null) : Promise.reject(new TypeError('body failed'))});
      };
    }""", {'status': status, 'bodyFailure': body_failure})
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    if status == 409:
        expect(page.locator('#reportsFailureMessage')).to_contain_text('Сервер не смог выполнить запрос')
    else:
        expect(page.locator('#reportsLogin' if status == 401 else '#reportsAccessPending')).to_be_visible()


def test_saved_core_is_visible_before_lazy_market_and_market_refresh_does_not_reload_core(viewer):
    page, expect = viewer
    page.evaluate('Object.assign(window.__reportsJob, {readyAfter: 0, lazyMarket: true, marketReady: true})')
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsNavigation')).to_be_visible()
    expect(page.locator('[data-ready-section="report"]')).to_be_visible()
    assert page.evaluate('window.__reportsJob.marketStarts.length') == 0
    page.locator('#reportsNavigation a[data-section="market"]').click()
    expect(page.locator('#reportsContent-market')).to_have_attribute('data-state', 'loading')
    page.clock.run_for(1201)
    expect(page.locator('[data-ready-market="market-1"]')).to_have_text('ticket-1')
    page.locator('[data-executive-market-refresh]').click()
    page.clock.run_for(1201)
    expect(page.locator('[data-ready-market="market-2"]')).to_have_text('ticket-1')
    assert page.evaluate('window.__reportsJob.starts.length') == 1
    assert page.evaluate('window.__reportsJob.marketStarts.length') == 2


def test_late_market_response_after_project_change_cannot_replace_new_core(viewer):
    page, expect = viewer
    page.evaluate('Object.assign(window.__reportsJob, {readyAfter: 0, lazyMarket: true, holdMarket: true})')
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsNavigation')).to_be_visible()
    page.locator('#reportsNavigation a[data-section="market"]').click()
    page.wait_for_function('window.__reportsJob.marketStarts.length === 1')
    page.clock.run_for(1201)
    page.wait_for_function('window.__reportsJob.marketHeld.length === 1')
    assert page.evaluate('window.__reportsJob.marketHeld.length') == 1
    page.locator('#reportsChangeProject').click()
    page.locator('#reportsProject').select_option('Второй учебный')
    page.locator('#reportsRebuild').click()
    expect(page.locator('[data-ready-section="report"]')).to_have_text('ticket-2_report')
    page.evaluate('window.__reportsJob.marketHeld.shift()()')
    page.clock.run_for(1)
    expect(page.locator('[data-ready-section="report"]')).to_have_text('ticket-2_report')
    assert page.locator('[data-ready-market]').count() == 0


def test_market_timeout_ends_even_ignored_abort_and_core_remains_usable(viewer):
    page, expect = viewer
    page.evaluate('Object.assign(window.__reportsJob, {readyAfter: 0, lazyMarket: true, holdMarket: true})')
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsNavigation')).to_be_visible()
    page.locator('#reportsNavigation a[data-section="market"]').click()
    page.wait_for_function('window.__reportsJob.marketStarts.length === 1')
    page.clock.run_for(1201)
    page.wait_for_function('window.__reportsJob.marketHeld.length === 1')
    page.clock.fast_forward(45001)
    expect(page.locator('#reportsContent-market')).to_have_attribute('data-state', 'error')
    expect(page.locator('[data-executive-market-refresh]')).to_be_enabled()
    page.evaluate('window.__reportsJob.marketHeld.shift()()')
    page.clock.run_for(1)
    expect(page.locator('#reportsContent-market')).to_have_attribute('data-state', 'error')
    page.locator('#reportsNavigation a[data-section="report"]').click()
    expect(page.locator('[data-ready-section="report"]')).to_have_text('ticket-1_report')


def test_unconfirmed_admission_does_not_claim_a_server_job_is_building(viewer):
    page, expect = viewer
    page.evaluate('window.__reportsJob.holdAdmission = true')
    page.locator('#reportsRebuild').click()
    page.clock.fast_forward(120001)
    expect(page.locator('#reportsLoadingMessage')).to_contain_text('Сервер пока не подтвердил')
    expect(page.locator('#reportsProgressText')).to_have_text('Запрашиваем обновление')
    page.locator('#reportsCancelLoading').click()
    page.evaluate('window.__reportsJob.held.shift()()')
    page.clock.run_for(1)
    expect(page.locator('#reportsContext')).to_be_visible()
    expect(page.locator('#reportsLoading')).to_be_hidden()
    assert page.evaluate('window.__reportsJob.polls.length') == 0
    assert page.evaluate('window.__reportsJob.starts.length') == 1


def test_soft_wait_can_be_cancelled_and_late_result_cannot_replace_new_parameters(viewer):
    page, expect = viewer
    page.evaluate('window.__reportsJob.holdResults = true')
    start(page, expect)
    page.clock.run_for(1201)
    assert page.evaluate('window.__reportsJob.held.length') == 1
    soft_wait(page, expect)
    page.locator('#reportsCancelLoading').click()
    expect(page.locator('#reportsContext')).to_be_visible()
    page.evaluate('Object.assign(window.__reportsJob, {holdResults: false, readyAfter: 0})')
    page.locator('#reportsProject').select_option('Второй учебный')
    page.locator('#reportsDate').fill('2026-12-11')
    page.locator('#reportsRebuild').click()
    expect(page.locator('#reportsProjectName')).to_have_text('Второй учебный')
    page.evaluate('window.__reportsJob.held.shift()()')
    page.clock.run_for(1)
    expect(page.locator('[data-ready-section="report"]')).to_have_text('ticket-2_report')
    page.clock.fast_forward(600001)
    expect(page.locator('#reportsProjectName')).to_have_text('Второй учебный')
    expect(page.locator('#reportsFailure')).to_be_hidden()
    assert page.evaluate('window.__reportsJob.starts.length') == 2


def test_hard_ten_minute_limit_settles_a_hung_transport_and_refuses_its_late_result(viewer):
    page, expect = viewer
    page.evaluate('window.__reportsJob.holdResults = true')
    start(page, expect)
    page.clock.run_for(1201)
    assert page.evaluate('window.__reportsJob.held.length') == 1
    page.clock.fast_forward(598800)
    expect(page.locator('#reportsFailureMessage')).to_contain_text('за десять минут')
    expect(page.locator('#reportsContext')).to_be_visible()
    expect(page.locator('#reportsLoading')).to_be_hidden()
    page.evaluate('window.__reportsJob.held.shift()()')
    page.clock.run_for(1)
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    expect(page.locator('[data-ready-section]')).to_have_count(0)
    expect(page.locator('#reportsFailureMessage')).to_contain_text('за десять минут')
    assert page.evaluate('window.__reportsJob.starts.length') == 1


@pytest.mark.parametrize('status', [401, 403, 409])
def test_soft_wait_does_not_hide_access_or_source_changed_errors(viewer, status):
    page, expect = viewer
    start(page, expect)
    soft_wait(page, expect)
    page.evaluate("""status => { window.__reportsJob.failure = {status,
      body: {detail: 'Состав архивов изменился. Обновите данные проекта.', code: status === 409 ? 'source_changed' : 'access_denied'}}; }""", status)
    page.clock.run_for(1201)
    expect(page.locator('#reportsLoading')).to_be_hidden()
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    if status == 409:
        expect(page.locator('#reportsFailureMessage')).to_contain_text('Состав архивов изменился')
    else:
        expect(page.locator('#reportsLogin' if status == 401 else '#reportsAccessPending')).to_be_visible()
    assert page.evaluate('window.__reportsJob.starts.length') == 1


@pytest.mark.parametrize('fault', ['unknown_pending', 'missing_section', 'wrong_context', 'wrong_ticket'])
def test_soft_wait_never_turns_unknown_or_incomplete_state_into_ready_sections(viewer, fault):
    page, expect = viewer
    start(page, expect)
    soft_wait(page, expect)
    page.evaluate('fault => Object.assign(window.__reportsJob, {fault, readyAfter: 0})', fault)
    page.clock.run_for(1201)
    expect(page.locator('#reportsFailure')).to_be_visible()
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    expect(page.locator('[data-ready-section]')).to_have_count(0)
    assert page.evaluate('window.__reportsJob.starts.length') == 1


def test_live_permission_revocation_during_soft_wait_fences_a_late_result(viewer):
    page, expect = viewer
    page.evaluate('window.__reportsJob.holdResults = true')
    start(page, expect)
    page.clock.run_for(1201)
    soft_wait(page, expect)
    page.evaluate('window.__reportsJob.authorized = false')
    page.clock.run_for(30001)
    expect(page.locator('#reportsAccessPending')).to_be_visible()
    page.evaluate('window.__reportsJob.held.shift()()')
    page.clock.run_for(1)
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    expect(page.locator('[data-ready-section]')).to_have_count(0)
