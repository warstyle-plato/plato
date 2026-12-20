"""Сверка параметров в штатном обходе. Сетевые данные никогда не меняют расчёт."""
from datetime import date, datetime, timedelta
import html
from pathlib import Path
import json
import math
import urllib.request

SNAPSHOT = "https://genplan.mos.ru/calc/api/npa/snapshot"
MSK = "77:07:0008006:3"
MO = "50:20:0070312:8320"
K1 = "constant_price_change"
MATCH, NEW, UNKNOWN = "сошлось", "новое/расхождение", "не проверено"


def inventory():
    keys = "id mode kind act clause unit consumers checks since checked".split()
    path = Path(__file__).parent / "reference_data" / "normative_inputs.psv"
    return [dict(zip(keys, line.split("|"), strict=True))
            for line in path.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]


def snapshot():
    with urllib.request.urlopen(SNAPSHOT, timeout=15) as response:
        data = json.loads(response.read(4_000_000))
    if not isinstance(data, dict):
        raise ValueError("Нет таблиц")
    return data


def grodno(core, at):
    book = core.vri_tep_quick("msk", MSK, rates_at=at, analysis={
        "territory": {"area_ha": .5808, "district": "Можайский",
                      "cadastral_quarter": "77:07:0008006"},
        "coefficients": {"rail": .75, "business_outside_ttc": .7,
                         "rent": .1161, "base_cost_zh_high": 186939.25}})
    return core.parse_glavapu_xlsx(book["file"], book["filename"])["normalized"]


def solmanovo(core):
    district = "Одинцовский городской округ"
    upks = core._mo_district_upks(district)
    payment = core.mo_vri_payment(
        [{"area_sqm": 21787, "cadastral_value_rub": 163898589.99, "permitted_use": "2.6"}],
        apartments_sqm=65361, upks_target=upks["upks_land_residential"],
        upks_average_oks=upks["upks_oks_mkd"],
        upks_quarter_oks=core._mo_quarter_upks_table().get("50:20:0070312", (None,))[0],
        market_price_rub_per_sqm=core._mo_market_price_for(district)[0],
        kd=core._mo_vri_kd_for(district)[0])
    return payment, core.mo_social_program(65361)


