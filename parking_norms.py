"""Нормативная потребность в машино-местах — один модуль на весь продукт.

Формула нормы жила четырьмя копиями в трёх файлах: зеркало калькулятора
ГлавАПУ, наш расчёт по закону, быстрый пресет бота и пресет КРТ. Копии
разошлись ещё до того, как их сравнили: у пресета КРТ не было ни К1, ни К2, у
бота К1 принят единицей, а в Московской области нежилые объекты не порождали
мест вовсе. Так же однажды разошлись ставка ПФ и профиль управления — правило
то же: **норма объявляется один раз**.

Что этот модуль НЕ делает:

- не считает постоянные места жителей (приложение 5 к 945-ПП в редакции
  2118-ПП живёт в `moscow_permanent_parking_2118`) и не трогает гостевые;
- не воспроизводит штатный калькулятор ГлавАПУ. Зеркало калькулятора —
  отдельная вещь с отдельной задачей: оно обязано отдавать то, что отдал бы
  город, даже если город считает не по действующей редакции. Свести их к
  одному числу значит потерять фолбэк;
- не превращает площадь в квадратные метры паркинга. Норматив обеспеченности
  и строительная площадь на одно место — разные величины, и связывать их здесь
  нельзя: у DevelopAid для этого свои поля (`underground_area_per_space_sqm`,
  `above_parking_area_per_space_sqm`).

Что он делает: по функции объекта, его метрам (или местам, или номерам) и
юрисдикции возвращает нормативную потребность **вместе с её основанием** —
каким документом, в какой редакции, по какой расчётной единице, с какими
коэффициентами и какими допущениями. Число без основания в споре с городом
стоит ноль.

## О подтверждённости

У части строк текста акта на руках нет. Такие строки помечены
`source_confirmed: False`, и любой ответ, построенный на них, несёт это в
`assumptions`. Молчащее неподтверждённое число неотличимо от проверенного —
это правило проекта, а не осторожность.
"""

from __future__ import annotations

import csv
import math
import pathlib
import re
from typing import Any


MOSCOW = "moscow"
MOSCOW_OBLAST = "moscow_oblast"

# Расчётная единица — часть норматива, а не подробность. «Площадь» без
# указания какая читается как другая величина: между СПП и наземной нежилой
# десять процентов метров при тех же исходных.
UNIT_SPP_SQM = "spp_sqm"                 # суммарная поэтажная площадь
UNIT_ABOVE_NONRES_SQM = "above_ground_nonresidential_area_sqm"
UNIT_TOTAL_AREA_SQM = "total_area_sqm"   # общая площадь
UNIT_SEATS = "seats"                     # посадочные места
UNIT_HOTEL_ROOMS = "hotel_rooms"
UNIT_EMPLOYEES = "employees"

UNIT_LABELS = {
    UNIT_SPP_SQM: "м² суммарной поэтажной площади",
    UNIT_ABOVE_NONRES_SQM: "м² нежилой наземной площади",
    UNIT_TOTAL_AREA_SQM: "м² общей площади",
    UNIT_SEATS: "посадочных мест",
    UNIT_HOTEL_ROOMS: "номеров",
    UNIT_EMPLOYEES: "работающих",
}


# --- Москва -----------------------------------------------------------------
# Приложение 6 к 945-ПП объявляет формулу, приложение 1 — таблицу расчётных
# единиц. Редакции лежат рядом и выбираются датой: норматив привязан к моменту,
# и затирать старую редакцию новой нельзя — по ней считали ранее выданные ГПЗУ.
MOSCOW_X2_EDITIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "945pp_2015",
        "effective_from": "2016-01-01",
        "source": "945-ПП от 23.12.2015, приложение 1 (первоначальная редакция)",
        "source_confirmed": True,      # текст акта на руках, 24.08.2026
        "unit": UNIT_SPP_SQM,
        "x2": {
            "3.1": 110.0, "3.2": 440.0, "3.3": 110.0, "3.4": 330.0, "3.5": 440.0,
            "3.6": 220.0, "3.7": 220.0, "3.8": 220.0, "3.9": 220.0, "3.10": 330.0,
            "4.1": 60.0, "4.2": 60.0, "4.3": 60.0, "4.4": 70.0, "4.5": 70.0,
            "4.6": 60.0, "4.7": 330.0, "4.8": 330.0,
            "5.1": 220.0,
            "6.9": 550.0,
            "park": 2000.0, "recreation": 3000.0,
        },
    },
    {
        # Действующая редакция. Главное её отличие — не числа, а СНОСКА 2:
        # расчётной единицей строк «кв. м» объявлена НЕЖИЛАЯ НАЗЕМНАЯ ПЛОЩАДЬ.
        # В первоначальной редакции колонка называлась «суммарная поэтажная
        # площадь». Между ними десятая часть метров при тех же исходных, и
        # ошибка здесь не выглядит ошибкой.
        "id": "945pp_2579_2025",
        "effective_from": "2025-10-28",
        "source": ("945-ПП, приложение 1 в редакции 2579-ПП от 28.10.2025 "
                   "(«Вестник Москвы» № 61, том 2)"),
        "source_confirmed": True,
        "unit": UNIT_ABOVE_NONRES_SQM,
        "x2": {
            "3.1": 100.0, "3.2": 400.0, "3.3": 100.0, "3.4": 300.0, "3.5": 400.0,
            "3.6": 200.0, "3.7": 200.0, "3.8": 200.0, "3.9": 200.0, "3.10": 300.0,
            "4.1": 63.0, "4.2": 54.0, "4.3": 54.0, "4.4": 63.0, "4.5": 63.0,
            "4.6": 54.0, "4.7": 300.0, "4.8": 300.0,
            "5.1": 200.0, "5.2.1": 300.0,
            "6.9": 500.0,
            "park": 2000.0, "recreation": 3000.0,
        },
        # Строки с ДИАПАЗОНОМ и своей расчётной единицей. Переводить их в метры
        # нельзя: у производства единица — работающие, у вокзала — пассажиры в
        # час пик. Диапазон остаётся диапазоном по тому же правилу, что в МО.
        "ranges": {
            "6.0-6.12": {"unit": UNIT_EMPLOYEES, "per": 100.0, "min": 7.0, "max": 10.0,
                         "label": "Производственная деятельность (6.0–6.8, 6.10–6.12)"},
            "7.1.2": {"unit": "peak_passengers", "per": 1.0, "min": 8.0, "max": 10.0,
                      "label": "Обслуживание железнодорожных перевозок"},
            "7.2.2": {"unit": "peak_passengers", "per": 1.0, "min": 10.0, "max": 15.0,
                      "label": "Обслуживание перевозок пассажиров"},
            "7.3": {"unit": "peak_passengers", "per": 1.0, "min": 7.0, "max": 9.0,
                    "label": "Водный транспорт"},
            "7.4": {"unit": "peak_passengers", "per": 1.0, "min": 6.0, "max": 8.0,
                    "label": "Воздушный транспорт"},
            "8.4": {"unit": UNIT_EMPLOYEES, "per": 1.0, "min": 7.0, "max": 9.0,
                    "label": "Обеспечение деятельности по исполнению наказаний"},
        },
    },
)

