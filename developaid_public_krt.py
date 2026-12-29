"""Opt-in public KRT delivery; consumes the existing bot's taken announcements.

The outbox is separate from the personal audience. A Telegram request can
succeed even when its response is lost, so an attempt is recorded *before*
the HTTP call; uncertain attempts are never retried automatically.
"""
from __future__ import annotations

import fcntl
import hashlib
import html
import json
import logging
import os
import re
import sqlite3
import stat
import time
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from auction_search import parsing

BOT = "developaid_bot"
CHANNEL = "developaid"
FLAG = "DEVELOPAID_PUBLIC_KRT_ENABLED"
CUTOFF = "DEVELOPAID_PUBLIC_KRT_NOT_BEFORE"
LEDGER = "DEVELOPAID_PUBLIC_KRT_LEDGER"
MOUNT = "DEVELOPAID_PUBLIC_KRT_MOUNT"
MAX_AGE = 48 * 3600
MAX_ROWS = 8
MAX_UTF16 = 3500
logger = logging.getLogger("developaid.public_krt")

_SCHEMA = """
CREATE TABLE config (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    cutoff INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    retry_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    seen_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    line TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('pending','attempted','sent','ambiguous','rejected','expired')),
    message_id INTEGER,
    changed_at INTEGER NOT NULL
);
"""


def _stamp(value: Any) -> int:
    if type(value) is int:
        return value if 0 < value < 10**10 else 0
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,9}", value):
        return int(value)
    return 0


def _safe_file(path: Path) -> bool:
    info = path.lstat()
    return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
            and not info.st_mode & 0o077)


def _mount_available(path: Path, mount: Path) -> bool:
    # Render's root filesystem is ephemeral. Require an explicit, separate
    # local volume, confirmed by its Linux mount table (not an arbitrary directory).
    # The operator must also verify the actual service's persistent-disk setting.
    if (not path.is_absolute() or not mount.is_absolute() or mount == Path("/")
            or mount.resolve() != mount or path.parent.resolve() != path.parent
            or not path.is_relative_to(mount) or path == mount):
        return False
    try:
        for line in Path("/proc/self/mountinfo").read_text().splitlines():
            left, right = line.split(" - ", 1)
            fields = left.split()
            target = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), fields[4])
            if target == str(mount) and right.split()[0] in {"ext4", "xfs", "btrfs"}:
                return True
    except (OSError, ValueError, IndexError):
        pass
    return False


def initialize(path: Path, cutoff: int, channel_id: int, mount: Path) -> None:
    """One-time operator step on a verified persistent, private mount.

    No automatic database creation during delivery: a lost volume must not
    silently reset deduplication. Never replace a previous ledger.
    """
    if (not _mount_available(path, mount) or not path.parent.is_dir()
            or not _stamp(cutoff) or type(channel_id) is not int or channel_id >= 0):
        raise ValueError("Invalid public KRT ledger mount/path/cutoff/channel")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    try:
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(_SCHEMA)
            db.execute("INSERT INTO config(singleton,cutoff,channel_id) VALUES(1,?,?)",
                       (cutoff, channel_id))
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _connect(path: Path) -> sqlite3.Connection:
    if not path.is_absolute() or not _safe_file(path):
        raise ValueError("Public KRT ledger is not a private regular file")
    db = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=5)
    db.execute("PRAGMA synchronous=FULL")
    return db


