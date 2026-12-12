"""The actual PWA shell must recover when iOS suspends a login request."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, Response

from tests.browser import chromium_or_skip, serve

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def viewer():
    app = FastAPI()

    @app.get('/reports/')
    def shell():
        html = (ROOT / 'frontend_reports/executive.html').read_text()
        return HTMLResponse(html.replace('__REPORT_STYLE__', '').replace('__REPORT_VERSION__', 'test'))

    @app.get('/reports/assets/{name}')
    def asset(name: str):
        allowed = {'executive.js', 'executive.css', 'budget.js', 'budget.css'}
        if name not in allowed:
            return Response(status_code=404)
        kind = 'text/javascript' if name.endswith('.js') else 'text/css'
        return Response((ROOT / 'frontend_reports' / name).read_bytes(), media_type=kind)

    from playwright.sync_api import sync_playwright
    with serve(app, 19185) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()), args=['--no-sandbox'])
        context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True,
                                      has_touch=True, service_workers='block')
        page = context.new_page()
        state = {'sessions': 0, 'signed_in': False, 'authorized': True, 'hold': None, 'held': []}

        def api(route):
            name = route.request.url.split('/reports/api/', 1)[1]
            if name == 'session':
                state['sessions'] += 1
                if state['signed_in']:
                    value = {'authenticated': True, 'authorized': state['authorized'],
                             'account': {'id': '123', 'name': 'Учебный пользователь'},
                             'expires_at': int(time.time()) + 3600, 'today': '2026-12-12',
                             'projects': [{'project': 'Учебный проект'}]}
                    route.fulfill(json=value)
                else:
                    route.fulfill(status=401, json={'detail': 'Войдите через Telegram.'})
            elif name == state['hold']:
                state['held'].append(route)
            elif name == 'auth/pending':
                route.fulfill(status=404, json={'detail': 'Начните вход.'})
            elif name == 'auth/start':
                route.fulfill(json={'link': 'https://t.me/example?start=synthetic',
                                    'display_code': 'TEST', 'ttl_seconds': 300})
            elif name == 'auth/claim':
                route.fulfill(json={'ready': False})
            else:
                route.fulfill(json={})

        page.route('**/reports/api/**', api)
        page.goto(base + '/reports/')
        from playwright.sync_api import expect
        expect(page.locator('#reportsLogin')).to_be_visible()
        yield page, state, expect
        context.close()
        browser.close()


def _background(page, *, pagehide=False):
    page.evaluate("""(pagehide) => {
      window.__reportsTestHidden = true;
      Object.defineProperty(document, 'hidden', {configurable: true,
        get: () => window.__reportsTestHidden});
      if (pagehide) window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
      else document.dispatchEvent(new Event('visibilitychange'));
    }""", pagehide)


def _foreground(page, *, pageshow=False):
    page.evaluate("""(pageshow) => {
      window.__reportsTestHidden = false;
      if (pageshow) window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
      else document.dispatchEvent(new Event('visibilitychange'));
    }""", pageshow)


@pytest.mark.parametrize('page_transition', [False, True])
def test_return_from_telegram_rechecks_session_despite_suspended_claim(viewer, page_transition):
    page, state, expect = viewer
    page.locator('#reportsTelegramStart').click()
    expect(page.locator('#reportsAuthChallenge')).to_be_visible()
    state['hold'] = 'auth/claim'
    page.locator('#reportsAuthClaim').click()
    expect(page.locator('#reportsAuthClaim')).to_be_disabled()
    before = state['sessions']
    _background(page, pagehide=page_transition)
    # Telegram confirmed the account while the installed window was suspended.
    state['signed_in'] = True
    _foreground(page, pageshow=page_transition)
    expect(page.locator('#reportsWorkspace')).to_be_visible(timeout=3000)
    assert state['sessions'] > before
    expect(page.locator('#reportsBoot')).to_be_hidden()
    expect(page.locator('#reportsLogin')).to_be_hidden()
    assert page.evaluate('localStorage.length + sessionStorage.length') == 0


@pytest.mark.parametrize('operation', ['auth/start', 'auth/claim'])
def test_login_request_timeout_restores_a_visible_enabled_action(viewer, operation):
    page, state, expect = viewer
    page.clock.install()
    if operation == 'auth/claim':
        page.locator('#reportsTelegramStart').click()
        expect(page.locator('#reportsAuthChallenge')).to_be_visible()
    state['hold'] = operation
    control = page.locator('#reportsTelegramStart' if operation == 'auth/start' else '#reportsAuthClaim')
    control.click()
    expect(control).to_be_disabled()
    page.clock.run_for(11000)
    expect(control).to_be_enabled(timeout=2000)
    expect(page.locator('#reportsLoginMessage')).to_contain_text('вовремя')
    expect(page.locator('#reportsWorkspace')).to_be_hidden()


def test_return_cannot_open_reports_without_the_live_permission(viewer):
    page, state, expect = viewer
    page.locator('#reportsTelegramStart').click()
    expect(page.locator('#reportsAuthChallenge')).to_be_visible()
    state['hold'] = 'auth/claim'
    page.locator('#reportsAuthClaim').click()
    expect(page.locator('#reportsAuthClaim')).to_be_disabled()
    _background(page)
    state.update(signed_in=True, authorized=False)
    _foreground(page)
    expect(page.locator('#reportsAccessPending')).to_be_visible()
    expect(page.locator('#reportsWorkspace')).to_be_hidden()
    expect(page.locator('#reportsProject option')).to_have_count(0)
    expect(page.locator('#reportsBoot')).to_be_hidden()


def test_cancelled_login_is_not_reopened_by_a_return_from_background(viewer):
    page, state, expect = viewer
    page.locator('#reportsTelegramStart').click()
    expect(page.locator('#reportsAuthChallenge')).to_be_visible()
    state['hold'] = 'auth/claim'
    page.locator('#reportsAuthClaim').click()
    expect(page.locator('#reportsAuthClaim')).to_be_disabled()
    page.locator('#reportsAuthCancel').click()
    expect(page.locator('#reportsTelegramStart')).to_be_enabled()
    before = state['sessions']
    _background(page, pagehide=True)
    state['signed_in'] = True
    _foreground(page, pageshow=True)
    expect(page.locator('#reportsLogin')).to_be_visible()
    expect(page.locator('#reportsWorkspace')).to_be_hidden()
    assert state['sessions'] == before

