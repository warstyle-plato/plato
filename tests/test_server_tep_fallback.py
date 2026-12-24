"""Серверный ТЭП по формулам ГлавАПУ — когда браузерная автоматизация недоступна.

Сайт собирал ТЭП, гоняя настоящий калькулятор в скрытом iframe, а Telegram
WebView этого не тянет: мини-приложение падало по таймауту «Калькулятор
ГлавАПУ не ответил вовремя». Формулы калькулятора сняты с его кода и сходятся
с контрольными выгрузками до единицы, поэтому сервер считает их сам:
в Telegram — сразу, на сайте — фолбэком после падения автоматизации.

Запуск: python3 -m pytest tests -q
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main as wrapper  # noqa: E402

core = wrapper.core


@pytest.fixture(autouse=True)
def _own_data_dir(monkeypatch, tmp_path):
    """Итог сверки формул пишется на диск по участку. Без своего каталога
    тест «методика поменялась» оставлял запись в настоящем `data/`, и
    следующий прогон видел под ТЭП того же участка чужое расхождение."""
    monkeypatch.setenv("DEVELOPAID_DATA_DIR", str(tmp_path))


def test_the_server_endpoint_returns_a_full_glavapu_import(monkeypatch):
    monkeypatch.setattr(core, "analyze_cadastral_territory", lambda req: {
        "territory": {"area_ha": 0.651, "district": "Савеловский",
                      "cadastral_quarter": "77:09:0004014"},
        "coefficients": {"rail": 0.75, "business_outside_ttc": 0.5,
                         "rent": 0.1281, "base_cost_zh_high": 229036.29},
    })
    result = core.cadastral_tep_server(core.CadastralAnalysisRequest(
        cadastral_numbers="77:09:0004014:13"))

    assert "серверными формулами" in result["warnings"][0]
    assert "серверный расчёт" in result["source"]["format"]
    normalized = result["normalized"]
    assert normalized["site_area_ha"] == pytest.approx(0.651)
    assert normalized["apartment_area_sqm"] == pytest.approx(13921.6, rel=0.001)
    mapped = result["mappings"]["inputs"]
    assert mapped["land_rights_cost_mln"] == pytest.approx(1321.949, abs=0.001)
    # Ставки компенсации — последние (калькулятор 25.10.2026 по этому участку:
    # 192,536 + 316,795 + 100,069 = 609,400); УПКС в заглушке нет, и откат
    # берёт УПКС квартала прежних ставок — это тот же квартал 77:09:0004014.
    assert mapped["social_compensation_mln"] == pytest.approx(609.40, abs=0.01)
    assert result["mappings"]["tep"]["apartments"]["saleable"] == \
        pytest.approx(13921.6, rel=0.001)
    assert normalized["parking_permanent"] == pytest.approx(161)


def test_the_page_goes_server_side_in_telegram_and_on_failure():
    """Мини-приложение идёт серверным путём сразу, сайт — после падения
    автоматизации; голая ошибка показывается только когда нет и территории."""
    flow = re.search(r"async function obtainCadastralTep\(.*?\n\}", core.PAGE, re.S)
    assert flow, "obtainCadastralTep не найдена на странице"
    body = flow.group(0)
    telegram_branch = body.find("isTelegramWebApp()")
    automation = body.find("frame.src='/calc/")
    assert 0 < telegram_branch < automation, \
        "Telegram обязан уходить в серверный расчёт до запуска iframe"
    # Признак телеграма — параметры, которыми бот открыл окно. Проверка по
    # initData была всегда ложной: SDK Telegram на странице не подключён.
    assert "initData" not in body
    assert "await obtainServerTep(cadastralAnalysis,status,runId,owner)" in body, \
        "падение автоматизации должно докатываться серверными формулами"
    assert "function obtainServerTep" in core.PAGE
    assert "/cadastral/tep-server" in core.PAGE


# --- дрейф-контроль ----------------------------------------------------------
# «Если расчёты ГлавАПУ поменяются, бот будет давать заведомо ложную
# информацию, а сайт верную?» — нет: каждый успешный сбор штатного
# калькулятора на сайте сверяется с серверными формулами, и расхождение
# кричит в предупреждениях импорта, в /status и в ответах серверного пути.

def _await_drift(timeout: float = 60.0) -> None:
    """Сверка ушла в фон: она стоит целого серверного расчёта, и держать в ней
    человека, который ждёт свой ТЭП, незачем. Тест дожидается её явно.

    Ждать «running стало False» нельзя: поток запускается ПОСЛЕ ответа, и до
    его старта признак тоже False — «ещё не начиналась» неотличимо от
    «закончилась». На быстрой машине ожидание успевало проскочить, на раннере
    сборка из main падала на пустом флаге дрейфа.

    Признак завершения — `checked_at`: его обнуляет `_rearm_drift` перед
    вызовом, а сама сверка ставит в `finally`, то есть при любом её исходе.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        state = core._GLAVAPU_FORMULA_DRIFT
        if not state.get("running") and float(state.get("checked_at") or 0.0) > 0.0:
            return
        time.sleep(0.05)
    raise AssertionError("фоновая сверка формул не завершилась")


