"""Импорт проекта из пресета: один файл вместо ручного ввода.

Пресет — это то, что собрано из ГПЗУ, ППТ, соглашений по ВРИ и МПТ и справок
по техприсоединению. Модель этих документов не знает: она знает продукты,
площади и деньги. Здесь и живёт перевод одного в другое.

Три правила, из которых всё остальное следует.

**Ничего не додумывать молча.** Пресет прямо просит `no_silent_inference`, и
это не формальность: коэффициент, применённый без ведома человека, выглядит
на экране точно так же, как цифра из документа. Поэтому каждое вычисленное
значение несёт своё происхождение (`derived`), а неизвестное остаётся `TBD` и
показывается, а не превращается в ноль.

**Не смешивать похожее.** Стадион регби — объект проекта Румянцево, его
техприсоединение проект оплачивает; СК им. Стрельцова (Торпедо) — чужой
объект, который строит продавец, и в периметре сделки его нет вовсе. Оба
называются «спортивный объект», и на этом сходство кончается.

**Считать деньги в рублях.** Модель живёт в миллионах, документы — в рублях
с копейками. Перевод делается один раз, на границе, а не в каждом месте.

Маппинг сверен с владельцем 14.08.2026 на проекте Румянцево.
"""

from __future__ import annotations

import copy
import math
import re
from typing import Any

SCHEMA_VERSIONS = {
    "developaid.project_preset.v1",
    "developaid.project_preset.v2",
    "developaid.project_preset.v3",
    # v4 добавляет то, без чего проект не считался: цены, себестоимость,
    # сроки и очереди. До неё пресет нёс только документы — планировку и
    # обязательства, — а экономику приходилось вводить руками, и «загрузить
    # проект одним файлом» кончалось на полпути.
    "developaid.project_preset.v4",
}

TBD = "TBD"

# Форма исполнения соцнагрузки, где обе формы разом. Имя должно совпадать с
# движком: расходится — режим молча не сработает.
SOCIAL_MODE_BOTH = "Строительство и компенсация"

# Коэффициенты перехода к продаваемой площади.
#
# Встроенная коммерция — методика ГлавАПУ: продаваемая равна НП, то есть 0,90
# от ГНС. Здесь пресет и калькулятор совпадают.
#
# Жильё и офисы — не методика, а согласованный ППТ Румянцева (подтверждено
# владельцем 19.08.2026). Калькулятор ГлавАПУ даёт 0,65 жилой ГНС — норматив
# «в среднем по городу»; у проекта планировки эффективнее, и по ППТ согласовано
# 0,75. Разница на Румянцеве — 22 200 м² продаваемой площади, около 7,8 млрд ₽
# выручки, поэтому число обязано быть подписано документом, а не выдавать себя
# за методику: подписанное методикой, оно молча уехало бы в другой проект.
#
# Пропорции для ручной сборки ТЭП живут отдельно — в `TEP_RATIOS` движка, и там
# у жилья стоит калькуляторные 0,65.
SALEABLE_RATIO_APARTMENTS = 0.75   # ППТ Румянцева, не норматив
SALEABLE_RATIO_COMMERCIAL = 0.90   # методика ГлавАПУ: продаваемая = НП
SALEABLE_RATIO_OFFICES = 0.678     # решение владельца: башни 110 м
# Общая к наземной — та же доля, что у соседних строк этого же файла
# (`* 0.9`). Названная, она перестаёт быть литералом в четырёх местах.
TOTAL_OF_GNS = 0.90

# Паркинг: одно постоянное место на 90 м² НП жилых зданий (НП — 90% ГНС), то
# есть на 100 м² жилой ГНС; гостевые — десятая часть. Сверено по двум выгрузкам
# штатного калькулятора ГлавАПУ от 16.08.2026; коэффициент рельсового каркаса К1
# здесь принят 1,0 — пресет локационных коэффициентов не несёт.
#
# Это зеркало калькулятора, а не норма: пресет собирает ТЭП из выгрузки города и
# обязан отдавать её же числа. Наш расчёт по 2118-ПП (площадь квартир / (33×2,1)
# × 0,8) стоит в `tep_derived_norms` и в пересчёте по параметрам исходной
# выгрузки — он про наши метры. Здесь новый порядок дал бы примерно на восьмую
# часть меньше мест, и пресет разошёлся бы с документом, из которого собран.
PARKING_GNS_PER_SPACE = 100.0
PARKING_GUEST_SHARE = 0.10
UNDERGROUND_AREA_PER_SPACE = 35.0
ABOVE_AREA_PER_SPACE = 25.0
OFFICE_SQM_PER_SPACE = 100.0

# Какие места кладутся в подземный паркинг МКД, а какие — нет. 945-ПП, п. 6.1.2:
# постоянные жителей — в гаражах в приоритетном порядке (6.1.2.1), гостевые — в
# гараже или на плоскостной парковке (6.1.2.2). Приобъектные НЕ обязаны быть в
# гараже: плоскостная парковка или сторона улицы в красных линиях УДС, до 200 м
# (6.1.2.3, 6.1.2.5.3); места остановки — до 150 м от входа и «размещаются
# дополнительно» (6.1.2.4, 6.2.3.5). Где именно они лягут — решение ППТ, а не
# норма; модель держит их вне гаража, как и выгрузка ГлавАПУ (строки 42.3 и 43).
# Ключи разбивки `tep_derived.parking` — явная карта, а не догадка по имени.
PRESET_GARAGE_PARKING_KEYS = ("residential_permanent", "residential_guest")
PRESET_ATTACHED_SUFFIX = "_onsite"
PRESET_SHORT_STOP_SUFFIX = "_short"
PARKING_PLACEMENT_BASIS = (
    "945-ПП п. 6.1.2.3–6.1.2.5: приобъектные — плоскостная парковка или сторона "
    "улицы в красных линиях УДС до 200 м, места остановки — до 150 м от входа; "
    "в подземный паркинг МКД, его метры и СМР не входят")

# Коэффициенты территории пресета → поля движка. Явная карта, а не догадка по
# имени: `k2_note`, `district` и `calculation_zone` — подписи и основания, а не
# числа норматива. К2 приходит уже выбранным (внутри ТТК или вне — решение
# выгрузки ГлавАПУ), поэтому одно число, а не два. Пределы — то, что вообще
# бывает у коэффициента: К1 0,75–1,0 (приложение 6), К2 до 1,0 (приложение 3);
# число вне них — ошибка файла, и молча ставить его в норму нельзя.
# `rent_coefficient` поля у движка нет: аренда в модели приходит суммой.
PRESET_TERRITORY_INPUTS: dict[str, tuple[str, str, float, float]] = {
    "k1_rail": ("parking_k1", "К1 — доступность рельсового каркаса", 0.75, 1.0),
    "k2_business": ("parking_k2", "К2 — деловая активность района", 0.01, 1.0),
}


