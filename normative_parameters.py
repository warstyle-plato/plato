"""Сверка параметров в штатном обходе. Сетевые данные никогда не меняют расчёт."""
from datetime import date, datetime, timedelta
import html
from pathlib import Path
import json
import math
import re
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
    try:
        request = urllib.request.Request("https://genplan.mos.ru/calc/api/analysis",
            data=json.dumps({"mode":"zu", "cad_numbers":[MSK]}).encode(),
            headers={"Content-Type":"application/json"})
        with urllib.request.urlopen(request, timeout=15) as response:
            analysis = json.loads(response.read(4_000_000))
        if analysis["cadQuarter"]["quarter"] == MSK.rsplit(":", 1)[0] and analysis["cadZU"]["square"] == .5808:
            data["control_quarter"] = analysis["cadQuarter"]
            data["control_transport"] = {
                "district": analysis["district"]["properties"]["name"],
                "inside": analysis["insideTTC"],
                "rail": analysis["rail_transport_availability"]["coeff_rail"],
                "business": analysis["transport_coeff_business_activity"]["coeff_ba_outside_ttc"],
            }
    except (OSError, KeyError, ValueError, TypeError):
        pass  # Сбой геоданных не отменяет полученный снимок ставок.
    return data


def grodno(core, at, *, replay=False):
    book = core.vri_tep_quick("msk", MSK, rates_at=at, replay=replay, analysis={
        "territory": {"area_ha": .5808, "district": "Можайский",
                      "cadastral_quarter": "77:07:0008006"},
        "coefficients": {"rail": .75, "business_outside_ttc": .7,
                         "rent": .1161, "base_cost_zh_high": 186939.25}})
    return core.parse_glavapu_xlsx(book["file"], book["filename"])["normalized"]


def solmanovo(core, at="2026-12-20"):
    district = "Одинцовский городской округ"
    upks = core._mo_district_upks(district)
    payment = core.mo_vri_payment(
        [{"area_sqm": 21787, "cadastral_value_rub": 163898589.99, "permitted_use": "2.6"}],
        apartments_sqm=65361, upks_target=upks["upks_land_residential"],
        upks_average_oks=upks["upks_oks_mkd"],
        upks_quarter_oks=core._mo_quarter_upks_table().get("50:20:0070312", (None,))[0],
        market_price_rub_per_sqm=core._mo_market_price_for(district, snapshot=core._mo_dated_prices(date.fromisoformat(at)))[0],
        kd=core._mo_vri_kd_for(district)[0])
    return payment, core.mo_social_program(65361)


DGI = "moscow-dgi-441-vri-index"
PARK = "moscow-945-pp"


def extract(key, text, entry=None):
    """Числа только из опознанного текста. Отпечаток страницы сам по себе их не подтверждает."""
    text = " ".join(text.lower().split())
    if (entry and entry.get("issuer") == "ДГИ Москвы" and entry.get("scope") == "Москва"
            and entry.get("clause") == "п. 1" and entry.get("cited_as") and entry.get("source_url")):
        months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
        def words(day):
            d = date.fromisoformat(day)
            return f"{d.day} {months[d.month-1]} {d.year}"
        try:
            adopted, effective = words(entry["adopted_at"]), words(entry["effective_from"])
        except (KeyError, TypeError, ValueError):
            return {}
        number = entry["cited_as"][0]
        header = re.escape(adopted) + r" г(?:ода|\.)? " + re.escape(number.lower()) + r"\b"
        values = re.findall(r"\b1\.\s+[^;]{0,170}?коэффициент изменения цен[^;]{0,120}?(\d+,\d{4})(?!\d)", text)
        if len(values) == 1 and re.search(header, text) and "с " + effective in text:
            return {"price": float(values[0].replace(",", ".")), "number": number,
                    "effective_from": entry["effective_from"], "adopted_at": entry["adopted_at"],
                    "clause": entry["clause"], "url": entry.get("source_url"), "pr": entry.get("pr")}
    if key == "mo-1420-rngp" and "1420-пп" in text and "5.18" in text and "26 октября 2026" in text:
        changes = re.findall(r"цифры [«\"]?(65|135)[»\"]? заменить цифрами [«\"]?(\d+)", text)
        if len(changes) == 2 and {old for old, _ in changes} == {"65", "135"}:
            return {"kindergarten" if old == "65" else "school": int(new) for old, new in changes}
    if key == PARK and "2118-пп" in text and re.search(r"приложение\s+5\b", text):
        values = re.findall(r"nп\s*=\s*s\s*/\s*\(\s*s[₁1]\s*[×x*]\s*(\d+,\d+)\s*\)\s*[×x*]\s*(\d+,\d+)", text)
        if len(values) == 1:
            return {"household": float(values[0][0].replace(",", ".")),
                    "per_flat": float(values[0][1].replace(",", "."))}
    return {}


