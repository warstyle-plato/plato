from __future__ import annotations

import ast
import json
import logging
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import io
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import developaid_public_krt as public


NOW = 1_798_500_000
CUTOFF = NOW - 3600
CHANNEL_ID = -10012345
BOT_ID = 123456


class FakeTelegram:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.result = {"message_id": 8, "chat": {"id": CHANNEL_ID, "type": "channel"}}
        self.bot_username = "DevelopAid_bot"
        self.channel_username = "developaid"
        self.channel_id = CHANNEL_ID
        self.rights = True

    def __call__(self, method, payload, *, timeout):
        self.calls.append((method, payload))
        if method == "getMe":
            return {"id": BOT_ID, "username": self.bot_username, "is_bot": True}
        if method == "getChat":
            return {"id": self.channel_id, "username": self.channel_username, "type": "channel"}
        if method == "getChatMember":
            return {"user": {"id": BOT_ID}, "status": "administrator", "can_post_messages": self.rights}
        if method == "sendMessage":
            if self.failure:
                raise self.failure
            return self.result
        raise AssertionError(method)

    @property
    def sends(self):
        return [payload for method, payload in self.calls if method == "sendMessage"]


def make_env(tmp_path):
    path = tmp_path / "ledger.sqlite"
    public.initialize(path, CUTOFF, CHANNEL_ID, tmp_path)
    return {public.FLAG: "1", public.CUTOFF: str(CUTOFF), public.LEDGER: str(path), public.MOUNT: str(tmp_path)}


def events(env):
    with sqlite3.connect(env[public.LEDGER]) as db:
        return db.execute("SELECT status,message_id,line FROM events ORDER BY event_id").fetchall()


def site(slug="test_site", **extra):
    return {"slug": slug, "kind": "site", "seen_at": NOW - 60,
            "public_krt": {"source_url": "https://api.krt.mos.ru/projects/" + slug,
                           "name": 'КРТ <Новая> & "Москва"'},
            "chat_id": 999999, "report": "SECRET", "token": "TOKEN", **extra}


def decision(slug="test_site", number="345123220", **extra):
    record = site(slug)
    record.update({"kind": "decision", "url": "https://www.mos.ru/dgi/documents/view/" + number + "/",
                   "published_at": str(NOW - 120), **extra})
    return record


def tender(slug="test_site", **extra):
    record = site(slug)
    record.update({"kind": "tender", "url": "https://www.roseltorg.ru/procedure/1234567/1",
                   "deadline": "2099-01-01", **extra})
    return record


def run(env, api, records=(), now=NOW):
    public.deliver(list(records), api, env, now=lambda: now)


def _test_opt_in_and_explicit_existing_ledger(tmp_path, env):
    api = FakeTelegram()
    run({**env, public.FLAG: "true"}, api, [site()])
    run({**env, public.LEDGER: str(tmp_path / "missing.sqlite")}, api, [site()])
    run({**env, public.CUTOFF: str(NOW + 1)}, api, [site()])
    assert not api.calls and not events(env)
    assert not (tmp_path / "missing.sqlite").exists()


def _test_public_projection_and_confirmed_send_replay(env):
    api = FakeTelegram()
    run(env, api, [site(), decision(), tender()])
    assert len(api.sends) == 1
    assert api.calls[:3] == [("getMe", {}), ("getChat", {"chat_id": "@developaid"}),
                            ("getChatMember", {"chat_id": CHANNEL_ID, "user_id": BOT_ID})]
    message = api.sends[0]
    assert message["chat_id"] == CHANNEL_ID and message["parse_mode"] == "HTML"
    assert message["disable_web_page_preview"] is True
    assert "&lt;Новая&gt; &amp; &quot;Москва&quot;" in message["text"]
    assert "проект решения" in message["text"] and "приём заявок" in message["text"]
    for forbidden in ("SECRET", "TOKEN", "999999", "/krt", "/auctions", "отписаться"):
        assert forbidden not in message["text"]
    assert len(events(env)) == 3 and all(row[:2] == ("sent", 8) for row in events(env))
    # Restart, repeated archive, same lot/document linked under another alias.
    run(env, api, [site(seen_at=NOW + 20), decision("another_site"), tender("another_site")],
        now=NOW + 30)
    assert len(api.sends) == 1


def _test_new_distinct_decision_for_same_site(env):
    api = FakeTelegram()
    run(env, api, [decision(number="345123220")])
    run(env, api, [decision(number="345123221")], now=NOW + 60)
    assert len(api.sends) == 2


def _test_old_archive_expired_and_unpublished_drop(env):
    api = FakeTelegram()
    run(env, api, [site(seen_at=CUTOFF - 1), decision(published_at=CUTOFF - 1),
                   tender(deadline="2020-01-01"), tender(deadline=""),
                   site(public_krt=None), site(slug="early:56")])
    assert not api.calls and not events(env)


