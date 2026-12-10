"""Reports access is visible before paid grants; HTTP failures have a retry."""
from __future__ import annotations

import contextlib
import json
import subprocess
import threading
import time

import pytest


@contextlib.contextmanager
def _https(app, tmp_path):
    import uvicorn
    cert, key = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(key), '-out', str(cert), '-days', '1',
                    '-subj', '/CN=localhost'], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0,
        ssl_certfile=str(cert), ssl_keyfile=str(key), log_level='error'))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and thread.is_alive() and time.monotonic() < deadline:
        time.sleep(.02)
    assert server.started
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f'https://127.0.0.1:{port}'
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.mark.parametrize('width', [320, 390, 1440])
def test_admin_reports_access_is_first_and_can_recover_from_plain_http_errors(monkeypatch, tmp_path, width):
    from playwright.sync_api import sync_playwright, expect
    import browser_launch
    import main_registry
    import developaid_reports_access as access
    core = main_registry.core
    chat = 83001
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'synthetic-admin-ui-bot-token')
    monkeypatch.setenv('DEVELOPAID_ADMIN_IDS', str(chat))
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'synthetic-admin-ui-key')
    monkeypatch.setenv('DEVELOPAID_REPORTS_DIR', str(tmp_path / 'reports'))
    monkeypatch.setattr(core, '_PROJECTS_DIR', tmp_path / 'projects')
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    core.users_touch(chat, surface='telegram', name='Учебный администратор')
    # These remain legitimate native registry rows, without personal app controls.
    core.users_touch(-100083001, surface='telegram', name='Учебная группа')
    core.users_touch(2**63, surface='telegram', name='Не личный аккаунт')
    before = core.access_status(chat)
    errors, writes, held = [], [], []
    failures = {'overview': True, 'grant': False}
    canary = 'PRIVATE_SERVER_BODY_MUST_NOT_APPEAR'
    with _https(main_registry.app, tmp_path) as base, sync_playwright() as pw:
        browser = browser_launch.launch(pw, args=['--no-sandbox', '--ignore-certificate-errors'])
        context = browser.new_context(ignore_https_errors=True,
            viewport={'width': width, 'height': 900}, locale='ru-RU')
        context.route('**/*', lambda route: route.continue_()
            if route.request.url.startswith(base + '/') else route.abort())
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))
        def overview(route):
            if failures['overview']:
                route.fulfill(status=500, content_type='text/plain', body=canary)
            else:
                route.continue_()
        def grant(route):
            writes.append(route.request.post_data_json)
            if failures['grant']:
                held.append(route)
            else:
                route.continue_()
        page.route('**/access/admin/overview', overview)
        page.route('**/access/admin/reports', grant)
        page.add_init_script('localStorage.setItem("developaid_web_session",' +
                             json.dumps(core._telegram_session(chat, [])) + ')')
        page.goto(base, wait_until='domcontentloaded')
        page.add_style_tag(content='#profileDialog{display:none!important}')
        page.locator('#tariffsButton').click()
        expect(page.locator('#cabTabAdmin')).to_be_visible()
        page.locator('#cabTabAdmin').click()
        reports = page.locator('#reportsAdminList')
        expect(reports).to_contain_text('Не удалось загрузить аккаунты.')
        expect(reports).to_contain_text('HTTP 500')
        expect(reports).not_to_contain_text(canary)
        expect(page.locator('#grantChat')).to_be_disabled()
        expect(page.locator('#grantChat')).not_to_contain_text('Загружаю')
        page.screenshot(path=str(tmp_path / f'{width}-load-error.png'))
        failures['overview'] = False
        reports.get_by_role('button', name='Повторить загрузку', exact=True).click()
        checkbox = reports.locator('.access-reports-checkbox')
        expect(checkbox).to_have_count(1)
        expect(checkbox).to_be_enabled()
        expect(checkbox).not_to_be_checked()
        expect(page.locator('#grantChat')).to_be_enabled()
        expect(page.locator('#accessAdminList .access-reports-checkbox')).to_have_count(0)
        expect(page.locator('#accessAdminList table').first.locator('th')).to_have_count(4)
        geometry = checkbox.evaluate('''input => {
            const label = input.closest('label').getBoundingClientRect();
            const pane = document.querySelector('.cab').getBoundingClientRect();
            const form = document.querySelector('.grant-form').getBoundingClientRect();
            const list = document.querySelector('#reportsAdminList').getBoundingClientRect();
            const control = input.getBoundingClientRect();
            return {visible: label.top >= pane.top && label.bottom <= pane.bottom,
                beforeForm: list.bottom <= form.top, target: label.height >= 44,
                wholeControl: control.left >= list.left && control.right <= list.right,
                fits: list.left >= 0 && list.right <= innerWidth,
                noHorizontalScroll: document.querySelector('#reportsAdminList').scrollWidth <= list.width};
        }''')
        assert all(geometry.values()), geometry
        page.screenshot(path=str(tmp_path / f'{width}-access-first.png'))
        status = reports.locator('.access-reports-status')
        failures['grant'] = True
        checkbox.check()
        expect(checkbox).to_be_disabled()
        assert len(held) == 1
        held.pop().fulfill(status=503, content_type='text/plain', body=canary)
        expect(status).to_contain_text('HTTP 503')
        expect(status).not_to_contain_text(canary)
        expect(checkbox).not_to_be_checked()
        expect(checkbox).to_be_enabled()
        assert access.account_permission(chat)['allowed'] is False
        failures['grant'] = False
        checkbox.check()
        expect(status).to_have_text('Доступ к отчётам выдан.')
        expect(checkbox).to_be_checked()
        assert access.account_permission(chat)['allowed'] is True
        checkbox.uncheck()
        expect(status).to_have_text('Доступ к отчётам закрыт.')
        assert access.account_permission(chat)['allowed'] is False
        assert core.access_status(chat) == before
        assert [entry['allowed'] for entry in writes] == [True, True, False]
        assert all(entry['chat'] == chat for entry in writes)
        assert not errors
        page.screenshot(path=str(tmp_path / f'{width}-revoked.png'))
        browser.close()