def compare(core, data, at, checks=None):
    def evidence(key):
        probe = (checks or {}).get(key, {})
        return probe.get("parameters", {}) if probe.get("result") == "ok" else {}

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
    # Контроль ввода и обратного чтения XLSX. Выпуски не доказывают отсутствие новых актов.
    for key, field, value, since, basis in [
        ("quarter_pi", "vri_base_cost_rub", 186939.25, "2024-08-27", "1963-ПП табл. 1 стр. 1161"),
        ("quarter_kr", "rent_coefficient", .1161, "2021-12-30", "2226-ПП табл. 2 стр. 1162")]:
        actual = norm.get(field)
        column = "coeff_rent" if key == "quarter_kr" else "base_cost_zh_high"
        current = data.get("control_quarter", {}).get(column)
        valid = at >= since and type(current) in (int, float) and math.isfinite(current) and current > 0
        add(key, field, actual, current if valid else value if at >= since else None, basis,
            detail=f"Выпуск {value}, ответ /analysis {current if valid else 'не получен'}. Только этот квартал и функция.")
        if not valid:
            rows[-1]["status"] = UNKNOWN
        elif current != value:
            rows[-1]["status"] = NEW
    control = data.get("control_transport") or {}
    if control.get("district") == "Можайский" and control.get("inside") is False:
        transport = next((item for item in data.get("transportK2ByDistrict", [])
                          if item.get("districtName") == control["district"]), {})
        for key, label, actual, expected in [
                ("gro_rail", "К1 транспорта", control.get("rail"), (data.get("parkingNorms") or {}).get("k1_under_1200m")),
                ("gro_business", "К2 вне ТТК", control.get("business"), transport.get("coeffBaOutsideTtc"))]:
            add(key, label, actual, expected, "945-ПП · /analysis и /npa/snapshot",
                detail="Сопоставление ответов одного калькулятора. Дистанция до станции требует проверки.")
    price, doc, meta = cost(K1)
    if meta.get("docId") != "dgi-price-coefficient":
        price = None
    reviewed = next((e for e in core.MOSCOW_VRI_PRICE_INDEX
                     if e["effective_from"] == meta.get("effectiveFrom")
                     and e["value"] == price and e["act"] == meta.get("actNumber")
                     and meta.get("clause") == e["clause"] and e.get("reviewed")), None)
    # Доказательство должно работать и до обновления модели в поставляемом реестре.
    authority = next((record for key in (checks or {}) if (record := evidence(key))
                      and price and record.get("price") == price
                      and record.get("effective_from") == meta.get("effectiveFrom")
                      and record.get("adopted_at") == meta.get("editionDate")
                      and record.get("number") == meta.get("actNumber")
                      and record.get("clause") == meta.get("clause")), None)
    confirmed_price = bool(authority)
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
            if authority and authority.get("url"):
                detail += f' · {authority["url"]}'
            elif reviewed:
                detail += f' · {reviewed["url"]}'
            if expected and actual is not None:
                detail += f", Δ {expected - actual:+.3f} млн ₽"
            add(right + path, label + " " + path + ", млн ₽", actual, expected,
                "ДГИ " + doc, detail=detail, verified=bool(confirmed_price and divisor == fee["land_right_divisor"]))
            if authority and authority.get("pr"):
                rows[-1]["pr"] = authority["pr"]
            if not confirmed_price:
                rows[-1].update(status=UNKNOWN, detail=detail + " · нет двух согласованных источников")
            if not reviewed and price and actual is not None:
                rows[-1].update(status=NEW, candidate=dict(price_k1=price, number=meta["actNumber"],
                    effective_from=meta["effectiveFrom"], clause=meta["clause"],
                    issuer="ДГИ Москвы", adopted_at=meta["editionDate"], legal_date="application_date",
                    source_url=authority.get("url") if authority else None,
                    status="подготовить отдельный PR" if authority else "сверить первичный текст и подготовить отдельный PR"))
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
        if key == "parking_permanent":
            proof = evidence(PARK)
            row = rows[-1]
            row.update(document="945-ПП прил. 5, 2118-ПП с 2026-08-05",
                       detail=f"Гродненская · D {rate}, размер домохозяйства {parking.get('permanent_residents_per_flat')}")
            if (not rate or not count or proof.get("per_flat") != rate
                    or proof.get("household") != parking.get("permanent_residents_per_flat")
                    or at < "2026-08-05"):
                row.update(status=UNKNOWN)
            elif row["status"] == NEW:
                row.update(confirmed=True)

    import mpt_calculator
    quarter = mpt_calculator.quarter_of(date.fromisoformat(at))
    index, index_doc, _ = cost("depr_index_last_month")
    cost_base, base_doc, _ = cost("constant_cost")
    add("kzatr", "Кзатр " + quarter, mpt_calculator.kzatr_for_quarter(quarter),
        round(cost_base * index, 5) if index and cost_base else None,
        index_doc + " " + base_doc, detail=f"База {cost_base}, индекс {index}")
    return rows


