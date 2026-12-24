"""Торги по КРТ: связать лот с площадкой каталога.

«У нас не отработана система поиска информации о торгах по КРТ» (владелец,
31.08.2026). Два модуля жили рядом и не разговаривали: торги знали про лоты,
каталог — про площадки, а вопрос «эту площадку уже выставили?» не задавался
нигде, хотя ИнвестМосква ищется в том числе по словам «комплексное развитие
территории» — то есть лоты КРТ в выдаче есть с самого начала.

Что ещё удалось измерить (31.08.2026, живые ответы mos.ru): город объявляет
такие торги распоряжением ДГП — «О проведении торгов в форме аукциона на право
заключения договора о комплексном развитии территории», их 53 штуки. Но АДРЕСА
в них нет: ни в заголовке, ни в карточке документа, а сам PDF — скан, из
которого извлекается только регистрационный штамп. Поэтому распоряжение
показывается фактом со ссылкой и датой, а к площадке не привязывается: привязка
по номеру распоряжения была бы выдумкой.

Привязывается лот — у него есть адрес и кадастровые номера. Правило совпадения
берётся то же, что у решений: улица держится за своим владением, иначе ложная
привязка объявит площадку проданной.
"""

from __future__ import annotations

import math
import re
from urllib.parse import urlsplit
from typing import Any, Iterable

from auction_search import krt_pipeline
from auction_search.parsing import deadline_iso, deadline_label
from market_search.krt_decisions import same_place

_CADASTRAL = re.compile(r"\b\d{2}:\d{2}:\d{5,8}:\d+\b")
# Площадь в заголовке лота: «площадью 14,62 га», «площадью 16,9 га».
_HECTARES = re.compile(r"(?iu)площад\w*\s+(\d{1,4}(?:[.,]\d{1,3})?)\s*га\b")
# Слова, по которым лот вообще считается КРТ-лотом. Без них в связку попадёт
# любой участок на той же улице: город продаёт их сотнями, и «право на КРТ» от
# «продажи участка» отличается только этими словами.
_KRT_WORDS = ("комплексн", "крт")


def looks_like_krt(lot: dict[str, Any]) -> bool:
    """Лот про КРТ — по словам самого лота, а не по нашему предположению."""
    text = " ".join(_public_text(lot.get(key)) for key in
                    ("title", "procedure_type", "permitted_use", "lot_kind")).lower()
    return any(word in text for word in _KRT_WORDS)


def _where(lot: dict[str, Any]) -> str:
    return " ".join(_public_text(lot.get(key)) for key in ("address", "title")).strip()


def lot_hectares(lot: dict[str, Any]) -> float | None:
    """Площадь территории лота в гектарах: из поля, иначе из заголовка.

    Город пишет её прямо в имени процедуры, и это второй якорь тождества —
    жёстче адреса там, где адреса у площадки по сути нет («МКАД 41 км»,
    «производственная зона № 54 „Прожектор“»). Именно на таких трёх лотах из
    шести привязка и отказывала (03.09.2026).
    """
    metres = lot.get("land_area_sqm")
    try:
        value = float(metres)
    except (TypeError, ValueError):
        value = 0.0
    if value > 0:
        return round(value / 10_000.0, 2)
    found = _HECTARES.search(" ".join(_public_text(lot.get(key))
                                      for key in ("title", "address")))
    if not found:
        return None
    try:
        return round(float(found.group(1).replace(",", ".")), 2)
    except ValueError:
        return None


def _site_hectares(site: dict[str, Any]) -> float | None:
    try:
        value = float(site.get("area_ha"))
    except (TypeError, ValueError):
        return None
    return round(value, 2) if value > 0 else None