def preset_parking_split(data: dict[str, Any]) -> dict[str, Any] | None:
    """Разбивка мест пресета по видам: что в гараже МКД, что вне его.

    Без разбивки ответа нет (None), и это не «приобъектных ноль»: пресет
    просто не говорит, из чего сложено его число.
    """
    derived = data.get("tep_derived") if isinstance(data.get("tep_derived"), dict) else {}
    parking = derived.get("parking") if isinstance(derived.get("parking"), dict) else None
    if not parking or _number(parking.get("residential_permanent")) is None:
        return None
    count = lambda key: int(round(_number(parking.get(key)) or 0))  # noqa: E731
    attached = {key[:-len(PRESET_ATTACHED_SUFFIX)]: count(key)
                for key in parking if key.endswith(PRESET_ATTACHED_SUFFIX)}
    short = {key[:-len(PRESET_SHORT_STOP_SUFFIX)]: count(key)
             for key in parking if key.endswith(PRESET_SHORT_STOP_SUFFIX)}
    return {"permanent": count("residential_permanent"),
            "guest": count("residential_guest"),
            "garage": sum(count(key) for key in PRESET_GARAGE_PARKING_KEYS),
            "attached": sum(attached.values()), "attached_by": attached,
            "short_stop": sum(short.values()), "short_stop_by": short,
            "basis": str(parking.get("basis") or "")}


# Средний продаваемый лот. Число квартир пресет обязан назвать сам: без него
# на странице оставалась абсолютная величина из TEP_DEFAULT (1 361,8), снятая
# с чужой продаваемой площади, — «поле, которого нет в карте записи, молча
# остаётся мусором из шаблона». Дефолт — тот же лот, что зашит в TEP_DEFAULT.
DEFAULT_LOT_AREA_SQM = 58.7

# Деньги, молчание про которые меняет результат на миллиарды. Пресет вправе их
# не задавать — цены и себестоимость документами КРТ не выдаются, — но обязан
# сказать, что не задал.
MONEY_INPUTS_ANNOUNCED = {
    "apartment_price_th": "цену квартир",
    "commercial_price_th": "цену коммерции 1 этажа",
    "parking_price_th": "цену машино-места",
    "main_above_th_per_sqm": "СМР наземной части",
    "main_under_th_per_sqm": "СМР подземной части",
    "project_start": "дату начала проекта",
    "ird_months": "срок ИРД",
    "construction_months": "срок строительства",
}


# Продукты, которые очередь вправе объявить своими метрами. Пресет пишет их
# прямо на очереди (`"offices": {...}`), а движок читает вложенный `products` —
# и всё, что стояло рядом с именем очереди, до расчёта не доезжало вовсе.
# Так «Очередь 4 · ТЦ» получала имя от пресета, а сам ТЦ — умолчание движка
# (вторая очередь): подпись и содержимое расходились молча, и заметить это
# можно было только по тому, в какой очереди дорожает себестоимость.
# Копия здесь ВЫНУЖДЕННАЯ: движок импортирует этот модуль, значит обратной
# дороги нет и `TEP_DEFAULT` отсюда не спросить. Цена копии уже заплачена —
# список отстал: ФОК завели четвёртым отдельно стоящим объектом (05.09.2026),
# сюда он не попал, и очередь, объявившая `sports` рядом с именем, отдавала
# движку только офисы, а вложенной формой не отдавала НИЧЕГО. Ровно то, о чём
# написано абзацем выше, только вторым заходом: метры молча не доезжали, а
# подпись очереди выглядела верной.
#
# Поэтому у копии есть сторож (`test_the_preset_knows_every_product`): он
# сверяет этот список с `TEP_DEFAULT` движка и падает на любом новом продукте.
# Копия, за которой следят, отличается от копии, которая расходится молча.
#
# Экземпляры объекта (`offices2` … `offices5`) стоят за своим типом — порядком
# строк ТЭП. Их число — копия `OBJECT_INSTANCES_MAX` движка под тем же сторожем.
_OBJECT_INSTANCES_MAX = 5


def _with_instances(key: str) -> tuple[str, ...]:
    return (key, *(f"{key}{number}" for number in range(2, _OBJECT_INSTANCES_MAX + 1)))


PHASE_PRODUCT_KEYS = (
    "apartments", "ground_commercial",
    *_with_instances("standalone_retail"), *_with_instances("offices"),
    *_with_instances("above_parking"), "underground_parking", "storage",
    # ФОК не дублируется — экземпляров у него нет.
    "kindergarten", "school", "clinic", "sports", "other_mandatory",
)


class PresetError(ValueError):
    """Файл не пресет или пресет непригоден. Отличается от «поля не хватает»."""


def _number(value: Any) -> float | None:
    """Число или None. `TBD` — это «неизвестно», а не ноль."""
    if value is None or value == TBD:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _mln(value: Any) -> float | None:
    rub = _number(value)
    return None if rub is None else rub / 1_000_000.0


class Field:
    """Значение вместе с его происхождением.

    Без происхождения на экране неразличимы площадь из ППТ и площадь,
    полученная умножением на коэффициент, — а решения по ним принимают разные.
    """

    __slots__ = ("value", "origin", "note", "input_key", "input_unit")

    def __init__(self, value: Any, origin: str, note: str = "") -> None:
        self.value = value
        self.origin = origin  # source | derived | assumption | tbd
        self.note = note
        # Незакрытое значение можно ввести прямо на экране проверки: документ
        # чаще есть, просто в файл его ещё не внесли, а править JSON руками
        # ради одного числа — способ его туда и не внести.
        self.input_key = ""
        self.input_unit = ""

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "origin": self.origin, "note": self.note,
                "input_key": self.input_key, "input_unit": self.input_unit}


