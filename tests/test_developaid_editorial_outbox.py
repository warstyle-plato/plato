import datetime as dt
import hashlib
import json
from pathlib import Path
import sqlite3
import struct
import tempfile
import unittest
import zlib
from unittest.mock import patch

import developaid_editorial_outbox as m

SHA = "a" * 40
DAY = dt.datetime(2026, 12, 29, 10, tzinfo=m._TZ)
CID = -10012345
ENV = {
    "DEVELOPAID_EDITORIAL_OUTBOX_ENABLED": "1",
    "DEVELOPAID_EDITORIAL_PUBLIC_STAGING_APPROVED": "1",
    "DEVELOPAID_EDITORIAL_WRITER_POLICY_VERIFIED": "1",
    "DEVELOPAID_EDITORIAL_TRUSTED_COMMITTER": "editor-app[bot]",
    "DEVELOPAID_EDITORIAL_FIRST_ISSUE": "2026-12-28",
    "DEVELOPAID_EDITORIAL_CHANNEL_ID": str(CID),
    "DEVELOPAID_EDITORIAL_ALLOWED_SOURCE_HOSTS": "cbr.ru,publication.pravo.gov.ru",
}


def chunk(kind, raw):
    return struct.pack(">I", len(raw)) + kind + raw + struct.pack(">I", zlib.crc32(kind + raw))


def png(extra=b""):
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 1, 8, 2, 0, 0, 0))
            + extra + chunk(b"IDAT", zlib.compress(b"\x00" + b"\x00" * 6)) + chunk(b"IEND", b""))


def as_json(obj):
    return json.dumps(obj, ensure_ascii=False).encode()


class Transport:
    def __init__(self):
        self.branch = {"name": m._BRANCH, "protected": True, "commit": {"sha": SHA}}
        self.commit = {"sha": SHA, "committer": {"login": "editor-app[bot]"},
                       "commit": {"verification": {"verified": True, "reason": "valid", "signature": "test-fixture-signature"}}}
        self.photo = png()
        self.manifest = {"version": 1, "issue_date": "2026-12-28", "period_start": "2026-12-21",
                         "period_end": "2026-12-27", "text": "Обзор <важно>\nhttps://cbr.ru/",
                         "photo_sha256": hashlib.sha256(self.photo).hexdigest()}
        self.calls = []
        self.override = {}

    def get(self, url, max_bytes):
        self.calls.append((url, max_bytes))
        if url in self.override:
            return self.override[url]
        if url == m._BRANCH_URL:
            return as_json(self.branch)
        if url == m._COMMIT_URL + SHA:
            return as_json(self.commit)
        if url == m._RAW_URL + SHA + "/" + m._MANIFEST_PATH:
            return as_json(self.manifest)
        if url == m._RAW_URL + SHA + "/" + m._PNG_PATH:
            return self.photo
        raise AssertionError("unexpected URL")


