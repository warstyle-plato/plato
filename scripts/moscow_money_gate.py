"""Самостоятельный контроль приёмки московских ВРИ и аренды."""
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from normative_parameters import inventory
from normative_sources import district_edition
from scripts.normative_coverage import errors

CONTRACTS = {
    "msk.own": ("moscow-593pp-vri", "application_date"),
    "msk.lease": ("moscow-273pp-land-rent", "application_date"),
    "msk.spread": ("moscow-593pp-vri", "obligation_date"),
    "msk.term": ("moscow-593pp-vri", "obligation_date"),
    "msk.rent.ordinary": ("moscow-273pp-land-rent", "regime_start"),
    "msk.rent.arch": ("moscow-273pp-land-rent", "regime_start"),
}
SCOPE = set(CONTRACTS) | {"msk.price", "msk.price.history", "msk.P", "msk.Kr", "msk.rent",
                          "msk.reconstruction", "msk.defer", "msk.heritage",
                          "msk.survey", "msk.rent.high", "msk.term.lease"}


def positive(v):
    return type(v) in (int, float) and math.isfinite(v) and v > 0


def valid_value(key, v):
    if key in ("msk.own", "msk.lease", "msk.spread"):
        return positive(v)
    if not isinstance(v, dict):
        return False
    if key == "msk.term":
        brackets = v.get("brackets", [])
        if not brackets or not positive(v.get("period")) or brackets[-1][0] is not None:
            return False
        limits = [limit for limit, _ in brackets[:-1]]
        terms = [years for _, years in brackets]
        return all(positive(x) for x in limits + terms) and limits == sorted(set(limits)) and terms == sorted(set(terms))
    return len(v.get("rates", [])) == 6 and all(positive(x) for x in v["rates"]) and positive(v.get("tail_rate_pct"))


def structure(acts, rows):
    yield from errors(rows, acts)
    seen = set()
    for doc in acts.values():
        for rule in doc.get("calculation_editions", ()):
            key = rule["id"]
            if (doc["scope"] != "Москва" or CONTRACTS.get(key) != (doc["id"], rule["date_field"])
                    or not doc["source_url"] or not rule["clause"] or not rule["unit"]
                    or not valid_value(key, rule["value"])):
                yield f"{key} — источник, значение или режим"
            start = rule["effective_from"]
            if (key, start) in seen:
                yield f"{key} — две версии на дату {start}"
            seen.add((key, start))
            if start:
                date.fromisoformat(start)
                if (rule["status"] != "verified" or not rule.get("checked")
                        or not rule.get("primary", "").startswith("https://vestnikmoscow.mos.ru/")
                        or not rule.get("conditions") or not rule.get("authority")
                        or not rule.get("journal_date")
                        or date.fromisoformat(rule["checked"]) < date.fromisoformat(rule["journal_date"])):
                    yield f"{key} — непроверенная редакция"
            elif rule["status"] != "model":
                yield f"{key} — неизвестная дата"
    for key in CONTRACTS:
        if (key, None) not in seen:
            yield f"{key} — потеряна историческая модель"
    for key in SCOPE - {r["id"] for r in rows}:
        yield f"{key} — отсутствует в инвентаре"


def acceptance(acts, rows):
    for row in rows:
        key = row["id"]
        if key not in SCOPE:
            continue
        doc = acts.get(row["act"], {})
        if key in CONTRACTS and not any(r["id"] == key and r["status"] == "verified"
                and r["effective_from"] and r["effective_from"] <= date.today().isoformat()
                for r in doc.get("calculation_editions", ())):
            yield key + " — нет подтверждённой версии для текущего расчёта"
        elif any(row[k] == "-" for k in ("checks", "since", "checked")):
            yield key + " — нет полного пути от документа до результата"
        elif key != "msk.price.history" and doc.get("status") != "verified":
            yield key + " — требуется действующая редакция"


MO_SCOPE = {"mo.kd", "mo.ksr", "mo.upks", "mo.ksu", "mo.ksu.conditions", "mo.48", "mo.same"}