def parse_preset(data: dict[str, Any]) -> dict[str, Any]:
    """Проверяет версию и целостность. Дальше работаем со словарём как есть."""
    if not isinstance(data, dict):
        raise PresetError("Файл не является объектом JSON")
    version = str(data.get("schema_version") or "")
    if version not in SCHEMA_VERSIONS:
        raise PresetError(
            f"Неизвестная версия пресета «{version or '—'}». "
            f"Поддерживаются: {', '.join(sorted(SCHEMA_VERSIONS))}")
    if not isinstance(data.get("planning"), dict):
        raise PresetError("В пресете нет раздела planning")
    return data


def _objects(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item.get("id") or ""): item
            for item in (data.get("planning", {}).get("objects") or [])
            if isinstance(item, dict)}


def _classification(item: dict[str, Any]) -> str:
    """Чем объект является для модели, а не как он называется."""
    return str(item.get("cost_classification") or "")


def map_tep(data: dict[str, Any]) -> tuple[dict[str, Any], list[Field]]:
    """Объекты пресета → продукты модели.

    Жилые корпуса дают квартиры и встроенную коммерцию, деловые — офисы,
    образовательный объект — школу и ДОО. Стадион, ЛОС и КНС продуктами не
    становятся: первый оплачивается деньгами, вторые входят в сети.
    """
    objects = _objects(data)
    residential_gns = commercial_gns = office_gns = retail_gns = 0.0
    office_total_area = retail_total_area = 0.0
    residential_saleable = commercial_saleable = office_saleable = retail_saleable = 0.0
    residential_saleable_explicit = commercial_saleable_explicit = False
    office_saleable_explicit = retail_saleable_explicit = False
    garage_gns = 0.0
    school_places = preschool_places = 0.0
    school_gfa = preschool_gfa = shared_education_gfa = 0.0
    notes: list[Field] = []

    for key, item in objects.items():
        if _classification(item) == "social_burden_cash":
            continue  # денежная нагрузка, не стройка проекта
        if item.get("in_deal_perimeter") is False:
            continue
        residential = _number(item.get("residential_part_m2"))
        embedded = _number(item.get("embedded_nonresidential_m2"))
        gfa = _number(item.get("gfa_m2")) or 0.0
        capacity = item.get("capacity") if isinstance(item.get("capacity"), dict) else None
        if residential is not None:
            residential_gns += residential
            commercial_gns += embedded or 0.0
            if _number(item.get("residential_saleable_m2")) is not None:
                residential_saleable += _number(item.get("residential_saleable_m2")) or 0.0
                residential_saleable_explicit = True
            if _number(item.get("embedded_nonresidential_saleable_m2")) is not None:
                commercial_saleable += _number(item.get("embedded_nonresidential_saleable_m2")) or 0.0
                commercial_saleable_explicit = True
        elif capacity:
            item_school_places = _number(capacity.get("school_places")) or 0.0
            item_preschool_places = _number(capacity.get("preschool_places")) or 0.0
            school_places += item_school_places
            preschool_places += item_preschool_places
            # A combined EDU object has to be split by capacity, as before.
            # Separate school and preschool objects already carry exact GFA;
            # redistributing their sum by places would silently change both.
            if item_school_places and not item_preschool_places:
                school_gfa += gfa
            elif item_preschool_places and not item_school_places:
                preschool_gfa += gfa
            else:
                shared_education_gfa += gfa
        elif key in {"LOS", "RP_KNS"}:
            notes.append(Field(gfa, "source",
                               f"{item.get('name')} — {_ru(gfa)} м² отнесены к наружным сетям"))
        elif "гараж" in str(item.get("name", "")).lower():
            garage_gns += gfa
        else:
            product_type = str(item.get("product_type") or "").strip().lower()
            item_name = str(item.get("name") or "").strip().lower()
            if (product_type in {"shopping_center", "standalone_retail", "retail"}
                    or "торгов" in item_name or item_name.startswith("тц")):
                retail_gns += gfa
                retail_total_area += _number(item.get("total_area_m2")) or gfa
                if _number(item.get("saleable_m2")) is not None:
                    retail_saleable += _number(item.get("saleable_m2")) or 0.0
                    retail_saleable_explicit = True
                continue
            office_gns += gfa
            office_total_area += _number(item.get("total_area_m2")) or gfa
            if _number(item.get("saleable_m2")) is not None:
                office_saleable += _number(item.get("saleable_m2")) or 0.0
                office_saleable_explicit = True

    canonical = data.get("canonical_tep") if isinstance(data.get("canonical_tep"), dict) else {}
    canonical_products = (canonical.get("products") or {}) if isinstance(
        canonical.get("products"), dict) else {}
    canonical_apartments = canonical_products.get("apartments") or {}
    canonical_offices = canonical_products.get("offices") or {}
    canonical_apartment_saleable = _number(canonical_apartments.get("saleable_m2"))
    canonical_office_saleable = _number(canonical_offices.get("saleable_m2"))

    # A project-level saleable input is canonical and must not be copied into
    # every object/queue merely so the importer can see it.  The queue shares
    # split this one total later.  Foreign project ratios remain only the legacy
    # fallback for old presets that carry neither object nor canonical totals.
    apartments = (residential_saleable if residential_saleable_explicit
                  else canonical_apartment_saleable
                  if canonical_apartment_saleable is not None
                  else residential_gns * SALEABLE_RATIO_APARTMENTS)
    commercial = (commercial_saleable if commercial_saleable_explicit
                  else commercial_gns * SALEABLE_RATIO_COMMERCIAL)
    offices = (office_saleable if office_saleable_explicit
               else canonical_office_saleable
               if canonical_office_saleable is not None
               else office_gns * SALEABLE_RATIO_OFFICES)
    retail = retail_saleable if retail_saleable_explicit else retail_gns * 0.564
    # Потребность в машино-местах — у жилья и у офисов своя, и отдельно
    # стоящий гараж её закрывает: под землю уходит только остаток. Прежде
    # подземный паркинг считался от одних квартир, офисные места не
    # учитывались вовсе, а гараж стоял рядом продуктом и ничего не убавлял.
    import_rules = data.get("import_rules") if isinstance(data.get("import_rules"), dict) else {}
    derive_parking = import_rules.get("derive_parking_from_tep", True) is not False
    permanent = math.ceil(residential_gns / PARKING_GNS_PER_SPACE) if derive_parking else 0
    guest = math.ceil(permanent * PARKING_GUEST_SHARE) if derive_parking else 0
    office_spaces = math.ceil(offices / OFFICE_SQM_PER_SPACE) if derive_parking and offices else 0
    above = math.ceil(garage_gns / ABOVE_AREA_PER_SPACE) if garage_gns else 0
    underground = max(0, permanent + guest + office_spaces - above)
    planning = data.get("planning") if isinstance(data.get("planning"), dict) else {}
    underground_plan = (planning.get("underground") or {}) if isinstance(
        planning.get("underground"), dict) else {}
    # Absolute queue TEP is more authoritative than an older project-level
    # parking assumption.  Rumyantsevo, for example, still carries a draft
    # 1,510-space envelope in planning.underground, while its two approved
    # queue rows contain 1,236 + 1,289 = 2,525 spaces.  Nagatino has no
    # absolute parking rows, so its project calculation remains the source.
    phase_parking_rows = []
    phasing = data.get("phasing") if isinstance(data.get("phasing"), dict) else {}
    for phase in phasing.get("phases") or []:
        # Тот же читатель, что у очередей модели (`map_phasing`): у Нагатино
        # строка паркинга лежит рядом с именем очереди, а не в `products`, и
        # здесь её не видели — проверять гараж было бы не на чем.
        row = _phase_products(phase).get("underground_parking") if isinstance(phase, dict) else None
        if isinstance(row, dict):
            phase_parking_rows.append(row)
    phase_spaces = sum((_number(row.get("units")) or 0.0) for row in phase_parking_rows)
    phase_area = sum((_number(row.get("gns"))
                      if _number(row.get("gns")) is not None
                      else _number(row.get("total_area")) or 0.0)
                     for row in phase_parking_rows)
    has_phase_parking = bool(phase_parking_rows and (phase_spaces > 0 or phase_area > 0))
    explicit_underground_spaces = (phase_spaces if has_phase_parking
                                   else _number(underground_plan.get("spaces")))
    explicit_underground_area = (phase_area if has_phase_parking and phase_area > 0
                                 else _number(underground_plan.get("area_m2")))
    if explicit_underground_spaces is not None:
        underground = int(round(explicit_underground_spaces))
    split = preset_parking_split(data)
    if split and explicit_underground_spaces is not None and underground != split["garage"]:
        # Пресет назвал, из чего сложены места, — и его гараж с этим не сходится.
        # Чинить молча нечем: как разложить лишнее по очередям, документ не
        # говорит. Отказ называет разницу и её виды.
        extra = underground - split["garage"]
        raise PresetError(
            f"Подземный паркинг МКД в пресете — {underground} мест, а по разбивке "
            f"tep_derived.parking в гараж идут {split['garage']} "
            f"({split['permanent']} постоянных + {split['guest']} гостевых); разница {extra}. "
            f"Приобъектные ({split['attached']}) и места остановки ({split['short_stop']}) "
            f"в подземный паркинг не кладутся — {PARKING_PLACEMENT_BASIS}.")
    underground_area = (explicit_underground_area if explicit_underground_area is not None
                        else underground * UNDERGROUND_AREA_PER_SPACE)

    tep_derived = data.get("tep_derived") if isinstance(data.get("tep_derived"), dict) else {}
    lot_area = (_number(underground_plan.get("average_lot_m2"))
                or _number(tep_derived.get("average_lot_m2"))
                or DEFAULT_LOT_AREA_SQM)
    apartment_units = apartments / lot_area if lot_area > 0 else 0.0
    guest_declared = _number(underground_plan.get("guest_spaces"))
    # Общая доля площадей образования делится между школой и садиком по местам:
    # число одно на оба объекта, и разнести его надо тем же, чем они меряются.
    education_places = max(1.0, school_places + preschool_places)
    school_gns = school_gfa + shared_education_gfa * school_places / education_places
    preschool_gns = preschool_gfa + shared_education_gfa * preschool_places / education_places

    tep = {
        "apartments": {"gns": residential_gns, "saleable": apartments,
                       "total_area": residential_gns * 0.9, "useful": apartments,
                       "units": apartment_units},
        "ground_commercial": {"gns": commercial_gns, "saleable": commercial,
                              "total_area": commercial_gns * 0.9, "useful": commercial},
        "offices": {"gns": office_gns, "saleable": offices,
                    "total_area": office_total_area, "useful": offices},
        "standalone_retail": {"gns": retail_gns, "saleable": retail,
                              "total_area": retail_total_area, "useful": retail},
        "underground_parking": {"gns": underground_area,
                                "units": underground, "saleable": 0.0,
                                # Гостевые места строятся, но не продаются:
                                # без явного числа движок выводит их из
                                # норматива, а пресет знает точное.
                                **({"guest_units": int(round(guest_declared))}
                                   if guest_declared is not None else {})},
        "above_parking": {"gns": garage_gns, "units": above, "saleable": 0.0},
        # Решение о КРТ задаёт площадь соцобъекта «в габаритах наружных стен»,
        # то есть НАЗЕМНУЮ, — она и есть ГНС, а общая считается от неё, как у
        # соседних строк. Прежде число документа стояло в «общей», и ГНС строки
        # оставалась нулём: страница считала её сама (22 220 / 0,9 = 24 689) и
        # расходилась с пресетом на 11%, а сумма ГНС переставала сходиться с
        # ППТ — те самые 443 700 м², по которым пресет и сверяют.
        "school": {"units": school_places, "gns": school_gns,
                   "total_area": school_gns * TOTAL_OF_GNS},
        "kindergarten": {"units": preschool_places, "gns": preschool_gns,
                         "total_area": preschool_gns * TOTAL_OF_GNS},
    }

    notes.extend([
        Field(apartments, "source" if residential_saleable_explicit else
              "assumption" if canonical_apartment_saleable is not None else "derived",
              (f"квартиры — {_ru(apartments)} м² заданы объектами пресета"
               if residential_saleable_explicit else
               f"квартиры — {_ru(apartments)} м² заданы один раз в каноническом ТЭП проекта"
               if canonical_apartment_saleable is not None else
               f"квартиры — {_ru(residential_gns)} м² жилой части × {SALEABLE_RATIO_APARTMENTS} "
               f"по согласованному ППТ; норматив калькулятора ГлавАПУ — 0,65, "
               f"то есть {_ru(residential_gns * 0.65)} м²")),
        Field(commercial, "source" if commercial_saleable_explicit else "derived",
              (f"встроенная коммерция — {_ru(commercial)} м² заданы объектами пресета"
               if commercial_saleable_explicit else
               f"встроенная коммерция — {_ru(commercial_gns)} м² × {SALEABLE_RATIO_COMMERCIAL}")),
        Field(offices, "source" if office_saleable_explicit else
              "assumption" if canonical_office_saleable is not None else "derived",
              (f"офисы — {_ru(offices)} м² заданы объектами пресета"
               if office_saleable_explicit else
               f"офисы — {_ru(offices)} м² заданы один раз в каноническом ТЭП проекта"
               if canonical_office_saleable is not None else
               f"офисы — {_ru(office_gns)} м² × {SALEABLE_RATIO_OFFICES} (полезная по соглашению МПТ)")),
        Field(retail, "source" if retail_saleable_explicit else "derived",
              (f"ТЦ / коммерция ОСЗ — {_ru(retail)} м² заданы объектами пресета"
               if retail_saleable_explicit else
               f"ТЦ / коммерция ОСЗ — {_ru(retail_gns)} м² × 0,564")),
    ])
    if explicit_underground_spaces is not None:
        notes.append(Field(
            underground, "source",
            f"подземный паркинг — {underground} мест, {_ru(underground_area)} м² "
            + ("агрегированы из ТЭП очередей" if has_phase_parking
               else "заданы расчётом проекта")))
    elif derive_parking:
        notes.append(Field(
            underground, "derived",
            f"подземный паркинг — потребность {permanent + guest + office_spaces} мест "
            f"({permanent} постоянных + {guest} гостевых жилья"
            + (f" + {office_spaces} офисных" if office_spaces else "")
            + (f") минус гараж {above}" if above else ")")
            + f" = {underground}, {_ru(underground * UNDERGROUND_AREA_PER_SPACE)} м²"))
    else:
        notes.append(Field(TBD, "tbd",
                           "паркинг не рассчитан: пресет запрещает выводить его без исходных данных"))
    if split:
        # Места вне гаража — своей строкой и со своим источником: без неё общее
        # «машино-мест N» документа читается как размер подземного паркинга.
        def by_kind(parts: dict[str, int]) -> str:
            labels = {"residential": "жильё", "ground_commercial": "встроенная коммерция",
                      "office": "офисы", "retail": "ТЦ"}
            return ", ".join(f"{labels.get(key, key)} {value}" for key, value in parts.items() if value)
        notes.append(Field(
            split["garage"], "source",
            f"подземный паркинг МКД — {split['garage']} мест: {split['permanent']} постоянных "
            f"+ {split['guest']} гостевых (tep_derived.parking)"))
        if split["attached"] or split["short_stop"]:
            notes.append(Field(
                split["attached"] + split["short_stop"], "source",
                f"вне подземного паркинга — {split['attached']} приобъектных ({by_kind(split['attached_by'])})"
                f" и {split['short_stop']} мест остановки ({by_kind(split['short_stop_by'])}), "
                f"tep_derived.parking; {PARKING_PLACEMENT_BASIS}"))
    if above:
        notes.append(Field(above, "derived",
                           f"наземный гараж — {_ru(garage_gns)} м² ÷ {ABOVE_AREA_PER_SPACE:.0f} м²/место, "
                           "закрывает часть потребности"))
    return tep, notes


