"""Ordinary typed data and display characters keep their HTML/JSON context."""
import json

from lxml import html
import pytest

import developaid_demo_project_view as viewer
from tests.test_demo_project_view import card, fixture, issue, core, CUT

DISPLAY_PROJECT = 'ЖК «Маяк» & Парк: 4 < 8 > 2, "А", O\'Neil — два\u2028три\u2029четыре'


@pytest.mark.parametrize('value', [DISPLAY_PROJECT, 'Первая строка\nВторая строка', '', True, False, None, 17, -2.5,
                                 ['Монитор', DISPLAY_PROJECT], {'project': DISPLAY_PROJECT, 'count': 2}])
def test_attribute_json_round_trips_normal_values_with_their_types(value):
    root = html.fragment_fromstring('<div data-value="' + viewer._json_attribute(value) + '"></div>')
    restored = json.loads(root.attrib['data-value'])
    assert restored == value and type(restored) is type(value)
    assert set(root.attrib) == {'data-value'} and not list(root)


@pytest.mark.parametrize('block', ['monitor', 'report'])
def test_native_recipient_page_displays_special_characters_without_script_interpolation(fixture, monkeypatch, block):
    from playwright.sync_api import sync_playwright, expect
    from tests import browser

    admin, _ = fixture
    monkeypatch.setattr(core.developaid_monitor, 'projects', lambda: [{'project': DISPLAY_PROJECT}])
    code = issue(admin, [block], DISPLAY_PROJECT)
    errors = []
    with browser.serve(core.app, 19339) as base, sync_playwright() as pw:
        engine = pw.chromium.launch(executable_path=str(browser.chromium_or_skip()), args=['--no-sandbox'])
        page = engine.new_page(viewport={'width': 390, 'height': 844})
        page.on('pageerror', lambda error: errors.append(str(error)))
        # Display-only synthetic responses keep this encoding test independent
        # of financial parsing; native calculations have their own acceptance.
        page.route('**/demo-view/native/**', lambda route: route.fulfill(
            status=503, json={'detail': 'Учебный источник не подключён.'}))
        page.route('**/demo-view/api/**', lambda route: route.fulfill(json={
            'pending': False, 'date': CUT, 'content': {'html': '<p>Учебная сводка</p>'}}))
        page.goto(base + '/demo/' + code, wait_until='domcontentloaded')
        page.click('#demoEnter'); page.wait_for_url('**/demo-view/' + block)
        if block == 'monitor':
            expect(page.locator('#project')).to_have_value(DISPLAY_PROJECT)
            assert page.evaluate('JSON.parse(document.body.dataset.scopedProject)') == DISPLAY_PROJECT
            assert DISPLAY_PROJECT in page.locator('.scoped-invite-nav').text_content()
        else:
            assert page.evaluate('JSON.parse(document.getElementById("content").dataset.viewBlock)') == block
            assert DISPLAY_PROJECT in page.locator('body').text_content()
            expect(page.locator('#content')).to_have_text('Учебная сводка')
        assert page.evaluate('Array.from(document.scripts, s => s.textContent).some(s => s.includes(' +
                             json.dumps(DISPLAY_PROJECT) + '))') is False
        assert not errors, errors
        engine.close()
