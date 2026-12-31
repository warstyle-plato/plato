"""Льгота за создание места приложения труда — ПП Москвы № 1874-ПП.

Модуль намеренно отделён от расчётного движка ВРИ и финансовой модели: он
считает только размер льготы, создаваемой самим МПТ. Применение этой льготы к
конкретному проекту — отдельный шаг, которого здесь нет.

Источник — действующая редакция постановления от 31.12.2019 № 1874-ПП,
приложение 3 и приложение 1 (Порядок). Таблица 1 приложения 3 устанавливает
Кмест 0,7 для офисов за пределами ТТК и 0,8 для производственных объектов;
таблица 2 устанавливает приоритетный Кмест 0,8 для офисов в 99 кадастровых
кварталах. Графы образования, спорта и культуры учитываются отдельно.

Формула (п. 1.14.1 Порядка, редакция 24.04.2026 — КонсультантПлюс):

    Льгота = 1000 руб./кв.м × Sмпт × Кзатр × Кмест × Ксрок

Для объекта незавершённого строительства (п. 1.14.2):

    Льгота = 1000 руб./кв.м × Sмпт × (1 − Кгт/100) × Кзатр × Кмест × Ксрок

Ксрок равен 1; 1,05 или 1,1 — только если инвестор при подаче документов
уведомил о готовности зарегистрировать право собственности на МПТ раньше
срока п. 1.9 на 6–12 месяцев или на 12 месяцев и более. Прежняя версия
модуля считала, что Ксрока в формуле нет; текст редакции 24.04.2026 это
опровергает.
"""

from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone, timedelta
from typing import Any, Literal

Category = Literal[
    "office",
    "industrial",
    "social",
    "hotel",
    "mededu",
    "private_education",
    "sport",
    "culture",
]
Mode = Literal["new", "reconstruction", "ons"]
TtkPosition = Literal["inside", "outside"]

# Кзатр устанавливается не постановлением, а приказом ДИиПП (п. 1.14.1), и он
# не константа. Действующая редакция приказа ДИПП-ПР-34/20 от 28.02.2020 — в
# редакции приказа от 10.03.2026: Кзатр равен 166,23078 с 01.01.2026, а начиная
# со второго квартала 2026 года корректируется с первого числа первого месяца
# каждого квартала на обобщённый индекс изменения стоимости строительства за
# последний месяц предыдущего квартала к декабрю 2025 года.
#
# Прежняя редакция (приказ ДИПП-ПР-35/25 от 11.02.2025) давала 138,11132 с
# 01.01.2025 и индекс к декабрю 2024 года — на 2026 год она не действует.
#
# Зашитое число протухает раз в три месяца молча, поэтому значение вводится
# вместе с кварталом, к которому относится, и расчёт говорит, когда квартал
# сменился. До начала индексации оно установлено приказом точно и сверки не
# требует.
KZATR_BASE = 166.23078
KZATR_BASE_FROM = date(2026, 1, 1)
KZATR_DEFAULT = KZATR_BASE
KZATR_INDEXATION_FROM_QUARTER = "2026-Q2"
# Имя с «to» — потому что значение всегда стоит после предлога «к».
KZATR_INDEX_BASE_TO = "декабрю 2025 года"
KZATR_SOURCE = (
    "приказ ДИиПП ДИПП-ПР-34/20 от 28.02.2020 в редакции приказа от 10.03.2026: "
    "166,23078 с 01.01.2026, со второго квартала 2026 года — ежеквартальная "
    "корректировка на обобщённый индекс изменения стоимости строительства к "
    "декабрю 2025 года"
)
# Переходное положение того же приказа: квартальная корректировка не
# применяется к заявлениям сторон об изменении соглашений, заключённым до его вступления в
# силу, — кроме увеличения общей площади МПТ и только в части прироста.
KZATR_TRANSITION = (
    "Квартальная корректировка не применяется к заявлениям сторон об изменении соглашений, "
    "заключённым до вступления приказа от 10.03.2026 в силу, за исключением "
    "увеличения общей площади МПТ и только в части прироста такой площади."
)


# Обобщённые индексы изменения стоимости строительства к декабрю 2025 года —
# строка «Строительство» из распоряжения ДЭПР города Москвы № ДПР-Р-25/26 от
# 28.09.2026 (утверждает индексы на сентябрь 2026, таблица январь–сентябрь;
# март и июнь в ней те же, что в прежнем распоряжении № ДПРР-18-26 от
# 29.07.2026). Для квартала берётся индекс за последний месяц предыдущего
# квартала, как велит приказ ДИиПП: 2026-Q2 — март (1,0072), 2026-Q3 — июнь
# (1,0229), 2026-Q4 — сентябрь (1,0394). Квартал, которого здесь нет, честно
# остаётся без числа — /status напомнит принести следующее распоряжение, а не
# промолчит со старым Кзатр.
KZATR_INDICES_TO_DEC2025: dict[str, float] = {
    "2026-Q2": 1.0072,
    "2026-Q3": 1.0229,
    "2026-Q4": 1.0394,
}
KZATR_INDICES_SOURCE = (
    "распоряжение ДЭПР Москвы № ДПР-Р-25/26 от 28.09.2026 (март, июнь, сентябрь; "
    "март и июнь — как в № ДПРР-18-26 от 29.07.2026), строка «Строительство», "
    "индексы к декабрю 2025 года"
)


def kzatr_for_quarter(quarter: str) -> float | None:
    """Кзатр квартала: база приказа × индекс к декабрю 2025 года.

    До начала индексации — база как есть; для квартала без утверждённого
    индекса — None: старое число выглядело бы как посчитанное.
    """
    key = str(quarter or "")
    if not key:
        return None
    if not quarter_is_indexed(key):
        return KZATR_BASE
    index = KZATR_INDICES_TO_DEC2025.get(key)
    if index is None:
        return None
    return round(KZATR_BASE * index, 5)


def moscow_today() -> date:
    return datetime.now(timezone(timedelta(hours=3))).date()


