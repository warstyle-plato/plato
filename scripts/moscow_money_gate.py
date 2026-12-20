"""Самостоятельный контроль приёмки московских ВРИ и аренды."""
from datetime import date
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from normative_parameters import inventory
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


def mo_acceptance(acts, rows):
    by_id = {r["id"]:r for r in rows}
    for key in sorted(MO_SCOPE):
        rule = by_id.get(key)
        if not rule or any(rule[k] == "-" for k in ("checks", "since", "checked")):
            yield key + " — нет полной датированной проверки"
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
