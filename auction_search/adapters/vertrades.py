"""Explicitly linked public offers. No matching by address, price or seller."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from lxml import etree, html

from auction_search import deadline as clock, reading
from auction_search.models import AuctionLot, AuctionPricePeriod, Provenance, SourceKind

MOSCOW = ZoneInfo("Europe/Moscow")
UTC = timezone.utc
MAX_AGE = timedelta(minutes=5)
URL = "https://bankrot.vertrades.ru/showTrades?id=700876722"
MESSAGE = "5ea9be17-d759-407d-9802-1644c8b27f76"
PACKAGE = "Единый пакет недвижимости, движимого имущества и прав аренды земли, включая совместную аренду"
logger = logging.getLogger(__name__)


def _text(node):
    return " ".join(node.text_content().split())


def _moment(text):
    return datetime.strptime(text, "%d.%m.%Y %H:%M").replace(tzinfo=MOSCOW).astimezone(UTC)


def _money(text):
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?: \d{3})+),\d\d", text):
        raise ValueError("Некорректная цена периода")
    value = Decimal(text.replace(" ", "").replace(",", "."))
    if not 0 < value <= 10**16:
        raise ValueError("Цена вне допустимых границ")
    return value


def periods(page: str, start_price: float, observed: datetime) -> list[AuctionPricePeriod]:
    doc = html.fromstring(page)
    headings = doc.xpath("//h1")
    if len(headings) != 1 or not _text(headings[0]).endswith("(3031-ОТПП)"):
        raise ValueError("Другие торги")
    labels = [_text(x) for x in doc.xpath("//th") if "Сведения по лоту" in _text(x)]
    if labels != ["Сведения по лоту №1"] or len(doc.xpath('//a[@name="lot1"]')) != 1:
        raise ValueError("Неоднозначный номер лота")
    fields = {}
    for row in doc.xpath("//tr"):
        cells = row.xpath("./td")
        if len(cells) == 2:
            fields.setdefault(_text(cells[0]), []).append(_text(cells[1]))

    def field(name):
        values = fields.get(name, [])
        if len(values) != 1:
            raise ValueError("Поле отсутствует или неоднозначно: " + name)
        return values[0]

    if (field("Идентификационный номер торгов на ЕФРСБ *") != "25074336"
            or "публичного предложения" not in field("Тип торгов").lower()
            or any(field(key).lower().replace("ё", "е") != "прием заявок"
                   for key in ("Статус", "Статус торгов по лоту"))):
        raise ValueError("Открытый приём по указанному лоту не подтверждён")
    initial = field("Начальная цена продажи имущества, руб.").removesuffix(" НДС не облагается")
    if _money(initial) != start_price:
        raise ValueError("Начальная цена не совпала с ЕФРСБ")
    deposit = re.fullmatch(r"(\d{1,2}(?:,\d+)?)% от цены продажи имущества, установленной "
                           r"для соответствующего периода проведения торгов\.?", field("Размер задатка"))
    if not deposit:
        raise ValueError("Размер задатка не подтверждён")
    rate = Decimal(deposit[1].replace(",", ".")) / 100
    if rate <= 0:
        raise ValueError("Нулевой задаток")
    tables = doc.xpath('//table[contains(concat(" ", normalize-space(@class), " "), " price-table ")]')
    if len(tables) != 1:
        raise ValueError("Нет однозначного графика")
    result = []
    for i, row in enumerate(tables[0].xpath("./tbody/tr"), 1):
        number, begin, end, price = [_text(c) for c in row.xpath("./td")]
        left, right, amount = _moment(begin), _moment(end), _money(price)
        if (number != str(i) or left >= right or (not result and amount != start_price)
                or (result and left.isoformat() != result[-1].ends_at)):
            raise ValueError("Нарушена последовательность периодов")
        proof = Provenance(source_url=URL, source_section=f"Лот 1, период {i}",
                           fetched_at=observed.isoformat(), raw_value=_text(row))
        result.append(AuctionPricePeriod(
            starts_at=left.isoformat(), ends_at=right.isoformat(), application_deadline=right.isoformat(),
            price_rub=float(amount), deposit_rub=float((amount * rate).quantize(Decimal("0.01"))),
            provenance=proof))
    closing = _moment(field("Дата окончания приёма заявок по лоту"))
    if not result or closing <= observed or closing.isoformat() != result[-1].ends_at:
        raise ValueError("Срок приёма заявок не подтверждён")
    return result


def _fetch(timeout):
    request = Request(URL, headers={"Cache-Control": "no-cache", "User-Agent": "DevelopAid-AuctionCollector/0.1"})
    with urlopen(request, timeout=timeout, context=reading.trust()) as response:
        if response.status != 200 or response.geturl() != URL or not response.headers.get("Date"):
            raise ValueError("Нет подтверждённого ответа ЭТП")
        observed = parsedate_to_datetime(response.headers["Date"])
        if int(response.headers.get("Age", "0")) > MAX_AGE.total_seconds():
            raise ValueError("Устаревший ответ ЭТП")
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("Слишком большой ответ ЭТП")
        return data.decode("utf-8"), observed


def enrich(lot: AuctionLot, *, deadline=None, now=None) -> AuctionLot:
    raw = lot.raw
    if (lot.source.platform != SourceKind.EFRSB or raw.get("efrsb_message_guid") != MESSAGE
            or str(raw.get("efrsb_message_number")) != "25074336"
            or not raw.get("efrsb_single_numbered_lot") or raw.get("efrsb_lot_number") != "1"
            or lot.source.external_lot_id not in {"25074336#1", "3031-ОТПП-1#1"}):
        return lot
    lot.package_note = PACKAGE
    lot.current_price_rub = lot.deposit_rub = lot.offer_period = None
    lot.price_schedule = []
    for key in ("current_price_rub", "deposit_rub"):
        lot.provenance.pop(key, None)
    observation = raw.get("discovery_observation")
    if (observation is not None and (not isinstance(observation, dict)
                                     or observation.get("verification_state") != "verified")) or clock.expired(deadline):
        return lot
    try:
        page, observed = _fetch(clock.timeout(deadline, 6))
        instant = now or datetime.now(UTC)
        if not timedelta(0) <= instant - observed <= MAX_AGE:
            return lot
        schedule = periods(page, lot.start_price_rub, observed)
        for i, period in enumerate(schedule):
            if not (datetime.fromisoformat(period.starts_at) <= observed <= instant
                    < datetime.fromisoformat(period.ends_at)):
                continue
            lot.price_schedule = schedule
            lot.offer_period = i + 1
            lot.current_price_rub, lot.deposit_rub = period.price_rub, period.deposit_rub
            lot.provenance["current_price_rub"] = period.provenance
            lot.provenance["deposit_rub"] = period.provenance
            break
    except (HTTPException, OSError, ValueError, TypeError, OverflowError, etree.Error, ArithmeticError) as exc:
        logger.info("Вердиктъ: цена периода не подтверждена (%s)", type(exc).__name__)
    return lot