def kd_scope_review(doc, rule, as_of):
    """Только датированная таблица 3; общий статус 1190/57 и право не меняются."""
    if (rule.get("id"), rule.get("act"), rule.get("kind"), rule.get("unit"),
            rule.get("clause")) != ("mo.kd", "mo-1745-vri-kd", "норма", "доля", "табл. 3"):
        return False
    proof = doc.get("verification", {}).get("kd_table_review", {})
    table = doc.get("district_table", {})
    amendments = [
        {"act": "294-ПП", "primary": "https://mosreg.ru/download/document/1352146",
         "publication": "2026-03-26", "effective": "2026-03-27", "table_3_unchanged": True},
        {"act": "1310-ПП", "primary": "https://mosreg.ru/download/document/1373919",
         "publication": "2026-10-15", "effective": "2026-10-16", "table_3_unchanged": True},
    ]
    try:
        table_digest = hashlib.sha256((ROOT / "data/mo_vri_kd.csv").read_bytes()).hexdigest()
        archive_digest = hashlib.sha256((ROOT / "docs/normative/mo_vri_1745pp_20251219.pdf").read_bytes()).hexdigest()
    except OSError:
        return False
    return (
        doc.get("id") == rule["act"]
        and doc.get("scope") == "Московская область"
        and doc.get("effective_from") == rule["since"] == proof.get("since") == "2025-12-19"
        and proof.get("publication") == "2025-12-19"
        and rule["checked"] == proof.get("checked") == proof.get("through") == "2026-12-23"
        and date.fromisoformat(rule["since"]) <= as_of <= date.fromisoformat(rule["checked"])
        and proof.get("id") == table.get("id") == rule["id"]
        and proof.get("status") == "verified"
        and proof.get("unit") == rule["unit"]
        and proof.get("clause") == rule["clause"]
        and proof.get("primary") == "https://mosreg.ru/download/document/1343571"
        and proof.get("page") == "17 PDF (печатная 15)"
        and proof.get("rows_verified") == proof.get("official_aliases_verified") == 56
        and proof.get("rates") == [0.01, 0.05, 0.1]
        and proof.get("amendments") == amendments
        and table_digest == table.get("sha256") == proof.get("table_sha256")
        == "d9c10614c6b8c3cfdd5e8fc953ad6a059d90fa622ba6c9ba95dadd5bc0b908a5"
        and archive_digest == proof.get("archive_sha256")
        == "a69e0ef84e31b94f5e2e420e6ec62bc1f02d5b34e92ee2429d21281a0cd86689"
        and "test_kd_scoped_proof_and_aliases" in rule["checks"].split()
        and "test_kd_scoped_acceptance_rejects_bad_evidence" in rule["checks"].split()
    )


def ksr_379_evidence(doc, rule, as_of):
    """Техническая проверка публикации. Не подтверждает отсутствие поправок."""
    if not date(2027, 1, 1) <= as_of <= date(2027, 6, 30):
        return False
    table = doc.get("district_table", {})
    proof = doc.get("verification", {}).get("municipal_price_review", {})
    try:
        digest = hashlib.sha256((ROOT / "data/mo_market_price_379r.csv").read_bytes()).hexdigest()
        pdf = hashlib.sha256((ROOT / "docs/normative/mo_379r.pdf").read_bytes()).hexdigest()
    except OSError:
        return False
    return (doc.get("id") == "mo-379r-market-price"
            and doc.get("scope") == "Московская область"
            and doc.get("adopted_at") == "2026-10-27"
            and doc.get("published_at") == proof.get("published") == "2026-10-29"
            and doc.get("effective_from") == proof.get("since") == "2027-01-01"
            and table.get("through") == proof.get("through") == "2027-06-30"
            and table.get("id") == proof.get("id") == rule.get("id") == "mo.ksr"
            and rule.get("kind") == "норма" and rule.get("unit") == "₽/м²"
            and rule.get("clause") == "приложение по округу"
            and "test_379r_evidence" in rule.get("checks","").split()
            and "data/mo_market_price_379r.csv" in rule.get("consumers","").split()
            and proof.get("checked") == "2026-12-28"
            and proof.get("clause") == "пп. 1, 2, 4 и приложение, с. 3–4"
            and proof.get("rows_verified") == 56 and proof.get("runtime_rows_verified_including_region") == 57
            and proof.get("region_average") == 205147
            and doc.get("source_url") == proof.get("primary_alternative") == "https://mosreg.ru/download/document/1375299"
            and pdf == proof.get("archive_sha256") == "c5980263cc786d7323f34f8b4c0d4ab1188c886a5eb85d7e632079ff2b4c07d8"
            and digest == proof.get("table_sha256") == table.get("sha256")
            == "2b425bfe6cb310bb6543c35b36a27951ceddd1093913cef4bb1b112c8e6e71b0"
            and district_edition("mo.ksr", as_of, digest) == doc["id"])


