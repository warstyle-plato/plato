"""Тизер: сначала карточка, потом вопросы, расчёт — только кнопкой.

Владелец 25.10.2026: бот на сайте и в Telegram разбирал тизер так, что всё шло
сразу — таблица разбора и первый вопрос приходили вместе, каждый ответ тут же
писался в модель и пересчитывал её, а числа таблицы без отдельной кнопки до
движка не доходили вовсе («Светлый 4»: дом 82 840 м² и офисы 26 300 м²
остались за бортом, расчёт шёл по умолчанию 130 717 м² квартир). Непонятно
было, что ушло в движок.

Теперь путь в три шага, одинаковый на сайте и в боте (`teaser_card.py`):
1. карточка — найдено (со страницей), уйдёт в расчёт (поле и значение с
   происхождением), не хватает (что возьмётся по умолчанию или по норме);
   вопросов нет, модель не меняется;
2. вопросы — только о недостающем, по одному; ответ меняет карточку;
3. «Всё верно, считать» — и движок получает ровно строки карточки.

Запуск: python3 -m pytest tests/test_the_teaser_card_comes_first.py -q
"""

from __future__ import annotations

import base64
import copy
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from browser import chromium_or_skip, wait_for_result  # noqa: E402

import document_intake  # noqa: E402
import main as wrapper  # noqa: E402
import teaser_card  # noqa: E402

from starlette.requests import Request

core = wrapper.core
# A real, stable server request identity for the direct handler tests.
request = Request({"type": "http", "method": "POST", "path": "/agent/document",
                   "headers": [], "query_string": b""})
PORT = 18293
NUMBER = "77:08:0010008:1049"
TEXT = ("[стр. 1]\nСветлый 4. Инвестиционный тизер\n\n"
        "[стр. 2]\nТЭП: жилой комплекс – 82 840 м2\nофисы – 26 300 м2\n\n"
        f"[стр. 3]\nЛьгота МПТ – 2,57 млрд руб.\nКН {NUMBER}\nПлатёж 2,55 млрд руб. за SPV")
EXTRACTION = {
    "fields": [
        {"key": "cadastral_numbers", "value": [NUMBER], "unit": "список", "quote": f"КН {NUMBER}"},
        {"key": "residential_spp_sqm", "value": "82 840", "unit": "м2",
         "quote": "жилой комплекс – 82 840 м2"},
        {"key": "offices_gba_sqm", "value": "26 300", "unit": "м2", "quote": "офисы – 26 300 м2"},
        {"key": "vri_relief_mln", "value": "2,57", "unit": "млрд руб.",
         "quote": "Льгота МПТ – 2,57 млрд руб."},
    ],
    "questions": [
        {"key": "", "question": "Платёж 2,55 млрд руб. за SPV — куда отнести?",
         "quote": "Платёж 2,55 млрд руб. за SPV",
         "options": ["В цену сделки — платится на входе", "В соцнагрузку — идёт своей датой"]},
        # Тизер номер участка назвал — вопрос о нём снимается.
        {"key": "cadastral_numbers", "question": "Какой кадастровый номер участка?", "options": []},
        {"key": "resettlement_cost_mln", "question": "Требуется ли расселение?",
         "options": ["Расселение не требуется — 0", "Требуется"]},
    ],
    "notes": [],
}


@pytest.fixture(autouse=True)
def local_browser_requests_only(monkeypatch):
    """Browser requests stay local, just like Python requests in conftest."""
    from playwright.sync_api import Browser
    original = Browser.new_page

    def new_page(browser, *args, **kwargs):
        page = original(browser, *args, **kwargs)
        page.route("**/*", lambda route: route.fallback()
                   if urlsplit(route.request.url).hostname in {"127.0.0.1", "localhost", "::1"}
                   else route.abort())
        return page

    monkeypatch.setattr(Browser, "new_page", new_page)


def _stub(monkeypatch) -> None:
    monkeypatch.setattr(core, "_require_web_access", lambda *_a, **_k: None)
    monkeypatch.setattr(core, "usage_track", lambda *_a, **_k: None)
    monkeypatch.setattr(document_intake, "extract_text",
                        lambda _data, name: {"text": TEXT, "pages": 3, "filename": name})
    monkeypatch.setattr(core, "plato_answer",
                        lambda *_a: {"answer": json.dumps(EXTRACTION, ensure_ascii=False)})


def _parse(monkeypatch) -> dict:
    _stub(monkeypatch)
    return core.agent_document(core.AgentDocumentRequest(
        filename="svetly4.pdf", content_b64=base64.b64encode(b"%PDF").decode(),
        inputs=dict(core.DEFAULT_INPUTS), tep=core.TEP_DEFAULT), request)


def _answer(card: dict, **kw) -> dict:
    shown = core.agent_document_card(core.AgentDocumentCardRequest(
        intake_id=card["id"], inputs=dict(core.DEFAULT_INPUTS), tep=core.TEP_DEFAULT), request)
    return core.agent_document_answer(core.AgentDocumentAnswerRequest(
        intake_id=card["id"], queue_revision=shown["queue_revision"], question_token=shown["question_token"],
        inputs=dict(core.DEFAULT_INPUTS), tep=core.TEP_DEFAULT, **kw), request)


