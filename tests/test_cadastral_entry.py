"""Тесты единого ввода кадастрового номера.

Поле одно на всю страну: методику выбирает маршрутизатор, а не пользователь.
Кадастр 50:* может быть Новой Москвой, поэтому префикс ничего не решает —
сначала ГлавАПУ. Справочники УПКС и Кср зашиты в поставку.
Запуск: python3 -m pytest tests -q
"""

from __future__ import annotations

import sys
import re
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import main as _wrapper  # noqa: E402

main = _wrapper.core


def test_page_has_one_cadastral_input():
    """Один вход на всю страну: отдельных полей для Москвы и области нет."""
    page = main.PAGE
    assert page.count('id="cadastralNumbers"') == 1
    assert 'id="moQuery"' not in page
    assert 'id="landQuery"' not in page
    assert 'id="moCalcButton"' not in page
    assert 'id="landLookupButton"' not in page
    assert 'onclick="obtainTep()"' in page


def test_router_tries_glavapu_before_the_region():
    page = main.PAGE
    assert "async function obtainTep()" in page
    # Префикс 50: сам по себе не выбирает область — сначала ГлавАПУ.
    assert "const insideMoscow=!!((analysis||{}).territory||{}).inside_moscow;" in page
    assert "if(insideMoscow)return obtainCadastralTep(analysis,owner);" in page
    assert "if(regionOnly&&(analysis||territoryRefused))return calculateMo(raw);" in page


@pytest.mark.usefixtures("mo_december_2026")
def test_ksr_reference_is_built_in_and_not_uploaded():
    """Справочник Кср зашит в поставку, грузить его пользователю не нужно."""
    page = main.PAGE
    assert 'id="moPriceFile"' not in page
    assert 'id="moPricePeriod"' not in page
    assert "uploadMoPrices" not in page
    reference = main.mo_reference()["market_price"]
    assert reference["count"] == 56
    assert reference["region_average"] > 0
    assert "114-Р" in reference["document"]


def test_region_parameters_are_reference_values_and_editable():
    page = main.PAGE
    assert 'id="moParamsBox"' in page
    assert "справочно" in page
    for field in ("moDensity", "moDistrict", "moPrice", "moKd", "moFlat", "moArea"):
        assert f'id="{field}"' in page
    # Ответ сервера возвращается в поля, чтобы было видно подставленное.
    assert "function syncMoParams(data)" in page


@pytest.mark.usefixtures("mo_december_2026")
def test_ksr_comes_from_the_reference_without_being_passed_in():
    result = main.mo_calculate(main.MoCalculateRequest(site_area_ha=6.6667, district="Мытищи"))
    assert result["vri"]["market_price_rub_per_sqm"] == pytest.approx(238052.0)
    assert result["territory"]["district"] == "Городской округ Мытищи"


@pytest.mark.usefixtures("mo_december_2026")
def test_explicit_price_still_wins_over_the_reference():
    result = main.mo_calculate(main.MoCalculateRequest(
        site_area_ha=6.6667, district="Мытищи", market_price_rub_per_sqm=300000
    ))
    assert result["vri"]["market_price_rub_per_sqm"] == pytest.approx(300000.0)


# --- Кср определяется округом, а не вводится руками -------------------------

def test_reference_carries_ksr_for_every_decree_district():
    """Интерфейс должен показать Кср сразу при выборе округа, без расчёта."""
    districts = main.mo_reference("2026-12-31")["districts"]
    assert len(districts) == 60
    assert sum(bool(item["market_price_rub_per_sqm"]) for item in districts) == 56
    by_name = {item["name"]: item for item in districts}
    assert by_name["Городской округ Мытищи"]["market_price_rub_per_sqm"] == pytest.approx(238052.0)
    assert by_name["Богородский городской округ"]["market_price_rub_per_sqm"] == pytest.approx(131783.0)
    assert by_name["Городской округ Серебряные Пруды"]["market_price_rub_per_sqm"] == pytest.approx(77041.0)


