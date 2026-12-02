"""Блоки метрик и свод рынка Москвы.

Числа взяты с живого стенда по Кутузов Сити и его соседям: так тест заодно
показывает, что именно блок должен уметь сказать.
"""

from __future__ import annotations

import re

from types import SimpleNamespace

from market_search.market_reference import MoscowMarket
from market_search.metrics import (
    BLOCK_LOT,
    BLOCK_PACE,
    BLOCK_PRICE,
    BLOCK_STOCK,
    build_blocks,
    lot_size_block,
    pace_block,
    price_block,
    stock_block,
)


SUBJECT = {
    "name": "Кутузов Сити",
    "segment": "Бизнес",
    "price_per_sqm": 708_109,
    "price_per_sqm_min": 551_355,
    "price_per_sqm_max": 868_765,
    "observed_at": "2026-08-18",
    "lot_count": 56,
    "living_units": 220,
    "remaining_units": 165,
    "remaining_area": 10_534,
    "units_per_month": 4.6,
    "units_per_month_3m": 4.7,
    "sales_end_forecast": "2031-02-01",
    "sold_units": 27,
    "sold_area": 1448,
    "lot_area_avg": 61.0,
    "area_per_month": 207,
}

PEERS = [
    {"name": "Стеллар Сити", "price_per_sqm": 388_461, "units_per_month": 22.8, "lot_count": 311,
     "sold_lot_avg": 46.6, "area_per_month": 752},
    {"name": "Верейская 41", "price_per_sqm": 506_666, "units_per_month": 12.2, "lot_count": 115,
     "sold_lot_avg": 42.4, "area_per_month": 139},
    {"name": "Веер", "price_per_sqm": 515_823, "units_per_month": 34.4, "lot_count": 1092,
     "sold_lot_avg": 53.0, "area_per_month": 1485},
    {"name": "СЕТ", "price_per_sqm": 540_482, "units_per_month": 37.2, "lot_count": 746,
     "sold_lot_avg": 51.1, "area_per_month": 1249},
    {"name": "Нексус от Аквилон", "price_per_sqm": 563_767, "units_per_month": 7.8, "lot_count": 164,
     "sold_lot_avg": 52.6, "area_per_month": 458},
    {"name": "ИНДИВО", "price_per_sqm": 599_558, "units_per_month": 20.2, "lot_count": 57,
     "sold_lot_avg": 62.3, "area_per_month": 792},
]


def test_moscow_reference_ships_with_the_code() -> None:
    """Свод уезжает вместе с кодом: книга на 177 МБ в рантайме не нужна.

    Месяц свода здесь числом не закрепляется: отчёт выходит раз в месяц, и
    равенство «2026-07» падало бы на каждом новом выпуске — то есть на верной
    работе, а не на поломке. Утверждение другое: свод есть, он назвал свой
    месяц, и месяц этот похож на месяц.
    """
    city = MoscowMarket.bundled()
    assert city.available
    assert re.fullmatch(r"20\d{2}-(0[1-9]|1[0-2])", str(city.observed_at)), city.observed_at
    snapshot = city.snapshot("Бизнес")
    assert snapshot is not None
    assert snapshot.projects > 50
    assert 400_000 < snapshot.price_median < 900_000


def test_price_block_places_the_project_against_neighbours_and_the_city() -> None:
    """Один вопрос — три основания: сам проект, соседи, город."""
    block = price_block(SUBJECT, PEERS, MoscowMarket.bundled())
    assert block.subject["price_per_sqm"] == 708_109
    assert block.subject["basis"] == "прайс-лист, не сделка"

    assert block.peers["count"] == 6
    assert block.peers["median"] == 528_152.5
    assert block.peers["vs_median_pct"] == 34.1

    # Против города квартили честнее медианы: «выше верхнего квартиля» сразу
    # говорит, что проект вне основной массы, а «выше медианы» — нет.
    assert block.city["band"] == "above_p75"
    assert block.city["p75"] < 708_109


def test_pace_block_says_how_many_times_slower() -> None:
    block = pace_block(SUBJECT, PEERS, MoscowMarket.bundled())
    assert block.subject["units_per_month"] == 4.6
    assert block.peers["median"] == 21.5
    assert block.peers["peer_median_over_subject"] == 4.7
    assert block.city["sold_median"] is not None
    assert any("ДДУ" in note for note in block.notes)


def test_stock_block_counts_months_and_share_of_supply() -> None:
    block = stock_block(SUBJECT, PEERS, MoscowMarket.bundled())
    assert block.subject["exposure_share_pct"] == 25.5
    assert block.subject["months_to_sell"] == 35.9
    assert block.peers["exposure_total"] == 2485
    assert block.peers["subject_share_pct"] == 2.2


def test_lot_block_notices_that_small_lots_are_the_ones_selling() -> None:
    """Средний проданный лот 53,6 при среднем по проекту 61 — это факт о спросе."""
    block = lot_size_block(SUBJECT, PEERS, MoscowMarket.bundled())
    assert block.subject["sold_lot_avg"] == 53.6
    assert block.subject["project_lot_avg"] == 61.0
    assert block.subject["gap_pct"] == -12.1
    assert any("меньше средней" in note for note in block.notes)


def test_missing_data_is_named_not_zeroed() -> None:
    """Пустая база — не ноль в отчёте, а сказанное вслух «нечем сравнить»."""
    blank = {"name": "Без данных", "segment": "Бизнес"}
    block = price_block(blank, [], MoscowMarket.bundled())
    assert block.usable is False
    assert block.subject == {}
    assert block.notes and "нет действующего прайса" in block.notes[0]

    priced = price_block(SUBJECT, [], MoscowMarket.bundled())
    assert priced.peers == {}
    assert any("Ни у одного сопоставимого соседа" in note for note in priced.notes)


def test_unknown_section_is_refused_loudly() -> None:
    """Опечатка в списке разделов не должна выглядеть как пустой раздел."""
    import pytest

    with pytest.raises(ValueError, match="цена-метра"):
        build_blocks(SUBJECT, PEERS, MoscowMarket.bundled(), codes=[BLOCK_PRICE, "цена-метра"])


def test_constructor_returns_only_requested_sections() -> None:
    codes = [BLOCK_PACE, BLOCK_STOCK, BLOCK_LOT]
    blocks = build_blocks(SUBJECT, PEERS, MoscowMarket.bundled(), codes=codes)
    assert [b["code"] for b in blocks] == codes
    assert all(b["title"] for b in blocks)


def test_empty_reference_is_not_a_failure() -> None:
    """Нет свода — блок считает то, что может, и говорит, чего не хватило."""
    city = MoscowMarket({})
    assert city.available is False
    block = price_block(SUBJECT, PEERS, city)
    assert block.peers["count"] == 6
    assert block.city == {}


def test_price_hint_prefers_neighbours_then_okrug_then_city() -> None:
    """Порядок оснований важен: чем шире база, тем меньше она знает о месте."""
    from market_search.price_hint import BASIS_CITY, BASIS_OKRUG, BASIS_PEERS, price_hint

    near = [
        {"price_per_sqm": 506_666, "observed_at": "2026-08-17", "segment": "Бизнес"},
        {"price_per_sqm": 540_482, "observed_at": "2026-08-17", "segment": "Бизнес"},
        {"price_per_sqm": 515_823, "observed_at": "2026-08-18", "segment": "Бизнес"},
    ]
    hint = price_hint(peers=near, segment="Бизнес", okrug="Западный", fresh_since="2026-06-01")
    assert hint["basis"] == BASIS_PEERS
    assert hint["price_per_sqm"] == 515_823
    assert hint["sample"] == 3

    # Двух соседей мало — это не медиана, а пара случайных чисел.
    hint = price_hint(peers=near[:2], segment="Бизнес", okrug="Западный", fresh_since="2026-06-01")
    assert hint["basis"] in (BASIS_OKRUG, BASIS_CITY)

    # Устаревший прайс в выборку не идёт: у сданных домов он бывает 2020 года.
    stale = [{**row, "observed_at": "2022-05-18"} for row in near]
    hint = price_hint(peers=stale, segment="Бизнес", fresh_since="2026-06-01")
    assert hint["basis"] == BASIS_CITY

    # Класса нет и соседей нет — молча подставлять городскую медиану нельзя.
    hint = price_hint(peers=[], segment=None, fresh_since="2026-06-01")
    assert hint["available"] is False
    assert "не рассчитан" in hint["reason"]


def test_subject_is_recognised_from_the_same_input_as_the_main_service() -> None:
    """Ввод тот же, что в поле «Участок»: номер, координаты, название, адрес."""
    import pytest

    from market_search.subject import (
        SOURCE_CADASTRE,
        SOURCE_COORDS,
        SOURCE_PROJECT,
        Subject,
        SubjectNotFound,
        resolve_subject,
    )

    parcels = {
        "77:07:0013005:1042": {
            "center": {"lat": 55.71584, "lng": 37.43303},
            "address": "г Москва, ул Гродненская, вл 18",
        }
    }
    projects = {
        "кутузов сити": {
            "complex_id": 5924, "name": "Кутузов Сити", "segment": "Бизнес",
            "latitude": 55.71584, "longitude": 37.43303, "address": "ул. Гродненская, вл. 18",
        }
    }

    found = resolve_subject("77:07:0013005:1042", cadastre=parcels.get)
    assert found.source == SOURCE_CADASTRE
    assert found.cadastre == "77:07:0013005:1042"
    assert found.address.endswith("вл 18")

    found = resolve_subject("55.71584, 37.43303")
    assert found.source == SOURCE_COORDS
    assert (found.latitude, found.longitude) == (55.71584, 37.43303)

    found = resolve_subject("Кутузов Сити", find_project=lambda q: projects.get(q.lower()))
    assert found.source == SOURCE_PROJECT
    assert found.project_id == 5924 and found.segment == "Бизнес"

    # Номер опознан, но участка нет — это ответ, а не повод искать строку
    # номера геокодером: тот поставит точку куда угодно, и отчёт выйдет
    # достоверным на вид и не о том месте.
    with pytest.raises(SubjectNotFound, match="не найден в ЕГРН"):
        resolve_subject("77:07:0000000:1", cadastre=lambda n: None,
                        geocode=lambda t: Subject(0, 0, "x", t))

    with pytest.raises(SubjectNotFound, match="справочник ЕГРН недоступен"):
        resolve_subject("77:07:0013005:1042")

    with pytest.raises(SubjectNotFound, match="Пусто"):
        resolve_subject("   ")


def test_mixed_class_sample_shows_its_own_class_separately() -> None:
    """Соседний класс в выборке — решение владельца, но не повод прятать разброс.

    У Кутузов Сити соседи по лестнице — комфорт и премиум, и общая медиана
    получается серединой между тремя разными товарами. Она остаётся, но рядом
    обязана стоять медиана своего класса, иначе отчёт выдаёт мушу за уровень
    рынка.
    """
    mixed = [
        {"name": "Петра Алексеева 10", "segment": "Комфорт", "price_per_sqm": 268_800},
        {"name": "Верейская 41", "segment": "Бизнес", "price_per_sqm": 506_666},
        {"name": "СЕТ", "segment": "Бизнес", "price_per_sqm": 540_715},
        {"name": "Родина Парк", "segment": "Премиум", "price_per_sqm": 780_032},
        {"name": "Спрингс", "segment": "Премиум", "price_per_sqm": 1_254_077},
    ]
    block = price_block(SUBJECT, mixed, MoscowMarket.bundled())
    assert block.peers["count"] == 5
    assert block.peers["median"] == 540_715
    assert block.peers["same_class"]["count"] == 2
    assert block.peers["same_class"]["median"] == 523_690.5
    assert any("своего класса" in note for note in block.notes)

    # Выборка одного класса лишней строки не заводит: сравнивать не с чем.
    plain = [row for row in mixed if row["segment"] == "Бизнес"]
    assert "same_class" not in price_block(SUBJECT, plain, MoscowMarket.bundled()).peers


def _fake_pulse(segments, metrics, projects):
    """Источник без сети: те же вызовы, что у PulseClient, но на словаре."""
    import math
    from types import SimpleNamespace

    def near(lat, lon, radius_km):
        out = []
        for row in projects:
            dy = (row["latitude"] - lat) * 111.0
            dx = (row["longitude"] - lon) * 111.0 * math.cos(math.radians(lat))
            distance = math.hypot(dx, dy)
            if distance <= radius_km:
                out.append((round(distance, 3), SimpleNamespace(**row)))
        return sorted(out, key=lambda item: item[0])

    return SimpleNamespace(
        available=True,
        segments=lambda: segments,
        near=near,
        metrics=lambda cid: metrics.get(cid, {}),
        # Ориентир цены спрашивает прайс отдельным вызовом, отчёт — метриками.
        price=lambda cid: (
            {"price_per_sqm": metrics[cid]["price_per_sqm"],
             "observed_at": metrics[cid].get("observed_at")}
            if metrics.get(cid, {}).get("price_per_sqm") else None
        ),
        project_totals=lambda cid: {},
        find_project=lambda query: None,
        price_history=lambda ids, months=12: {},
        remaining=lambda cid: {},
    )