def _ru_k(value: float) -> str:
    """Коэффициент с запятой: «0,75», а не «1» разрядного формата."""
    return f"{value:g}".replace(".", ",")


def map_territory(data: dict[str, Any]) -> tuple[dict[str, Any], list[Field]]:
    """К1 и К2 приобъектной парковки — из `territory_coefficients` пресета.

    Без них пустые поля дают норме верхний край К1 = К2 = 1, то есть максимум
    мест: у офиса МФОЦ Нагатино это 2 778 мест против ~1 042 по выгрузке
    ГлавАПУ (0,75 × 0,5). Поле — то же, куда кладёт коэффициенты импорт
    выгрузки ГлавАПУ, так что движок, страница и книга читают одно решение.
    """
    raw = data.get("territory_coefficients")
    if not isinstance(raw, dict):
        return {}, []
    source = str(raw.get("source") or "").strip() or "пресет, territory_coefficients"
    inputs: dict[str, Any] = {}
    notes: list[Field] = []
    for key, (field, label, low, high) in PRESET_TERRITORY_INPUTS.items():
        if key not in raw:
            continue
        value = _number(raw.get(key))
        if value is None or not (low <= value <= high):
            # Неверное число не подменяется верхним краем молча: норма
            # возьмёт край сама и назовёт его, а здесь называется причина.
            notes.append(Field(TBD, "tbd",
                               f"{label}: в пресете «{raw.get(key)}» — вне пределов "
                               f"{_ru_k(low)}–{_ru_k(high)}, не перенесено; норма возьмёт верхний край"))
            continue
        inputs[field] = value
        suffix = f" ({raw['k2_note']})" if key == "k2_business" and raw.get("k2_note") else ""
        notes.append(Field(value, "source", f"{label} — {_ru_k(value)}{suffix}; {source}"))
    return inputs, notes


