"""Last-known catalogue scoped to the exact source/filter request.

Persistence is only a fallback. A missing row is not a fresh finding, and an
older scan may not overwrite newer evidence. Only explicit terminal evidence
or a parsed expired deadline removes a remembered row.
"""
from pathlib import Path
import fcntl
import json
import os
import tempfile
import time
from .krt_reconciliation import lot_url_key
from .parsing import deadline_moment


def _url(row):
    return lot_url_key(str((row.get("source") or {}).get("lot_url") or row.get("url") or ""))


def identity(row):
    from .classifier import maip_right
    source = row.get("source") or {}
    platform = str(source.get("platform") or "")
    external = str(source.get("external_lot_id") or "")
    right = "maip" if maip_right(row.get("title") or "") else str(row.get("lot_kind") or "")
    if platform and external:
        # EFRSB messages may describe several independent lot numbers.
        ident = _url(row) if platform == "roseltorg" else external
        return json.dumps([platform, ident, right], ensure_ascii=False, separators=(",", ":"))
    return _url(row)


def _key(row):
    return identity(row)


def stale(row):
    return {**row, "verification_state": "stale", "last_known_status": row.get("last_known_status") or row.get("status"),
            "status": "Актуальность не подтверждена", "main_selection": False}


def merge(root, source, noise, fresh, checks, *, at, now=None, identity_checks=None):
    # No network access. Caller validates source before selecting this key.
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    key = str(source).strip().lower()
    if key not in {"all", "lot_online", "rad", "lot-online", "roseltorg", "ros", "investmoscow", "moscow", "city", "torgi", "torgi_gov", "etp_gpb", "etpgpb", "gpb", "etp_rf", "etprf", "sberbank_ast", "sberbank", "sber", "sberbank-ast", "nistp", "nis", "efrsb", "fedresurs"}:
        raise ValueError("unsupported catalogue source")
    path = root / f"catalogue_{key}_{int(noise)}.json"
    now = time.time() if now is None else now
    with path.with_suffix(".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("schema") != 1:
                saved = {}
        except (OSError, ValueError, TypeError, AttributeError):
            saved = {}
        old = {_key(row): row for row in saved.get("lots", []) if _key(row)}
        exclusions = saved.get("exclusions") or {}
        # An error/older response cannot turn existing stored rows into fresh ones.
        if at < float(saved.get("at") or 0):
            return [stale(row) for row in old.values() if not _expired(row, now)]
        # Record failed/empty scans too so a late earlier response cannot
        # supersede the failed newer check.
        new = {_key(row): (stale(row) if row.get("verification_state") == "stale" else
                           {**row, "verification_state": "verified",
                            "last_verified_at": row.get("last_verified_at") or at})
               for row in (fresh or []) if _key(row)}
        by_url = {lot_url_key(url): check for url, check in checks.items()}
        identity_checks = identity_checks or {}
        siblings = {}
        for ident, row in {**old, **new}.items():
            siblings.setdefault(_url(row), set()).add(ident)
        merged = {}
        for ident, row in old.items():
            if ident in new:
                continue
            url = _url(row)
            # Never apply URL-level evidence to one of multiple distinct
            # lots. EFRSB message URLs can encode siblings not yet collected.
            shared = len(siblings.get(url, ())) > 1 or (row.get("source") or {}).get("platform") == "efrsb"
            url_check = by_url.get(url) or {}
            check = identity_checks.get(ident) or (url_check if not shared or url_check.get("whole_procedure") is True else {})
            if float(check.get("last_observed_at") or at) < float(row.get("last_verified_at") or 0):
                check = {}
            if _expired(row, now) or check.get("confirmed_exclusion") is True or (not noise and check.get("state") == "excluded" and check.get("selection_check") is True):
                exclusions[ident] = max(float(exclusions.get(ident) or 0), float(check.get("last_observed_at") or at))
                continue
            merged[ident] = stale(row)
        for ident, row in new.items():
            prior = old.get(ident) or {}
            observed = row.get("last_verified_at") or 0
            if (prior.get("last_verified_at") or 0) > observed:
                row = stale(prior)
            if not _expired(row, now) and (row.get("last_verified_at") or 0) > float(exclusions.get(ident) or 0):
                merged[ident] = row
                exclusions.pop(ident, None)
            elif not _expired(row, now) and ident not in exclusions and row.get("verification_state") == "stale":
                merged[ident] = row
        # Preserve deterministic fresh-first order, age and exact source scope.
        rows = [r for r in merged.values() if r["verification_state"] == "verified"] + [r for r in merged.values() if r["verification_state"] != "verified"]
        fd, temp = tempfile.mkstemp(dir=root, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"schema": 1, "at": at, "lots": rows, "exclusions": exclusions}, handle, ensure_ascii=False)
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        return rows


def _expired(row, now):
    due = deadline_moment(row.get("application_deadline"))
    return due is not None and due.timestamp() < now