# Наши имена функций — коды ВРИ. Читать «4.1» в отчёте нельзя, поэтому у
# каждой есть подпись, и она же связывает функцию с продуктом DevelopAid.
MOSCOW_FUNCTIONS: dict[str, dict[str, Any]] = {
    "office": {"vri": "4.1", "label": "Деловое управление (офисы)"},
    "mall": {"vri": "4.2", "label": "Торговый центр / ТРЦ"},
    "market": {"vri": "4.3", "label": "Рынки"},
    "shop": {"vri": "4.4", "label": "Магазины"},
    "bank": {"vri": "4.5", "label": "Банковская и страховая деятельность"},
    "catering": {"vri": "4.6", "label": "Общественное питание"},
    "hotel": {"vri": "4.7", "label": "Гостиничное обслуживание"},
    "entertainment": {"vri": "4.8", "label": "Развлечения"},
    "sport": {"vri": "5.1", "label": "Спорт"},
    "warehouse": {"vri": "6.9", "label": "Склады"},
    "tourism": {"vri": "5.2.1", "label": "Туристическое обслуживание"},
    "park": {"vri": "park", "label": "Городские парки"},
    "recreation": {"vri": "recreation", "label": "Зоны отдыха"},
    "healthcare": {"vri": "3.4", "label": "Здравоохранение"},
    "education": {"vri": "3.5", "label": "Образование и просвещение"},
    "culture": {"vri": "3.6", "label": "Культурное развитие"},
    "public_admin": {"vri": "3.8", "label": "Общественное управление"},
    "science": {"vri": "3.9", "label": "Обеспечение научной деятельности"},
    "utility": {"vri": "3.1", "label": "Коммунальное обслуживание"},
    "household": {"vri": "3.3", "label": "Бытовое обслуживание"},
}

# Встроенно-пристроенные нежилые помещения жилой застройки — своя норма, и она
# СВОЯ СТРОКА ДЕЙСТВУЮЩЕГО ПРИЛОЖЕНИЯ 6, а не строка приложения 1. Мы полгода
# считали её «практикой города, восстановленной по выгрузке», потому что в
# приложении 1 такой строки нет, а 63 из него давало на тех же метрах 22 вместо
# 15. Основание нашлось 24.08.2026: приложение 6 прямо устанавливает 90 кв. м
# нежилой наземной площади на одно место. Число не менялось — появилось
# основание, и это разные вещи.
# Верхний край, когда коэффициентов нет (решение владельца, 06.09.2026: «к1 и
# к2 без выгрузки — ставь по верхнему краю с оговоркой»). К1 и К2 только
# СНИЖАЮТ потребность, поэтому единица даёт МАКСИМУМ мест — самый строгий
# ответ, а не «примерно норматив». Отказ был честнее по форме и бесполезнее по
# делу: у площадки без выгрузки не оставалось ни одного места, и в модели она
# выглядела как проект без парковки вовсе. Число обязано быть названо НАШИМ
# допущением, а не нормой города: это разные утверждения, и на экране они
# выглядят одинаково.
MOSCOW_K_UPPER_EDGE = 1.0

# Функции нет в приложении 1 — по сноске 6 число мест определяется заданием на
# проектирование, то есть норматива города здесь нет вовсе. Ставим по логике
# (владелец, 06.09.2026: «если норм нет надо как-то из логики ставить») и
# берём ставку ОБЫЧНОГО нежилого того же приложения: 63 м² ННП на место — она
# стоит и у делового управления (4.1), и у магазинов (4.4), то есть у двух
# самых частых нежилых функций. Это НАША логика, а не строка акта, и оговорка
# говорит это прямо. У Московской области такая развилка закрыта своим
# документом — п. 5.12 даёт правило 1 место на 50 м²; в Москве такого общего
# правила нет, поэтому и оговорка другая.
MOSCOW_FALLBACK_X2 = 63.0
MOSCOW_FALLBACK_SOURCE = (
    "ставка обычного нежилого приложения 1 (деловое управление 4.1 и магазины "
    "4.4) — 63 кв. м нежилой наземной площади на место; собственная логика "
    "DevelopAid, а не строка акта для этой функции")

MOSCOW_BUILT_IN_X2 = 90.0
MOSCOW_BUILT_IN_SOURCE = (
    "945-ПП, приложение 6: для встроенно-пристроенных нежилых помещений жилой "
    "застройки — 90 кв. м нежилой наземной площади на одно место")