def moscow_contract(core, at):
    """Контроль модельного договора. КС и срок здесь не являются фактами об участке."""
    import developaid_land_rent as rent
    start = date.fromisoformat(at)
    stop = rent._anniversary(start, 7)
    rows = []
    for code, mode, label in [("rent_ordinary", "msk_mkd_3_2", "обычный"),
                              ("rent_arch", "msk_mkd_arch_confirmed", "архитектурный")]:
        result = rent.build(dict(land_right="lease", vri_region="msk", land_rent_mode=mode,
                                 land_rent_regime_start=at, land_rent_cadastral_mln=100,
                                 land_rent_preset_confirmed=True), start, stop)
        rule = result["rent_rule"]
        rows.append(dict(id=code, label="Аренда Москвы · " + label + ", % КС",
                         actual=[r["rate_pct"] for r in result["annual_rows"]], expected=None,
                         document="273-ПП · " + rule["clause"], status=UNKNOWN, confirmed=False,
                         site="сценарий КС 100 млн ₽", detail=f'С {at}, сумма {result["construction_total"]} ₽. '
                         "Требуется сверка с применимой редакцией и договором."))
    amounts = (100000000, 100000001, 500000000, 500000001)
    rows.append(dict(id="term_msk", label="Предельные сроки рассрочки, лет",
                     actual=[core.vri_msk_term_limit(amount, start) for amount in amounts], expected=None,
                     document="593-ПП прил. 1, пп. 3.1–3.3", status=UNKNOWN, confirmed=False,
                     site="сценарий рассрочки", detail=f"Суммы в рублях {amounts}"))
    schedule = core.build_vri_schedule(dict(vri_region="msk", vri_payment_mode="installment",
        vri_obligation_date_mode="at_rns", rate_start_pct=12), amounts[0], start)
    rows.append(dict(id="spread_msk", label="Спред по рассрочке, п.п.",
                     actual=schedule["settings"]["spread"] * 100, expected=None,
                     document="593-ПП прил. 1 п. 3.4", status=UNKNOWN, confirmed=False,
                     site="сценарий рассрочки", detail="Расчёт без ручной замены ставки. Ключевая ставка условная."))
    for mode, arch in [("ordinary", False), ("arch", True)]:
        model = next(row for row in rows if row["id"] == "rent_" + mode)
        rows.append(dict(id="year7_" + mode, label="Седьмой год МКД выше 300 м, % КС",
                         actual=model["actual"][-1],
                         expected=seventh_year_review(start, height=301, arch_confirmed=arch,
                                                      expired=False, commissioned=False),
                         document="82-ПП пп. 1.3–1.5", site="сценарий КС 100 млн ₽",
                         status=UNKNOWN, confirmed=False,
                         detail="Пресет не различает седьмой год и истёкший договор. Проверить вручную."))
    rows.append(dict(id="lease_term", label="Рассрочка первого года аренды, мес.",
                     actual=[12 * core.vri_msk_term_limit(value, start) for value in amounts],
                     expected=[installment_review(value, right="lease", months_left=48) for value in amounts],
                     document="273-ПП п. 3.6", site="сценарий, до ввода 48 месяцев",
                     status=UNKNOWN, confirmed=False,
                     detail="Общая шкала движка не подтверждает сроки арендатора."))
    return rows


