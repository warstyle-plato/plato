"""Optional Chromium regression for the private editor print entry point."""
import os
from pathlib import Path

import pytest


def test_private_floor_print_omits_live_status():
    pw = pytest.importorskip('playwright.sync_api')
    ui = Path(__file__).resolve().parents[1] / 'layouts_editor_ui'
    with pw.sync_playwright() as driver:
        executable = os.environ.get('LAYOUTS_CHROMIUM', driver.chromium.executable_path)
        if not Path(executable).is_file():
            pytest.skip('Provide LAYOUTS_CHROMIUM to run print checks')
        browser = driver.chromium.launch(executable_path=executable)
        try:
            page = browser.new_page()
            page.route('**/*', lambda route: route.abort())
            page.set_content((ui / 'index.html').read_text(encoding='utf-8'))
            page.add_style_tag(path=str(ui / 'style.css'))
            page.evaluate("""() => {
                document.querySelector('#catalog').hidden = false;
                document.querySelector('#floorEditStatus').textContent = 'Saved version';
                document.querySelector('#floorPlan').innerHTML = '<svg width="100" height="100"></svg>';
            }""")
            assert page.locator('#floorEditStatus').is_visible()
            page.evaluate("document.body.classList.add('print-floor')")
            page.emulate_media(media='print')
            assert page.locator('#floorPlan svg').is_visible()
            assert not page.locator('#floorEditStatus').is_visible()
            assert page.evaluate('getComputedStyle(document.body).backgroundColor') == 'rgb(255, 255, 255)'
            page.emulate_media(media='screen')
            assert page.locator('#floorEditStatus').is_visible()
        finally:
            browser.close()
