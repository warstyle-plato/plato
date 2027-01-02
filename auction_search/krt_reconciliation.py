"""Сверка сохранённых КРТ с конкретным сбором, без выдачи памяти за рынок."""
from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit

from auction_search.parsing import deadline_moment, deadline_is_current


def lot_url_key(url: str) -> str:
    """У Росэлторга /procedure/ID и /procedure/ID/1 — один лот."""
    match = re.fullmatch(r"https://(?:www\.)?roseltorg\.ru/procedure/([A-Za-z0-9_-]+)(?:/(\d+))?/?", url)
    if match:
        return f"https://www.roseltorg.ru/procedure/{match[1]}/{match[2] or '1'}"
    return url


def lot_url(row: dict[str, Any]) -> str:
    source = row.get("source")
    source = source if isinstance(source, dict) else {}
    return lot_url_key(str(source.get("lot_url") or row.get("url") or ""))


def lot_identity_parts(row: dict[str, Any]) -> tuple[str, str, str]:
    from .classifier import maip_right
    source = row.get("source")
    source = source if isinstance(source, dict) else {}
    platform = str(source.get("platform") or row.get("source_platform") or "")
    external = str(source.get("external_lot_id") or row.get("external_lot_id") or "")
    right = "maip" if maip_right(str(row.get("title") or "")) else str(row.get("lot_kind") or "")
    return platform, external, right


def lot_identity(row: dict[str, Any]) -> str:
    platform, external, right = lot_identity_parts(row)
    if platform and external and right:
        ident = lot_url(row) if platform == "roseltorg" else external
        if ident:
            return json.dumps([platform, ident, right], ensure_ascii=False, separators=(",", ":"))
    return lot_url(row)


def lot_store_key(row: dict[str, Any]) -> str:
    """Scoped document archive; a legacy bare lot number is not identity."""
    platform, external, right = lot_identity_parts(row)
    if not platform or not external or not right:
        return ""
    return "lot-v2:" + json.dumps([platform, external, right], ensure_ascii=False, separators=(",", ":"))


def shared_url(row: dict[str, Any]) -> bool:
    platform, _, _ = lot_identity_parts(row)
    try:
        host = urlsplit(lot_url(row)).hostname or ""
    except ValueError:
        host = ""
    return platform == "efrsb" or host == "fedresurs.ru" or host.endswith(".fedresurs.ru")


def sibling_keys(rows):
    by_url = {}
    for row in rows:
        key, url = lot_identity(row), lot_url(row)
        if key and url:
            by_url.setdefault(url, set()).add(key)
    return by_url


def legacy_alias_safe(old: dict, new: dict, siblings: dict) -> bool:
    """Only a genuinely unique URL can upgrade an unscoped legacy link."""
    url = lot_url(old)
    if not url or url != lot_url(new) or shared_url(old) or shared_url(new):
        return False
    old_key, new_key = lot_identity(old), lot_identity(new)
    if old_key != url and new_key != url:
        return False
    if len(siblings.get(url, ())) > 2:
        return False
    a, _, aright = lot_identity_parts(old)
    b, _, bright = lot_identity_parts(new)
    return (not a or not b or a == b) and (not aright or not bright or aright == bright)


def identity_check(row, checks, identity_checks, siblings):
    key, url = lot_identity(row), lot_url(row)
    exact = identity_checks.get(key)
    if isinstance(exact, dict):
        return exact
    fallback = checks.get(url) or {}
    # An EFRSB message can include uncollected siblings; URL-level proof is
    # never per-lot evidence unless the source explicitly closes the whole.
    if shared_url(row) or len(siblings.get(url, ())) > 1:
        return fallback if fallback.get("whole_procedure") is True else {}
    return fallback


def expected_lots(known: dict[str, Any]) -> list[dict[str, Any]]:
    from auction_search.krt_tenders import public_tender_lots

    by_identity: dict[str, dict[str, Any]] = {}
    for slug, entry in known.items():
        for lot in public_tender_lots((entry or {}).get("lots") or []):
            url = lot_url(lot)
            if not url or (deadline_moment(lot.get("deadline")) is not None and not deadline_is_current(lot.get("deadline"))):
                continue
            row = by_identity.setdefault(lot_identity(lot), {**lot, "url": url, "slugs": [],
                                         "last_verified_at": lot.get("last_verified_at")})
            if slug not in row["slugs"]:
                row["slugs"].append(slug)
    return list(by_identity.values())


def reconcile(expected: list[dict[str, Any]], collected: list[dict[str, Any]],
              checks: dict[str, Any], *, source: str = "all", identity_checks=None) -> dict[str, Any]:
    actual = {lot_identity(row): row for row in collected if lot_identity(row)}
    checks = {lot_url_key(str(url)): check for url, check in checks.items()}
    identity_checks = identity_checks or {}
    siblings = sibling_keys([*expected, *collected])
    rows = []
    for old in expected:
        url = lot_url(old)
        lot = actual.get(lot_identity(old))
        if lot is None:
            candidates = [row for row in collected if legacy_alias_safe(old, row, siblings)]
            if len(candidates) == 1:
                lot = candidates[0]
        check = identity_check(old, checks, identity_checks, siblings)
        observed = check.get("last_observed_at")
        if type(observed) in (float, int) and observed < (old.get("last_verified_at") or 0):
            check = {}
        state, reason = check.get("state", "unread"), check.get("reason", "")
        if check.get("confirmed_exclusion") is True and lot is None:
            state, reason = "excluded", reason or "Подтверждённое завершение этого лота"
        elif lot is not None and lot.get("verification_state") == "stale":
            state, reason = "unread", "Показана сохранённая карточка; актуальность не подтверждена"
        elif lot is not None:
            if lot.get("main_selection", True):
                state, reason = "included", "Есть в основной подборке"
            else:
                state = "excluded"
                reason = "; ".join((lot.get("quality") or {}).get("reasons") or
                                   (lot.get("screening") or {}).get("exclusion_reasons") or
                                   ["Не прошёл условия основной подборки"])
        elif state == "collected":
            state = "excluded"
            reason = "Карточка прочитана, но не прошла условия основной подборки"
        elif not reason:
            reason = ("Карточка не прочитана в выбранном наборе источников"
                      if source not in {"all", "roseltorg", "ros"}
                      else "Карточка не прочитана в этом сборе; актуальность не подтверждена")
        rows.append({"url": url, "name": old.get("address") or old.get("title") or url,
                     "source_platform": old.get("source_platform") or "", "external_lot_id": old.get("external_lot_id") or "",
                     "lot_kind": old.get("lot_kind") or "",
                     "slugs": old["slugs"], "saved_deadline": old.get("deadline"),
                     "last_verified_at": old.get("last_verified_at"),
                     "state": state, "reason": reason})
    return {"expected": len(rows), "included": sum(r["state"] == "included" for r in rows),
            "rows": rows}