# --- карточка: один сборщик, страница у каждого числа -------------------------

def test_the_page_is_read_from_the_text_not_guessed() -> None:
    assert teaser_card.quote_page(TEXT, "офисы – 26 300 м2") == 2
    assert teaser_card.quote_page(TEXT, f"КН {NUMBER}") == 3
    # Цитаты нет в тексте — страницы нет, а не первая попавшаяся.
    assert teaser_card.quote_page(TEXT, "торговый центр 5 000 м2") is None
    row = teaser_card.locate_pages([{"key": "x", "quote": "нет такого", "page": 7}], TEXT)[0]
    assert row["page"] == 7 and row["page_checked"] is False
    assert "по словам разбора" in teaser_card.page_text(row)


def test_the_first_step_is_a_card_without_questions_and_without_changes(monkeypatch) -> None:
    got = _parse(monkeypatch)
    card = got["card"]
    assert "queue" not in got, "первый шаг не должен открывать вопрос"
    found = {row["key"]: row for row in card["found"]}
    assert found["offices_gba_sqm"]["page_text"] == "стр. 2"
    assert found["cadastral_numbers"]["page_text"] == "стр. 3"
    assert "Спрошу" in found["vri_relief_mln"]["status"]
    engine = {row["path"]: row for row in card["to_engine"]}
    split = core.MKD_SPP_SPLIT["apartments"]
    assert engine["tep.apartments.gns"]["value"] == round(82_840 * split, 2)
    assert engine["inputs.offices_gba_sqm"]["value"] == 26_300
    assert engine["inputs.offices_enabled"]["value"] is True
    assert "стр. 2" in engine["inputs.offices_gba_sqm"]["origin"]
    # Льгота — заявление продавца: в расчёт только ответом.
    assert "inputs.vri_relief_mln" not in engine
    missing = {row["key"]: row for row in card["missing"]}
    assert missing["purchase_price_mln"]["origin"] == "По умолчанию модели DevelopAid."
    assert missing["resettlement_cost_mln"]["how"] == "ask"
    assert missing["retail_gba_sqm"]["how"] == "absent"
    assert missing["project_class"]["how"] == "ask"
    q = card["questions"]
    # Вопрос о номере участка снят: на него ответил тизер.
    assert q["total"] == 4 and q["index"] == 0
    assert "Какой кадастровый номер участка?" in card["answered_by_document"]


def test_answers_change_the_card_not_the_model(monkeypatch) -> None:
    card = _parse(monkeypatch)["card"]
    first = _answer(card, index=0, choice=0)
    assert first["applied"][0]["key"] == "purchase_price_mln"
    assert "inputs" not in first, "ответ не должен отдавать вводные для записи в модель"
    _answer(card, index=1, choice=0)
    _answer(card, index=2, choice=1)  # взять льготу тизера
    last = _answer(card, index=3, choice=1)  # класс «Бизнес»
    final = last["card"]
    assert final["ready"] is True
    engine = {row["path"]: row["value"] for row in final["to_engine"]}
    assert engine["inputs.purchase_price_mln"] == 2550.0
    assert engine["inputs.resettlement_cost_mln"] == 0.0
    assert engine["inputs.vri_relief_mln"] == 2570.0
    assert engine["inputs.vri_relief_mode"] == "amount"
    assert engine["inputs.project_class"] == "business"
    assert engine["inputs.apartment_price_th"] == core.PROJECT_CLASS_PRESETS["business"]["apartment_price_th"]


def test_the_class_shows_this_projects_numbers_and_keeps_typed_ones(monkeypatch) -> None:
    """Класс ставит то, что поставит страница в ЭТОМ проекте (регион, личные
    настройки), а вписанное руками не трогает — и карточка так и говорит."""
    card = _parse(monkeypatch)["card"]
    inputs = {**core.DEFAULT_INPUTS, "_class_manual": ["parking_price_th"], "parking_price_th": 3200}
    profile = {"business": {"apartment_price_th": 480}}
    for index in range(3):
        card = core.agent_document_answer(core.AgentDocumentAnswerRequest(
            intake_id=card["id"], index=index, action="skip", inputs=inputs, tep=core.TEP_DEFAULT,
            queue_revision=card["queue_revision"], question_token=card["question_token"]), request)["card"]
    got = core.agent_document_answer(core.AgentDocumentAnswerRequest(
        intake_id=card["id"], index=3, choice=1, inputs=inputs, tep=core.TEP_DEFAULT,
        class_profile=profile, queue_revision=card["queue_revision"], question_token=card["question_token"]), request)["card"]
    engine = {row["path"]: row["value"] for row in got["to_engine"]}
    assert engine["inputs.apartment_price_th"] == 480, "карточка показала базу, а не цену проекта"
    assert "inputs.parking_price_th" not in engine, "класс затёр вписанное руками"
    kept = next(row for row in got["missing"] if row["key"] == "parking_price_th")
    assert kept["value"] == 3200 and "Вписано вручную" in kept["origin"]