@pytest.mark.parametrize("day,average", [("2026-12-31", 198907), ("2027-01-01", 205147)])
def test_district_without_a_decree_row_never_inherits_a_regional_price(day, average):
    ref = main.mo_reference(day)
    assert ref["market_price"]["region_average"] == average
    missing = {item["name"] for item in ref["districts"] if item["market_price_basis"] != "округ"}
    assert missing == {"Городской округ " + name for name in
                       ("Дзержинский", "Протвино", "Пущино", "Электрогорск")}
    for item in ref["districts"]:
        if item["name"] in missing:
            assert item["market_price_rub_per_sqm"] is None
        else:
            assert item["market_price_rub_per_sqm"] > 0


def test_ksr_field_is_read_only_with_an_explicit_override():
    page = main.PAGE
    assert 'id="moPrice" value="" step="1000" readonly' in page
    assert 'id="moPriceManual"' in page
    assert "function syncMoPrice()" in page
    assert "function toggleMoPrice()" in page
    # В расчёт цена уходит только когда её задали руками.
    assert "(document.getElementById('moPriceManual')||{}).checked" in page


# --- коэффициент доходности Кд ---------------------------------------------

def test_kd_comes_from_table_3_of_decree_1745():
    """Три группы округов: 10, 5 и 1 процент."""
    assert main._mo_vri_kd_for("Городской округ Мытищи")[0] == pytest.approx(0.10)
    assert main._mo_vri_kd_for("Городской округ Восход (ЗАТО)")[0] == pytest.approx(0.05)
    assert main._mo_vri_kd_for("Богородский городской округ")[0] == pytest.approx(0.01)
    assert main._mo_vri_kd_table()["values"].__len__() == 56


@pytest.mark.usefixtures("mo_december_2026")
def test_kd_reference_is_exposed_per_district():
    districts = {item["name"]: item for item in main.mo_reference()["districts"]}
    assert districts["Городской округ Химки"]["vri_kd"] == pytest.approx(0.10)
    assert districts["Городской округ Истра"]["vri_kd"] == pytest.approx(0.05)
    assert districts["Городской округ Шатура"]["vri_kd"] == pytest.approx(0.01)
    assert "1745" in main.mo_reference()["vri_kd"]["document"]


@pytest.mark.usefixtures("mo_december_2026")
def test_district_missing_from_table_3_is_not_guessed():
    """Подставлять чужую группу нельзя: Кд умножает плату на миллиарды.

    Запас 0,1 убран (решение владельца 16.10.2026): без Кд плата не считается,
    а причина названа — округ, таблица 3 к 1745-ПП и просьба вписать руками.
    """
    kd, _document, basis = main._mo_vri_kd_for("Городской округ Пущино")
    assert kd is None
    assert basis == "округа нет в таблице 3"
    result = main.mo_calculate(main.MoCalculateRequest(site_area_ha=6.6667, district="Пущино"))
    assert any("1745" in text and "Кд не установлен" in text for text in result["warnings"])
    assert result["vri"]["kd_basis"] == "округа нет в таблице 3"
    assert result["vri"]["kd"] is None
    assert result["vri"]["payment_used_mln"] is None


@pytest.mark.usefixtures("mo_december_2026")
def test_kd_changes_the_payment():
    mytishchi = main.mo_calculate(main.MoCalculateRequest(site_area_ha=6.6667, district="Мытищи"))
    voskhod = main.mo_calculate(main.MoCalculateRequest(site_area_ha=6.6667, district="Восход"))
    assert mytishchi["vri"]["kd"] == pytest.approx(0.10)
    assert voskhod["vri"]["kd"] == pytest.approx(0.05)


@pytest.mark.usefixtures("mo_december_2026")
def test_explicit_kd_wins_over_the_table():
    result = main.mo_calculate(main.MoCalculateRequest(
        site_area_ha=6.6667, district="Мытищи", vri_kd=0.03
    ))
    assert result["vri"]["kd"] == pytest.approx(0.03)
    assert result["vri"]["kd_basis"] == "задан вручную"


def test_kd_field_is_read_only_with_an_explicit_override():
    page = main.PAGE
    assert 'id="moKd" value="" step="0.01" readonly' in page
    assert 'id="moKdManual"' in page
    assert "function syncMoKd()" in page
    assert "(document.getElementById('moKdManual')||{}).checked" in page


# --- параметры пересчитывают результат --------------------------------------