def map_inputs(data: dict[str, Any], tep: dict[str, Any]) -> tuple[dict[str, Any], list[Field]]:
    """Деньги и режимы: ВРИ, соцнагрузка, сети.

    Плата за ВРИ приходит посчитанной — с учётом льготы МПТ и уже сделанного
    платежа. Свой расчёт движка здесь выключается: пересчитав по методике, он
    получил бы другое число и молча заменил бы им документ.
    """
    notes: list[Field] = []
    inputs: dict[str, Any] = {}

    vri = data.get("vri") if isinstance(data.get("vri"), dict) else {}
    remaining = _mln(vri.get("remaining_cash_out_after_confirmed_payment_rub"))
    if remaining is None:
        remaining = _mln(vri.get("residual_principal_rub"))
    if remaining is not None:
        inputs["land_rights_cost_mln"] = remaining
        # Признак ВРИ не ставится: плату решает сумма (`vri_payment_active`).
        paid = _mln((vri.get("confirmed_payments") or [{}])[0].get("amount_rub")) if vri.get("confirmed_payments") else None
        notes.append(Field(remaining, "source",
                           "плата за ВРИ — остаток к оплате по соглашению"
                           + (f", уже уплачено {paid:,.1f} млн ₽" if paid else "")))

    cash_burden = 0.0
    for item in _objects(data).values():
        if _classification(item) != "social_burden_cash":
            continue
        amount = _mln(item.get("social_burden_cash_rub"))
        if amount is None:
            # Незакрытое поле дожидается числа на экране проверки, а не в
            # тексте файла: документ обычно есть, просто его ещё не внесли.
            field = Field(TBD, "tbd",
                          f"{item.get('name')} — денежная соцнагрузка не задана в пресете")
            field.note += ". Введите сумму, если обязательство известно"
            notes.append(field)
            notes[-1].input_key = "social_compensation_mln"
            notes[-1].input_unit = "млн ₽"
        else:
            cash_burden += amount
    if cash_burden:
        # Проект может и строить, и платить: школа с садиком строятся, а за
        # спортивный объект платят деньгами. Режим «Денежная компенсация» тут
        # отменил бы стройку целиком — расход добавился бы, а прибыль выросла.
        builds = any(float(tep.get(key, {}).get("units") or 0) > 0
                     for key in ("school", "kindergarten", "clinic"))
        inputs["social_mode"] = SOCIAL_MODE_BOTH if builds else "Денежная компенсация"
        inputs["social_compensation_mln"] = cash_burden
        notes.append(Field(cash_burden, "source",
                           "денежная социальная нагрузка"
                           + (" — вместе со стройкой соцобъектов" if builds else "")))
    due = str((data.get("social_infrastructure") or {}).get("rugby_stadium", {}).get("due_date")
              or "").strip() if isinstance(data.get("social_infrastructure"), dict) else ""
    if due:
        inputs["social_comp_date"] = due
        notes.append(Field(due, "source", f"срок денежной соцнагрузки — {due}"))

    tp = data.get("tp") if isinstance(data.get("tp"), dict) else {}
    tp_rub = _number(tp.get("planned_payments_project_perimeter_rub"))
    if tp_rub is None:
        tp_rub = _number(tp.get("planned_payments_rub"))
    if tp_rub is not None:
        gns = sum(float(row.get("gns") or 0.0) for row in tep.values())
        if gns > 0:
            inputs["utilities_th_per_sqm"] = tp_rub / gns / 1000.0
            notes.append(Field(tp_rub / 1_000_000.0, "source",
                               f"техприсоединение — {tp_rub / 1e6:,.1f} млн ₽ по договорам "
                               f"вместо удельной ставки ({tp_rub / gns / 1000:.3f} тыс ₽/м² ГНС)"))
        excluded = _number(tp.get("excluded_rugby_tp_rub"))
        if excluded:
            notes.append(Field(excluded / 1_000_000.0, "source",
                               f"из потребности исключено {excluded / 1e6:,.1f} млн ₽ — "
                               "техприсоединение объекта, который проект не строит"))

    territory_inputs, territory_notes = map_territory(data)
    inputs.update(territory_inputs)
    notes.extend(territory_notes)

    if tep.get("offices", {}).get("gns"):
        inputs["offices_enabled"] = True
        inputs["offices_gba_sqm"] = tep["offices"]["gns"]
        inputs["offices_saleable_sqm"] = tep["offices"]["saleable"]
    if tep.get("standalone_retail", {}).get("gns"):
        inputs["retail_enabled"] = True
        inputs["retail_gba_sqm"] = tep["standalone_retail"]["gns"]
        inputs["retail_saleable_sqm"] = tep["standalone_retail"]["saleable"]
    if tep.get("above_parking", {}).get("units"):
        inputs["above_parking_enabled"] = True
        inputs["above_parking_spaces"] = tep["above_parking"]["units"]
        inputs["above_parking_area_per_space_sqm"] = ABOVE_AREA_PER_SPACE
    underground = tep.get("underground_parking", {})
    if underground.get("units"):
        inputs["underground_manual_spaces"] = underground["units"]
        inputs["underground_manual_gns_sqm"] = underground["gns"]
    inputs["school_places"] = tep.get("school", {}).get("units", 0.0)
    inputs["kindergarten_places"] = tep.get("kindergarten", {}).get("units", 0.0)
    inputs["social_school_gba_sqm"] = tep.get("school", {}).get("total_area", 0.0)
    inputs["social_dou_gba_sqm"] = tep.get("kindergarten", {}).get("total_area", 0.0)
    # Метры соцобъектов пресет берёт из документов лота — это ТРЕБОВАНИЕ города,
    # а не норматив, и они не совпадают: школа на Варшавском ш. — 22 220 м² на
    # 1 000 мест (22,22 м²/место против 15 по РНГП). Без признака площадь
    # считалась бы нормативом, и требование терялось бы молча.
    import main_legacy as core  # локально: движок импортирует этот модуль

    core.declare_social_requirement(inputs)
    return inputs, notes