def mo48_review(at, *, gross, requested, evidence, approved_cost, guaranteed,
                months_extra, agreement, guarantee_valid, eligible, area_basis):
    """Аудит ограничения Ксу*. Не подставлять оценку вместо решения области."""
    from decimal import Decimal
    try:
        day = date.fromisoformat(at)
    except (TypeError, ValueError):
        return None
    if (day < date(2026, 10, 16) or not isinstance(evidence, dict) or evidence.get("result") != "ok"
            or evidence.get("verified_text") is not True
            or area_basis not in ("pzz", "ppt_and_pmt")
            or agreement is not True or guarantee_valid is not True or eligible is not True
            or type(months_extra) is not int or months_extra < 12):
        return None
    values = (gross, requested, approved_cost, guaranteed)
    if any(type(v) not in (int, float, Decimal) or not math.isfinite(v) or v <= 0 for v in values):
        return None
    fee, amount, cost, security = map(lambda v: Decimal(str(v)), values)
    if fee < 1 or amount > cost or amount > security:
        return None
    return max(Decimal("1"), fee - amount)


def mytishchi(core, at="2026-12-20"):
    district = "Городской округ Мытищи"
    upks = core._mo_district_upks(district)
    parcel = dict(cadastral_number="50:12:0100131:497", area_sqm=73156,
                  cadastral_value_rub=358977955.12, permitted_use="ЛПХ")
    area = parcel["area_sqm"] / 10000 * core.MoCalculateRequest().density_sqm_per_ha
    pay = core.mo_vri_payment(
        [parcel], apartments_sqm=area, upks_target=upks["upks_land_residential"],
        upks_average_oks=upks["upks_oks_mkd"],
        upks_quarter_oks=core._mo_quarter_upks_table().get("50:12:0100131", (None,))[0],
        market_price_rub_per_sqm=core._mo_market_price_for(district, snapshot=core._mo_dated_prices(date.fromisoformat(at)))[0],
        kd=core._mo_vri_kd_for(district)[0])
    return pay, core.mo_social_program(area)


def mo48_controls(core, at, pay, social):
    from decimal import Decimal
    second, other = mytishchi(core, at)
    # Independent readings of appendix rows 35 and 33. Never extrapolate 114-Р.
    prices = ((223135, 238052) if "2026-07-01" <= at <= "2026-12-31" else
              (232573, 254672) if "2027-01-01" <= at <= "2027-06-30" else (None, None))
    source = core._mo_dated_prices(date.fromisoformat(at))["document"] or "Кср на дату не подтверждён"
    for key, cad, fee, program, price, district, quarter, area, note in [
            ("sol", MO, pay, social, prices[0], "116541.94", "98419.80", 65361,
             "2.6 → 2.6 по решению владельца. Нужны ПЗЗ и основание изменения."),
            ("myt", "50:12:0100131:497", second, other, prices[1], "114047.68", "114047.68", 219468,
             "ЛПХ. ООПТ 100%. Сценарий игнорирует запрет строительства. Р окружной вместо квартального.")]:
        # Контрольные входы зафиксированы 20.12.2026 отдельно от таблиц движка.
        valid = price is not None
        expected = Decimal(price * area) * Decimal(".1") * Decimal(quarter) / (
            Decimal(district) * Decimal("1.00001")) if valid else None
        yield dict(id="mo48_" + key, site=cad, label="П. 4.8, до вычета, ₽",
                   actual=fee["payment_before_compensation_rub"],
                   expected=float(round(expected, 2)) if valid else None,
                   document="1745-ПП п. 4.8, табл. 3, " + source,
                   detail=f'{note} Кд {fee["kd"]}, Кср {fee["market_price_rub_per_sqm"]}, '
                          f'квартиры {program["apartments_sqm"]} м² по допущению. ГКО не подтверждена.',
                   status=UNKNOWN, confirmed=False)