def compare(core, data, at):
    rows = []
    def add(key, label, actual, expected, doc, site=MSK, *, detail="", verified=False):
        status = UNKNOWN if expected is None or actual is None else MATCH if actual == expected else NEW
        rows.append(dict(id=key, label=label, actual=actual, expected=expected,
                         document=doc, site=site, status=status, detail=detail,
                         confirmed=verified and status == NEW))

    def cost(key):
        value = (data.get("costIndicators") or {}).get(key)
        meta = (data.get("costIndicatorMeta") or {}).get(key) or {}
        try:
            valid = (isinstance(value, (int, float)) and not isinstance(value, bool)
                     and math.isfinite(value) and 0 < value < 100000
                     and date.fromisoformat(meta["editionDate"]) <= date.fromisoformat(at)
                     and date.fromisoformat(meta["effectiveFrom"]) <= date.fromisoformat(at))
            doc = f'{meta["actNumber"]}, {meta["clause"]} · ред. {meta["editionDate"]} с {meta["effectiveFrom"]}'
            if valid:
                return value, doc, meta
        except (KeyError, ValueError, TypeError):
            pass
        return None, "нет проверяемой редакции", {}

    norm = grodno(core, at)
    price, doc, meta = cost(K1)
    if meta.get("docId") != "dgi-price-coefficient":
        price = None
    reviewed = next((e for e in core.MOSCOW_VRI_PRICE_INDEX
                     if e["effective_from"] == meta.get("effectiveFrom")
                     and e["value"] == price and e["act"] == meta.get("actNumber")
                     and meta.get("clause") == e["clause"] and e.get("reviewed")), None)
    base = 20328 * .1161 * 186939.25 / 1e6
    for right, divisor_key, label in [
        ("ownership", "denominator_own", "ВРИ, собственность"),
        ("lease", "denominator_rent", "ВРИ, аренда")]:
        fee = core.vri_manual_payment([{"type": "mkd", "spp_sqm": 20328,
                                        "base_cost_rub": 186939.25}], .1161,
                                      land_right=right, rates_at=at)
        divisor, basis, _ = cost(divisor_key)
        expected = round(base * price / divisor, 3) if price and divisor else None
        add(divisor_key, label + " · делитель", fee["land_right_divisor"], divisor, basis)
        paths = [("manual", fee["total_mln"])]
        if right == "ownership":
            paths.append(("fallback", norm.get("change_vri_mln")))
        for path, actual in paths:
            implied = round(actual * fee["land_right_divisor"] / base, 6) if actual else None
            detail = f"k1 из суммы ≈ {implied}, источник {price}"
            if reviewed:
                detail += f' · {reviewed["url"]}'
            if expected and actual is not None:
                detail += f", Δ {expected - actual:+.3f} млн ₽"
            add(right + path, label + " " + path + ", млн ₽", actual, expected,
                "ДГИ " + doc, detail=detail, verified=bool(reviewed and divisor == fee["land_right_divisor"]))
            if not reviewed and price and actual is not None:
                rows[-1].update(status=NEW, candidate=dict(price_k1=price, number=meta["actNumber"],
                    effective_from=meta["effectiveFrom"], clause=meta["clause"],
                    status="сверить первичный текст и подготовить отдельный PR"))
    for kind, field, places in [("kindergarten", "doo", 17), ("school", "school", 34),
                                ("clinic", "policlinic", 8)]:
        key = "uupss_" + field + "_place"
        rate, basis, _ = cost(key)
        factor, coeff_doc, _ = cost("coeff_social_compensation")
        if kind == "clinic":
            factor, coeff_doc = 1, ""
        # Изолируем строительную часть, исключая стоимость земли.
        actual = core.glavapu_social_compensation_mln(kind, places, 0, at)
        target = round(factor * round(rate * places / 1000, 3), 3) if rate and factor else None
        add(key, kind + " · строительство, млн ₽", actual, target, basis + " " + coeff_doc,
            detail=f"УУПСС {rate} тыс. ₽ × {places}, коэффициент {factor}")
    social, parking = data.get("socialNorms", {}), data.get("parkingNorms", {})
    for key, source, table, count, basis in [
        ("required_kindergarten_places", "doo_zone1", social, .377, "2151-ПП табл. 1.4.1"),
        ("required_school_places", "school_zone1", social, .377, "2151-ПП табл. 1.4.2"),
        ("parking_guest", "guest_share_of_permanent", parking, 144, "945-ПП п. 6.2.3.2")]:
        rate = table.get(source)
        target = math.ceil(rate * count) if isinstance(rate, (int, float)) and rate > 0 else None
        add(key, key + " · мест", norm.get(key), target, basis, detail=f"{source} = {rate}")
    add("density", "СПП, м²", norm.get("spp_total_sqm"), None, "рекомендация калькулятора, 35 тыс. м²/га")
    for key, label, rate, count in [
            ("parking_permanent", "Постоянные места", parking.get("permanent_flat_base_d"),
             20328 * .94 * .65 / 33 / (parking.get("permanent_residents_per_flat") or 1)
             if parking.get("permanent_residents_per_flat") else None),
            ("parking_attached", "Приобъектные места", 1 / parking["on_site_vpp"]
             if parking.get("on_site_vpp") else None, 1098 * .75 * .7)]:
        add(key, label, norm.get(key), math.ceil(rate * count) if rate and count else None,
            "945-ПП прил. 5, 6", detail="Гродненская, встроенные помещения")
    import mpt_calculator
    quarter = mpt_calculator.quarter_of(date.fromisoformat(at))
    index, index_doc, _ = cost("depr_index_last_month")
    cost_base, base_doc, _ = cost("constant_cost")
    add("kzatr", "Кзатр " + quarter, mpt_calculator.kzatr_for_quarter(quarter),
        round(cost_base * index, 5) if index and cost_base else None,
        index_doc + " " + base_doc, detail=f"База {cost_base}, индекс {index}")
    return rows


def regional(core):
    pay, social = solmanovo(core)
    return [dict(id=key, label=label, actual=value, expected=None, document=basis,
                 site=MO, status=UNKNOWN, confirmed=False, detail=detail)
            for key, label, value, basis, detail in [
        ("mo26", "2.6 → 2.6, млн ₽", pay["payment_used_mln"], "1745-ПП п. 4.8",
         "Применимость требует решения владельца. Логика не менялась."),
        ("mo_kd", "Кд", pay["kd"], "1745-ПП табл. 3", "Одинцовский, нет живой сверки"),
        ("mo_price", "Кср ₽/м²", pay["market_price_rub_per_sqm"], "114-Р", "III–IV кв. 2026"),
        ("mo_upks", "УПКС земли / ОКС / квартала, ₽/м²",
         [pay[k] for k in ("upks_target", "upks_average_oks", "upks_p")], "ГКО", "нет свежей выгрузки"),
        ("mo_social", "ДОО / школа, мест", [social[k]["places"] for k in ("kindergarten", "school")],
         "713/30 п. 5.18", "нет живой сверки"),
        ("mo_park", "постоянные / временные", [social["parking"][k + "_spaces"] for k in ("permanent", "temporary")],
         "713/30 п. 5.12", "нет живой сверки")]]


def identity(entry):
    return "|".join((entry["issuer"], entry["adopted_at"], entry["number"]))


