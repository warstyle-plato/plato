"""Preliminary KRT screening through the authoritative DevelopAid model.

The public KRT catalogue has enough data for a product/scale screen, but not
for an investment decision: acquisition price, land-rights/VRI payments and
the complete investor obligations are absent.  This module therefore builds a
transparent zero-entry scenario, runs the existing model, and reports both the
result and the missing inputs.  It deliberately does not create a second
financial calculator.
"""

from __future__ import annotations

import copy
import math
from typing import Any

from auction_search.krt_status import model_exclusion
from market_search.krt_requirements import social_objects_from_decision
# Основание ориентира объявляет price_hint; здесь оно читается, а не
# пересказывается строковым литералом.
from market_search.price_hint import BASIS_PEERS as PRICE_BASIS_PEERS
from market_search.segments import BUSINESS, COMFORT, ECONOMY, ELITE, PREMIUM, normalize_segment


TARGET_PHASE_SALEABLE_SQM = 70_000.0
MAX_PHASES = 5
PHASE_GAP_MONTHS = 12
TARGET_LLCR = 1.20
PARKING_GUEST_SHARE = 0.10
UNDERGROUND_AREA_PER_SPACE = 35.0

_CLASS_MAP = {
    ECONOMY: ("comfort", "Комфорт", "Эконом сопоставлен с ближайшим доступным пресетом «Комфорт»"),
    COMFORT: ("comfort", "Комфорт", None),
    BUSINESS: ("business", "Бизнес", None),
    PREMIUM: ("elite", "Элитный", "Премиум сопоставлен с ближайшим доступным пресетом «Элитный»"),
    ELITE: ("elite", "Элитный", None),
}

_TEP_FIELDS = ("gns", "total_area", "useful", "saleable", "transfer", "units")


def _number(value: Any) -> float:
    try:
        return float(value or 0.0)
    except (TypeError, ValueError):
        return 0.0


# Каким полем источник называет объём — объявлено ОДИН раз на всех читателей.
# Полей у одной величины больше одного: карточка каталога называет жилую СПП,
# а проект решения — площадь квартир, и это «данные, а не их отсутствие».
# Гейт расчёта это уже знал (`housing_measure_named`), а отбор каталога на
# странице держал свою копию вопроса и читал по одному полю: замер прода
# 21.09.2026 — выбор «Жильё» давал 203 строки из 522 вместо 230, и все 27
# потерянных это площадки-решения с названной площадью квартир, среди них
# Рубцовская наб., влд. 3 («фильтр отбрасывал рубцовскую, как будто жилья в
# ней нет вовсе», владелец). У «Нежилого» то же и шире: 61 против 147.
MEASURE_FIELDS: dict[str, tuple[str, ...]] = {
    "housing": ("housing_gfa_sqm", "flats_sqm"),
    "business": ("business_gfa_sqm",),
    "nonres": ("nonresidential_gfa_sqm", "nonresidential_ground_sqm"),
}


def measure_named(project: dict[str, Any] | None, kind: str) -> bool:
    """Назвал ли источник объём этого назначения — любым своим полем."""
    if not project:
        return False
    return any(_number(project.get(key)) > 0
               for key in MEASURE_FIELDS.get(kind, ()))


def housing_measure_named(project: dict[str, Any] | None) -> bool:
    """Назван ли городом объём жилья, по которому считается модель.

    Ответ ОДИН на двоих. Скрининг умеет считать и по площади квартир — жилую
    СПП он восстанавливает делением на долю продаваемой и называет это своим
    пересчётом, — а внешний гейт `auction_search/api.py::_screen_for` держал
    свою копию вопроса и читал только жилую СПП. Замер прода 20.09.2026: из
    249 площадок-решений у 27 площадь квартир названа при пустой СПП, и у всех
    27 есть адрес — 2-й Лихачевский 220 809 м², Братеевская 221 790, Речников
    136 550, Криворожская 53 500 … и Рубцовская наб. 4 290, та самая, про
    которую владелец спрашивал 08.09.2026: «как это нет данных и сразу есть?».
    Гейт возвращал их «жилья в проекте решения нет» — то есть НАШ пробел
    выдавал за ответ документа, а документ это число называет.

    Правило общее и уже записано: у поля, на которое смотрит гейт, спрашивают,
    сколько сборок его кладут, — а у вопроса, на который объявлен один ответ,
    считают читателей. Здесь гейт спрашивает ту же функцию, а не пересказывает
    её условие.
    """
    return measure_named(project, "housing")


def _ru_number(value: Any, digits: int = 0) -> str:
    return f"{_number(value):,.{digits}f}".replace(",", " ")