def mo_publications(entry):
    """Удерживать исходную редакцию для аудита только при совпадении первичного PDF."""
    import hashlib
    verified = {}
    for act in entry.get("amendment_chain", []):
        if act.get("number") not in {"762/18", "53-ПП", "1420-ПП"}:
            continue
        url = act.get("file_url", "")
        if not url.startswith("http://publication.pravo.gov.ru/file/pdf?eoNumber="):
            continue
        try:
            with urllib.request.urlopen(url, timeout=12) as response:
                body = response.read(12_000_000)
            if body.startswith(b"%PDF-") and hashlib.sha256(body).hexdigest() == act.get("sha256"):
                verified[act["number"]] = act["eo_number"]
        except (OSError, ValueError):
            continue
    return verified


def parking_proof(entry):
    """Сопоставить с прочитанным выпуском, не применять новые значения из сети."""
    import hashlib
    original = "http://publication.pravo.gov.ru/file/pdf?eoNumber=5000202607030006"
    items = [a for a in entry.get("amendment_chain", []) if a.get("number") == "774-ПП"]
    if len(items) != 1 or entry.get("id") != "mo-713-30":
        return {}
    act = items[0]
    if (act.get("file_url") != original or act.get("act_date") != "02.07.2026"
            or act.get("published") != "2026-07-03"
            or not re.fullmatch(r"[0-9a-f]{64}", str(act.get("sha256", "")))):
        return {}
    match = re.search(r"не менее — (\d+) автомобилей на 1000 человек", act.get("parking_quote") or "")
    if not match or match[1] != "30":
        return {}
    # Только выпуск № 774-ПП. При сетевой ошибке допустима другая копия.
    # Получили неожиданные байты — прекратить проверку без подбора зеркала.
    for url in (original.replace("http:", "https:"), original, "https://mosreg.ru/download/document/1363640"):
        try:
            with urllib.request.urlopen(url, timeout=15) as response:
                body = response.read(12_000_001)
        except (OSError, ValueError):
            continue
        if (len(body) > 12_000_000 or not body.startswith(b"%PDF-")
                or hashlib.sha256(body).hexdigest() != act["sha256"]):
            return {}
        return dict(rate=int(match[1]), source=url, published=act["published"])
    return {}