def reference_blocks(data: dict[str, Any]) -> list[dict[str, Any]]:
    """То, что в расчёт не идёт, но должно быть видно.

    Внешний объект МПТ даёт проекту льготу по ВРИ и ни рубля CAPEX. Убрать его
    совсем нельзя: льгота в три с половиной миллиарда объясняется именно им.
    """
    blocks: list[dict[str, Any]] = []
    torpedo = ((data.get("mpt") or {}).get("torpedo") or {}) if isinstance(data.get("mpt"), dict) else {}
    if torpedo:
        blocks.append({
            "title": str(torpedo.get("name") or "Внешний объект МПТ"),
            "capex_in_project": 0.0,
            "rows": [
                ("Строит и финансирует", str(torpedo.get("built_and_funded_by") or "—")),
                ("Что даёт проекту", str(torpedo.get("benefit_to_project") or "—")),
                ("Предельная льгота по ВРИ, млн ₽", _mln(torpedo.get("max_vri_benefit_rub"))),
                ("Минимальная площадь, м²", _number(torpedo.get("minimum_area_m2"))),
            ],
        })
    for item in _objects(data).values():
        if _classification(item) != "social_burden_cash":
            continue
        blocks.append({
            "title": str(item.get("name") or "Денежная социальная нагрузка"),
            "capex_in_project": 0.0,
            "rows": [
                ("Площадь по ППТ, м² (справочно)", _number(item.get("gfa_m2"))),
                ("Денежное обязательство, млн ₽", _mln(item.get("social_burden_cash_rub")) or TBD),
                ("Строительство в CAPEX проекта", "нет"),
            ],
        })
    return blocks