def _queue_word(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return "очередь"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return "очереди"
    return "очередей"


def _verdict(report: dict[str, Any]) -> dict[str, Any]:
    analysis = report.get("analysis") or {}
    return analysis.get("site") or analysis.get("overall") or {}


def _territory_keys(core: Any) -> list[str]:
    """Поля участка — со страницы движка, копии здесь нет."""
    try:
        from developaid_v2_form import territory_input_keys
        return list(territory_input_keys(core))
    except Exception:  # noqa: BLE001 — страница без списка: обнуляем то, что знаем
        return ["purchase_price_mln", "site_area_ha", "site_density_sqm_per_ha",
                "land_rights_cost_mln", "social_compensation_mln", "offices_gba_sqm",
                "offices_saleable_sqm", "retail_gba_sqm", "retail_saleable_sqm",
                "above_parking_spaces"]


def _empty_tep(core: Any) -> dict[str, dict[str, Any]]:
    tep = copy.deepcopy(core.TEP_DEFAULT)
    for row in tep.values():
        for field in _TEP_FIELDS:
            row[field] = 0.0
    return tep


# Версия МЕТОДИКИ скрининга: цена, очереди, соцобъекты, реновация, балл.
# Поднимается рукой, когда правка меняет числа или состав посчитанных строк, — и тогда всё,
# что посчитано прежней, объявляется устаревшим. Версией приложения это делать
# нельзя: выпусков в день бывает пять, а методику они трогают редко, и каталог
# пришлось бы пересчитывать на каждый.
#
# Зачем: 04.09.2026 владелец спросил, «почему в Нагатино до сих пор цена для
# расчёта 477». Правка «стартовая цена — рекомендация отчёта, а не медиана
# входных цен соседей» уехала на прод в 0.21.81, а строка площадки была
# посчитана 03.09 в 21:58 — до неё. Сегодняшний прогон по 56 площадкам был
# прогоном ПУБЛИКАЦИЙ: он обновил находки и не тронул ни модель, ни цену.
# Отличить такую строку от свежей было нечем: `computed_at` отвечает «когда», а
# не «чем».
#
# 3 — 21.09.2026: нежилой объём решения входит в модель (СПП восстанавливается
# из наземной площади отношением самого города 0,9), а цена нежилого идёт за
# ценой жилья этой площадки вместо фиксированных 500 тыс ₽/м². Числа
# посчитанных строк от этого меняются у всех, где нежилое названо: на
# Рубцовской наб., влд. 3 чистая 257,5 → 429,4 млн ₽, LLCR 1,092 → 1,043.
#
# 5 — 24.09.2026: цена окружения берётся только из price_hint — специального
# числового ориентира, которому нужны минимум три свежих сопоставимых прайса.
# site_verdict остаётся ответом «что здесь строить», а entry_per_sqm — справкой
# о входных ценах соседей. Ни одно из них не подменяет отсутствующую цену рынка.
# 6: цена окружения ненулевая только при основании `peers`. Медиана округа и
# медиана класса по Москве остаются ценой МОДЕЛИ с названным основанием, но
# наблюдением этой площадки не считаются. Подъём версии нужен, чтобы строки,
# посчитанные прежним правилом, перечитались.
# 7: строка сохраняет текущий вид статуса и последний подтверждённый статус.
# Это позволяет отличить неизвестное новое значение от подтверждённого
# прекращения реализации; реализуемые исключаются до проверки этой версии.
SCREENING_RULES_VERSION = 7


def _market_inputs(report: dict[str, Any]) -> tuple[str | None, float, float, str]:
    """Стартовая цена скрининга — та же, что рекомендует отчёт о рынке.

    Прежде бралась медиана цен входа соседей (их самые дешёвые лоты): на
    Варшавском ш., вл. 37 это 350 тыс. против 670 у рекомендации того же
    отчёта, и каталог называл площадку «Низкой» там, где расчёт владельца по
    рекомендации давал 1,21x (владелец, 04.09.2026: «почему у каталога 350,
    если само обращение к Пульсу даёт рекомендацию 670 нашим же механизмом»).
    Два ответа одного модуля на один вопрос — это второй ответ; цена входа
    остаётся справкой рядом, а не ценой модели.
    """
    verdict = _verdict(report)
    hint = report.get("price_hint") or {}
    segment = normalize_segment(verdict.get("segment") or hint.get("segment"))
    # price_hint — специально выделенный числовой ориентир для поля модели:
    # он требует минимум три свежих сопоставимых прайса. site_verdict отвечает
    # ещё и на качественный вопрос «что здесь строить» и может получить цену
    # одного доминирующего класса. Подменять им более устойчивый price_hint
    # нельзя: именно так единичный premium/elite-кластер давал каталогу КРТ
    # 2,6–3,2 млн ₽/м² как «цену окружения».
    hint_price = _number(hint.get("price_per_sqm"))
    # На чём стоит ориентир, говорит САМ price_hint. Соседей меньше трёх — он
    # честно отдаёт медиану округа (`okrug`), а нет и её — медиану класса по
    # Москве (`city`), и обещание «минимум три свежих сопоставимых прайса»
    # относится только к `peers`. Читалось же оно как цена окружения при любом
    # основании: медиана всего округа ехала в колонку «Цена окружения», в
    # фильтр «от 600 000 ₽/м²» и в ценовую часть рейтинга — то есть городское
    # среднее выдавалось за наблюдение этой площадки.
    basis = str(hint.get("basis") or "").strip().lower()
    basis_title = str(hint.get("basis_title") or "").strip()
    if hint_price > 0 and basis == PRICE_BASIS_PEERS:
        return (
            segment,
            hint_price,
            hint_price,
            "price_hint отчёта — медиана свежих сопоставимых проектов",
        )
    if hint_price > 0:
        # Считать по округу можно — он лучше пресета класса. Называть это
        # ценой ОКРУЖЕНИЯ нельзя: цена окружения остаётся нулём, а основание
        # едет в предпосылки строкой самого отчёта.
        return (
            segment,
            hint_price,
            0.0,
            f"ориентир {basis_title or basis or 'без основания'}: трёх свежих "
            "сопоставимых проектов рядом не нашлось, цена окружения не измерена",
        )
    # Нет и этого — цены нет вовсе. Не подменяем её ни site_verdict (он может
    # стоять на одном дорогом проекте выбранного класса), ни entry_per_sqm
    # (это цена самого дешёвого лота, другой смысл).
    return segment, 0.0, 0.0, "price_hint не дал достаточной выборки свежих сопоставимых цен"


def _phase_configuration(saleable_sqm: float, construction_months: int) -> dict[str, Any]:
    count = max(1, min(MAX_PHASES, math.ceil(saleable_sqm / TARGET_PHASE_SALEABLE_SQM)))
    return {
        # Проектирование, подготовка и сети — по объёму очереди, как на
        # странице: цена метра у каждой очереди равна вводной.
        "shared_cash": {"design": "volume", "preparation": "volume", "utilities": "volume"},
        "enabled": count > 1,
        "user_enabled": False,
        "automatic": True,
        "phase_count": count,
        "target_size_sqm": TARGET_PHASE_SALEABLE_SQM,
        "phase_gap_months": PHASE_GAP_MONTHS,
        "cost_inflation_pct": 8.0,
        "sales_price_inflation_pct": 8.0,
        "phases": [
            {
                "name": f"О{index + 1}",
                "start_offset_months": index * PHASE_GAP_MONTHS,
                "construction_months": construction_months,
                "products": {},
            }
            for index in range(count)
        ],
    }


def _snapshot(core: Any, result: dict[str, Any]) -> dict[str, Any]:
    if hasattr(core, "_result_snapshot"):
        return core._result_snapshot(result)
    summary = result.get("summary") or {}
    finance = result.get("finance") or {}
    return {
        "revenue_mln": round(_number(summary.get("revenue")) / 1e6, 2),
        "capex_mln": round(_number(summary.get("capex")) / 1e6, 2),
        "net_profit_mln": round(_number(summary.get("net_profit")) / 1e6, 2),
        "margin_pct": round(_number(summary.get("margin")) * 100, 2),
        "llcr_x": round(_number(summary.get("llcr")), 4),
        "peak_bridge_mln": round(_number(finance.get("peak_bridge")) / 1e6, 2),
        "peak_pf_mln": round(_number(finance.get("peak_pf")) / 1e6, 2),
    }


def _phase_rows(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for item in bundle.get("phases") or []:
        summary = (item.get("result") or {}).get("summary") or {}
        rows.append({
            "name": item.get("name") or f"О{len(rows) + 1}",
            "saleable_sqm": round(_number(summary.get("monetizable_saleable_sqm"))),
            "llcr_x": round(_number(summary.get("llcr")), 3),
            "margin_pct": round(_number(summary.get("margin")) * 100, 1),
        })
    return rows


def model_at_asking_price(
    core: Any,
    inputs: dict[str, Any],
    tep: dict[str, dict[str, Any]],
    phasing: dict[str, Any],
    price_mln: float,
) -> dict[str, Any]:
    """Тот же проект, но с ценой входа, объявленной на торгах.

    Базовый прогон идёт при НУЛЕВОЙ цене входа — так считается потолок, и это
    верно: пока цены нет, придумывать её нечем. Но когда лот опубликован и цена
    названа, «LLCR 1,26x при цене входа 0» отвечает не на тот вопрос, который
    задаёт человек перед подачей заявки. Потолок отвечает «проходит или нет» по
    порогу 1,20x и молчит о том, ЧТО выходит по этой цене: какой LLCR, какая
    маржа, сколько остаётся прибыли.

    Второй прогон — это те же вводные с одной изменённой строкой, а не вторая
    модель: считает тот же `_run_authoritative_model`, и разойтись им негде.
    """
    priced = dict(inputs)
    priced["purchase_price_mln"] = float(price_mln)
    bundle = core._run_authoritative_model(priced, tep, [], phasing)
    metrics = _snapshot(core, bundle["consolidated"])
    phases = _phase_rows(bundle)
    llcr = _number(metrics.get("llcr_x"))
    weakest = min((row["llcr_x"] for row in phases), default=llcr)
    return {
        "price_mln": round(float(price_mln), 1),
        "project_llcr_x": round(llcr, 3),
        "weakest_phase_llcr_x": round(weakest, 3),
        "margin_pct": round(_number(metrics.get("margin_pct")), 1),
        "net_profit_mln": round(_number(metrics.get("net_profit_mln")), 1),
        # Порог тот же, по которому подбирается потолок: два порога на один
        # вопрос однажды дали бы «проходит» и «не проходит» об одном проекте.
        "passes": llcr >= TARGET_LLCR,
        "target_llcr_x": TARGET_LLCR,
    }


def _goal_seek_entry_capacity(
    core: Any,
    inputs: dict[str, Any],
    tep: dict[str, dict[str, Any]],
    phasing: dict[str, Any],
    bundle: dict[str, Any],
) -> dict[str, Any] | None:
    if not all(hasattr(core, name) for name in ("AgentChatRequest", "_tool_goal_seek")):
        return None
    request = core.AgentChatRequest(
        message="Предварительный скрининг КРТ",
        inputs=inputs,
        tep=tep,
        rates=[],
        phasing=phasing,
        selected_view="all",
    )
    # Охват — тот же, что у подбора везде: весь проект. Банк смотрит лимит в
    # целом, ради этого и перенос долга между очередями (владелец, 04.09.2026).
    scope = core._agent_scope_of(bundle)
    result = core._tool_goal_seek(
        request,
        bundle,
        "purchase_price_mln",
        "llcr",
        TARGET_LLCR,
        "at_least",
        "maximum_variable",
        scope,
        0.0,
        None,
    )
    if not result.get("available"):
        return {"available": False, "reason": result.get("reason")}
    solution = result.get("solution") or {}
    return {
        "available": True,
        "amount_mln": round(_number(solution.get("variable")), 1),
        "llcr_x": round(_number(solution.get("metric")), 3),
        "scope": result.get("scope"),
        "phase_llcr": result.get("phase_llcr_at_solution") or [],
        "meaning": (
            "Предельный резерв по переменной «цена входа» при целевом LLCR 1,20x. "
            "Это не оценка участка: цена, ВРИ и обязательства делят это пространство, "
            "а иной график их оплаты изменит результат."
        ),
    }


def _traffic_light(weakest_llcr: float, net_profit_mln: float) -> dict[str, Any]:
    if net_profit_mln <= 0 or weakest_llcr < 1.0:
        return {"tone": "bad", "label": "Не проходит даже до цены входа", "score": 25}
    if weakest_llcr < TARGET_LLCR:
        return {"tone": "warn", "label": "Ниже целевого LLCR", "score": 55}
    return {"tone": "ok", "label": "Операционный сценарий проходит", "score": 85}


def _requirements_for_model(requirements: dict[str, Any] | None) -> dict[str, Any]:
    """Translate published duties into model inputs without inventing prices."""
    source = requirements if isinstance(requirements, dict) else {}
    actions = source.get("object_actions") or []
    definite_demolition = [
        item for item in actions
        if isinstance(item, dict) and item.get("category") == "demolition"
    ]
    conditional = [
        item for item in actions
        if isinstance(item, dict) and item.get("category") == "demolition_or_reconstruction"
    ]
    reconstruction = [
        item for item in actions
        if isinstance(item, dict) and item.get("category") == "reconstruction"
    ]
    preservation = [
        item for item in actions
        if isinstance(item, dict) and item.get("category") == "preservation"
    ]

    def area(items: list[dict[str, Any]]) -> float:
        return sum(_number(item.get("area_sqm")) for item in items)

    demolition_area = area(definite_demolition)
    conditional_area = area(conditional)
    construction = list(source.get("construction") or [])[:10]
    unmodelled_construction = [
        item for item in construction
        if any(marker in str(item).casefold() for marker in (
            "образован", "школ", "детск", "поликлиник", "медицин",
            "инженер", "дорог", "паркинг", "офис", "торгов", "рынок",
            "спорт", "производствен", "общественно-делов",
        ))
    ]
    return {
        "available": bool(source.get("available")),
        "decision_available": bool(source.get("decision_available")),
        # Что город назвал сам: конкретные ДОО и СОШ иногда стоят прямо в
        # решении, и тогда норматив не спрашивают — документ сильнее.
        "social_objects": social_objects_from_decision(
            list(source.get("construction") or [])
            + list((source.get("decision") or {}).get("construction") or [])
        ),
        "source_level": source.get("source_level"),
        # Городские нужды — не «да/нет», а объём: доля меряется, а не
        # оценивается на глаз. Читается из решения; ноль записей — это «в
        # прочитанном не сказано», и вызывающий обязан отличать это от «нет».
        "renovation": (source.get("renovation")
                       or (source.get("decision") or {}).get("renovation")
                       or {"mentioned": False, "area_sqm": None, "housing_sqm": None,
                           "zones": 0, "basis": "not_read", "quote": ""}),
        "decision": copy.deepcopy(source.get("decision")),
        "demolition_area_sqm": demolition_area,
        "demolition_objects": len(definite_demolition),
        "demolition_known_area_objects": sum(
            1 for item in definite_demolition if _number(item.get("area_sqm")) > 0),
        "conditional_area_sqm": conditional_area,
        "conditional_objects": len(conditional),
        "conditional_known_area_objects": sum(
            1 for item in conditional if _number(item.get("area_sqm")) > 0),
        "reconstruction_area_sqm": area(reconstruction),
        "reconstruction_objects": len(reconstruction) or len(source.get("reconstruction") or []),
        "reconstruction_known_area_objects": sum(
            1 for item in reconstruction if _number(item.get("area_sqm")) > 0),
        "preservation_area_sqm": area(preservation),
        "preservation_objects": len(preservation) or len(source.get("preservation") or []),
        "preservation_known_area_objects": sum(
            1 for item in preservation if _number(item.get("area_sqm")) > 0),
        # Объём, объявленный решением, — числом. Карточка каталога сама с
        # собой не сходится, а решение сходится: на Варшавском ш., вл. 37
        # 229 490 + 214 210 = 443 700 при карточных 282 000 из 443 700.
        "volumes": dict(source.get("volumes")
                        or (source.get("decision") or {}).get("volumes") or {}),
        # Состав территории по документу. Прежде перечень обрывался здесь:
        # решение называет его поимённо (на Варшавском ш., вл. 37 — 60
        # номеров, у шести проверенных площадок 8–60), карточка собирает по
        # нему контур, а до модели не доезжал ни один. Здания и участки не
        # разделяются тут: это делает ЕГРН, и делает один раз — в контуре.
        "cadastral_numbers": list(source.get("cadastral_numbers") or []),
        "cadastral_numbers_source": str(source.get("cadastral_numbers_source") or "none"),
        "resettlement": list(source.get("resettlement") or [])[:10],
        "resettlement_mentions": len(source.get("resettlement") or []),
        "construction": construction,
        "unmodelled_construction": unmodelled_construction,
        "permitted_uses": list(source.get("permitted_uses") or [])[:20],
        "deadlines": list(source.get("deadlines") or [])[:5],
        "warning": source.get("warning"),
    }


# Соцобъект живёт в трёх местах разом: строкой ТЭП, местами во вводных и
# площадью во вводных. Список объявлен один раз — разойдясь, эти три места
# показали бы про один садик разное, и все три выглядели бы верными.
_SOCIAL_ROWS: dict[str, tuple[str, str, str, str, str]] = {
    "kindergarten": ("kindergarten", "kindergarten_places", "social_dou_gba_sqm",
                     "social_dou_norm_sqm", "ДОО"),
    "school": ("school", "school_places", "social_school_gba_sqm",
               "social_school_norm_sqm", "СОШ"),
    "clinic": ("clinic", "clinic_capacity", "social_clinic_gba_sqm",
               "social_clinic_norm_sqm", "Поликлиника"),
}
POPULATION_SQM_PER_PERSON = 33.0


def _split_mkd(core: Any, housing_gfa: float, flats_named: float,
               saleable_of_gns: float, *,
               restored_from_flats: bool = False) -> tuple[float, float, str]:
    """Жилой объём города — это МКД целиком: квартиры И встроенная коммерция.

    «Объекты жилого назначения – 26 260 кв. м» в решении — не площадь квартир:
    во встроенных и пристроенных помещениях МКД сидит коммерция первого этажа,
    и методика ГлавАПУ делит СПП МКД на 94% квартир и 6% встроенной
    (`MKD_SPP_SPLIT`). Правило объявлено в движке, его применяет страница при
    правке жилья и восстановление ГлавАПУ — а скрининг КРТ писал ВЕСЬ жилой
    объём строкой «Квартиры», и строка «Коммерция 1 этажа» приезжала нулём
    (владелец, 22.09.2026: «вообще не передал как раз первый этаж коммерции»).
    Эти метры продавались по цене квартир и не имели своей экономики.

    Делит по числам ГОРОДА, когда он назвал оба: у Власова, влд. 59 названы и
    жильё 26 260, и площадь квартир 15 681. Тогда ГНС квартир — 15 681 / 0,65
    = 24 124,6, остаток 2 135,4 — встроенная. Это не подгонка: тот же документ
    называет нежилую наземную 3 410 м², и 3 410 / 0,9 − 1 655 (ОСЗ) = 2 133,9 —
    два независимых пути сходятся с расхождением 1,5 м² на 2 134.

    Город назвал только жильё — делит умолчанием движка 94/6. Назвал только
    квартиры — жилой объём и есть их ГНС, а сколько в МКД встроенной, документ
    не сказал: приписать её значит объявить метры, которых никто не называл.

    `restored_from_flats` — жилой объём не назван городом, а ВОССТАНОВЛЕН из
    площади квартир той же долей. Делить его нельзя: он уже ГНС квартир, и
    методика отняла бы у них 6% в пользу метров, которых никто не называл. На
    площадке-решении с одной названной площадью квартир 4 290 м² это давало
    4 033 продаваемых вместо 4 290 — наш пересчёт вместо числа города.
    """
    if housing_gfa <= 0:
        return 0.0, 0.0, ""
    if restored_from_flats:
        return housing_gfa, 0.0, ""
    if flats_named > 0 and saleable_of_gns > 0:
        by_city = flats_named / saleable_of_gns
        if 0 < by_city <= housing_gfa:
            return (by_city, housing_gfa - by_city,
                    "по названным городом жилому объёму и площади квартир")
        # Числа города не складываются по методике: ГНС квартир вышла больше
        # всего жилья. Молча обрезать значит спрятать противоречие — считаем
        # умолчанием и называем расхождение.
        by_norm = housing_gfa * core.MKD_SPP_SPLIT["apartments"]
        return (by_norm, housing_gfa - by_norm,
                f"по методике 94/6: площадь квартир {_ru_number(flats_named)} м² даёт "
                f"ГНС {_ru_number(by_city)} м² — больше всего жилья "
                f"{_ru_number(housing_gfa)} м², и по ней делить нельзя")
    by_norm = housing_gfa * core.MKD_SPP_SPLIT["apartments"]
    return (by_norm, housing_gfa - by_norm,
            "по методике ГлавАПУ 94/6 — площадь квартир документом не названа")


def _programme(
    core: Any,
    project: dict[str, Any],
    duties: dict[str, Any],
    inputs: dict[str, Any],
    tep: dict[str, dict[str, Any]],
    applied_ratios: dict[str, Any],
    apartments_saleable_sqm: float,
) -> dict[str, Any]:
    """Разложить объёмы города по продуктам модели.

    Город даёт три слагаемых: жилое, нежилое и общественно-деловое (сумма их
    равна общему объёму — проверено на карточках Кунцева и Магистральных улиц).
    Жильё мы считаем сами; соцобъекты город либо назвал в решении, либо их
    считает норматив; **остаток нежилого за вычетом соцобъектов** — это ОСЗ и
    ТЦ, а общественно-деловое — офисы (решение владельца, 02.09.2026).

    Отрицательный остаток — находка, а не ноль: он значит, что соцобъекты по
    нормативу не помещаются в нежилой объём города, и молча обнулить его
    значит спрятать противоречие между двумя источниками.
    """
    housing = _number(project.get("housing_gfa_sqm"))
    nonresidential = _number(project.get("nonresidential_gfa_sqm"))
    # Нежилой объём город называет ДВУМЯ полями, и решение — своим: карточка
    # даёт нежилую СПП, а проект решения «нежилую наземную площадь». Пока
    # читалось одно поле, у 86 площадок-решений из 240 нежилое не входило в
    # модель ВООБЩЕ — 3,59 млн м², которые обязаны построить: ни метров, ни
    # CAPEX, ни выручки. Молчание при этом оптимистично, а не консервативно:
    # на Рубцовской наб., влд. 3 экономика стояла на жилой пятой части, и
    # площадка выглядела прибыльной именно поэтому.
    #
    # Доля не выбрана нами — её назвал сам город: на всех трёх площадках, где
    # решение называет и нежилую СПП, и нежилую наземную, отношение РОВНО
    # 0,900 (Алтуфьевское ш. пз № 50 — 53 300 и 47 970; Котляково пз № 32 —
    # 113 490 и 102 140; ТПУ «Кленовый Бульвар» — 68 000 и 61 200). Это та же
    # «НП = 90% СПП» методики ГлавАПУ, которая у нас уже объявлена.
    ground = _number(project.get("nonresidential_ground_sqm"))
    nonresidential_from_ground = nonresidential <= 0 and ground > 0
    if nonresidential_from_ground:
        nonresidential = ground / core.CITY_GROUND_OF_SPP
    business = _number(project.get("business_gfa_sqm"))
    total = _number(project.get("total_gfa_sqm"))
    # Карточка каталога сама с собой не сходится: на Варшавском ш., вл. 37 её
    # 229 490 + 52 510 дают 282 000 при заявленных 443 700. Решение сходится
    # до метра и называет нежилого 214 210 — вчетверо больше. Документ сильнее
    # карточки, но берётся он не на веру: только когда сошёлся сам с собой И
    # его итог совпал с итогом каталога. Не совпал — значит прочитан не весь
    # перечень зон (на Малахитовой это зона 1 из двух), и числа из него — это
    # часть, выданная за целое.
    volumes = dict(duties.get("volumes") or {})
    decision_total = _number(volumes.get("total_sqm"))
    volumes_taken = bool(
        volumes.get("closes") and decision_total > 0 and total > 0
        and abs(decision_total - total) <= 1.0)
    utility = 0.0
    if volumes_taken:
        housing = _number(volumes.get("housing_sqm")) or housing
        business = _number(volumes.get("business_sqm")) or business
        # «Коммунального, производственного и иного назначения» решение задаёт
        # МИНИМУМОМ и внутри нежилого. Продуктом девелопера этот объём не
        # является: продать его по цене ТЦ значило бы выдумать выручку.
        # Модель его не строит и не оценивает — и говорит об этом.
        utility = _number(volumes.get("utility_sqm"))
        named_non = _number(volumes.get("nonresidential_sqm"))
        nonresidential = max(0.0, (named_non or business) - utility - business)
    volumes["taken"] = volumes_taken
    volumes["utility_sqm"] = utility or _number(volumes.get("utility_sqm"))
    volumes["card_nonresidential_sqm"] = _number(project.get("nonresidential_gfa_sqm"))
    volumes["card_total_sqm"] = total
    district = str(project.get("district") or "").strip()
    zone_two = core.district_zone_two(district)
    population = apartments_saleable_sqm / POPULATION_SQM_PER_PERSON

    named: dict[str, dict[str, Any]] = {}
    for item in duties.get("social_objects") or []:
        kind = str(item.get("kind") or "")
        if kind not in _SOCIAL_ROWS:
            continue
        slot = named.setdefault(
            kind, {"places": 0.0, "area_sqm": 0.0, "quotes": [], "numbered": False})
        places = _number(item.get("places"))
        area = _number(item.get("area_sqm"))
        if places > 0 or area > 0:
            slot["numbered"] = True
        slot["places"] += places
        slot["area_sqm"] += area
        if item.get("quote"):
            slot["quotes"].append(str(item["quote"]))

    social_rows: list[dict[str, Any]] = []
    social_area = 0.0
    # Признак стройки ставится ДО расчёта строк: `social_tep_row` отвечает
    # нулями на денежную компенсацию, и объявленный после цикла режим давал бы
    # объекту нулевой ТЭП при названных городом местах.
    inputs["social_mode"] = "Строительство"
    for kind, (tep_key, places_key, area_key, norm_key, label) in _SOCIAL_ROWS.items():
        norm_sqm = _number(inputs.get(norm_key))
        demanded = named.get(kind)
        by_norm = math.ceil(core.moscow_social_places(kind, population, zone_two=zone_two))
        if demanded and demanded["numbered"]:
            places = demanded["places"]
            area = demanded["area_sqm"]
            if places <= 0 and area > 0 and norm_sqm > 0:
                places = area / norm_sqm
            source = "decision"
        else:
            places = float(by_norm)
            area = 0.0
            # Объект город назвал, а мощность его — нет. Отказаться считать
            # значит потерять обязательство целиком; поэтому считаем нормативом
            # и говорим, что число наше, а не города.
            source = "norm_after_named" if demanded else "norm"
        # Площадь на место — ступень по ёмкости здания (РНГП, редакция
        # 2579-ПП): маленький садик стоит 27 м² на место, крупный 16. Поле
        # вводных несёт одно число на любую ёмкость, поэтому норматив города
        # сильнее — и записывается в то же поле, чтобы страница показывала
        # именно то, чем посчитано.
        city_norm = core.moscow_social_area_per_place(kind, places)
        if city_norm:
            norm_sqm = city_norm
            inputs[norm_key] = city_norm
        if area <= 0:
            area = places * norm_sqm
        inputs[places_key] = places
        inputs[area_key] = area
        # Строку считает движок (`social_tep_row`), а не скрининг: здесь
        # писались площадь и места и НЕ писалась ГНС вовсе — объект строился,
        # а строительного объёма у него не было.
        tep[tep_key].update(core.social_tep_row(inputs, kind))
        social_area += area
        social_rows.append({
            "kind": kind,
            "label": label,
            "places": round(places, 1),
            "gba_sqm": round(area, 1),
            "norm_sqm_per_place": norm_sqm,
            "norm_is_the_citys": bool(city_norm),
            "by_norm_places": by_norm,
            "source": source,
            "quotes": (demanded or {}).get("quotes", [])[:3],
        })
    # Соцобъекты строятся, а не откупаются: решение города называет объекты, и
    # денежная компенсация вместо них — другое обязательство, а не то же самое.
    # Сам признак стройки стоит выше цикла — там, где он нужен расчёту строк.
    # А названную решением ПЛОЩАДЬ помечаем требованием только здесь: до конца
    # цикла её ещё нет во вводных. Без признака `social_tep_row` перебьёт её
    # нормативом — на школе Варшавского это 15 000 м² вместо названных 22 220,
    # и число города потерялось бы молча. Строки после этого считаются заново
    # тем же движком: они посчитаны до признака, то есть по нормативу.
    if any((named.get(kind) or {}).get("area_sqm", 0) > 0 for kind in _SOCIAL_ROWS):
        core.declare_social_requirement(inputs)
        core.apply_social_tep_rows(inputs, tep)
    # Садик — первым жильцам, школа — к заселению первых очередей: умолчание
    # движка «поздняя раскладка, разгружаем первую очередь» уводит школу в
    # последнюю очередь, и та тонет — на Варшавском ш., вл. 37 слабейшая
    # очередь показывала 0,81× против 0,97× при том же проекте, а балл каталога
    # снимал за это как за экономику площадки (владелец, 03.09.2026: «по факту
    # это отличный КРТ»). Та же ловушка уже ловилась на пресете этой территории;
    # срок ввода по условиям КРТ в решении не раскрыт — это допущение DevelopAid.
    inputs["kindergarten_not_later_than"] = 1
    inputs["school_not_later_than"] = 2
    inputs["clinic_not_later_than"] = 2

    commercial = nonresidential - social_area
    retail_ratios = applied_ratios.get("standalone_retail") or {}
    office_ratios = applied_ratios.get("offices") or {}
    if commercial > 0:
        saleable = commercial * _number(retail_ratios.get("saleable_of_gns"))
        inputs["retail_enabled"] = True
        inputs["retail_gba_sqm"] = commercial
        inputs["retail_saleable_sqm"] = saleable
        tep["standalone_retail"].update({
            "gns": commercial,
            "total_area": commercial * _number(retail_ratios.get("total_of_gns")),
            "useful": saleable,
            "saleable": saleable,
        })
    if business > 0:
        saleable = business * _number(office_ratios.get("saleable_of_gns"))
        inputs["offices_enabled"] = True
        inputs["offices_gba_sqm"] = business
        inputs["offices_saleable_sqm"] = saleable
        tep["offices"].update({
            "gns": business,
            "total_area": business * _number(office_ratios.get("total_of_gns")),
            "useful": saleable,
            "saleable": saleable,
        })

    # Сходимость объявленного городом. Расхождение называется, а не
    # выравнивается: три числа карточки — его данные, и подгонять их под сумму
    # значит выдать нашу правку за его объём.
    # Вычтенное НАМИ в расхождение города не записывается. Коммунальный объём
    # берётся из решения и вычитается из нежилого выше — а баланс считался по
    # числам ПОСЛЕ этой правки и объявлял её несходимостью карточки: на
    # Варшавском ш., вл. 37 «разница 167 788 м²» ровно равна тому, что мы сами
    # убрали, и стояла под именем города (владелец, 06.09.2026: «не объединено
    # выше?»). Своя правка, названная чужой ошибкой, — худший вид молчания:
    # число выглядит находкой в источнике.
    utility_named = _number(volumes.get("utility_sqm")) if volumes_taken else 0.0
    declared_sum = housing + nonresidential + business + utility_named
    difference = total - declared_sum if total > 0 else 0.0
    return {
        "city": {
            "total_gfa_sqm": total,
            "housing_gfa_sqm": housing,
            "nonresidential_gfa_sqm": nonresidential,
            # Наземная площадь остаётся рядом числом города: наш пересчёт без
            # неё проверить нечем.
            "nonresidential_ground_sqm": ground,
            "business_gfa_sqm": business,
            # Строка разложения, а не примечание: этот объём город требует
            # построить, и без него сумма не сходится с его же итогом.
            "utility_gfa_sqm": round(utility_named, 1),
            "district": district,
            "zone_two": zone_two,
            "area_ha": _number(project.get("area_ha")),
        },
        "population": int(math.ceil(population)),
        "social": social_rows,
        "social_gba_sqm": round(social_area, 1),
        "social_from_decision": any(row["source"] == "decision" for row in social_rows),
        "commercial_gba_sqm": round(commercial, 1),
        "commercial_negative": commercial < 0,
        "nonresidential_from_ground": nonresidential_from_ground,
        "offices_gba_sqm": round(business, 1),
        # Чем посчитан объём — карточкой или документом — часть ответа: два
        # источника дают на Варшавском ш., вл. 37 разницу вчетверо, и на
        # экране они выглядели бы одинаково достоверно.
        "volumes": volumes,
        "balance": {
            "declared_sum_sqm": round(declared_sum, 1),
            "difference_sqm": round(difference, 1),
            "matches": total <= 0 or abs(difference) <= max(1.0, total * 0.001),
            "total_published": total > 0,
        },
    }


def market_only_screening(
    project: dict[str, Any], market_report: dict[str, Any],
) -> dict[str, Any] | None:
    """Current market observations for a project excluded from modelling."""
    excluded = model_exclusion(project)
    if excluded is None:
        return None
    if not isinstance(market_report, dict) or not market_report:
        return {**excluded, "market_problem": "Источник рынка не вернул отчёт для обновления наблюдений"}
    if (market_report.get("available") is False or market_report.get("error")
            or market_report.get("market_problem")):
        return {**excluded, "market_problem": "Источник рынка сообщил об ошибке вместо успешного отчёта"}
    for key in ("analysis", "price_hint", "verdict"):
        if market_report.get(key) is not None and not isinstance(market_report[key], dict):
            return {**excluded, "market_problem": "Источник рынка вернул отчёт с неподдерживаемой структурой"}
    analysis = market_report.get("analysis") or {}
    for key in ("site", "overall"):
        if analysis.get(key) is not None and not isinstance(analysis[key], dict):
            return {**excluded, "market_problem": "Источник рынка вернул отчёт с неподдерживаемой структурой"}
    segment, start_price, market_price, basis = _market_inputs(market_report)
    if not math.isfinite(start_price) or not math.isfinite(market_price):
        return {**excluded, "market_problem": "Источник рынка вернул недействительный ценовой ориентир"}
    raw_pace = _verdict(market_report).get("units_per_month")
    try:
        pace = float(raw_pace)
        pace_known = not isinstance(raw_pace, bool) and math.isfinite(pace) and pace >= 0
    except (ValueError, TypeError):
        pace, pace_known = 0.0, False
    if start_price <= 0 and not pace_known:
        return {**excluded, "market_problem": "Источник рынка не вернул ценовых наблюдений или темпа продаж"}
    return {
        **excluded,
        "market": {
            "recommended_segment": segment,
            "start_price_rub_sqm": start_price or None,
            "market_price_rub_sqm": market_price or None,
            "basis": basis,
        },
        "absorption": {"available": pace_known, "market_units_per_month": pace if pace_known else None},
    }


def build_krt_model_screening(
    project: dict[str, Any] | None,
    market_report: dict[str, Any],
    core: Any,
    tep_ratios: str = "",
    requirements: dict[str, Any] | None = None,
    asking_price_mln: float | None = None,
) -> dict[str, Any]:
    """Run an on-demand, explicitly preliminary KRT scenario in DevelopAid.

    Пропорции ТЭП читались прямо из `core.TEP_RATIOS`, мимо разбора движка. На
    обычной странице их правят полем `tep_ratios_custom` — у человека на руках
    бывает ГПЗУ или АГР со своими долями, — и до площадки КРТ эта правка не
    доезжала вовсе, а в предпосылках стояло «по действующей пропорции DevelopAid
    65%», как будто выбор сделан. Теперь доли идут через `tep_ratios_applied`:
    тот же разбор, те же отказы («общая больше ГНС не бывает»), то же умолчание
    при пустой строке.
    """
    if not project:
        return {"available": False, "reason": "Проект КРТ не найден в официальном каталоге"}
    excluded = model_exclusion(project)
    if excluded is not None:
        return excluded
    # Съехавшая карточка называет себя сама (`parse_problem`), и до модели она
    # доходить не должна. На «ул. Мусоргского» площадь участка вышла 26 500 «га»
    # — это метры, съехавшие на поле, — и на них расчёт выдал LLCR 1,10x, маржу
    # 8,7% и балл 55: правдоподобный вердикт из чисел, которые стоят не в своих
    # колонках. У «2-й Звенигородской» районом стало слово статуса, и адрес
    # «Москва, район Планируемый» уехал в геокодер, где нашёлся Краснодарский
    # край. Отказ с причиной честнее: экран уже показывает такую строку как
    # «не разобрано», а балл непосчитанную модель не снижает.
    problem = str(project.get("parse_problem") or "").strip()
    if problem:
        return {
            "available": False,
            "reason": f"Карточка каталога разобрана со сдвигом ({problem}) — считать нечем",
        }
    housing_gfa = _number(project.get("housing_gfa_sqm"))
    # Площадь квартир — не жилая СПП, но это тоже названный городом объём
    # жилья, и на 11 площадках прода она названа там, где СПП молчит. У
    # Рубцовской наб., влд. 3 это 4 290 м²: карточка печатает их двумя блоками
    # ниже отказа «считать не из чего» — «как это нет данных и сразу есть?»
    # (владелец, 08.09.2026).
    flats_named = _number(project.get("flats_sqm"))
    # Квартир больше жилой СПП не бывает: они её часть. На проде такие пары
    # есть (Енисейская 89 690 при 67 580, Красного маяка 108 060 при 3 450) —
    # это ошибка разбора решения, и считать по ней нельзя ни по одному из двух
    # чисел. Отказ с причиной, как у съехавшей карточки.
    if housing_gfa > 0 and flats_named > housing_gfa:
        return {
            "available": False,
            "reason": (f"Решение разобрано неверно: площадь квартир "
                       f"{_ru_number(flats_named)} м² больше жилого объёма "
                       f"{_ru_number(housing_gfa)} м² — считать нечем"),
        }
    if not housing_measure_named(project):
        return {
            "available": False,
            # Источник называется по имени: у площадки-решения карточки нет
            # вовсе, и «в каталоге нет объёма» было бы утверждением о том,
            # куда мы не смотрели.
            "reason": ("В проекте решения нет ни жилого объёма, ни площади квартир "
                       "для расчёта жилого продукта"
                       if project.get("no_card") else
                       "В официальном каталоге нет ни жилого объёма, ни площади квартир "
                       "для расчёта жилого продукта"),
        }

    segment, start_price, market_price, price_basis = _market_inputs(market_report)
    entry_price = _number(((market_report or {}).get("price_hint") or {}).get("entry_per_sqm"))
    if not segment or segment not in _CLASS_MAP:
        return {"available": False, "reason": "Маркетинг пока не определил класс продукта"}
    if start_price <= 0:
        return {"available": False, "reason": "Маркетинг пока не дал ценового ориентира"}

    model_class, class_label, class_note = _CLASS_MAP[segment]
    inputs = copy.deepcopy(core.DEFAULT_INPUTS)
    # Для раннего сигнала известная оценка изъятия — уже не unknown. Она не
    # является ценой права КРТ, но это обязательный денежный вход в площадку.
    # Базовая модель должна нести её, иначе LLCR, маржа и резерв входа выглядят
    # лучше проекта на миллиарды рублей. Графика платежей в источнике нет —
    # кладём её в ту же переменную приобретения как консервативный платёж входа.
    early_fixed_burden_mln = (
        _number(project.get("seizure_mln")) if project.get("early_unpublished") else 0.0
    )
    preset = copy.deepcopy(core.PROJECT_CLASS_PRESETS[model_class])
    inputs.update({key: value for key, value in preset.items() if key != "label"})
    inputs.update({
        "project_class": model_class,
        "apartment_price_th": start_price / 1000.0,
        # Встроенная коммерция первого этажа идёт за ценой квартир ЭТОЙ
        # площадки один к одному — так её объявляют все три профиля класса
        # (комфорт 350/350, бизнес 650/650, элитный 1500/1500). Пока строка
        # «Коммерция 1 этажа» приезжала нулём, это ничего не значило; как
        # только метры в ней появились, оставленное число пресета стало бы
        # ценой другого проекта: на замере ниже рынок давал 455 тыс ₽/м², а
        # коммерция продолжала продаваться по 650.
        "commercial_price_th": start_price / 1000.0,
        # Цена нежилого идёт за ценой жилья ЭТОЙ площадки, а не за ценой
        # пресета: жильё здесь ставит рынок (на Рубцовской 608,2 тыс ₽/м²
        # против 650 у профиля бизнеса), и оставленное число пресета было бы
        # ценой другого проекта. Правило одно — движковое.
        "retail_price_th_per_sqm": core.nonresidential_price_th(
            start_price / 1000.0),
        "offices_price_th_per_sqm": core.nonresidential_price_th(
            start_price / 1000.0),
        "purchase_price_mln": early_fixed_burden_mln,
        "land_rights_cost_mln": 0.0,
        "vri_required": False,
        "vri_security_cost_mln": 0.0,
        # Всё, что относится к площадке, обнуляется здесь и заполняется ниже
        # из объёмов города: оставленное умолчание пресета — это чужие метры,
        # выданные за посчитанные.
        "social_mode": "Строительство",
        "social_compensation_mln": 0.0,
        "kindergarten_places": 0.0,
        "school_places": 0.0,
        "clinic_capacity": 0.0,
        "social_dou_gba_sqm": 0.0,
        "social_school_gba_sqm": 0.0,
        "social_clinic_gba_sqm": 0.0,
        "offices_enabled": False,
        "offices_gba_sqm": 0.0,
        "offices_saleable_sqm": 0.0,
        "retail_enabled": False,
        "retail_gba_sqm": 0.0,
        "retail_saleable_sqm": 0.0,
        "above_parking_enabled": False,
        # ФОК каталог КРТ не объявляет: включает его человек, а не память
        # о прошлом проекте.
        "sports_enabled": False,
    })
    # Площадка КРТ — другой участок, и всё, что относится к участку, обязано
    # обнулиться: список этих полей один, его держит страница
    # (`TERRITORY_INPUT_KEYS`), и читается он оттуда же, откуда его читает
    # перенос ГлавАПУ. Прежде модель собиралась от умолчаний целиком, и в
    # DevelopAid приезжал чужой участок — с офисами 10 000 м² и площадью
    # прошлого проекта («в девелоп он передаёт какой-то другой участок и явно
    # не 14 га», владелец, 02.09.2026). Площадь территории — из каталога.
    from developaid_v2_form import territory_reset_value
    for key in _territory_keys(core):
        if key in inputs:
            # Чем сбрасывать — ответ один на страницу, 2.0 и КРТ: у К1, К2 и
            # расстояния это пусто (считаются сами), у признаков — ложь.
            inputs[key] = territory_reset_value(core, key, inputs[key])
    area_ha = _number(project.get("area_ha"))
    if area_ha > 0:
        inputs["site_area_ha"] = area_ha
        total_gfa = _number(project.get("total_gfa_sqm"))
        if total_gfa > 0:
            inputs["site_density_sqm_per_ha"] = round(total_gfa / area_ha, 1)
    duties = _requirements_for_model(requirements)
    duties["nonhousing_gfa_sqm"] = (
        _number(project.get("nonresidential_gfa_sqm"))
        + _number(project.get("business_gfa_sqm"))
    )
    if duties["demolition_area_sqm"] > 0:
        # Проект решения даёт площадь сносимых объектов, но не цену работ.
        # Площадь доезжает в штатное поле DevelopAid; нулевая стоимость не
        # маскируется допущением — ниже такой прогон лишается зелёного статуса.
        inputs["demolition_area_sqm"] = duties["demolition_area_sqm"]
        inputs["_demolition_source"] = {
            "value": duties["demolition_area_sqm"], "kind": "krt_decision",
            "by": f"проект решения, {duties['demolition_objects']} объектов под снос"}
    # Здания в контуре на карте НСПД — полнее перечня: решение не прочитано
    # или перечень неполон, а здания на территории есть. Ответ собран фоном и
    # читается с диска; сети внутри расчёта нет.
    from auction_search import krt_contour_objects

    contour_demolition = None
    contour_slug = str(project.get("slug") or "")
    if contour_slug and krt_contour_objects.cached(contour_slug):
        from auction_search.krt_investment_score import _cached_cadastral_buyout

        contour_view = krt_contour_objects.view(contour_slug, requirements,
                                                _cached_cadastral_buyout)
        if contour_view.get("available"):
            contour_demolition = contour_view["demolition"]
            inputs.update(krt_contour_objects.apply_demolition(inputs, contour_demolition))
            contour_buyout = contour_view.get("buyout")
            inputs.update(krt_contour_objects.apply_buyout(inputs, contour_buyout))

    tep = _empty_tep(core)
    applied_ratios, ratio_warnings = core.tep_ratios_applied(tep_ratios)
    apartment_ratios = applied_ratios["apartments"]
    own_ratios = not core.tep_ratios_changed(tep_ratios)
    saleable_of_gns = _number(apartment_ratios.get("saleable_of_gns"))
    # Жилой объём восстанавливается из площади квартир ТОЙ ЖЕ долей, которой
    # модель считает продаваемую, — и в обратную сторону. Второй доли здесь не
    # заводим: своя дала бы два ответа на «сколько квартир в жилом объёме», и
    # оба выглядели бы верными. Следствие приятное: `saleable` после этого в
    # точности равна числу города, то есть выручка стоит на его метре, а не на
    # нашем пересчёте.
    housing_from_flats = housing_gfa <= 0 and flats_named > 0 and saleable_of_gns > 0
    if housing_from_flats:
        housing_gfa = flats_named / saleable_of_gns
    # Жилой объём города делится на квартиры и встроенную коммерцию — один
    # владелец правила на модуль. Восстановленному из квартир объёму делить
    # нечего: он УЖЕ ГНС квартир.
    apartments_gns, ground_gns, ground_basis = _split_mkd(
        core, housing_gfa, flats_named, saleable_of_gns,
        restored_from_flats=housing_from_flats)
    saleable = apartments_gns * saleable_of_gns
    total_area = apartments_gns * _number(apartment_ratios.get("total_of_gns"))
    verdict = _verdict(market_report)
    # Средняя квартира объявлена в движке с ОСНОВАНИЕМ: площадку КРТ мы
    # собираем сами, значит делитель ручной сборки — 60 м² (решение владельца,
    # 03.09.2026). Прежде здесь стоял средний ПРОДАННЫЙ лот соседей — на живом
    # примере 36 м², и на 136 818 м² квартир это давало 3 800 лотов против
    # 2 280. Средний лот соседей остаётся наблюдением рынка и печатается
    # предпосылкой, но мерой нашего проекта не становится: чужая нарезка — это
    # чужой продукт, а не наш.
    lot_area, lot_basis = core.average_flat_sqm("manual")
    neighbour_lot = _number(verdict.get("sold_lot_avg"))
    # Метры Программы реновации СТРОЯТСЯ, но не продаются: это часть цены входа,
    # уплаченная метрами (владелец, 03.09.2026: «это по сути часть стоимости
    # входа в проект метрами»). Фонд реновации КРТ не торгует — он оператор КРТ
    # и проводит конкурсы на подрядные работы, а не выкупает у инвестора метры:
    # «Донские улицы», 136 910 м² каталога, ушли подрядчику за 14 млрд ₽, то
    # есть по 102 тыс ₽/м² — это цена СТРОЙКИ, а не цена метра. Значит выручки
    # за эти метры нет ни по рынку, ни по выкупу.
    #
    # ГНС и общая остаются полными — метры строят, и CAPEX за них платят; из
    # продаваемой они вычитаются. То же правило, что у переданных
    # муниципалитету метров: строятся, но не продаются.
    #
    # Объём вычитается только тогда, когда он ПРОЧИТАН и сошёлся. Прежде здесь
    # стояло `min(объём, жильё)`, и обрезка молча превращала непонятое число в
    # уверенные 100%: на Задонском проезде разбор брал 173 200 м² предельной
    # СПП вместо 15 100 м² реновации, обрезка давала 150 940 — всё жильё, — и
    # площадка выходила без рыночного продукта вовсе. Обрезка, прячущая
    # противоречие, — не проверка, а её отсутствие.
    renovation = duties.get("renovation") or {}
    renovation_area = _number(renovation.get("area_sqm"))
    renovation_note = ""
    if renovation_area > 0 and housing_gfa > 0:
        # Самопроверка полноты: решение перечисляет зоны, и сумма парных
        # площадей жилья обязана сойтись с жильём площадки. Не сошлась —
        # перечень прочитан не весь, и сумме объёмов доверять нельзя.
        checked = _number(renovation.get("housing_sqm"))
        if renovation_area > housing_gfa * 1.001:
            renovation_note = (
                f"объём реновации по решению ({_ru_number(renovation_area)} м²) больше "
                f"всего жилья площадки ({_ru_number(housing_gfa)} м²) — прочитано не то "
                "число, и вычитать по нему нельзя")
        elif checked > 0 and abs(checked - housing_gfa) > housing_gfa * 0.01:
            renovation_note = (
                f"перечень зон решения сошёлся на {_ru_number(checked)} м² жилья против "
                f"{_ru_number(housing_gfa)} м² каталога — прочитан не весь, и сумма "
                "объёмов реновации неполна")
    renovation_spp = renovation_area if not renovation_note else 0.0
    renovation_share = renovation_spp / housing_gfa if housing_gfa > 0 else 0.0
    saleable_market = saleable * (1 - renovation_share)
    tep["apartments"].update({
        "gns": apartments_gns,
        "total_area": total_area,
        "useful": saleable,
        "saleable": saleable_market,
        # Переданное городу едет тем же полем, каким уже едут метры
        # муниципалитету: второй механизм на одно явление однажды разошёлся бы
        # с первым, и обе строки выглядели бы верными.
        "transfer": saleable - saleable_market,
        "units": saleable_market / lot_area,
    })
    # Встроенная коммерция — свой продукт со своей ценой и своими долями
    # (НП и продаваемая — 90% ГНС). Пока строка была нулём, эти метры
    # продавались по цене квартир.
    #
    # Доля реновации вычитается и здесь. Город называет её долей ЖИЛЬЯ
    # площадки, а жильё — это МКД целиком: дом, уехавший Фонду, уезжает со
    # своим первым этажом. Вычитание из одних квартир оставляло бы на продаже
    # встроенную коммерцию домов, которых у нас нет: на площадке, где
    # реновации отдано ВСЁ жильё, это 6% его СПП — метры, которых инвестор не
    # получает вовсе.
    if ground_gns > 0:
        ground_ratios = applied_ratios.get("ground_commercial") or {}
        ground_saleable = ground_gns * _number(ground_ratios.get("saleable_of_gns"))
        ground_market = ground_saleable * (1 - renovation_share)
        tep["ground_commercial"].update({
            "gns": ground_gns,
            "total_area": ground_gns * _number(ground_ratios.get("total_of_gns")),
            "useful": ground_saleable,
            "saleable": ground_market,
            "transfer": ground_saleable - ground_market,
        })

    # Нежилой объём города и соцобъекты — до паркинга: места считаются от жилья,
    # но продукты очереди и ТЭП должны быть собраны целиком до прогона модели.
    # Население и нормативы считаются от ВСЕХ квартир, включая реновационные:
    # в них живут люди, и места в саду, школе и паркинге им положены так же.
    # Не продаётся — не значит не заселяется.
    programme = _programme(core, project, duties, inputs, tep, applied_ratios, saleable)

    # Места считает постановление, а не своя строка модуля (решение владельца,
    # 03.09.2026: «машиноместа конечно он должен считать по постановлениям»).
    # Здесь жила третья копия формулы — `ГНС жилья / 100`, то есть прежний
    # порядок 945-ПП и чужая база: 2118-ПП считает от ПЛОЩАДИ КВАРТИР, а не от
    # наземной площади зданий, и К1 в постоянных местах больше нет. На 136 818 м²
    # квартир разница — 1 580 мест по норме против 2 100 по старой строке.
    # Формула объявлена в движке один раз; копий у неё быть не должно.
    # Число квартир здесь известно — по средней квартире, — поэтому места
    # считаются пунктом 2 по её полосе: правка числа квартир двигает места.
    permanent, parking_basis = core.moscow_permanent_parking_by_average(
        saleable, saleable / lot_area if lot_area else 0.0)
    parking_spaces = permanent + math.ceil(permanent * PARKING_GUEST_SHARE)
    parking_gns = parking_spaces * UNDERGROUND_AREA_PER_SPACE
    tep["underground_parking"].update({
        "gns": parking_gns,
        "total_area": parking_gns,
        "units": parking_spaces,
    })
    inputs["underground_manual_spaces"] = parking_spaces
    inputs["underground_manual_gns_sqm"] = parking_gns
    inputs["underground_parking_disabled"] = False

    phasing = _phase_configuration(saleable, int(_number(inputs.get("construction_months")) or 24))
    units_total = saleable_market / lot_area
    observed_pace = _number(verdict.get("units_per_month"))
    absorption: dict[str, Any] = {"available": False}
    if observed_pace > 0:
        units_per_phase = units_total / phasing["phase_count"]
        construction_months = int(_number(inputs.get("construction_months")) or 24)
        sold_before_rve = min(units_per_phase, observed_pace * construction_months)
        share_before_rve = sold_before_rve / units_per_phase * 100 if units_per_phase else 100.0
        residual_months = math.ceil(max(0.0, units_per_phase - sold_before_rve) / observed_pace)
        inputs["share_before_rve_pct"] = share_before_rve
        inputs["residual_sales_months"] = residual_months
        absorption = {
            "available": True,
            "market_units_per_month": round(observed_pace, 1),
            "estimated_units_per_phase": round(units_per_phase),
            "sellout_months_per_phase": math.ceil(units_per_phase / observed_pace),
            "share_before_rve_pct": round(share_before_rve, 1),
            "residual_sales_months": residual_months,
            "basis": "Медианный темп ДДУ рекомендованного класса принят на одну очередь.",
        }
    bundle = core._run_authoritative_model(inputs, tep, [], phasing)
    consolidated = bundle["consolidated"]
    metrics = _snapshot(core, consolidated)
    phases = _phase_rows(bundle)
    project_llcr = _number(metrics.get("llcr_x"))
    weakest_llcr = min((row["llcr_x"] for row in phases), default=project_llcr)
    # Светофор судит проект целиком: слабейшая очередь — диагноз, а не приговор.
    # Она обслуживается кассой соседних очередей, и по ней одной хорошая
    # площадка выглядит пограничной (решение владельца, 23.08.2026).
    traffic = _traffic_light(project_llcr, _number(metrics.get("net_profit_mln")))
    known_unpriced = bool(
        duties["demolition_area_sqm"] > 0
        or duties["conditional_objects"]
        or duties["resettlement"]
        or duties["unmodelled_construction"]
        or duties["nonhousing_gfa_sqm"] > 0
    )
    burden_incomplete = bool(
        known_unpriced
        or not duties["available"]
        or (project.get("early_unpublished") and project.get("burden_complete") is not True)
    )
    if burden_incomplete and traffic["tone"] == "ok":
        traffic = {
            "tone": "warn",
            "label": "Проходит до неоценённых обязательств",
            "score": 55,
        }
    raw_entry_capacity = _goal_seek_entry_capacity(core, inputs, tep, phasing, bundle)
    entry_capacity = raw_entry_capacity
    # Goal-seek знает только посчитанные денежные строки. Когда обязательства
    # ещё не оценены, его число — НЕ «потолок входа», а лишь верхняя граница до
    # неизвестных нагрузок. Для ранней площадки из этой границы дополнительно
    # вычитаем уже известное изъятие: цена права КРТ и изъятие — разные деньги.
    if raw_entry_capacity and raw_entry_capacity.get("available") and burden_incomplete:
        gross = _number(raw_entry_capacity.get("amount_mln"))
        upper_for_right = max(0.0, gross - early_fixed_burden_mln)
        reasons = []
        if project.get("early_unpublished") and project.get("burden_complete") is not True:
            reasons.append("ранний источник не даёт полного денежного стека обязательств")
        if not duties["available"]:
            reasons.append("проект решения с обязательствами не прочитан")
        if known_unpriced:
            reasons.append("есть опубликованные, но неоценённые обязательства")
        entry_capacity = {
            "available": False,
            "reason": (
                "Точный потолок входа не публикуется: " + "; ".join(reasons)
                + ". Показана только верхняя граница до неизвестных нагрузок."
            ),
            "upper_bound_mln": round(upper_for_right, 1),
            "gross_capacity_mln": round(gross, 1),
            "known_fixed_burden_mln": round(early_fixed_burden_mln, 1),
            "target_llcr_x": TARGET_LLCR,
        }
    # Цена названа — считаем по ней. Потолок отвечает «проходит или нет», а
    # человек перед подачей заявки спрашивает, ЧТО выходит по этой цене.
    at_asking: dict[str, Any] | None = None
    asking = _number(asking_price_mln)
    if asking > 0:
        try:
            model_entry = asking + early_fixed_burden_mln
            at_asking = model_at_asking_price(core, inputs, tep, phasing, model_entry)
            if early_fixed_burden_mln > 0:
                at_asking["auction_price_mln"] = round(asking, 1)
                at_asking["known_fixed_burden_mln"] = round(early_fixed_burden_mln, 1)
                at_asking["model_entry_mln"] = round(model_entry, 1)
                at_asking["price_mln"] = round(asking, 1)
        except Exception as exc:  # noqa: BLE001
            # Отказ называется: молча пропущенный второй прогон неотличим от
            # «цены нет», а цена есть и стоит рядом на экране.
            at_asking = {"price_mln": round(asking, 1),
                         "reason": f"{type(exc).__name__}: {exc}"}
    if at_asking is not None:
        at_asking["exact_price_mln"] = asking
    capped_at_five = (
        phasing["phase_count"] == MAX_PHASES
        and saleable > TARGET_PHASE_SALEABLE_SQM * MAX_PHASES
    )

    queue_text = (
        f"объём автоматически разделён на {phasing['phase_count']} "
        f"{_queue_word(phasing['phase_count'])}"
        if phasing["enabled"] else "объём помещается в одну очередь"
    )
    text = (
        f"Маркетинг рекомендует класс «{segment}»; в модель поставлена стартовая цена "
        f"{_ru_number(start_price)} ₽/м². {queue_text.capitalize()}. "
        f"До цены входа и неоценённых обязательств модель даёт LLCR проекта "
        f"{project_llcr:.2f}x и маржу {metrics.get('margin_pct', 0):.1f}%"
        + (f"; слабейшая очередь — {weakest_llcr:.2f}x." if len(phases) > 1 else ".")
    )

    # Источник объёма называется по имени площадки: у 298 строк каталога из 580
    # карточки на krt.mos.ru нет вовсе, и подпись «объём krt.mos.ru» была бы
    # утверждением о документе, которого мы не читали.
    housing_source = ("проекта решения на mos.ru" if project.get("no_card")
                      else "krt.mos.ru")
    assumptions = [
        # Восстановленный объём называется восстановленным: «принят за ГНС»
        # рядом с числом, которого в документе нет, читается как цифра города.
        (f"Жилой объём {housing_source} не назван — восстановлен из площади квартир "
         f"{_ru_number(flats_named)} м² делением на долю продаваемой "
         f"{saleable_of_gns * 100:.1f}%: это НАШ пересчёт, а не число города. "
         if housing_from_flats else "")
        + f"Жилой объём {housing_source} {_ru_number(housing_gfa)} м² принят за ГНС; "
        f"общая площадь — {_ru_number(total_area)} м² "
        f"({_number(apartment_ratios.get('total_of_gns')) * 100:.0f}% ГНС), "
        f"продаваемая — {_ru_number(saleable)} м² "
        f"({_number(apartment_ratios.get('saleable_of_gns')) * 100:.1f}% ГНС). "
        + ("Доли — умолчание DevelopAid; правятся в карточке."
           if own_ratios else "Доли заданы вручную, а не нашей методикой."),
        f"Стартовая цена {_ru_number(start_price)} ₽/м² взята из маркетинга: {price_basis}."
        + (f" Медиана цен входа соседей — {_ru_number(entry_price)} ₽/м² — справочно, в модель не идёт."
           if entry_price > 0 and round(entry_price) != round(start_price) else ""),
        f"Себестоимость основного строительства взята из пресета «{class_label}»: "
        f"{_ru_number(preset.get('main_above_th_per_sqm'))} тыс. ₽/м² наземной и "
        f"{_ru_number(preset.get('main_under_th_per_sqm'))} тыс. ₽/м² подземной части.",
        f"Квартирография: средний продаваемый лот {_ru_number(lot_area, 1)} м²; расчётно {_ru_number(saleable / lot_area)} квартир.",
        f"Паркинг рассчитан по методике импорта DevelopAid: {_ru_number(parking_spaces)} мест по {_ru_number(UNDERGROUND_AREA_PER_SPACE)} м² ГНС; "
        f"цена места — {_ru_number(_number(preset.get('parking_price_th')) / 1000, 1)} млн ₽ из классового пресета.",
        "Рост цены принят по базовым вводным модели: 1,5% в месяц до РВЭ и 0,25% после РВЭ; "
        "для очередей дополнительно применены 8% в год к затратам и их стартовой цене.",
    ]
    social_text = "; ".join(
        f"{row['label']} — {_ru_number(row['places'])} "
        + ("пос./смену" if row["kind"] == "clinic" else "мест")
        + f", {_ru_number(row['gba_sqm'])} м² по "
        + (f"{_ru_number(row['norm_sqm_per_place'], 0)} м²/место"
           + (" норматива города для этой ёмкости" if row["norm_is_the_citys"] else " вводных модели")
           + ", ")
        + {
            "decision": "мощность по решению города",
            "norm_after_named": "мощность по нормативу: объект в решении назван, число мест нет",
            "norm": "мощность по нормативу",
        }[row["source"]]
        for row in programme["social"] if row["places"] > 0
    )
    assumptions.append(
        f"Население {_ru_number(programme['population'])} чел. по 33 м² квартир; норматив "
        + ("второй" if programme["city"]["zone_two"] else "первой")
        + " зоны Москвы"
        + (f" по району «{programme['city']['district']}»"
           if programme["city"]["district"] else " — район не назван, принята первая зона")
        + ". " + (social_text + "." if social_text else "Соцобъекты по нормативу не потребовались.")
    )
    # Чем поделён жилой объём — часть ответа, а не мелочь: от неё зависит,
    # сколько метров продаётся по цене квартир, а сколько по цене коммерции.
    if ground_basis:
        assumptions.append(
            f"Жилой объём {_ru_number(housing_gfa)} м² разделён {ground_basis}: "
            f"квартиры {_ru_number(apartments_gns)} м² ГНС, встроенная коммерция "
            f"первого этажа {_ru_number(ground_gns)} м² ГНС."
            if ground_gns > 0 else
            f"Жилой объём {_ru_number(housing_gfa)} м² весь отнесён к квартирам: "
            "встроенной коммерции документ не называет.")
    _volumes = programme.get("volumes") or {}
    if _volumes.get("taken"):
        assumptions.append(
            "Объёмы взяты из проекта решения, а не из карточки каталога: карточка "
            f"даёт нежилого {_ru_number(_volumes.get('card_nonresidential_sqm'))} м², "
            f"решение — {_ru_number(_volumes.get('nonresidential_sqm'))} м², и "
            "слагаемые решения сходятся с его же итогом, а слагаемые карточки — нет. "
            "Документ сильнее карточки."
        )
    elif _volumes.get("total_sqm"):
        assumptions.append(
            "Проект решения объявляет свои объёмы "
            f"({_ru_number(_volumes.get('total_sqm'))} м² всего), но в модель они не "
            "взяты: перечень зон прочитан не весь — его итог не сошёлся с итогом "
            "каталога. Часть, выданная за целое, хуже карточки."
        )
    assumptions.append(
        f"Нежилой объём города {_ru_number(programme['city']['nonresidential_gfa_sqm'])} м² "
        f"за вычетом соцобъектов {_ru_number(programme['social_gba_sqm'])} м² дал "
        f"{_ru_number(programme['commercial_gba_sqm'])} м² ГНС на ОСЗ и ТЦ; "
        f"общественно-деловое назначение {_ru_number(programme['offices_gba_sqm'])} м² "
        "принято офисами. Размещение объектов по очередям — умолчание модели; "
        "соцобъекты — не позже первой (ДОО) и второй (школа, поликлиника) очереди: "
        "срок ввода по условиям КРТ не раскрыт, это допущение DevelopAid."
    )
    if renovation_spp > 0:
        assumptions.append(
            f"Программа реновации — {_ru_number(renovation_spp)} м² СПП "
            f"({renovation_share * 100:.1f}% жилья площадки): метры строятся и передаются "
            f"городу, выручки не несут. Это часть ЦЕНЫ ВХОДА, уплаченная метрами, "
            f"а не убыток: Фонд реновации КРТ не торгует — он оператор КРТ и проводит "
            f"конкурсы на подрядные работы, а не выкупает у инвестора метры. "
            f"Продаваемая по рынку — {_ru_number(saleable_market)} м² квартир из "
            f"{_ru_number(saleable)} м² построенных; той же долей вычтена "
            f"встроенная коммерция первых этажей — дом уезжает Фонду со своим "
            f"первым этажом."
            + (" Всё жильё площадки — Программа реновации: девелоперского продукта "
               "здесь нет вовсе, войти можно подрядчиком."
               if renovation_share >= 0.99 else "")
        )
    elif renovation_note:
        assumptions.append(
            f"Программа реновации в решении названа, но {renovation_note}: метры "
            "продаются по рынку целиком. Это НАШ пробел чтения, а не решение "
            "города, и выручка здесь заведомо завышена."
        )
    elif (renovation or {}).get("mentioned"):
        assumptions.append(
            "Программа реновации в решении названа, но объём не указан: метры "
            "продаются по рынку целиком, потому что вычесть нечего. «Доля "
            "неизвестна» — это не «доли нет»."
        )
    assumptions.append(
        f"Число квартир — {_ru_number(saleable_market / lot_area)} лотов по средней квартире "
        f"{lot_area:g} м²: {lot_basis}."
        + (f" У соседей средний проданный лот {_ru_number(neighbour_lot, 1)} м² — "
           "это наблюдение рынка, а не мера нашей нарезки."
           if neighbour_lot > 0 else "")
    )
    assumptions.append(
        f"Машино-места: {_ru_number(parking_spaces)} ({_ru_number(permanent)} постоянных "
        f"и гостевые десятой частью) — {parking_basis}."
    )
    if absorption["available"]:
        assumptions.append(
            f"Темп рынка {_ru_number(absorption['market_units_per_month'], 1)} ДДУ/мес. принят на одну очередь: "
            f"{_ru_number(absorption['share_before_rve_pct'], 1)}% продаж до РВЭ и "
            f"{absorption['residual_sales_months']} мес. остаточных продаж."
        )
    else:
        assumptions.append(
            "Темп ДДУ в маркетинге не определён; график продаж оставлен по базовым вводным DevelopAid."
        )
    if capped_at_five:
        assumptions.append(
            "Объём превышает пять очередей по целевым 70 000 продаваемых м²; "
            "скрининг упёрся в штатный предел модели, поэтому средняя очередь крупнее цели."
        )
    exclusions = [
        (
            f"В базовый прогон включена известная оценка изъятия "
            f"{_ru_number(early_fixed_burden_mln)} млн ₽; цена права КРТ принята нулевой."
            if early_fixed_burden_mln > 0
            else "Цена приобретения / входа принята равной нулю."
        ),
        "Плата за ВРИ и оформление земельных правоотношений не включены.",
    ]
    if project.get("early_unpublished") and project.get("burden_complete") is not True:
        exclusions.append(
            "Ранний источник не даёт полного денежного стека обязательств. "
            "Поэтому точный потолок цены права не публикуется: доступна только "
            "верхняя граница до неизвестных нагрузок."
        )
    if _volumes.get("taken") and _number(_volumes.get("utility_sqm")) > 0:
        exclusions.append(
            f"Решение обязывает построить не менее {_ru_number(_volumes.get('utility_sqm'))} м² "
            "коммунального, производственного и иного назначения. Продуктом девелопера "
            "этот объём не является, и модель его не строит и не оценивает: продать его "
            "по цене ТЦ значило бы выдумать выручку, а построить бесплатно — спрятать "
            "расход. Сколько из него — подземный паркинг, который модель уже строит, "
            "решение не разделяет."
        )
    if programme["commercial_gba_sqm"] > 0 or programme["offices_gba_sqm"] > 0:
        objects = " и ".join(filter(None, (
            "ОСЗ" if programme["commercial_gba_sqm"] > 0 else "",
            "офисов" if programme["offices_gba_sqm"] > 0 else "",
        )))
        exclusions.append(
            f"Цена и себестоимость {objects} взяты базовыми вводными модели "
            f"({_ru_number(inputs.get('retail_price_th_per_sqm'))} тыс. ₽/м² продажи и "
            f"{_ru_number(inputs.get('retail_cost_th_per_sqm'))} тыс. ₽/м² ГНС): "
            "маркетинг нежилого не считался, класс продукта не подтверждён."
        )
    if programme["commercial_negative"]:
        exclusions.append(
            f"Соцобъекты {_ru_number(programme['social_gba_sqm'])} м² "
            + ("(по решению города и нормативу) " if programme["social_from_decision"]
               else "(по нормативу) ")
            + "больше всего нежилого объёма города "
            f"{_ru_number(programme['city']['nonresidential_gfa_sqm'])} м² на "
            f"{_ru_number(abs(programme['commercial_gba_sqm']))} м²: остатка на ОСЗ и ТЦ нет, "
            "и обнулять его молча нельзя — либо соцобъекты у города учтены вне нежилого "
            "назначения, либо норматив к этой площадке не применяется целиком."
        )
    if programme.get("nonresidential_from_ground"):
        # Восстановленное называется восстановленным: число города рядом с
        # нашим пересчётом читается как его собственное.
        exclusions.append(
            "Нежилой объём решение называет наземной площадью "
            f"{_ru_number(programme['city']['nonresidential_ground_sqm'])} м², а "
            "суммарной поэтажной — нет: СПП восстановлена делением на "
            f"{core.CITY_GROUND_OF_SPP} (отношение самого города, сверено на трёх "
            "его решениях) и дала "
            f"{_ru_number(programme['city']['nonresidential_gfa_sqm'])} м². "
            "Это НАШ пересчёт, а не число города."
        )
    if not programme["balance"]["total_published"]:
        exclusions.append(
            "Общий объём застройки в карточке города не опубликован: сходимость "
            "«жилое + нежилое + деловое = всего» проверить не на чем."
        )
    elif not programme["balance"]["matches"]:
        exclusions.append(
            "Слагаемые карточки города не сходятся с её же общим объёмом: "
            f"{_ru_number(programme['balance']['declared_sum_sqm'])} м² против "
            f"{_ru_number(programme['city']['total_gfa_sqm'])} м², разница "
            f"{_ru_number(programme['balance']['difference_sqm'])} м². В модель взяты слагаемые."
        )
    demolition_from_contour = contour_demolition is not None and (
        inputs.get("_demolition_source") or {}).get("kind") == "krt_contour"
    if demolition_from_contour:
        exclusions.append(
            f"Снос по контуру КРТ: {_ru_number(contour_demolition['area_sqm'], 1)} м² — "
            f"{contour_demolition['objects']} ОКС в контуре на карте НСПД "
            f"({contour_demolition['by_decision']} по решению, "
            f"{contour_demolition['assumed']} по допущению). "
            + " ".join(a.rstrip(".") + "." for a in contour_demolition["assumptions"]))
    buyout_source = inputs.get("_land_buyout_source")
    if isinstance(buyout_source, dict) and buyout_source.get("kind") == "krt_contour":
        exclusions.append(
            f"Выкуп ЗУ/ОКС у третьих лиц: {_ru_number(inputs.get('land_buyout_mln'), 1)} млн ₽ — "
            f"{buyout_source.get('by')}. Строка стоимости сделки рядом с ценой права, "
            "платится графиком покупки."
            + (f" Внимание: {buyout_source['warn']}." if buyout_source.get("warn") else ""))
    if not demolition_from_contour and duties["demolition_area_sqm"] > 0:
        exclusions.append(
            f"Проект решения требует безусловный снос {_ru_number(duties['demolition_area_sqm'], 1)} м²: "
            "площадь передана в DevelopAid, но стоимость сноса не опубликована и пока не включена в CAPEX."
        )
    if duties["conditional_objects"]:
        detail = (
            f" общей площадью {_ru_number(duties['conditional_area_sqm'], 1)} м²"
            if duties["conditional_area_sqm"] > 0 else ""
        )
        exclusions.append(
            f"По {duties['conditional_objects']} объектам{detail} решение допускает выбор «снос/реконструкция»; "
            "сценарий и его стоимость не определены."
        )
    if duties["resettlement"]:
        exclusions.append(
            "В проекте решения найдено расселение/изъятие, но стоимость обязательства не опубликована."
        )
    if duties["unmodelled_construction"]:
        exclusions.append(
            "Опубликованные дополнительные обязательства по строительству прочитаны и переданы в отчёт, "
            "но не включены в CAPEX без подтверждённых площадей/мощностей и продукта."
        )
    if not duties["available"]:
        exclusions.append(
            "Проект решения с обязательствами не прочитан; до углублённой оценки зелёный вывод считать предварительным."
        )
    if class_note:
        assumptions.append(class_note + ".")

    return {
        "available": True,
        "preliminary": True,
        "traffic_light": traffic,
        # Доли едут вместе с результатом: по ним видно, чем посчитано, и на них
        # же держится решение не сохранять чужой расчёт в общий рейтинг.
        "tep_ratios": {
            "apartments": {
                "total_of_gns": round(_number(apartment_ratios.get("total_of_gns")), 6),
                "saleable_of_gns": round(_number(apartment_ratios.get("saleable_of_gns")), 6),
                "source": apartment_ratios.get("source") or "",
            },
            "custom": not own_ratios,
            "raw": str(tep_ratios or ""),
            "warnings": ratio_warnings,
        },
        # Вводные, которыми это посчитано, едут вместе с результатом. Без них
        # «передать в DevelopAid» пришлось бы собирать модель второй раз — а
        # два сборщика на одну площадку однажды разойдутся, и обе страницы
        # будут показывать разное про один и тот же проект.
        "model_inputs": {
            "inputs": copy.deepcopy(inputs),
            "tep": copy.deepcopy(tep),
            "phasing": copy.deepcopy(phasing),
        },
        "requirements": duties,
        # Признак реновации едет ЧИСЛОМ, а не пересказом: метка на строке и
        # предпосылка в отчёте обязаны считаться одним и тем же, иначе они
        # однажды скажут про одну площадку разное.
        "renovation": {
            "spp_sqm": round(renovation_spp),
            "share": round(renovation_share, 4),
            "saleable_lost_sqm": round(saleable - saleable_market),
            "whole_site": renovation_share >= 0.99,
            "mentioned": bool((renovation or {}).get("mentioned")),
            # Чем прочитан объём и сошёлся ли он — часть ответа: «объём не
            # назван» и «мы его не поняли» на экране выглядят одинаково.
            "basis": str((renovation or {}).get("basis") or "mentioned_without_volume"),
            "zones": int((renovation or {}).get("zones") or 0),
            "not_counted_reason": renovation_note,
            "quote": str((renovation or {}).get("quote") or ""),
        },
        "programme": programme,
        "headline": traffic["label"],
        "text": text,
        "market": {
            "recommended_segment": segment,
            "model_class": model_class,
            "model_class_label": class_label,
            "start_price_rub_sqm": round(start_price),
            "market_price_rub_sqm": round(market_price) if market_price > 0 else None,
            "entry_price_rub_sqm": round(entry_price) if entry_price > 0 else None,
            "price_basis": price_basis,
        },
        "phasing": {
            "automatic": True,
            "count": phasing["phase_count"],
            "target_saleable_sqm": TARGET_PHASE_SALEABLE_SQM,
            "gap_months": PHASE_GAP_MONTHS,
            "saleable_sqm": round(saleable_market),
            "average_saleable_sqm": round(saleable_market / phasing["phase_count"]),
            "capped_at_five": capped_at_five,
            "phases": phases,
        },
        "absorption": absorption,
        "metrics": {
            **metrics,
            "project_llcr_x": round(project_llcr, 3),
            "weakest_phase_llcr_x": round(weakest_llcr, 3),
        },
        "entry_capacity": entry_capacity,
        # Модель по цене торгов: своё поле, а не подмена базового прогона.
        # Базовый считает потолок при нулевой цене, и подменить его значило бы
        # потерять ответ на «сколько эта площадка выдерживает вообще».
        "at_asking_price": at_asking,
        "assumptions": assumptions,
        "exclusions": exclusions,
        "criterion": (
            "Светофор модели проверяет положительную прибыль и LLCR проекта целиком; "
            "целевой ориентир DevelopAid — 1,20x. Это фильтр для углублённой проверки, не решение о покупке."
        ),
    }