def missing_index(quarter: str) -> str:
    return (f"Кзатр за {quarter} не подтверждён. Автоматический расчёт льготы МПТ "
            "недоступен. Для оценки можно выбрать ручной сценарий.")


def quarter_of(day: date) -> str:
    return f"{day.year}-Q{(day.month - 1) // 3 + 1}"


def quarter_is_indexed(quarter: str) -> bool:
    """До второго квартала 2026 года Кзатр установлен приказом и не двигается."""
    return str(quarter or "") >= KZATR_INDEXATION_FROM_QUARTER


NORMATIVE_SNAPSHOT = (
    "ПП Москвы № 1874-ПП от 31.12.2019 · приложение 3, таблицы 1 и 2 "
    "в действующей редакции (Кмест), приложение 1 (формула с Ксрок, пороги, "
    "условия) · "
    "Кзатр — приказ ДИиПП ДИПП-ПР-34/20 в редакции "
    "от 10.03.2026, со второго квартала 2026 года пересматривается ежеквартально"
)

# Что 1874-ПП говорит (и чего не говорит) о существующих площадях и рабочих
# местах — один источник для Платона, справки и выжимки docs/normative.
# Прочитанные тексты перечислены в EDITION_READ: утверждение «правила нет»
# относится к ним, а не к «выжимкам».
EDITION_READ = (
    "1874-ПП в редакции 1159-ПП от 24.04.2026 — сводный текст КонсультантПлюс "
    "(сохранён 04.05.2026, прислан владельцем 06.10.2026), и обе последующие "
    "поправки: 1965-ПП от 21.07.2026 (по обзору КонсультантПлюс — перечень "
    "земельных участков соглашения) и 2072-ПП от 30.07.2026 (прочитан целиком, "
    "base.garant.ru/414766025)."
)
EXISTING_AREA_RULE = (
    "п. 1.14.1: Sмпт — «общая площадь планируемого к строительству места "
    "приложения труда или величина прироста общей площади по сравнению с "
    "первоначальным размером общей площади планируемого к реконструкции места "
    "приложения труда»; парковки, гаражи, склады и складские площадки не "
    "учитываются (сноска 2). Реконструкция МПТ по п. 1.3.15 — изменение "
    "параметров, «влекущие прирост общей площади реконструируемого места "
    "приложения труда»: без прироста это не реконструкция МПТ, и льготы нет. "
    "Порог п. 3.1 (5 000 м² для офисов) тоже применяется к приросту. Слов "
    "«снос» и правила о зачёте сносимых площадей в тексте нет; строительство на "
    "месте сносимых объектов — строительство (ГрК РФ, ст. 1, п. 13)."
)
WORKPLACES_RULE = (
    "Словосочетание «рабочие места» в тексте 1874-ПП (редакция 24.04.2026) не "
    "встречается ни разу. «Место приложения труда» по п. 1.3.9 — объект "
    "капитального строительства или помещение соответствующего ВРИ, а не "
    "рабочее место. Льгота = 1000 ₽/м² × Sмпт × Кзатр × Кмест × Ксрок "
    "считается от площади; норматива «м² на рабочее место», правила «только по "
    "вновь создаваемым рабочим местам» и зачёта существующих мест нет. Условие "
    "льготы — создание МПТ, регистрация права собственности и его профильное "
    "использование."
)
ROUTE_RULE = (
    "п. 1.1 Порядка (ред. 24.04.2026): статус присваивается проекту, связанному "
    "с реконструкцией МПТ, со строительством (реконструкцией) МПТ при "
    "реализации договоров о КРТ, а также проекту в рамках инфраструктурного "
    "договора; п. 1.3.14: для инфраструктурного договора создание МПТ — его "
    "строительство. 2072-ПП (п. 2.1, с 30.07.2026) заменил в п. 1.1 "
    "«со строительством (реконструкцией)» на «с реконструкцией» и «создание» "
    "на «реконструкция»: соглашение МПТ теперь только о реконструкции, в том "
    "числе в КРТ, а строительство МПТ — через инфраструктурный договор "
    "(3135-ПП). Квалифицирует проект город: ДИиПП и Межведомственная комиссия."
)

CATEGORY_LABELS: dict[str, str] = {
    "office": "Деловое управление / наука / торговля / развлечения / общепит",
    "industrial": "Производственная деятельность (кроме складов и складских площадок)",
    "social": "Социальное обслуживание (кроме общежитий) / бытовое обслуживание",
    "hotel": "Гостиница",
    "mededu": "Здравоохранение / образование и просвещение",
    "private_education": "Образование и просвещение",
    "sport": "Спорт",
    "culture": "Культурное развитие (кроме парков, цирков и зверинцев)",
}

# Графы таблицы 1 приложения 3 в действующей редакции постановления.
COLUMN_BUSINESS = "business"                    # графа 3
COLUMN_SOCIAL = "social"                        # графа 4
COLUMN_HOTEL = "hotel"                          # графа 5
COLUMN_INDUSTRIAL = "industrial"                # графа 6
COLUMN_MEDEDU = "mededu"                        # графа 7
COLUMN_PRIVATE_EDUCATION = "private_education"  # графа 8
COLUMN_SPORT = "sport"                          # графа 9
COLUMN_CULTURE = "culture"                      # графа 10

_COLUMN_GRAPHS = {
    COLUMN_BUSINESS: 3,
    COLUMN_SOCIAL: 4,
    COLUMN_HOTEL: 5,
    COLUMN_INDUSTRIAL: 6,
    COLUMN_MEDEDU: 7,
    COLUMN_PRIVATE_EDUCATION: 8,
    COLUMN_SPORT: 9,
    COLUMN_CULTURE: 10,
}

CATEGORY_COLUMN: dict[str, str] = {
    "office": COLUMN_BUSINESS,
    "industrial": COLUMN_INDUSTRIAL,
    "social": COLUMN_SOCIAL,
    "mededu": COLUMN_MEDEDU,
    "private_education": COLUMN_PRIVATE_EDUCATION,
    "sport": COLUMN_SPORT,
    "culture": COLUMN_CULTURE,
    "hotel": COLUMN_HOTEL,
}