def test_a_repeated_click_does_not_answer_the_next_question(monkeypatch) -> None:
    card = _parse(monkeypatch)["card"]
    _answer(card, index=0, choice=0)
    with pytest.raises(core.HTTPException) as conflict:
        _answer(card, index=0, choice=1)
    assert conflict.value.status_code == 409
    assert conflict.value.detail["card"]["questions"]["index"] == 1


def test_the_bot_overrides_are_exactly_the_card_rows(monkeypatch) -> None:
    card = _parse(monkeypatch)["card"]
    overrides = teaser_card.calc_overrides(card)
    assert overrides["offices_gba_sqm"] == 26_300
    assert overrides["_tep"]["apartments"]["gns"] == round(82_840 * core.MKD_SPP_SPLIT["apartments"], 2)
    assert set(overrides["_field_origin"]) == {row["path"] for row in card["to_engine"]
                                              if not row["path"].startswith("land.")}
    # Чего нет в карточке «уйдёт в расчёт», того нет и в расчёте бота.
    assert "purchase_price_mln" not in overrides


def test_the_bot_carries_the_parcels_and_their_document_origin(monkeypatch) -> None:
    numbers = [NUMBER, "77:08:0010008:1050"]
    card = _ready_owned_bot_card(monkeypatch, numbers, "moscow")
    overrides = teaser_card.calc_overrides(card)
    assert overrides["_cadastral_query"] == ", ".join(numbers)
    assert overrides["_cadastral_origin"]["source"] == "document"
    assert "стр. 3" in overrides["_cadastral_origin"]["text"]
    token = core._telegram_intake_calc_markup(1, card, "moscow")["inline_keyboard"][0][0]["web_app"]["url"]
    from urllib.parse import parse_qs
    session = parse_qs(urlsplit(token).fragment)["telegram_session"][0]
    delivered = core.telegram_session_data(core.TelegramSessionRequest(session=session))
    assert delivered["cadastral_numbers"] == numbers
    assert delivered["calc_overrides"]["_cadastral_query"] == ", ".join(numbers)
    assert delivered["overrides_review_required"] is False


def test_a_later_manual_parcel_is_not_replaced_by_the_teaser(monkeypatch) -> None:
    import page_blocks
    card = _ready_owned_bot_card(monkeypatch, [NUMBER], "moscow")
    overrides = teaser_card.calc_overrides(card)
    prelude = (
        "const telegramCalcOverrides=" + json.dumps(overrides) + ";\n"
        "const INPUT_DEFAULT={},inputs={},tep={};\n"
        "const field={value:''};const document={getElementById:()=>field};\n"
        "function showCadastralOrigin(){} function syncTep(){}\n"
        "function cloneValue(x){return JSON.parse(JSON.stringify(x))}\n"
    )
    stdout, _ = page_blocks.run(prelude, """
        applyTelegramCalcOverrides.restoreParcel=true;
        applyTelegramCalcOverrides();
        const initial={query:inputs._cadastral_query,origin:inputs._cadastral_origin};
        field.value='77:08:0010008:9999';
        typeCadastralField(field.value);
        applyTelegramCalcOverrides();
        console.log(JSON.stringify({initial,query:inputs._cadastral_query,
            field:field.value,origin:inputs._cadastral_origin}));
    """)
    state = json.loads(stdout)
    assert state["initial"]["query"] == NUMBER
    assert state["initial"]["origin"]["source"] == "document"
    assert state["query"] == state["field"] == "77:08:0010008:9999"
    assert state["origin"]["source"] == "manual"


def test_edit_launch_keeps_the_saved_parcel() -> None:
    import page_blocks
    stdout, _ = page_blocks.run("""
        const telegramSession='synthetic',telegramMode='edit',telegramCad='77:08:0010008:1049';
        let telegramCalcOverrides={},telegramOverridesReviewRequired=false;
        const inputs={_cadastral_query:'77:08:0010008:9999'},tep={},INPUT_DEFAULT={};
        const window={};const document={getElementById:()=>null};
        async function loadTelegramSessionData(){return {overrides_review_required:false,
            calc_overrides:{_cadastral_query:telegramCad}}}
        function renderInputs(){} function renderTep(){} function renderPhasing(){}
        function syncProjectClassSelector(){} function syncProjectKindSelector(){}
        function openTab(){} function telegramProgress(){} function setupTelegramEditSubmit(){}
        async function calculate(){}
    """, """
        (async()=>{
            await runTelegramLaunch();
            console.log(JSON.stringify({query:inputs._cadastral_query,
                restore:!!applyTelegramCalcOverrides.restoreParcel}));
        })().catch(e=>{console.error(e);process.exit(1)});
    """)
    assert json.loads(stdout) == {"query": "77:08:0010008:9999", "restore": False}