def ksr_blocker(acts, rule, as_of):
    if as_of < date(2027, 1, 1):
        if not ksr_scope_review(acts.get(rule["act"], {}), rule, as_of):
            return "не подтверждена датированная таблица 114-Р"
    elif as_of <= date(2027, 6, 30):
        if not ksr_379_evidence(acts.get("mo-379r-market-price", {}), rule, as_of):
            return "не пройдена сверка приложения, PDF или срока 379-Р"
        # Снять только отдельной проверкой закреплённого документа о действующей
        # редакции. Одной смены статуса реестра или успешного HTTP недостаточно.
        return "379-Р: таблица сверена, последующие акты на дату применения не подтверждены"
    else:
        return "Кср на дату не подтверждён"
    return None


def ksr_scope_review(doc, rule, as_of):
    """Только Кср 114-Р и точная таблица; совпадение с runtime по дате и SHA."""
    if (rule.get("id"), rule.get("act"), rule.get("kind"), rule.get("unit"),
            rule.get("clause")) != ("mo.ksr", "mo-114r-market-price", "норма", "₽/м²", "приложение по округу"):
        return False
    proof = doc.get("verification", {}).get("municipal_price_review", {})
    table = doc.get("district_table", {})
    try:
        table_digest = hashlib.sha256((ROOT / "data/mo_market_price.csv").read_bytes()).hexdigest()
        archive_digest = hashlib.sha256((ROOT / "docs/normative/mo_market_price_ktc_q3q4_2026.pdf").read_bytes()).hexdigest()
    except OSError:
        return False
    return (
        doc.get("id") == rule["act"]
        and doc.get("status") == "verified"
        and doc.get("scope") == "Московская область"
        and doc.get("effective_from") == rule["since"] == proof.get("since") == "2026-07-01"
        and proof.get("published") == "2026-04-30"
        and rule["checked"] == proof.get("checked") == "2026-12-23"
        and table.get("through") == proof.get("through") == "2026-12-31"
        and date.fromisoformat(rule["since"]) <= as_of <= date.fromisoformat(table["through"])
        and proof.get("id") == table.get("id") == rule["id"]
        and proof.get("primary_alternative") == "https://mosreg.ru/download/document/1358189"
        and proof.get("rows_verified") == 56
        and proof.get("runtime_rows_verified_including_region") == 57
        and table_digest == table.get("sha256") == proof.get("table_sha256")
        == "49dcd09f29d167b6e6e0f1f6510bab40ee5520801c425038d5540b9d02c2e6cd"
        and archive_digest == proof.get("archive_sha256")
        == "212255545343b0129b4902461bd9082870961210d925662f32fba4289af34f90"
        and "test_114r_original_table_and_runtime_lookup" in rule["checks"].split()
        and "test_114r_period_requires_the_registered_table" in rule["checks"].split()
        and district_edition("mo.ksr", as_of, table_digest) == rule["act"]
    )


def mo_acceptance(acts, rows, as_of=None):
    from datetime import datetime, timedelta, timezone
    as_of = as_of or datetime.now(timezone(timedelta(hours=3))).date()
    by_id = {r["id"]:r for r in rows}
    for key in sorted(MO_SCOPE):
        rule = by_id.get(key)
        if not rule or any(rule[k] == "-" for k in ("checks", "since", "checked")):
            yield key + " — нет полной датированной проверки"
        elif key == "mo.kd":
            if not kd_scope_review(acts.get(rule["act"], {}), rule, as_of):
                yield key + " — не подтверждена датированная таблица 3"
        elif key == "mo.ksr":
            issue = ksr_blocker(acts, rule, as_of)
            if issue:
                yield key + " — " + issue
        elif acts.get(rule["act"], {}).get("status") != "verified":
            yield key + " — не подтверждена редакция"
        elif rule["kind"] in {"ввод", "решение владельца"}:
            yield key + " — требуется проверка применимости к участку"


if __name__ == "__main__":
    docs = json.loads((ROOT / "data/normatives/registry.json").read_text())
    acts = {d["id"]: d for d in docs}
    rows = inventory()
    problems = list(structure(acts, rows))
    if "--accept" in sys.argv:
        problems.extend(acceptance(acts, rows))
    if "--mo-accept" in sys.argv:
        problems.extend(mo_acceptance(acts, rows))
        print("Групп МО", len(MO_SCOPE), "замечаний", len(problems))
    else:
        print("Групп московского блока", len(SCOPE), "замечаний", len(problems))
    print(*problems, sep="\n")
    sys.exit(bool(problems))