# Пороги — пункты 3.1.1–3.1.3 Перечня и пункт 4.2 (гостиницы).
MIN_AREA_SQM: dict[str, float] = {
    "office": 5_000.0,        # п. 3.1.2
    "industrial": 2_000.0,    # п. 3.1.1
    "social": 2_000.0,        # п. 3.1.1
    "mededu": 2_000.0,        # п. 3.1.1
    "private_education": 2_000.0,
    "sport": 2_000.0,
    "culture": 2_000.0,
    "hotel": 3_000.0,         # п. 4.2
}
MIXED_USE_MIN_AREA_SQM = 5_000.0  # п. 3.1.3
HOTEL_ROOMS_MIN_SHARE = 0.75      # п. 4.2: номерной фонд не менее 75%
# п. 1.14.1, 1.14.2: Ксрок — 1, а повышенные значения выбирает сам инвестор
# уведомлением о досрочной регистрации права собственности на МПТ.
KTERM_VALUES: dict[float, str] = {
    1.0: "обычный срок регистрации права собственности на МПТ",
    1.05: "инвестор уведомил о регистрации права собственности на МПТ "
          "раньше срока п. 1.9 на 6–12 месяцев",
    1.1: "инвестор уведомил о регистрации права собственности на МПТ "
         "раньше срока п. 1.9 на 12 месяцев и более",
}

# Таблица 1 приложения 3: центральные районы, районы на границе ТТК и
# остальные районы Москвы. Для второй строки приведены значения за внешней
# границей ТТК; внутри кольца статус МПТ блокируется при расчёте.
# Исторические названия поселений сохранены в третьей строке для ранее
# сохранённых проектов; их коэффициенты совпадают с актуальными районами.
KMEST_GROUPS: tuple[tuple[dict[str, float], tuple[str, ...]], ...] = (
    (
        {
            COLUMN_BUSINESS: 0.0,
            COLUMN_SOCIAL: 0.3,
            COLUMN_HOTEL: 0.5,
            COLUMN_INDUSTRIAL: 0.0,
            COLUMN_MEDEDU: 0.3,
            COLUMN_PRIVATE_EDUCATION: 0.8,
            COLUMN_SPORT: 0.8,
            COLUMN_CULTURE: 0.8,
        },
        (
         "Арбат", "Замоскворечье", "Тверской", "Якиманка"
        ),
    ),
    (
        {
            COLUMN_BUSINESS: 0.7,
            COLUMN_SOCIAL: 0.3,
            COLUMN_HOTEL: 0.5,
            COLUMN_INDUSTRIAL: 0.8,
            COLUMN_MEDEDU: 0.3,
            COLUMN_PRIVATE_EDUCATION: 0.8,
            COLUMN_SPORT: 0.8,
            COLUMN_CULTURE: 0.8,
        },
        (
         "Алексеевский", "Аэропорт", "Басманный", "Беговой",
         "Гагаринский", "Даниловский", "Донской", "Дорогомилово",
         "Красносельский", "Лефортово", "Марьина Роща", "Мещанский",
         "Нижегородский", "Печатники", "Пресненский", "Раменки",
         "Савеловский", "Сокольники", "Таганский", "Хамовники",
         "Хорошевский", "Южнопортовый"
        ),
    ),
    (
        {
            COLUMN_BUSINESS: 0.7,
            COLUMN_SOCIAL: 0.3,
            COLUMN_HOTEL: 0.5,
            COLUMN_INDUSTRIAL: 0.8,
            COLUMN_MEDEDU: 0.3,
            COLUMN_PRIVATE_EDUCATION: 0.8,
            COLUMN_SPORT: 0.8,
            COLUMN_CULTURE: 0.8,
        },
        (
         "Академический", "Алтуфьевский", "Бабушкинский", "Бекасово",
         "Бескудниковский", "Бибирево", "Бирюлево Восточное", "Бирюлево Западное",
         "Богородское", "Братеево", "Бутырский", "Вешняки",
         "Внуково", "Войковский", "Вороново", "Восточное Дегунино",
         "Восточное Измайлово", "Восточный", "Выхино-Жулебино", "Головинский",
         "Гольяново", "Дмитровский", "Западное Дегунино", "Зюзино",
         "Зябликово", "Ивановское", "Измайлово", "Капотня",
         "Коммунарка", "Коньково", "Коптево", "Косино-Ухтомский",
         "Котловка", "Краснопахорский", "Крылатское", "Крюково",
         "Кузьминки", "Кунцево", "Куркино", "Левобережный",
         "Лианозово", "Ломоносовский", "Лосиноостровский", "Люблино",
         "Марфино", "Марьино", "Матушкино", "Метрогородок",
         "Митино", "Можайский", "Молжаниновский", "Москворечье-Сабурово",
         "Нагатино-Садовники", "Нагатинский Затон", "Нагорный", "Некрасовка",
         "Новогиреево", "Новокосино", "Ново-Переделкино", "Обручевский",
         "Орехово-Борисово Северное", "Орехово-Борисово Южное", "Останкинский", "Отрадное",
         "Очаково-Матвеевское", "Перово", "Покровское-Стрешнево", "Преображенское",
         "Проспект Вернадского", "Ростокино", "Рязанский", "Савелки",
         "Свиблово", "Северное Бутово", "Северное Измайлово", "Северное Медведково",
         "Северное Тушино", "Северный", "Силино", "Сокол",
         "Соколиная Гора", "Солнцево", "Старое Крюково", "Строгино",
         "Текстильщики", "Теплый Стан", "Тимирязевский", "Троицк",
         "Тропарево-Никулино", "Филевский Парк", "Фили-Давыдково", "Филимонковский",
         "Ховрино", "Хорошево-Мневники", "Царицыно", "Черемушки",
         "Чертаново Северное", "Чертаново Центральное", "Чертаново Южное", "Щербинка",
         "Щукино", "Южное Бутово", "Южное Медведково", "Южное Тушино",
         "Ярославский", "Ясенево", "Московский", "Мосрентген",
         "Сосенское", "Внуковское", "Воскресенское", "Десеновское",
         "Киевский", "Кленовское", "Кокошкино", "Марушкинское",
         "Михайлово-Ярцевское", "Новофедоровское", "Первомайское", "Роговское",
         "Рязановское", "Щаповское"
        ),
    ),
)