def _source(url: Any, kind: str) -> str:
    """Allow only exact public document/card routes found in the source adapters."""
    if not isinstance(url, str) or not url or len(url) > 400:
        return ""
    if not url.isascii() or any(ch.isspace() or ord(ch) < 33 for ch in url):
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.netloc.lower() != host
                or parts.fragment or parts.username or parts.password or parts.port is not None
                or "\\" in url or "%" in parts.path):
            return ""
    except ValueError:
        return ""
    path = parts.path.rstrip("/")
    if kind == "site":
        if (host in {"api.krt.mos.ru", "krt.mos.ru"}
                and re.fullmatch(r"/projects/[a-zA-Z0-9_-]{2,180}", path)
                and not parts.query):
            return urlunsplit(("https", "api.krt.mos.ru", path, "", ""))
    elif kind == "decision":
        if (host in {"mos.ru", "www.mos.ru"} and not parts.query
                and re.fullmatch(r"/(?:dgi|dipp|dgp)/documents/view/[0-9]{4,20}", path)):
            return urlunsplit(("https", "www.mos.ru", path + "/", "", ""))
    elif kind == "tender":
        if (host in {"www.roseltorg.ru", "roseltorg.ru"} and not parts.query
                and re.fullmatch(r"/procedure/[a-zA-Z0-9_-]{3,80}(?:/[0-9]{1,10})?", path)):
            return urlunsplit(("https", "www.roseltorg.ru", path, "", ""))
        if (host == "torgi.gov.ru" and not parts.query
                and re.fullmatch(r"/new/public/lots/lot/[0-9]{4,60}", path)):
            return urlunsplit(("https", host, path, "", ""))
        if host == "catalog.lot-online.ru" and path == "/index.php":
            # The public RAD card uses only these two query keys; never forward
            # session, auth, personal-area, tracking or other query parameters.
            query = parse_qs(parts.query, keep_blank_values=True)
            ident = query.get("product_id")
            if (set(query) == {"dispatch", "product_id"}
                    and query.get("dispatch") == ["products.view"]
                    and ident and len(ident) == 1 and re.fullmatch(r"[0-9]{1,20}", ident[0])):
                return urlunsplit(("https", host, path, urlencode({
                    "dispatch": "products.view", "product_id": ident[0]}), ""))
    return ""