def _rearm_drift() -> None:
    """Сверка идёт не чаще раза в час — в тесте интервал сбрасывается."""
    core._GLAVAPU_FORMULA_DRIFT.update(checked_at=0.0, running=False)


def _mock_analysis(monkeypatch):
    monkeypatch.setattr(core, "analyze_cadastral_territory", lambda req: {
        "territory": {"area_ha": 0.651, "district": "Савеловский",
                      "cadastral_quarter": "77:09:0004014"},
        "coefficients": {"rail": 0.75, "business_outside_ttc": 0.5,
                         "rent": 0.1281, "base_cost_zh_high": 229036.29},
    })


def _calculator_rows(monkeypatch) -> list[dict]:
    """Таблица «штатного калькулятора» — из собственного серверного файла:
    идеальный случай без дрейфа."""
    _mock_analysis(monkeypatch)
    quick = core.vri_tep_quick("msk", "77:09:0004014:13")
    rows = [list(r) + [""] * (4 - len(r)) for r in
            core._xlsx_read_tables(quick["file"])["ТЭП"]]
    return [{"code": str(r[0] or ""), "name": str(r[1] or ""),
             "unit": str(r[2] or ""), "value": str(r[3] or "")}
            for r in rows[1:] if str(r[1] or "").strip()]


def test_a_matching_calculator_clears_the_drift_flag(monkeypatch):
    _mock_analysis(monkeypatch)
    rows = _calculator_rows(monkeypatch)
    core._GLAVAPU_FORMULA_DRIFT.update(items=["старый дрейф"], found_at="x")
    _rearm_drift()
    core.import_cadastral_tep(core.CadastralTepRequest(
        rows=rows, cadastral_analysis={"recognized": ["77:09:0004014:13"]}))
    _await_drift()
    assert core._GLAVAPU_FORMULA_DRIFT["items"] == [], \
        "совпавший сбор обязан снимать флаг дрейфа"
    _mock_analysis(monkeypatch)
    _rearm_drift()
    again = core.import_cadastral_tep(core.CadastralTepRequest(
        rows=rows, cadastral_analysis={"recognized": ["77:09:0004014:13"]}))
    assert not any("разошлись" in w for w in again["warnings"])
    # Второй импорт тоже поднял фоновую сверку. Не дождаться её — значит
    # оставить чужой поток соседнему тесту: он добежит уже во время его работы
    # и СБРОСИТ флаг дрейфа, который тот только что взвёл. Так и выходило одно
    # падение из восьми, и каждый раз в другом месте.
    _await_drift()


def test_a_changed_methodology_screams_everywhere(monkeypatch):
    _mock_analysis(monkeypatch)
    rows = _calculator_rows(monkeypatch)
    for row in rows:
        if row["code"] == "44":
            row["value"] = "2 000,000"  # ГлавАПУ «поменял» методику платы
    core._GLAVAPU_FORMULA_DRIFT.update(items=[], found_at="", numbers=[])
    _rearm_drift()
    core.import_cadastral_tep(core.CadastralTepRequest(
        rows=rows, cadastral_analysis={"recognized": ["77:09:0004014:13"]}))
    _await_drift()
    assert core._GLAVAPU_FORMULA_DRIFT["items"], "флаг дрейфа не взведён"

    # Предупреждение доносится со следующего расчёта — сверка стоит целого
    # серверного расчёта, и держать в ней человека незачем.
    _mock_analysis(monkeypatch)
    _rearm_drift()
    result = core.import_cadastral_tep(core.CadastralTepRequest(
        rows=rows, cadastral_analysis={"recognized": ["77:09:0004014:13"]}))
    assert any("разошлись" in w for w in result["warnings"]), \
        "расхождение обязано попасть в предупреждения импорта"
    # Тот же долг: не оставлять фоновую сверку следующему тесту.
    _await_drift()
    assert "Дрейф формул ГлавАПУ" in core._TELEGRAM_RUNTIME.get("last_error", "")

    # Серверный путь и карточка бота предупреждают, пока дрейф не снят.
    server = core.cadastral_tep_server(core.CadastralAnalysisRequest(
        cadastral_numbers="77:09:0004014:13"))
    assert "разошлись" in server["warnings"][0]
    card = core.vri_tep_quick("msk", "77:09:0004014:13")["card"]
    assert "разошлись со штатным калькулятором" in card

    core._GLAVAPU_FORMULA_DRIFT.update(items=[], found_at="", numbers=[])