def test_matching_saved_sources_keep_the_manual_query_text() -> None:
    import page_blocks
    state = page_blocks.run_json("""
        const query='77:09:0010009:9002, 77:09:0010009:9001';
        const numbers=['77:09:0010009:9001','77:09:0010009:9002'];
        const origin={source:'manual',text:'вписано вручную'};
        const inputs={_cadastral_query:query,_cadastral_origin:origin,
            _cadastral_analysis:{requested:numbers},_land_lookup:{query:numbers.join(', ')}};
        let cadastralAnalysis=null,landLookup=null;
        const field={value:''},cadastralStatus={innerHTML:''};
        const document={getElementById:()=>field};
        function showCadastralOrigin(){} function renderCadastralPreview(){}
        function renderLandLookup(){} function loadLandScreening(){}
        function cloneValue(x){return JSON.parse(JSON.stringify(x))}
    """, """
        renderStoredCadastral();renderStoredLand();
        console.log(JSON.stringify({query:inputs._cadastral_query,field:field.value,
            origin:inputs._cadastral_origin,analysis:!!cadastralAnalysis,lookup:!!landLookup}));
    """)
    assert state == {"query": "77:09:0010009:9002, 77:09:0010009:9001",
                     "field": "77:09:0010009:9002, 77:09:0010009:9001",
                     "origin": {"source": "manual", "text": "вписано вручную"},
                     "analysis": True, "lookup": True}


def test_the_parcel_rows_have_no_number_before_the_calculation(monkeypatch) -> None:
    _stub(monkeypatch)
    got = core.agent_document(core.AgentDocumentRequest(
        filename="svetly4.pdf", content_b64=base64.b64encode(b"%PDF").decode()), request)
    queue = json.loads(core._intake_queue_path(got["card"]["id"]).read_text(encoding="utf-8"))
    card = core.teaser_card_view(queue, dict(core.DEFAULT_INPUTS), core.TEP_DEFAULT, by_parcel=True)
    missing = {row["key"]: row for row in card["missing"]}
    # Отсутствие данных — не ноль: город посчитает при расчёте.
    assert missing["school_places"]["value"] is None
    assert "ГлавАПУ" in missing["school_places"]["origin"]


# --- страница: что видит человек и что получает движок -------------------------

def test_on_the_page_card_then_questions_then_the_button(monkeypatch) -> None:
    chrome = chromium_or_skip()
    from playwright.sync_api import sync_playwright
    import uvicorn

    _stub(monkeypatch)
    server = uvicorn.Server(uvicorn.Config(wrapper.app, host="127.0.0.1", port=PORT,
                                           log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    calcs: list[dict] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=str(chrome))
            page = browser.new_page(viewport={"width": 390, "height": 844})
            errors: list[str] = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("request", lambda r: calcs.append(json.loads(r.post_data or "{}"))
                    if r.method == "POST" and r.url.endswith("/calculate") else None)
            page.goto(f"http://127.0.0.1:{PORT}/", wait_until="networkidle")
            wait_for_result(page)
            calcs_before = len(calcs)
            page.evaluate("() => toggleAgent(true)")
            page.set_input_files("#aiFile", files=[{"name": "svetly4.pdf",
                                                    "mimeType": "application/pdf",
                                                    "buffer": b"%PDF-1.4 stub"}])
            page.wait_for_function("() => !aiBusy && aiCard !== null", timeout=15_000)
            # Снимок после загрузки: окно перед запросом переписывает поля во
            # вводные (`syncInputsForAgent`), и это не запись из тизера.
            before = page.evaluate("() => JSON.stringify([inputs, tep])")
            card_text = page.locator(".ai-card").last.inner_text()
            questions_on_first_step = page.locator(".ai-question").count()

            page.locator(".ai-card").last.get_by_role("button", name="Перейти к вопросам").click()
            for answered, name in enumerate(("В цену сделки — платится на входе",
                                             "Расселение не требуется — 0",
                                             "Взять сумму тизера — 2,57 млрд руб.", "Бизнес"), 1):
                page.locator(".ai-question").last.get_by_role("button", name=name).click()
                # Ответ принят, когда карточка ушла на следующий вопрос.
                page.wait_for_function(
                    f"() => !aiBusy && aiCard && aiCard.questions.index === {answered}",
                    timeout=10_000)
            unchanged = page.evaluate("() => JSON.stringify([inputs, tep])") == before
            calcs_during = len(calcs) - calcs_before
            final_text = page.locator(".ai-card").last.inner_text()
            shown = page.evaluate("() => aiCard.to_engine.filter(r => !r.derived).map(r => [r.path, r.value])")

            page.locator(".ai-card").last.get_by_role("button", name="Всё верно, считать").click()
            page.wait_for_function(
                "() => !aiBusy && /Модель пересчитана|не пересчиталась/.test("
                "([...document.querySelectorAll('.ai-card .ai-intake-recalc')].pop()?.textContent||''))",
                timeout=30_000)
            recalc = page.locator(".ai-card").last.locator(".ai-intake-recalc").inner_text()
            mismatch = page.locator(".ai-card").last.inner_text()
            origin = page.evaluate("() => (inputs._field_origin||{})['inputs.offices_gba_sqm']")
            cad = page.evaluate("() => document.getElementById('cadastralNumbers').value")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=10)

    assert not errors, errors
    assert questions_on_first_step == 0, "на первом шаге уже задан вопрос"
    for line in ("Что найдено в тизере", "стр. 2", "Что уйдёт в расчёт", "Чего нет в тизере",
                 "По умолчанию модели DevelopAid", "Модель пока не менялась"):
        assert line in card_text, line
    assert unchanged, "ответы на вопросы записались в модель до кнопки «Всё верно, считать»"
    assert calcs_during == 0, "модель пересчитывалась во время вопросов"
    assert "Всё верно, считать" in final_text and "2 550" in final_text
    assert "Модель пересчитана" in recalc, recalc
    assert "Не совпало с карточкой" not in mismatch, mismatch
    # Движок получил ровно строки карточки.
    sent = calcs[-1]
    for path, value in shown:
        parts = path.split(".")
        if parts[0] == "inputs":
            got = sent["inputs"].get(parts[1])
        elif parts[0] == "tep":
            got = sent["tep"][parts[1]][parts[2]]
        else:
            continue
        assert got == value or (isinstance(value, (int, float)) and abs(float(got) - value) < 1e-6), \
            (path, value, got)
    # Продаваемую площадь офисов карточка обещала пересчитать — пересчитана.
    assert float(sent["inputs"]["offices_saleable_sqm"]) > 0
    assert origin and origin["source"] == "document" and "стр. 2" in origin["text"], origin
    assert cad == NUMBER