# ТАБЛИЦА К2 ЗАВЕДЕНА, НО ВТОРОЙ ВЛАСТЬЮ НЕ СТАЛА — решение владельца
# (06.09.2026, «естественно»), поправка к решению 24.08.2026 «ГлавАПУ всё верно
# посчитает без нас». Прежний довод остаётся верным ровно в одном: второй
# справочник, поставленный ПЕРВЫМ, однажды разойдётся с городом и будет
# выглядеть расчётом города. Поэтому лестница, а не замена: выгрузка ГлавАПУ →
# таблица приложения 3 → верхний край. Пришёл коэффициент города — таблица
# молчит; города нет — она отвечает и НАЗЫВАЕТ СЕБЯ снимком текста с датой.
#
# Цену прежнего отказа измерили: без выгрузки К2 принимался единицей, то есть
# верхним краем, — а по приложению 3 у половины Москвы он 0,2–0,5. Разница
# между «принято 1,0, потому что не знаем» и «0,2 по приложению 3» — в пять
# раз, и первое выглядит на экране так же уверенно, как второе.
#
# В Московской области коэффициентов не существует вовсе, и таблица туда не
# ходит.
#
# Приложение 6 в действующей редакции: Nв = X / X2 × K1 × K2, где K1 —
# коэффициент пешей доступности рельсового каркаса, K2 — деловая активность
# района по приложению 3. Прежняя редакция 2015 года звала их K3 и K2 и брала
# базой суммарную поэтажную площадь — использовать её нельзя.
#
# Расстояние — по СУЩЕСТВУЮЩИМ И ПРОЕКТИРУЕМЫМ ПЕШЕХОДНЫМ путям от объекта до
# ближайшего входа на станцию. Радиусом от точки участка это не считается:
# полоса отвода, река и железная дорога радиусу не мешают, а человеку мешают.
#
# Примечание 3 приложения 6: «Округление числа мест производится до целого в
# большую сторону» — отсюда единственный ceil в самом конце.
MOSCOW_K1_STEPS: tuple[tuple[float, float, str], ...] = (
    (1200.0, 0.75, "менее 1200 м"),
    (2200.0, 0.90, "1200–2200 м"),
    (float("inf"), 1.00, "более 2200 м"),
)

# Приложение 3 к 945-ПП — 132 строки К2 по районам, снятые с текста
# постановления в редакции на 01.09.2025; само приложение в этом тексте стоит
# «в ред. 3074-ПП от 24.12.2024». ПОСЛЕ этой даты 945-ПП правили дважды
# (2755-ПП от 17.11.2025 и 1856-ПП от 08.07.2026), и трогали ли они приложение
# 3, мы не проверяли: снимок обязан называть свой возраст, иначе он читается
# как действующая редакция.
MOSCOW_K2_TABLE_PATH = pathlib.Path(__file__).resolve().parent / "data" / "moscow_parking_k2.csv"
MOSCOW_K2_SOURCE = (
    "945-ПП, приложение 3 (К2 деловой активности по районам), в ред. 3074-ПП "
    "от 24.12.2024; снято с текста постановления в редакции на 01.09.2025")
MOSCOW_K2_STALE_NOTE = (
    "снимок приложения 3 на 01.09.2025: поправки 945-ПП от 17.11.2025 "
    "(2755-ПП) и от 08.07.2026 (1856-ПП) по этому приложению не сверены")

_MOSCOW_K2_CACHE: dict[str, dict[str, Any]] | None = None


