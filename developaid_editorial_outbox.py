"""Opt-in weekly editorial delivery; public, signed GitHub data only.

This module deliberately does not create an HTTP route, run a second worker,
read a private Page, or handle any Telegram credential.  Caller is the existing
bot's notification loop on its Telegram-owning host.  The branch is NOT an
inbox for arbitrary contributors: owner must independently approve public
staging and restrict writers, and GitHub must verify the allowed committer.
If the connector cannot produce a verified signed commit, delivery is disabled.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import sqlite3
import stat
import struct
import urllib.error
import urllib.request
import urllib.parse
import ipaddress
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from zoneinfo import ZoneInfo

_CHANNEL = "@developaid"
_BOT = "developaid_bot"
_REPO = "warstyle-plato/plato"
_BRANCH = "developaid/editorial-outbox"
_BRANCH_URL = f"https://api.github.com/repos/{_REPO}/branches/developaid%2Feditorial-outbox"
_COMMIT_URL = f"https://api.github.com/repos/{_REPO}/commits/"
_RAW_URL = f"https://raw.githubusercontent.com/{_REPO}/"
_MANIFEST_PATH = "editorial-outbox/manifest.json"
_PNG_PATH = "editorial-outbox/summary.png"
_TZ = ZoneInfo("Europe/Moscow")
_GIT_SHA = re.compile(r"[0-9a-f]{40}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:\[bot\])?")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MAX_MANIFEST = 64 * 1024
_MAX_METADATA = 128 * 1024
_MAX_PNG = 8 * 1024 * 1024
_MAX_TEXT_UNITS = 11700
_PERSISTENT_DIR = Path("/opt/render/project/src/data")
_LEDGER_NAME = "developaid_editorial_outbox.sqlite3"
_TEXT_PART_LIMIT = 3900
_LOG = logging.getLogger(__name__)


class Rejected(Exception):
    """Only fixed safe reason codes; never log source/server exception strings."""


@dataclass(frozen=True)
class Policy:
    trusted_committer: str
    first_issue: dt.date
    channel_id: int
    source_hosts: frozenset[str]

    @classmethod
    def from_env(cls, env: Any = os.environ) -> Policy | None:
        if env.get("DEVELOPAID_EDITORIAL_OUTBOX_ENABLED") != "1":
            return None
        # Separate acknowledgement of publication staging and the independent
        # writer-restriction verification. A public staging repo is not implied
        # by consent to publish in Telegram. No opt-in from remote data.
        if env.get("DEVELOPAID_EDITORIAL_PUBLIC_STAGING_APPROVED") != "1":
            raise Rejected("public_staging_not_approved")
        if env.get("DEVELOPAID_EDITORIAL_WRITER_POLICY_VERIFIED") != "1":
            raise Rejected("writer_policy_not_verified")
        login = env.get("DEVELOPAID_EDITORIAL_TRUSTED_COMMITTER", "")
        if not isinstance(login, str) or not _LOGIN.fullmatch(login):
            raise Rejected("trusted_committer_not_configured")
        cutoff = _date(env.get("DEVELOPAID_EDITORIAL_FIRST_ISSUE", ""))
        if cutoff.weekday() != 0:
            raise Rejected("first_issue_not_monday")
        raw_id = env.get("DEVELOPAID_EDITORIAL_CHANNEL_ID", "")
        if not isinstance(raw_id, str) or not re.fullmatch(r"-100[0-9]{4,15}", raw_id):
            raise Rejected("telegram_numeric_channel_not_verified")
        # Operator-approved primary-source host list, exact hosts only, no wildcards.
        host_data = env.get("DEVELOPAID_EDITORIAL_ALLOWED_SOURCE_HOSTS", "")
        if not isinstance(host_data, str) or len(host_data) > 4000:
            raise Rejected("source_hosts_not_configured")
        try:
            hosts = frozenset(h.strip().lower().encode("idna").decode("ascii") for h in host_data.split(",") if h.strip())
        except UnicodeError:
            raise Rejected("source_hosts_not_configured") from None
        if not 1 <= len(hosts) <= 64 or any(not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", h) for h in hosts):
            raise Rejected("source_hosts_not_configured")
        return cls(login.lower(), cutoff, int(raw_id), hosts)


class Transport(Protocol):
    def get(self, url: str, max_bytes: int) -> bytes: ...


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class PublicGitHub:
    """Bounded HTTPS GET, no redirects, no secrets, no arbitrary destinations."""
    def __init__(self) -> None:
        self.opener = urllib.request.build_opener(_NoRedirect())

    def get(self, url: str, max_bytes: int) -> bytes:
        # All URLs are built internally. Defend at the transport boundary too.
        if not (url == _BRANCH_URL or re.fullmatch(re.escape(_COMMIT_URL) + r"[0-9a-f]{40}", url)
                or re.fullmatch(re.escape(_RAW_URL) + r"[0-9a-f]{40}/(?:editorial-outbox/manifest\.json|editorial-outbox/summary\.png)", url)):
            raise Rejected("unexpected_fetch_destination")
        try:
            request = urllib.request.Request(url, headers={
                "User-Agent": "DevelopAid-editorial-outbox/1",
                "Accept": "application/vnd.github+json" if url.startswith("https://api.github.com/") else "application/octet-stream",
                "Accept-Encoding": "identity",
            })
            with self.opener.open(request, timeout=15) as response:
                if response.status != 200 or response.geturl() != url:
                    raise Rejected("unexpected_github_response")
                declared = response.headers.get("Content-Length")
                if declared is not None and (not declared.isdecimal() or int(declared) > max_bytes):
                    raise Rejected("github_response_too_large")
                data = response.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise Rejected("github_response_too_large")
            return data
        except Rejected:
            raise
        except Exception:
            raise Rejected("github_unavailable") from None


def _get(transport: Transport, url: str, limit: int) -> bytes:
    try:
        raw = transport.get(url, limit)
    except Rejected:
        raise
    except Exception:
        raise Rejected("github_unavailable") from None
    if not isinstance(raw, bytes) or len(raw) > limit:
        raise Rejected("github_response_too_large")
    return raw


def _unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = {}
    for key, value in items:
        if key in obj:
            raise Rejected("duplicate_json_key")
        obj[key] = value
    return obj


def _json(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(Rejected("nonfinite_json")))
    except Rejected:
        raise
    except (ValueError, RecursionError, UnicodeError):
        raise Rejected("invalid_json") from None
    if not isinstance(value, dict):
        raise Rejected("invalid_json_object")
    return value


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _date(value: Any) -> dt.date:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise Rejected("invalid_date")
    try:
        return dt.date.fromisoformat(value)
    except ValueError:
        raise Rejected("invalid_date") from None


def _head(transport: Transport, policy: Policy) -> str:
    branch = _json(_get(transport, _BRANCH_URL, _MAX_METADATA))
    sha = _as_dict(branch.get("commit")).get("sha")
    if branch.get("name") != _BRANCH or branch.get("protected") is not True:
        raise Rejected("branch_not_protected")
    if not isinstance(sha, str) or not _GIT_SHA.fullmatch(sha):
        raise Rejected("invalid_head")
    # Branch protection alone does NOT prove publisher identity.  Check actual
    # GitHub signature verification and the linked committer, not the author
    # field (author attribution can be spoofed). Require explicit owner policy
    # acknowledgement above as an additional independent gate.
    commit = _json(_get(transport, _COMMIT_URL + sha, _MAX_METADATA))
    verification = _as_dict(_as_dict(commit.get("commit")).get("verification"))
    committer = _as_dict(commit.get("committer")).get("login")
    if (commit.get("sha") != sha or verification.get("verified") is not True
            or verification.get("reason") != "valid"
            or not isinstance(verification.get("signature"), str) or not verification["signature"]
            or not isinstance(committer, str) or committer.lower() != policy.trusted_committer):
        raise Rejected("untrusted_commit")
    return sha


def _units(text: str) -> int:
    try:
        return len(text.encode("utf-16-le")) // 2
    except UnicodeError:
        raise Rejected("invalid_text_unicode") from None


def _parts(text: str, approved_hosts: frozenset[str]) -> tuple[str, ...]:
    if not isinstance(text, str) or not text.strip() or _units(text) > _MAX_TEXT_UNITS:
        raise Rejected("text_size")
    # No control characters except newlines/tab. Forbid direction controls
    # that could conceal links. Plain text, never Telegram HTML/Markdown.
    if any((ord(c) < 32 and c not in "\n\t") or 0x7f <= ord(c) <= 0x9f
           or ord(c) in (0x061c, 0x200e, 0x200f) or 0x202a <= ord(c) <= 0x202e
           or 0x2066 <= ord(c) <= 0x2069 for c in text):
        raise Rejected("text_control_char")
    # Source links are public HTTPS plaintext; we never follow/fetch them.
    # Do not let unexpected protocols become Telegram link actions.
    if not re.search(r"https://[^\s<>]+", text) or re.search(r"(?i)\b(?!https://)[a-z][a-z0-9+.-]*://", text):
        raise Rejected("text_source_links")
    url_pattern = r"https://[^\s<>]+"
    for match in re.finditer(url_pattern, text, re.IGNORECASE):
        url = match.group().rstrip(".,;:!?)]}\"»")
        try:
            parsed = urllib.parse.urlsplit(url)
            host = (parsed.hostname or "").rstrip(".").lower().encode("idna").decode("ascii")
            if (host not in approved_hosts or "." not in host or host.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))
                    or parsed.username is not None or parsed.password is not None or parsed.port not in (443, None)
                    or len(url) > 1600 or "\\" in url):
                raise Rejected("unsafe_source_link")
            try:
                ipaddress.ip_address(host)
            except ValueError:
                pass
            else:
                raise Rejected("unsafe_source_link")
            sensitive = {"token", "access_token", "api_key", "apikey", "key", "auth", "authorization", "code", "secret", "password", "signature", "sig", "state", "credential", "session", "sessionid", "jwt"}
            if parsed.fragment:
                raise Rejected("unsafe_source_link")
            if any(k.lower() in sensitive for k, _ in urllib.parse.parse_qsl(parsed.query, max_num_fields=100)):
                raise Rejected("unsafe_source_link")
        except (ValueError, UnicodeError):
            raise Rejected("unsafe_source_link") from None
    # Telegram may auto-link bare domains. Reject non-approved domain-like
    # tokens outside explicit links (approved brand mentions may stay plain).
    remaining_text = re.sub(url_pattern, "", text, flags=re.IGNORECASE)
    if re.search(r"(?i)\b(?:javascript|data|file|tg|mailto|tel):", remaining_text):
        raise Rejected("unsafe_source_link")
    for match in re.finditer(r"(?i)(?<![\w.-])(?:[a-z0-9а-яё-]+\.)+[a-zа-яё]{2,63}(?![\w.-])", remaining_text):
        try:
            host = match.group().lower().encode("idna").decode("ascii")
        except UnicodeError:
            raise Rejected("unsafe_source_link") from None
        if host not in approved_hosts:
            raise Rejected("unsafe_source_link")
    # Preserve text; split on newline/whitespace where possible, then scalar
    # boundaries (never across a surrogate) for Telegram's UTF-16 limit.
    remaining, result = text, []
    while remaining:
        if _units(remaining) <= _TEXT_PART_LIMIT:
            result.append(remaining)
            break
        total, last = 0, 0
        for i, c in enumerate(remaining):
            total += _units(c)
            if total > _TEXT_PART_LIMIT:
                break
            last = i + 1
        cut = max(remaining.rfind("\n", 0, last + 1), remaining.rfind(" ", 0, last + 1)) + 1
        if cut < last // 2 or cut > last:
            cut = last
        result.append(remaining[:cut])
        remaining = remaining[cut:]
    if any(not p.strip() for p in result) or len(result) > 4:
        raise Rejected("text_parts")
    return tuple(result)


@dataclass(frozen=True)
class Edition:
    issue: dt.date
    digest: str
    parts: tuple[str, ...]
    photo: bytes


def _check_png(raw: bytes) -> None:
    """Restrict PNG metadata and bounded dimensions; verify each chunk CRC."""
    if not 45 <= len(raw) <= _MAX_PNG or raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise Rejected("invalid_png")
    pos, count, saw_data, finished = 8, 0, False, False
    idat = []
    idat_closed = False
    seen = set()
    # Public chart data only; text/EXIF/private ancillary chunks rejected.
    allowed = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"pHYs", b"sRGB", b"gAMA", b"cHRM"}
    while pos < len(raw):
        if pos + 12 > len(raw) or count >= 20000:
            raise Rejected("invalid_png")
        size = struct.unpack_from(">I", raw, pos)[0]
        if size > len(raw) - pos - 12:
            raise Rejected("invalid_png")
        kind = raw[pos + 4:pos + 8]
        payload = raw[pos + 8:pos + 8 + size]
        checksum = struct.unpack_from(">I", raw, pos + 8 + size)[0]
        if kind not in allowed or zlib.crc32(kind + payload) != checksum:
            raise Rejected("invalid_png_chunk")
        if count == 0:
            if kind != b"IHDR" or size != 13:
                raise Rejected("invalid_png_header")
            width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            if (not 1 <= width <= 4096 or not 1 <= height <= 4096 or width * height > 8_000_000
                    or max(width, height) > 20 * min(width, height)
                    or depth != 8 or color not in (0, 2, 3, 4, 6)
                    or compression != 0 or filtering != 0 or interlace != 0):
                raise Rejected("png_dimensions_or_format")
        elif kind == b"IHDR":
            raise Rejected("invalid_png_header")
        elif kind == b"IDAT":
            if idat_closed:
                raise Rejected("invalid_png_data_order")
            saw_data = saw_data or size > 0
            idat.append(payload)
        elif kind == b"IEND":
            if size or not saw_data or pos + 12 != len(raw):
                raise Rejected("invalid_png_end")
            finished = True
        if kind != b"IDAT":
            if kind in seen:
                raise Rejected("duplicate_png_chunk")
            seen.add(kind)
            if saw_data:
                idat_closed = True
        pos += 12 + size
        count += 1
    if not finished or (color == 3 and b"PLTE" not in seen):
        raise Rejected("invalid_png_end")
    # Confirm real DEFLATE data without unbounded expansion. Noninterlaced,
    # 8-bit color rows have a known exact byte length incl. one filter byte/row.
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    stride = width * channels + 1
    expected = height * stride
    try:
        decompressor = zlib.decompressobj()
        pixels = decompressor.decompress(b"".join(idat), expected + 1)
        if (len(pixels) != expected or not decompressor.eof or decompressor.unconsumed_tail
                or decompressor.unused_data or any(pixels[i] > 4 for i in range(0, expected, stride))):
            raise Rejected("invalid_png_pixels")
    except zlib.error:
        raise Rejected("invalid_png_pixels") from None


def _edition(transport: Transport, sha: str, policy: Policy, today: dt.date) -> Edition:
    root = _RAW_URL + sha + "/"
    manifest_raw = _get(transport, root + _MANIFEST_PATH, _MAX_MANIFEST)
    manifest = _json(manifest_raw)
    if (set(manifest) != {"version", "issue_date", "period_start", "period_end", "text", "photo_sha256"}
            or type(manifest["version"]) is not int or manifest["version"] != 1):
        raise Rejected("manifest_schema")
    issue, start, end = (_date(manifest[k]) for k in ("issue_date", "period_start", "period_end"))
    current_monday = today - dt.timedelta(days=today.weekday())
    if issue != current_monday or issue < policy.first_issue:
        raise Rejected("issue_not_current_or_before_cutoff")
    if end not in (issue, issue - dt.timedelta(days=1)) or start != end - dt.timedelta(days=6):
        raise Rejected("period_not_week")
    parts = _parts(manifest["text"], policy.source_hosts)
    sha256 = manifest["photo_sha256"]
    if not isinstance(sha256, str) or not _SHA256.fullmatch(sha256):
        raise Rejected("photo_hash_schema")
    photo = _get(transport, root + _PNG_PATH, _MAX_PNG)
    if hashlib.sha256(photo).hexdigest() != sha256:
        raise Rejected("photo_hash_mismatch")
    _check_png(photo)
    return Edition(issue, hashlib.sha256(manifest_raw).hexdigest(), parts, photo)


def _channel_id(core: Any, expected_id: int) -> int:
    try:
        me = _as_dict(core._telegram_api("getMe"))
        chat = _as_dict(core._telegram_api("getChat", {"chat_id": _CHANNEL}))
        uid, cid = me.get("id"), chat.get("id")
        if (me.get("is_bot") is not True or str(me.get("username", "")).lower() != _BOT
                or type(uid) is not int or uid <= 0 or type(cid) is not int or cid != expected_id
                or chat.get("type") != "channel" or str(chat.get("username", "")).lower() != _CHANNEL[1:]):
            raise Rejected("unexpected_telegram_identity")
        membership = _as_dict(core._telegram_api("getChatMember", {"chat_id": cid, "user_id": uid}))
        if (membership.get("status") != "administrator" or membership.get("can_post_messages") is not True
                or _as_dict(membership.get("user")).get("id") != uid):
            raise Rejected("telegram_post_not_authorized")
        return cid
    except Rejected:
        raise
    except Exception:
        raise Rejected("telegram_identity_unavailable") from None


_SCHEMA = """
    CREATE TABLE editorial_editions (
        issue TEXT PRIMARY KEY, digest TEXT NOT NULL, channel_id INTEGER NOT NULL,
        total_parts INTEGER NOT NULL, commit_sha TEXT NOT NULL
    );
    CREATE TABLE editorial_parts (
        issue TEXT NOT NULL, part INTEGER NOT NULL, state TEXT NOT NULL,
        message_id INTEGER, PRIMARY KEY(issue, part)
    );
    CREATE TABLE editorial_target (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), channel_id INTEGER NOT NULL
    );
    CREATE TABLE editorial_schema (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), version INTEGER NOT NULL
    );
    INSERT INTO editorial_schema VALUES(1,1);