def _ready_owned_bot_card(monkeypatch, numbers, region):
    """The launch fixture now uses a persisted, owned, confirmed native card."""
    from document_protocol_stub import compatible_document_core
    compatible_document_core(monkeypatch,core)
    _stub(monkeypatch)
    monkeypatch.setattr(core, "_telegram_token", lambda: "123:test")
    extraction=copy.deepcopy(EXTRACTION)
    text=TEXT.replace(NUMBER, ", ".join(numbers))
    if numbers:
        extraction["fields"][0].update(value=numbers, quote="КН " + ", ".join(numbers))
    else:
        extraction["fields"]=[f for f in extraction["fields"] if f["key"]!="cadastral_numbers"]
    request=core._telegram_agent_request(1)
    first=core._intake_queue_start("synthetic.pdf",extraction,{"text":text,"pages":4},
        dict(core.DEFAULT_INPUTS),copy.deepcopy(core.TEP_DEFAULT),by_parcel=True,
        parcel_region=region,actor=request.scope["plato_actor"])
    queue=core._intake_queue_load(first["id"],request=request)
    teaser_card.answer(queue,dict(core.DEFAULT_INPUTS),copy.deepcopy(core.TEP_DEFAULT),
        index=0,action="stop",spp_split=core.MKD_SPP_SPLIT,presets=core.PROJECT_CLASS_PRESETS)
    core._intake_queue_save(queue)
    return core.teaser_card_view(queue,dict(core.DEFAULT_INPUTS),copy.deepcopy(core.TEP_DEFAULT),
                                by_parcel=True,parcel_region=region)