def _district_key(name: Any) -> str:
    """Ключ района: «Академический», «район Академический» и «Академический
    район» — одно и то же место, а буква в букву не совпадает ни разу.

    Ё приводится к Е намеренно: у Москвы «Северное Тушино» и «Тёплый Стан»
    пишутся в источниках и так и так, а разные ключи дали бы ненайденный район
    там, где он есть.
    """
    text = str(name or "").strip().lower().replace("ё", "е")
    text = re.sub(r"[^а-я0-9]+", " ", text)
    text = re.sub(r"\b(район|р-?н|муниципальный округ|мо|поселение|г о|городской округ)\b",
                  " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _ru(value: float) -> str:
    """Число в подписи пишется по-русски: 0.2 в русском тексте читается как
    опечатка, а не как коэффициент."""
    return f"{value:g}".replace(".", ",")


def moscow_k2_table() -> dict[str, dict[str, Any]]:
    """Таблица приложения 3, прочитанная один раз.

    Файла нет — это пустая таблица, а не поломка: без него лестница просто
    падает на верхний край и говорит об этом. Молчаливое исключение здесь
    остановило бы весь расчёт из-за справочника, который стоит ВТОРОЙ ступенью.
    """
    global _MOSCOW_K2_CACHE
    if _MOSCOW_K2_CACHE is not None:
        return _MOSCOW_K2_CACHE
    table: dict[str, dict[str, Any]] = {}
    try:
        with MOSCOW_K2_TABLE_PATH.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                key = _district_key(row.get("district"))
                if not key:
                    continue
                table[key] = {
                    "district": str(row.get("district") or "").strip(),
                    "inside_ttk": _number(str(row.get("k2_inside_ttk") or "").replace(",", ".")),
                    "outside_ttk": _number(str(row.get("k2_outside_ttk") or "").replace(",", ".")),
                    "plain": _number(str(row.get("k2") or "").replace(",", ".")),
                    "raw": str(row.get("k2") or "").strip(),
                }
    except OSError:
        table = {}
    _MOSCOW_K2_CACHE = table
    return table


def moscow_k2_for_district(district: Any, inside_ttk: Any = None) -> dict[str, Any]:
    """К2 района по приложению 3 — со своим основанием и своими отказами.

    Ответов три, и путать их нельзя: нашли и он один; нашли, но строка сама
    даёт два числа (внутри ТТК и вне, либо оговорка про эксклав) — тогда без
    признака берётся БОЛЬШЕЕ, потому что К2 только снижает потребность и
    большее есть верхний край; не нашли вовсе.

    «Не нашли» и «нашли ноль» — разные ответы: нулевого К2 в приложении 3 нет,
    и вернуть ноль значило бы обнулить потребность целиком.
    """
    key = _district_key(district)
    if not key:
        return {"value": 0.0, "found": False, "reason": "район участка не известен"}
    row = moscow_k2_table().get(key)
    if not row:
        return {"value": 0.0, "found": False,
                "reason": f"района «{str(district).strip()}» нет в приложении 3"}
    inside = row["inside_ttk"]
    outside = row["outside_ttk"]
    if inside > 0 and outside > 0:
        if inside_ttk is None:
            return {"value": max(inside, outside), "found": True, "ambiguous": True,
                    "district": row["district"], "source": MOSCOW_K2_SOURCE,
                    "note": MOSCOW_K2_STALE_NOTE,
                    "reason": (f"у района «{row['district']}» приложение 3 даёт два числа "
                               f"— {_ru(inside)} внутри ТТК и {_ru(outside)} вне; признак "
                               f"ТТК не задан, поэтому взят верхний край "
                               f"{_ru(max(inside, outside))}")}
        value = inside if inside_ttk else outside
        return {"value": value, "found": True, "ambiguous": False,
                "district": row["district"], "source": MOSCOW_K2_SOURCE,
                "note": MOSCOW_K2_STALE_NOTE,
                "reason": f"{row['district']}, {'внутри' if inside_ttk else 'вне'} ТТК"}
    # Строка «0,7, за исключением территории Рублёво-Успенского эксклава 0,9» —
    # это тоже два числа, и какое из них наше, решает не таблица. Числа берутся
    # ИЗ САМОЙ СТРОКИ, а не из разобранной колонки: у составной строки колонка
    # числом не читается вовсе, и «прочитана без числа» было бы неправдой —
    # числа там два.
    named = sorted({float(m.replace(",", ".")) for m in re.findall(r"\d+(?:,\d+)?", row["raw"])})
    if len(named) > 1:
        return {"value": max(named), "found": True, "ambiguous": True,
                "district": row["district"], "source": MOSCOW_K2_SOURCE,
                "note": MOSCOW_K2_STALE_NOTE,
                "reason": (f"строка приложения 3 по району «{row['district']}» несёт "
                           f"оговорку по части территории ({row['raw']}); какая часть наша, "
                           f"таблица не решает — взят верхний край {_ru(max(named))}")}
    if named:
        return {"value": named[0], "found": True, "ambiguous": False,
                "district": row["district"], "source": MOSCOW_K2_SOURCE,
                "note": MOSCOW_K2_STALE_NOTE, "reason": row["district"]}
    return {"value": 0.0, "found": False,
            "reason": f"строка «{row['district']}» приложения 3 прочитана без числа"}


def moscow_k1_for_distance(metres: Any) -> dict[str, Any]:
    """К1 пешей доступности рельсового каркаса по расстоянию до станции.

    Расстояние меряется по ПЕШЕХОДНЫМ путям, а у нас его нет: подсказка адреса
    даёт расстояние по прямой. Прямая всегда КОРОЧЕ пешего пути, то есть даёт
    К1 не больше настоящего, — а К1 снижает потребность, значит ошибка идёт в
    сторону меньшего числа мест. Поэтому она названа, а не спрятана.
    """
    value = _number(metres)
    if value <= 0:
        return {"value": 0.0, "found": False, "reason": "расстояние до станции не известно"}
    for limit, k1, label in MOSCOW_K1_STEPS:
        if value < limit:
            return {"value": k1, "found": True, "distance_m": value, "step": label,
                    "source": "945-ПП, приложение 6, примечание 1 — К1 пешей доступности",
                    "reason": f"{value:g} м до станции — ступень «{label}»"}
    return {"value": 0.0, "found": False, "reason": "расстояние до станции не разобрано"}


# Примечания приложения 1: послабления для торговли. Распространять их на
# другие функции нельзя — это исключение, а не общее правило.
MOSCOW_TRADE_VRI = ("4.2", "4.4")
MOSCOW_TRADE_RELIEF_FROM = 450.0   # ННП, м² (редакция 2579-ПП)
MOSCOW_TRADE_RELIEF_TO = 900.0
MOSCOW_TRADE_RELIEF_FACTOR = 2.5
MOSCOW_TRADE_SKIP_BELOW = 450.0
MOSCOW_SPECIALTY_SHOP_FACTOR = 2.0


# --- Московская область -----------------------------------------------------
# Формулы «× К1 × К2» в области НЕТ. Снижения п. 5.12 (15% за пешеходные
# коммуникации и станцию, 10% за наземный транспорт) сформулированы ОТ ЖИЛОГО
# ДОМА, то есть про постоянное хранение жителей, и на приобъектную парковку
# офиса и ТЦ не переносятся. Складывать их между собой тоже нельзя — 1080-ПП
# от 01.09.2026 сказал это прямо: «на 15% или на 10% (процент снижения не
# суммируется)». Московские коэффициенты сюда не переносятся тем более.
#
# Норматив области — диапазон, и это характеристика самого норматива. Среднее
# арифметическое из «1 место на 50–60 м²» — не норматив, а выдуманное число,
# которое выглядит нормативным.
MO_RULES: tuple[dict[str, Any], ...] = (
    {"function": "office", "label": "Коммерческо-деловые центры, офисные здания и помещения, страховые компании",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 50.0, "max_denominator": 60.0},
    {"function": "mall", "label": "Торговые центры, комплексы, супермаркеты, универсамы, универмаги",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 40.0, "max_denominator": 50.0},
    {"function": "hypermarket", "label": "Магазины-склады, гипермаркеты",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 30.0, "max_denominator": 35.0},
    {"function": "specialty_shop", "label": "Специализированные магазины товаров эпизодического спроса",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 60.0, "max_denominator": 70.0},
    {"function": "market_food", "label": "Рынки продовольственные и сельскохозяйственные",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 40.0, "max_denominator": 50.0},
    {"function": "market", "label": "Рынки универсальные и непродовольственные",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 30.0, "max_denominator": 40.0},
    {"function": "public_admin", "label": "Учреждения органов власти и местного самоуправления",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 200.0, "max_denominator": 220.0},
    {"function": "admin", "label": "Административно-управленческие учреждения",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 100.0, "max_denominator": 120.0},
    {"function": "bank", "label": "Банки с операционными залами",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 30.0, "max_denominator": 35.0},
    {"function": "science", "label": "Научно-исследовательские и проектные институты",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 140.0, "max_denominator": 170.0},
    # Расчётная единица здесь не метры вовсе — переводить общепит в м² нельзя.
    {"function": "catering", "label": "Рестораны, кафе, бары",
     "unit": UNIT_SEATS, "min_denominator": 4.0, "max_denominator": 5.0},
    # Спорт — единственная строка этой таблицы, СВЕРЕННАЯ по тексту акта:
    # приложение № 10 к Нормативам в редакции 1480/45 от 29.12.2021, страницы
    # 17–18, распознано с первичного PDF и со снимка владельца двумя проходами
    # (05.09.2026). Поэтому у неё свой источник и своя отметка сверки: одна
    # проверенная строка не делает проверенной всю таблицу, а общая пометка
    # «не сверено» на ней была бы неправдой в другую сторону.
    #
    # Норматив ступенчатый по площади самого объекта, и ступень выбирается его
    # общей площадью, а не площадью зала: колонка расчётной единицы у этой
    # строки — «кв. м общей площади».
    {"function": "fitness",
     "label": "Оздоровительные комплексы (фитнес-клубы, ФОК, спортивные и тренажёрные залы)",
     "unit": UNIT_TOTAL_AREA_SQM, "min_denominator": 25.0, "max_denominator": 55.0,
     "steps": ((1000.0, 25.0, 40.0), (float("inf"), 40.0, 55.0)),
     "step_labels": ("общая площадь менее 1000 м²", "общая площадь 1000 м² и более"),
     "source": ("713/30, приложение № 10 в редакции 1480/45 от 29.12.2021: "
                "оздоровительные комплексы (фитнес-клубы, ФОК, спортивные и "
                "тренажёрные залы) — 1 машино-место на 25–55 кв. м общей площади"),
     "source_confirmed": True},
)
# Таблица собрана по СП 42.13330.2016 (табл. Ж.1), а он отменён с 12.07.2026:
# взамен введён СП 42.13330.2026 (приказ Минстроя от 11.06.2026 № 368/пр).
# Официальное издание 2026 года сверено 26.10.2026: все строки выше дословно
# стоят в его таблице И.1 (бывшая Ж.1) с теми же диапазонами —
# docs/normative/rf_sp_42/. Областной источник строк — приложение № 10 к
# 713/30, и по нему сверена пока одна строка (ФОК, выше с `source_confirmed`),
# поэтому таблица в целом по области по-прежнему не подтверждена.
MO_RULES_SOURCE = (
    "приложение № 10 к 713/30 (ред. 1480/45; строки, кроме ФОК, по нему не сверены; "
    "числа совпадают с СП 42.13330.2026, табл. И.1)")
MO_RULES_CONFIRMED = False

# А это — текст 1080-ПП от 01.09.2026 дословно, и он подтверждён. Абзац
# двадцать седьмой п. 5.12 переиздан: число осталось прежним (1 место на 50
# кв. м общей площади), а состав помещений расширился — к помещениям без
# конкретной функции и встроенно-пристроенным первым этажам добавлены
# многоуровневые паркинги независимо от функции. Прежняя редакция — 774-ПП от
# 02.07.2026, и в ней многоуровневых паркингов в этом правиле не было.
MO_FALLBACK_DENOMINATOR = 50.0
MO_FALLBACK_UNIT = UNIT_TOTAL_AREA_SQM
MO_FALLBACK_SOURCE = (
    "713/30, п. 5.12 в редакции 1080-ПП от 01.09.2026: помещения в нежилых "
    "зданиях без конкретного функционального назначения, встроенно-пристроенные "
    "нежилые помещения на первых этажах жилой застройки и многоуровневые "
    "паркинги независимо от функции — 1 место на 50 кв. м общей площади таких "
    "помещений; приложение № 10 применяется к остальным помещениям, кроме "
    "торговых и торгово-развлекательных комплексов")
# ДОО и поликлиники правило 1/50 исключает прямым текстом.
MO_FALLBACK_EXCLUDED = ("kindergarten", "clinic")

DESIGN_MODE_MIN = "minimum"
DESIGN_MODE_MAX = "maximum"
DESIGN_MODE_MANUAL = "manual"
DESIGN_MODE_DEFAULT = DESIGN_MODE_MAX


def _number(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return 0.0
    return result if result == result and abs(result) != float("inf") else 0.0


def moscow_k1(distance_m: Any) -> dict[str, Any]:
    """К1 по пешеходному расстоянию до входа на станцию рельсового каркаса."""
    distance = _number(distance_m)
    if distance <= 0:
        return {"value": None, "band": "", "reason": "расстояние до станции не задано"}
    for limit, value, band in MOSCOW_K1_STEPS:
        if distance < limit:
            return {"value": value, "band": band, "reason": ""}
    return {"value": 1.0, "band": MOSCOW_K1_STEPS[-1][2], "reason": ""}


def moscow_x2_edition(at: str = "") -> dict[str, Any]:
    """Редакция приложения 1 на дату. Пусто — последняя известная."""
    rows = sorted(MOSCOW_X2_EDITIONS, key=lambda row: str(row["effective_from"]))
    moment = str(at or "").strip()
    chosen = rows[-1]
    if moment:
        chosen = rows[0]
        for row in rows:
            if str(row["effective_from"]) <= moment:
                chosen = row
    return chosen


def moscow_x2(function: str, at: str = "") -> dict[str, Any]:
    """X2 функции: значение, единица, документ и подтверждён ли он.

    Редакция без нужной строки не выдумывает её и не берёт из соседней: она
    отступает на предыдущую редакцию и говорит об этом. Тихо подставленное
    число из другого документа — это и есть способ получить норматив, который
    выглядит нормативно и врёт.
    """
    meta = MOSCOW_FUNCTIONS.get(str(function or "").strip())
    if not meta:
        return {"x2": None,
                "reason": (f"функция «{function}» в приложении 1 не значится — по сноске 6 "
                           "число мест определяется заданием на проектирование")}
    vri = meta["vri"]
    editions = sorted(MOSCOW_X2_EDITIONS, key=lambda row: str(row["effective_from"]), reverse=True)
    active = moscow_x2_edition(at)
    ordered = [active] + [row for row in editions if row["id"] != active["id"]]
    for edition in ordered:
        value = (edition.get("x2") or {}).get(vri)
        if value:
            note = ""
            if edition["id"] != active["id"]:
                note = (f"в редакции «{active['source']}» строки {vri} нет — "
                        f"взята {edition['source']}")
            return {
                "x2": float(value), "vri": vri, "label": meta["label"],
                "unit": edition["unit"], "source": edition["source"],
                "source_confirmed": bool(edition.get("source_confirmed")),
                "edition": edition["id"], "note": note,
            }
    return {"x2": None, "vri": vri,
            "reason": (f"вида разрешённого использования {vri} в приложении 1 нет — "
                       "по сноске 6 число мест определяется заданием на проектирование")}


def moscow_required(
    function: str,
    value: Any,
    *,
    k1: Any = None,
    k2: Any = None,
    at: str = "",
    built_in: bool = False,
    specialty_shop: bool = False,
    district: Any = None,
    inside_ttk: Any = None,
    rail_distance_m: Any = None,
) -> dict[str, Any]:
    """Приобъектная парковка Москвы: N = ceil(X / X2 × K1 × K2).

    Округление одно и в самом конце, всегда вверх, — так велит приложение 6.
    Округлять по дороге значит получить другое число на тех же вводных.
    """
    amount = _number(value)
    assumptions: list[str] = []
    if built_in:
        x2_meta = {
            "x2": MOSCOW_BUILT_IN_X2, "vri": "", "label": "Встроенно-пристроенные помещения",
            "unit": UNIT_ABOVE_NONRES_SQM, "source": MOSCOW_BUILT_IN_SOURCE,
            "source_confirmed": True, "edition": "945pp_annex6", "note": "",
        }
    else:
        x2_meta = moscow_x2(function, at)
    x2_assumed = False
    if not x2_meta.get("x2"):
        # Отказ здесь был бы верен по форме и бесполезен по делу: у объекта
        # не оставалось ни одного места, и модель показывала проект без
        # парковки вовсе. Ставим по логике и называем её своей.
        x2_assumed = True
        assumptions.append(
            (x2_meta.get("reason") or "функции нет в приложении 1")
            + f"; ставим по логике — ставка обычного нежилого того же приложения, "
              f"{MOSCOW_FALLBACK_X2:g} м² ННП на место. Это собственная логика "
              "DevelopAid, а не норматив города")
        x2_meta = {
            "x2": MOSCOW_FALLBACK_X2, "vri": "", "label": "Функция вне приложения 1",
            "unit": UNIT_ABOVE_NONRES_SQM, "source": MOSCOW_FALLBACK_SOURCE,
            "source_confirmed": False, "edition": "945pp_annex1", "note": "",
        }

    # Лестница коэффициентов: выгрузка ГлавАПУ → своя таблица/ступень →
    # верхний край. Каждая ступень называет СЕБЯ: пришедшее из города,
    # посчитанное нами по акту и принятое от незнания на экране выглядят
    # одинаково, и разводит их только подпись.
    k1_value = _number(k1)
    k1_origin = "glavapu" if k1_value > 0 else ""
    k1_why = k2_why = ""
    if k1_value <= 0:
        k1_step = moscow_k1_for_distance(rail_distance_m)
        k1_why = str(k1_step.get("reason") or "")
        if k1_step["found"]:
            k1_value = k1_step["value"]
            k1_origin = "table"
            assumptions.append(
                f"К1 не пришёл из выгрузки — посчитан по приложению 6: "
                f"{k1_step['reason']}. Расстояние взято по прямой, а норматив меряет "
                "по пешеходным путям: пеший путь длиннее, значит настоящий К1 не "
                "меньше принятого")
    k2_value = _number(k2)
    k2_origin = "glavapu" if k2_value > 0 else ""
    if k2_value <= 0:
        k2_row = moscow_k2_for_district(district, inside_ttk)
        k2_why = str(k2_row.get("reason") or "")
        if k2_row["found"]:
            k2_value = k2_row["value"]
            k2_origin = "table"
            assumptions.append(
                f"К2 не пришёл из выгрузки — взят из приложения 3: {k2_row['reason']} "
                f"({_ru(k2_value)}). {MOSCOW_K2_STALE_NOTE}")
    # Коэффициента нет — берём верхний край и говорим об этом (решение
    # владельца, 06.09.2026). К1 и К2 только СНИЖАЮТ потребность, значит
    # единица — это МАКСИМУМ мест, самый строгий ответ. Опасность у него ровно
    # одна: подписанный нормой, он читается как расчёт города, — поэтому
    # оговорка идёт вместе с числом, а не рядом в другом месте.
    k1_assumed = k1_value <= 0
    k2_assumed = k2_value <= 0
    if k1_assumed:
        k1_origin = "upper_edge"
    if k2_assumed:
        k2_origin = "upper_edge"
    if k1_assumed:
        k1_value = MOSCOW_K_UPPER_EDGE
    if k2_assumed:
        k2_value = MOSCOW_K_UPPER_EDGE
    if k1_assumed or k2_assumed:
        both = k1_assumed and k2_assumed
        names = " и ".join(name for name, missing in (("К1", k1_assumed), ("К2", k2_assumed))
                           if missing)
        # Почему НЕ сработала вторая ступень — часть ответа: «не знаем района»
        # и «район есть, но его нет в приложении 3» лечатся по-разному, а на
        # экране без причины выглядят одинаково.
        why = "; ".join(dict.fromkeys(w for w in (k1_why if k1_assumed else "",
                                                  k2_why if k2_assumed else "") if w))
        assumptions.append(
            ("не заданы " if both else "не задан ") + names
            + (" — приняты по " if both else " — принят ")
            + f"{MOSCOW_K_UPPER_EDGE:.1f}".replace(".", ",")
            + ": это ВЕРХНИЙ КРАЙ, максимум мест, а не "
              "расчёт города. Коэффициенты приходят с выгрузкой ГлавАПУ по "
              "кадастровому номеру и потребность только снижают"
            + (f" ({why})" if why else ""))

    factor = 1.0
    if not built_in and x2_meta.get("vri") in MOSCOW_TRADE_VRI:
        if amount < MOSCOW_TRADE_SKIP_BELOW:
            assumptions.append(
                f"ННП менее {MOSCOW_TRADE_SKIP_BELOW:g} м² — сноска 4 приложения 1 "
                "допускает не предусматривать парковочные места")
            return {"jurisdiction": MOSCOW, "function": function, "input_value": amount,
                    "input_unit": x2_meta["unit"], "x2": x2_meta["x2"],
                    "k1": k1_value, "k2": k2_value, "raw_spaces": 0.0,
                    "required_spaces": 0, "normative_source": x2_meta["source"],
                    "source_confirmed": x2_meta["source_confirmed"],
                    "assumptions": assumptions}
        if MOSCOW_TRADE_RELIEF_FROM <= amount <= MOSCOW_TRADE_RELIEF_TO:
            factor = 1.0 / MOSCOW_TRADE_RELIEF_FACTOR
            assumptions.append(
                f"в проектируемой застройке ННП {MOSCOW_TRADE_RELIEF_FROM:g}–"
                f"{MOSCOW_TRADE_RELIEF_TO:g} м² — расчётное число снижено в "
                f"{MOSCOW_TRADE_RELIEF_FACTOR:g} раза (сноска 4 приложения 1)")
    if specialty_shop:
        factor /= MOSCOW_SPECIALTY_SHOP_FACTOR
        assumptions.append(
            "специализированный магазин товаров эпизодического спроса — "
            "расчётное число снижено в два раза (примечание приложения 1)")

    raw = amount / x2_meta["x2"] * k1_value * k2_value * factor
    if not x2_meta["source_confirmed"] and not x2_assumed:
        # У принятой по логике ставки «не сверен по тексту акта» звучит как
        # претензия к акту, которого нет: она уже названа нашей строкой выше.
        assumptions.append(f"источник норматива не сверен по тексту акта: {x2_meta['source']}")
    if x2_meta.get("note"):
        assumptions.append(x2_meta["note"])
    return {
        "jurisdiction": MOSCOW,
        "function": function,
        "function_label": x2_meta.get("label") or "",
        "vri": x2_meta.get("vri") or "",
        "input_value": amount,
        "input_unit": x2_meta["unit"],
        "input_unit_label": UNIT_LABELS.get(x2_meta["unit"], x2_meta["unit"]),
        "x2": x2_meta["x2"],
        "k1": k1_value,
        "k2": k2_value,
        # Чьё это число — часть самого числа: принятое нами и пришедшее из
        # выгрузки на экране выглядят одинаково.
        "k1_assumed": k1_assumed,
        "k2_assumed": k2_assumed,
        # Не «принято или нет», а ЧЬЁ: город, акт или наше незнание. Между
        # таблицей приложения 3 и верхним краем разница впятеро, и оба они
        # «assumed».
        "k1_origin": k1_origin,
        "k2_origin": k2_origin,
        "x2_assumed": x2_assumed,
        "raw_spaces": raw,
        "required_spaces": int(math.ceil(raw)) if raw > 0 else 0,
        "normative_source": x2_meta["source"],
        "source_confirmed": x2_meta["source_confirmed"],
        "edition": x2_meta.get("edition") or "",
        "assumptions": assumptions,
    }


def mo_rule(function: str) -> dict[str, Any] | None:
    key = str(function or "").strip()
    for row in MO_RULES:
        if row["function"] == key:
            return row
    return None


def mo_required(
    function: str,
    value: Any,
    *,
    design_mode: str = DESIGN_MODE_DEFAULT,
    manual_spaces: Any = None,
) -> dict[str, Any]:
    """Московская область: диапазон остаётся диапазоном.

    Норматив «1 место на 40–50 м²» — это два числа, и превращать их в 45
    нельзя: 45 не написано ни в одном документе. Модели нужно одно число —
    значит выбор края объявляется отдельным допущением и называется вслух.
    """
    amount = _number(value)
    assumptions: list[str] = []
    applicability_reason = ""
    rule = mo_rule(function)
    if rule is None:
        if str(function or "").strip() in MO_FALLBACK_EXCLUDED:
            return {"jurisdiction": MOSCOW_OBLAST, "function": function,
                    "required_spaces": None,
                    "reason": "п. 5.12 исключает эту функцию из правила 1/50 — "
                              "норматив берётся отдельно",
                    "assumptions": assumptions}
        rule = {"function": function, "label": "Функция вне таблицы",
                "unit": MO_FALLBACK_UNIT,
                "min_denominator": MO_FALLBACK_DENOMINATOR,
                "max_denominator": MO_FALLBACK_DENOMINATOR}
        source, confirmed = MO_FALLBACK_SOURCE, True
        applicability_reason = (
            "Применимость 1/50 не подтверждена. Нужно проверить по проекту назначение "
            "и размещение помещений: без конкретного назначения, встроенные или "
            "пристроенные на первом этаже жилья либо многоуровневый паркинг.")
        assumptions.append("Показан расчётный сценарий 1 место на 50 м². "
                           "Отсутствующее или неизвестное назначение само по себе "
                           "не подтверждает условия п. 5.12.")
    else:
        # Сверенная строка несёт свой источник: общая пометка таблицы про неё
        # неверна, и наоборот — её сверка не распространяется на соседей.
        source = rule.get("source") or MO_RULES_SOURCE
        confirmed = bool(rule.get("source_confirmed", MO_RULES_CONFIRMED))

    if amount <= 0:
        return {"jurisdiction": MOSCOW_OBLAST, "function": function,
                "required_spaces": None, "reason": "нулевая расчётная величина",
                "assumptions": assumptions}

    # Ступень норматива выбирается величиной самого объекта. Взять диапазон
    # целиком (25–55) там, где документ даёт ступень (25–40 или 40–55), значит
    # расширить вилку вдвое и назвать это нормой.
    steps = rule.get("steps")
    if steps:
        labels = rule.get("step_labels") or ()
        for index, (upper, low, high) in enumerate(steps):
            if amount < upper:
                rule = {**rule, "min_denominator": low, "max_denominator": high}
                if index < len(labels):
                    assumptions.append(f"ступень норматива: {labels[index]}")
                break

    # Больший делитель даёт меньше мест: min мест — от max_denominator.
    spaces_min = int(math.ceil(amount / rule["max_denominator"]))
    spaces_max = int(math.ceil(amount / rule["min_denominator"]))
    mode = str(design_mode or DESIGN_MODE_DEFAULT).strip().lower()
    if mode == DESIGN_MODE_MANUAL:
        selected = int(_number(manual_spaces))
        assumptions.append("число мест задано вручную")
    elif mode == DESIGN_MODE_MIN:
        selected = spaces_min
        assumptions.append("выбран нижний край норматива — допущение DevelopAid, а не норма МО")
    else:
        mode = DESIGN_MODE_MAX
        selected = spaces_max
        assumptions.append("выбран верхний край норматива как консервативное "
                           "допущение DevelopAid, а не норма МО")
    if not confirmed:
        assumptions.append(f"источник норматива не сверен по тексту акта: {source}")
    return {
        "jurisdiction": MOSCOW_OBLAST,
        "function": function,
        "function_label": rule.get("label") or "",
        "input_value": amount,
        "input_unit": rule["unit"],
        "input_unit_label": UNIT_LABELS.get(rule["unit"], rule["unit"]),
        "norm_denominator_min": rule["min_denominator"],
        "norm_denominator_max": rule["max_denominator"],
        "required_spaces_min": spaces_min,
        "required_spaces_max": spaces_max,
        "required_spaces": selected,
        "selected_spaces": selected,
        "selection_mode": mode,
        "normative_source": source,
        "source_confirmed": confirmed,
        "applicability_confirmed": False if applicability_reason else None,
        "reason": applicability_reason,
        "assumptions": assumptions,
    }


def required_spaces(jurisdiction: str, function: str, value: Any, **kwargs: Any) -> dict[str, Any]:
    """Единая дверь. Юрисдикции — разные алгоритмы, а не один с ветками."""
    where = str(jurisdiction or "").strip().lower()
    if where in (MOSCOW, "msk", "москва"):
        return moscow_required(function, value, **{
            key: kwargs[key] for key in ("k1", "k2", "at", "built_in", "specialty_shop")
            if key in kwargs})
    if where in (MOSCOW_OBLAST, "mo", "область"):
        return mo_required(function, value, **{
            key: kwargs[key] for key in ("design_mode", "manual_spaces") if key in kwargs})
    return {"jurisdiction": where, "function": function, "required_spaces": None,
            "reason": f"юрисдикция «{jurisdiction}» не заведена", "assumptions": []}


def mixed_use_required(parts: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]:
    """Многофункциональный объект: по функциям, а не одной ставкой к сумме.

    Складывать метры разных функций и делить на один норматив — самый частый
    способ ошибиться кратно: у офиса и склада делители различаются в восемь раз.
    Сырые доли складываются до округления, итог округляется один раз вверх —
    иначе десять маленьких функций дадут десять лишних мест на ровном месте.
    """
    rows, assumptions, raw_total = [], [], 0.0
    failed = []
    for part in parts or []:
        row = required_spaces(
            part.get("jurisdiction") or kwargs.get("jurisdiction") or "",
            part.get("function") or "",
            part.get("value"),
            **{key: value for key, value in {**kwargs, **part}.items()
               if key in ("k1", "k2", "at", "built_in", "specialty_shop",
                          "design_mode", "manual_spaces")})
        rows.append(row)
        if row.get("required_spaces") is None:
            failed.append(f"{part.get('function')}: {row.get('reason') or 'не посчитано'}")
            continue
        raw_total += _number(row.get("raw_spaces") or row.get("required_spaces"))
        assumptions.extend(row.get("assumptions") or [])
    return {
        "parts": rows,
        "raw_spaces": raw_total,
        "required_spaces": int(math.ceil(raw_total)) if raw_total > 0 else 0,
        "not_counted": failed,
        "assumptions": list(dict.fromkeys(assumptions)),
    }