def match(lots: Iterable[dict[str, Any]], sites: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Разложить лоты по площадкам. Не сопоставленный лот не пропадает."""
    site_rows = [
        {"slug": str(site.get("slug") or ""), "name": str(site.get("name") or ""),
         "okrug": str(site.get("okrug") or ""),
         "cadastres": {number for number in
                       _CADASTRAL.findall(" ".join(str(site.get(key) or "")
                                                   for key in ("name", "cadastral_numbers")))},
         "hectares": _site_hectares(site)}
        for site in sites or []
    ]
    # Площадь годится в якорь только там, где она в каталоге ЕДИНСТВЕННАЯ: на
    # 280 площадок приходится 250 разных значений, и совпавшая дважды не
    # опознаёт ничего. Считается один раз на весь разбор.
    counts: dict[float, int] = {}
    for site in site_rows:
        if site["hectares"] is not None:
            counts[site["hectares"]] = counts.get(site["hectares"], 0) + 1
    unique_area = {value: site for value, count in counts.items() if count == 1
                   for site in site_rows if site["hectares"] == value}
    by_site: dict[str, list[dict[str, Any]]] = {}
    orphans: list[dict[str, Any]] = []
    checked = 0
    matched_by_area = 0
    for lot in lots or []:
        if not looks_like_krt(lot):
            continue
        checked += 1
        where = _where(lot)
        cadastres = set(lot.get("cadastral_numbers") or [])
        hit = None
        for site in site_rows:
            # Кадастровый номер — жёсткое тождество, и он сильнее адреса.
            if cadastres and site["cadastres"] & cadastres:
                hit = site
                break
            if lot.get("okrug") and site["okrug"] and lot["okrug"] != site["okrug"]:
                continue
            if where and site["name"] and same_place(where, site["name"]):
                hit = site
                break
        if hit is None:
            # Адрес не опознал — пробуем площадь. Она слабее кадастра и адреса
            # и потому идёт последней, но сильнее молчания: «площадка не
            # опознана» читается как её отсутствие в каталоге, а все три
            # неопознанные 03.09.2026 в каталоге были.
            hectares = lot_hectares(lot)
            by_area = unique_area.get(hectares) if hectares is not None else None
            if by_area is not None and (
                    not lot.get("okrug") or not by_area["okrug"]
                    or lot["okrug"] == by_area["okrug"]):
                hit = by_area
                matched_by_area += 1
        # Browser submissions are untrusted metadata: never turn a value of
        # the wrong type into printable text before the public projection.
        source = lot.get("source")
        source = source if isinstance(source, dict) else {}
        provenance = lot.get("provenance")
        provenance = provenance if isinstance(provenance, dict) else {}
        date_source = provenance.get("auction_date")
        date_source = date_source if isinstance(date_source, dict) else {}
        deadline = _public_text(lot.get("application_deadline"), 300) or None
        # Keep the source amount and its basis distinct; a starting price is
        # useful evidence but not a verified current entry price.
        price, price_basis = lot_price(lot)
        summary = {
            "title": _public_text(lot.get("title")),
            "url": _public_url(source.get("lot_url")) or _public_url(lot.get("url")),
            "address": _public_text(lot.get("address")),
            "price_rub": price,
            "price_basis": price_basis,
            "last_verified_at": public_tender_timestamp(lot.get("last_verified_at")),
            "deadline": deadline,
            # Момент считает сервер: строку площадки браузер разбирает
            # американским порядком дня и месяца (см. `deadline_moment`),
            # и живой лот от этого выглядит просроченным.
            "deadline_iso": deadline_iso(deadline),
            "auction_date": _public_text(lot.get("auction_date"), 300) or None,
            # Откуда дата торгов: поле или подпись у источника. Без этого дата
            # из «Этапов» Росэлторга и дата из ключа API ГПБ неразличимы.
            "auction_date_origin": _public_text(date_source.get("source_section"), 300),
            "source": (_public_text(source.get("catalogue"), 300)
                       or _public_text(source.get("source_name"), 300)
                       or _public_text(source.get("name"), 300)),
            "source_platform": _public_text(source.get("platform"), 100),
            "external_lot_id": _public_text(source.get("external_lot_id"), 240),
            "lot_kind": _public_text(lot.get("lot_kind"), 80),
            "status": _public_text(lot.get("status"), 300),
            # Чей это склад скачанного и разобранного. Ключ объявлен один раз —
            # в пайплайне (`store_key`), — и хранится рядом со связкой: без
            # него свод территории площадки не знает, в каком складе лежат её
            # выписки, и «выписок нет» читалось бы как ответ документов.
            "store_key": krt_pipeline.store_key({
                "source": {"external_lot_id": _public_text(source.get("external_lot_id"), 240)},
                "canonical_key": _public_text(lot.get("canonical_key"), 500),
            }),
        }
        summary.update(auction_date_fields(summary))
        if hit:
            by_site.setdefault(hit["slug"], []).append(summary)
        else:
            # Лот про КРТ, площадку которого мы не опознали, — это находка, а
            # не мусор: возможно, каталог её ещё не показывает.
            orphans.append(summary)
    return {"by_site": by_site, "unmatched": orphans, "krt_lots": checked,
            "matched_by_area": matched_by_area}

def auction_date_fields(lot: dict[str, Any]) -> dict[str, str]:
    """Дата торгов лота — или названная причина, почему её нет.

    Большинство площадок дату торгов в том, что мы читаем, не отдают (у
    torgi.gov в карточке только окно заявок `biddStartTime`/`biddEndTime`).
    Пустое поле не «торгов не будет» и не «дата неизвестна площадке»: это
    «источник нам её не дал», и так и говорится — с именем источника.
    """
    raw = lot.get("auction_date")
    if raw:
        return {"auction_date_label": deadline_label(raw), "auction_date_note": ""}
    source = str(lot.get("source") or "").strip()
    note = "дата торгов не получена от источника" + (f" ({source})" if source else "")
    return {"auction_date_label": "", "auction_date_note": note}


def with_moment(lots: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Момент срока у запомненной связки: производную считаем при ЧТЕНИИ.

    Связка живёт на диске (`tender_lots.json`) и пережила выпуски, в которых
    момента ещё не было: у таких записей `deadline_iso` нет вовсе, а «момента
    не поняли» на экране означает «лот живой» — то есть у прошедшего срока
    снова обещались бы идущие торги. Хранимая производная расходится с
    правилом молча, поэтому она не хранится, а считается на чтении; заново
    обходить площадки для этого не надо.
    """
    out: list[dict[str, Any]] = []
    for lot in lots or []:
        if not isinstance(lot, dict):
            continue
        # Подпись даты торгов — тоже производная: связка прежних выпусков её
        # не несёт, и считается она здесь же, на чтении.
        fresh = {**lot, **auction_date_fields(lot)}
        if not fresh.get("deadline_iso"):
            fresh["deadline_iso"] = deadline_iso(lot.get("deadline"))
        out.append(fresh)
    return out


def public_tender_timestamp(value: Any) -> float | int | None:
    """Only finite positive numeric stamps cross the public API boundary."""
    return value if type(value) in (int, float) and 0 < value <= 253402300799 and math.isfinite(value) else None


def _public_price(value: Any) -> float | int | None:
    """Only finite bounded numeric ruble amounts, never bool or coerced text."""
    return value if type(value) in (int, float) and 0 <= value <= 10**16 and math.isfinite(value) else None


_PRICE_BASIS = {"current_price_rub", "start_price_rub", "unspecified"}
_START_ONLY_PLATFORMS = {"roseltorg", "nistp", "etp_gpb", "etp_rf", "sberbank_ast"}


def lot_price(lot: dict[str, Any]) -> tuple[float | int | None, str]:
    """Typed amount and source role for both the catalogue and KRT linkage.

    Several legacy adapters populated both numeric fields from one starting
    price. GIS Торги's priceMin is expressly ambiguous. Neither is evidence
    of a verified current price. An explicitly malformed current value is
    not repaired from a different field.
    """
    raw_current = lot.get("current_price_rub")
    current = _public_price(raw_current)
    start = _public_price(lot.get("start_price_rub"))
    source = lot.get("source")
    platform = source.get("platform") if isinstance(source, dict) else None
    provenance = lot.get("provenance")
    current_proof = isinstance(provenance, dict) and isinstance(provenance.get("current_price_rub"), dict)
    if current is None and raw_current is not None:
        return None, "unspecified"
    if current is not None and current > 0:
        if platform == "torgi_gov" and not current_proof:
            return current, "unspecified"
        if (isinstance(platform, str) and platform in _START_ONLY_PLATFORMS
                and start == current and not current_proof):
            return start, "start_price_rub"
        return current, "current_price_rub"
    if start is not None:
        return start, "start_price_rub"
    return current, "unspecified"


def _public_text(value: Any, limit: int = 1500) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _public_url(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 2000 or any(ord(c) < 32 for c in value):
        return ""
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"https", "http"} and parsed.hostname and parsed.username is None and parsed.password is None:
            return value
    except ValueError:
        pass
    return ""


def public_tender_lots(lots: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Public projection of saved links: never serialize arbitrary archive keys.

    This is also used for the authenticated catalogue response: saved legacy
    rows can have internal fields or malformed nested values. No repr/string
    conversion of dictionaries, and labels/ISO are computed from safe fields.
    """
    out: list[dict[str, Any]] = []
    for raw in lots or []:
        if not isinstance(raw, dict):
            continue
        source = raw.get("source")
        source_map = source if isinstance(source, dict) else {}
        verified = public_tender_timestamp(raw.get("last_verified_at"))
        state = raw.get("verification_state")
        if not isinstance(state, str) or state not in {"verified", "stale", "unverified"} or not verified:
            state = "unverified"
        price = _public_price(raw.get("price_rub"))
        basis = raw.get("price_basis")
        if not isinstance(basis, str) or basis not in _PRICE_BASIS or price is None:
            basis = "unspecified"
        deadline = _public_text(raw.get("deadline"), 300) or None
        auction_date = _public_text(raw.get("auction_date"), 300) or None
        lot = {
            "title": _public_text(raw.get("title")),
            "url": _public_url(raw.get("url")) or _public_url(source_map.get("lot_url")),
            "address": _public_text(raw.get("address")),
            "source": (_public_text(source, 300) or _public_text(source_map.get("source_name"), 300)
                       or _public_text(source_map.get("catalogue"), 300) or _public_text(source_map.get("platform"), 100)),
            "source_platform": _public_text(raw.get("source_platform"), 100) or _public_text(source_map.get("platform"), 100),
            "external_lot_id": _public_text(raw.get("external_lot_id"), 240) or _public_text(source_map.get("external_lot_id"), 240),
            "lot_kind": _public_text(raw.get("lot_kind"), 80),
            "status": _public_text(raw.get("status"), 300),
            "price_rub": price,
            "price_basis": basis,
            "deadline": deadline,
            "deadline_iso": deadline_iso(deadline),
            "auction_date": auction_date,
            "auction_date_origin": _public_text(raw.get("auction_date_origin"), 300),
            "verification_state": state,
            "last_verified_at": verified,
            "last_checked_at": public_tender_timestamp(raw.get("last_checked_at")),
        }
        lot.update(auction_date_fields(lot))
        out.append(lot)
    return out


def asking_price_mln(lots: Iterable[dict[str, Any]]) -> float | None:
    """Подтверждённая текущая цена входа по этой площадке, в млн ₽.

    Лотов у площадки бывает несколько, и берётся НАИМЕНЬШАЯ названная цена:
    это самый мягкий вход, и модель по ней отвечает «даже так не проходит», а
    не «не проходит по самому дорогому лоту». Неназванная цена — не ноль: лот
    без неё в счёт не идёт вовсе, иначе бесплатный вход выглядел бы посчитанным.
    """
    # The protected model uses the same validated DTO as the public card.
    # Never trust raw legacy fields or a caller-provided parsed deadline.
    from auction_search.parsing import deadline_is_current
    prices: list[float] = []
    for lot in public_tender_lots(lots):
        if lot["verification_state"] != "verified" or not lot["last_verified_at"]:
            continue
        if lot["price_basis"] != "current_price_rub" or not deadline_is_current(lot["deadline"]):
            continue
        value = lot["price_rub"]
        if value is not None and value > 0:
            prices.append(value / 1_000_000.0)
    return min(prices) if prices else None


def saved_current_price(known: Any, slug: str) -> float | None:
    record = known.get(slug) if isinstance(known, dict) else None
    lots = record.get("lots") if isinstance(record, dict) else None
    return asking_price_mln(lots) if isinstance(lots, list) else None


def current_priced_view(value: dict[str, Any], confirmed_price_mln: float | None) -> dict[str, Any]:
    """Suppress an obsolete price-specific scenario, without rewriting the saved model."""
    priced = value.get("at_asking_price")
    if not isinstance(priced, dict):
        return value
    expected = _public_price(priced.get("exact_price_mln"))
    if (confirmed_price_mln is not None and expected is not None
            and abs(expected - confirmed_price_mln) < 0.000001):
        return value
    return {**value, "at_asking_price": None}


# Правило «идут торги» для страниц — одно на каталог и карточку КРТ. Живой лот —
# тот, у которого срок подачи ЕЩЁ НЕ ПРОШЁЛ. Лот без срока живым не считается:
# «лот существует» — не «идут торги». Срок, который сервер не разобрал, — не
# «срок прошёл»: такой лот остаётся живым (момент считает `with_moment`).
# Карточка держала свою копию, проверявшую поле `moment`, которого сервер не
# отдаёт, — и лот, чей срок кончился 1 сентября, показывала «Идёт аукцион».
LIVE_LOT_PLACEHOLDER = "/*__DEVELOPAID_LIVE_LOT__*/"
LIVE_LOT_SCRIPT = """function liveTenderLot(lots,now){
 const at0=Number.isFinite(now)?now:Date.now();
 return (lots||[]).find(v=>{
  if(!v||!v.deadline||v.verification_state!=='verified'||!v.last_verified_at)return false;
  const at=Date.parse(v.deadline_iso||'');
  return Number.isFinite(at)&&at>=at0;
 })||null;
}"""