def open_items(data: dict[str, Any]) -> list[str]:
    """Всё, что пресет сам объявил незакрытым, плюс наши TBD."""
    items: list[str] = []
    # Верхнеуровневые — то, что автор пресета знает про проект целиком: чего
    # не хватает, что не подтверждено документом, что посчитано на глазок.
    items.extend(str(x) for x in (data.get("open_items") or []))
    tp = data.get("tp") if isinstance(data.get("tp"), dict) else {}
    items.extend(str(x) for x in (tp.get("open_items") or []))
    settings = data.get("construction_cost_settings")
    if isinstance(settings, dict):
        items.extend(str(x) for x in (settings.get("open_items") or []))
    for item in _objects(data).values():
        for requirement in (item.get("cost_settings", {}) or {}).get("special_requirements", []) or []:
            if _number(requirement.get("incremental_capex_rub")) is None:
                items.append(
                    f"{item.get('name')}: {requirement.get('type')} на "
                    f"{requirement.get('capacity_people')} чел. — стоимость не определена")
        if (item.get("cost_settings", {}) or {}).get("underground_gba_m2") == TBD:
            items.append(f"{item.get('name')}: подземная площадь не определена")
    return items


def cost_multipliers(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Множители себестоимости по объектам — предпосылки, а не данные.

    Глобальные умолчания сервиса они не меняют: пресет прямо это запрещает, и
    правильно — иначе один проект переписал бы ставки всем остальным.
    """
    out: list[dict[str, Any]] = []
    for item in _objects(data).values():
        settings = item.get("cost_settings") if isinstance(item.get("cost_settings"), dict) else None
        if not settings:
            continue
        multiplier = _number(settings.get("hard_cost_multiplier"))
        if multiplier is None:
            continue
        out.append({
            "object": str(item.get("name") or item.get("id")),
            "multiplier": multiplier,
            "status": str(settings.get("multiplier_status") or "assumption"),
            "applies_to": "строительная себестоимость",
        })
    return out


def map_economics(data: dict[str, Any]) -> tuple[dict[str, Any], list[Field]]:
    """Цены, себестоимость и сроки — то, чего в документах нет.

    ППТ и соглашения говорят про площади и обязательства; сколько метр стоит
    и за сколько продаётся — предпосылки аналитика. Поэтому они приходят
    отдельным разделом и помечаются иначе: не «из документа», а «предпосылка»,
    и каждая несёт, откуда взялась.
    """
    economics = data.get("economics")
    if not isinstance(economics, dict):
        return {}, []
    inputs: dict[str, Any] = {}
    notes: list[Field] = []
    known = {
        "purchase_price_mln": "цена приобретения / цена права КРТ",
        "apartment_price_th": "цена квартир",
        "commercial_price_th": "цена коммерции 1 этажа",
        "parking_price_th": "цена машино-места",
        "storage_price_th": "цена кладовой",
        "offices_price_th_per_sqm": "цена офисов",
        "retail_price_th_per_sqm": "цена ТЦ / коммерции ОСЗ",
        "above_parking_price_mln_per_space": "цена места в гараже",
        "main_above_th_per_sqm": "СМР наземной части",
        "main_under_th_per_sqm": "СМР подземной части",
        "offices_cost_th_per_sqm": "себестоимость офисов",
        "retail_cost_th_per_sqm": "себестоимость ТЦ / коммерции ОСЗ",
        # Себестоимость места соцобъекта — это миллиарды, а объявить её пресету
        # было негде: ключей не было в карте, и заданное в файле молча
        # пропадало. ДОО и СОШ считались по умолчаниям 2,75 и 3 млн ₽/место.
        "kindergarten_cost_mln_per_place": "себестоимость места ДОО",
        "school_cost_mln_per_place": "себестоимость места СОШ",
        "clinic_cost_mln_per_unit": "себестоимость мощности поликлиники",
        "demolition_area_sqm": "площадь сносимого",
        "demolition_cost_th_per_sqm": "стоимость сноса",
        "resettlement_cost_mln": "расселение",
        "land_buyout_mln": "выкуп ЗУ/ОКС у третьих лиц",
        "ird_months": "срок ИРД",
        "construction_months": "срок строительства",
        "share_before_rve_pct": "доля продаж до РВЭ",
        "project_start": "начало проекта",
        "social_comp_date": "дата денежной соцнагрузки",
    }
    for key, label in known.items():
        raw = economics.get(key)
        if raw is None or raw == TBD:
            if key in economics:
                notes.append(Field(TBD, "tbd", f"{label} — не задана в пресете"))
            continue
        value = raw if key in ("project_start", "social_comp_date") else _number(raw)
        if value is None:
            continue
        inputs[key] = value
        origin = str((economics.get("origins") or {}).get(key) or "assumption")
        notes.append(Field(value, origin if origin in ("source", "assumption") else "assumption",
                           f"{label} — {value}"
                           + (" (предпосылка, не из документа)" if origin != "source" else "")))
    return inputs, notes


CADASTRAL_RE = re.compile(r"(?<!\d)(\d{2}:\d{2}:\d{6,8}:\d+)(?!\d)")


def _ru(value: float) -> str:
    """Число разрядами через пробел: «222 000», а не «222,000» — запятая в
    русской записи читается как десятичная."""
    return f"{value:,.0f}".replace(",", "\u00a0")


def cadastral_numbers(preset: dict[str, Any]) -> list[str]:
    """Кадастровые номера проекта — списком, без домысливания диапазона.

    Запись «77:17:0110504:18151–18171» — сокращение человека, а не номер:
    НСПД знает номера, а не тире между ними, и раскрывать диапазон самим
    значит выдумать двадцать участков, которых, может быть, уже нет. Берём
    только то, что перечислено явно: сначала список, потом строка через
    запятую. Пресет несёт их и в `project`, и в `land` — читаем оба, порядок
    сохраняем, повторы убираем.
    """
    found: list[str] = []
    seen: set[str] = set()
    sources: list[Any] = []
    for section in ("project", "land"):
        block = preset.get(section)
        if not isinstance(block, dict):
            continue
        sources.extend([
            block.get("cadastral_numbers"),
            block.get("cadastral_numbers_input"),
            block.get("cadastral_numbers_csv"),
        ])
    for source in sources:
        if isinstance(source, list):
            text = " ".join(str(item) for item in source)
        elif isinstance(source, str):
            text = source
        else:
            continue
        for number in CADASTRAL_RE.findall(text):
            if number not in seen:
                seen.add(number)
                found.append(number)
    return found


def _phase_products(item: dict[str, Any]) -> dict[str, Any]:
    """Метры очереди: и объявленные рядом с именем, и вложенные в `products`.

    Вложенная форма сильнее: если пресет написал продукт обоими способами,
    победит тот, который писали позже и осознанно.
    """
    products: dict[str, Any] = {}
    for key in PHASE_PRODUCT_KEYS:
        value = item.get(key)
        if isinstance(value, dict):
            products[key] = copy.deepcopy(value)
    nested = item.get("products")
    if isinstance(nested, dict):
        for key, value in nested.items():
            if key in PHASE_PRODUCT_KEYS and isinstance(value, dict):
                products[key] = copy.deepcopy(value)
    return products


def map_phasing(data: dict[str, Any]) -> tuple[dict[str, Any], list[Field]]:
    """Очереди: сколько, чем и с каким шагом.

    Очередь — не удобство финансирования, а ёмкость спроса: 166 500 м² квартир
    одной очередью требуют 65 продаж в месяц три с половиной года подряд, и
    столько рынок не берёт.
    """
    phasing = data.get("phasing")
    if not isinstance(phasing, dict) or not phasing.get("enabled"):
        return {}, []
    phases = [item for item in (phasing.get("phases") or []) if isinstance(item, dict)]
    if len(phases) < 2:
        return {}, []
    gap = int(_number(phasing.get("phase_gap_months")) or 12)
    out = {
        "enabled": True, "mode": "phased", "user_enabled": True,
        "phase_count": min(4, len(phases)), "phase_gap_months": gap,
        "phases": [{
            "name": str(item.get("name") or f"О{index + 1}"),
            "start_offset_months": int(_number(item.get("start_offset_months"))
                                       or index * gap),
            "construction_months": int(_number(item.get("construction_months")) or 24),
            **({"products": _phase_products(item)} if _phase_products(item) else {}),
            **({"preparation_scope": copy.deepcopy(item["preparation_scope"])}
               if isinstance(item.get("preparation_scope"), dict) else {}),
        } for index, item in enumerate(phases[:4])],
    }
    products = phasing.get("products")
    if isinstance(products, dict):
        out["products"] = copy.deepcopy(products)
    strategy = str(phasing.get("financing_strategy") or "").strip().lower()
    if strategy not in {"independent", "unified_project_cash"}:
        strategy = "independent"
    out["financing_strategy"] = strategy
    # Keep the object registry and allocation settings together with the
    # phases. Dropping `social_objects` made the engine rebuild school and
    # preschool from defaults and assign them to unrelated queues.
    for key in ("shared_cash", "shared_allocation", "discrete"):
        value = phasing.get(key)
        if isinstance(value, dict):
            out[key] = copy.deepcopy(value)
    social_objects = phasing.get("social_objects")
    if isinstance(social_objects, list):
        out["social_objects"] = copy.deepcopy(social_objects)
    notes = [Field(len(out["phases"]), "assumption",
                   "очереди: " + ", ".join(
                       f"{item['name']} через {item['start_offset_months']} мес., "
                       f"стройка {item['construction_months']} мес."
                       for item in out["phases"]))]
    return out, notes


def valid_auction_purchase_price(value: Any) -> bool:
    import math
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def auction_purchase_requires_manual(preset: dict[str, Any]) -> bool:
    """Only a currently verified, explicitly populated auction price can carry into the model."""
    auction = preset.get("auction_import")
    if not isinstance(auction, dict):
        return False
    filled = auction.get("filled_inputs")
    econ = preset.get("economics") or {}
    price = filled.get("purchase_price_mln") if isinstance(filled, dict) else None
    return not (auction.get("price_basis") == "current_price_rub"
                and valid_auction_purchase_price(price)
                and isinstance(econ, dict) and econ.get("purchase_price_mln") == price
                and (econ.get("origins") or {}).get("purchase_price_mln") == "source")


def build_preview(data: dict[str, Any]) -> dict[str, Any]:
    """Что получится, если применить. Ничего не меняет."""
    preset = parse_preset(data)
    tep, tep_notes = map_tep(preset)
    inputs, input_notes = map_inputs(preset, tep)
    economics, economics_notes = map_economics(preset)
    # Предпосылки поверх документов, а не вместо: цена метра документом не
    # задаётся, но и площадь из ППТ ею не перебивается.
    inputs.update(economics)
    auction_manual_price = auction_purchase_requires_manual(preset)
    if auction_manual_price:
        inputs.pop("purchase_price_mln", None)
        economics_notes = [note for note in economics_notes
                           if not note.note.startswith("цена приобретения / цена права КРТ")]
        note = Field(TBD, "tbd", "Текущая цена входа не подтверждена. Укажите цену для расчёта вручную")
        note.input_key, note.input_unit = "purchase_price_mln", "млн ₽"
        economics_notes.append(note)
    # Незаявленная экономика — не «ноль» и не «как обычно», а умолчание движка,
    # и на экране оно неотличимо от посчитанного. Пресет КРТ Нагатино объявлял
    # площади и обязательства, но ни одной цены и ни одной ставки: квартиры
    # уходили в расчёт по 350 тыс ₽/м², СМР по 110, место ДОО по 2,75 млн и
    # место СОШ по 3 млн — соцобъекты стоили 3 962 млн вместо 8 189, и отчёт
    # выглядел безупречно. Молчание про умолчание — та же потеря, что молчание
    # про пропущенное поле, поэтому оно называется вслух.
    silent = [label for key, label in MONEY_INPUTS_ANNOUNCED.items() if key not in inputs]
    economics_notes = list(economics_notes)
    if silent:
        economics_notes.append(Field(
            len(silent), "assumption",
            "пресет не задаёт: " + ", ".join(silent)
            + " — расчёт возьмёт умолчания движка, а не документы проекта"))
    phasing, phasing_notes = map_phasing(preset)
    project = preset.get("project") if isinstance(preset.get("project"), dict) else {}
    cadastres = cadastral_numbers(preset)
    return {
        "schema_version": preset.get("schema_version"),
        "auction_manual_price_required": auction_manual_price,
        "project_name": str(project.get("name") or ""),
        "region": str(project.get("region") or ""),
        "address": str(project.get("address") or ""),
        # Участок — часть проекта: без номеров пресет поднимает экономику, а
        # карточка участка и градостроительные ограничения остаются пустыми,
        # хотя номера в файле есть.
        "cadastral_numbers": cadastres,
        "tep": tep,
        "inputs": inputs,
        "phasing": phasing,
        "notes": [field.as_dict() for field in
                  (*tep_notes, *input_notes, *economics_notes, *phasing_notes)],
        "reference": reference_blocks(preset),
        "open_items": open_items(preset),
        "multipliers": cost_multipliers(preset),
        "controls": preset.get("validation_controls") or {},
    }
