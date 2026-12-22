"""Optional, isolated additional report. No fallback into the shared cabinet."""
import json
import os
from . import sales_store, salesroom


def config():
    try:
        item = json.loads(os.environ.get("DEVELOPAID_SALES_PAIR") or "null")
        if not isinstance(item, dict) or set(item) != {"chat_id", "primary", "secondary", "aliases"}:
            return None
        if type(item["chat_id"]) is not int or item["chat_id"] >= 0 or type(item["aliases"]) is not list:
            return None
        names = [item["primary"], item["secondary"], *item["aliases"]]
        if not all(isinstance(n, str) and n.strip() == n and n and len(n) <= 100 for n in names):
            return None
        if len({sales_store.slug(n) for n in names}) != len(names):
            return None
        return item
    except ValueError:
        return None


def matches(pair, name):
    return bool(pair and sales_store.slug(name) in
                {sales_store.slug(n) for n in [pair["secondary"], *pair["aliases"]]})


def directory():
    return sales_store.default_dir() / "private_sales"


def valid_snapshot(kept, project):
    return not kept.get("broken") and kept.get("project") == project


def available(pair):
    return bool(pair and not any(matches(pair, p["project"]) for p in sales_store.projects(sales_store.default_dir())))


def destination(pair, text):
    # Unlabelled messages cannot select either destination in a dual-project group.
    if not pair:
        return ""
    names = [pair["primary"], pair["secondary"], *pair["aliases"]]
    hits = [name for name in names if salesroom.report_in_scope(text, name, name)]
    if len(hits) != 1:
        return ""
    return pair["primary"] if hits[0] == pair["primary"] else pair["secondary"]


def daily(kept):
    data = ((kept.get("sources") or {}).get("salesroom") or {}).get("data") or {}
    days = salesroom._reports(data, "", "9999-12-31")
    if not days:
        return None
    day = max(days)
    result = salesroom.funnel(data, day, day)
    result["month"] = salesroom._month_counts(days[day])
    return result