# Таблица 2 приложения 3 применяется приоритетно к деловому управлению,
# научной деятельности, торговле, развлечениям и общественному питанию.
# Для объекта допускается полный кадастровый номер: сравнивается его квартал.
PRIORITY_CADASTRAL_QUARTERS: frozenset[str] = frozenset((
    "77:02:0007002", "77:02:0007003", "77:02:0009001", "77:02:0009002",
    "77:02:0009003", "77:02:0009004", "77:02:0017001", "77:03:0004009",
    "77:03:0004010", "77:03:0004011", "77:03:0005025", "77:03:0006001",
    "77:03:0006002", "77:03:0006007", "77:03:0006008", "77:03:0006009",
    "77:03:0006026", "77:04:0001008", "77:04:0001010", "77:04:0001012",
    "77:04:0001013", "77:04:0001014", "77:04:0001015", "77:04:0001016",
    "77:04:0001017", "77:04:0001018", "77:04:0001019", "77:04:0001020",
    "77:04:0002001", "77:04:0002002", "77:04:0002003", "77:04:0002004",
    "77:04:0002020", "77:04:0003001", "77:04:0003002", "77:04:0003003",
    "77:04:0003004", "77:04:0003005", "77:04:0003006", "77:05:0005006",
    "77:05:0005008", "77:05:0006001", "77:05:0006004", "77:05:0006005",
    "77:05:0007002", "77:05:0007003", "77:05:0007004", "77:05:0008001",
    "77:05:0009001", "77:05:0009004", "77:05:0009005", "77:05:0010001",
    "77:07:0002003", "77:07:0012002", "77:07:0012004", "77:07:0012005",
    "77:07:0012006", "77:07:0012007", "77:07:0012008", "77:07:0014001",
    "77:07:0014002", "77:09:0001015", "77:09:0001027", "77:09:0001028",
    "77:09:0001029", "77:09:0002025", "77:09:0002029", "77:09:0002030",
    "77:09:0002031", "77:09:0003024", "77:09:0003025", "77:09:0003026",
    "77:16:0010105", "77:16:0060101", "77:08:0010013", "77:08:0010015",
    "77:08:0012001", "77:08:0012002", "77:08:0012003", "77:08:0012004",
    "77:08:0012005", "77:09:0005005", "77:09:0005009", "77:09:0005010",
    "77:09:0005011", "77:09:0005012", "77:09:0005013", "77:09:0005016",
    "77:17:0120303", "77:17:0130206", "77:17:0120316", "77:17:0120106",
    "77:17:0120305", "77:09:0005008", "77:09:0005014", "77:01:0004034",
    "77:01:0004040", "77:01:0004041", "77:01:0004042"
))
# Прежняя версия называла поселения ТиНАО по-district'ному. Сохранённый проект
# с такими именами не должен падать — но и молча считаться по другой строке
# таблицы тоже: имена сведены к постановлению, расхождение попадает в ответ.
LEGACY_DISTRICT_ALIASES: dict[str, str] = {
    "Вороновское": "Вороново",
    "Краснопахорское": "Краснопахорский",
    "Филимонковское": "Филимонковский",
}


class MptCalculationError(ValueError):
    pass


@dataclass(frozen=True)
class MptInput:
    category: Category
    district: str
    area_sqm: float
    cadastral_number: str = ""
    mode: Mode = "new"
    ttk_position: TtkPosition | None = None
    parking_sqm: float = 0.0
    garages_sqm: float = 0.0
    warehouse_inside_sqm: float = 0.0
    warehouse_yard_sqm: float = 0.0
    hotel_rooms_sqm: float = 0.0
    # Примечание к таблице приложения 3: если назначение соответствует
    # нескольким ВРИ из граф 3 и 4, коэффициенты применяются пропорционально
    # площади с соответствующим видом использования. Пусто — весь объект идёт
    # по графе выбранной категории.
    area_business_sqm: float = 0.0
    area_social_sqm: float = 0.0
    kzatr: float | None = None
    kzatr_quarter: str = ""
    # Переходное положение приказа от 10.03.2026: по соглашению, заключённому
    # до его вступления в силу, коэффициент не индексируется поквартально.
    # Прирост площади — исключение, к нему индексация применяется.
    kzatr_fixed_by_agreement: bool = False
    ons_readiness_pct: float = 0.0
    ons_registered_before_2019_11_01: bool | None = None
    # Площадь МПТ, которая уже стоит на участке: до реконструкции или в
    # сносимых зданиях. При реконструкции п. 1.14.1 берёт Sмпт как прирост, и
    # тогда area_sqm — площадь ПОСЛЕ реконструкции. При строительстве (в том
    # числе на месте сносимых объектов — ГрК РФ, ст. 1, п. 13) формула берёт
    # всю планируемую площадь: зачёта сносимых площадей в ней нет, поле только
    # показывает, что дала бы квалификация проекта как реконструкции.
    # 0 — не задано: площадь до реконструкции уже вычтена в area_sqm.
    existing_area_sqm: float = 0.0
    # Ксрок (п. 1.14.1): 1, если инвестор не заявлял досрочную регистрацию.
    kterm: float = 1.0
    kzatr_manual: bool = False
    kzatr_agreement_increase: bool = False