def test_parameters_trigger_a_recalculation():
    """Правка плотности или коэффициента должна пересчитывать готовый расчёт,
    а компенсация в панели ВРИ остаётся черновиком до «Применить»."""
    import json
    from tests import page_blocks

    page = main.PAGE
    shown, taken = page_blocks.run("""
const ids=['moDensity','moArea','moFlat','moPrice','moKd','moCompensation'];
const nodes=Object.fromEntries(ids.map(id=>[id,{value:'1',listeners:{},
 addEventListener(type,fn){(this.listeners[type]??=[]).push(fn)}}]));
const document={getElementById(id){return nodes[id]||null}};
let recalculated=0;
function recalcMo(){recalculated++}
function setSiteDensity(){} function setSiteArea(){}
""", """
bindMoParams();bindMoParams();
for(const node of Object.values(nodes))for(const fn of node.listeners.change||[])fn();
console.log(JSON.stringify({recalculated,compensationListeners:nodes.moCompensation.listeners}));
""")
    result = json.loads(shown)
    assert "bindMoParams" in taken
    assert result == {"recalculated": 5, "compensationListeners": {}}
    # Смена округа тоже.
    assert "select.onchange=()=>{syncMoPrice();syncMoKd();recalcMo()};" in page


def test_recalculation_reuses_the_stored_query():
    """Повторно спрашивать ЕГРН и маршрутизировать территорию не нужно."""
    page = main.PAGE
    assert "moLastQuery=query;" in page
    assert "calculateMo(moLastQuery)" in page


def test_parameter_block_says_that_edits_recalculate():
    assert "Правка любого параметра сразу пересчитывает ТЭП участка." in main.PAGE
    # Говорит это сама разметка: подмены слоем /ia больше нет.
    overlay = (Path(__file__).resolve().parents[1] / "ia_preview/assets/overlay.js").read_text(encoding="utf-8")
    assert "#moParamsBox p b" not in overlay


# --- сколько участков берётся в расчёт --------------------------------------

NUMBERS_22 = [
    "50:12:0100131:%d" % n for n in (
        497, 492, 227, 146, 254, 255, 29, 49, 56, 60, 67,
        68, 54, 65, 59, 14, 58, 55, 258, 259, 46, 495,
    )
]


@pytest.fixture
def fake_nspd(monkeypatch):
    """Каждый номер отвечает участком в 10 181,8 м² — вместе ровно 22,4 га."""
    monkeypatch.setattr(
        main, "_nspd_search_features",
        lambda number: [{"properties": {"cad_num": number, "land_record_area": 10181.8}}],
    )


def test_all_twenty_two_parcels_are_taken(fake_nspd):
    parcels, warnings = main._mo_parcels_from_query("\n".join(NUMBERS_22), 30)
    assert len(parcels) == 22
    assert sum(item["area_sqm"] for item in parcels) / 10000 == pytest.approx(22.4, abs=0.001)
    assert not any("первые" in text for text in warnings)


def test_truncation_is_never_silent(fake_nspd):
    """Обрезка занижает площадь и всё, что от неё считается."""
    parcels, warnings = main._mo_parcels_from_query("\n".join(NUMBERS_22), 10)
    assert len(parcels) == 10
    message = next(text for text in warnings if "первые" in text)
    assert "22" in message and "10" in message
    assert "занижены" in message


def test_default_limit_matches_what_the_page_promises():
    # Страница обещает до 30 участков за запрос.
    assert main._LAND_LOOKUP_MAX_RESULTS == 30
    assert main.MoCalculateRequest().limit == 30
    assert "limit:30" in main.PAGE


def test_numbers_are_looked_up_in_parallel_without_losing_order(fake_nspd, monkeypatch):
    parallel = main._land_lookup_by_numbers(NUMBERS_22)
    monkeypatch.setattr(main, "_LAND_LOOKUP_WORKERS", 1)
    sequential = main._land_lookup_by_numbers(NUMBERS_22)
    assert [item["cadastral_number"] for item in parallel] == NUMBERS_22
    assert [item["cadastral_number"] for item in parallel] == \
           [item["cadastral_number"] for item in sequential]