def regional(core, checks=None, at=None):
    import mo_rngp_reference as ref
    # Дата сценария Кср не подтверждает применимость социальных нормативов.
    price_day = at or core._mo_today().isoformat()
    table = core._mo_dated_prices(date.fromisoformat(price_day))
    pay, social = solmanovo(core, price_day)
    rows = [dict(id=key, label=label, actual=value, expected=None, document=basis,
                 site=MO, status=UNKNOWN, confirmed=False, detail=detail)
            for key, label, value, basis, detail in [
        ("mo26", "2.6 → 2.6, млн ₽", pay["payment_used_mln"], "1745-ПП п. 4.8",
         "Применимость требует решения владельца. Логика не менялась."),
        ("mo_kd", "Кд", pay["kd"], "1745-ПП табл. 3", "Одинцовский, нет живой сверки"),
        ("mo_price", "Кср ₽/м²", pay["market_price_rub_per_sqm"], table["document"] or "Кср на дату не подтверждён", table["period"] or price_day),
        ("mo_upks", "УПКС земли / ОКС / квартала, ₽/м²",
         [pay[k] for k in ("upks_target", "upks_average_oks", "upks_p")], "ГКО", "нет свежей выгрузки"),
        ("mo_social", "ДОО / школа, мест", [social[k]["places"] for k in ("kindergarten", "school")],
         "713/30 п. 5.18", "нет живой сверки"),
        ("mo_park", "постоянные / временные", [social["parking"][k + "_spaces"] for k in ("permanent", "temporary")],
         "713/30 п. 5.12", "нет живой сверки")]]


    request = core.MoCalculateRequest(site_area_ha=2.1787)
    rows.append(dict(id="mo_density", label="Плотность квартир, м²/га",
                     actual=request.density_sqm_per_ha, expected=None, status=UNKNOWN, confirmed=False,
                     document="Проектное допущение", site=MO, detail="Проверить площадь квартир по ПЗЗ или ППТ и ПМТ"))
    gross = pay["payment_before_compensation_rub"]
    remaining = core.mo_vri_compensation(gross, gross)["payment_used_rub"] if gross is not None else None
    rows.append(dict(id="mo_ksu", label="Остаток после предельного Ксу*, ₽",
                     actual=remaining, expected=1 if gross is not None and at and at >= "2026-10-16" else None,
                     document="1310-ПП пп. 5–5.2", site=MO, status=UNKNOWN, confirmed=False,
                     detail="Сценарий на всю сумму. Не установлены право, гарантия и условия соглашения."))

    # Локальный первичный текст даёт эталон без зависимости от файлов движка.
    # Доступность ссылки без прочитанной редакции недостаточна для подтверждения.
    population = math.ceil(65361 / ref.LAND_POPULATION_PER_FLAT_AREA["value"])
    for key, rule in [("kindergarten", ref.SOCIAL_KINDERGARTEN_PLACES),
                      ("school", ref.SOCIAL_SCHOOL_PLACES)]:
        actual = social[key]["required_places"]
        expected = round(population * rule["value"] / 1000, 3)
        proof = (checks or {}).get("mo-1420-rngp", {})
        confirmed = bool(at and at >= ref.PP_1420["in_force_since"] and proof.get("result") == "ok"
                         and proof.get("parameters", {}).get(key) == rule["value"]
                         and social["population"] == population)
        rows.append(dict(id="mo_" + key, label="Потребность МО · " + key + ", мест",
                         actual=actual, expected=expected, document="1420-ПП с 26.10.2026, п. 5.18",
                         site=MO, status=(MATCH if actual == expected else NEW) if confirmed else UNKNOWN,
                         confirmed=confirmed and actual != expected,
                         detail=f'До проектного округления, эталон {rule["value"]} мест/1000 · {rule["official_source"]}'))
    base = (checks or {}).get("mo-713-30", {})
    verified = base.get("verified_pdf", {}) if base.get("result") == "ok" else {}
    residents_ok = bool(at and at >= "2024-01-30" and verified.get("762/18") == "5000202207290002"
                        and verified.get("53-ПП") == "5000202401290005")
    calculated = social["population"]
    baseline = math.ceil(65361 / 28)
    proof = base.get("parking_proof") or {}
    for key, title, actual, expected, document, ready in [
        ("mo_residents", "Население", calculated, baseline, "762/18 и 53-ПП, п. 5.3 с 30.01.2024", residents_ok),
        ("mo_permanent", "Постоянное хранение", social["parking"]["permanent_spaces"],
         math.ceil(baseline * 356 * .9 / 1000), "774-ПП, п. 5.12 с 03.07.2026",
         residents_ok and calculated == baseline and at >= "2026-07-03" and proof.get("published") == "2026-07-03"
         and proof.get("source") and proof.get("rate") == 30),
        ("mo_base_education", "ДОО / СОШ до шага проекта",
         [math.ceil(social[k]["required_places"]) for k in ("kindergarten", "school")],
         [math.ceil(baseline * n / 1000) for n in (50, 109)], "1420-ПП, п. 5.18 с 26.10.2026",
         residents_ok and calculated == baseline and at >= "2026-10-26" and verified.get("1420-ПП") == "5000202610260001")]:
        rows.append(dict(id=key, site=MO, label=title, document=document, actual=actual,
                         expected=expected if ready else None, confirmed=bool(ready and actual != expected),
                         status=(MATCH if actual == expected else NEW) if ready else UNKNOWN,
                         detail="МКД вне кластера, 65 361 м² квартир, без демографии и снижений. Сценарий."))
    actual = social["parking"]["temporary_spaces"]
    since = ref.PP_774["in_force_since"]
    valid = (at and at >= since and proof.get("published") == since and (checks or {})["mo-713-30"].get("result") == "ok"
             and proof.get("source") and type(proof.get("rate")) is int and proof["rate"] > 0
             and social["population"] == 2335)
    expected = math.ceil(2335 * proof["rate"] / 1000) if valid else None
    rows.append(dict(id="mo_temp", label="МО, временное хранение, мест", site=MO,
                     document=f"774-ПП, п. 5.12 с {since}", actual=actual, expected=expected,
                     status=(MATCH if actual == expected else NEW) if valid else UNKNOWN,
                     confirmed=bool(valid and actual != expected),
                     detail=f"Базовый минимум для 2335 жителей, без снижений. {proof.get('source') or 'Выпуск не подтверждён'}"))
    # Проектная вместимость не подменяет минимум и не создаёт алерт о росте ставки.
    school = social["school"]
    minimum = math.ceil(school["required_places"])
    school_check = next(r for r in rows if r["id"] == "mo_base_education")
    school_check["detail"] += (
        f' Школа: потребность {school["required_places"]}, вверх {minimum}, '
        f'проект {school["places"]} (шаг {social["norms"]["school_places_step"]:g}, '
        f'разница {school["places"] - minimum:+d}).')
    for key, label, clause in [
            ("mo.club", "Учреждения клубного типа", "60-ПП, п. 5.22 пп. 1 с 29.01.2025"),
            ("mo.mfc", "МФЦ", "136-ПП, п. 5.23.1 с 19.02.2025")]:
        actual = next(r["gba_sqm"] for r in social["public_premises"] if r["label"] == label)
        # Потребность поселения и задание на проектирование не следуют из площади квартир.
        # Площадь клуба и МФЦ менялись в разные даты. Сверка не правит смету.
        since = next(r["since"] for r in inventory() if r["id"] == key)
        covered = bool(at and at >= since and calculated == baseline)
        if key == "mo.club":
            rate = 15  # независимый контроль № 60-ПП, проверяется по тексту в test_social_review
            expected = baseline * rate / 1000
            detail = (f'Модель {social["norms"]["club_sqm_per_1000"]:g} м²/1000. '
                      'Подтвердить тип учреждения и задание для Солманова. ')
            if covered:
                detail += (f'Рекомендация {rate:g} м²/1000 расчётного населения. '
                           'Формула Мытищ расходится с подписью. Ставка не изменена.')
        else:
            expected = 27
            detail = ("Условно для поселения с 2335 жителями. Нужны население поселения, "
                      "назначение и проверка действующей редакции. Начисление не изменено.")
        rows.append(dict(id=key, label=label + ", м²", site=MO, document=clause,
                         actual=actual, expected=expected if covered else None,
                         status=UNKNOWN, confirmed=False,
                         detail=detail))
    rows.extend(mo48_controls(core, price_day, pay, social))
    if not at:
        for row in rows:
            if row["id"] in {"mo_price", "mo48_sol", "mo48_myt"}:
                row["detail"] = f'Сценарий на {price_day}. {row["detail"]}'
    return rows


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
    from datetime import timezone
    moment = datetime.fromisoformat(now.replace("Z", "+00:00"))
    mo_day = moment.astimezone(timezone(timedelta(hours=3))).date().isoformat() if moment.tzinfo else now[:10]
    for name, probe in [("Москва", lambda: compare(core, data, now[:10], checks)), ("МО", lambda: regional(core, checks, mo_day)),
                        ("Москва, договор", lambda: moscow_contract(core, now[:10]))]:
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
            prior = pending.get(key, {})
            same = prior.get("confirmed") and all(prior.get(k) == row.get(k)
                                                   for k in ("document", "site", "actual", "expected"))
            if row.get("confirmed") and not same:
                events.append(dict(id="parameter-" + key, result="parameter", checked_at=now,
                    message=f'{row["label"]} · {row["document"]} · {row["site"]}\n'
                            f'{row["actual"]} → {row["expected"]} · {row["detail"]}\n'
                            + ("На проверке " + row["pr"] if row.get("pr") else "Нужен PR")))
            if row.get("confirmed") or not pending.get(key, {}).get("confirmed"):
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