@dataclass(frozen=True)
class MptResult:
    benefit_rub: float
    # Что дала бы формула, будь условия соблюдены. Нужно, чтобы отказ читался
    # как отказ, а не как поломка расчёта.
    potential_benefit_rub: float
    eligible_area_sqm: float
    excluded_area_sqm: float
    warehouse_counted_sqm: float
    warehouse_excluded_sqm: float
    existing_area_sqm: float
    # Площадь после минус существующая — со знаком: отрицательный прирост и
    # есть ответ «строим меньше, чем было».
    area_increment_sqm: float
    kmest: float
    kterm: float
    kmest_source: str
    kmest_column: str
    kmest_mix: tuple[tuple[str, float, float], ...]
    kzatr: float
    kzatr_quarter: str
    readiness_factor: float
    minimum_area_sqm: float
    eligible_for_minimum: bool
    eligible_for_status: bool
    blockers: tuple[str, ...]
    warnings: tuple[str, ...]
    formula: str
    normative_snapshot: str
    calculation_date: str
    kzatr_mode: str

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["warnings"] = list(self.warnings)
        payload["blockers"] = list(self.blockers)
        payload["kmest_mix"] = [
            {"column": column, "area_sqm": area, "kmest": value}
            for column, area, value in self.kmest_mix
        ]
        return payload


def _district_key(name: str) -> str:
    return " ".join(str(name or "").replace("ё", "е").lower().split())


_DISTRICT_GROUP: dict[str, int] = {}
_DISTRICT_CANONICAL: dict[str, str] = {}
for _index, (_values, _names) in enumerate(KMEST_GROUPS):
    for _name in _names:
        _DISTRICT_CANONICAL.setdefault(_district_key(_name), _name)
        _DISTRICT_GROUP.setdefault(_district_key(_name), _index)
for _legacy, _actual in LEGACY_DISTRICT_ALIASES.items():
    _DISTRICT_CANONICAL[_district_key(_legacy)] = _actual
    _DISTRICT_GROUP[_district_key(_legacy)] = _DISTRICT_GROUP[_district_key(_actual)]

ALL_DISTRICTS: tuple[str, ...] = tuple(
    sorted({name for _values, names in KMEST_GROUPS for name in names})
)


def canonical_district(name: str) -> str:
    district = _DISTRICT_CANONICAL.get(_district_key(name))
    if not district:
        raise MptCalculationError(
            "Район не найден в приложении 3 к 1874-ПП. Проверьте название по таблице."
        )
    return district


def district_group(name: str) -> int:
    return _DISTRICT_GROUP[_district_key(canonical_district(name))]


def cadastral_quarter(cadastral_number: str | None) -> str | None:
    number = str(cadastral_number or "").strip()
    if not number:
        return None
    match = re.fullmatch(r"(77:\d{2}:\d{7})(?::\d+)?", number)
    if not match:
        raise MptCalculationError(
            "Укажите кадастровый квартал 77:XX:XXXXXXX или полный кадастровый номер участка."
        )
    return match.group(1)


def kmest_for(
    category: str,
    district: str,
    cadastral_number: str | None = None,
) -> tuple[float, str, str]:
    if category not in CATEGORY_LABELS:
        raise MptCalculationError("Неизвестная категория МПТ.")
    canonical = canonical_district(district)
    quarter = cadastral_quarter(cadastral_number)
    column = CATEGORY_COLUMN[category]
    if category == "office" and quarter in PRIORITY_CADASTRAL_QUARTERS:
        return (
            0.8,
            f"Приложение 3, таблица 2, кадастровый квартал {quarter}",
            column,
        )
    group = district_group(canonical)
    value = float(KMEST_GROUPS[group][0][column])
    graph = _COLUMN_GRAPHS[column]
    return value, f"Приложение 3, таблица 1, графа {graph}, строка {group + 1}: {canonical}", column


def _thousands(value: float) -> str:
    return f"{value:,.0f}".replace(",", " ")


def _finite(label: str, value: float) -> float:
    value = float(value)
    # NaN не меньше нуля и не больше — любое сравнение с ним ложно, поэтому
    # проверка «< 0» его пропускала, а бесконечность проходила как обычное
    # число. Дальше расчёт давал nan/inf, и FastAPI отдавал его как null.
    if not math.isfinite(value):
        raise MptCalculationError(f"{label} должна быть числом.")
    if value < 0:
        raise MptCalculationError(f"{label} не может быть отрицательной.")
    return value


