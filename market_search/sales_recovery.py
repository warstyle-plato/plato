"""One owner-approved Telegram Web archive. No webhook, dialogue or delivery."""
import datetime as dt
import hashlib
import hmac
from contextlib import ExitStack, nullcontext
import json
import os
import stat
from zoneinfo import ZoneInfo

from developaid_reports_cache_events import after_source_write
from . import sales_questions, sales_store, salesroom, secondary_sales

ARCHIVE = "f968e6f50794d4582419522eaa9ff649f30e02850afacf49b8e9696885c3b5dd"
PROJECT = "Кутузов Сити"


def require(ok):
    if not ok:
        raise ValueError("recovery precondition failed")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _preserve(path, raw):
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and info.st_uid == os.geteuid() and not info.st_mode & 0o077)
    else:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
    require(path.read_bytes() == raw)
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _plan(rows, records):
    added = []
    for item in records:
        day, text = item["report_date"], item["text"]
        instant = dt.datetime.fromtimestamp(item["timestamp"], ZoneInfo("Europe/Moscow"))
        require(instant.date().isoformat() == day and salesroom.is_sales_report(text)
                and salesroom._report_day({"text": text}) == day
                and salesroom.report_in_scope(text, PROJECT, PROJECT)
                and salesroom.booked_lots(text) is not None)
        row = salesroom.append_message(None, day, item["author"], text)["messages"][0]
        row["recovery_1367"] = {"archive": ARCHIVE, "message_id": item["message_id"]}
        matches = []
        for old in rows:
            require(isinstance(old["text"], str) and isinstance(old["day"], str))
            key = old.get("recovery_1367") or {}
            if (str(key.get("message_id")) == str(item["message_id"])
                    or str(old.get("message_id")) == str(item["message_id"])
                    or day in (old["day"][:10], salesroom._report_day(old))
                    or " ".join(old["text"].split()) == row["text"]):
                matches.append(old)
        if matches:
            require(matches == [row])
        else:
            added.append(row)
    # A previous atomic operation can leave either all three or none.
    require(len(added) in (0, 3))
    return added


@after_source_write(project_position=None, project_keyword=None, success=lambda r: r["added"] > 0)
def recover(raw, expected, key, grants_path):
    import developaid_management_report as management
    import site_chat_access

    require(digest(raw) == ARCHIVE)
    records = json.loads(raw)
    require(len(records) == 3 and len({r["report_date"] for r in records}) == 3
            and len({r["message_id"] for r in records}) == 3)
    chat = int(records[0]["observed_web_peer_id"])
    require(chat < 0 and all(int(r["observed_web_peer_id"]) == chat for r in records))
    with site_chat_access.locked(grants_path) if expected is not None else nullcontext():
        grants = site_chat_access.load(grants_path)
        project = site_chat_access.project(grants, key, chat, "sales:report")
        require(grants.get("_key_id") == hmac.new(
            key.encode(), b"plato-site-chat-key-generation-v1", hashlib.sha256).hexdigest())
        require(project == PROJECT)
        grant = grants[str(chat)]["grant"]
        pair = grant.get("sales_pair")
        if pair:
            require(pair == secondary_sales.config() and pair["chat_id"] == chat
                    and pair["primary"] == project and secondary_sales.available(pair)
                    and all(secondary_sales.destination(pair, r["text"]) == project for r in records))
        where = sales_store.default_dir()
        with ExitStack() as locks:
            if expected is not None:
                locks.enter_context(sales_questions.lock(where, project))
                locks.enter_context(sales_store._project_lock(where, project))
            def linked():
                return (management.sales_link(project) or {}).get("sales_project") == project
            require(linked())
            path = sales_store._path(where, project)
            require(stat.S_ISREG(path.lstat().st_mode))
            before = path.read_bytes()
            state = json.loads(before, object_pairs_hook=_unique)
            require(state["project"] == project and not state.get("broken"))
            rows = state["sources"]["salesroom"]["data"]["messages"]
            require(isinstance(rows, list))
            additions = _plan(rows, records)
            days = [dt.date.fromisoformat(row["day"]) for row in rows]
            require(days == sorted(days))
            snapshot = digest(before)
            result = dict(snapshot=snapshot, pending=len(additions), added=0)
            if expected is None or not additions:
                return result
            require(expected == snapshot)
            backup = path.with_suffix(f".1367-{snapshot}.bak")
            _preserve(backup, before)
            _preserve(path.with_suffix(f".1367-{ARCHIVE}.archive"), raw)
            require(linked() and path.read_bytes() == before)
            rows.extend(additions)
            rows.sort(key=lambda m: m["day"])
            sales_store._replace(path, state)
            return dict(snapshot=snapshot, backup=backup.name, pending=0, added=len(additions))


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result