def _test_decision_only_site_requires_fresh_document(env):
    slug = "decision:345123220"
    record = {"slug": slug, "kind": "site", "seen_at": NOW - 60,
              "public_krt": {"name": "Адрес", "published_at": NOW - 60,
                             "source_url": "https://www.mos.ru/dgi/documents/view/345123220/"}}
    api = FakeTelegram()
    run(env, api, [record])
    assert len(api.sends) == 1 and "проект решения" in api.sends[0]["text"]


BAD_URLS = [
    "https://www.mos.ru.evil.example/dgi/documents/view/345123220/",
    "https://example.org@www.mos.ru/dgi/documents/view/345123220/",
    "https://www.mos.ru:443/dgi/documents/view/345123220/",
    "https://www.mos.ru/dgi/documents/view/345123220/?token=PRIVATE",
    "https://www.mos.ru/redirect/345123220/",
    "https://www.mos.ru/dgi/documents/view/345123220/#private",
    "http://www.mos.ru/dgi/documents/view/345123220/",
    "https://www.mos.ru/dgi/documents/view/%33345123220/",
    "//www.mos.ru/dgi/documents/view/345123220/",
]

def _test_bad_public_link_is_not_published(env, bad_url):
    api = FakeTelegram()
    run(env, api, [decision(url=bad_url)])
    assert not api.calls and not events(env)


def _test_known_public_rad_query_only(env):
    api = FakeTelegram()
    run(env, api, [tender(url="https://catalog.lot-online.ru/index.php?product_id=123&dispatch=products.view"),
                   tender(url="https://catalog.lot-online.ru/index.php?dispatch=products.view&product_id=456&token=x")])
    assert len(api.sends) == 1 and "product_id=123" in api.sends[0]["text"]
    assert "456" not in api.sends[0]["text"]


def _test_wrong_identity_or_rights_no_send_and_safe_pending(env, attr, bad):
    api = FakeTelegram()
    setattr(api, attr, bad)
    run(env, api, [site()])
    assert not api.sends and events(env)[0][0] == "pending"
    run(env, FakeTelegram(), [], now=NOW + 60)
    assert events(env)[0][0] == "sent"


def _test_channel_identity_is_persistently_bound(env):
    api = FakeTelegram()
    run(env, api, [site()])
    api.channel_id = -100555
    run(env, api, [site("other_site")])
    assert len(api.sends) == 1


def _test_ambiguous_network_result_never_retried_and_no_secret_log(env, caplog):
    api = FakeTelegram()
    api.failure = RuntimeError("https://api.telegram.org/botSECRET/sendMessage")
    run(env, api, [site()])
    api.failure = None
    run(env, api, [site()], now=NOW + 1)
    assert len(api.sends) == 1 and events(env)[0][0] == "ambiguous"
    assert "SECRET" not in caplog.text


def _test_wrong_or_missing_message_confirmation_is_ambiguous(env):
    api = FakeTelegram()
    api.result = {"message_id": 8, "chat": {"id": 99, "type": "channel"}}
    run(env, api, [site()])
    assert events(env)[0][0] == "ambiguous"
    run(env, api, [site()], now=NOW + 1)
    assert len(api.sends) == 1


def _test_only_definite_rate_limit_can_retry_after_deadline(env):
    api = FakeTelegram()
    exc = RuntimeError("Telegram API: HTTP 429: " + json.dumps(
        {"ok": False, "error_code": 429, "parameters": {"retry_after": 1800}}))
    exc.__cause__ = HTTPError("https://api.telegram.org/botSECRET/sendMessage",
                              429, "rate", {}, None)
    api.failure = exc
    run(env, api, [site()])
    assert events(env)[0][0] == "pending"
    api.failure = None
    run(env, api, [], now=NOW + 1799)
    assert len(api.sends) == 1
    run(env, api, [], now=NOW + 1800)
    assert len(api.sends) == 2 and events(env)[0][0] == "sent"


def _test_attempt_committed_before_send_and_never_reclaimed(env):
    api = FakeTelegram()
    with public._connect(Path(env[public.LEDGER])) as db:
        public._stage(db, [site()], CUTOFF, NOW)
        ids, _ = public._claim(db, CHANNEL_ID, CUTOFF, NOW)
        assert ids
    assert events(env)[0][0] == "attempted"
    run(env, api, [site()])
    assert not api.sends and events(env)[0][0] == "attempted"


def _test_batch_bound_and_pending_expiry(env):
    api = FakeTelegram()
    run(env, api, [site("site_" + str(i)) for i in range(20)])
    assert len(api.sends) == 1
    assert len(api.sends[0]["text"].encode("utf-16-le")) // 2 <= public.MAX_UTF16
    assert sum(row[0] == "sent" for row in events(env)) == public.MAX_ROWS
    run(env, api, [], now=NOW + public.MAX_AGE)
    assert len(api.sends) == 1
    assert all(row[0] in {"sent", "expired"} for row in events(env))


def _test_cutoff_cannot_be_rolled_back(env):
    api = FakeTelegram()
    run({**env, public.CUTOFF: str(NOW)}, api)
    run(env, api, [site()])
    assert not api.sends