def test_constructor_names_where_the_class_came_from(tmp_path) -> None:
    """Класс ставит «Пульс» (решение владельца 18.08.2026), но у пустыря его нет.

    Метка источника и догадка по окружению в ответе выглядят одинаково, и
    отличить их можно только полем: без него отчёт по голому участку не
    отличается от отчёта по проекту.
    """
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {5924: "Бизнес", 5549: "Премиум", 5737: "Премиум"}
    metrics = {
        5924: {"price_per_sqm": 708_109, "observed_at": "2026-08-18", "units_per_month": 4.6},
        5549: {"price_per_sqm": 780_032, "observed_at": "2026-08-18", "units_per_month": 20.1},
        5737: {"price_per_sqm": 1_254_077, "observed_at": "2026-08-18", "units_per_month": 3.5},
    }
    projects = [
        {"complex_id": 5924, "name": "Кутузов Сити", "developer": "—",
         "latitude": 55.71584, "longitude": 37.43303,
         "address": "Москва, ЗАО, район Можайский, ул. Гродненская, вл. 18"},
        {"complex_id": 5549, "name": "Родина Парк", "developer": "—",
         "latitude": 55.72100, "longitude": 37.43900,
         "address": "Москва, ЗАО, район Можайский, ул. Верейская, вл. 12"},
        {"complex_id": 5737, "name": "Спрингс", "developer": "—",
         "latitude": 55.73200, "longitude": 37.45500,
         "address": "Москва, ЗАО, р-н Фили-Давыдково, ул. Малая Филёвская, вл. 46"},
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    # Точка совпала с проектом — класс у источника, и он же в отчёте.
    report = service.build_report("55.71584, 37.43303", codes=[BLOCK_PRICE])
    assert report["subject"]["segment"] == "Бизнес"
    assert report["subject"]["segment_source"] == "pulse"

    # Премиальный сосед входит в выборку соседним классом, оставаясь премиумом:
    # несогласие с меткой выражается правилом уровня, а не подменой класса.
    assert {peer["name"] for peer in report["peers"]} == {"Родина Парк", "Спрингс"}
    assert {peer["segment"] for peer in report["peers"]} == {"Премиум"}

    # Голый участок в стороне от проектов — класса в источнике нет, и это
    # сказано вслух, а не выдано за метку «Пульса».
    blank = service.build_report("55.72600, 37.44700", codes=[BLOCK_PRICE])
    assert blank["subject"]["segment_source"] == "neighbours"
    assert blank["comparison"]["segment_source"] == "neighbours"


def test_report_route_answers_and_refuses_with_a_reason(tmp_path, monkeypatch) -> None:
    """Конструктор должен быть достижим снаружи, иначе стенд его не показывает.

    До этого маршрута у модуля были только `/market/discovery` (сниппетный путь,
    который мы списываем) и `/market/price-hint`. Отчёт собирался лишь из кода,
    и приёмка поневоле мерила старый конвейер.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    app = FastAPI()
    service = install(app)

    segments = {5924: "Бизнес", 5549: "Премиум"}
    metrics = {
        5924: {"price_per_sqm": 708_109, "observed_at": "2026-08-18", "units_per_month": 4.6},
        5549: {"price_per_sqm": 780_032, "observed_at": "2026-08-18", "units_per_month": 20.1},
    }
    projects = [
        {"complex_id": 5924, "name": "Кутузов Сити", "developer": "—",
         "latitude": 55.71584, "longitude": 37.43303,
         "address": "Москва, ЗАО, район Можайский, ул. Гродненская, вл. 18"},
        {"complex_id": 5549, "name": "Родина Парк", "developer": "—",
         "latitude": 55.72100, "longitude": 37.43900,
         "address": "Москва, ЗАО, район Можайский, ул. Верейская, вл. 12"},
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)
    client = TestClient(app, headers={"X-Market-Key": "stand-key-2026"})

    answer = client.post(
        "/market/report",
        json={"query": "55.71584, 37.43303", "codes": ["price"], "peers_limit": 5},
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["subject"]["segment_source"] == "pulse"
    assert [peer["name"] for peer in body["peers"]] == ["Родина Парк"]
    assert [block["code"] for block in body["blocks"]] == ["price"]

    # Опечатка в списке разделов — отказ с причиной, а не пустой отчёт.
    typo = client.post("/market/report", json={"query": "55.71584, 37.43303", "codes": ["цена"]})
    assert typo.status_code == 422
    assert "цена" in typo.json()["detail"]

    # Кадастровый номер опознан, но справочника нет — это ответ человеку, а не
    # поломка сервиса, и потому 422, а не 500.
    service.cadastre_lookup = None
    refusal = client.post("/market/report", json={"query": "77:07:0013005:1042"})
    assert refusal.status_code == 422
    assert "ЕГРН" in refusal.json()["detail"]

    # Источник выключен — 502: чинить нечего, нужны доступы.
    service.pulse = SimpleNamespace(available=False, find_project=lambda q: None)
    off = client.post("/market/report", json={"query": "55.71584, 37.43303"})
    assert off.status_code == 502
    assert "PULSE_LOGIN" in off.json()["detail"]


def test_cabinet_is_closed_by_default_and_opens_only_by_key(tmp_path, monkeypatch) -> None:
    """Незаданный ключ выключает кабинет, а не открывает его.

    Так же устроен список получателей статистики: пусто — значит никому.
    Раздел, открывшийся всем из-за незаполненной переменной, — худший исход,
    потому что выглядит работающим.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MARKET_CABINET_KEY", raising=False)
    app = FastAPI()
    install(app)
    client = TestClient(app)

    closed = client.get("/cabinet")
    assert closed.status_code == 503
    assert "MARKET_CABINET_KEY" in closed.text
    assert client.post("/market/report", json={"query": "Кутузов Сити"}).status_code == 503

    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    assert client.get("/cabinet").status_code == 401
    assert client.post("/market/report", json={"query": "Кутузов Сити"}).status_code == 401

    # Неверный ключ не пускает и не подсказывает, чем именно он неверен.
    denied = client.post("/cabinet/login", content="key=wrong",
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert denied.status_code == 401
    assert "stand-key-2026" not in denied.text

    entered = client.post("/cabinet/login", content="key=stand-key-2026",
                          headers={"Content-Type": "application/x-www-form-urlencoded"},
                          follow_redirects=False)
    assert entered.status_code == 303
    assert client.get("/cabinet").status_code == 200
    # Кабинет больше не «конструктор отчёта о рынке»: рынок — один инструмент
    # из четырёх, и открывается страница сводкой, а не им.
    assert "Кабинет DevelopAid" in client.get("/cabinet").text

    # Кириллический ключ заголовком не передаётся — это должно быть сказано,
    # а не проявляться загадочным отказом на одном из двух путей входа.
    monkeypatch.setenv("MARKET_CABINET_KEY", "ключ")
    broken = TestClient(app).get("/cabinet")
    assert broken.status_code == 503
    assert "не-ASCII" in broken.text


def test_price_hint_stays_open_when_the_cabinet_is_closed(tmp_path, monkeypatch) -> None:
    """Кнопка ориентира — не кабинет: одно число без источников, она открыта.

    Закрыть её вместе с конструктором значило бы сломать основной сервис ради
    границы, которую она и так соблюдает.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MARKET_CABINET_KEY", raising=False)
    app = FastAPI()
    service = install(app)
    service.pulse = SimpleNamespace(available=False, find_project=lambda q: None)
    client = TestClient(app)

    answer = client.post("/market/price-hint", json={"latitude": 55.7158, "longitude": 37.4330})
    assert answer.status_code != 401
    assert answer.status_code != 503


def test_suggestions_rank_the_name_above_the_address(tmp_path) -> None:
    """Набравший «кутуз» ищет «Кутузов Сити», а не дома на Кутузовском проспекте.

    Подсказка берётся из своего справочника, не по сети: обращение к источнику
    на каждую букву замедлило бы ввод и ничего бы не добавило.
    """
    import json

    from market_search.pulse import PulseClient

    rows = [
        {"complex_id": 1, "name": "Кутузов Сити", "developer": "PLATO",
         "latitude": 55.7, "longitude": 37.4, "address": "ул. Гродненская, вл. 18"},
        {"complex_id": 2, "name": "Кутузовский XII", "developer": "Capital Group",
         "latitude": 55.7, "longitude": 37.5, "address": "Кутузовский проспект, вл. 12"},
        {"complex_id": 3, "name": "Левел Кутузовский", "developer": "Level",
         "latitude": 55.7, "longitude": 37.5, "address": "Гришина ул., вл. 16"},
        {"complex_id": 4, "name": "Событие", "developer": "Донстрой",
         "latitude": 55.6, "longitude": 37.4, "address": "Кутузовский проспект, вл. 99"},
    ]
    client = PulseClient(tmp_path, login="x", password="y", base="https://pulsprodaj.ru")
    (client.dir / "projects.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    (client.dir / "segments.json").write_text(json.dumps({"1": "Бизнес"}), encoding="utf-8")
    names = [row["name"] for row in client.suggest("кутуз")]

    # Сначала совпавшие с начала имени — короткое имя выше длинного, потом
    # совпадение внутри имени, и только затем найденные по адресу.
    assert names == ["Кутузов Сити", "Кутузовский XII", "Левел Кутузовский", "Событие"]
    assert client.suggest("к") == []
    assert client.suggest("кутуз")[0]["segment"] == "Бизнес"


def test_suggestions_are_behind_the_cabinet_key(tmp_path, monkeypatch) -> None:
    """Список чужой базы — это тоже лицензионные данные, ключ обязателен."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    app = FastAPI()
    install(app)

    assert TestClient(app).get("/market/projects/suggest?q=кутуз").status_code == 401
    opened = TestClient(app, headers={"X-Market-Key": "stand-key-2026"})
    answer = opened.get("/market/projects/suggest?q=кутуз")
    assert answer.status_code == 200
    # Источника нет — пустой список и названная причина, а не молчание.
    assert answer.json()["items"] == []
    assert "PULSE_LOGIN" in answer.json()["reason"]


def test_city_base_is_not_borrowed_for_another_city() -> None:
    """Свод — «Москва старая». Для Мытищ его медианы не значат ничего.

    `snapshot()` смотрит только на класс и отдал бы московские квартили
    молча: отчёт по подмосковному проекту выглядел бы исправным и сравнивал
    бы его не с тем рынком. Новая Москва — тот же случай: слово «Москва» в
    адресе есть, а в отчёт она не входит.
    """
    city = MoscowMarket.bundled()

    assert city.covers("Москва, ЗАО, район Можайский, ул. Гродненская, вл. 18")
    assert not city.covers("МО, Мытищи, Летная ул.")
    assert not city.covers("Москва, ТАО, поселение Роговское, п. Рогово")
    assert not city.covers("")

    scope = city.scope("МО, Мытищи, Летная ул.")
    assert scope["covered"] is False
    assert "Москва старая" in scope["reason"]
    assert city.scope("Москва, Саввинская набережная, 25")["covered"] is True


def test_cabinet_script_is_valid_javascript() -> None:
    """Скрипт страницы проверяется настоящим node, а не на глаз.

    `CABINET_PAGE` — строка Python, и `\\n`, написанный для JavaScript, при
    обычных кавычках превращается в настоящий перенос ещё при импорте модуля:
    строка обрывается, и вся страница перестаёт работать целиком. Ошибка не
    видна ни в одном тесте на данные — она видна только в браузере.
    """
    import re
    import shutil
    import subprocess
    import tempfile

    import pytest

    from market_search.cabinet import cabinet_page

    node = shutil.which("node")
    if not node:
        pytest.skip("node недоступен")

    scripts = re.findall(r"<script[^>]*>(.*?)</script>", cabinet_page(), re.S)
    assert scripts, "на странице кабинета нет скрипта"
    for index, source in enumerate(scripts):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as handle:
            handle.write(source)
            path = handle.name
        done = subprocess.run([node, "--check", path], capture_output=True, text=True)
        assert done.returncode == 0, f"скрипт {index}: {done.stderr[:400]}"


def test_every_element_the_script_asks_for_exists_in_the_markup() -> None:
    """`$('#чего-нет')` возвращает null, и страница падает целиком.

    Одна забытая разметка — и не работает ничего: ни отчёт, ни подсказки, ни
    кнопки, потому что исключение обрывает установку всех обработчиков разом.
    В браузере это выглядит как «кабинет не реагирует», а в тестах на данные не
    видно вовсе.
    """
    import re

    from market_search.cabinet import cabinet_page

    # Кабинет отдаётся тремя видами, и элемент живёт на своём: на титуле нет
    # ни формы рынка, ни свода продаж. Значит имя обязано найтись ХОТЯ БЫ на
    # одном виде — имени, которого нет нигде, быть не должно.
    pages = {view: cabinet_page(view) for view in ("home", "sales", "market")}
    whole = "".join(pages.values())
    # Объявление ищется по всей странице, а не только в статической разметке:
    # часть узлов скрипт создаёт сам из шаблонов. Проверка ловит другое — имя,
    # которого нет нигде: опечатку и забытую вёрстку.
    present = set(re.findall(r'id="([a-zA-Z0-9_-]+)"', whole))
    asked = set(re.findall(r"\$\('#([a-zA-Z0-9_-]+)'\)", whole))
    assert asked, "скрипт не обращается ни к одному элементу — проверка бесполезна"
    assert not (asked - present), f"скрипт зовёт то, чего нет в разметке: {sorted(asked - present)}"


def test_market_tab_can_be_switched_off_without_losing_the_button(monkeypatch) -> None:
    """В production нужна кнопка и кабинет, но не вкладка «Рынок».

    Вкладка — сниппетный конвейер, который мы списываем: приёмка по нему
    красная. Кнопка ориентира от него не зависит — помощник поиска поля вложен
    в её скрипт, иначе вся её ценность (работает сама по себе) пропадала бы.
    """
    from market_search.ui_v6 import install_price_hint

    class FakeCore:
        PAGE = "<html><head></head><body><div id='root'></div></body></html>"

    only_button = FakeCore()
    install_price_hint(only_button)
    assert 'data-tab="marketDiscovery"' not in only_button.PAGE
    assert "market-v6-price-hint" in only_button.PAGE
    # Кнопка ищет поле цены сама, без панели.
    assert "function mdApartmentPriceInput()" in only_button.PAGE
    assert "function mdSetNativeValue(" in only_button.PAGE

    # Повторная установка ничего не дублирует: страница собирается один раз,
    # но модуль могут поставить дважды.
    install_price_hint(only_button)
    assert only_button.PAGE.count('id="market-v6-price-hint"') == 1


def test_price_hint_does_not_borrow_the_moscow_median_outside_moscow(tmp_path, monkeypatch) -> None:
    """Кнопка ориентира молча отвечала московской медианой на подмосковный адрес.

    Основания идут по убыванию силы: соседи, округ, город. Последнее — свод
    «Москва старая», и за его пределами оно означает не «шире», а «про другой
    город». На Мытищах кнопка выдавала 437 400 ₽/м² «по классу в Москве» и
    выглядела ответом.
    """
    from market_search.market_reference import MoscowMarket
    from market_search.price_hint import price_hint

    city = MoscowMarket.bundled()
    assert city.scope("Лётная улица, Мытищи, Московская область")["covered"] is False

    # С городской базой ориентир нашёлся бы — и был бы московским.
    borrowed = price_hint(peers=[], segment="Комфорт", okrug=None, city=city, fresh_since="2026-02-01")
    assert borrowed["available"] is True
    assert borrowed["basis"] == "city"

    # Без неё — честный отказ.
    refused = price_hint(peers=[], segment="Комфорт", okrug=None, city=MoscowMarket({}),
                         fresh_since="2026-02-01")
    assert refused["available"] is False


def test_suggestions_work_from_a_warm_cache_without_credentials(tmp_path, monkeypatch) -> None:
    """Справочник лежит файлом рядом — доступы нужны только на его обновление.

    Маршрут гасил подсказки признаком `available` ещё до того, как справочник
    спрашивали: на стенде с тёплым кэшем и без `PULSE_LOGIN` поле молчало.
    Молчало одинаково для «источник выключен» и «такого проекта нет», а
    отличить их человеку было нечем — оба выглядели как пустой список.
    """
    import json

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    # Справочник лежит в каталоге своей базы: база по умолчанию — корневой
    # поддомен, всероссийский кабинет кладёт свой рядом.
    cache = tmp_path / "market" / "pulse" / "pulsprodaj.ru"
    cache.mkdir(parents=True)
    (cache / "projects.json").write_text(
        json.dumps(
            [{"complex_id": 1, "name": "Кутузов Сити", "developer": "PLATO",
              "latitude": 55.7, "longitude": 37.4, "address": "ул. Гродненская, вл. 18"}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    monkeypatch.delenv("PULSE_LOGIN", raising=False)
    monkeypatch.delenv("PULSE_PASSWORD", raising=False)
    monkeypatch.delenv("PULSE_BASE_URL", raising=False)
    app = FastAPI()
    install(app)
    opened = TestClient(app, headers={"X-Market-Key": "stand-key-2026"})

    found = opened.get("/market/projects/suggest?q=кутуз").json()
    assert [item["name"] for item in found["items"]] == ["Кутузов Сити"]

    # А пустой ответ по-прежнему объясняется, а не молчит.
    empty = opened.get("/market/projects/suggest?q=такогонет").json()
    assert empty["items"] == []
    assert "такогонет" in empty["reason"]
    assert "две буквы" in opened.get("/market/projects/suggest?q=к").json()["reason"]


def test_the_report_opens_with_the_verdict_and_closes_with_the_bottom_line() -> None:
    """Вывод — первым и последним, а не четвёртой карточкой посреди графиков.

    Он стоял под картой рынка и ценами соседей, то есть ниже сгиба: человек
    открывал отчёт и видел два больших графика вместо ответа. А заканчивался
    отчёт таблицей соседей — данными, без итога.
    """
    from market_search.cabinet import CABINET_PAGE

    # Порядок на экране задаётся порядком ВЫЗОВОВ, а не тем, где в файле лежит
    # функция: вердикт, выводы и разбор объявлены наверху, чтобы их могла
    # позвать и вкладка второго источника. Проверка, цеплявшаяся за место
    # объявления, после этого выноса сказала бы «вывод уехал вниз» про отчёт,
    # где ничего не сдвинулось.
    body = CABINET_PAGE[CABINET_PAGE.index("function render(d)"):]
    verdict = body.index("html+=verdictCard(d);")
    market_map = body.index("html+=bubbleCard(market, 'bubble');")
    assert verdict < market_map, "вывод обязан стоять до карты рынка"
    assert body.index("html+=findingsCard(d);") < market_map, "выводы уехали за карту"

    # Итоговая карточка приклеивается последней, уже после таблицы соседей.
    peers_table = body.index("html+=peersCard(peers);")
    final = body.index("html+=finalCard(d);")
    assert peers_table < final < body.index("$('#out').innerHTML=html;")

    # Оговорки печатаются один раз — в итоге, а не в карточке премии, которой
    # может не быть вовсе.
    assert CABINET_PAGE.count("<h3>Чего эти числа не говорят</h3>") == 1


def test_the_hint_for_a_bare_site_stands_on_the_neighbours_of_its_own_report(tmp_path) -> None:
    """Ориентир будущего проекта — по конкурентам рядом, а не по городу.

    Кнопка ходила своим путём: радиус 2,5 км и двадцать ближайших. На участке
    в Новогирееве при пятнадцати сопоставимых соседях в отчёте она отвечала
    «по классу в Москве» — ориентир будущего проекта строился по городу, пока
    его конкуренты стояли на экране рядом.
    """
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in (1, 2, 3)}
    metrics = {
        1: {"price_per_sqm": 500_000, "observed_at": "2026-08-18", "units_per_month": 5.0},
        2: {"price_per_sqm": 520_000, "observed_at": "2026-08-18", "units_per_month": 6.0},
        3: {"price_per_sqm": 560_000, "observed_at": "2026-08-18", "units_per_month": 4.0},
    }
    projects = [
        {"complex_id": 1, "name": "Первый", "developer": "—",
         "latitude": 55.7300, "longitude": 37.4400, "address": "Москва, ЗАО, район Можайский, дом 1"},
        {"complex_id": 2, "name": "Второй", "developer": "—",
         "latitude": 55.7310, "longitude": 37.4410, "address": "Москва, ЗАО, район Можайский, дом 2"},
        {"complex_id": 3, "name": "Третий", "developer": "—",
         "latitude": 55.7320, "longitude": 37.4420, "address": "Москва, ЗАО, район Можайский, дом 3"},
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    report = service.build_report("55.73050, 37.44050", codes=[BLOCK_PRICE])
    hint = report["price_hint"]

    assert hint["available"] is True
    # Основание — соседи, и это те же соседи, что в выборке отчёта.
    assert hint["basis"] == "peers"
    assert hint["sample"] == len(report["peers"])
    assert hint["price_per_sqm"] == 520_000


def test_a_neighbour_name_opens_its_card_from_every_table() -> None:
    """Карточка соседа открывалась только из таблицы внизу.

    В таблицах разделов, где на соседа как раз и смотрят, то же имя было
    мёртвым текстом: чтобы посмотреть проект, приходилось искать его ещё раз
    в списке под всем отчётом.
    """
    from market_search.cabinet import CABINET_PAGE

    # Обработчик один — `td.link[data-peer]`; значит и таблица разделов обязана
    # ставить эту пару, иначе имя в ней остаётся текстом.
    assert "document.querySelectorAll('td.link[data-peer]')" in CABINET_PAGE
    assert 'attr:(r,i)=>r.__own?\'\':` class="link" data-peer="${i-1}"`' in CABINET_PAGE
    assert "c.attr?c.attr(r,i):''" in CABINET_PAGE


def test_the_bubble_knows_its_name_and_the_print_takes_every_view() -> None:
    """Кружок без подписи — точка без проекта, а в печати переключателя нет."""
    from market_search.cabinet import CABINET_PAGE

    # Имя показывается стилем по наведению: подсказка браузера ждёт секунду.
    assert "g.bub:hover text.hov{opacity:1}" in CABINET_PAGE
    assert '<text class="hov"' in CABINET_PAGE
    # На бумагу уходят все пары осей, а открытая на экране — прячется, иначе
    # она напечаталась бы дважды.
    assert ".printviews{display:block}" in CABINET_PAGE
    # Карточка пузырьков вынесена в свою функцию: её рисуют две поверхности, и
    # печать всех пар осей живёт внутри неё, а не во вставке отчёта.
    assert 'views.map(v=>`<h3>${esc(v.name)}</h3>`+bubbleChart(market,v))' in CABINET_PAGE
    assert CABINET_PAGE.count("function bubbleCard(") == 1


def test_the_search_shows_what_it_is_doing_while_it_waits() -> None:
    """Ожидание без признака работы читается как внезапность.

    Страница молчала полминуты и разом выкладывала отчёт. Сервер о своих шагах
    не сообщает, поэтому ход показывается тем, что есть: секундами и порядком
    шагов.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "const timer=setInterval(tick,1000)" in CABINET_PAGE
    assert "clearInterval(timer)" in CABINET_PAGE
    assert "Спрашиваю прайсы и темпы у «Пульса»" in CABINET_PAGE


def test_the_price_button_comes_back_after_the_inputs_are_redrawn(tmp_path) -> None:
    """Кнопка пропадала ровно тогда, когда ей находилось применение.

    Человек вводит участок, чтобы получить ориентир, вводные перерисовываются
    целиком — и страница остаётся без кнопки. Вставка была разовой: попытки
    кончались через четырнадцать секунд, а проверка «кнопка есть» смотрела на
    id где угодно в документе, а не рядом с нынешним полем цены.

    Тест гоняет настоящий скрипт из `PRICE_HINT_SCRIPT` в node на игрушечном
    DOM: пересказ здесь бесполезен, ошибка была именно в поведении.
    """
    import json
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.ui_v6 import PRICE_HINT_SCRIPT

    script = re.sub(r"^<script[^>]*>|</script>$", "", PRICE_HINT_SCRIPT.strip())

    harness = """
class El {
  constructor(tag){this.tag=tag;this.children=[];this.parentNode=null;this.style={};
    this.id='';this.className='';this.textContent='';this.value='';}
  set cssText(v){}
  appendChild(c){c.parentNode=this;this.children.push(c);document.__index(c);return c}
  removeChild(c){this.children=this.children.filter(x=>x!==c);c.parentNode=null;document.__reindex()}
  insertAdjacentElement(where,node){
    const p=this.parentNode, at=p.children.indexOf(this);
    p.children.splice(where==='afterend'?at+1:at,0,node);
    node.parentNode=p; document.__index(node); return node;
  }
  get nextElementSibling(){
    const p=this.parentNode; if(!p) return null;
    return p.children[p.children.indexOf(this)+1]||null;
  }
  addEventListener(){}
}
El.prototype.__defineSetter__('style',function(v){this._style=v});
El.prototype.__defineGetter__('style',function(){return this._style||(this._style={})});

const document={
  readyState:'complete', _byId:{},
  createElement:t=>new El(t),
  getElementById(id){return this._byId[id]||null},
  addEventListener(){},
  __index(node){ if(node.id) document._byId[node.id]=node;
    (node.children||[]).forEach(document.__index); },
  __reindex(){ document._byId={}; document.__index(document.body); },
};
const body=new El('body'); body.id='body'; document.body=body;
document.__index(body);

let priceInput=new El('input'); priceInput.id='price'; body.appendChild(priceInput);
function mdApartmentPriceInput(){return priceInput}
function mdSetNativeValue(){}

let observer=null;
class MutationObserver{
  constructor(fn){this.fn=fn}
  observe(){observer=this}
}
const timers=[];
function setInterval(fn){timers.push(fn);return timers.length}
function clearInterval(){}
function setTimeout(fn){fn();return 0}
"""

    driver = """
const out={};
out.after_load = !!document.getElementById('daHintWrap');
out.next_to_input = priceInput.nextElementSibling===document.getElementById('daHintWrap');

// Перерисовка вводных: старое поле выброшено, на его месте новое.
body.removeChild(priceInput);
priceInput = new El('input'); priceInput.id='price'; body.appendChild(priceInput);
out.after_redraw_before_repair = !!(priceInput.nextElementSibling
  && priceInput.nextElementSibling.id==='daHintWrap');

// Наблюдатель за перерисовкой должен вернуть кнопку сам.
if(observer) observer.fn();
out.observer_restored = !!(priceInput.nextElementSibling
  && priceInput.nextElementSibling.id==='daHintWrap');

// И таймер-подстраховка умеет то же самое.
body.removeChild(document.getElementById('daHintWrap'));
timers.forEach(fn=>fn());
out.timer_restored = !!(priceInput.nextElementSibling
  && priceInput.nextElementSibling.id==='daHintWrap');

// Кнопка ровно одна, а не столбик из копий после нескольких перерисовок.
timers.forEach(fn=>fn()); if(observer) observer.fn();
out.copies = body.children.filter(c=>c.id==='daHintWrap').length;
console.log(JSON.stringify(out));
"""

    path = tmp_path / "hint.js"
    path.write_text(harness + script + driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])

    assert result["after_load"] is True
    assert result["next_to_input"] is True
    # Вот она, ошибка: после перерисовки кнопки у поля нет...
    assert result["after_redraw_before_repair"] is False
    # ...и вернуть её обязан наблюдатель, а не следующая перезагрузка страницы.
    assert result["observer_restored"] is True
    assert result["timer_restored"] is True
    assert result["copies"] == 1


def test_the_cabinet_says_which_build_it_is(tmp_path, monkeypatch) -> None:
    """По кабинету нельзя было понять, какая сборка на экране.

    Разбираться приходилось через `/health` с другого конца — а вопрос «это
    уже выкачено или ещё нет» возникает у кабинета чаще, чем где-либо: он
    меняется каждый день. Версия берётся у движка, своей копии нет.
    """
    import main_legacy

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install
    from market_search.cabinet import VERSION_PLACEHOLDER, cabinet_page

    page = cabinet_page()
    assert VERSION_PLACEHOLDER not in page, "плейсхолдер обязан подмениться"
    assert f"версия {main_legacy.VERSION}".casefold() in page.casefold()

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    app = FastAPI()
    install(app)
    opened = TestClient(app, headers={"X-Market-Key": "stand-key-2026"})
    assert f"версия {main_legacy.VERSION}".casefold() in opened.get("/cabinet").text.casefold()


def test_the_report_can_be_dropped_whole() -> None:
    """Сброс стирает отчёт целиком, а не один экран.

    Добавленные руками соседи, книга ПЛАТО, ответ Платона и ориентир живут
    рядом с разметкой. Оставить их — значит собрать следующий отчёт с чужим
    хвостом: сосед, добавленный к одному объекту, приехал бы в выборку другого
    и выглядел бы там найденным.
    """
    from market_search.cabinet import CABINET_PAGE

    assert 'id="reset"' in CABINET_PAGE
    reset = CABINET_PAGE[CABINET_PAGE.index("on('#reset','click'"):]
    reset = reset[: reset.index("});")]
    for state in ("lastReport=null", "planData=null", "added.clear()",
                  "$('#out').innerHTML=''", "$('#hintout').innerHTML=''",
                  # Ответ Платона переехал в общий ящик: стирается его вывод,
                  # а не бывшая карточка. Разговор при этом сбрасывается и в
                  # памяти (`marketTalk.reset()`) — оставшийся на экране, он
                  # читался бы как разговор о новом отчёте.
                  "$('#platoOut').innerHTML=''", "marketTalk.reset()"):
        assert state in reset, state
    # Поле загрузки плана убрано вместе со своей кнопкой: план приезжает файлом
    # проекта. Сброс не должен трогать поле, которого нет, — обращение к нему
    # роняет весь обработчик, и не сбросится уже ничего.
    assert "$('#plan')" not in reset, "сброс держится за поле, которого больше нет"
    assert 'id="plan"' not in CABINET_PAGE
    # Кнопки отчёта прячутся вместе с ним, иначе «Сохранить PDF» печатала бы
    # пустую страницу.
    assert "$('#pdf').style.display='none'" in reset
    assert "$('#reset').style.display='none'" in reset


def test_the_object_field_suggests_addresses_too(tmp_path, monkeypatch) -> None:
    """Кадастр под рукой не всегда, а место человек знает всегда.

    Поле объекта умело только названия ЖК из справочника, и площадку без
    проекта — тот самый случай, ради которого кабинет и открывают — искали
    координатами. Геокодер здесь не свой: вызывается движковый через крючок,
    иначе две реализации разошлись бы на нормализации и одна строка приводила
    бы к разным точкам.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    app = FastAPI()
    service = install(app)

    # Ключ обязателен и здесь: адреса ведут в тот же закрытый кабинет.
    assert TestClient(app).get("/market/address/suggest?q=мишина").status_code == 401
    opened = TestClient(app, headers={"X-Market-Key": "stand-key-2026"})

    # Крючок не подключён — это сказано, а не выдано за «ничего не найдено».
    silent = opened.get("/market/address/suggest?q=мишина 46").json()
    assert silent["items"] == []
    assert "не подключены" in silent["reason"]

    asked: list[tuple[str, int]] = []

    def fake_dadata(query, limit):
        asked.append((query, limit))
        return [{"lat": 55.79, "lng": 37.55, "label": "г Москва, ул Мишина, д 46",
                 "cadastral_number": "77:09:0005008:1", "provider": "DaData"},
                {"lat": 55.79, "lng": 37.55, "label": "без координат", "provider": "DaData"}]

    service.address_suggest = fake_dadata
    found = opened.get("/market/address/suggest?q=мишина 46").json()
    assert asked == [("мишина 46", 6)]
    assert found["items"][0]["label"] == "г Москва, ул Мишина, д 46"
    assert found["items"][0]["cadastre"] == "77:09:0005008:1"

    # Геокодер удалённый, и его падение — не наша пятисотка.
    def angry(query, limit):
        raise RuntimeError("DaData молчит")

    service.address_suggest = angry
    broken = opened.get("/market/address/suggest?q=мишина 46").json()
    assert broken["items"] == []
    assert "DaData молчит" in broken["reason"]

    # Короткий ввод адресом не считается: две буквы дают пол-Москвы.
    assert "три буквы" in opened.get("/market/address/suggest?q=ми").json()["reason"]


def test_the_object_field_asks_both_sources_at_once() -> None:
    """Название и адрес — равноправные способы назвать объект.

    Спрашивать их по очереди значит заставить человека угадывать, каким из
    двух поле сегодня умеет пользоваться.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "'/market/address/suggest?q='" in CABINET_PAGE
    assert "Promise.all([" in CABINET_PAGE
    # Пусто с обеих сторон — причина на экране, а не молчание.
    assert "[names.reason,places.reason].filter(Boolean)" in CABINET_PAGE


def test_the_market_is_a_band_not_fifteen_lines() -> None:
    """Пятнадцать линий сливаются, и различать их незачем.

    За отдельным конкурентом по такому графику не следят — смотрят, где идёт
    своя цена относительно рынка. Столбики не спасают: шестнадцать серий по
    восемнадцать месяцев в столбиках не читаются вовсе. Полоса квартилей
    отвечает на тот же вопрос и не мешает смотреть.

    Кривая отдельного соседа никуда не делась — она на его карточке, где
    серия одна и линия уместна.
    """
    from market_search.cabinet import CABINET_PAGE

    trend = CABINET_PAGE[CABINET_PAGE.index("function trendChart"):]
    trend = trend[: trend.index("function salesChart")]

    # Две полосы: весь разброс бледной, половина выборки плотной.
    assert "area('hi','lo')" in trend
    assert "area('p75','p25')" in trend
    # Медиана рынка — по соседям, без своего проекта: сравнивать себя с
    # медианой, частью которой являешься, нельзя.
    # Полоса строится по соседям и только по ним. Готовые средние источника
    # (`aggregate`) в неё не идут: подпись «верх выборки» назвала бы две
    # посчитанные им средние разбросом двадцати проектов.
    assert "const peers=rows.filter(s=>!s.own&&!s.aggregate);" in trend
    assert "peers.map(s=>at(s,m))" in trend
    # Подписей ровно четыре: свой проект и три уровня полосы.
    assert "'верх выборки'" in trend
    assert "'низ выборки'" in trend
    # И сказано, что это за полоса и где искать отдельного соседа.
    assert "Плотная полоса — половина соседей" in trend
    assert "в его карточке" in trend


def test_adding_a_project_sits_with_the_sample_not_in_the_tail() -> None:
    """Поле добавления стояло под всем отчётом, и его там не находили.

    Оно меняет выборку целиком — медианы, вердикт и каждый раздел, — поэтому
    место ему рядом с составом выборки, в шапке, а не в хвосте.
    """
    from market_search.cabinet import CABINET_PAGE

    body = CABINET_PAGE[CABINET_PAGE.index("function render(d)"):]
    add = body.index('id="addq"')
    assert add < body.index("html+=bubbleCard(market, 'bubble');"), "поле должно стоять до графиков"
    # И оно ровно одно: две копии расходятся состоянием.
    assert body.count('id="addq"') == 1


def test_print_rules_are_declared_last() -> None:
    """В PDF не попала ни одна карта рынка — из-за порядка правил.

    Правила экрана и печати одной силы, и побеждает та, что стоит ниже.
    `@media print` стоял выше `.printviews{display:none}`, поэтому карты
    оставались скрытыми; а `#bubble{display:none}` — селектор по id, он
    сильнее, — убирал заодно и открытую. Сработали обе половины разом.

    Порядок и проверяется: печать объявляется последней, иначе следующее
    правило экрана снова тихо перебьёт её.
    """
    from market_search.cabinet import CABINET_PAGE

    import re

    style = CABINET_PAGE[: CABINET_PAGE.index("</style>", CABINET_PAGE.index("@media print"))]
    print_at = style.index("@media print")
    tail = style[print_at:]
    # После блока печати — только он сам, комментарий и @page: никаких правил
    # экрана. Комментарии выбрасываются, чтобы проверка не зависела от того,
    # сколько их написано.
    after = re.sub(r"/\*.*?\*/", "", tail[tail.rindex("}") + 1:], flags=re.S)
    assert after.strip() == "", f"после печати стоят правила экрана: {after.strip()[:80]}"
    single = re.sub(r"/\*.*?\*/", "", style, flags=re.S)
    assert single.count("@page{") == 1, "@page объявлен дважды — победит последний"
    # И само правило на месте.
    assert ".printviews{display:block}" in tail
    assert style.index(".printviews{display:none}") < print_at


def test_the_hint_reads_a_cadastral_number_the_same_way_the_report_does(tmp_path) -> None:
    """Кнопка ломалась ровно на том вводе, ради которого её сделали.

    У ориентира был свой разбор ввода — только адресный. Кадастровый номер
    уходил в геокодер строкой, а с поля «Участок» приходит не один номер, а
    весь список через запятую: Nominatim отвечал на него «400 Bad Request».
    Правило разбора должно быть одно на приложение, иначе один и тот же ввод
    даёт в двух местах разные точки.
    """
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in (1, 2, 3)}
    metrics = {
        1: {"price_per_sqm": 500_000, "observed_at": "2026-08-18", "units_per_month": 5.0},
        2: {"price_per_sqm": 520_000, "observed_at": "2026-08-18", "units_per_month": 6.0},
        3: {"price_per_sqm": 560_000, "observed_at": "2026-08-18", "units_per_month": 4.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7300 + i / 1000, "longitude": 37.4400,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in (1, 2, 3)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    # Геокодер обязан остаться нетронутым: номер разбирается через ЕГРН.
    def refuse(*args, **kwargs):
        raise AssertionError("кадастровый номер ушёл в геокодер")

    service.geocoder.geocode = refuse  # type: ignore[assignment]
    service.cadastre_lookup = lambda number: {
        "center": {"lat": 55.7305, "lng": 37.4400},
        "address": "Москва, ЗАО, район Можайский, ул. Гродненская, вл. 18",
    }

    # Ровно то, что шлёт кнопка: весь список участков одной строкой.
    hint = service.price_hint(
        address="77:09:0004014:1018, 77:09:0004014:1015, 77:09:0004014:1024"
    )

    assert hint["available"] is True
    assert hint["basis"] == "peers"
    assert "Гродненская" in hint["location"]["display_name"]


def test_the_report_geocodes_the_object_with_the_engine_chain(tmp_path, offline_krt_catalogue) -> None:
    """«Москва, Саввинская наб, д 25» — Nominatim такого адреса не знает.

    Свой геокодер модуля рынка умеет Яндекс и Nominatim, а ключа Яндекса на
    ядре нет — значит на деле один Nominatim, и кабинет отвечал «место не
    найдено» на адрес, который основной сервис разбирает без запинки. Крючок
    отдаёт разбор движковой цепочке: Яндекс, DaData, Nominatim подряд.
    """
    from market_search.geocoder import GeoPoint
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)

    def own_geocoder_must_not_be_used(query):
        raise AssertionError("объект ушёл в собственный геокодер модуля")

    service.geocoder.geocode = own_geocoder_must_not_be_used  # type: ignore[assignment]
    service.geocode_address = lambda query: GeoPoint(
        latitude=55.73445, longitude=37.56574,
        display_name="г Москва, Саввинская наб, д 25", provider="dadata",
    )

    subject = service.resolve_subject("г Москва, Саввинская наб, д 25")
    assert subject.source == "address"
    assert subject.latitude == 55.73445
    assert "Саввинская" in (subject.address or "")


def test_the_engine_geocoder_adapter_speaks_the_market_dialect() -> None:
    """Переходник между движком и модулем — место, где легко потерять отказ.

    Движок отвечает списком и списком предупреждений; пустой список — это не
    точка (0, 0) и не молчание, а отказ с причиной.
    """
    import main_registry
    from market_search.geocoder import GeocodingError

    calls: list[tuple[str, int]] = []

    def engine(query, limit):
        calls.append((query, limit))
        if "нет такого" in query:
            return [], ["DaData: ничего", "Nominatim: ничего"]
        return ([{"lat": 55.7, "lng": 37.5, "label": "г Москва, дом", "provider": "dadata"}], [])

    original = main_registry.core._geocode_address
    main_registry.core._geocode_address = engine
    try:
        point = main_registry._geocode_for_market("Москва, дом")
        assert (point.latitude, point.longitude) == (55.7, 37.5)
        assert point.provider == "dadata"
        assert calls == [("Москва, дом", 1)]

        import pytest

        with pytest.raises(GeocodingError) as refusal:
            main_registry._geocode_for_market("нет такого адреса")
        # Причина отказа доносится, а не заменяется общим «не найдено».
        assert "DaData: ничего" in str(refusal.value)
    finally:
        main_registry.core._geocode_address = original


def test_the_cabinet_page_is_never_cached(tmp_path, monkeypatch) -> None:
    """Выкаченная правка не появлялась на экране — браузер держал вчерашнюю.

    Кабинет меняется по нескольку раз в день, а HTML без заголовка браузер
    хранит сколько сочтёт нужным. Отличить «не сделано» от «показана копия»
    было нечем: ровно та беда, из-за которой версия печатается в шапке.
    """
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from market_search.api import install

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "stand-key-2026")
    app = FastAPI()
    install(app)

    answer = TestClient(app, headers={"X-Market-Key": "stand-key-2026"}).get("/cabinet")
    assert answer.status_code == 200
    assert "no-store" in answer.headers.get("cache-control", "")


def test_the_dropdowns_answer_a_finger_not_only_a_mouse() -> None:
    """Кабинетом пользуются с телефона, а выбор из списка ловил `mousedown`.

    Мыши на телефоне нет; синтетические мышиные события Safari шлёт не всегда
    и не всякому узлу, поэтому выбор подсказки срабатывал через раз.
    `pointerdown` покрывает палец, мышь и перо разом и приходит раньше, чем
    поле теряет фокус.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "addEventListener('mousedown'" not in CABINET_PAGE
    # Оба списка — подсказки объекта и добавление проекта в сравнение.
    assert "list.addEventListener('pointerdown'" in CABINET_PAGE
    assert "sug.addEventListener('pointerdown'" in CABINET_PAGE


def test_a_finger_can_reach_the_name_of_a_bubble_and_a_line() -> None:
    """Наведения на тач-экране не бывает — имена были недостижимы с телефона.

    Слушатель один на документ: графики перерисовываются при каждом отчёте и
    при смене пары осей, и вешать обработчики заново на каждую отрисовку —
    это забыть их однажды.
    """
    from market_search.cabinet import CABINET_PAGE

    # Те же правила, что у наведения, только по классу от касания.
    assert "g.bub.on text.hov{opacity:1}" in CABINET_PAGE
    assert "closest('g.bub')" in CABINET_PAGE
    # Повторное касание снимает подпись: тапнуть мимо на узком экране трудно.
    assert "if(group.classList.contains('on')){group.classList.remove('on');return}" in CABINET_PAGE
    # Порядок узлов в SVG — это порядок слоёв, иначе подпись уедет под соседей.
    assert "group.parentNode.appendChild(group)" in CABINET_PAGE


def test_a_project_added_by_hand_counts_in_the_medians(tmp_path) -> None:
    """Добавленный сосед был виден на графике, но на вывод не влиял.

    Разделы считает сервер по своему набору соседей, а добавленный жил только
    на странице: он попадал в таблицу и на график, в медианы — нет. Отчёт при
    этом выглядел исправным, и заметить расхождение было нечем.

    Заодно это открывает ручной ввод: проект, которого в справочнике нет
    вовсе — планируемый или известный из переписки, — входит в расчёт тем же
    путём и всюду помечен как поставленный руками.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in (1, 2, 3)}
    metrics = {
        1: {"price_per_sqm": 500_000, "observed_at": "2026-08-18", "units_per_month": 5.0},
        2: {"price_per_sqm": 520_000, "observed_at": "2026-08-18", "units_per_month": 6.0},
        3: {"price_per_sqm": 560_000, "observed_at": "2026-08-18", "units_per_month": 4.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7300 + i / 1000, "longitude": 37.4400,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in (1, 2, 3)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    # Точка совпадает с первым проектом — у объекта есть свой прайс, иначе
    # раздел цены не считается вовсе и сравнивать нечего.
    plain = service.build_report("55.73100, 37.44000", codes=[BLOCK_PRICE])
    assert plain["blocks"][0]["peers"]["median"] == 540_000
    assert plain["blocks"][0]["peers"]["count"] == 2
    assert plain["comparison"]["added_by_hand"] == 0

    # Вписанный руками дорогой сосед обязан сдвинуть медиану.
    with_hand = service.build_report(
        "55.73100, 37.44000",
        codes=[BLOCK_PRICE],
        extra_peers=[{
            "complex_id": -1, "name": "Планируемый", "segment": "Бизнес",
            "price_per_sqm": 900_000, "observed_at": "2026-08-19", "units_per_month": 2.0,
        }],
    )
    assert with_hand["comparison"]["added_by_hand"] == 1
    assert with_hand["blocks"][0]["peers"]["median"] == 560_000
    assert with_hand["blocks"][0]["peers"]["count"] == 3

    # Признак едет с соседом: число со слов не должно выглядеть как снятое.
    hand = next(row for row in with_hand["peers"] if row["name"] == "Планируемый")
    assert hand["added_by_hand"] is True

    # Пустое имя — не проект, и молча в выборку не попадает.
    empty = service.build_report(
        "55.73100, 37.44000", codes=[BLOCK_PRICE],
        extra_peers=[{"price_per_sqm": 900_000}],
    )
    assert empty["comparison"]["added_by_hand"] == 0


def test_the_page_sends_hand_added_peers_to_the_server() -> None:
    """Пересчёт обязан идти с добавленными, иначе сервер их не увидит."""
    from market_search.cabinet import CABINET_PAGE

    assert "extra_peers:[...added.values()]" in CABINET_PAGE
    # Форма ручного ввода и её требование: без названия проекта нет.
    assert 'id="mAdd"' in CABINET_PAGE
    assert "У проекта должно быть название." in CABINET_PAGE
    # Одного числа достаточно, но хоть одно нужно.
    assert "Нужно хотя бы одно число: прайс, темп или остаток." in CABINET_PAGE
    # Ключ отрицательный — с идентификаторами источника не столкнётся.
    assert "complex_id:--handSeq" in CABINET_PAGE
    # И видно в таблице, что сосед вписан руками.
    assert 'tr.byhand td:first-child:after{content:" · вручную"' in CABINET_PAGE
    assert "поставлено вручную" in CABINET_PAGE


def test_a_neighbour_without_a_fresh_price_stays_in_the_sample(tmp_path) -> None:
    """Из семнадцати сопоставимых в выборку попадал один.

    У площадки на Алексея Дикого у семи соседей прайс был старше полугода, у
    девяти его не было вовсе — и все шестнадцать выбрасывались из отчёта
    целиком. Между тем темп продаж, остаток и размер лота у них есть, а для
    голого участка вопрос «что здесь строить» стоит раньше вопроса «почём».

    Цена такого соседа в расчёт не идёт и лежит отдельным полем со своей
    датой: медиана её не подхватит, а посмотреть на неё можно.
    """
    from market_search.metrics import BLOCK_PACE, BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in (1, 2, 3)}
    metrics = {
        1: {"price_per_sqm": 500_000, "observed_at": "2026-08-18", "units_per_month": 5.0},
        # Прайс позапрошлогодний — цена мёртвая, а темп живой.
        2: {"price_per_sqm": 300_000, "observed_at": "2024-01-10", "units_per_month": 12.0},
        # Цены нет вовсе, но темп источник знает.
        3: {"units_per_month": 9.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7300 + i / 1000, "longitude": 37.4400,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in (1, 2, 3)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    report = service.build_report("55.73100, 37.44000", codes=[BLOCK_PRICE, BLOCK_PACE])
    names = {row["name"] for row in report["peers"]}
    assert names == {"Сосед 2", "Сосед 3"}, "сосед без свежей цены обязан остаться"

    stale = next(row for row in report["peers"] if row["name"] == "Сосед 2")
    assert "price_per_sqm" not in stale, "мёртвая цена не должна попасть в расчёт"
    assert stale["stale_price_per_sqm"] == 300_000
    assert stale["price_status"] == "устарела"
    assert next(r for r in report["peers"] if r["name"] == "Сосед 3")["price_status"] == "нет"

    # В разделе о цене их нет — сравнивать нечем; в разделе о темпе они есть.
    pace = next(b for b in report["blocks"] if b["code"] == BLOCK_PACE)
    assert pace["peers"]["median"] == 10.5


def test_the_city_comparison_can_be_switched_off(tmp_path) -> None:
    """«Зачем мне сравнение с Москвой в целом?» — вопрос владельца, и верный.

    Для площадки без своего проекта медиана класса по всей Москве отвечает не
    на тот вопрос: решают соседи в трёх километрах, а город рядом с ними
    только шумит.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in (1, 2)}
    metrics = {
        1: {"price_per_sqm": 500_000, "observed_at": "2026-08-18", "units_per_month": 5.0},
        2: {"price_per_sqm": 520_000, "observed_at": "2026-08-18", "units_per_month": 6.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7300 + i / 1000, "longitude": 37.4400,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in (1, 2)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    with_city = service.build_report("55.73100, 37.44000", codes=[BLOCK_PRICE])
    assert with_city["blocks"][0]["city"]
    assert with_city["city"]["asked"] is True

    without = service.build_report("55.73100, 37.44000", codes=[BLOCK_PRICE], city_reference=False)
    assert without["blocks"][0]["city"] == {}
    assert without["city"]["asked"] is False
    # Соседи при этом считаются как обычно: выключается город, а не сравнение.
    assert without["blocks"][0]["peers"]["count"] == with_city["blocks"][0]["peers"]["count"]


def test_a_bare_site_gets_a_verdict_about_what_to_build(tmp_path) -> None:
    """«Вывод не сложился» стоял ровно там, где решение и принимают.

    У площадки нет ни прайса, ни темпа, и обычный вывод — «цена рынком не
    подтверждается» — не складывается: сравнивать нечего. Но вопрос покупки
    именно здесь и стоит: что строить и почём. Соседи отвечают на оба.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {1: "Элит/De Luxe", 2: "Элит/De Luxe", 3: "Премиум"}
    metrics = {
        1: {"price_per_sqm": 3_000_000, "observed_at": "2026-08-18",
            "units_per_month": 1.2, "sold_lot_avg": 120.0},
        2: {"price_per_sqm": 3_200_000, "observed_at": "2026-08-18",
            "units_per_month": 0.8, "sold_lot_avg": 140.0},
        3: {"price_per_sqm": 900_000, "observed_at": "2026-08-18", "units_per_month": 4.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7340 + i / 2000, "longitude": 37.5657,
         "address": "Москва, ЦАО, Хамовники, набережная"}
        for i in (1, 2, 3)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    # Точка нарочно в стороне от всех троих: это площадка, а не проект.
    report = service.build_report("55.73800, 37.56570", codes=[BLOCK_PRICE])
    assert not report["subject"]["metrics"].get("price_per_sqm")
    site = report["analysis"]["site"]

    # Класс — по числу проектов, а не по деньгам: один дорогой сосед не делает
    # место дорогим.
    assert site["segment"] == "элитный"
    assert site["projects"] == 2
    assert site["price_per_sqm"] == 3_100_000
    assert site["units_per_month"] == 1.0
    assert site["sold_lot_avg"] == 130.0
    assert "Здесь строят" in site["headline"]

    # И это же становится главным выводом отчёта — вместо «не сложился».
    assert report["analysis"]["overall"] == site


def test_the_neighbours_to_show_are_picked_in_one_place() -> None:
    """Галочки стояли в каждой таблице, а выбор всё равно общий.

    Отметив соседа в разделе о цене, человек видел галочку появившейся во
    всех остальных и вправе был счесть это ошибкой. Одно поведение — одно
    место: список соседей в шапке отчёта, и отмечают только там.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "const onChart=new Set();" in CABINET_PAGE
    assert 'class="whoshow"' in CABINET_PAGE
    assert "<b>Показать на графиках:</b>" in CABINET_PAGE
    # Колонок с галочками в таблицах разделов больше нет.
    section = CABINET_PAGE[CABINET_PAGE.index("function sectionTable"):]
    section = section[: section.index("if(!cols) return")]
    assert "pick" not in section
    # Сосед без помесячных чисел отметиться не может, и причина названа.
    assert 'title="помесячных чисел по нему нет"' in CABINET_PAGE
    # Перерисовка без запроса к серверу.
    assert "if(box.checked) onChart.add(id); else onChart.delete(id);\n      render(lastReport);" in CABINET_PAGE
    # В печать список выбора не идёт.
    assert "  .whoshow,#tip{display:none !important}" in CABINET_PAGE


def test_only_the_subject_is_labelled_on_screen() -> None:
    """Четыре имени висели постоянно, у остальных надо было наводить.

    Почему именно эти четыре — из карты не следует никак: это крайние по
    осям, но читателю про оси ничего не сказано. На экране постоянная подпись
    одна, своя. На бумаге наведения нет, и там крайние подписываются — иначе
    карта в PDF становится анонимной.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "svg text.edge{opacity:0}" in CABINET_PAGE
    assert "  svg text.edge{opacity:1}" in CABINET_PAGE
    assert "if(own) svg+=label(own,'mine');" in CABINET_PAGE
    assert "edges.forEach(p=>{if(!marks.includes(p))svg+=label(p,'edge')});" in CABINET_PAGE
    # Отмеченные на графиках подписаны и на карте — их отметили, чтобы за
    # ними следить, и наводить на них каждый раз человек не просил.
    assert "marks.forEach(p=>{svg+=label(p,'mine')});" in CABINET_PAGE


def test_the_site_verdict_shows_the_whole_product_line(tmp_path) -> None:
    """«Здесь строят элитный» без линейки вокруг — утверждение без основания.

    Вывод называет один класс, а решение принимают, видя всё: сколько чего
    рядом, по какой цене, каким темпом и каким лотом.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {1: "Элит/De Luxe", 2: "Элит/De Luxe", 3: "Премиум", 4: "Премиум"}
    metrics = {
        1: {"price_per_sqm": 3_000_000, "observed_at": "2026-08-18",
            "units_per_month": 1.2, "sold_lot_avg": 120.0, "lot_count": 40},
        2: {"price_per_sqm": 3_200_000, "observed_at": "2026-08-18",
            "units_per_month": 0.8, "sold_lot_avg": 140.0, "lot_count": 30},
        # Прайса нет — в цену не идёт, в счёт и темп идёт.
        3: {"units_per_month": 4.0, "sold_lot_avg": 80.0, "lot_count": 100},
        4: {"price_per_sqm": 900_000, "observed_at": "2026-08-18",
            "units_per_month": 6.0, "sold_lot_avg": 70.0, "lot_count": 60},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7340 + i / 2000, "longitude": 37.5657,
         "address": "Москва, ЦАО, Хамовники, набережная"}
        for i in (1, 2, 3, 4)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    report = service.build_report("55.73800, 37.56570", codes=[BLOCK_PRICE])
    mix = report["analysis"]["site"]["mix"]
    assert [row["segment"] for row in mix] == ["элитный", "премиум"]

    premium = mix[1]
    assert premium["projects"] == 2
    # Один из двух без цены: медиана по одному прайсу не должна читаться как
    # медиана по двум проектам, поэтому счёт с ценой назван отдельно.
    assert premium["priced"] == 1
    assert premium["price_median"] == 900_000
    assert premium["units_per_month"] == 5.0
    assert premium["exposure"] == 160

    # Раскладка печатается рядом с выводом.
    from market_search.cabinet import CABINET_PAGE

    assert "Что продаётся вокруг" in CABINET_PAGE
    assert "— здешний" in CABINET_PAGE


def test_no_price_label_falls_outside_the_chart(tmp_path) -> None:
    """«Вылезли цены»: у трёх верхних столбиков чисел не было видно.

    Поле картинки кончалось там же, где самый длинный столбик, а подпись
    ставилась за его концом — у самого дорогого проекта она уезжала за край
    целиком, у соседних обрезалась. Проверяется геометрия, а не текст: тест
    гоняет настоящую функцию в node и смотрит координаты подписей.
    """
    import json
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.cabinet import CABINET_PAGE

    start = CABINET_PAGE.index("function priceChart(")
    end = CABINET_PAGE.index("\n}", CABINET_PAGE.index("return '<div class=\"wrap\">'+svg", start)) + 2
    source = CABINET_PAGE[start:end]

    harness = """
const num=(v,d=0)=>v===null||v===undefined?'—':String(v);
const esc=s=>String(s===null||s===undefined?'':s);
"""
    driver = """
const peers=[
  {name:'Дешёвый', price_per_sqm:268800},
  {name:'Средний', price_per_sqm:540715},
  {name:'Самый дорогой сосед', price_per_sqm:780032},
];
const html=priceChart(peers,{name:'Кутузов Сити',price_per_sqm:708109},540715);
const width=Number(html.match(/viewBox="0 0 (\\d+)/)[1]);
const labels=[...html.matchAll(/<text x="(\\d+(?:\\.\\d+)?)"[^>]*>([^<]*)<\\/text>/g)]
  .map(m=>({x:Number(m[1]), text:m[2]}));
console.log(JSON.stringify({width, labels}));
"""
    path = tmp_path / "price.js"
    path.write_text(harness + source + driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])

    # Каждая подпись начинается внутри поля и оставляет место на само число.
    for label in result["labels"]:
        assert label["x"] <= result["width"], f"подпись «{label['text']}» за краем"
    values = [row for row in result["labels"] if re.fullmatch(r"\d+", row["text"])]
    assert values, "подписи значений вообще не нашлись"
    longest = max(values, key=lambda row: row["x"])
    assert result["width"] - longest["x"] >= 60, "самой длинной подписи не хватит места"


def test_a_chart_label_does_not_read_as_a_project_number() -> None:
    """«проект 4» читалось как «проект номер четыре».

    А это четыре ДДУ за последний месяц — у проекта, у которого есть имя.
    Имя и значение разделены, единица названа.
    """
    from market_search.cabinet import CABINET_PAGE

    sales = CABINET_PAGE[CABINET_PAGE.index("function salesChart"):]
    sales = sales[: sales.index("function remainChart")]

    assert "'проект'" not in sales.replace("(own.name||'проект')", "")
    assert "${ownName} · ${num(at(own,lastOwn,key),digits)} ${unit}" in sales
    assert "медиана · ${num(lastMed,digits||1)} ${unit}" in sales


def test_a_manual_class_reaches_the_sections_not_only_the_sample(tmp_path) -> None:
    """В шапке «Премиум (выбран вручную)», строкой ниже «своего класса бизнес».

    Выбранный класс менял отбор соседей, но до самого проекта не доезжал:
    `own["segment"]` оставался меткой «Пульса». Разделы продолжали считать
    своим классом прежний и сравнивали проект с медианой класса, из которого
    его только что вывели, — и с городской медианой того же прежнего класса.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {1: "Бизнес", 2: "Премиум", 3: "Премиум", 4: "Бизнес"}
    metrics = {
        1: {"price_per_sqm": 708_109, "observed_at": "2026-08-18", "units_per_month": 4.6},
        2: {"price_per_sqm": 900_000, "observed_at": "2026-08-18", "units_per_month": 3.0},
        3: {"price_per_sqm": 950_000, "observed_at": "2026-08-18", "units_per_month": 2.0},
        4: {"price_per_sqm": 520_000, "observed_at": "2026-08-18", "units_per_month": 9.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7158 + (i - 1) / 3000, "longitude": 37.4330,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in (1, 2, 3, 4)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    plain = service.build_report("55.71580, 37.43300", codes=[BLOCK_PRICE])
    assert plain["subject"]["metrics"]["segment"] == "Бизнес"

    picked = service.build_report(
        "55.71580, 37.43300", codes=[BLOCK_PRICE], segment_override="Премиум"
    )
    # Метка источника сохраняется отдельно — решение владельца от 18.08.2026.
    assert picked["subject"]["segment"] == "Премиум"
    assert picked["subject"]["segment_source"] == "manual"
    assert picked["subject"]["segment_by_source"] == "Бизнес"
    # А считают разделы уже по выбранному классу.
    assert picked["subject"]["metrics"]["segment"] == "Премиум"
    same = picked["blocks"][0]["peers"]["same_class"]
    assert same["count"] == 2, "«своим классом» обязаны стать премиальные соседи"
    assert same["median"] == 925_000


def test_every_section_has_its_own_chart_and_the_stock_goes_last() -> None:
    """График был только у цены, темпа и остатка — а вопросов пять.

    Метры в месяц и средний лот по месяцам лежали в том же отчёте и не
    рисовались: помесячная площадь у `dynamics` есть, её просто не
    запрашивали. Порядок разделов — ход рассуждения: почём, как быстро, каким
    лотом, сколько метров, и только потом сколько осталось; остаток стоял
    третьим, посреди разговора о продукте, хотя он итог всего предыдущего.
    """
    from market_search.cabinet import CABINET_PAGE, SECTIONS

    # Утверждение здесь — ПОРЯДОК рассуждения, а не состав списка: равенство
    # целиком запрещает заводить новый раздел, то есть падает на добавленном, а
    # не на сломанном. Разделы о комнатности, оплате и покупателе встали после
    # остатка — это уже разговор о продукте и сделке, а не о цене метра.
    codes = [code for code, _, _ in SECTIONS]
    order = [code for code in codes if code in {"price", "pace", "lot_size", "absorption", "stock"}]
    assert order == ["price", "pace", "lot_size", "absorption", "stock"]
    assert codes.index("stock") < min(
        codes.index(code) for code in ("rooms", "payment", "channel")
    )
    # Причина пустого графика приходит из ctx: у «Пульса» и у второго
    # источника она разная, и зашитая фраза называла бы одному чужую.
    assert "b.code==='lot_size'?lotChart(ctx.sales,ctx.salesNote)" in CABINET_PAGE
    assert "b.code==='absorption'?salesChart(ctx.sales,'area','м²',0,ctx.salesNote)" in CABINET_PAGE
    assert "Средний проданный лот по месяцам, м²" in CABINET_PAGE
    # Средний лот — метры делить на ДДУ, а не отдельное поле источника.
    assert "(p.sold&&p.area&&p.sold>0)?p.area/p.sold:null" in CABINET_PAGE


def test_a_dash_in_the_table_is_explained_not_left_hanging() -> None:
    """«Почему из 20 тут только 7» — в выборке двадцать, а чисел семь.

    Источник знает нужное не про всех, и таблица выглядела наполовину пустой
    без объяснения. Прочерк — не ноль, и это сказано.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "Это число источник знает про" in CABINET_PAGE
    assert "прочерк — не ноль, а отсутствие данных" in CABINET_PAGE


def test_priced_peers_are_not_crowded_out_by_priceless_ones(tmp_path) -> None:
    """На графике цен стало семь столбиков при двадцати строках в таблице.

    Соседи без действующей цены остаются в выборке — они нужны разделам о
    продукте. Но лимит они делили с ценовыми, и ближайшие двадцать
    сопоставимых оказывались наполовину бесценовыми: проекты с прайсом чуть
    дальше в выборку уже не попадали, лимит кончался раньше. Правка
    задумывалась как добавление, а вышла заменой.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    # Три ближайших соседа без цены, два подальше — с ценой.
    segments = {i: "Бизнес" for i in range(1, 6)}
    metrics = {
        1: {"units_per_month": 5.0},
        2: {"units_per_month": 6.0},
        3: {"units_per_month": 7.0},
        4: {"price_per_sqm": 500_000, "observed_at": "2026-08-18", "units_per_month": 8.0},
        5: {"price_per_sqm": 600_000, "observed_at": "2026-08-18", "units_per_month": 9.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7300 + i / 500, "longitude": 37.4400,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in range(1, 6)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    # Лимит — два соседа. Ближайшие два бесценовые; будь корзина общей, на
    # графике цен не осталось бы ни одного столбика.
    report = service.build_report("55.73100, 37.44000", codes=[BLOCK_PRICE], peers_limit=2)
    priced = [row["name"] for row in report["peers"] if row.get("price_per_sqm")]
    assert priced == ["Сосед 4", "Сосед 5"], "ценовые обязаны набраться до лимита"
    # И бесценовые тоже взяты — своим счётом, сверх ценовых.
    assert len([r for r in report["peers"] if not r.get("price_per_sqm")]) == 2
    # Порядок в выборке — по расстоянию, как и был.
    distances = [row["distance_km"] for row in report["peers"]]
    assert distances == sorted(distances)


def test_the_price_chart_says_how_many_bars_it_could_draw() -> None:
    """График из семи столбиков при двадцати строках читается как потеря."""
    from market_search.cabinet import CABINET_PAGE

    assert "Столбик есть у ${withPrice} из ${peers.length} соседей выборки" in CABINET_PAGE
    assert "В разделах о темпе, лоте" in CABINET_PAGE


def test_the_hint_finds_the_plot_of_a_loaded_project(tmp_path) -> None:
    """«Ввёл участок, а кнопка пишет: укажите участок».

    У загруженного проекта вводные восстановлены, ТЭП и плата за ВРИ
    посчитаны, а текст в поле участка пустой — он не часть модели и с
    проектом не сохраняется. Кнопка смотрела только в это поле и отвечала
    «укажите участок» там, где участок известен и разобран.

    Порядок источников — от точного к приблизительному: координаты
    разобранного участка, потом запрос, которым его нашли, потом набранное.
    """
    import json
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.ui_v6 import PRICE_HINT_SCRIPT

    body = PRICE_HINT_SCRIPT[PRICE_HINT_SCRIPT.index("  const CADASTRE="):]
    body = body[: body.index("\n  //")]

    harness = """
let fields={};
const document={getElementById:id=>fields[id]||null};
let landLookup=null;
"""
    driver = """
const out={};
// Загруженный проект: поле пустое, но участок разобран и знает координаты.
fields={cadastralNumbers:{value:''}};
landLookup={query:'77:07:0013005:1042', results:[
  {found:false, center:null},
  {found:true, center:{lat:55.71584, lng:37.43303}},
]};
out.loaded=locationHint();

// Участок с номером: номер едет вместе с точкой — по нему выбирается свод
// региона (#657), а у точки адреса с областью нет.
landLookup={query:'', results:[
  {found:true, kind:'land', cadastral_number:'50:12:0100105:1234', center:{lat:55.91, lng:37.73}},
]};
out.withNumber=locationHint();

// Поле заполнено руками — берётся первый участок из списка.
fields={cadastralNumbers:{value:'77:07:0013005:1042, 77:07:0013005:1043'}};
landLookup=null;
out.typed=locationHint();

// Ни поля, ни координат — но запрос, которым участок нашли, остался.
fields={cadastralNumbers:{value:''}};
landLookup={query:'Москва, Саввинская наб, д 25', results:[{found:true, center:null}]};
out.query=locationHint();

// Пусто везде — это отказ, а не выдуманное место.
fields={}; landLookup=null;
out.nothing=locationHint();

// Адрес, набранный руками в том же поле: этот формат прямо предложен в
// подсказке поля, и запятая в нём часть адреса, а не разделитель.
fields={cadastralNumbers:{value:'Московская область, г. Мытищи, ул. Мира, 1'}};
landLookup=null;
out.address=locationHint();
console.log(JSON.stringify(out));
"""
    path = tmp_path / "hint-where.js"
    path.write_text(harness + body + driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])

    # Координаты однозначны и разбора не требуют — они первыми.
    assert result["loaded"] == {"latitude": 55.71584, "longitude": 37.43303}
    assert result["withNumber"] == {
        "latitude": 55.91, "longitude": 37.73, "cadastral": "50:12:0100105:1234"
    }
    assert result["typed"] == {"address": "77:07:0013005:1042"}
    # Адрес запятой не режется: она разделяет участки в списке номеров, а
    # внутри адреса — часть его самого.
    assert result["query"] == {"address": "Москва, Саввинская наб, д 25"}
    assert result["nothing"] is None
    assert result["address"] == {"address": "Московская область, г. Мытищи, ул. Мира, 1"}


def test_picked_peers_are_drawn_on_every_chart_not_only_price() -> None:
    """Галочка была одна — у цены, а вопросов пять.

    ДДУ, метры, лот и остаток сравнивают ровно так же: своё против соседа.
    Столбики остаются у своего проекта — сравнивают с ним, а не всех со
    всеми, — а отмеченные ложатся поверх линиями. Цвет у проекта один на все
    графики: отмеченный в одном разделе узнаётся в остальных.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "const PICKED=['#1367AE'" in CABINET_PAGE
    assert "const pickedColour=(rows,row)=>PICKED[rows.indexOf(row)%PICKED.length];" in CABINET_PAGE

    sales = CABINET_PAGE[CABINET_PAGE.index("function salesChart"):]
    sales = sales[: sales.index("function lotChart")]
    # Одинаковые числа — одинаковой формой: сосед рисуется таким же столбиком
    # рядом, а не линией поверх.
    assert "const picked=rows.filter(r=>!r.own&&r.shown);" in sales
    assert "const bw=Math.max(3,group/(1+picked.length));" in sales
    assert "const series=[{row:own,colour:'#C4581B'}]" in sales
    assert "<path" not in sales.split("const series=")[1].split("months.forEach")[1][:400]

    remain = CABINET_PAGE[CABINET_PAGE.index("function remainChart"):]
    remain = remain[: remain.index("\n}")]
    assert "const picked=rows.filter(r=>!r.own&&r.shown);" in remain
    # Шкала считается вместе с отмеченными, иначе линия соседа уходит за поле.
    assert "picked.flatMap(r=>(r.points||[]).map(p=>p.rem)" in remain


def test_the_hint_separates_the_market_level_from_a_start_price(tmp_path) -> None:
    """«Рекомендуемая цена — видимо средняя. Значит стартовой быть не может?»

    Вопрос верный. Медиана действующих прайсов — уровень рынка сегодня, у
    проектов на разных стадиях: кто-то распродан наполовину и поднял цену,
    кто-то только вышел. Для старта продаж сравнима цена входа соседей —
    медиана их самых дешёвых лотов, та, с которой заводят покупателя.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in (1, 2, 3)}
    metrics = {
        1: {"price_per_sqm": 500_000, "price_per_sqm_min": 430_000,
            "observed_at": "2026-08-18", "units_per_month": 5.0},
        2: {"price_per_sqm": 520_000, "price_per_sqm_min": 450_000,
            "observed_at": "2026-08-18", "units_per_month": 6.0},
        3: {"price_per_sqm": 560_000, "price_per_sqm_min": 470_000,
            "observed_at": "2026-08-18", "units_per_month": 4.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7300 + i / 1000, "longitude": 37.4400,
         "address": "Москва, ЗАО, район Можайский, дом"}
        for i in (1, 2, 3)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    hint = service.build_report("55.73050, 37.44050", codes=[BLOCK_PRICE])["price_hint"]

    assert hint["price_per_sqm"] == 520_000, "уровень рынка — медиана действующих"
    # Цена входа считается по самым дешёвым лотам соседей и ниже уровня рынка.
    assert hint["entry_per_sqm"] == 450_000
    assert hint["entry_sample"] == 3
    assert hint["entry_gap_pct"] == -13.5


def test_the_premium_names_the_trade_not_only_its_halves() -> None:
    """«И по цене соседей? Не только темпом?» — выбор один, а не две половины.

    Деньги премии и потерянный срок стояли порознь, и складывать их человек
    должен был в уме. Отказ от премии — это одновременно минус её деньги и
    минус её срок; названы вместе, и названо допущение: цена соседей не
    покупает их темп сама по себе.
    """
    from market_search.verdict import price_of_premium

    subject = {"price_per_sqm": 708_109, "remaining_area": 10_534,
               "remaining_units": 165, "units_per_month": 4.6}
    peers = [
        {"price_per_sqm": 560_000, "units_per_month": 12.0},
        {"price_per_sqm": 570_000, "units_per_month": 13.0},
    ]
    money = price_of_premium(subject, peers)

    assert money["premium_on_remainder"] == 1_507.5
    assert money["months_lost"] == 22.7
    # Цена месяца — деньги премии, делённые на выигранный срок.
    assert money["price_of_month"] == 66.4
    assert "Отказ от премии" in money["trade"]
    assert "не покупает их темп сама по себе" in money["trade"]


def test_hovering_a_month_shows_its_numbers_on_every_chart() -> None:
    """«При наведении на точку данные нельзя показывать?» — можно и нужно.

    Полоса на всю высоту месяца, а не попадание в саму точку: столбик бывает
    шириной три пикселя, а линия — полтора, и вопрос всё равно про месяц
    целиком, а не про одну серию.
    """
    from market_search.cabinet import CABINET_PAGE

    # Каждая функция режется по своей границе: блок, вставленный не в ту
    # функцию, обязан быть виден тесту, а не спрятаться в соседней.
    for name, ends, needle in (
        ("trendChart", "function salesChart", "медиана соседей: ${num(b.p50)} ₽/м²"),
        ("salesChart", "function lotChart", "${one.row.name}: ${num(v,digits)} ${unit}"),
        ("remainChart", "// Премия по месяцам", "${own.name}: ${num(pts[i].rem)} лотов"),
    ):
        body = CABINET_PAGE[CABINET_PAGE.index("function " + name):]
        body = body[: body.index(ends)]
        assert needle in body, name
        assert 'fill="transparent"' in body, name
        assert "data-tip=" in body, name


def test_right_hand_labels_do_not_overlap_on_the_bar_charts() -> None:
    """«Кутузов Сити · 48,4» и «медиана · 79,5» легли друг на друга.

    Подписи ставились каждая на своей высоте: стоило числам сойтись, и они
    накрывали друг друга. Тот же двухпроходный расклад, что на графике цены,
    — расталкивание вниз и возврат в поле снизу вверх.
    """
    from market_search.cabinet import CABINET_PAGE

    sales = CABINET_PAGE[CABINET_PAGE.index("function salesChart"):]
    sales = sales[: sales.index("function lotChart")]
    assert "tags.sort((a,b)=>a.y-b.y);" in sales
    assert "tags.forEach(t=>{t.at=Math.max(t.y,prev+12);prev=t.at});" in sales
    assert "for(let i=tags.length-1;i>=0;i--){tags[i].at=Math.min(tags[i].at,floor);floor=tags[i].at-12}" in sales


def test_the_chart_tooltip_is_ours_not_the_browser_one() -> None:
    """«Показало данные один раз, и всё».

    Встроенная подсказка SVG показывается один раз на элемент: пока указатель
    ходит внутри того же месяца, она больше не появляется. Своя подсказка
    следует за указателем и живёт слоем над страницей.
    """
    from market_search.cabinet import CABINET_PAGE

    # В графиках не осталось встроенных подсказок — только свои.
    charts = CABINET_PAGE[CABINET_PAGE.index("function priceChart"):]
    charts = charts[: charts.index("function deepCard")]
    assert "<title>" not in charts
    assert charts.count("data-tip=") >= 6

    assert 'id="tip"' in CABINET_PAGE
    assert "white-space:pre-line" in CABINET_PAGE
    # Палец тоже показывает подсказку, а не только мышь.
    assert "['pointermove','pointerdown'].forEach(kind=>{" in CABINET_PAGE
    # Прокрутка и уход указателя её гасят: иначе повисает над страницей.
    assert "window.addEventListener('scroll',hideTip" in CABINET_PAGE


def test_the_cabinet_footer_carries_the_banner(tmp_path, monkeypatch) -> None:
    """Кроп из окна Платона в карточке был огрызком — он сделан под плашку
    большого сайта. Баннер владельца широкий, с цитатой и подписью внутри, и
    ему нужна вся ширина: место ему в подвале.

    Файл лежит рядом с кодом и отдаётся адресом. Копии в base64 нет: страница
    уходит целиком на каждый запрос, и вес картинки платился бы каждым
    открытием — правило то же, что у эмблемы и у версии.
    """
    from fastapi.testclient import TestClient

    from market_search.cabinet import CABINET_PAGE

    assert '<img src="/assets/platon-quote.webp"' in CABINET_PAGE
    assert "data:image" not in CABINET_PAGE
    # Реплика нарисована в баннере — второй раз текстом её на экране нет.
    assert CABINET_PAGE.count("Хорошие дома начинаются с правильных вопросов") == 1
    assert ".plato-footer img{width:100%" in CABINET_PAGE
    # У картинки есть подпись для тех, кто её не видит.
    assert 'alt="Платон Сергеевич Федоскин' in CABINET_PAGE
    # На бумаге подвал остаётся: это подпись отчёта, а не кнопка.
    assert ".plato-footer{margin:18px 0 0;break-inside:avoid}" in CABINET_PAGE

    import main_legacy

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    answer = TestClient(main_legacy.app).get("/assets/platon-quote.webp")
    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("image/")
    # Вес: страницу открывают с телефона, и мегабайты тут ни к чему.
    assert len(answer.content) < 200_000

def test_the_map_puts_neighbours_where_they_actually_stand(tmp_path) -> None:
    """Схема соседей: стороны света настоящие, а не «примерно вправо».

    Таблица говорит «1,2 км» и молчит о том, с какой стороны, — а сторона
    бывает всем ответом: восемьсот метров через реку это другой берег.
    Проверяется геометрия настоящей функции в node: сосед к северу обязан
    оказаться выше объекта, сосед к востоку — правее, и оба на своём удалении.
    """
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.cabinet import CABINET_PAGE

    # Срез берётся от розы ветров: она объявлена рядом с функцией и нужна ей.
    start = CABINET_PAGE.index("const COMPASS=")
    end = CABINET_PAGE.index("\n}", CABINET_PAGE.index("return '<div class=\"wrap\">'+svg", start)) + 2
    source = CABINET_PAGE[start:end]

    harness = """
const num=(v,d=0)=>v===null||v===undefined?'—':Number(v).toFixed(d);
const esc=s=>String(s===null||s===undefined?'':s);
const CLASS_COLOR={'Бизнес':'#1367AE','Премиум':'#8E44AD'};
"""
    driver = """
const subject={latitude:55.7300, longitude:37.5600, project_name:'Площадка'};
// Ровно на север, ровно на восток, ровно на юг — по километру от объекта.
const rows=[
  {__own:true, name:'Площадка'},
  {name:'Северный', segment:'Бизнес', price_per_sqm:700000,
   latitude:55.7300+1/110.57, longitude:37.5600},
  {name:'Восточный', segment:'Бизнес', price_per_sqm:800000,
   latitude:55.7300, longitude:37.5600+1/(111.32*Math.cos(55.73*Math.PI/180))},
  {name:'Южный', segment:'Премиум', __picked:true,
   latitude:55.7300-2/110.57, longitude:37.5600},
  {name:'Без координат', segment:'Бизнес'},
];
const html=mapChart(rows, subject);
const circles=[...html.matchAll(/<circle cx="([\\d.]+)" cy="([\\d.]+)" r="([\\d.]+)"[^>]*?(?:data-tip="([^"]*)")?><\\/circle>/g)]
  .map(m=>({x:Number(m[1]), y:Number(m[2]), r:Number(m[3]), tip:m[4]||''}));
const always=[...html.matchAll(/<text class="mine"[^>]*>([^<]*)<\\/text>/g)].map(m=>m[1]);
const printed=[...html.matchAll(/<text class="edge"[^>]*>([^<]*)<\\/text>/g)].map(m=>m[1]);
console.log(JSON.stringify({html, circles, always, printed}));
"""
    path = tmp_path / "map.js"
    path.write_text(harness + source + driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])

    named = {row["tip"].split("&#10;")[0]: row for row in result["circles"] if row["tip"]}
    assert {"Северный", "Восточный", "Южный", "Площадка"} <= set(named)
    own = named["Площадка"]
    # Север — вверх (y меньше), восток — вправо (x больше), юг — вниз.
    assert named["Северный"]["y"] < own["y"] - 20
    assert abs(named["Северный"]["x"] - own["x"]) < 0.5
    assert named["Восточный"]["x"] > own["x"] + 20
    assert abs(named["Восточный"]["y"] - own["y"]) < 0.5
    assert named["Южный"]["y"] > own["y"] + 20
    # Вдвое дальше — вдвое дальше и на схеме, а не «где-то ниже».
    assert abs((named["Южный"]["y"] - own["y"]) - 2 * (own["y"] - named["Северный"]["y"])) < 1

    # Сторона света названа словом: «км» без стороны — это уже есть в таблице.
    assert "на север" in named["Северный"]["tip"]
    assert "на восток" in named["Восточный"]["tip"]
    assert "на юг" in named["Южный"]["tip"]
    # Соседа без цены схема не выдумывает и не прячет.
    assert "действующей цены нет" in named["Южный"]["tip"]

    # Отмеченный подписан всегда, ближайшие — только на бумаге.
    assert "Южный" in result["always"]
    assert "Северный" in result["printed"] and "Восточный" in result["printed"]
    # Сосед без координат на схему не попадает — и не притворяется, что попал.
    assert "Без координат" not in result["html"]

    # Точки и растр обязаны быть в одной проекции. Подложку режет сервер по
    # bbox из этой же ссылки; если страница расставляет точки хоть немного
    # иначе, проект уезжает на соседнюю улицу — и по картинке это неотличимо
    # от правды, потому что улица настоящая и дом на ней стоит.
    import math
    import re as _re

    box = _re.search(r"/land/basemap\?bbox=(-?[\d.]+),(-?[\d.]+),(-?[\d.]+),(-?[\d.]+)",
                     result["html"])
    assert box, "карта не запрашивает подложку"
    min_x, min_y, max_x, max_y = (float(box.group(i)) for i in (1, 2, 3, 4))
    merc = 20037508.342789244
    view = _re.search(r'viewBox="0 0 (\d+) (\d+)"', result["html"])
    frame_w, frame_h = int(view.group(1)), int(view.group(2))
    # Растр приходит под bbox без полей, поэтому доля bbox — это доля картинки.
    assert abs((max_x - min_x) / (max_y - min_y) - frame_w / frame_h) < 0.01

    def where(latitude: float, longitude: float) -> tuple[float, float]:
        x = longitude * merc / 180
        y = math.log(math.tan((90 + latitude) * math.pi / 360)) * merc / math.pi
        return ((x - min_x) / (max_x - min_x) * frame_w,
                (max_y - y) / (max_y - min_y) * frame_h)

    for name, latitude, longitude in [
        ("Северный", 55.7300 + 1 / 110.57, 37.5600),
        ("Восточный", 55.7300, 37.5600 + 1 / (111.32 * math.cos(55.73 * math.pi / 180))),
        ("Южный", 55.7300 - 2 / 110.57, 37.5600),
    ]:
        want_x, want_y = where(latitude, longitude)
        assert abs(named[name]["x"] - want_x) < 0.6, f"{name}: не туда по долготе"
        assert abs(named[name]["y"] - want_y) < 0.6, f"{name}: не туда по широте"


def test_the_map_says_out_loud_who_is_missing_from_it() -> None:
    """Соседа без координат на схеме нет, и об этом сказано в самой карточке.

    Отсутствие точки читается как отсутствие соседа: пустой результат — не
    «чисто». Схема рисуется до «Карты рынка» — сначала «где это стоит», потом
    «как соотносится».
    """
    from market_search.cabinet import CABINET_PAGE

    assert "Координат нет у ${noGeo} из ${(peers||[]).length} соседей выборки" in CABINET_PAGE
    assert CABINET_PAGE.index("<h2>Где соседи</h2>") < CABINET_PAGE.index("<h2>Карта рынка</h2>")
    # Подложку склеивает движок и отдаёт одной картинкой. Наружу за тайлами
    # браузер не ходит: чужой хост в разметке — это уже второй путь наружу,
    # мимо пересылки на ядро, и на Render он просто не откроется.
    assert "/land/basemap?bbox=" in CABINET_PAGE
    assert "tile.openstreetmap.org" not in CABINET_PAGE
    assert "http://" not in CABINET_PAGE.split("function mapChart")[1].split("\n}")[0]
    # Источник карты назван на самой картинке — уедет вместе с ней в печать.
    # Второй раз, подписью под картой, он не объявляется: карта на экране, и
    # рассказывать про её подложку читателю незачем.
    assert "© OpenStreetMap" in CABINET_PAGE
    assert CABINET_PAGE.count("OpenStreetMap") == 1
    # Отказ подложки виден словами — но только когда он случился. Плашка
    # живёт в разметке и показывается по классу, а не оговоркой в подписи,
    # которую читают все и всегда.
    assert 'onerror="mapLost(this)"' in CABINET_PAGE
    assert ".geomap.lost img{display:none}" in CABINET_PAGE
    assert ".geomap.lost .maplost{display:block}" in CABINET_PAGE
    # Высота держится рамкой, а не картинкой: иначе страница прыгает, пока
    # подложка едет.
    assert "aspect-ratio:680 / 460" in CABINET_PAGE
    # Карта печатается: `#bubble` в печати гасится, а она лежит не в нём.
    assert "#bubble{display:none}" in CABINET_PAGE


def test_a_neighbour_from_the_source_keeps_its_coordinates(tmp_path) -> None:
    """Сосед, добавленный руками, знал, где стоит, а пришедший из источника — нет.

    `peer_row` клал в строку широту и долготу с самого начала, а основной
    отбор их отбрасывал: строки выглядели одинаково и вели себя по-разному.
    Схеме «Где соседи» без координат рисовать нечего.
    """
    from market_search.metrics import BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {1: "Бизнес", 2: "Бизнес", 3: "Бизнес"}
    metrics = {
        1: {"price_per_sqm": 708_109, "observed_at": "2026-08-18", "units_per_month": 4.6},
        2: {"price_per_sqm": 640_000, "observed_at": "2026-08-18", "units_per_month": 5.0},
        3: {"price_per_sqm": 690_000, "observed_at": "2026-08-18", "units_per_month": 3.0},
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—",
         "latitude": 55.7158 + (i - 1) / 3000, "longitude": 37.4330,
         "address": f"Москва, дом {i}"}
        for i in (1, 2, 3)
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    report = service.build_report("55.71580, 37.43300", codes=[BLOCK_PRICE])
    peers = report["peers"]
    assert peers, "соседи не нашлись — проверять нечего"
    for row in peers:
        assert row.get("latitude") is not None, f"{row['name']} без широты"
        assert row.get("longitude") is not None, f"{row['name']} без долготы"
        assert row.get("address"), f"{row['name']} без адреса"
    # Точка объекта тоже уезжает на страницу — схеме нужен центр.
    assert report["subject"]["latitude"] and report["subject"]["longitude"]


def test_the_basemap_route_stitches_tiles_into_one_picture(monkeypatch) -> None:
    """Подложка карты рынка: улицы, склеенные на сервере, а не в браузере.

    Страница расставляет точки в меркаторном bbox и получает растр ровно под
    ним — совмещать нечего, проекция одна. Проверяется вся дорога: выбор
    масштаба, склейка, обрезка под bbox и то, что запрошенный размер приходит
    именно таким; иначе точки легли бы на соседние улицы, и понять это по
    картинке было бы нельзя.
    """
    import io

    from fastapi.testclient import TestClient
    from PIL import Image

    import main_legacy

    asked: list[str] = []

    def fake_tile(zoom: int, x: int, y: int) -> bytes:
        asked.append(f"{zoom}/{x}/{y}")
        buffer = io.BytesIO()
        Image.new("RGB", (256, 256), (10, 20, 30)).save(buffer, format="PNG")
        return buffer.getvalue()

    monkeypatch.setattr(main_legacy, "_osm_tile", fake_tile)
    monkeypatch.setattr(main_legacy, "_BASEMAP_CACHE", {})
    monkeypatch.setattr(main_legacy, "_core_api_url", lambda path: "")

    # Саввинская набережная, примерно пять километров вокруг.
    centre_x, centre_y = 4_178_000.0, 7_509_000.0
    half = 9_000.0
    bbox = f"{centre_x - half},{centre_y - half},{centre_x + half},{centre_y + half}"
    client = TestClient(main_legacy.app)
    answer = client.get("/land/basemap", params={"bbox": bbox, "width": 800})
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "image/png"
    picture = Image.open(io.BytesIO(answer.content))
    assert picture.width == 800
    # Квадратный bbox — квадратная картинка: растяжение увело бы точки.
    assert abs(picture.height - 800) <= 1
    assert asked, "ни одного тайла не запросили"
    # Бюджет соблюдён: чужой сервис не платит сотней запросов за одну карту.
    assert len(asked) <= main_legacy._BASEMAP_TILE_BUDGET
    zooms = {int(key.split("/")[0]) for key in asked}
    assert len(zooms) == 1, "склейка из разных масштабов — это уже не карта"

    # Второй раз тайлы не запрашиваются: карта улиц за секунду не меняется.
    before = len(asked)
    assert client.get("/land/basemap", params={"bbox": bbox, "width": 800}).status_code == 200
    assert len(asked) == before, "кэш подложки не работает"


def test_a_broken_basemap_answers_with_an_error_not_a_blank_map(monkeypatch) -> None:
    """Не пришли тайлы — 502 и причина, а не серый прямоугольник.

    Пустая картинка на месте карты неотличима от карты пустого места: точек
    нет, улиц нет, и читается это как «вокруг ничего». Отказ обязан быть
    отказом — страница на нём оставляет кольца и точки, они считаются не по
    подложке.
    """
    from fastapi.testclient import TestClient

    import main_legacy

    def dead_tile(zoom: int, x: int, y: int) -> bytes:
        raise OSError("tile server unreachable")

    monkeypatch.setattr(main_legacy, "_osm_tile", dead_tile)
    monkeypatch.setattr(main_legacy, "_BASEMAP_CACHE", {})
    monkeypatch.setattr(main_legacy, "_core_api_url", lambda path: "")

    client = TestClient(main_legacy.app)
    answer = client.get("/land/basemap", params={"bbox": "4170000,7500000,4186000,7516000"})
    assert answer.status_code == 502
    assert "недоступна" in answer.json()["detail"]

    # Мусор на входе — 400, а не попытка скачать полмира.
    assert client.get("/land/basemap", params={"bbox": "туда-сюда"}).status_code == 400
    assert client.get(
        "/land/basemap", params={"bbox": "0,0,9000000,9000000"}
    ).status_code == 400


def test_the_printed_report_opens_as_a_document_not_as_a_control_panel(tmp_path) -> None:
    """PDF кабинета был распечаткой экрана — им и открывался.

    Первая карточка на экране это пульт: чем опознан объект, кого добавить в
    выборку, кого показать на графиках. На бумаге органов управления нет, и
    документ, начинающийся с них, читается как то, чем и был, — скриншот.
    В печати её заменяет шапка документа: кто, о чём, на какую дату, и полка
    главных чисел до первого графика.
    """
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.cabinet import CABINET_PAGE

    # Кусок берётся от объявления месяцев до КОНЦА `printHead`, посчитанного
    # скобками. Прежде концом служила соседняя строка `+`.</div></div>`;` — и
    # правка последней строки шапки уронила тест на `substring not found`,
    # ничего не сказав о том, что сломалось (а не сломалось ничего). Функция —
    # контракт: она либо есть, либо её нет, и второе настоящая поломка.
    start = CABINET_PAGE.index("const MONTHS_OF=")
    head = CABINET_PAGE.index("function printHead(", start)
    depth, opened = 0, CABINET_PAGE.index("{", head)
    end = None
    for position in range(opened, len(CABINET_PAGE)):
        if CABINET_PAGE[position] == "{":
            depth += 1
        elif CABINET_PAGE[position] == "}":
            depth -= 1
            if depth == 0:
                end = position + 1
                break
    assert end is not None, "printHead не закрылась"
    source = CABINET_PAGE[start:end]

    harness = """
const num=(v,d=0)=>v===null||v===undefined?'—':Number(v)
  .toLocaleString('ru-RU',{minimumFractionDigits:d,maximumFractionDigits:d});
const esc=s=>String(s===null||s===undefined?'':s);
"""
    driver = """
const d={retrieved_at:'2026-08-18',
 subject:{project_name:'Кутузов Сити',segment:'Бизнес',
   address:'Москва, ЗАО, Можайский, Гродненская, вл. 18',
   metrics:{price_per_sqm:708109,lot_count:56,living_units:220,
            units_per_month:4.6,sales_end_forecast:'02.2031'}},
 comparison:{radius_km:3,found:45,comparable:12,used:10,stale_price:2,no_price:3,
             fresh_since:'2026-06-01',added_by_hand:0},
 blocks:[{code:'price',peers:{count:12,median:528152,vs_median_pct:34.1,
    same_class:{count:6,median:528152,vs_median_pct:34.1}}},
   {code:'pace',peers:{count:11,median:21.5}}]};
const bare={retrieved_at:'2026-08-18',subject:{query:'55.7,37.5',metrics:{}},
  comparison:{radius_km:2,found:3,comparable:0,used:0,stale_price:0,no_price:0},blocks:[]};
console.log(JSON.stringify({full:printHead(d), bare:printHead(bare),
  date:longDate('2026-08-18')}));
"""
    path = tmp_path / "head.js"
    path.write_text(harness + source + driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])
    # Разделитель разрядов у ru-RU — неразрывный пробел; сверять надо число,
    # а не то, каким пробелом браузер его разделил.
    space = {ord("\u00a0"): " ", ord("\u202f"): " "}
    full = result["full"].translate(space)

    # Дата среза — словами: «2026-08-18» в шапке документа выглядит выгрузкой.
    assert result["date"] == "18 августа 2026"
    assert "срез 18 августа 2026" in full
    assert "<h1>Кутузов Сити против рынка</h1>" in full
    assert "45 жилых комплексов в 3 км" in full
    # Полка: значение, подпись и то, откуда значение взялось.
    assert "708 109 ₽/м²" in full and "прайс-лист, не сделка" in full
    assert "+34,1 %" in full and "медиана 6 соседей — 528 152 ₽/м²" in full
    assert "у соседей медиана 21,5" in full
    # Прогноз и порог свежести пишутся словами: «02.2031» и «2026-06-01» —
    # строки выгрузки, и в документе они выглядят неотформатированной ячейкой.
    assert "февраль 2031" in full and "02.2031" not in full
    assert "старше 1 июня 2026" in full and "2026-06-01" not in full
    # Состав выборки остаётся в отчёте: это методика, а не орган управления.
    assert "сопоставимы по классу 12, в выборку взято 10" in full

    # Плитки без числа не рисуются вовсе. Плитка с прочерком читается как
    # ноль, а это не ноль — это «неизвестно», и разница здесь принципиальна.
    assert '<div class="tile">' not in result["bare"]
    assert '<div class="shelf">' not in result["bare"]
    # Но шапка у безымянной точки всё равно есть: отчёт начинается одинаково.
    assert "против рынка" in result["bare"]


def test_the_printed_page_carries_its_own_name_and_hides_the_controls() -> None:
    """Лист, отделившийся от отчёта, обязан сам говорить, чей он.

    И наоборот: поле «добавить проект», список галочек и кнопки на бумаге
    бесполезны — они там были ровно потому, что печатался экран.
    """
    from market_search.cabinet import CABINET_PAGE

    # Колонтитул на каждой странице, и под него отведено поле страницы.
    assert ".printfoot{display:block;position:fixed" in CABINET_PAGE
    assert "@page{margin:14mm 12mm 20mm}" in CABINET_PAGE
    # Полей страницы ровно одно объявление. Их было два, и побеждал последний:
    # нижнее поле оставалось 12 мм, а колонтитул стоял в этом же поле, то есть
    # на тексте. Второе объявление не спорит с первым — оно его отменяет.
    assert CABINET_PAGE.count("@page{") == 1
    assert "Пульс Продаж Новостроек</div>" in CABINET_PAGE
    # Пульт в печати не участвует, шапка документа — участвует.
    assert ".headcard,.addwrap,.handadd,#addstate{display:none !important}" in CABINET_PAGE
    assert ".printhead,.printfoot{display:none}" in CABINET_PAGE
    assert ".printhead{display:block" in CABINET_PAGE
    # Правило прежнее: печать объявляется последней, иначе экранные правила,
    # стоящие ниже, побеждают её.
    assert CABINET_PAGE.index("@media print{") > CABINET_PAGE.index(".printhead,.printfoot{display:none}")
    assert "@media print{" == CABINET_PAGE[
        CABINET_PAGE.rindex("@media print{"):CABINET_PAGE.rindex("@media print{") + 13
    ]


def _chromium_path() -> str:
    """Chromium этой машины — одним ответом на весь набор.

    Своя копия поиска отвечала пустотой, когда `PLAYWRIGHT_BROWSERS_PATH` не
    задана, — то есть ровно на CI, где браузер и лежит в умолчании playwright.
    И держала имя `chrome-linux`, которое у свежих сборок уже `chrome-linux64`.
    """
    from browser import chromium_path

    found = chromium_path()
    return str(found) if found else ""


def test_the_pdf_is_printed_by_the_server_with_page_numbers(tmp_path) -> None:
    """Номер страницы — единственное, чего стилями сделать нельзя.

    `@page` браузеры понимают, а margin-boxes с `counter(page)` — ни Chrome, ни
    Safari; свой колонтитул браузер печатает целиком, вместе с адресом
    страницы и датой. У `page.pdf()` шаблон свой, и номер в нём есть.
    Проверяется настоящей печатью: документ на несколько страниц обязан выйти
    многостраничным PDF, а не заголовком с обещанием.
    """
    import re

    import pytest

    from market_search import report_pdf

    chromium = _chromium_path()
    body = "".join(
        f'<div class="card"><h2>Раздел {i}</h2><p>{"строка отчёта " * 60}</p></div>'
        for i in range(1, 9)
    )
    document = report_pdf.document(body, style="body{font:14px sans-serif}", title="Проба")
    assert "<title>Проба</title>" in document
    # Колонтитул Chromium и наш собственный — это две подписи на одной странице.
    assert ".printfoot{display:none !important}" in document

    template = report_pdf.footer_template("Кутузов Сити · срез 18.08.2026")
    assert 'class="pageNumber"' in template and 'class="totalPages"' in template
    assert "Кутузов Сити · срез 18.08.2026" in template

    try:
        raw = report_pdf.render(document, footer="Проба · срез", executable_path=chromium)
    except report_pdf.PdfUnavailable as exc:
        pytest.skip(f"Chromium недоступен: {exc}")
    assert raw.startswith(b"%PDF-")
    pages = len(re.findall(rb"/Type\s*/Page[^s]", raw))
    assert pages >= 2, f"документ на восемь разделов уместился в {pages} страницу"


def test_the_pdf_carries_its_pictures_inside_it() -> None:
    """Карта в PDF — байтами, а не ссылкой на наш же адрес.

    Chromium, который печатает, не браузер человека: ни сессии, ни адреса
    сервера у него нет, и за `/land/basemap?...` он бы не пошёл. Байты берутся
    у того же кода, который отдал бы их по этому адресу.
    """
    from market_search import report_pdf

    asked: list[str] = []

    def fetch(url: str):
        asked.append(url)
        if url.startswith("/land/basemap"):
            return b"\x89PNG-map", "image/png"
        return None

    html = ('<img src="/land/basemap?bbox=1,2,3,4&amp;width=1360" alt="">'
            '<img src="/assets/platon-quote.webp" alt="">')
    done = report_pdf.inline_assets(html, fetch)
    assert "data:image/png;base64," in done
    assert "/land/basemap" not in done
    # Не отдалось — ссылка остаётся как была. Пустой src нарисовал бы «карту
    # пустого места» там, где карта просто не пришла.
    assert '<img src="/assets/platon-quote.webp"' in done
    assert asked == ["/land/basemap?bbox=1,2,3,4&amp;width=1360", "/assets/platon-quote.webp"]

    assert report_pdf.local_mime("/assets/platon-quote.webp") == "image/webp"
    assert report_pdf.local_mime("/land/basemap?bbox=1,2,3,4") == "application/octet-stream"


def test_the_print_stylesheet_is_taken_from_the_page_not_copied() -> None:
    """Стиль печати и стиль экрана — один и тот же текст.

    Копию негде обновлять, потому что копии нет: разъехались бы они на первой
    же правке и разъехались бы молча.
    """
    from market_search.cabinet import cabinet_page, cabinet_style

    style = cabinet_style()
    assert "@media print{" in style
    assert ".printhead{display:block" in style
    assert style in cabinet_page()


def test_the_pdf_button_falls_back_to_the_browser_dialog() -> None:
    """Сервер не напечатал — остаётся печать браузера.

    Отчёт на бумаге важнее номеров страниц на нём, поэтому отказ печати не
    обязан заканчиваться отсутствием отчёта.
    """
    from market_search.cabinet import CABINET_PAGE

    # Печать объявлена один раз на обе поверхности кабинета — рынок и продажи, —
    # поэтому и проверяется в одном месте: две копии разошлись бы на откате и на
    # тексте отказа. Кнопка отвечает за своё: что печатать и как назвать файл.
    button = CABINET_PAGE[CABINET_PAGE.index("on('#pdf','click'"):]
    button = button[: button.index("\n});") + 4]
    assert "printPdf({" in button
    # Разметка уходит та же, что на экране: считать заново нечего.
    assert "html:marketPrintHtml()" in button

    printer = CABINET_PAGE[CABINET_PAGE.index("async function printPdf("):]
    printer = printer[: printer.index("\n}\n")]
    assert "'/cabinet/report.pdf'" in printer
    assert "window.print()" in printer
    # Печатать нечего — и сервер об этом не просят.
    assert "if(!html||!html.trim()){window.print();return}" in printer


def test_the_asset_hook_is_actually_attached_to_the_engine() -> None:
    """Крючок, объявленный и никем не подцепленный, — это `None` в бою.

    Модуль объявляет `local_asset` и без него печатает PDF без картинок; на
    тестах модуля это незаметно, потому что там движка нет вовсе. Проверяется
    сборка целиком: и что крючок подцеплен, и что маршрут печати существует.
    """
    import main_registry

    assert callable(main_registry.market_search.local_asset)
    paths = {getattr(route, "path", "") for route in main_registry.app.routes}
    assert "/cabinet/report.pdf" in paths
    # Байты карты крючок берёт у движка, а не читает файлы сам.
    assert main_registry.market_search.local_asset("/land/nothing-here") is None


def _kutuzov() -> tuple[dict, list[dict], dict, list[dict]]:
    """Кутузов Сити на числах среза 18.08.2026 — те же, что в приёмочном PDF."""
    subject = {"price_per_sqm": 708_109, "units_per_month": 4.6, "units_per_month_3m": 4.7,
               "lot_count": 56, "living_units": 220, "remaining_units": 165,
               "sales_end_forecast": "02.2031", "segment": "Бизнес"}
    peers = [
        {"name": "ИНДИВО", "segment": "Бизнес", "price_per_sqm": 599_558, "units_per_month": 5.7,
         "lot_count": 57, "distance_km": 1.48,
         "price_series": [{"month": "2026-01", "value": 564_600},
                          {"month": "2026-07", "value": 455_000}]},
        {"name": "Нексус от Аквилон", "segment": "Бизнес", "price_per_sqm": 563_767,
         "units_per_month": 7.8, "lot_count": 164, "distance_km": 2.95,
         "price_series": [{"month": "2026-01", "value": 606_000},
                          {"month": "2026-07", "value": 563_700}]},
        {"name": "СЕТ", "segment": "Бизнес", "price_per_sqm": 540_482, "units_per_month": 37.2,
         "lot_count": 746, "distance_km": 0.73,
         "price_series": [{"month": "2026-01", "value": 538_000},
                          {"month": "2026-07", "value": 538_000}]},
        {"name": "Веер", "segment": "Бизнес", "price_per_sqm": 515_823, "units_per_month": 34.4,
         "lot_count": 1092, "distance_km": 0.95,
         "price_series": [{"month": "2026-01", "value": 535_000},
                          {"month": "2026-07", "value": 513_100}]},
        {"name": "Верейская 41", "segment": "Бизнес", "price_per_sqm": 506_666,
         "units_per_month": 21.5, "lot_count": 115, "distance_km": 0.49,
         "price_series": [{"month": "2026-01", "value": 576_000},
                          {"month": "2026-07", "value": 501_800}]},
        {"name": "Стеллар Сити", "segment": "Бизнес", "price_per_sqm": 388_461,
         "units_per_month": 24.0, "lot_count": 311, "distance_km": 2.90, "price_series": []},
        {"name": "Родина Парк", "segment": "Премиум", "price_per_sqm": 780_032,
         "units_per_month": 13.0, "lot_count": 105, "distance_km": 0.69,
         "price_series": [{"month": "2026-01", "value": 683_000},
                          {"month": "2026-07", "value": 765_000}]},
    ]
    comparison = {"found": 45, "comparable": 12, "used": 10, "stale_price": 17,
                  "no_price": 13, "fresh_since": "2026-06-01"}
    premium = [{"month": "2026-01", "own": 707_500, "median": 556_800, "premium_pct": 27.1},
               {"month": "2026-04", "own": 746_300, "median": 530_000, "premium_pct": 40.8},
               {"month": "2026-07", "own": 715_900, "median": 507_450, "premium_pct": 41.1}]
    return subject, peers, comparison, premium


def test_the_report_answers_the_question_the_sections_do_not() -> None:
    """«И что?» — вопрос, который читатель складывал сам из пяти карточек.

    Вывод — это связка двух чисел, которые порознь ничего не значат: цена и
    коридор класса, темп и медиана темпа, сегодняшний разрыв и то, кем он
    нажит. Проверяется на числах Кутузов Сити со среза 18.08.2026.
    """
    from market_search.narrative import findings

    subject, peers, comparison, premium = _kutuzov()
    out = findings(subject, peers, comparison, segment="Бизнес", premium=premium)
    by_code = {row["code"]: row for row in out}
    assert {"price", "pace", "premium", "volume", "alive", "horizon"} <= set(by_code)

    # Цена: коридор класса и сосед классом выше, объясняющий, куда она попала.
    price = by_code["price"]["text"]
    assert "708 109 ₽/м²" in price and "ИНДИВО" in price
    assert "Родина Парк" in price and "зазор между классами" in price

    # Темп: отставание, его устойчивость и кто продаёт быстрее и почём.
    pace = by_code["pace"]
    assert "4,7 раза" in pace["headline"]
    assert "устойчивый уровень" in pace["text"]
    assert "СЕТ" in pace["text"] and "Веер" in pace["text"]
    assert pace["tone"] == "bad"

    # Разрыв: нажит их падением, а не нашим ростом — и это сказано прямо.
    gap = by_code["premium"]["text"]
    assert "с 27,1 % в январе до 41,1 % в июле" in gap
    assert "Мы не дорожали — подешевели остальные." in gap
    assert "ИНДИВО на 19,4 %" in gap

    # Живая конкуренция: сорок пять проектов — не сорок пять конкурентов.
    assert "1 июня 2026" in by_code["alive"]["text"], "дата в прозе пишется словами"


def test_the_findings_speak_russian(tmp_path) -> None:
    """Согласование ломается тише всего: числа верные, фраза — брак.

    «1 092 лотов», «3,0 года», «у Веер», «медиана — -8,9 %», «Верейская 41
    срезал» — каждое из этого было написано машиной и выглядело как опечатка
    человека. Проверяется механически, потому что глазами это ловится через
    раз, а читатель видит это первым.
    """
    import re

    from market_search.narrative import _plural, findings

    subject, peers, comparison, premium = _kutuzov()
    text = " ".join(row["headline"] + " " + row["text"]
                    for row in findings(subject, peers, comparison,
                                        segment="Бизнес", premium=premium))

    assert "1 092 лота" in text and "1 092 лотов" not in text
    assert "36 месяцев" in text and "3 года" in text
    assert "у Веер " not in text and "у СЕТ " not in text
    # Минус после тире читается как опечатка: направление называется словом.
    assert "— -" not in text and "на -" not in text
    # Род имени проекта неизвестен — глагола при имени быть не должно.
    assert "срезал" not in text.split("Снижались не все одинаково:")[-1]
    # Дат в машинном виде в прозе нет.
    assert not re.search(r"\d{4}-\d{2}-\d{2}", text)

    # Само правило форм — на границах, где оно и ошибается.
    assert [_plural(n, "лот", "лота", "лотов") for n in (1, 2, 5, 11, 21, 112, 1092)] == [
        "лот", "лота", "лотов", "лотов", "лот", "лотов", "лота"]
    # Дробное всегда требует родительного единственного: «4,6 квартиры».
    assert _plural(4.6, "квартира", "квартиры", "квартир") == "квартиры"


def test_a_finding_without_data_is_not_written_at_all() -> None:
    """Пустой абзац «данных нет» читается как проделанная работа, а её не было."""
    from market_search.narrative import findings

    bare = findings({}, [], {}, segment=None, premium=[])
    assert bare == []

    subject, peers, comparison, premium = _kutuzov()
    # Нет истории — нет вывода о том, кем нажит разрыв; остальные остаются.
    without = findings(subject, peers, comparison, segment="Бизнес", premium=[])
    assert "premium" not in {row["code"] for row in without}
    assert "price" in {row["code"] for row in without}


def test_the_findings_reach_both_surfaces() -> None:
    """Отчёт один, поверхностей две — и текст на них один и тот же.

    Кабинет и PDF рисуются из одной разметки, поэтому вывод, доехавший до
    экрана, доезжает и до бумаги. Проверяется место: выводы стоят до графиков,
    а не после них, — после пяти карточек читатель уже связал числа сам.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "<h2>Что из этого следует</h2>" in CABINET_PAGE
    assert "(d.analysis||{}).findings" in CABINET_PAGE
    assert CABINET_PAGE.index("Что из этого следует") < CABINET_PAGE.index("<h2>Где соседи</h2>")
    # На бумаге выводы остаются в двух колонках, но не сеткой: grid Chrome
    # при печати не фрагментирует, колоночная вёрстка — фрагментирует.
    assert ".findings{display:block;column-count:2" in CABINET_PAGE


def test_the_report_ends_with_an_argued_analysis_for_a_live_project() -> None:
    """«Разбор» — те же числа, но связанные между собой.

    Выводы отвечают «и что?» коротко; разбор показывает ход рассуждения: цена
    выше коридора — премия берётся сознательно — платит ли её рынок — отвечает
    темп. Без этой связки читатель получает пять верных чисел и никакого
    основания для решения.
    """
    from market_search.narrative import analysis

    subject, peers, comparison, premium = _kutuzov()
    for row in peers:
        row.setdefault("sold_lot_avg", 50.0)
    cost = {"trade": "Отказ от премии — это минус 1 985,0 млн ₽ на остатке."}
    parts = analysis(subject, peers, comparison, segment="Бизнес",
                     premium=premium, cost=cost)
    by_code = {row["code"]: row for row in parts}
    assert ["position", "pace", "drift", "cost"] == [row["code"] for row in parts]

    position = " ".join(by_code["position"]["paragraphs"])
    assert "коридор от 388 461 до 599 558 ₽/м²" in position
    assert "18,1 % выше верхней границы коридора" in position
    assert "Родина Парк" in position
    # Ход рассуждения назван вслух, иначе разбор — набор абзацев.
    assert "платит ли её рынок" in position and "отвечает темп" in position

    pace = " ".join(by_code["pace"]["paragraphs"])
    # Граница выведена из выборки, а не названа из головы.
    assert "быстрее медианы не продаёт никто дороже 540 482 ₽/м²" in pace
    # И честная оговорка: стадии у проектов разные.
    assert "разных стадиях" in pace

    drift = " ".join(by_code["drift"]["paragraphs"])
    assert "С января по июль" in drift, "падежи после «с» и «по» разные"
    assert "Разрыв создал не наш прайс, а движение рынка вниз." in drift
    assert "дорожали Родина Парк на 12,0 %" in drift


def test_a_site_gets_a_verdict_about_prospects_not_an_empty_page() -> None:
    """У площадки нет ни прайса, ни темпа — и разбор проекта не складывается.

    Но решение принимают именно здесь: что строить и почём. Соседи отвечают на
    оба вопроса, и разбор для площадки строится по ним — с отдельным вопросом,
    которого у действующего проекта нет: чего эти числа не обещают.
    """
    from market_search.narrative import analysis

    _, peers, comparison, _ = _kutuzov()
    for row in peers:
        row.setdefault("sold_lot_avg", 50.0)
    site = {"segment": "бизнес", "price_per_sqm": 528_152, "units_per_month": 21.5}
    hint = {"entry_per_sqm": 455_000, "price_per_sqm": 528_152}
    parts = analysis({}, peers, comparison, segment="Бизнес", site=site, hint=hint)
    by_code = {row["code"]: row for row in parts}
    assert ["product", "price", "speed", "risk"] == [row["code"] for row in parts]

    product = " ".join(by_code["product"]["paragraphs"])
    assert "класс выбран по числу проектов" in product.lower()
    assert "квартирографию" in product

    price = " ".join(by_code["price"]["paragraphs"])
    assert "455 000 ₽/м²" in price
    assert "₽/м²." in price, "коридор без единицы читается как другое число"
    # Две поправки, а не одна, и они про разное. Цена входа — про среднюю
    # против самого дешёвого лота внутри проекта. Стадия — отдельно, и её мы
    # не считаем: медиана собрана по проектам от котлована до сдачи, а
    # стартующий выходит ниже. Умолчать значит выдать уровень рынка за старт.
    assert "средняя и цена входа — разные числа" in price
    # Готовности у соседей нет — поправка не считается, и это сказано вслух.
    assert "Обе цифры — уровень рынка, а не цена старта." in price
    assert "на разных стадиях" in price
    assert "готовность соседей источник не отдаёт" in price
    assert "Приведено к стадии старта" not in price

    speed = " ".join(by_code["speed"]["paragraphs"])
    assert "уходят за" in speed
    assert "срок экспозиции" in speed

    risk = " ".join(by_code["risk"]["paragraphs"])
    # Главная честная оговорка площадки: сегодняшний рынок — не рынок к вводу.
    assert "не показывают, что он возьмёт к вводу" in risk

    # Разбор без данных не пишется вовсе.
    assert analysis({}, [], {}, segment=None) == []


def test_the_analysis_reaches_the_page_and_starts_a_new_printed_sheet() -> None:
    """Разбор читают подряд, а не выхватывают глазами.

    Половина его, подшитая к хвосту графика, читается как подпись к графику,
    поэтому на бумаге он начинается с новой страницы.
    """
    from market_search.cabinet import CABINET_PAGE

    assert "(d.analysis||{}).analysis" in CABINET_PAGE
    assert '<div class="card essay"><h2>Разбор</h2>' in CABINET_PAGE
    assert "решение принимает владелец проекта" in CABINET_PAGE
    assert ".essay{break-before:page;page-break-before:always}" in CABINET_PAGE
    # Разбор рисует одна функция на все поверхности: пока он стоял вставкой
    # внутри `render`, вкладка второго источника могла показать его только
    # второй вёрсткой.
    assert CABINET_PAGE.count("function essayCard(") == 1
    # Разбор идёт последним разделом, после всех графиков и таблиц.
    body = CABINET_PAGE[CABINET_PAGE.index("function render(d)"):]
    assert body.index("html+=essayCard(d);") > body.index("html+=peersCard(peers);")


def test_findings_and_analysis_travel_all_the_way_to_the_markup(tmp_path) -> None:
    """Сквозной путь: расчёт → ответ → разметка страницы.

    Части проверены порознь, а ломается стык: ключ, названный в движке одним
    словом, а на странице другим, даёт пустой раздел и ни одной ошибки. Здесь
    отчёт считается настоящим сервисом, отдаётся как отдаётся браузеру, и
    разметка строится настоящим кодом страницы в node.
    """
    import json
    import shutil
    import subprocess

    from market_search.metrics import BLOCK_PACE, BLOCK_PRICE
    from market_search.service_v6 import MarketDiscoveryService

    service = MarketDiscoveryService(tmp_path)
    segments = {i: "Бизнес" for i in range(1, 7)}
    segments[7] = "Премиум"
    prices = {1: 708_109, 2: 599_558, 3: 563_767, 4: 540_482, 5: 515_823, 6: 388_461,
              7: 780_032}
    paces = {1: 4.6, 2: 5.7, 3: 7.8, 4: 37.2, 5: 34.4, 6: 24.0, 7: 13.0}
    metrics = {
        i: {"price_per_sqm": prices[i], "observed_at": "2026-08-18",
            "units_per_month": paces[i], "units_per_month_3m": paces[i],
            "lot_count": 50 + i * 10, "sold_lot_avg": 50.0}
        for i in prices
    }
    projects = [
        {"complex_id": i, "name": f"Сосед {i}", "developer": "—", "address": f"Москва, {i}",
         "latitude": 55.7158 + (i - 1) / 2000, "longitude": 37.4330}
        for i in prices
    ]
    service.pulse = _fake_pulse(segments, metrics, projects)

    report = service.build_report("55.71580, 37.43300", codes=[BLOCK_PRICE, BLOCK_PACE])
    # Ключ, под которым выводы приезжают на страницу, — часть договора.
    assert report["analysis"]["findings"], "выводы не доехали до ответа"
    assert report["analysis"]["analysis"], "разбор не доехал до ответа"

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.cabinet import CABINET_PAGE

    # Настоящие функции страницы, взятые по своим скобкам. Прежде куски
    # вырезались от одной соседней строки до другой — и вынос этих же вставок
    # в функции уронил тест сообщением `substring not found`, ничего не сказав
    # о том, что сломалось (а не сломалось ничего). Функция — контракт: она
    # либо есть, либо её нет, и второе настоящая поломка.
    def picked(name: str) -> str:
        start = CABINET_PAGE.index(f"function {name}(")
        depth, index = 0, CABINET_PAGE.index("{", start)
        for position in range(index, len(CABINET_PAGE)):
            if CABINET_PAGE[position] == "{":
                depth += 1
            elif CABINET_PAGE[position] == "}":
                depth -= 1
                if depth == 0:
                    return CABINET_PAGE[start:position + 1]
        raise AssertionError(f"функция {name} не закрылась")

    driver = (
        "const esc=s=>String(s===null||s===undefined?'':s);\n"
        + picked("findingsCard") + "\n" + picked("essayCard") + "\n"
        f"const d={json.dumps(report, ensure_ascii=False, default=str)};\n"
        "let html=findingsCard(d)+essayCard(d);\nconsole.log(html);\n"
    )
    path = tmp_path / "surface.js"
    path.write_text(driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    markup = run.stdout

    assert "<h2>Что из этого следует</h2>" in markup
    assert "<h2>Разбор</h2>" in markup
    for row in report["analysis"]["findings"]:
        assert row["headline"] in markup, f"вывод «{row['headline']}» не нарисован"
    for part in report["analysis"]["analysis"]:
        assert part["headline"] in markup, f"раздел разбора «{part['headline']}» не нарисован"
        for paragraph in part["paragraphs"]:
            assert paragraph[:40] in markup
    # PDF печатает эту же разметку, поэтому отдельной проверки бумаги не нужно:
    # что нарисовано на экране, то и уходит в печать.
    assert "708 109" in markup


def test_the_pdf_route_answers_through_the_whole_application(tmp_path, monkeypatch) -> None:
    """Маршрут печати проверялся по частям, а работает он целиком.

    Помощник печатал PDF в тесте, страница слала запрос — а между ними стояли
    вход в кабинет, разбор тела, крючок картинок и поток, в котором Playwright
    запускается. Пробел закрывается тем же путём, каким ходит человек: вход
    ключом, POST разметки, PDF в ответе.
    """
    import glob
    import re

    import pytest
    from fastapi.testclient import TestClient

    chromium = _chromium_path()
    if not chromium and not glob.glob("/root/.cache/ms-playwright/chromium-*"):
        pytest.skip("Chromium недоступен")
    monkeypatch.setenv("CHROMIUM_EXECUTABLE_PATH", chromium)
    monkeypatch.setenv("MARKET_CABINET_KEY", "probe-key")

    import main_registry

    client = TestClient(main_registry.app)
    assert client.post("/cabinet/login", data={"key": "probe-key"},
                       follow_redirects=False).status_code == 303

    body = '<div class="card"><h2>Проба</h2><p>' + "строка " * 90 + "</p></div>"
    answer = client.post("/cabinet/report.pdf",
                         json={"html": body * 6, "title": "Проба", "footer": "Проба · срез"})
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == "application/pdf"
    assert answer.content.startswith(b"%PDF-")
    assert len(re.findall(rb"/Type\s*/Page[^s]", answer.content)) >= 2
    # Имя файла — с человеческим названием, а не «download.pdf».
    assert "filename*=UTF-8''" in answer.headers.get("content-disposition", "")

    # Печатать нечего — это отказ с причиной, а не пустой файл.
    assert client.post("/cabinet/report.pdf", json={"html": "  "}).status_code == 422


def test_a_failed_print_says_so_and_keeps_saying_it() -> None:
    """Молчаливый откат читается как «выкатки не было».

    Сервер не напечатал — браузер печатает сам, и человек получает похожий на
    вид файл без номеров страниц. Если причина гаснет через секунду, отличить
    это от невыкаченной версии нечем. Сообщение остаётся до следующего отчёта
    и называет версию страницы.
    """
    from market_search.cabinet import CABINET_PAGE, cabinet_page

    button = CABINET_PAGE[CABINET_PAGE.index("on('#pdf','click'"):]
    button = button[: button.index("\n});") + 4]
    assert "state:$('#pdfstate')" in button, "докладывать отказ печати некуда"

    printer = CABINET_PAGE[CABINET_PAGE.index("async function printPdf("):]
    printer = printer[: printer.index("\n}\n")]
    assert "state.style.display='block'" in printer
    # Гаснуть само сообщение не должно: скрывается оно только новой печатью.
    assert "setTimeout(()=>state.style.display='none'" not in printer
    assert "document.body.dataset.version" in printer
    assert 'id="pdfstate"' in CABINET_PAGE

    # Версия попадает в разметку подставновкой, а не строкой в скрипте.
    page = cabinet_page()
    assert "__DEVELOPAID_VERSION__" not in page
    import main_legacy

    assert f"document.body.dataset.version='{main_legacy.VERSION}'" in page


def test_the_printed_pages_are_full_not_half_empty() -> None:
    """Половина каждого листа была белой, и это не вкус, а правило вёрстки.

    Карточке запрещали рваться целиком — а карточки высокие: не влезла, уехала
    на новый лист. Неделима не карточка, а то, что внутри: график с подписью,
    вывод, строка таблицы. Отдельно — сетка: Chrome её не фрагментирует, и
    полоса выводов уезжала целиком, оставляя под заголовком пустоту.
    """
    from market_search.cabinet import CABINET_PAGE

    printed = CABINET_PAGE[CABINET_PAGE.rindex("@media print{"):]
    # Карточка остаётся панелью и на бумаге: на экране отчёт читается ими, и
    # ровный текст без структуры вместо этого — потеря, а не аскетизм.
    assert ".card{background:#fff;border:1px solid" in printed
    # Но рвать её целиком по-прежнему не запрещаем: отсюда и бралась пустота.
    assert "break-inside:avoid" not in printed.split(".card{")[1].split("}")[0]
    # Неделимы куски, а не карточка. График — да, таблица — нет: у неё строки.
    assert ".wrap:has(> svg),.geomap,.finding,.tile{break-inside:avoid" in printed
    assert "tr,thead{break-inside:avoid" in printed
    assert "thead{display:table-header-group}" in printed
    # Сетка выводов в печати становится колонками: две колонки остаются, но
    # grid Chrome при печати не фрагментирует, а колоночная вёрстка — да.
    assert ".findings{display:block;column-count:2" in printed
    # Заголовок не остаётся один на дне листа.
    assert "h2,h3{break-after:avoid;page-break-after:avoid}" in printed
    # Имя проекта на бумаге — текст, а не ссылка.
    assert "text-decoration:none !important" in printed


def test_the_map_does_not_stack_labels_on_top_of_each_other(tmp_path) -> None:
    """Шесть подписей в плотном центре слились в кашу, читалась ни одна.

    Имя ставится, только если его строка не задевает уже поставленную, и место
    вокруг самого объекта занято заранее: подпись соседа перечёркивала
    оранжевую точку — то есть ровно то, ради чего карту и смотрят.
    """
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.cabinet import CABINET_PAGE

    start = CABINET_PAGE.index("const COMPASS=")
    end = CABINET_PAGE.index("\n}", CABINET_PAGE.index('return `<div class="geomap">', start)) + 2
    source = CABINET_PAGE[start:end]

    harness = """
const num=(v,d=0)=>v===null||v===undefined?'—':Number(v).toFixed(d);
const esc=s=>String(s===null||s===undefined?'':s);
const CLASS_COLOR={'Бизнес':'#1367AE'};
"""
    # Двенадцать проектов в одной точке с точностью до сотни метров: именно так
    # выглядит центр выборки в плотном районе.
    driver = """
const subject={latitude:55.7305, longitude:37.5628, project_name:'Объект'};
const rows=[{__own:true,name:'Объект'}];
for(let i=0;i<12;i++) rows.push({name:'Очень длинное имя проекта '+i, segment:'Бизнес',
  price_per_sqm:700000, latitude:55.7305+(i%4)*0.0006, longitude:37.5628+Math.floor(i/4)*0.0009});
const html=mapChart(rows, subject);
const labels=[...html.matchAll(/<text class="(?:mine|edge)" x="([\\d.]+)" y="([\\d.]+)"/g)]
  .map(m=>({x:Number(m[1]), y:Number(m[2])}));
console.log(JSON.stringify(labels));
"""
    path = tmp_path / "labels.js"
    path.write_text(harness + source + driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    labels = json.loads(run.stdout.strip().splitlines()[-1])

    # Двенадцать имён в одной точке нарисовать нельзя — и не надо: остальные
    # достаются наведением. Но те, что нарисованы, не должны налезать.
    assert len(labels) < 12, "подписи ставятся все подряд — снова каша"
    for one in labels:
        for other in labels:
            if one is other:
                continue
            assert not (abs(one["x"] - other["x"]) < 40 and abs(one["y"] - other["y"]) < 13), \
                "две подписи налезли друг на друга"



def test_chromium_starts_even_without_the_headless_shell(monkeypatch) -> None:
    """Прод 20.08.2026: «Executable doesn't exist … chromium_headless_shell».

    Playwright при headless запускает не полный Chromium, а отдельную сборку,
    и качается она отдельным пакетом. В образе стоял только полный — и падало
    всё, что заводит браузер: печать PDF откатывалась к диалогу браузера, ТЭП
    ГлавАПУ — к серверным формулам. Две разные на вид поломки с одной
    причиной, и обе выглядели как штатная работа.

    Проверяется отступление: способ, который не сработал, не должен быть
    последним словом, пока в кэше лежит рабочий файл.
    """
    import browser_launch

    calls: list[dict] = []

    class Chromium:
        def launch(self, **options):
            calls.append(options)
            if "executable_path" not in options:
                raise RuntimeError("Executable doesn't exist at chromium_headless_shell-1234")
            return f"браузер из {options['executable_path']}"

    class Fake:
        chromium = Chromium()

    monkeypatch.setattr(browser_launch, "executable_paths",
                        lambda: ["/cache/chromium-1194/chrome-linux/chrome"])
    monkeypatch.delenv("CHROMIUM_EXECUTABLE_PATH", raising=False)

    browser = browser_launch.launch(Fake(), args=["--no-sandbox"])
    assert browser == "браузер из /cache/chromium-1194/chrome-linux/chrome"
    # Сначала как просит playwright, потом полный chromium, потом файл.
    assert "channel" in calls[1] and calls[1]["channel"] == "chromium"
    assert browser_launch.LAST_LAUNCH["how"].startswith("файл")
    assert len(browser_launch.LAST_LAUNCH["tried"]) == 2

    # Не поднялось ничем — это ошибка, а не пустой браузер: притвориться, что
    # он есть, значит отложить ту же поломку на шаг дальше.
    monkeypatch.setattr(browser_launch, "executable_paths", list)
    import pytest

    with pytest.raises(RuntimeError):
        browser_launch.launch(Fake(), args=[])
    assert browser_launch.LAST_LAUNCH["error"]


def test_the_browser_state_is_visible_before_anyone_asks() -> None:
    """«Chromium в образе есть» проверялось глазами при сборке — и было неверно.

    Отсутствие браузера выходит наружу как «ТЭП посчитан формулами» и «PDF
    прежнего вида». Ни то ни другое не называет причину, и оба выглядят как
    штатная работа. В /health она названа до того, как о ней спросят.
    """
    from fastapi.testclient import TestClient

    import main_legacy

    answer = TestClient(main_legacy.app).get("/health").json()
    assert "browsers" in answer
    state = answer["browsers"]
    assert set(state) >= {"browsers", "paths", "last_launch", "last_error", "tried"}
    # Пустой список — честный ответ «в образе браузера нет», а не отсутствие поля.
    assert isinstance(state["browsers"], list)


def test_both_browser_users_go_through_the_same_launch() -> None:
    """Копии запуска не заводим: она разошлась бы ровно в этот раз.

    ГлавАПУ и печать PDF падали от одной причины и сообщали о ней по-разному.
    Отступление по способам живёт в одном месте, и оба идут через него.
    """
    import inspect

    import main_legacy
    from market_search import report_pdf

    engine = inspect.getsource(main_legacy._glavapu_browser_worker)
    assert "browser_launch.launch(" in engine
    assert "playwright.chromium.launch(" not in engine

    printing = inspect.getsource(report_pdf.render)
    assert "browser_launch.launch(" in printing
    assert "playwright.chromium.launch(" not in printing


def test_the_image_installs_the_headless_shell_too() -> None:
    """В образе стояла одна сборка из двух, и это стоило суток тихой поломки.

    Playwright при headless запускает `chromium-headless-shell`, и качается он
    отдельно от полного Chromium. `playwright install chromium` ставит только
    полный. Старые версии второго имени не знают, поэтому при отказе ставим
    как раньше: запуск умеет отступать сам, но начинать надо с целого образа.
    """
    from pathlib import Path

    text = Path("Dockerfile").read_text(encoding="utf-8")
    assert "playwright install --with-deps chromium chromium-headless-shell" in text
    # И запасной путь для старых версий, которые такого имени не знают.
    assert "|| playwright install --with-deps chromium" in text
    # Главное: сборка падает, если браузера не стало. Прежний цикл после трёх
    # неудачных попыток шёл дальше — образ уезжал без браузера, CI оставался
    # зелёным, а наружу это выходило как «ТЭП посчитан формулами». Зелёная
    # сборка, не собравшая того, ради чего затевалась, хуже красной.
    assert "p.chromium.launch(args=['--no-sandbox'])" in text
    assert "браузер поднимается:" in text


def test_the_browser_is_found_wherever_playwright_puts_it() -> None:
    """`chrome-linux64`, а искали `chrome-linux` — перебор кончался, не начавшись.

    Раскладка каталогов у Playwright менялась, и своя копия точного пути
    промахнулась ровно на этом: на проде лежал `chrome-linux64`. Ищем по имени
    файла, а не по пути, — и отдельно показываем, что в кэше лежит на самом
    деле: пусто и «промахнулись шаблоном» выглядят одинаково.
    """
    import os
    import stat

    import browser_launch

    def make(root, *parts):
        path = os.path.join(root, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        return path

    import tempfile

    with tempfile.TemporaryDirectory() as root:
        new = make(root, "chromium-1234", "chrome-linux64", "chrome")
        old = make(root, "chromium-1194", "chrome-linux", "chrome")
        shell = make(root, "chromium_headless_shell-1234",
                     "chrome-headless-shell-linux64", "chrome-headless-shell")
        # Не исполняемый файл браузером не считается.
        make(root, "chromium-1234", "chrome-linux64", "readme")

        saved = browser_launch._CACHE_DIRS
        browser_launch._CACHE_DIRS = (root,)
        try:
            found = browser_launch.executable_paths()
            assert new in found and old in found and shell in found
            assert all(not path.endswith("readme") for path in found)
            # Полный Chromium раньше шелла: он и есть то, чего может не хватать.
            assert found.index(new) < found.index(shell)
            listing = browser_launch.cache_contents()
            assert "chromium-1234" in listing[root]
        finally:
            browser_launch._CACHE_DIRS = saved

    # Каталога нет — так и сказано, а не пустым списком.
    browser_launch._CACHE_DIRS = ("/нет/такого/каталога",)
    try:
        assert browser_launch.cache_contents()["/нет/такого/каталога"] == ["каталога нет"]
    finally:
        browser_launch._CACHE_DIRS = saved


def test_a_site_gets_named_neighbours_on_the_charts(tmp_path) -> None:
    """У площадки нет своей линии — и на графике не остаётся главного героя.

    Полоса рынка есть, а сравнивать её не с чем: правило «полоса вместо
    пятнадцати линий» принималось для случая «моя линия против рынка», а
    здесь этого случая нет. Тогда героями становятся соседи — те самые, по
    которым считается ориентир цены. Отмечаем за человека, но один раз: снятую
    им галочку возвращать нельзя, это уже не помощь, а спор.
    """
    import json
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        import pytest

        pytest.skip("node не установлен")

    from market_search.cabinet import CABINET_PAGE

    start = CABINET_PAGE.index("  if(!autoPicked && !m.price_per_sqm){")
    end = CABINET_PAGE.index("\n  }", start) + 4
    rule = CABINET_PAGE[start:end]

    driver = """
let autoPicked=false; const onChart=new Set();
const peers=[];
for(let i=1;i<=9;i++) peers.push({complex_id:i, name:'Сосед '+i,
  price_series:i<=7?[{month:'2026-01',value:5e5},{month:'2026-07',value:5e5}]:[],
  sales_series:[]});
const out={};
// Площадка: своего прайса нет.
let m={};
%(rule)s
out.site=[...onChart];
// Человек снял одну галочку и отчёт перерисовался — возвращать её нельзя.
onChart.delete('2');
%(rule)s
out.afterUncheck=[...onChart];
// Действующий проект: героя не подменяем, галочки остаются пустыми.
autoPicked=false; onChart.clear(); m={price_per_sqm:708109};
%(rule)s
out.project=[...onChart];
console.log(JSON.stringify(out));
""" % {"rule": rule}
    path = tmp_path / "pick.js"
    path.write_text(driver, encoding="utf-8")
    run = subprocess.run([node, str(path)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout.strip().splitlines()[-1])

    # Пятеро ближайших с историей — не все девять и не безымянная полоса.
    assert result["site"] == ["1", "2", "3", "4", "5"]
    # Сосед без помесячных чисел в отметку не идёт: рисовать по нему нечего.
    assert "8" not in result["site"] and "9" not in result["site"]
    # Снятая галочка не возвращается перерисовкой.
    assert result["afterUncheck"] == ["1", "3", "4", "5"]
    # У действующего проекта герой свой, и соседей за человека не отмечаем.
    assert result["project"] == []

    # И человеку сказано, почему галочки уже стоят.
    assert "своего проекта у площадки нет" in CABINET_PAGE


def test_the_stage_curve_prices_readiness_the_way_the_market_does() -> None:
    """Цена условно готовой квартиры, умноженная на коэффициент готовности.

    Модель владельца, 20.08.2026. Кривая S-образная нарочно: покупатель платит
    не за потраченные месяцы, а за снятый риск, и снимается он неравномерно —
    медленно у котлована, быстро в середине стройки, снова медленно у сдачи.
    Линейная поправка ошибалась бы не формой, а смыслом.
    """
    from market_search.stage import START_FACTOR, at_readiness, factor, to_ready

    # Концы закреплены: старт — доля от готовой, сдача — она сама.
    assert factor(0) == START_FACTOR
    assert factor(1) == 1.0
    # Монотонность: готовее — дороже, без провалов.
    steps = [factor(i / 20) for i in range(21)]
    assert all(b >= a for a, b in zip(steps, steps[1:]))
    # S-образность: прирост в середине больше, чем на концах.
    middle = factor(0.55) - factor(0.45)
    assert middle > factor(0.1) - factor(0.0)
    assert middle > factor(1.0) - factor(0.9)
    # Половина готовности — ровно половина надбавки: кривая симметрична.
    assert abs(factor(0.5) - (START_FACTOR + 1.0) / 2) < 1e-9

    # Приведение туда и обратно возвращает то же число.
    assert abs(at_readiness(to_ready(600_000, 0.4), 0.4) - 600_000) < 1e-6
    # Готовность вне диапазона не ломает счёт: 130 % — это ошибка ввода.
    assert factor(1.7) == 1.0 and factor(-0.3) == START_FACTOR


def test_a_neighbour_at_another_stage_is_adjusted_not_discarded() -> None:
    """Если все соседи на половине цикла — они и есть рынок.

    Отбраковка по стадии оставляет от восьми сопоставимых одного, и это хуже
    восьми приведённых. В оценке поправку вносят, а не выбрасывают сравнимые:
    цена соседа делится на его коэффициент, медиана этих цен умножается на
    коэффициент нашей стадии.
    """
    from market_search.stage import START_FACTOR, adjust, factor

    # Три соседа на разной готовности, но с одной и той же ценой готового метра.
    ready = 700_000
    peers = [
        {"name": "котлован", "price_per_sqm": round(ready * factor(0.1)), "readiness": 0.1},
        {"name": "середина", "price_per_sqm": round(ready * factor(0.5)), "readiness": 0.5},
        {"name": "сдача", "price_per_sqm": round(ready * factor(0.95)), "readiness": 0.95},
    ]
    out = adjust(peers, target_readiness=0.0)
    assert out is not None
    # Приведение снимает разницу стадий: цена готового метра у всех одна.
    assert abs(out["ready_price_per_sqm"] - ready) <= 2
    # Ориентир для старта — она же, умноженная на стартовый коэффициент.
    assert abs(out["price_per_sqm"] - round(ready * START_FACTOR)) <= 2
    # И видно, что сделала поправка: рядом лежит медиана без неё.
    assert out["plain_median"] == round(ready * factor(0.5))
    assert out["price_per_sqm"] < out["plain_median"]
    assert out["peers_used"] == 3

    # Сосед без готовности в поправку не идёт — и сказано, сколько таких.
    mixed = peers + [{"name": "неизвестно", "price_per_sqm": 900_000}]
    both = adjust(mixed, target_readiness=0.0)
    assert both["peers_used"] == 3 and both["peers_without_readiness"] == 1

    # Готовность неизвестна у всех — поправки нет вовсе. «Привели к стадии» на
    # пустом множестве было бы ложью в самом ответственном числе отчёта.
    assert adjust([{"name": "х", "price_per_sqm": 700_000}], target_readiness=0.0) is None
    assert adjust([], target_readiness=0.0) is None


def test_the_report_switches_to_the_stage_correction_the_day_data_arrives() -> None:
    """Поправка лежит подключённой и молчит, пока готовности нет.

    Так и задумано: код, который ждёт данных в ящике стола, к их приходу
    оказывается несовместимым с ними. Здесь наоборот — стоит готовности
    появиться в строке соседа, и абзац сам меняется с «привести нечем» на
    посчитанное, а разница с непоправленной медианой печатается рядом.
    """
    from market_search.narrative import analysis
    from market_search.stage import factor

    ready = 700_000
    peers = [
        {"name": f"Сосед {i}", "segment": "Бизнес", "readiness": done,
         "price_per_sqm": round(ready * factor(done)), "units_per_month": 10,
         "lot_count": 100, "distance_km": 0.5 + i * 0.2, "sold_lot_avg": 50}
        for i, done in enumerate([0.15, 0.35, 0.55, 0.75, 0.9])
    ]
    site = {"segment": "бизнес", "price_per_sqm": 600_000, "units_per_month": 12.0}
    parts = analysis({}, peers, {"found": 40, "no_price": 8, "stale_price": 7,
                                 "fresh_since": "2026-02-01"},
                     segment="Бизнес", site=site, hint={})
    price = " ".join(next(p for p in parts if p["code"] == "price")["paragraphs"])

    assert "Приведено к стадии старта" in price
    # Цена готового метра восстановлена из разных стадий — она у всех одна.
    assert "700 000 ₽/м² за готовый метр" in price
    assert "медиане готовности 55 %" in price
    # Видно и результат, и то, что поправка сделала: 560 000 против 640 465.
    assert "560 000 ₽/м²" in price and "640 465" in price
    # Допущение названо допущением, а не выдано за измерение.
    assert "допущение, а не измерение" in price

    # Без готовности — прежний честный абзац, и ни слова о приведении.
    plain = [{**row, "readiness": None} for row in peers]
    other = analysis({}, plain, {"found": 40, "no_price": 8, "stale_price": 7,
                                 "fresh_since": "2026-02-01"},
                     segment="Бизнес", site=site, hint={})
    text = " ".join(next(p for p in other if p["code"] == "price")["paragraphs"])
    assert "Приведено к стадии старта" not in text
    assert "готовность соседей источник не отдаёт" in text



def test_readiness_comes_from_the_same_curve_that_spreads_the_capex() -> None:
    """Одна кривая на движок и на рынок, а не две об одном процессе.

    Стадия в процентах ниоткуда не приходит — приходят даты. «Сколько
    построено к этому месяцу» между ними должен говорить тот же профиль
    освоения, которым движок разносит СМР: иначе модель считает стройку одной
    кривой, а отчёт пересчитывает цену по другой, и сверить их нечем.
    """
    import build_curve
    import main_legacy
    from market_search.stage import readiness_from_dates

    # Профиль книги: 20 % срока весом 0,6, середина 1,2, хвост 0,8.
    shares = build_curve.monthly_shares(10)
    assert abs(sum(shares) - 1.0) < 1e-9
    assert shares[0] < shares[5] and shares[9] < shares[5]
    assert abs(shares[0] / shares[5] - 0.6 / 1.2) < 1e-9
    assert abs(shares[9] / shares[5] - 0.8 / 1.2) < 1e-9

    # Готовность — накопленная доля: ноль до начала, единица после сдачи.
    assert build_curve.readiness(0, 36) == 0.0
    assert build_curve.readiness(36, 36) == 1.0
    assert build_curve.readiness(40, 36) == 1.0
    steps = [build_curve.readiness(m, 36) for m in range(37)]
    assert all(b >= a for a, b in zip(steps, steps[1:]))

    # Даты — в готовность.
    assert readiness_from_dates("2025-01", "2028-01", "2025-01") == 0.0
    assert readiness_from_dates("2025-01", "2028-01", "2028-06") == 1.0
    assert 0.4 < readiness_from_dates("2025-01", "2028-01", "2026-07") < 0.55
    # Нет даты — `None`, а не ноль: котлован и «мы не знаем» выглядят одинаково
    # числом и значат противоположное.
    assert readiness_from_dates("2025-01", None, "2026-07") is None
    assert readiness_from_dates(None, "2028-01", "2026-07") is None
    # Ввод не позже начала — негодные даты, а не готовый дом.
    assert readiness_from_dates("2028-01", "2025-01", "2026-07") is None

    # И движок берёт профиль оттуда же, а не держит копию.
    from engine_source import engine_source

    source = engine_source()
    assert "build_curve.monthly_shares(months)" in source
    assert "0.6 if (index + 1) / months <= 0.2" not in source, "копия профиля вернулась"


def test_glavapu_health_answers_for_the_app_not_for_one_worker(tmp_path, monkeypatch) -> None:
    """`runs: 0` при работающем браузере: воркеров два, память у них раздельная.

    Расчёт уходил в один процесс, `/glavapu/health` отвечал другой — и нуль
    читался как «калькулятор не работает». Правило проекта прямое: всё, что
    должно пережить переход между запросами, дублируется на диск.
    """
    from fastapi.testclient import TestClient

    import main_legacy

    monkeypatch.setenv("DEVELOPAID_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main_legacy, "_core_api_url", lambda path: "")

    # Первый воркер посчитал.
    monkeypatch.setitem(main_legacy._GLAVAPU_HEADLESS, "runs", 2)
    monkeypatch.setitem(main_legacy._GLAVAPU_HEADLESS, "last_ok", "2026-08-20T15:40:00")
    main_legacy._glavapu_health_save()

    # Второй ничего не считал — и всё равно обязан рассказать про первого.
    monkeypatch.setitem(main_legacy._GLAVAPU_HEADLESS, "runs", 0)
    monkeypatch.setitem(main_legacy._GLAVAPU_HEADLESS, "last_ok", "")
    answer = TestClient(main_legacy.app).get("/glavapu/health").json()
    assert answer["runs"] == 2
    assert answer["last_ok"] == "2026-08-20T15:40:00"
    # И видно, кто ответил: иначе разбираться в расхождении снова нечем.
    assert answer["worker"] > 0

    # Чужой удачный расчёт не отменяется нулём своего: файл только растёт.
    main_legacy._glavapu_health_save()
    assert main_legacy._glavapu_health_load()["runs"] == 2

    # Диагностика не роняет расчёт: некуда писать — молчим, а не падаем.
    monkeypatch.setenv("DEVELOPAID_DATA_DIR", "/proc/нет-такого/каталога")
    main_legacy._glavapu_health_save()


def test_a_project_priced_in_line_but_selling_slowly_is_not_called_in_market() -> None:
    """Цена в коридоре и втрое медленнее соседей — это не «проект в рынке».

    Ветвление общего вывода спрашивало о темпе только там, где цена вышла из
    коридора: пара «прайс как у всех, продаж нет» проваливалась в последнюю
    ветку и печаталась как «темп вровень с соседями» при отставании в восемь
    раз. Найдено на живых числах Кутузов Сити (разрыв −8,6 %, темп 8,2×), но
    ошибка общая — тот же вывод стоит и в отчёте по «Пульсу».
    """
    from market_search.verdict import overall

    said = overall([], {"price": {"gap_pct": -8.6}, "pace": {"ratio": 8.2},
                        "stock": {"months_to_sell": 55.0}})
    assert said["tone"] == "bad"
    assert "вровень" not in said["text"]
    assert "8,2" in said["text"]
    # Соседняя пара не сдвинулась: цена в коридоре и темп вровень — по-прежнему
    # «в рынке», иначе правка одной ветки поехала бы на всех отчётах.
    fine = overall([], {"price": {"gap_pct": -3.0}, "pace": {"ratio": 1.1}})
    assert fine["tone"] == "good" and "в рынке" in fine["headline"]


def test_the_shelf_and_those_cheaper_are_counted_in_the_same_row() -> None:
    """Место в ряду считается внутри того ряда, о котором говорят.

    Дешёвых искали сперва в своём классе, а при неудаче во всей выборке, витрину
    же считали своим классом. У проекта, где в своём классе дешевле нет никого,
    а в выборке трое, выходило «в витрине из 2 проектов наш -1-й по цене —
    дешевле него 3»: отрицательный номер и два несходящихся числа рядом.
    """
    from market_search.verdict import positioning

    peers = [
        {"price_per_sqm": 783431, "segment": "бизнес", "lot_count": 100},
        {"price_per_sqm": 400000, "segment": "комфорт", "lot_count": 900},
        {"price_per_sqm": 500000, "segment": "премиум", "lot_count": 500},
    ]
    said = positioning({"price_per_sqm": 715927, "segment": "бизнес"}, peers, None)
    assert "-1" not in said["text"]
    assert "витрине из 2 проектов наш 2-й по цене — дешевле него 0" in said["text"]
    # Класса своего в выборке нет вовсе — витриной становится вся выборка, и
    # дешёвые считаются по ней же.
    other = positioning({"price_per_sqm": 715927, "segment": "элитный"}, peers, None)
    assert "витрине из 4 проектов наш 2-й по цене — дешевле него 2" in other["text"]