"""


def initialize_ledger_once(path: Path) -> None:
    """Explicit, offline operator initialization, never called during delivery.

    Use O_EXCL and never erase or recreate a lost ledger automatically. A file
    left by incomplete initialization is not considered initialized. Restore
    from trusted backup/reconcile channel history rather than resetting it.
    """
    if not path.is_absolute() or not path.parent.is_dir():
        raise Rejected("persistent_ledger_path_invalid")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None)
    try:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=FULL")
        db.executescript("BEGIN IMMEDIATE;" + _SCHEMA + "COMMIT;")
    finally:
        db.close()


def content_hash(text: str) -> str:
    import unicodedata
    normalized = " ".join(unicodedata.normalize("NFC", text).split())
    return hashlib.sha256(normalized.encode()).hexdigest()


def check_content(db, digest, kind, *, reserve):
    """Called under BEGIN IMMEDIATE. No changes to prior edition receipts."""
    if reserve:
        db.execute("CREATE TABLE IF NOT EXISTS editorial_content "
                   "(digest TEXT PRIMARY KEY, kind TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO editorial_content VALUES(?,?)", (digest, kind))
    elif not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='editorial_content'").fetchone():
        return
    row = db.execute("SELECT kind FROM editorial_content WHERE digest=?", (digest,)).fetchone()
    if row and row != (kind,):
        raise Rejected("duplicate_across_editions")


class Ledger:
    """Persistent at-most-once claims. No automatic retry of attempted parts."""
    def __init__(self, path: Path) -> None:
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise Rejected("persistent_ledger_invalid")
            self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None)
        except (FileNotFoundError, OSError, sqlite3.Error):
            raise Rejected("persistent_ledger_missing_or_unopenable") from None
        try:
            self.db.execute("PRAGMA synchronous=FULL")
            version = self.db.execute("SELECT version FROM editorial_schema WHERE singleton=1").fetchall()
            if version != [(1,)]:
                raise Rejected("persistent_ledger_invalid")
            # Detect partially lost/altered schema without recreating tables.
            for table, columns in (("editorial_editions", "issue,digest,channel_id,total_parts,commit_sha"),
                                   ("editorial_parts", "issue,part,state,message_id"),
                                   ("editorial_target", "singleton,channel_id")):
                self.db.execute(f"SELECT {columns} FROM {table} LIMIT 0")
        except (Rejected, sqlite3.Error):
            self.db.close()
            raise Rejected("persistent_ledger_invalid") from None

    def close(self) -> None:
        self.db.close()

    def initialize(self, edition: Edition, channel_id: int, sha: str) -> None:
        key = edition.issue.isoformat()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            check_content(self.db, content_hash("".join(edition.parts)), "weekly", reserve=True)
            # Pin numeric Telegram channel across issues; never silently send to
            # a different channel later if username ownership changes.
            self.db.execute("INSERT OR IGNORE INTO editorial_target VALUES(1, ?)", (channel_id,))
            target = self.db.execute("SELECT channel_id FROM editorial_target WHERE singleton=1").fetchone()
            if target != (channel_id,):
                raise Rejected("telegram_channel_changed")
            self.db.execute("INSERT OR IGNORE INTO editorial_editions VALUES(?,?,?,?,?)",
                            (key, edition.digest, channel_id, len(edition.parts) + 1, sha))
            stored = self.db.execute("SELECT digest,channel_id,total_parts FROM editorial_editions WHERE issue=?", (key,)).fetchone()
            if stored != (edition.digest, channel_id, len(edition.parts) + 1):
                raise Rejected("edition_revision_requires_review")
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def claim(self, issue: str, part: int) -> str:
        # Atomically write the ambiguous state BEFORE crossing network boundary.
        # Concurrent workers cannot send the same message; crash after claim
        # also blocks blind retry. Never log the user content or raw errors.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT state FROM editorial_parts WHERE issue=? AND part=?", (issue, part)).fetchone()
            if row:
                status = row[0]
            else:
                self.db.execute("INSERT INTO editorial_parts VALUES(?,?, 'attempted', NULL)", (issue, part))
                status = "claimed"
            self.db.execute("COMMIT")
            return status
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def confirm(self, issue: str, part: int, result: Any, cid: int) -> None:
        result = _as_dict(result)
        message_id = result.get("message_id")
        if (type(message_id) is not int or message_id <= 0
                or _as_dict(result.get("chat")).get("id") != cid
                or _as_dict(result.get("chat")).get("type") != "channel"):
            raise Rejected("telegram_delivery_unconfirmed")
        changed = self.db.execute("UPDATE editorial_parts SET state='sent',message_id=? WHERE issue=? AND part=? AND state='attempted'",
                                  (message_id, issue, part)).rowcount
        if changed != 1:
            raise Rejected("ledger_confirmation_failed")


def _configured_ledger_path(env: Any) -> Path:
    raw = env.get("DEVELOPAID_EDITORIAL_LEDGER_PATH", "")
    if not isinstance(raw, str) or not raw:
        raise Rejected("persistent_ledger_not_configured")
    path = Path(raw)
    expected = _PERSISTENT_DIR / _LEDGER_NAME
    if (not path.is_absolute() or path != expected or not _PERSISTENT_DIR.is_dir()
            or _PERSISTENT_DIR.resolve() != _PERSISTENT_DIR or path.is_symlink()):
        raise Rejected("persistent_ledger_path_invalid")
    return path


def deliver_editorial_outbox(core: Any, ledger_path: Path | None = None, *, transport: Transport | None = None,
                              now: dt.datetime | None = None, env: Any = os.environ) -> str:
    """One poll. Return constant status for operational diagnostics (no secrets).

    Failure modes deliberately stop delivery. Any ambiguous write remains
    attempted until operator reconciliation against actual channel history;
    never automatically reset/delete its row. One immutable edition a week.
    """
    ledger = None
    try:
        policy = Policy.from_env(env)
        if policy is None:
            return "disabled"
        if ledger_path is None:
            ledger_path = _configured_ledger_path(env)
        if not core._telegram_token() or not core._telegram_webhook_enabled():
            return "wrong_telegram_host"
        ledger = Ledger(ledger_path)
        current = now or dt.datetime.now(_TZ)
        if current.tzinfo is None:
            raise Rejected("timezone_required")
        today = current.astimezone(_TZ).date()
        transport = transport or PublicGitHub()
        sha = _head(transport, policy)
        edition = _edition(transport, sha, policy, today)
        channel_id = _channel_id(core, policy.channel_id)
        ledger.initialize(edition, channel_id, sha)
        # Chart first, then text. Each separately confirmed message ID. If an
        # earlier part is ambiguous, don't send any subsequent parts.
        issue = edition.issue.isoformat()
        for index in range(len(edition.parts) + 1):
            claim = ledger.claim(issue, index)
            if claim == "sent":
                continue
            if claim != "claimed":
                return "delivery_awaiting_reconciliation"
            try:
                if index == 0:
                    result = core._telegram_send_photo_bytes(channel_id, edition.photo, "developaid-summary.png",
                                                            "DevelopAid · " + issue)
                else:
                    result = core._telegram_api("sendMessage", {"chat_id": channel_id,
                        "text": edition.parts[index - 1], "disable_web_page_preview": True})
                ledger.confirm(issue, index, result, channel_id)
            except Exception:
                # Even explicit network/API exceptions may be ambiguous;
                # never retry behind the operator's back. No exception str.
                return "delivery_awaiting_reconciliation"
        return "confirmed"
    except Rejected as exc:
        _LOG.info("Editorial outbox not sent: %s", str(exc))
        return str(exc)
    except Exception:
        _LOG.warning("Editorial outbox stopped: internal_error")
        return "internal_error"
    finally:
        if ledger is not None:
            ledger.close()