def test_the_mini_app_counts_exactly_the_bot_card(monkeypatch) -> None:
    """Кнопка бота «Всё верно, считать» без участка: мини-приложение считает
    с умолчаний движка и строк карточки — ни больше, ни меньше."""
    chrome = chromium_or_skip()
    from playwright.sync_api import sync_playwright
    import browser as stand

    card = _ready_owned_bot_card(monkeypatch, [], "")
    monkeypatch.setattr(core, "_telegram_token", lambda: "123:test")
    url = core._telegram_intake_calc_markup(1, card)["inline_keyboard"][0][0]["web_app"]["url"]
    fragment = url.split("#", 1)[1]
    calcs: list[dict] = []
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(executable_path=str(chrome))
        page = chromium.new_page(viewport={"width": 390, "height": 844})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: calcs.append(json.loads(r.post_data or "{}"))
                if r.method == "POST" and r.url.endswith("/calculate") else None)
        with stand.serve(wrapper.app, PORT + 1) as root:
            page.goto(f"{root}/?telegram=1#{fragment}", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => /по карточке тизера готов/.test("
                "document.getElementById('telegramIntakeNote')?.innerText||'')", timeout=60_000)
            wait_for_result(page)
            origin = page.evaluate("() => (inputs._field_origin||{})['tep.apartments.gns']")
            # Keep the server alive until the page has stopped its background requests.
            chromium.close()
    assert not errors, errors
    sent = calcs[-1]
    for row in card["to_engine"]:
        if row["derived"] or row["path"].startswith("land."):
            continue
        parts = row["path"].split(".")
        got = sent["inputs"][parts[1]] if parts[0] == "inputs" else sent["tep"][parts[1]][parts[2]]
        assert got == row["value"] or abs(float(got) - float(row["value"])) < 1e-6, (row["path"], got)
    # Чего в карточке нет — умолчание движка, а не остаток прежнего проекта.
    assert sent["inputs"]["purchase_price_mln"] == core.DEFAULT_INPUTS["purchase_price_mln"]
    assert origin and "стр. 2" in origin["text"], origin


EKATERINBURG = "66:41:0000000:1"
EKB_PARCEL = {
    "found": True, "cadastral_number": EKATERINBURG, "kind": "land",
    "kind_label": "Земельный участок", "address": "Свердловская область, г. Екатеринбург",
    "area_sqm": 12000.0, "area_ha": 1.2, "category": "Земли населённых пунктов",
    "permitted_use": "Многоэтажная жилая застройка", "cadastral_value_rub": 150_000_000.0,
    "cadastral_value_mln": 150.0, "region": "Свердловская область", "center": None,
    "contour_merc": [], "source": "НСПД / ЕГРН",
}


def _mini_app_by_parcel(monkeypatch, numbers: list[str], region: str, port: int, routes, *, width=390) -> dict:
    """Кнопка бота «Всё верно, считать» с участком не из Москвы: что увидел
    человек и что ушло в расчёт."""
    chrome = chromium_or_skip()
    from playwright.sync_api import sync_playwright
    import browser as stand

    card = _ready_owned_bot_card(monkeypatch, numbers, region)
    monkeypatch.setattr(core, "_telegram_token", lambda: "123:test")
    url = core._telegram_intake_calc_markup(1, card, region)["inline_keyboard"][0][0]["web_app"]["url"]
    calcs: list[dict] = []
    with sync_playwright() as pw:
        chromium = pw.chromium.launch(executable_path=str(chrome))
        page = chromium.new_page(viewport={"width": width, "height": 844})
        errors: list[str] = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: calcs.append(json.loads(r.post_data or "{}"))
                if r.method == "POST" and r.url.endswith("/calculate") else None)
        for pattern, handler in routes:
            # Native screening is GET with a cadastral query; matching only
            # the URL suffix lets that background request escape this mock.
            matcher = (lambda url: urlsplit(url).path == "/land/screening") if pattern == "**/land/screening" else pattern
            page.route(matcher, handler)
        with stand.serve(wrapper.app, port) as root:
            page.goto(f"{root}/?telegram=1#{url.split('#', 1)[1]}", wait_until="domcontentloaded")
            page.wait_for_function(
                "() => /по карточке тизера готов|Расчёт завершён|не посчитан/.test("
                "(document.getElementById('telegramIntakeNote')?.innerText||'')"
                "+(document.getElementById('telegramDoneBanner')?.innerText||''))", timeout=90_000)
            stand.wait_for_result(page)
            assert page.is_visible("#telegramDoneBanner" if region == "moscow" else "#telegramIntakeNote"), \
                "итог расчёта человеку не виден"
            # Что видит человек: блок итога на открытой вкладке, а не текст
            # где-то в разметке.
            seen = page.evaluate(
                "() => (document.getElementById('telegramIntakeNote')?.innerText||'')"
                "+(document.getElementById('telegramDoneBanner')?.innerText||'')")
            state = page.evaluate("() => ({region: inputs.vri_region, area: Number(inputs.site_area_ha),"
                                  " fee: Number(inputs.land_rights_cost_mln||0)})")
            # Applying parcel TEP resets territory metadata. The card must
            # restore its parcel identity before calculation and saving.
            assert page.input_value("#cadastralNumbers") == ", ".join(numbers)
            assert page.evaluate("inputs._cadastral_query") == ", ".join(numbers)
            assert page.evaluate("projectCadastral()") == numbers
            saved = page.evaluate("() => JSON.parse(JSON.stringify({inputs,tep,phasing}))")
            page.evaluate("snapshot => {resetAll();applyProjectSnapshot(snapshot)}", saved)
            assert page.input_value("#cadastralNumbers") == ", ".join(numbers)
            assert page.evaluate("projectCadastral()") == numbers
            chromium.close()
    assert not errors, errors
    assert "не посчитан" not in seen, seen[:500]
    sent = calcs[-1]
    assert core._project_cadastral_numbers(sent["inputs"]) == numbers
    for row in card["to_engine"]:
        if row["derived"] or row["path"].startswith("land."):
            continue
        parts = row["path"].split(".")
        got = sent["inputs"][parts[1]] if parts[0] == "inputs" else sent["tep"][parts[1]][parts[2]]
        assert got == row["value"] or abs(float(got) - float(row["value"])) < 1e-6, (row["path"], got)
    return {"seen": seen, "state": state, "sent": sent}


