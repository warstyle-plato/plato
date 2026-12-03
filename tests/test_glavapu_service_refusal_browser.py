"""Отказ источника виден на странице и не выдаёт сохранённый ТЭП за новый."""

import json

import pytest

from tests import browser


@pytest.fixture(scope="module")
def page():
    chrome = browser.chromium_or_skip()
    from playwright.sync_api import sync_playwright
    import main_registry

    with browser.serve(main_registry.app, 19917) as origin:
        with sync_playwright() as pw:
            browser_ = pw.chromium.launch(executable_path=str(chrome))
            tab = browser_.new_page()
            # Даже сторонние картинки и карты стенду не нужны.
            tab.route("**/*", lambda route: route.continue_()
                      if route.request.url.startswith(origin) else route.abort())
            tab.goto(origin + "/", wait_until="domcontentloaded")
            browser.wait_for_result(tab)
            yield tab
            browser_.close()


@pytest.mark.parametrize("number", ["77:01:0002014:6331", "50:21:0000000:1"])
def test_failure_keeps_saved_values_and_hides_previous_fresh_preview(page, number):
    requests = []

    def unavailable(route):
        requests.append(route.request.url)
        route.fulfill(status=502, content_type="application/json", body=json.dumps({
            "detail": "Сервис ГлавАПУ временно недоступен: его сервер ответил HTTP 403. "
                      "Сведения об участке не получены. Повторите попытку позже."}, ensure_ascii=False))

    page.route("**/cadastral/analyze", unavailable)
    page.route("**/mo/calculate", lambda route: (
        requests.append("UNEXPECTED MO"), route.fulfill(status=500, body="{}")))
    page.evaluate("""number=>{
      inputs.site_area_ha=2.5;
      inputs._glavapu_import={calculated_at:'2026-01-01'};
      inputs._manual_tep_import={filename:'saved.xlsx'};
      tep.apartments.gns=12345;
      document.getElementById('cadastralNumbers').value=number;
      document.getElementById('glavapuPreview').style.display='block';
      document.getElementById('cadastralPreview').style.display='block';
      document.getElementById('moPreview').style.display='block';
    }""", number)
    before = page.evaluate("()=>JSON.stringify({inputs,tep})")
    page.evaluate("()=>obtainTep()")
    assert len(requests) == 1 and requests[0].endswith("/cadastral/analyze")
    assert page.evaluate("()=>JSON.stringify({inputs,tep})") == before
    status = page.locator("#cadastralStatus")
    assert status.locator(".import-error").count() == 1
    assert "ГлавАПУ" in status.inner_text() and "HTTP 403" in status.inner_text()
    assert "Значения проекта не обновлены" in status.inner_text()
    assert "Готово" not in status.inner_text() and "не нашёл" not in status.inner_text()
    for selector in ("#glavapuPreview", "#cadastralPreview", "#moPreview"):
        assert not page.locator(selector).is_visible()
    page.unroute("**/cadastral/analyze", unavailable)
    page.unroute("**/mo/calculate")