def test_status_line_shows_how_many_parcels_were_taken():
    """Сколько участков реально ушло в расчёт — видно в строке статуса,
    а не только в предупреждениях."""
    page = main.PAGE
    assert "участков в расчёте: " in page
    assert "const parcels=((data.vri||{}).parcels||[]).length;" in page


def test_mo_parameter_edit_reaches_the_model():
    """Правка плотности или Кд должна доезжать до модели, а не только до блока.

    Блок «Параметры расчёта по Московской области» пересчитывался сам по себе,
    а модель оставалась на прежних числах: пользователь менял параметр, видел
    новый результат в блоке и отправлял в Telegram старый расчёт.
    """
    page = main.PAGE
    assert "if(inputs._mo_calc)await applyMo({silent:true})" in page
    # Автоматическое применение не должно сбрасывать настроенную очерёдность.
    assert "if(!silent)phasing=makeDefaultPhasing(1)" in page


def test_telegram_resend_button_is_not_limited_to_edit_mode():
    """Результат уходит в Telegram один раз — без кнопки правка туда не попадёт."""
    page = main.PAGE
    assert "function showTelegramResendButton()" in page
    # Кнопка появляется сразу после первой удачной отправки, в любом режиме.
    import page_blocks
    send = page_blocks.function('sendTelegramResult', page)
    assert send.index('showTelegramResendButton();') > send.index('telegramResultSent=true;')


@pytest.mark.parametrize('signed,matches,manual_count', [(False, False, 1), (False, True, 0), (True, False, 0)])
def test_edit_mode_opens_the_project_from_the_card(signed, matches, manual_count):
    """«Изменить» должно открывать тот расчёт, по которому нажали кнопку.

    Расчёт по Подмосковью и по адресу делает бот на сервере — браузер его
    никогда не видел. Режим правки брал только сохранённое локально состояние
    и показывал чужой прошлый проект вместо посчитанных участков.
    """
    import json
    from page_blocks import run

    # Execute the actual launch branch: ordinary links restore the card's
    # project, while a matching signed document keeps the user's current edits.
    prelude = """
const assert=require('assert');const window={};
let telegramSession='synthetic',telegramMode='edit',telegramCalcOverrides={};
let telegramOverridesReviewRequired=true,manuals=[],overlays=0,calcs=0;
const signed=SIGNED,matches=MATCHES;
const record={signature:'same-signed-document',intake_id:'same-intake'};
const inputs={purchase_price_mln:19,...(signed?{_intake_qualification:record}:{})};
const loadTelegramSessionData=async()=>({overrides_review_required:false,
 calc_overrides:signed?{_intake_qualification:record,purchase_price_mln:7}:{},manual_tep:{project:'server-card'}});
const telegramOverridesReviewNotice=()=>{throw Error('current project unexpectedly refused')};
const telegramStateMatches=()=>matches;
const applyTelegramManualTep=async(manual,options)=>{manuals.push({manual,options})};
const applyTelegramCalcOverrides=()=>{overlays++};
const renderInputs=()=>{},renderTep=()=>{},renderPhasing=()=>{};
const syncProjectClassSelector=()=>{},syncProjectKindSelector=()=>{},openTab=()=>{};
const telegramProgress=()=>{},calculate=async()=>{calcs++},setupTelegramEditSubmit=()=>{};
""".replace('SIGNED', json.dumps(signed)).replace('MATCHES', json.dumps(matches))
    tail = """
(async()=>{await runTelegramLaunch();
assert.equal(manuals.length,MANUAL_COUNT);
if(manuals.length)assert.deepEqual(manuals[0],{manual:{project:'server-card'},options:{silent:true}});
assert.equal(overlays,signed?0:1);assert.equal(calcs,1);
assert.equal(inputs.purchase_price_mln,19);
if(signed)assert.strictEqual(inputs._intake_qualification,record);
assert.equal(telegramOverridesReviewRequired,false);
})().catch(e=>{console.error(e);process.exit(1)});
""".replace('MANUAL_COUNT', str(manual_count))
    run(prelude, tail, page=main.PAGE)
    import page_blocks
    manual = page_blocks.function('applyTelegramManualTep', main.PAGE)
    assert re.search(r'if\s*\(!silent\)\s*await\s+sendTelegramResult\(', manual)