@pytest.mark.parametrize('width', [390, 440, 1440, 1920])
def test_the_moscow_teaser_parcels_survive_glavapu_and_reopening(monkeypatch, width) -> None:
    numbers = [NUMBER, "77:08:0010008:1050"]
    analysis = {"requested": numbers, "recognized": numbers, "parcels": [],
                "territory": {"inside_moscow": True, "area_ha": 1.2}, "warnings": []}
    imported = {"source": {"label": "Синтетический ТЭП"}, "recognized": [], "warnings": [],
                "normalized": {"site_area_ha": 1.2}, "cadastral_analysis": analysis,
                "mappings": {"inputs": {"site_area_ha": 1.2},
                             "tep": {"apartments": {"gns": 10000, "saleable": 6500}}}}

    def fulfil(body):
        return lambda route: route.fulfill(status=200, content_type="application/json",
                                           body=json.dumps(body, ensure_ascii=False))

    _mini_app_by_parcel(monkeypatch, numbers, "moscow", PORT + 4, [
        ("**/cadastral/analyze", fulfil(analysis)),
        ("**/cadastral/tep-server", fulfil(imported)),
        ("**/telegram/result", fulfil({"ok": True})),
        ("**/land/screening", fulfil({})),
    ], width=width)


@pytest.mark.parametrize("width", [390, 1440])
def test_the_current_manual_parcels_survive_real_tep_in_edit_mode(monkeypatch, width) -> None:
    """The real apply boundary keeps this request's parcels, never the old card."""
    from playwright.sync_api import sync_playwright
    import browser as stand

    numbers = [NUMBER, "77:08:0010008:1050", "77:08:0010008:1051"]
    current = ["77:09:0010009:9001", "77:09:0010009:9002"]
    card = _ready_owned_bot_card(monkeypatch, numbers, "moscow")
    url = core._telegram_intake_calc_markup(1, card, "moscow")["inline_keyboard"][0][0]["web_app"]["url"]
    analysis = {"requested": numbers, "recognized": numbers, "parcels": [],
                "territory": {"inside_moscow": True, "area_ha": 1.2}, "warnings": []}
    imported = {"source": {"label": "Synthetic parcel TEP", "cadastral_numbers": numbers},
                "recognized": [], "warnings": [], "normalized": {"site_area_ha": 1.2},
                "mappings": {"inputs": {"site_area_ha": 1.2},
                             "tep": {"apartments": {"gns": 10000, "saleable": 6500}}}}
    errors, calcs = [], []

    def fulfil(body):
        return lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def identity(page):
        return page.evaluate("() => ({query:inputs._cadastral_query||'',origin:inputs._cadastral_origin||null,"
                             "field:document.getElementById('cadastralNumbers').value,cad:projectCadastral()})")

    def fill_query(page, value):
        # На корне с IA участок находится в «Проекте», а inputs — уже
        # «Экономика». Открываем настоящий видимый раздел перед вводом,
        # как пользователь; force-fill скрыл бы ошибку маршрута стенда.
        if page.locator('.ia-nav').count():
            page.locator('.ia-nav').get_by_role('button', name='Проект', exact=True).click()
        else:
            page.locator('[data-tab="inputs"]').click()
        page.locator('#cadastralNumbers').fill(value)

    def apply(page, incoming):
        page.evaluate("async incoming=>{glavapuImport=incoming;await applyGlavapu()}", incoming)
        stand.wait_for_result(page)

    def assert_empty(page):
        state = identity(page)
        assert {key: state[key] for key in ("query", "field", "cad")} == {"query": "", "field": "", "cad": []}
        assert state["origin"] is None or state["origin"]["source"] == "manual"
        assert core._project_cadastral_numbers(calcs[-1]["inputs"]) == []

    with sync_playwright() as pw:
        chromium = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        page = chromium.new_page(viewport={"width": width, "height": 844})
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("request", lambda r: calcs.append(json.loads(r.post_data or "{}"))
                if r.method == "POST" and urlsplit(r.url).path == "/calculate" else None)
        for pattern, body in [("**/cadastral/analyze", analysis), ("**/cadastral/tep-server", imported),
                              ("**/telegram/result", {"ok": True})]:
            page.route(pattern, fulfil(body))
        page.route(lambda url: urlsplit(url).path == "/land/screening", fulfil({}))
        old_lookup = {"query": ", ".join(numbers), "found_count": len(numbers), "warnings": [],
                      "results": [dict(EKB_PARCEL, cadastral_number=number, region="Москва",
                                       address="Synthetic old parcel") for number in numbers]}
        page.route("**/land/lookup", lambda route: fulfil(old_lookup if
                   json.loads(route.request.post_data or "{}").get("query") == old_lookup["query"]
                   else {"results": [], "found_count": 0, "warnings": []})(route))
        with stand.serve(wrapper.app, PORT + 5) as root:
            launch = f"{root}/?telegram=1#{url.split('#', 1)[1]}"
            page.goto(launch, wait_until="domcontentloaded")
            page.wait_for_function("document.getElementById('telegramDoneBanner')!==null", timeout=90_000)
            stand.wait_for_result(page)
            page.wait_for_function("!!inputs._land_lookup", timeout=30_000)
            assert identity(page)["cad"] == numbers
            assert identity(page)["origin"]["source"] == "document"
            initial = page.evaluate("() => JSON.parse(JSON.stringify({inputs,tep,phasing}))")
            page.evaluate("snapshot=>{resetAll();applyProjectSnapshot(snapshot)}", initial)
            page.evaluate("document.getElementById('telegramDoneBanner').remove()")
            fill_query(page, ", ".join(current))
            page.evaluate("applyTelegramCalcOverrides();persistLocalSilently()")
            assert identity(page)["query"] == ", ".join(current)
            # The query change forces reinitialization; a hash change alone does not.
            page.goto(launch.replace("/?telegram=1#", "/?telegram=1&parcel_edit=1#") + "&mode=edit",
                      wait_until="domcontentloaded")
            stand.wait_for_result(page)
            page.wait_for_function("document.getElementById('telegramEditSubmit')!==null", timeout=30_000)
            expected = identity(page)
            assert expected["cad"] == current and expected["origin"]["source"] == "manual", expected
            assert expected["field"] == expected["query"] == ", ".join(current)
            assert page.evaluate("inputs._land_lookup||null") is None
            assert page.evaluate("!!applyTelegramCalcOverrides.restoreParcel") is False
            incoming = copy.deepcopy(imported)
            incoming["source"]["label"] = "Synthetic current parcel TEP"
            incoming["normalized"] = {"site_area_ha": 2.3, "cadastral_quarter": "77:09:0010009"}
            incoming["mappings"]["inputs"]["site_area_ha"] = 2.3
            incoming["source"]["cadastral_numbers"] = list(reversed(current))
            page.route("**/cadastral/analyze", fulfil(dict(analysis, requested=current, recognized=current)))
            page.route("**/cadastral/tep-server", fulfil(incoming))
            obtained = page.evaluate("async()=>{const incoming=await obtainCadastralTep();"
                                     "await applyGlavapu();return incoming.source.cadastral_numbers}")
            assert obtained == list(reversed(current))
            stand.wait_for_result(page)
            assert identity(page) == expected
            assert page.evaluate("inputs._land_lookup||null") is None
            assert core._project_cadastral_numbers(calcs[-1]["inputs"]) == current
            assert page.evaluate("Number(inputs.site_area_ha)") == 2.3
            assert page.evaluate("inputs._glavapu_import.source.label") == "Synthetic current parcel TEP"
            saved = page.evaluate("() => JSON.parse(JSON.stringify({inputs,tep,phasing}))")
            page.evaluate("snapshot=>{resetAll();applyProjectSnapshot(snapshot)}", saved)
            assert identity(page) == expected

            # Quarter and area alone cannot make an explicitly different parcel the same site.
            different = copy.deepcopy(incoming)
            different["source"]["cadastral_numbers"] = numbers
            apply(page, different)
            assert_empty(page)
            fill_query(page, ", ".join(current))
            apply(page, incoming)
            # Clearing the field, unrelated files, and project reset cannot revive a parcel.
            fill_query(page, "")
            apply(page, incoming)
            assert_empty(page)
            fill_query(page, ", ".join(current))
            unrelated = copy.deepcopy(imported)
            unrelated["source"].pop("cadastral_numbers")
            apply(page, unrelated)
            assert_empty(page)
            fill_query(page, ", ".join(current))
            page.evaluate("resetAll()")
            apply(page, incoming)
            assert_empty(page)
            chromium.close()
    assert not errors, errors


