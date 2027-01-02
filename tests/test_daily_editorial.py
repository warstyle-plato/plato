import base64
import datetime
import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient
from test_developaid_editorial_outbox import Bot, CID, m, png


@pytest.fixture
def daily(tmp_path, monkeypatch):
    import main
    bot = Bot()
    monkeypatch.setattr(m, "_PERSISTENT_DIR", tmp_path)
    ledger = tmp_path / m._LEDGER_NAME
    m.initialize_ledger_once(ledger)
    for name in ("_telegram_api", "_telegram_token", "_telegram_webhook_enabled"):
        monkeypatch.setattr(main.core, name, getattr(bot, name))
    def photo(cid, data, filename, caption):
        bot.calls.append(("sendPhoto", (cid, data, filename, caption)))
        return bot.result("sendPhoto")
    monkeypatch.setattr(main.core, "_telegram_send_photo_bytes", photo)
    for name, value in dict(ADMIN_KEY="test-admin", DAILY_PREVIEW="1", DAILY_SEND="1",
                            DAILY_REVIEW_SECRET="q"*40, EDITORIAL_CHANNEL_ID=str(CID),
                            EDITORIAL_ALLOWED_SOURCE_HOSTS="www.cbr.ru",
                            EDITORIAL_LEDGER_PATH=str(ledger)).items():
        monkeypatch.setenv("DEVELOPAID_"+name, value)
    client = TestClient(main.app)
    def post(confirm=False, sign=True, key="test-admin", **kw):
        raw = json.dumps(dict(dict(news_id="news-123", date=str(datetime.datetime.now(m._TZ).date()),
                                   text="Новость\nhttps://www.cbr.ru/news/", png=""), **kw)).encode()
        digest = hashlib.sha256(raw).hexdigest()
        headers = {"content-type": "application/json", "x-developaid-admin-key": key}
        if confirm:
            headers["x-confirm-sha256"] = digest
            if sign:
                headers["x-review-signature"] = hmac.digest(b"q"*40, f"daily-v1:{CID}:{digest}".encode(), "sha256").hex()
        return client.post("/internal/editorial/daily", content=raw, headers=headers)
    return bot, post


def test_preview_send_repeat(daily):
    bot, post = daily
    assert post().json()["status"] == "preview" and not bot.sends
    sent = post(True).json()
    assert sent["status"] == "sent" and sent["permalink"] == f"https://t.me/developaid/{sent['message_id']}"
    assert post(True).json() == sent == post().json()
    assert post(True, news_id="another").status_code == 409
    assert post(True, text="Revision https://www.cbr.ru/news/").status_code == 409
    assert len(bot.sends) == 1


def test_ambiguous_stays_blocked(daily):
    bot, post = daily
    bot.fail_send = "sendMessage"
    assert post(True).json()["status"] == "reconcile"
    bot.fail_send = None
    assert post(True).json()["status"] == "reconcile" and len(bot.sends) == 1


def test_denials(daily, monkeypatch):
    bot, post = daily
    assert post(True, key="wrong").status_code == 403
    assert post(True, sign=False).status_code == 409
    assert post(True, text="https://invalid.example/").status_code == 409
    assert post(True, text="PLATO https://www.cbr.ru/").status_code == 409
    assert post(True, date="2000-01-01").status_code == 409
    bot.allow = False
    assert post(True).status_code == 409
    bot.allow = True
    monkeypatch.delenv("DEVELOPAID_DAILY_SEND")
    assert post(True).status_code == 409 and not bot.sends


def test_one_photo(daily):
    bot, post = daily
    assert post(True, png=base64.b64encode(png()).decode()).json()["status"] == "sent"
    assert len(bot.sends) == 1 and bot.sends[0][0] == "sendPhoto"


@pytest.mark.parametrize("first", ["daily", "weekly"])
def test_cross_edition_duplicate(daily, first):
    import os
    from pathlib import Path
    from test_developaid_editorial_outbox import DAY, ENV, Transport
    bot, post = daily
    transport = Transport()
    transport.manifest["text"] = "Новость\nhttps://www.cbr.ru/news/"
    def weekly():
        return m.deliver_editorial_outbox(bot, Path(os.environ["DEVELOPAID_EDITORIAL_LEDGER_PATH"]),
                                          transport=transport, now=DAY,
                                          env=dict(ENV, DEVELOPAID_EDITORIAL_ALLOWED_SOURCE_HOSTS="www.cbr.ru"))
    if first == "daily":
        assert post(True).json()["status"] == "sent"
        assert weekly() == "duplicate_across_editions"
        assert len(bot.sends) == 1
    else:
        assert weekly() == "confirmed"
        assert post().status_code == post(True).status_code == 409
        assert len(bot.sends) == 2


def test_receipt_next_day(daily, monkeypatch):
    bot, post = daily
    today = str(datetime.datetime.now(m._TZ).date())
    sent = post(True, date=today).json()
    class Tomorrow(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return super().now(tz) + datetime.timedelta(days=1)
    monkeypatch.setattr(datetime, "datetime", Tomorrow)
    assert post(date=today).json() == sent
    assert len(bot.sends) == 1