def _test_real_main_delivery_hook_keeps_personal_audience_separate(monkeypatch):
    # Execute exact functions from source without importing the entire engine
    # (it requires services, data and hundreds of unrelated module files).
    source = Path(__file__).resolve().parents[1] / "main.py"
    tree = ast.parse(source.read_text())
    functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                 and node.name in {"_deliver_krt_announcements", "_deliver_krt_to_private"}]
    assert len(functions) == 2
    calls = []
    private_messages = []
    core = SimpleNamespace(_telegram_token=lambda: "hidden", _telegram_webhook_enabled=lambda: True,
                           _telegram_api=object(), usage_admin_ids=lambda: [],
                           _telegram_send_message=lambda ident, msg: private_messages.append((ident, msg)))
    monkeypatch.setattr(public, "stage", lambda records, env: calls.append(("stage", records)) or True)
    monkeypatch.setattr(public, "deliver", lambda records, api, env: calls.append(("send", records, api)))
    records = [site()]
    namespace = {"core": core, "time": SimpleNamespace(time=lambda: NOW),
                 "os": os, "_KRT_DELIVERY": {}, "_krt_take_announcements": lambda: (records, [123], {}),
                 "registry": SimpleNamespace(list=lambda **k: []),
                 "_notification_targets": lambda *a, **k: [123],
                 "_krt_announcement_text": lambda records: "PRIVATE"}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(source), "exec"), namespace)
    namespace["_deliver_krt_announcements"]()
    assert private_messages == [(123, "PRIVATE")]
    assert calls == [("stage", records), ("send", [], core._telegram_api)]
    namespace["_notification_targets"] = lambda *a, **k: []
    namespace["_deliver_krt_announcements"]()
    assert len(calls) == 4 and len(private_messages) == 1
    namespace["_krt_take_announcements"] = lambda: ([], [], {})
    namespace["_deliver_krt_announcements"]()
    assert calls[-2:] == [("stage", []), ("send", [], core._telegram_api)]


class TestPublicKrt(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # Temporary test ledgers cannot prove a real deployment mount.
        self.stack.enter_context(patch.object(public, "_mount_available", lambda path, mount: True))
        self.tmp_path = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.env = make_env(self.tmp_path)

    def test_opt_in_and_explicit_existing_ledger(self):
        _test_opt_in_and_explicit_existing_ledger(self.tmp_path, self.env)

    def test_public_projection_and_confirmed_send_replay(self):
        _test_public_projection_and_confirmed_send_replay(self.env)

    def test_new_distinct_decision_for_same_site(self):
        _test_new_distinct_decision_for_same_site(self.env)

    def test_old_archive_expired_and_unpublished_drop(self):
        _test_old_archive_expired_and_unpublished_drop(self.env)

    def test_decision_only_site_requires_fresh_document(self):
        _test_decision_only_site_requires_fresh_document(self.env)

    def test_bad_public_link_is_not_published(self):
        for url in BAD_URLS:
            with self.subTest(url=url):
                _test_bad_public_link_is_not_published(self.env, url)

    def test_known_public_rad_query_only(self):
        _test_known_public_rad_query_only(self.env)

    def test_wrong_identity_or_rights_no_send_and_safe_pending(self):
        for attr, bad in [("bot_username", "otherbot"), ("channel_username", "other"), ("rights", False)]:
            with self.subTest(attr=attr):
                tmp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
                _test_wrong_identity_or_rights_no_send_and_safe_pending(make_env(tmp), attr, bad)

    def test_channel_identity_is_persistently_bound(self):
        _test_channel_identity_is_persistently_bound(self.env)

    def test_ambiguous_network_result_never_retried_and_no_secret_log(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        public.logger.addHandler(handler)
        self.addCleanup(public.logger.removeHandler, handler)
        class Capture:
            @property
            def text(self):
                return stream.getvalue()
        _test_ambiguous_network_result_never_retried_and_no_secret_log(self.env, Capture())

    def test_wrong_or_missing_message_confirmation_is_ambiguous(self):
        _test_wrong_or_missing_message_confirmation_is_ambiguous(self.env)

    def test_only_definite_rate_limit_can_retry_after_deadline(self):
        _test_only_definite_rate_limit_can_retry_after_deadline(self.env)

    def test_attempt_committed_before_send_and_never_reclaimed(self):
        _test_attempt_committed_before_send_and_never_reclaimed(self.env)

    def test_batch_bound_and_pending_expiry(self):
        _test_batch_bound_and_pending_expiry(self.env)

    def test_cutoff_cannot_be_rolled_back(self):
        _test_cutoff_cannot_be_rolled_back(self.env)

    def test_real_main_delivery_hook_keeps_personal_audience_separate(self):
        monkeypatch = SimpleNamespace(setattr=lambda obj, name, value: self.stack.enter_context(patch.object(obj, name, value)))
        _test_real_main_delivery_hook_keeps_personal_audience_separate(monkeypatch)


if __name__ == "__main__":
    unittest.main()
