"""Визуальная проверка прода ловит то, что владелец ловил по скриншотам.

`scripts/prod_visual.py` после выката смотрит отрисованные страницы прода.
Здесь её судьи и снимок страницы проверяются на подделках: страница с
«undefined», пустым блоком и таблицей шире телефона обязана дать замечания,
чистая — ни одного; число PDF, расходящееся со страницей, — замечание, то же
число с другим округлением — нет. Старое замечание не уходит автору нового
выката.

Запуск: python3 -m pytest tests/test_prod_visual_catches_what_the_owner_saw.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import prod_visual as pv  # noqa: E402
from test_document_qualification import document  # noqa: E402,F401

BROKEN = """<!doctype html><html><head><meta name=viewport content="width=device-width">
<style>body{margin:0;font:14px sans-serif} .clip{width:40px;overflow:hidden;white-space:nowrap}</style></head>
<body>
<div class="card" id="rsIncome"><div class="section-title">Структура выручки</div>
  <table style="width:600px"><tr><td>NPV проекта (до финансирования)</td><td>undefined млрд ₽</td></tr>
  <tr><td>Чистая прибыль проекта</td><td>—</td></tr></table></div>
<div class="card" id="emptyCard"><div class="section-title">Сравнение стратегий</div></div>
<div class="clip">Очень длинная подпись плитки</div>
<p style="display:none">NaN скрыт и человеку не виден</p>
<p>Пересчитать производные по вводным · без учёта ГНС; дальше по пресету проекта.</p>
<div class="ia-verdict" id="iaVerdict"><div class="section-title">Инвестиционное решение</div>
  <h2 id="iaVerdictTitle">Экономика проходит</h2><div class="ia-verdict-grid"></div>
  <div class="ia-stamp" id="iaVerdictStamp"></div></div>
</body></html>"""

CLEAN = """<!doctype html><html><head><meta name=viewport content="width=device-width">
<style>body{margin:0;font:14px sans-serif}</style></head><body>
<div class="card"><div class="section-title">Ключевые показатели</div>
  <table><tr><td>NPV проекта (до финансирования)</td><td>1,23 млрд ₽</td></tr>
  <tr><td>IRR проекта (до финансирования)</td><td>18,4%</td></tr></table></div>
<div class="ia-verdict" id="iaVerdict"><div class="section-title">Инвестиционное решение</div>
  <h2 id="iaVerdictTitle">Экономика проходит</h2>
  <div class="ia-verdict-grid"><div class="ia-verdict-cell"><span>Максимум цены входа</span><b>1 450 млн ₽</b>
  <small>При LLCR не ниже 1,20x.</small></div></div>
  <div class="ia-stamp" id="iaVerdictStamp">Подбор выполнен полным пересчётом модели.</div></div>