# Аудиторская модель, не предлагается движку для автоматического расчёта.
# 362-ПП от 10.04.2020, приложение 7 к 273-ПП. Проценты роста и доля КС.
APPENDIX7 = (("0", "5", ".015"), ("5.1", "10", ".025"),
             ("10.1", "15", ".035"), ("15.1", "20", ".05"))


def reconstruction_review(kind, area_before, area_after, *, gzk_spp=None,
                          cadastral_before=None, cadastral_after=None, appendix7_rate=None):
    """593-ПП, приложение 1, п. 2.1(1). Не округлять прирост до десятых."""
    from decimal import Decimal, InvalidOperation
    special = kind in {"residential", "hotel", "mkd"} and gzk_spp is not None
    result = {"status": UNKNOWN, "branch": "Крнж" if special else "Крн",
              "basis": "СПП ГНС по ГЗК" if special else "площадь объекта",
              "rate_source": "273-ПП, приложение 7"}
    try:
        before, after = (Decimal(str(x)) for x in (gzk_spp if special else (area_before, area_after)))
        if not all(x.is_finite() for x in (before, after)) or before <= 0 or after <= before:
            return result
        growth = (after - before) * 100
        if growth > before * 20:
            return dict(result, status="вне 2.1(1)")
        rate = next((Decimal(r) for lo, hi, r in APPENDIX7
                     if before * Decimal(lo) <= growth <= before * Decimal(hi)), None)
        if rate is None:
            return dict(result, reason="зазор в таблице")
        if appendix7_rate is not None and Decimal(str(appendix7_rate)) != rate:
            return dict(result, reason="ставка расходится с таблицей")
        result["rate"] = rate
        old, new = (Decimal(str(x)) for x in (cadastral_before, cadastral_after))
        if not all(x.is_finite() for x in (old, new)) or new <= old or old < 0:
            return result
        g = (new - old) * Decimal("1.00001")
        k = new * rate / g
        return dict(result, scenario_rub=round((new - old) * k, 2))
    except (TypeError, ValueError, InvalidOperation):
        return result