class Bot:
    def __init__(self):
        self.calls = []
        self.uid, self.cid = 10, CID
        self.botname, self.chatname = "DevelopAid_bot", "developaid"
        self.allow = True
        self.fail_send = None
        self.wrong_result = False
        self.webhook = True

    def _telegram_token(self):
        return "secret-never-in-logs"

    def _telegram_webhook_enabled(self):
        return self.webhook

    def _telegram_api(self, method, payload=None):
        self.calls.append((method, payload))
        if method == "getMe":
            return {"id": self.uid, "username": self.botname, "is_bot": True}
        if method == "getChat":
            assert payload == {"chat_id": m._CHANNEL}
            return {"id": self.cid, "username": self.chatname, "type": "channel"}
        if method == "getChatMember":
            assert payload == {"chat_id": self.cid, "user_id": self.uid}
            return {"user": {"id": self.uid}, "status": "administrator", "can_post_messages": self.allow}
        if method == "sendMessage":
            assert payload["chat_id"] == self.cid and "parse_mode" not in payload
            return self.result(method)
        raise AssertionError("unexpected telegram method")

    def _telegram_send_photo_bytes(self, cid, photo, filename, caption):
        assert cid == self.cid and filename == "developaid-summary.png"
        self.calls.append(("sendPhoto", (cid, photo, filename, caption)))
        return self.result("sendPhoto")

    def result(self, method):
        if self.fail_send == method:
            raise TimeoutError("sensitive secret-never-in-logs and transport error")
        if self.wrong_result:
            return {"message_id": 42, "chat": {"id": self.cid + 1, "type": "channel"}}
        return {"message_id": len(self.calls), "chat": {"id": self.cid, "type": "channel"}}

    @property
    def sends(self):
        return [c for c in self.calls if c[0] in ("sendPhoto", "sendMessage")]


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "outbox.sqlite3"
        m.initialize_ledger_once(self.path)
        self.transport, self.bot = Transport(), Bot()
        self.env = dict(ENV)

    def tearDown(self):
        self.tmp.cleanup()

    def deliver(self, now=DAY):
        return m.deliver_editorial_outbox(self.bot, self.path, transport=self.transport, env=self.env, now=now)

    def test_confirmed_and_dedup(self):
        self.assertEqual(self.deliver(), "confirmed")
        self.assertEqual([x[0] for x in self.bot.sends], ["sendPhoto", "sendMessage"])
        self.assertIn("<важно>", self.bot.sends[-1][1]["text"])
        self.assertEqual(self.deliver(), "confirmed")
        self.assertEqual(len(self.bot.sends), 2)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT state FROM editorial_parts ORDER BY part").fetchall(), [("sent",), ("sent",)])

    def test_disabled_no_network_or_disk(self):
        self.env.clear()
        self.assertEqual(self.deliver(), "disabled")
        self.assertEqual(self.transport.calls, [])
        self.assertEqual(self.bot.calls, [])
        self.assertTrue(self.path.exists())

    def test_ledger_lost_never_recreated(self):
        self.path.unlink()
        self.assertEqual(self.deliver(), "persistent_ledger_missing_or_unopenable")
        self.assertFalse(self.path.exists())
        self.assertFalse(self.transport.calls)
        self.assertFalse(self.bot.calls)

    def test_exclusive_initialization_and_corruption(self):
        with self.assertRaises(FileExistsError):
            m.initialize_ledger_once(self.path)
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TABLE editorial_parts")
        self.assertEqual(self.deliver(), "persistent_ledger_invalid")
        self.assertFalse(self.transport.calls)
        self.assertFalse(self.bot.calls)

    def test_staging_approval_required(self):
        self.env.pop("DEVELOPAID_EDITORIAL_PUBLIC_STAGING_APPROVED")
        self.assertEqual(self.deliver(), "public_staging_not_approved")
        self.assertFalse(self.transport.calls)

    def test_writer_policy_required(self):
        self.env.pop("DEVELOPAID_EDITORIAL_WRITER_POLICY_VERIFIED")
        self.assertEqual(self.deliver(), "writer_policy_not_verified")
        self.assertFalse(self.transport.calls)

    def test_path_required_and_wrong_host(self):
        self.assertEqual(m.deliver_editorial_outbox(self.bot, env=self.env), "persistent_ledger_not_configured")
        self.env["DEVELOPAID_EDITORIAL_LEDGER_PATH"] = "relative.sqlite"
        self.assertEqual(m.deliver_editorial_outbox(self.bot, env=self.env), "persistent_ledger_path_invalid")
        self.bot.webhook = False
        self.assertEqual(self.deliver(), "wrong_telegram_host")
        self.assertFalse(self.transport.calls)

    def test_unprotected_branch_denied(self):
        self.transport.branch["protected"] = False
        self.assertEqual(self.deliver(), "branch_not_protected")
        self.assertFalse(self.bot.calls)

    def test_unsigned_commit_denied(self):
        self.transport.commit["commit"]["verification"]["verified"] = False
        self.assertEqual(self.deliver(), "untrusted_commit")
        self.assertFalse(self.bot.calls)

    def test_author_does_not_establish_trust(self):
        self.transport.commit["committer"]["login"] = "somebody"
        self.transport.commit["author"] = {"login": "editor-app[bot]"}
        self.assertEqual(self.deliver(), "untrusted_commit")
        self.assertFalse(self.bot.calls)

    def test_manifest_extra_url_denied(self):
        self.transport.manifest["photo_url"] = "https://someone.example/secret"
        self.assertEqual(self.deliver(), "manifest_schema")
        self.assertFalse(self.bot.calls)
        self.assertFalse(any("someone" in url for url, _ in self.transport.calls))

    def test_manifest_oversize_denied(self):
        self.transport.override[m._RAW_URL + SHA + "/" + m._MANIFEST_PATH] = b"x" * (m._MAX_MANIFEST + 1)
        self.assertEqual(self.deliver(), "github_response_too_large")

    def test_invalid_cutoff_and_period(self):
        self.env["DEVELOPAID_EDITORIAL_FIRST_ISSUE"] = "2027-01-04"
        self.assertEqual(self.deliver(), "issue_not_current_or_before_cutoff")
        self.env["DEVELOPAID_EDITORIAL_FIRST_ISSUE"] = "2026-12-28"
        self.transport.manifest["period_start"] = "2026-12-19"
        self.assertEqual(self.deliver(), "period_not_week")
        self.assertFalse(self.bot.calls)

    def test_stale_and_future_issue_denied(self):
        self.assertEqual(self.deliver(DAY + dt.timedelta(days=7)), "issue_not_current_or_before_cutoff")
        self.assertEqual(self.deliver(DAY - dt.timedelta(days=7)), "issue_not_current_or_before_cutoff")
        self.assertFalse(self.bot.calls)

    def test_moscow_midnight_controls_week(self):
        now = dt.datetime(2026, 12, 27, 21, 0, tzinfo=dt.timezone.utc)
        self.assertEqual(self.deliver(now), "confirmed")

    def test_hash_and_png_validation(self):
        self.transport.photo = png(chunk(b"tEXt", b"Private\0hidden"))
        self.assertEqual(self.deliver(), "photo_hash_mismatch")
        self.transport.manifest["photo_sha256"] = hashlib.sha256(self.transport.photo).hexdigest()
        self.assertEqual(self.deliver(), "invalid_png_chunk")
        self.assertFalse(self.bot.calls)

    def test_png_payload_corrupt_with_valid_crc(self):
        raw = png()
        start = raw.index(b"IDAT") - 4
        self.transport.photo = raw[:start] + chunk(b"IDAT", b"not-zlib") + chunk(b"IEND", b"")
        self.transport.manifest["photo_sha256"] = hashlib.sha256(self.transport.photo).hexdigest()
        self.assertEqual(self.deliver(), "invalid_png_pixels")
        self.assertFalse(self.bot.calls)

    def test_unapproved_host_and_bare_link(self):
        self.transport.manifest["text"] = "https://cbr.ru/ malicious.example"
        self.assertEqual(self.deliver(), "unsafe_source_link")
        self.transport.manifest["text"] = "https://cbr.ru/ https://unapproved.ru/"
        self.assertEqual(self.deliver(), "unsafe_source_link")
        self.assertFalse(self.bot.calls)

    def test_unsafe_source_links(self):
        for link in ("https://127.0.0.1/", "https://foo.internal/", "https://a.com/?api_key=xyz", "https://x:y@a.com/", "http://cbr.ru/"):
            self.transport.manifest["text"] = "Обзор " + link
            self.assertIn(self.deliver(), ("unsafe_source_link", "text_source_links"))
        self.assertFalse(self.bot.calls)

    def test_identity_rights_and_channel_change(self):
        self.bot.botname = "other"
        self.assertEqual(self.deliver(), "unexpected_telegram_identity")
        self.bot.botname = "DevelopAid_bot"
        self.bot.allow = False
        self.assertEqual(self.deliver(), "telegram_post_not_authorized")
        self.assertFalse(self.bot.sends)
        self.bot.allow = True
        self.assertEqual(self.deliver(), "confirmed")
        self.bot.cid = CID - 1
        self.assertEqual(self.deliver(), "unexpected_telegram_identity")
        self.env["DEVELOPAID_EDITORIAL_CHANNEL_ID"] = str(self.bot.cid)
        self.assertEqual(self.deliver(), "telegram_channel_changed")
        self.assertEqual(len(self.bot.sends), 2)

    def test_ambiguous_photo_never_retry_and_no_text(self):
        self.bot.fail_send = "sendPhoto"
        self.assertEqual(self.deliver(), "delivery_awaiting_reconciliation")
        self.bot.fail_send = None
        self.assertEqual(self.deliver(), "delivery_awaiting_reconciliation")
        self.assertEqual([x[0] for x in self.bot.sends], ["sendPhoto"])

    def test_partial_text_not_retried_confirmed_photo_preserved(self):
        self.bot.fail_send = "sendMessage"
        self.assertEqual(self.deliver(), "delivery_awaiting_reconciliation")
        self.bot.fail_send = None
        self.assertEqual(self.deliver(), "delivery_awaiting_reconciliation")
        self.assertEqual([x[0] for x in self.bot.sends], ["sendPhoto", "sendMessage"])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT state FROM editorial_parts ORDER BY part").fetchall(), [("sent",), ("attempted",)])

    def test_wrong_telegram_confirmation(self):
        self.bot.wrong_result = True
        self.assertEqual(self.deliver(), "delivery_awaiting_reconciliation")
        self.assertEqual(len(self.bot.sends), 1)

    def test_edition_revision_does_not_duplicate(self):
        self.assertEqual(self.deliver(), "confirmed")
        self.transport.manifest["text"] += " correction"
        self.assertEqual(self.deliver(), "edition_revision_requires_review")
        self.assertEqual(len(self.bot.sends), 2)

    def test_long_text_splits_bounded_utf16(self):
        self.transport.manifest["text"] = ("Строка 📊\n" * 650) + "https://cbr.ru/"
        self.assertEqual(self.deliver(), "confirmed")
        parts = [c[1]["text"] for c in self.bot.sends if c[0] == "sendMessage"]
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(m._units(p) <= m._TEXT_PART_LIMIT for p in parts))
        self.assertEqual("".join(parts), self.transport.manifest["text"])

    def test_ambiguous_failure_does_not_log_secret(self):
        self.bot.fail_send = "sendPhoto"
        with patch.object(m._LOG, "warning") as warn, patch.object(m._LOG, "info") as info:
            self.assertEqual(self.deliver(), "delivery_awaiting_reconciliation")
            self.assertNotIn("secret-never-in-logs", str(warn.mock_calls) + str(info.mock_calls))


if __name__ == "__main__":
    unittest.main()