def calculate_mpt_benefit(data: MptInput, *, today: date | None = None) -> MptResult:
    today = today or moscow_today()
    category = str(data.category)
    if category not in CATEGORY_LABELS:
        raise MptCalculationError("Неизвестная категория МПТ.")
    if data.mode not in {"new", "reconstruction", "ons"}:
        raise MptCalculationError("Неизвестный сценарий расчёта.")

    area = _finite("Площадь МПТ", data.area_sqm)
    if area <= 0:
        raise MptCalculationError("Площадь МПТ должна быть больше нуля.")
    parking = _finite("Площадь парковок", data.parking_sqm)
    garages = _finite("Площадь гаражей", data.garages_sqm)
    warehouse = _finite("Площадь склада внутри здания", data.warehouse_inside_sqm)
    yard = _finite("Площадь открытой складской площадки", data.warehouse_yard_sqm)
    rooms = _finite("Площадь номерного фонда", data.hotel_rooms_sqm)
    part_business = _finite("Площадь по графе 3", data.area_business_sqm)
    part_social = _finite("Площадь по графе 4", data.area_social_sqm)
    existing = _finite("Существующая площадь МПТ", data.existing_area_sqm)
    if existing < 0:
        raise MptCalculationError("Существующая площадь МПТ не может быть отрицательной.")
    kterm = _finite("Ксрок", data.kterm)
    kterm = next((value for value in KTERM_VALUES if abs(value - kterm) < 1e-9), kterm)
    if kterm not in KTERM_VALUES:
        raise MptCalculationError("Ксрок по п. 1.14.1 равен 1; 1,05 или 1,1.")
    current_quarter = quarter_of(today)
    stated_quarter = str(data.kzatr_quarter or "").strip()
    # Для расчёта участка main уже передаёт явную пару (квартал, ставка).
    # Не заменяем её ставкой дня запуска. Внешний API проверяет свой квартал.
    quoted = bool(stated_quarter and data.kzatr is not None)
    expected = kzatr_for_quarter(stated_quarter if quoted else current_quarter)
    # Изменение согласованной площади нельзя вывести из физической реконструкции.
    if data.kzatr_fixed_by_agreement and data.kzatr_agreement_increase:
        raise MptCalculationError(
            "Прирост площади по соглашению рассчитывается отдельно без фиксации прежнего Кзатр.")
    if data.kzatr_manual and data.kzatr_fixed_by_agreement:
        raise MptCalculationError("Выберите один режим Кзатр.")
    if data.kzatr_fixed_by_agreement or data.kzatr_manual:
        if data.kzatr is None:
            raise MptCalculationError("Укажите Кзатр вручную для выбранного режима.")
        mode = "agreement" if data.kzatr_fixed_by_agreement else "manual"
    else:
        if expected is None:
            raise MptCalculationError(missing_index(stated_quarter if quoted else current_quarter))
        # Сторонние явные значения в прежних расчётах остаются вводом пользователя.
        mode = "manual" if data.kzatr is not None and data.kzatr != expected else "automatic"
        if data.kzatr is None:
            if stated_quarter and stated_quarter != current_quarter:
                raise MptCalculationError("Квартал Кзатр изменился. Обновите расчёт.")
            stated_quarter = current_quarter
    kzatr = _finite("Кзатр", data.kzatr if data.kzatr is not None else expected)
    if kzatr <= 0:
        raise MptCalculationError("Кзатр должен быть больше нуля.")

    kmest, kmest_source, column = kmest_for(
        category, data.district, data.cadastral_number
    )

    # Пропорция по примечанию к таблице приложения 3.
    split = part_business > 0 or part_social > 0
    if split:
        if category == "hotel":
            raise MptCalculationError(
                "Гостиница — отдельная графа 5; распределять её площадь между "
                "графами 2 и 3 постановление не предусматривает."
            )
        if abs(part_business + part_social - area) > 0.5:
            raise MptCalculationError(
                f"Сумма площадей по графам ({part_business + part_social:.0f} м²) "
                f"не совпадает с общей площадью ({area:.0f} м²)."
            )

    warnings: list[str] = []
    blockers: list[str] = []
    warehouse_counted = 0.0
    if category == "industrial":
        # Графа 2 прямо исключает склады и складские площадки из
        # производственного вида разрешённого использования.
        warehouse_counted = min(warehouse, area * 0.25)
        warehouse_excluded = max(warehouse - warehouse_counted, 0.0)
        eligible_area = area - parking - garages - yard - warehouse_excluded
        if warehouse > area * 0.25:
            warnings.append(
                "Склад внутри здания превышает 25% базовой площади: превышение исключено из Sмпт."
            )
        warnings.append(
            "Приложение 3 исключает склады и складские площадки из производственного "
            "вида разрешённого использования; долю склада нужно подтвердить экспликацией."
        )
    elif category == "hotel":
        warehouse_excluded = 0.0
        eligible_area = area - parking - garages
        if warehouse or yard:
            warnings.append(
                "Для гостиницы склад и открытая складская площадка не вычитаются "
                "автоматически: базовая площадь должна включать только помещения, "
                "допустимые требованиями к типу и категории средства размещения."
            )
    else:
        warehouse_excluded = warehouse
        eligible_area = area - parking - garages - warehouse - yard

    components = parking + garages if category == "hotel" else parking + garages + warehouse + yard
    if components > area:
        warnings.append("Сумма исключаемых компонент превышает базовую площадь — проверьте ТЭП.")
    eligible_area = max(eligible_area, 0.0)
    excluded_area = max(area - eligible_area, 0.0)
    after_area = eligible_area
    increment = after_area - existing
    if data.mode == "reconstruction" and existing > 0:
        # п. 1.14.1: при реконструкции Sмпт — прирост общей площади МПТ. Это
        # обязательная формула, а не справка: площадь после реконструкции не
        # больше прежней — льготы нет, и это отказ, а не ноль из ниоткуда.
        eligible_area = max(increment, 0.0)

    # --- условия присвоения статуса ------------------------------------------
    # ТТК в постановлении не коэффициент, а условие: п. 1.2 и 3.5 требуют, чтобы
    # МПТ располагался за внешними границами ТТК; исключение — гостиницы.
    # Прежняя версия трактовала его как множитель Кмест и спрашивала только у
    # двух категорий в одной группе районов.
    if category != "hotel":
        if data.ttk_position not in {"inside", "outside"}:
            raise MptCalculationError(
                "Укажите положение участка относительно ТТК: статус присваивается "
                "только за внешними границами Третьего транспортного кольца (п. 1.2)."
            )
        if data.ttk_position == "inside":
            blockers.append(
                "Участок внутри ТТК: статус МПТ не присваивается (п. 1.2, п. 3.5). "
                "Исключение сделано только для гостиниц."
            )

    mixed = split and part_business > 0 and part_social > 0
    minimum = MIXED_USE_MIN_AREA_SQM if mixed else MIN_AREA_SQM[category]
    meets_minimum = eligible_area >= minimum
    if not meets_minimum:
        blockers.append(
            f"Sмпт {_thousands(eligible_area)} м² ниже минимума "
            f"{_thousands(minimum)} м² (п. 3.1): статус не присваивается."
        )

    if category == "hotel":
        share = rooms / eligible_area if eligible_area else 0.0
        if rooms <= 0:
            warnings.append(
                "Не задана площадь номерного фонда: п. 4.2 требует не менее 75% "
                "общей площади гостиницы — условие не проверено."
            )
        elif share < HOTEL_ROOMS_MIN_SHARE:
            blockers.append(
                f"Номерной фонд {share * 100:.1f}% от площади гостиницы при минимуме "
                "75% (п. 4.2): статус не присваивается."
            )

    readiness_factor = 1.0
    if data.mode == "ons":
        readiness = float(data.ons_readiness_pct)
        if not math.isfinite(readiness) or not 0 <= readiness < 100:
            raise MptCalculationError("Готовность ОНС должна быть от 0 до 99,99%.")
        if data.ons_registered_before_2019_11_01 is not True:
            raise MptCalculationError(
                "Льгота по п. 1.14.2 применяется к ОНС, права на которые "
                "зарегистрированы до 1 ноября 2019 г. включительно."
            )
        readiness_factor = 1.0 - readiness / 100.0

    if data.mode == "reconstruction" and existing > 0:
        if increment <= 0:
            blockers.append(
                f"Прирост площади МПТ {_thousands(increment)} м² "
                f"({_thousands(after_area)} м² "
                f"после реконструкции против {_thousands(existing)} м² до неё): при "
                "реконструкции Sмпт — прирост общей площади (п. 1.14.1), а его нет; "
                "без прироста это и не реконструкция МПТ (п. 1.3.15)."
            )
        else:
            warnings.append(
                f"Реконструкция: Sмпт — прирост {_thousands(increment)} м² к "
                f"существующим {_thousands(existing)} м² (п. 1.14.1)."
            )
    elif data.mode == "reconstruction":
        warnings.append(
            "При реконструкции Sмпт — прирост общей площади к первоначальной "
            "(п. 1.14.1), а не полная площадь объекта."
        )
    elif existing > 0:
        warnings.append(
            f"Существующие (сносимые) {_thousands(existing)} м² в Sмпт не "
            "зачитываются: при строительстве, в том числе на месте сносимых "
            "объектов (ГрК РФ, ст. 1, п. 13), п. 1.14.1 берёт общую площадь "
            "планируемого МПТ; правила о зачёте сносимых площадей в 1874-ПП нет. "
            "Если проект будет квалифицирован как реконструкция, Sмпт = прирост "
            f"{_thousands(increment)} м²"
            + (" — льготы не будет (п. 1.3.15: реконструкция МПТ влечёт прирост)."
               if increment <= 0 else ".")
            + " Квалификацию и маршрут (соглашение МПТ или инфраструктурный "
            "договор 3135-ПП) определяет город, а не калькулятор."
        )
    if kmest == 0:
        warnings.append("Кмест = 0 по приложению 3: расчётная льгота равна нулю.")
    if kterm != 1.0:
        warnings.append(
            f"Ксрок {kterm:g}: {KTERM_VALUES[kterm]} (п. 1.14.1). Это обязательство "
            "инвестора, заявленное при подаче документов, а не свойство объекта."
        )
    if mode == "manual":
        warnings.append("Ручной сценарий Кзатр. Значение не подтверждено как нормативное.")
    if data.kzatr_fixed_by_agreement:
        # Индексации нет — сверять квартал не с чем, ругаться не на что.
        warnings.append(
            f"Кзатр {kzatr:g} принят зафиксированным по ранее заключённому "
            f"соглашению. {KZATR_TRANSITION}"
        )
    elif mode == "manual" and data.kzatr_manual:
        pass
    elif not quarter_is_indexed(stated_quarter or current_quarter):
        # До второго квартала 2026 года значение установлено приказом прямо.
        pass
    elif not stated_quarter:
        warnings.append(
            f"Кзатр {kzatr:g} принят без указания квартала. Базовое значение "
            f"{KZATR_BASE} установлено с 01.01.2026, а со второго квартала "
            f"2026 года корректируется каждый квартал на индекс стоимости "
            f"строительства к {KZATR_INDEX_BASE_TO} (приказ ДИиПП от "
            f"10.03.2026); сейчас {current_quarter} — сверьте действующее значение."
        )
    elif stated_quarter != current_quarter:
        warnings.append(
            f"Кзатр относится к {stated_quarter}, а сейчас {current_quarter}: "
            "с первого числа каждого квартала коэффициент пересматривается."
        )

    kmest_mix: tuple[tuple[str, float, float], ...] = ()
    if split and area > 0:
        # Исключения (парковки, гаражи, склад) снимаются пропорционально: какая
        # часть площади к какой графе относится, постановление берёт по ВРИ, а
        # не по тому, где именно стоит парковка.
        scale = eligible_area / area
        business_area = part_business * scale
        social_area = part_social * scale
        k_business = kmest_for(
            "office", data.district, data.cadastral_number
        )[0]
        k_social = kmest_for("social", data.district)[0]
        weighted_sum = business_area * k_business + social_area * k_social
        kmest = weighted_sum / eligible_area if eligible_area else 0.0
        kmest_mix = (
            (COLUMN_BUSINESS, business_area, k_business),
            (COLUMN_SOCIAL, social_area, k_social),
        )
        # Пробел как разделитель тысяч ставится в самих числах: глобальный
        # `replace(",", " ")` съедал бы и запятые предложения.
        kmest_source = (
            f"Приложение 3, примечание: графа 3 — {_thousands(business_area)} м² × "
            f"{k_business}, графа 4 — {_thousands(social_area)} м² × {k_social}"
        )
        if mixed:
            warnings.append(
                "Назначение по нескольким ВРИ из граф 3 и 4: коэффициенты применены "
                "пропорционально площади (примечание к таблице приложения 3), порог — 5 000 м²."
            )
        if category == "industrial":
            warnings.append(
                "Послабление по складу в пределах 25% рассчитано для чисто "
                "производственного объекта; при смешанном назначении долю склада "
                "подтверждайте экспликацией."
            )

    potential = 1000.0 * eligible_area * readiness_factor * kzatr * kmest * kterm
    eligible_for_status = not blockers
    benefit = potential if eligible_for_status else 0.0

    pieces = ["1 000", f"{eligible_area:.2f}"]
    if data.mode == "ons":
        pieces.append(f"{readiness_factor:.6f}")
    pieces.extend([f"{kzatr:.5f}", f"{kmest:.2f}", f"Ксрок {kterm:.2f}"])
    formula = " × ".join(pieces) + f" = {potential:.2f} ₽"
    if not eligible_for_status:
        formula += " → 0,00 ₽: условия присвоения статуса не выполнены"

    if mode == "manual":
        formula = "Ручной сценарий · " + formula
    return MptResult(
        kzatr_mode=mode,
        benefit_rub=benefit,
        potential_benefit_rub=potential,
        eligible_area_sqm=eligible_area,
        excluded_area_sqm=excluded_area,
        warehouse_counted_sqm=warehouse_counted,
        warehouse_excluded_sqm=warehouse_excluded,
        existing_area_sqm=existing,
        area_increment_sqm=increment,
        kmest=kmest,
        kterm=kterm,
        kmest_source=kmest_source,
        kmest_column=column,
        kmest_mix=kmest_mix,
        kzatr=kzatr,
        kzatr_quarter=stated_quarter or current_quarter,
        readiness_factor=readiness_factor,
        minimum_area_sqm=minimum,
        eligible_for_minimum=meets_minimum,
        eligible_for_status=eligible_for_status,
        blockers=tuple(blockers),
        warnings=tuple(warnings),
        formula=formula,
        normative_snapshot=NORMATIVE_SNAPSHOT,
        calculation_date=today.isoformat(),
    )