def lease_area_review(residential, integrated, other_use):
    """273-ПП пп. 3.2.1, 3.7.1.1. Раздельно переданные площади, м²."""
    if any(not isinstance(x, (float, int)) or not math.isfinite(x) or x < 0
           for x in (residential, integrated, other_use)):
        return None
    return residential + integrated


def deferral_review(*, received, signed, authority, agreement, years, use, approved, mkd):
    """2821-ПП. Факты для сверки пп. 1–3, без изменения графика платежей."""
    if not signed or not received or not approved or not mkd:
        return UNKNOWN
    if authority not in {"ДИПП", "ДГП"} or agreement not in {"МПТ", "инфраструктурный"}:
        return UNKNOWN
    if not 0 < years <= 6 or use in {"hotel", "industrial", "integrated_logistics", "culture"}:
        return UNKNOWN
    if not use or date.fromisoformat(received).year != 2026 or date.fromisoformat(signed) < date.fromisoformat(received):
        return UNKNOWN
    if signed < "2026-10-16":
        return "право обратиться за изменением условий"
    return {"defer_from": received, "refund_before_signature": False}


def surveying_review(at, *, registered, approved_pmt, increased, kind, joint_gzk,
                     decision=None, residential_pzz=None, pmt_decided=None):
    """Только развилка межевания. Выход 'outside' не подтверждает другие основания."""
    if at < date(2025, 4, 8) or kind not in {"residential", "hotel"}:
        return UNKNOWN
    if approved_pmt is False or increased is False:
        return "outside"
    if approved_pmt is not True or increased is not True or not registered or registered > at:
        return UNKNOWN
    # Сравнение календарных дат. Не назначаем дату годовщины 29 февраля без основания.
    if (registered.month, registered.day) == (2, 29) and at == date(registered.year + 5, 2, 28):
        return UNKNOWN
    if (at.year - registered.year, at.month, at.day) >= (5, registered.month, registered.day):
        return "outside"
    if joint_gzk is None or (joint_gzk and (not decision or decision > at)):
        return UNKNOWN
    if joint_gzk and decision < date(2024, 12, 24):
        if residential_pzz is None or pmt_decided is None:
            return UNKNOWN
        if residential_pzz and pmt_decided:
            return "exception"
    return "survey"


def seventh_year_review(at, *, height, arch_confirmed, expired, commissioned):
    """273-ПП пп. 3.2.9 и 3.5(1) для МКД. Отдельный п. 7 сюда не входит."""
    if (at < date(2026, 2, 2) or commissioned is not False or not height or height <= 0
            or arch_confirmed is None or expired is None):
        return None
    if expired:
        return 9 if arch_confirmed else 10
    if height > 300:
        return 8 if arch_confirmed else 9
    return None


def installment_review(amount, *, right, months_left):
    """Сценарий по заявлению. У аренды только первый год по п. 3.2.1."""
    if amount <= 0 or not months_left or months_left <= 0:
        return None
    if right == "lease":
        limit = 12 if amount < 100_000_000 else 36 if amount <= 500_000_000 else months_left
    elif right == "ownership":
        if amount == 100_000_000:
            return None  # пересечение пп. 3.1 и 3.2
        limit = 12 if amount < 100_000_000 else 36 if amount <= 500_000_000 else 72
    else:
        return None
    return min(limit, months_left)