</body></html>"""


@pytest.fixture(scope="module")
def scans() -> dict:
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    import browser

    path = browser.chromium_or_skip()
    out = {}
    with sync_playwright() as pw, pw.chromium.launch(executable_path=str(path)) as engine:
        for name, html in (("broken", BROKEN), ("clean", CLEAN)):
            for size, viewport in (("wide", pv.DESKTOP), ("phone", pv.PHONE)):
                page = engine.new_page(viewport=viewport)
                page.set_content(html)
                out[name, size] = page.evaluate(pv.SCAN_JS, {})
                page.close()
    return out


def _kinds(found: list[pv.Finding]) -> set[str]:
    return {f.kind for f in found}


def test_a_broken_page_is_caught(scans) -> None:
    found = pv.judge_scan(scans["broken", "wide"], "стенд", required=("verdict",))
    kinds = _kinds(found)
    assert "«undefined» в тексте" in kinds
    assert any(f.severity == pv.BREAK and "undefined" in f.kind for f in found)
    assert "заголовок без содержимого" in kinds
    assert "обрезанный текст" in kinds
    assert "прочерк или ноль вместо числа" in kinds
    assert "обязательный блок пуст" in kinds  # «Инвестиционное решение» без плиток
    assert any(k.startswith("жаргон") and "телеграф" in k for k in kinds)
    # Скрытый узел человек не видит — это не замечание.
    assert not any("NaN" in f.kind for f in found)


def test_a_wide_table_on_the_phone_is_caught(scans) -> None:
    found = pv.judge_scan(scans["broken", "phone"], "стенд", layout_only=True)
    overflow = [f for f in found if f.kind == "прокрутка вбок"]
    assert overflow and "#rsIncome" in overflow[0].where


def test_a_clean_page_has_no_findings(scans) -> None:
    assert pv.judge_scan(scans["clean", "wide"], "стенд", required=("verdict",)) == []
    assert pv.judge_scan(scans["clean", "phone"], "стенд", layout_only=True) == []


def test_a_missing_required_block_is_a_break(scans) -> None:
    found = pv.judge_scan(scans["clean", "wide"], "стенд", required=("verdict", "strategy"))
    assert [(f.severity, f.kind, f.where) for f in found] == [
        (pv.BREAK, "обязательный блок не показан", "Сравнение стратегий")]


def test_closed_details_are_not_visible_empty_sections() -> None:
    """Print styles can leave rectangles for contents of a closed details."""
    from playwright.sync_api import sync_playwright
    import browser

    with sync_playwright() as pw, pw.chromium.launch(
            executable_path=str(browser.chromium_or_skip())) as engine:
        page = engine.new_page()
        page.set_content('<details><summary>Подробнее</summary>'
                         '<section><h3>Пустой раздел</h3></section>'
                         '<p>Вводные · DSCR</p></details>')
        scan = page.evaluate(pv.SCAN_JS, {})
        assert scan['empty'] == []
        assert not any('DSCR' in text['text'] for text in scan['texts'])
        page.locator('summary').click()
        scan = page.evaluate(pv.SCAN_JS, {})
        assert [item['title'] for item in scan['empty']] == ['Пустой раздел']
        assert 'section' in scan['empty'][0]['where']
        assert any('DSCR' in text['text'] for text in scan['texts'])


def test_unified_object_decision_requires_visible_verdict_and_report_values() -> None:
    """A renamed report section is valid; deleting its result is not."""
    from playwright.sync_api import sync_playwright
    import browser

    html = '<div id="iaVerdict"><h2 id="iaVerdictTitle">Экономика проходит</h2>' \
        '<p id="iaVerdictLead">Чистая прибыль составляет 10 млн ₽. IRR проекта 18%.</p>' \
        '<div id="iaVerdictStamp">Подбор выполнен.</div>' \
        + ''.join(f'<div class="ia-verdict-cell"><span>{label}</span><b>1,2</b></div>'
                  for label in ('Покрытие кредита объектов', 'Цена входа',
                                'Максимум цены входа', 'Запас к цене')) + '</div>' \
        '<section id="rsObj-summary"><h2>Итог</h2><table>' \
        + ''.join(f'<tr><td>{label}</td><td>{i} млн ₽</td></tr>'
                  for i, label in enumerate(('Выручка', 'Чистая прибыль проекта',
                                             'Цена входа (участок, сделка)'))) \
        + '</table></section>'
    with sync_playwright() as pw, pw.chromium.launch(
            executable_path=str(browser.chromium_or_skip())) as engine:
        page = engine.new_page()
        page.set_content(html)
        scan = page.evaluate(pv.SCAN_JS, {})
        assert scan['blocks']['decision'] > 0
        assert not pv.judge_scan(scan, 'объект', required=('verdict', 'decision'))
        # The legacy ID also needs financial content, rather than passing on
        # its name alone. A genuine negative/zero result is still a result.
        page.locator('#rsObj-summary').evaluate("e => e.id = 'rsObj-decision'")
        assert not pv.judge_scan(page.evaluate(pv.SCAN_JS, {}), 'объект', required=('decision',))
        for mutation in ["document.getElementById('iaVerdict').remove()",
                         "document.querySelector('#rsObj-summary table').remove()",
                         "document.getElementById('iaVerdictLead').textContent=''",
                         "document.querySelectorAll('#iaVerdict b').forEach(e=>e.textContent='')",
                         "document.querySelectorAll('#rsObj-summary td:last-child').forEach(e=>e.textContent='')",
                         "document.querySelectorAll('#rsObj-summary td:last-child').forEach(e=>e.style.display='none')",
                         "document.querySelector('#iaVerdictTitle').style.visibility='hidden'",
                         "document.querySelector('#iaVerdictTitle').textContent='Расчёт не выполнен'",
                         "document.querySelectorAll('#iaVerdict b').forEach(e=>e.style.display='none')",
                         "document.querySelectorAll('#iaVerdict span').forEach(e=>e.style.display='none')",
                         """document.querySelector('#rsObj-summary').innerHTML =
                             '<table><tr><td>Посетители магазина</td><td>200</td></tr>' +
                             '<tr><td>Дождливые дни</td><td>10</td></tr>' +
                             '<tr><td>Температура воздуха</td><td>12</td></tr></table>'""",
                         """document.querySelector('#iaVerdictTitle').textContent = 'Погода в городе';
                             document.querySelector('#iaVerdictLead').textContent = 'Температура воздуха 12 градусов.';
                             document.querySelectorAll('#iaVerdict span').forEach(e => e.textContent = 'Температура воздуха')""",
                         "document.querySelectorAll('#iaVerdict span').forEach(e => e.textContent = 'Показатель погоды')",
                         "document.querySelectorAll('#rsObj-summary td:last-child').forEach(e=>e.textContent='200 посетителей')",
                         """document.querySelector('#rsObj-summary').id = 'rsObj-decision';
                             document.querySelector('#rsObj-decision').innerHTML = '<h2>Погода</h2><p>12 градусов</p>'"""]:
            page.set_content(html)
            page.evaluate(mutation)
            failures = pv.judge_scan(page.evaluate(pv.SCAN_JS, {}), 'объект', required=('decision',))
            assert any(f.severity == pv.BREAK and f.where == 'Решение' for f in failures)


def test_offcanvas_drawer_is_hidden_but_scrollable_content_is_checked() -> None:
    from playwright.sync_api import sync_playwright
    import browser

    with sync_playwright() as pw, pw.chromium.launch(
            executable_path=str(browser.chromium_or_skip())) as engine:
        page = engine.new_page(viewport=pv.PHONE)
        page.set_content('<aside id="drawer" style="position:fixed;right:0;top:0;'
                         'width:300px;transform:translateX(110%)"><p>DSCR открытой панели</p></aside>'
                         '<p style="margin-top:2000px">ГНС ниже первого экрана</p>')
        scan = page.evaluate(pv.SCAN_JS, {})
        assert not any('DSCR открытой панели' in t['text'] for t in scan['texts'])
        assert any('ГНС ниже первого экрана' in t['text'] for t in scan['texts'])
        assert any('ГНС' in f.kind for f in pv.judge_scan(scan, 'стенд'))
        page.locator('#drawer').evaluate("e => e.style.transform = 'none'")
        scan = page.evaluate(pv.SCAN_JS, {})
        assert any('DSCR открытой панели' in t['text'] for t in scan['texts'])
        assert any('DSCR' in f.kind for f in pv.judge_scan(scan, 'стенд'))
        # A fixed child can escape an untransformed parent's box and remain
        # visible. Its real bounds, rather than the parent alone, decide.
        page.locator('#drawer').evaluate("""e => {
            e.style.right = '-500px';
            e.querySelector('p').style.cssText = 'position:fixed;left:0;top:0';
        }""")
        scan = page.evaluate(pv.SCAN_JS, {})
        assert any('DSCR' in f.kind for f in pv.judge_scan(scan, 'стенд'))


@pytest.mark.parametrize('width', [1440, 390])
@pytest.mark.parametrize('needs_review,expected_title', [
    (False, 'Предварительная экономика: есть неоценённые обязательства'),
    (True, 'Предварительная экономика: перепроверьте условия документа'),
])
def test_calculated_document_qualified_object_has_a_visible_decision(
        document, monkeypatch, width, needs_review, expected_title):
    """Real signed/unverified inputs reach calculate and the actual PAGE renderer."""
    import copy
    import socket

    import main
    import intake_qualification as qual
    import browser
    from main_registry import app
    from playwright.sync_api import sync_playwright
    from test_an_office_shows_sale_and_rent_side_by_side import _spec

    core = main.core
    record = document()
    inputs, tep = _spec(project_name='Visual document fixture',
                        purchase_price_mln=record['inputs']['purchase_price_mln'])
    inputs[qual.KEY] = copy.deepcopy(record['inputs'][qual.KEY])
    if needs_review:
        # A changed binding is genuinely rejected by document verification.
        # The financial result is still computed with a review qualification.
        inputs[qual.KEY]['binding'] = '0' * 64
    result = core.calculate(core.CalcRequest(inputs=inputs, tep=tep, rates=[]))
    assert result['report']['layout']['object_frame'] is True
    assert result['summary']['intake_qualification']['verified'] is not needs_review
    assert result['report']['entry_price_verdict']['title'] == expected_title

    monkeypatch.setattr(core, 'require_calc_access', lambda *a, **kw: {'allowed': True})
    monkeypatch.setattr(core, '_telegram_token', lambda: '')
    with socket.socket() as reserved:
        reserved.bind(('127.0.0.1', 0))
        port = reserved.getsockname()[1]
    with browser.serve(app, port) as base, sync_playwright() as pw, pw.chromium.launch(
            executable_path=str(browser.chromium_or_skip())) as chrome:
        page = chrome.new_page(viewport={'width': width, 'height': 1000}, locale='ru-RU')
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.route('**/ia/goal-seek', lambda route: route.fulfill(
            status=200, json={'available': False, 'reason': 'Display-only fixture'}))
        page.goto(base, wait_until='domcontentloaded')
        browser.wait_for_result(page)
        # Use the genuine calculated DTO, not a forged financial summary.
        page.evaluate('''data => {
            Object.assign(inputs, data.inputs); lastResult = data.result;
            renderInputs(); renderResult();
        }''', {'inputs': inputs, 'result': result})
        page.locator('.ia-nav').get_by_role('button', name='Результат', exact=True).click()
        assert page.locator('#iaVerdictTitle').inner_text() == expected_title
        scan = page.evaluate(pv.SCAN_JS, {})
        assert scan['blocks']['decision'] > 0
        assert not [f for f in pv.judge_scan(scan, 'объект с документом', required=('decision',))
                    if f.severity == pv.BREAK]
        # Recognizing these two statuses must not admit an arbitrary prefix.
        page.locator('#iaVerdictTitle').evaluate(
            "e => e.textContent = 'Предварительная экономика: прогноз погоды'")
        assert any(f.severity == pv.BREAK and f.where == 'Решение' for f in
                   pv.judge_scan(page.evaluate(pv.SCAN_JS, {}), 'подмена', required=('decision',)))
        assert errors == []


def test_the_same_number_matches_up_to_rounding() -> None:
    assert pv.same_number("1,23 млрд ₽", "Чистая прибыль проекта 1 234 млн ₽")
    assert pv.same_number("18,4%", "IRR проекта (до финансирования) 18,42 %")
    assert not pv.same_number("1,23 млрд ₽", "Чистая прибыль проекта 1 284 млн ₽")
    assert not pv.same_number("18,4%", "18,4 млн ₽")  # другой род числа


def test_a_number_differing_from_the_page_is_reported(scans) -> None:
    pairs = scans["clean", "wide"]["pairs"]
    same = "NPV проекта (до финансирования) 1 230 млн ₽ IRR проекта (до финансирования) 18,4% " \
           "Максимум цены входа 1,45 млрд ₽"
    assert pv.judge_numbers(pairs, same, "PDF", "жильё") == []
    fake = same.replace("1 230 млн", "1 330 млн")
    found = pv.judge_numbers(pairs, fake, "PDF", "жильё")
    assert [f.where for f in found] == ["NPV проекта (до финансирования)"]
    assert "1,23 млрд ₽" in found[0].text and "1 330 млн" in found[0].text


def test_only_new_findings_go_to_the_author() -> None:
    old = pv.Finding(pv.NOTE, "Главная, жильё", "телеграф", "#iaVerdictStamp", "Подбор 25.10.2026 07:26")
    fresh = pv.Finding(pv.BREAK, "Главная, офис", "«undefined» в тексте", "#rsIncome", "undefined млрд ₽")
    # Первый прогон: прошлого нет — автора у замечаний нет, автору выката не пишем.
    pv.mark_new([old, fresh], None)
    assert not old.new and not fresh.new
    assert pv.author_note([old, fresh], "https://x", {}) == ""
    # Дата в тексте сменилась — замечание то же, а не новое.
    seen = pv.Finding(old.severity, old.surface, old.kind, old.where, "Подбор 26.10.2026 08:01")
    pv.mark_new([old, fresh], {"findings": [{"key": seen.key}]})
    assert not old.new and fresh.new
    note = pv.author_note([old, fresh], "https://x", {})
    assert "#rsIncome" in note and "#iaVerdictStamp" not in note


def test_the_visual_check_runs_after_the_smoke_in_the_same_dispatch() -> None:
    text = (ROOT / ".github/workflows/prod-smoke.yml").read_text(encoding="utf-8")
    job = text.split("\n  visual:\n", 1)
    assert len(job) == 2, "в prod-smoke.yml нет задания visual"
    body = job[1]
    assert "needs: smoke" in body and "if: ${{ !cancelled() }}" in body
    assert "scripts/prod_visual.py" in body and "--baseline" in body
    assert "\n  workflow_run:" not in text  # диспатч от сборки — см. шапку workflow