def run(core, previous, now, entries=(), checks=None):
    try:
        data = snapshot()
    except Exception:
        data = {}
    try:
        loaded = date.fromisoformat(data["loadedAt"][:10])
        if not 0 <= (date.fromisoformat(now[:10]) - loaded).days <= 7:
            data = {}
    except (TypeError, KeyError, ValueError):
        data = {}
    report = {"checked_at": now, "source": SNAPSHOT, "loaded_at": data.get("loadedAt"), "rows": []}
    rows = report["rows"]
    checks = checks or {}
    report["unconfirmed_acts"] = [e["id"] for e in entries
        if checks.get(e["id"], {}).get("result") != "ok"]
    report["without_numeric_probe"] = [e["id"] for e in entries
        if not e.get("price_k1") and e.get("impact") in ("money", "tep")]
    for name, probe in [("Москва", lambda: compare(core, data, now[:10])), ("МО", lambda: regional(core))]:
        try:
            rows.extend(probe())
        except Exception as exc:
            rows.append(dict(id=name, label=name, status=UNKNOWN, detail=type(exc).__name__))
    observed = {r["id"]: r for r in rows}
    for item in inventory():
        if not any(key in observed for key in item["checks"].split()):
            rows.append(dict(id=item["id"], status=UNKNOWN, label=item["id"], document=item["act"],
                             detail=f'{item["mode"]}, {item["kind"]} · {item["clause"]} · {item["unit"]}'))
    events = []
    announced = set(previous.get("advance", []))
    for entry in entries:
        if not all(entry.get(k) for k in ("issuer", "number", "adopted_at", "effective_from")):
            continue
        key = identity(entry)
        if entry["effective_from"] > now[:10] and key not in announced:
            events.append(dict(id=key, result="parameter", checked_at=now,
                message=f'Заранее · {key} с {entry["effective_from"]}. До этой даты не применять. '
                        + entry.get("notes", "") + " " + entry.get("source_url", "")))
            announced.add(key)
    report["advance"] = sorted(announced)
    pending = dict(previous.get("pending", {}))
    released = list(previous.get("released", []))
    for row in rows:
        key = row["id"]
        if row["status"] == MATCH and key in pending and row["actual"] == pending[key]["expected"]:
            released.append(pending.pop(key)["label"] + " · " + row["document"])
        elif row["status"] == NEW:
            if row.get("confirmed") and pending.get(key) != row:
                events.append(dict(id="parameter-" + key, result="parameter", checked_at=now,
                    message=f'{row["label"]} · {row["document"]} · {row["site"]}\n'
                            f'{row["actual"]} → {row["expected"]} · {row["detail"]}\n'
                            + ("На проверке " + row["pr"] if row.get("pr") else "Нужен PR")))
            pending[key] = row
    weekly = previous.get("weekly")
    if not weekly or datetime.fromisoformat(now) - datetime.fromisoformat(weekly) >= timedelta(days=7):
        unknown = [x["label"] for x in rows if x["status"] == UNKNOWN]
        def names(items):
            return ", ".join(items[:5]) + (f" и ещё {len(items)-5}" if len(items)>5 else "") or "нет записей"
        events.append(dict(id="parameter-week", result="parameter", checked_at=now,
            message="Параметры за неделю · /normatives\nОжидают проверки или применения: "
                    + names([x["label"] for x in pending.values()])
                    + "\nВыпущены и сошлись: " + names(released)
                    + "\nНе проверены: " + names(unknown)
                    + f'\nИсточников без подтверждения: {len(report["unconfirmed_acts"])}. '
                    + f'Без отдельной сверки числа по акту: {len(report["without_numeric_probe"])}.'))
        weekly, released = now, []
    report.update(weekly=weekly, pending=pending, released=released)
    return report, events


def render(report):
    def line(row):
        return html.escape(f'{row["label"]} · {row["status"]} · {row.get("site", "")} · '
                           f'расчёт {row.get("actual", "—")} / источник {row.get("expected") if row.get("expected") is not None else "—"} '
                           f'{row.get("document", "")} · {row["detail"]}')
    return ('<details><summary>Параметры расчёта · ' + html.escape(report.get("checked_at", UNKNOWN))
            + f'</summary><a href="{SNAPSHOT}">Данные калькулятора Москвы</a> · совпадение чисел не подтверждает юридическую силу'
            + "".join("<p>" + line(row) + "</p>" for row in report.get("rows", [])) + "</details>")


def reconstruction_review(kind, area_before, area_after, *, gzk_spp=None,
                          cadastral_before=None, cadastral_after=None, appendix7_rate=None):
    """Контроль 2886-ПП, без влияния на смету. Срп вводится из проверенной строки прил. 7."""
    from decimal import Decimal
    special = kind in {"hotel", "mkd"} and gzk_spp is not None
    before, after = (Decimal(str(x)) for x in (gzk_spp if special else (area_before, area_after)))
    if before <= 0 or after <= before:
        return {"status": UNKNOWN}
    if after * 100 > before * 120:
        return {"status": "вне 2.1(1)"}
    result = {"status": UNKNOWN, "branch": "Крнж" if special else "Крн",
              "basis": "СПП ГНС по ГЗК" if special else "площадь объекта",
              "rate_source": "273-ПП, приложение 7"}
    if None in (cadastral_before, cadastral_after, appendix7_rate):
        return result
    old, new, rate = (Decimal(str(x)) for x in (cadastral_before, cadastral_after, appendix7_rate))
    if new <= old or old < 0 or not 0 < rate <= 1:
        return result
    g = (new - old) * Decimal("1.00001")
    k = new * rate / g
    return dict(result, scenario_rub=round((new - old) * k, 2))