def test_incoming_project_clears_the_previous_territory():
    """Территория прошлого проекта не должна пережить загрузку нового.

    Она хранится в браузере отдельно от ТЭП: приходил расчёт по 22 участкам
    Подмосковья, а блок «Участок» продолжал показывать один московский номер
    из прошлого раза вместе с его площадью и округом. Теперь это делает одно
    правило на все точки входа, а не чистка в каждой по отдельности.
    """
    page = main.PAGE
    body = page[page.index("async function applyTelegramManualTep(manual,options)"):]
    body = body[:body.index("\nlet telegramEditSubmitting")]
    assert "resetTerritoryData();" in body
    # И показываем участки пришедшего проекта, а не пустое поле.
    assert "((manual.source||{}).cadastral_numbers)" in body
    assert "Участков в расчёте: " in body


def test_only_one_tep_source_survives_at_a_time():
    """Метки источника ТЭП взаимоисключающие.

    _manual_tep_import ставился и никогда не удалялся: после расчёта по
    Подмосковью московский участок по ГлавАПУ приходил в чат подписанным
    «Ручной шаблон DevelopAid», а PDF-отчёт — именем округа из прошлого расчёта.
    """
    page = main.PAGE
    markers = page[page.index("const TERRITORY_MARKERS"):]
    markers = markers[:markers.index("\n")]
    for name in ("_glavapu_import", "_manual_tep_import", "_mo_calc", "_cadastral_analysis"):
        assert name in markers, name
    reset = page[page.index("function resetTerritoryData(options)"):]
    reset = reset[:reset.index("async function applyGlavapu()")]
    assert "TERRITORY_MARKERS.forEach(key=>{delete inputs[key]});" in reset
    # Каждый источник ставит свою метку — иначе проверять было бы нечего.
    for name in ("_glavapu_import", "_manual_tep_import", "_mo_calc"):
        assert f"inputs.{name}=" in page


def test_project_source_outranks_the_saved_area():
    """Площадь берётся у источника проекта, а не из сохранённого значения.

    В inputs могла остаться площадь прошлого расчёта, и карточка показывала
    её вместо площади текущего участка: 1,15 га вместо 0,65 га.
    """
    page = main.PAGE
    line = next(part for part in page.split("\n") if "site_area_ha:Number(" in part)
    order = [line.index(name) for name in ("n.site_area_ha", "manualMeta.site_area_ha", "inputs.site_area_ha")]
    assert order == sorted(order), f"порядок источников нарушен: {line.strip()}"


def test_glavapu_import_writes_the_area_into_the_model():
    """ГлавАПУ знает площадь точно — она не должна оставаться только справочной."""
    page = main.PAGE
    body = page[page.index("async function applyGlavapu()"):]
    body = body[:body.index("applyRequiredSocialProgramFromGlavapu")]
    assert "inputs.site_area_ha=glavapuArea" in body


def test_calculation_says_it_finished_and_closes():
    """Мини-приложение висело поверх готовой карточки, и люди ждали ввода.

    Автозакрытие было только на пути ГлавАПУ; расчёт по кадастру и Подмосковью
    идёт через ручной ТЭП и оставался открытым.
    """
    page = main.PAGE
    assert "function finishTelegramSession(note)" in page
    assert "Расчёт завершён" in page
    # Закрытие одно на все источники и вызывается после удачной отправки.
    sent = page.index("telegramResultSent=true;")
    tail = page[sent:sent + 900]
    assert "finishTelegramSession(" in tail
    # В режиме правки окно не закрывается: человек пришёл менять вводные.
    assert "if(telegramMode==='edit'){" in tail
    assert "showTelegramResendButton();" in tail


def test_only_one_close_path_remains():
    """Прежнее закрытие в ветке ГлавАПУ убрано, иначе пути снова разъедутся."""
    page = main.PAGE
    assert "setTimeout(()=>window.Telegram.WebApp.close(),700)" not in page
    assert page.count("function finishTelegramSession") == 1


def test_unrecognized_territory_also_closes_with_an_explanation():
    """Если ТЭП не собрался, окно тоже не должно висеть молча — сценарий
    останавливается с честным сообщением и ничего не шлёт в чат."""
    page = main.PAGE
    assert "finishTelegramSession('ТЭП не получен" in page