def metadata() -> dict[str, Any]:
    today_quarter = quarter_of(moscow_today())
    current_kzatr = kzatr_for_quarter(today_quarter)
    source = KZATR_SOURCE
    if quarter_is_indexed(today_quarter):
        if current_kzatr is not None:
            source = (f"{KZATR_SOURCE}. Квартал {today_quarter}: "
                      f"{current_kzatr} = {KZATR_BASE} × "
                      f"{KZATR_INDICES_TO_DEC2025[today_quarter]} ({KZATR_INDICES_SOURCE})")
        else:
            source = missing_index(today_quarter)
    return {
        "categories": [{"value": key, "label": label, "column": CATEGORY_COLUMN[key]}
                       for key, label in CATEGORY_LABELS.items()],
        "districts": list(ALL_DISTRICTS),
        "priority_cadastral_quarters_count": len(PRIORITY_CADASTRAL_QUARTERS),
        "kmest_groups": [
            {"values": values, "districts": list(names)} for values, names in KMEST_GROUPS
        ],
        "minimum_area_sqm": MIN_AREA_SQM,
        "mixed_use_minimum_sqm": MIXED_USE_MIN_AREA_SQM,
        "hotel_rooms_min_share": HOTEL_ROOMS_MIN_SHARE,
        "kterm_values": [{"value": value, "label": label}
                         for value, label in KTERM_VALUES.items()],
        "kzatr_default": current_kzatr,
        # Квартал, которому дефолт соответствует: страница подставляет его в
        # поле квартала, и расчёт не ругается «значение не сверено» зря.
        "kzatr_default_quarter": today_quarter if current_kzatr is not None else "",
        "kzatr_indices_to_dec2025": KZATR_INDICES_TO_DEC2025,
        "kzatr_indices_source": KZATR_INDICES_SOURCE,
        "kzatr_base": KZATR_BASE,
        "kzatr_base_from": KZATR_BASE_FROM.isoformat(),
        "kzatr_source": source,
        "kzatr_indexation_from_quarter": KZATR_INDEXATION_FROM_QUARTER,
        "kzatr_index_base_to": KZATR_INDEX_BASE_TO,
        "kzatr_transition": KZATR_TRANSITION,
        "current_quarter": today_quarter,
        "ttk_required_outside": True,
        "normative_snapshot": NORMATIVE_SNAPSHOT,
    }


