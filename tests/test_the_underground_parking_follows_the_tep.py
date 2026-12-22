"""Проектный подземный паркинг идёт за ТЭП; вписанное руками живёт до правки ТЭП.

«Когда я поменял ТЭПы после расчёта, то машиноместа не будут двигаться? Это
неверно» (владелец, 13.09.2026). Измерено на живой странице до правки: первый
визит — пара «места ↔ площадь» пуста, строка ТЭП идёт за нормой (1199 мест);
возврат в тот же браузер — `fillUndergroundFromTep` при загрузке сохранённого
проекта заполняет пару её же числом, и дальше строка замирает: удвоение
площади квартир поднимает норму до 2397, а в строке остаётся 1199 / 41 965 м².

Замирала она не молча — `undergroundShortfallNote` печатал «не хватает 1198», —
но число выдавалось за решение человека: строка подписывалась «Задано
проектом», а вернуть поле к норме можно было только вписав норму руками, и
тогда оно запиралось снова.

Пометка — та же, что у паркинга объектов (`_parking_by_norm` / `_parking_by_hand`,
09.09.2026), и списки те же: у одного вопроса «чьё это число» один ответ.
Проектный подземный в них не попадал потому, что посев выводил имя поля из
приставки объекта, а у него имена другие.

Решение владельца 05.10.2026 поверх этого: вписанное руками НЕ переживает
правку ТЭП. «Если мы увеличили квартиры после того, как что-то ввели вручную,
должен быть пересчёт, а дальше можно опять руками поправить, оставив серый
ориентир для предупреждения». Замок держит, пока норма та же, при которой
число вписали (`_underground_hand_norm`); под парой полей серым стоит норматив.

Проверяется браузером на настоящем адресе: в исходнике замершее поле выглядит
так же, как идущее за нормой. Рядом стоит предохранитель — при снятой пометке
строка ОБЯЗАНА замереть, иначе проверка зелена на любом коде.

Запуск: python3 -m pytest tests/test_the_underground_parking_follows_the_tep.py -q
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import browser  # noqa: E402
import main_legacy as core  # noqa: E402

SAVE = "()=>{persistLocalSilently();return inputs.underground_manual_spaces}"

# Человек правит поле руками — через его собственный обработчик, а не
# присваиванием: состояние задают тем писателем, которым его задаёт страница.
TYPE = """(value)=>{
  const el=document.getElementById('f_underground_manual_spaces');
  el.value=value;
  el.dispatchEvent(new Event('change'));
}"""

READ = """()=>{
  openTab('inputs');
  const reference=document.getElementById('parkNorm_'+PROJECT_PARKING_KEY);
  const section=reference.closest('details');
  if(!section.open)section.querySelector('summary').click();
  reference.scrollIntoView({block:'center'});
  const inputStyle=getComputedStyle(reference),inputRect=reference.getBoundingClientRect();
  const inputNote=reference.innerText;
  const fieldHint=document.getElementById('f_underground_manual_spaces').closest('.field').querySelector('.unit');
  const hintStyle=getComputedStyle(fieldHint),hintRect=fieldHint.getBoundingClientRect();
  const hintText=fieldHint.innerText;
  const hintVisible=hintStyle.display!=='none'&&hintStyle.visibility==='visible'&&hintRect.width>0&&hintRect.height>0;
  const inputVisible=section.open&&inputStyle.display!=='none'&&inputStyle.visibility==='visible'&&inputRect.width>0&&inputRect.height>0;
  const provisionText=parkingProvisionText();
  openTab('tep');
  const owner=document.querySelector(`#tep input[onchange*="'underground_parking','units'"]`);
  const row=owner.closest('tr');row.scrollIntoView({block:'center'});
  const badges=[...row.querySelectorAll('.tep-note')].filter(e=>
    ['Решение проекта:','По оценке:','По нормативу:','По расчёту (метод неизвестен):']
      .some(prefix=>e.textContent.startsWith(prefix)));
  const badge=badges.length===1?badges[0]:null;
  const style=badge?getComputedStyle(badge):null,rect=badge?badge.getBoundingClientRect():null;
  const need=parkingRequirement()||{};
  return {
  flats: tep.apartments.saleable,
  row: tep.underground_parking.units,
  gns: Math.round(tep.underground_parking.gns),
  manual: Number(inputs.underground_manual_spaces||0),
  norm: (parkingRequirement()||{}).spaces||0,
  byHand: parkingByHand(PROJECT_PARKING_KEY),
  byNorm: parkingByNorm(PROJECT_PARKING_KEY),
  note: inputNote, inputVisible: inputVisible, provisionText: provisionText,
  fieldHint: hintText, fieldHintVisible: hintVisible,
  field: Number((document.getElementById('f_underground_manual_spaces')||{}).value||0),
  ownership: badge?badge.innerText:'',
  ownershipVisible: !!(badge&&style.display!=='none'&&style.visibility==='visible'&&rect.width>0&&rect.height>0),
  estimate: need.estimate, permanent: need.permanent, guest: need.guest, basis: need.basis,
  requirementCount: need.spaces,
}}"""

# Норма считает от ЧИСЛА квартир, когда оно известно (п. 2 2118-ПП), и от
# площади — когда нет. После первого расчёта сервер возвращает штуки, и
# удвоенная площадь при тех же штуках норму не двигает: удваиваются обе.
DOUBLE = """()=>{
  tepCellChanged('apartments','saleable', String(tep.apartments.saleable*2));
  if(Number(tep.apartments.units||0)>0)
    tepCellChanged('apartments','units', String(tep.apartments.units*2));
  syncTep(false);
}"""

# Как было до правки 05.10: замок есть, а нормы при нём не записано — пара
# замирает на своём числе, и правка ТЭП её не двигает.
FREEZE = """()=>{
  markParkingByHand(PROJECT_PARKING_KEY);
  inputs._underground_hand_norm=0;
}"""


@pytest.fixture(scope="module")
def seen():
    """Сценарий возвращения: проект уже сохранён в этом браузере."""
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright

    path = browser.chromium_or_skip()
    out: dict[str, dict] = {}
    with browser.serve(core.app, 18153) as base, sync_playwright() as pw:
        with pw.chromium.launch(executable_path=str(path)) as engine:
            ctx = engine.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.goto(base, wait_until="domcontentloaded")
            browser.wait_for_result(page)
            page.evaluate(SAVE)
            page.reload(wait_until="domcontentloaded")
            browser.wait_for_result(page)

            out["opened"] = page.evaluate(READ)
            page.evaluate(DOUBLE)
            browser.wait_for_result(page)
            out["doubled"] = page.evaluate(READ)
            page.evaluate(TYPE, "700")
            # Обработчик поля зовёт `calculate()`; он асинхронный и на лету
            # переписывает `tep` ответом сервера. Не дождавшись, стенд мерил бы
            # состояние посреди пересчёта — и правка ТЭП следом не применялась.
            browser.wait_for_result(page)
            out["typed"] = page.evaluate(READ)
            # Правка ячейки ТЭП зовёт `calculate()`; ответ сервера переписывает
            # `tep` на лету — меряем после того, как он доехал.
            page.evaluate(DOUBLE)
            browser.wait_for_result(page)
            out["hand_yields"] = page.evaluate(READ)
            page.evaluate(TYPE, "700")
            browser.wait_for_result(page)
            out["retyped"] = page.evaluate(READ)
            page.evaluate(TYPE, "")
            browser.wait_for_result(page)
            out["restored"] = page.evaluate(READ)
            # Предохранитель: снимаем пометку и повторяем правку ТЭП.
            page.evaluate(FREEZE)
            frozen_before = page.evaluate(READ)
            page.evaluate(DOUBLE)
            browser.wait_for_result(page)
            out["frozen_before"] = frozen_before
            out["frozen_after"] = page.evaluate(READ)
            # Каноническая известная городская пара — положительный пример
            # estimate=False. Меняем только синтетические вводные, затем
            # читаем настоящий getter и renderer; метод не подменяем.
            from test_glavapu_parking_holds_until_the_flats_change import _IMPORT
            page.evaluate(TYPE, "")
            browser.wait_for_result(page)
            page.route("**/calculate*", lambda route: None)
            page.evaluate("""fixture=>{
              inputs._glavapu_import=fixture;
              tep.apartments.saleable=fixture.normalized.apartment_area_sqm;
              tep.apartments.units=fixture.normalized.apartment_units;
              markParkingByNorm(PROJECT_PARKING_KEY);
              renderTep();fillUndergroundFromTep();renderInputs();renderTep();
            }""", _IMPORT)
            out["known_city"] = page.evaluate(READ)
            # Display-consumer controls only: keep the actual getter's count
            # and change method metadata in memory, without source admission.
            page.evaluate("""()=>{
              window.__testParkingRequirement=parkingRequirement;
              parkingRequirement=()=>({...window.__testParkingRequirement(),estimate:null});
              renderUndergroundFieldNote();renderTep();
            }""")
            out["unknown_auto"] = page.evaluate(READ)
            page.evaluate(TYPE, "700")
            page.evaluate("()=>{renderInputs();renderTep();renderUndergroundFieldNote();}")
            out["unknown_manual"] = page.evaluate(READ)
            for key, count in (("known_zero_hint", 0), ("missing_hint", None)):
                page.evaluate("""count=>{
                  parkingRequirement=()=>({spaces:count,gns:0,estimate:null});
                  renderUndergroundFieldNote();
                }""", count)
                out[key] = page.evaluate(READ)
            page.evaluate("()=>{parkingRequirement=window.__testParkingRequirement;delete window.__testParkingRequirement;}")
            ctx.close()
    return out


def test_the_saved_project_opens_with_the_norm_stamp(seen):
    """Пару заполнила норма — значит число ЕЁ, и пометка это говорит."""
    got = seen["opened"]
    assert got["manual"] > 0, "пара пуста — сценарий возвращения не воспроизвёлся"
    assert got["byNorm"] and not got["byHand"], (
        "число нормы приехало непомеченным — на следующей правке ТЭП оно замрёт "
        "и будет выглядеть решением человека")
    assert got["manual"] == got["norm"], \
        f"в поле {got['manual']}, норма {got['norm']} — пара не равна норме"


def test_a_tep_edit_moves_the_parking(seen):
    """То, ради чего всё: правка ТЭП двигает места и метры."""
    was, now = seen["opened"], seen["doubled"]
    assert now["norm"] > was["norm"], (
        "норма не изменилась — проверка не проверяет ничего: "
        f"{was['norm']} → {now['norm']}")
    assert now["row"] == now["norm"], (
        f"строка ТЭП {now['row']} м/м при норме {now['norm']} — паркинг замер")
    assert now["gns"] > was["gns"], "подземная площадь за местами не пошла"


def test_a_typed_number_wins_until_the_tep_changes(seen):
    """Вписанное руками сильнее нормы — пока ТЭП тот же."""
    typed = seen["typed"]
    assert typed["byHand"] and not typed["byNorm"], \
        "вписанное руками не помечено — норма затрёт его на следующем пересчёте"
    assert typed["row"] == 700, f"строка ТЭП {typed['row']} — вписанное число не доехало"
    assert typed["note"].startswith("Задано руками: 700"), typed["note"]
    _assert_input_reference(typed, manual=True)


def test_a_tep_edit_returns_the_norm_over_the_typed_number(seen):
    """Решение владельца 05.10.2026: правка ТЭП возвращает норматив."""
    typed, now = seen["typed"], seen["hand_yields"]
    assert now["flats"] > typed["flats"], "ТЭП не менялся — проверка пуста"
    assert now["norm"] != 700 and now["norm"] > 0, "норма совпала с вписанным — не различить"
    assert now["row"] == now["norm"] and now["manual"] == now["norm"], (
        f"после правки ТЭП в поле {now['manual']}, в строке {now['row']} при норме "
        f"{now['norm']} — вписанное руками пережило правку ТЭП")
    assert now["byNorm"] and not now["byHand"], "замок не снят после правки ТЭП"
    # Меряется то, что видит человек: само поле и подпись под ним, а не `inputs`.
    assert now["field"] == now["norm"], f"в поле на экране {now['field']} при норме {now['norm']}"
    _assert_input_reference(now, manual=False)


def test_the_number_can_be_typed_again_after_the_tep_edit(seen):
    """«А дальше если надо можно опять руками поправить»."""
    got = seen["retyped"]
    assert got["byHand"] and got["row"] == 700 and got["manual"] == 700, got


def test_clearing_the_field_returns_to_the_norm(seen):
    """У всякого замка спрашивают, чем его открыть."""
    got = seen["restored"]
    assert got["byNorm"] and not got["byHand"], "очистка поля замок не сняла"
    assert got["row"] == got["norm"], (
        f"строка {got['row']} при норме {got['norm']} — к нормативу не вернулись")


def test_without_the_pinned_norm_the_parking_freezes(seen):
    """Предохранитель: замок без записанной нормы ОБЯЗАН замереть — как было до правки."""
    was, now = seen["frozen_before"], seen["frozen_after"]
    assert now["flats"] > was["flats"], "ТЭП не менялся — предохранитель ничего не ловит"
    assert now["row"] == was["row"], (
        "без записанной нормы паркинг всё равно пошёл за ТЭП — значит меряем не её: "
        f"{was['row']} → {now['row']}")


def _assert_owned_row(record, caption, estimate, by_hand):
    assert record["ownershipVisible"], record
    assert record["ownership"].startswith(caption + ":"), record["ownership"]
    assert "Задано проектом:" not in record["ownership"]
    assert f"{record['row']}м/м" in re.sub(r"\s", "", record["ownership"])
    assert record["estimate"] is estimate
    assert record["byHand"] is by_hand and record["byNorm"] is (not by_hand)


def _assert_input_reference(record, manual):
    assert record["inputVisible"]
    text = record["note"]
    assert record["estimate"] is True
    lead = f"Задано руками: {record['row']}" if manual else "Оценка потребности:"
    assert text.startswith(lead), text
    assert f"Оценкапотребности:{record['norm']}машино-мест" in re.sub(r"\s", "", text)
    assert "По нормативу нужно" not in text and "Оба числа выше поставил норматив" not in text
    assert record["provisionText"] and "Обеспеченность парковкой: " + record["provisionText"] + "." in text
    assert "оценка, состава квартир до АГР нет" in text
    if manual:
        assert "меньше оценки потребности" in text and "вернётся автоматический расчёт" in text
        assert f"на{record['norm']-record['row']}меньшеоценкипотребности" in re.sub(r"\s", "", text)


def test_the_row_says_whose_number_it_is(seen):
    """Видимая строка различает решение человека, оценку и известный метод."""
    for key in ("opened", "restored"):
        _assert_owned_row(seen[key], "По оценке", True, False)
    for key in ("typed", "retyped"):
        _assert_owned_row(seen[key], "Решение проекта", True, True)
        assert seen[key]["row"] == 700
    city = seen["known_city"]
    _assert_owned_row(city, "По нормативу", False, False)
    assert (city["permanent"], city["guest"], city["row"]) == (44, 5, 49)
    assert "ГлавАПУ" in city["basis"]
    assert city["inputVisible"] and city["note"].startswith("По нормативу нужно 49"), city["note"]
    for key in ("opened", "restored"):
        _assert_input_reference(seen[key], manual=False)
    for key in ("typed", "retyped"):
        _assert_input_reference(seen[key], manual=True)
        assert "правка ТЭП вернёт автоматический расчёт" in seen[key]["ownership"]
        assert "правка ТЭП вернёт норматив" not in seen[key]["ownership"]
    full_hint = ('шт. Число берётся из расчёта ТЭП. Его можно поменять, и площадь пересчитается сама. '
                 'Если потом поменять ТЭП, вернётся расчётное число.')
    for key in ("opened", "typed", "restored", "known_city", "unknown_auto", "unknown_manual"):
        assert seen[key]["fieldHintVisible"]
        assert seen[key]["fieldHint"] == full_hint


def test_unknown_method_stays_explicit_in_both_visible_inputs_and_manual_row(seen):
    for key in ("unknown_auto", "unknown_manual"):
        got = seen[key]
        assert got["inputVisible"] and got["estimate"] is None
        assert "Расчётный ориентир (метод неизвестен): 49 машино-мест" in got["note"]
        assert "По нормативу нужно" not in got["note"] and "поставил норматив" not in got["note"]
        assert got["provisionText"] and got["provisionText"] in got["note"]
    auto, manual = seen["unknown_auto"], seen["unknown_manual"]
    _assert_owned_row(auto, "По расчёту (метод неизвестен)", None, False)
    _assert_owned_row(manual, "Решение проекта", None, True)
    assert manual["row"] == 700 and manual["note"].startswith("Задано руками: 700")
    assert "больше расчётного ориентира (метод неизвестен)" in manual["note"]
    assert f"на{manual['row']-manual['norm']}большерасчётногоориентира" in re.sub(r"\s", "", manual["note"])
    assert "вернётся автоматический расчёт" in manual["note"]
    assert "правка ТЭП вернёт автоматический расчёт" in manual["ownership"]


def test_visible_input_distinguishes_explicit_zero_from_missing_need(seen):
    zero, missing = seen["known_zero_hint"], seen["missing_hint"]
    assert zero["inputVisible"] and missing["inputVisible"]
    assert zero["requirementCount"] == 0 and missing["requirementCount"] is None
    assert "Расчётный ориентир (метод неизвестен): 0 машино-мест" in zero["note"]
    assert "Потребность не определена" not in zero["note"]
    assert "Потребность не определена" in missing["note"]
    assert re.search(r"(?<!\d)0 машино-мест", missing["note"]) is None
    assert zero["note"].startswith("Задано руками: 700") and missing["note"].startswith("Задано руками: 700")


@pytest.mark.parametrize("key,caption,estimate,by_hand", [
    ("opened", "По оценке", True, False),
    ("typed", "Решение проекта", True, True),
    ("known_city", "По нормативу", False, False),
])
@pytest.mark.parametrize("damage", ["lost-badge", "wrong-owner", "lost-method"])
def test_the_ownership_check_rejects_lost_caption_or_method(seen, key, caption, estimate, by_hand, damage):
    record = dict(seen[key])
    if damage == "lost-badge":
        record["ownership"], record["ownershipVisible"] = "", False
    elif damage == "wrong-owner":
        record["ownership"] = record["ownership"].replace(caption, "Задано проектом", 1)
    else:
        record["estimate"] = None
    with pytest.raises(AssertionError):
        _assert_owned_row(record, caption, estimate, by_hand)