# --- гонка телеграм-потока ---------------------------------------------------
# Mini App показывал «Калькулятор ГлавАПУ не ответил вовремя», а затем всё
# равно «Готов. Отправляю в чат…»: телеграм-ветка проверяла глобальный
# glavapuImport, который renderStoredGlavapu поднимал из сохранённого проекта,
# и слала старый ТЭП как свежий.

def test_the_telegram_flow_only_uses_this_runs_result():
    launch = re.search(r"if\(telegramCad\)\{.*?\n \}", core.PAGE, re.S)
    assert launch, "телеграм-ветка запуска не найдена"
    body = launch.group(0)
    assert "const payload=await obtainCadastralTep()" in body, \
        "в чат обязан уходить результат именно этого запуска, не глобальное состояние"
    assert "site_area_ha" in body, "перед отправкой проверяются обязательные поля"
    assert "finishTelegramSession('ТЭП не получен" in body, \
        "после ошибки сценарий обязан остановиться с честным сообщением"


def test_every_run_is_tokenized_and_double_clicks_are_ignored():
    assert "let tepRunSequence=0" in core.PAGE
    assert "tepRunOwner(++tepRunSequence)" in core.PAGE
    flow = re.search(r"async function obtainCadastralTep\(.*?\n\}", core.PAGE, re.S).group(0)
    assert "if(button.disabled)return null" in flow, "повторный клик не должен запускать второй запрос"
    assert flow.count("!tepRunCurrent(owner)") >= 2, \
        "ответы устаревших запусков обязаны отбрасываться"
    assert "finally" in flow


def test_the_mini_app_url_busts_the_webview_cache(monkeypatch):
    monkeypatch.setattr(core, "_telegram_session", lambda *a, **kw: "sess")
    url = core._telegram_web_app_url(42, [])
    assert f"v={core.VERSION}" in url, \
        "URL мини-приложения обязан включать версию для сброса кэша WebView"


def test_the_two_tep_sources_are_labelled_apart():
    """Штатный калькулятор и серверные формулы помечались одинаково —
    «ГлавАПУ», — и два отчёта с разными числами выглядели одинаково
    достоверно: отличить их можно было только по имени файла выгрузки.
    На двух компьютерах это дало соцплатёж 185,1 и 220,3 млн ₽ без
    единого признака, какой расчёт откуда."""
    page = core.PAGE
    assert "function tepSourceLabel(" in page
    assert "ГлавАПУ: расчёт по его формулам на сервере DevelopAid" in page
    assert "ГлавАПУ: калькулятор на сайте" in page
    # Старая безусловная метка не должна вернуться ни в одну из точек сборки.
    assert "source_label:manual?'Ручной шаблон DevelopAid':'ГлавАПУ'" not in page


def test_the_fallback_answer_says_it_is_a_fallback():
    """Утром здесь проверялась дата зашитых ставок компенсации. Ставок больше
    нет — компенсация считается формулой с УПКС квартала, а расчёт по нашим
    формулам стал запасным путём при недоступном калькуляторе. Предупреждение
    обязано говорить именно это: приоритет у штатного калькулятора."""
    import inspect
    source = inspect.getsource(core.cadastral_tep_server)
    assert "серверными формулами" in source
    assert "приоритет" in source
    # След последнего сбоя запуска калькулятора едет в то же предупреждение.
    assert "_GLAVAPU_HEADLESS" in source