def _name(raw: Any) -> str:
    if not isinstance(raw, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return ""
    name = " ".join(raw.split())
    if not name or len(name) > 180 or re.search(r"https?://|www\.|@", name, re.I):
        return ""
    return name


def _event(record: Any, cutoff: int, now: int) -> tuple[str, int, int, str] | None:
    if not isinstance(record, dict):
        return None
    kind, slug = record.get("kind"), record.get("slug")
    seen = _stamp(record.get("seen_at"))
    if (kind not in ("site", "decision", "tender") or not isinstance(slug, str)
            or not re.fullmatch(r"(?:[a-zA-Z0-9_-]{2,180}|decision:[0-9]{4,20})", slug)
            or not seen or seen < cutoff or not now - MAX_AGE <= seen <= now):
        return None
    # Core explicitly marks names and catalogue provenance sourced only from
    # the official rows; never use other fields (reports, accounts, chat IDs).
    public = record.get("public_krt")
    if not isinstance(public, dict):
        return None
    name = _name(public.get("name"))
    site_kind = "decision" if slug.startswith("decision:") else "site"
    site_url = _source(public.get("source_url"), site_kind)
    if not name or not site_url:
        return None
    # For catalogue cards ensure the public URL and slug are the same entity.
    if site_kind == "site" and not site_url.endswith("/projects/" + slug):
        return None
    if site_kind == "decision" and not site_url.rstrip("/").endswith("/" + slug[9:]):
        return None
    expires = seen + MAX_AGE
    if kind == "site" and site_kind == "decision":
        # A site without a catalogue card is the city's draft decision; never
        # describe an old document newly discovered in the archive as news.
        kind = "decision"
        source = site_url
        publication = _stamp(public.get("published_at"))
    elif kind == "decision":
        source = _source(record.get("url"), kind)
        publication = _stamp(record.get("published_at"))
    elif kind == "site":
        source = site_url
    else:
        source = _source(record.get("url"), kind)
    if not source:
        return None
    if kind == "decision":
        if not publication or publication < cutoff or not now - MAX_AGE <= publication <= now:
            return None
        expires = min(expires, publication + MAX_AGE)
        label = "Опубликован проект решения о КРТ"
        detail = " — опубликован " + parsing.stamp_day(publication)
    elif kind == "tender":
        raw_deadline = record.get("deadline")
        if not isinstance(raw_deadline, str) or len(raw_deadline) > 100:
            return None
        moment = parsing.deadline_moment(raw_deadline)
        if moment is None or moment.timestamp() <= now:
            return None
        expires = min(expires, int(moment.timestamp()))
        label = "Обнаружен лот КРТ; открыт приём заявок"
        detail = " — заявки до " + parsing.deadline_label(raw_deadline)
    else:
        label = "Новая карточка в каталоге КРТ"
        detail = ""
    if expires <= now:
        return None
    # Site slug remains deduplicated even if the private watcher forgets a row
    # and it reappears. For documents/lots use canonical public source identity
    # rather than a discovery timestamp or a site alias that would change on
    # replay. A document or lot linked to two cards is still one announcement.
    key = kind + "|" + (slug if kind == "site" else source)
    event_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
    line = (f"<b>{label}</b>\n{html.escape(name)}{html.escape(detail)}\n"
            f'<a href="{html.escape(source, quote=True)}">Первоисточник</a>')
    return event_id, seen, expires, line


def _stage(db: sqlite3.Connection, records: list[dict], cutoff: int, now: int) -> tuple[int, int]:
    with db:
        db.execute("BEGIN IMMEDIATE")
        stored = db.execute("SELECT cutoff FROM config WHERE singleton=1").fetchone()
        if not stored or cutoff < stored[0]:
            raise ValueError("Public KRT cutoff cannot move backwards")
        if cutoff > stored[0]:
            db.execute("UPDATE config SET cutoff=? WHERE singleton=1", (cutoff,))
        db.execute("UPDATE events SET status='expired',changed_at=? WHERE status='pending' "
                   "AND (seen_at<? OR expires_at<=?)", (now, cutoff, now))
        inserted = skipped = 0
        for record in records:
            try:
                event = _event(record, cutoff, now)
            except (TypeError, ValueError, OverflowError, UnicodeError):
                event = None
            if event is None:
                skipped += 1
                continue
            inserted += db.execute(
                "INSERT OR IGNORE INTO events(event_id,seen_at,expires_at,line,status,changed_at) "
                "VALUES(?,?,?,?,'pending',?)", (*event, now)).rowcount
    return inserted, skipped


@contextmanager
def _sender(path: Path):
    # The Telegram request can take seconds; do not hold a SQLite transaction
    # over it. Serialize sends across the service's workers on the same mount.
    lock = path.with_name(path.name + ".send.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not info.st_mode & 0o077):
            raise ValueError("Unsafe public KRT sender lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def _identity(api) -> int:
    bot = api("getMe", {}, timeout=5)
    if (not isinstance(bot, dict) or bot.get("is_bot") is not True
            or str(bot.get("username") or "").lower() != BOT
            or type(bot.get("id")) is not int or bot["id"] <= 0):
        raise ValueError("Wrong bot")
    channel = api("getChat", {"chat_id": "@" + CHANNEL}, timeout=5)
    if (not isinstance(channel, dict) or channel.get("type") != "channel"
            or str(channel.get("username") or "").lower() != CHANNEL
            or type(channel.get("id")) is not int or channel["id"] >= 0):
        raise ValueError("Wrong channel")
    member = api("getChatMember", {"chat_id": channel["id"], "user_id": bot["id"]}, timeout=5)
    if (not isinstance(member, dict) or member.get("status") != "administrator"
            or member.get("can_post_messages") is not True
            or not isinstance(member.get("user"), dict)
            or member["user"].get("id") != bot["id"]):
        raise ValueError("Bot lacks channel posting rights")
    return channel["id"]


def _claim(db: sqlite3.Connection, channel_id: int, cutoff: int, now: int) -> tuple[list[str], str]:
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT cutoff,channel_id,retry_at FROM config WHERE singleton=1").fetchone()
        if not row or cutoff != row[0] or row[1] != channel_id:
            raise ValueError("Public KRT configuration/identity changed")
        if row[2] > now:
            return [], ""
        candidates = db.execute(
            "SELECT event_id,line FROM events WHERE status='pending' AND seen_at>=? "
            "AND expires_at>? ORDER BY seen_at,event_id LIMIT ?", (cutoff, now, MAX_ROWS)).fetchall()
        message = "<b>DevelopAid | Новости КРТ</b>"
        ids: list[str] = []
        for event_id, line in candidates:
            expanded = message + "\n\n" + line
            if len(expanded.encode("utf-16-le")) // 2 > MAX_UTF16:
                break
            ids.append(event_id)
            message = expanded
        db.executemany("UPDATE events SET status='attempted',changed_at=? WHERE event_id=?",
                       ((now, event_id) for event_id in ids))
    return ids, message


def _telegram_rejection(exc: Exception) -> tuple[str, int]:
    # The existing transport wraps an HTTPError in RuntimeError. Accept only
    # exact, parsed Telegram rejection bodies; a message substring isn't proof.
    cause = exc.__cause__
    if not isinstance(cause, HTTPError) or not isinstance(exc, RuntimeError):
        return "ambiguous", 0
    code = cause.code
    prefix = f"Telegram API: HTTP {code}: "
    detail = str(exc)
    if not detail.startswith(prefix):
        return "ambiguous", 0
    try:
        body = json.loads(detail[len(prefix):])
    except ValueError:
        return "ambiguous", 0
    if not isinstance(body, dict) or body.get("ok") is not False or body.get("error_code") != code:
        return "ambiguous", 0
    if code == 429:
        parameters = body.get("parameters")
        retry = parameters.get("retry_after") if isinstance(parameters, dict) else None
        if type(retry) is int and 0 < retry <= MAX_AGE:
            return "pending", retry
    if code in {400, 401, 403, 404}:
        return "rejected", 0
    return "ambiguous", 0


def _finish(db: sqlite3.Connection, ids: list[str], status: str, now: int,
            message_id: int | None = None, retry: int = 0) -> None:
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.executemany("UPDATE events SET status=?,message_id=?,changed_at=? "
                       "WHERE event_id=? AND status='attempted'",
                       ((status, message_id, now, ident) for ident in ids))
        if retry:
            db.execute("UPDATE config SET retry_at=max(retry_at,?) WHERE singleton=1",
                       (now + retry,))


def _settings(env: Mapping[str, str], stamp: int) -> tuple[Path, int] | None:
    if env.get(FLAG) != "1":
        return None
    cutoff = _stamp(env.get(CUTOFF))
    path = Path(env.get(LEDGER) or "")
    mount = Path(env.get(MOUNT) or "")
    if not cutoff or cutoff > stamp or not _mount_available(path, mount):
        logger.error("Public KRT: missing/invalid cutoff or persistent mount/ledger path")
        return None
    return path, cutoff


def stage(records: list[dict], env: Mapping[str, str], *, now=None) -> bool:
    """Persist only public metadata before the personal send; no network calls."""
    stamp = int((now or time.time)())
    settings = _settings(env, stamp)
    if settings is None:
        return False
    path, cutoff = settings
    try:
        with closing(_connect(path)) as db:
            inserted, skipped = _stage(db, records, cutoff, stamp)
            logger.info("Public KRT: staged=%d skipped=%d", inserted, skipped)
        return True
    except Exception:  # noqa: BLE001
        logger.error("Public KRT: ledger staging failed")
        return False


def deliver(records: list[dict], api, env: Mapping[str, str], *, now=None) -> None:
    """Stage eligible records, then send at most one bounded batch per cycle.

    No extra polling/controller. Call on the same webhook host after the
    existing private-delivery branch, with an empty list if already staged.
    """
    clock = now or time.time
    stamp = int(clock())
    if not stage(records, env, now=clock):
        return
    settings = _settings(env, stamp)
    if settings is None:
        return
    path, cutoff = settings
    try:
        with closing(_connect(path)) as db:
            with _sender(path) as acquired:
                if not acquired:
                    return
                waiting = db.execute("SELECT EXISTS(SELECT 1 FROM events "
                                     "WHERE status='pending' AND expires_at>?)", (stamp,)).fetchone()[0]
                retry_at = db.execute("SELECT retry_at FROM config WHERE singleton=1").fetchone()[0]
                if not waiting or retry_at > stamp:
                    return
                try:
                    channel_id = _identity(api)
                except Exception:  # noqa: BLE001
                    logger.warning("Public KRT: bot/channel identity or posting rights unverified")
                    return
                ids, message = _claim(db, channel_id, cutoff, int(clock()))
                if not ids:
                    return
                try:
                    result = api("sendMessage", {"chat_id": channel_id, "text": message,
                                 "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=10)
                except Exception as exc:  # noqa: BLE001
                    outcome, retry = _telegram_rejection(exc)
                    _finish(db, ids, outcome, int(clock()), retry=retry)
                    logger.warning("Public KRT: Telegram outcome=%s events=%d", outcome, len(ids))
                    return
                result_chat = result.get("chat") if isinstance(result, dict) else None
                message_id = result.get("message_id") if isinstance(result, dict) else None
                confirmed = (type(message_id) is int and message_id > 0
                             and isinstance(result_chat, dict)
                             and result_chat.get("id") == channel_id
                             and result_chat.get("type") == "channel")
                _finish(db, ids, "sent" if confirmed else "ambiguous", int(clock()),
                        message_id if confirmed else None)
                logger.info("Public KRT: confirmed=%d ambiguous=%d",
                            len(ids) if confirmed else 0, 0 if confirmed else len(ids))
    except Exception:  # noqa: BLE001
        # No raw record, traceback, API URL, exception string, or credentials.
        # If failure occurred after _claim, the committed attempt is terminal.
        logger.error("Public KRT: ledger or delivery failed")