def agent_answer(
    *,
    category: str,
    district: str,
    ttk_position: str | None,
    mode: str,
    area_sqm: float,
    existing_area_sqm: float | None = None,
    cadastral_number: str | None = None,
    sqm_per_workplace: float | None = None,
    kterm: float | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Расчёт льготы МПТ для Платона — тем же движком, что и страница.

    Кзатр берётся действующего квартала, как на странице. Рабочие места
    считаются только по плотности, которую назвал человек: 1874-ПП её не
    задаёт, и своё число здесь выглядело бы нормой города.
    """
    today = today or moscow_today()
    quarter = quarter_of(today)
    kzatr = kzatr_for_quarter(quarter)
    if kzatr is None:
        return {"available": False, "reason": missing_index(quarter),
                "kzatr_quarter": quarter, "edition_read": EDITION_READ}
    payload = MptInput(
        category=category,  # type: ignore[arg-type]
        district=district,
        area_sqm=float(area_sqm),
        cadastral_number=str(cadastral_number or ""),
        mode=mode,  # type: ignore[arg-type]
        ttk_position=ttk_position,  # type: ignore[arg-type]
        existing_area_sqm=float(existing_area_sqm or 0.0),
        kterm=float(kterm) if kterm else 1.0,
        kzatr=kzatr,
        kzatr_quarter=quarter,
    )
    try:
        result = calculate_mpt_benefit(payload, today=today)
    except MptCalculationError as error:
        return {"available": False, "reason": str(error),
                "edition_read": EDITION_READ}
    answer: dict[str, Any] = {
        "available": True,
        "result": result.as_dict(),
        "existing_area_rule": EXISTING_AREA_RULE,
        "workplaces_rule": WORKPLACES_RULE,
        "route_rule": ROUTE_RULE,
        "kterm_rule": ("Ксрок (п. 1.14.1): " + "; ".join(
            f"{value:g} — {label}" for value, label in KTERM_VALUES.items())),
        "edition_read": EDITION_READ,
    }
    existing = float(existing_area_sqm or 0.0)
    if existing > 0 and mode != "reconstruction":
        # Тот же проект, квалифицированный как реконструкция: обе ветки рядом,
        # потому что выбирает между ними город, а не калькулятор.
        alt = calculate_mpt_benefit(
            MptInput(**{**asdict(payload), "mode": "reconstruction"}), today=today
        )
        answer["if_reconstruction"] = {
            "eligible_area_sqm": alt.eligible_area_sqm,
            "benefit_rub": alt.benefit_rub,
            "blockers": list(alt.blockers),
        }
    density = float(sqm_per_workplace or 0.0)
    if density > 0 and math.isfinite(density):
        before = existing / density if existing > 0 else None
        after = float(area_sqm) / density
        answer["workplaces_estimate"] = {
            "basis": (f"справочно: {density:g} м² общей площади на рабочее место — "
                      "плотность названа пользователем; 1874-ПП её не устанавливает "
                      "и в формулу льготы рабочие места не входят"),
            "sqm_per_workplace": density,
            "existing": round(before) if before is not None else None,
            "planned": round(after),
            "delta": round(after - before) if before is not None else None,
        }
    return answer