def test_the_mini_app_counts_another_region_with_the_card(monkeypatch) -> None:
    """Другой регион: госреестр, плата за смену ВРИ — ноль, остальное — наши
    умолчания, и поверх — строки карточки; человеку сказано, что норм региона
    у нас нет."""
    def fulfil(body):
        return lambda route: route.fulfill(status=200, content_type="application/json",
                                           body=json.dumps(body, ensure_ascii=False))
    got = _mini_app_by_parcel(monkeypatch, [EKATERINBURG], "other", PORT + 2, [
        ("**/land/lookup", fulfil({"query": EKATERINBURG, "results": [EKB_PARCEL],
                                   "found_count": 1, "warnings": []})),
        ("**/land/screening", fulfil({})),
    ])
    assert got["state"]["region"] == "other" and got["state"]["area"] == 1.2, got["state"]
    assert got["state"]["fee"] == 0
    assert "Норм этого региона у нас нет" in got["seen"]


@pytest.mark.usefixtures("mo_december_2026")
def test_the_mini_app_counts_the_moscow_region_with_the_card(monkeypatch) -> None:
    """Московская область: нормы области, как «Получить ТЭП» на сайте, и
    поверх — строки карточки. Сведений ЕГРН в песочнице нет — расчёт области
    идёт по площади участка вместо номера (настоящий `/mo/calculate`)."""
    def by_area(route):
        body = json.loads(route.request.post_data or "{}")
        body.update(query="", site_area_ha=6.6667)
        route.continue_(post_data=json.dumps(body))
    got = _mini_app_by_parcel(monkeypatch, ["50:20:0010101:1"], "mo", PORT + 3,
                              [("**/mo/calculate", by_area)])
    assert got["state"]["region"] == "mo", got["state"]
    assert abs(got["state"]["area"] - 6.6667) < 1e-3, got["state"]
    assert "нормам Московской области" in got["seen"]
