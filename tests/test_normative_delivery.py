"""Очередь ядра и реальный клиент Bot API с изолированным HTTP."""
import io
import sys
import json
import urllib.error

from fastapi.testclient import TestClient
import pytest

import main
import normatives_registry as registry

core = main.core
ROUTE = "/internal/normatives/announcements"


@pytest.fixture(params=[False, True], ids=["shared", "remote"])
def delivery(request, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_ANNOUNCE_PATH", tmp_path / "announcements.jsonl")
    monkeypatch.setattr(core, "_telegram_token", lambda: "test")
    monkeypatch.setattr(core, "_telegram_webhook_enabled", lambda: True)
    monkeypatch.setattr(core, "usage_admin_ids", lambda: {41, 42})
    monkeypatch.setattr(core, "chat_notification_overrides", lambda: {})
    monkeypatch.setattr(core, "_projects_remote_url", lambda path: path if request.param else "")
    monkeypatch.setattr(core.app.state, "normatives_announcements_take", registry.take_announcements, raising=False)
    monkeypatch.setattr(core.app.state, "normatives_delivery", registry.announcement_delivery, raising=False)
    client = TestClient(core.app)
    def post(url, payload, timeout):
        assert url == ROUTE
        response = client.post(url, json=payload)
        assert response.status_code == 200, response.text
        return response.json()
    monkeypatch.setattr(core, "_core_post", post)
    monkeypatch.setattr(main, "_NORMATIVES_DELIVERY", {"delivered_at": 0})
    history = []
    def send(req, **kwargs):
        assert req.full_url == "https://api.telegram.org/bottest/sendMessage"
        msg = json.loads(req.data)
        pair = msg["chat_id"], msg["text"]
        history.append(pair)
        if pair == (41, "W") and history.count(pair) == 1:
            raise urllib.error.HTTPError(req.full_url, 429, "limited", {}, io.BytesIO(b'{"ok":false}'))
        return io.BytesIO(json.dumps({"ok": True, "result": {"message_id": len(history)}}).encode())
    monkeypatch.setattr(core.urllib.request, "urlopen", send)
    registry._queue_announcements([dict(id=key, message=text, result="parameter")
                                   for key, text in [("fee", "A"), ("parameter-week", "W")]])
    return history


def test_only_unconfirmed_weekly_retried_after_restart(delivery):
    main._deliver_normatives_announcements()
    assert delivery == [(41, "A"), (42, "A"), (41, "W"), (42, "W")]
    assert main._NORMATIVES_DELIVERY["status"] == "partial"
    assert main._NORMATIVES_DELIVERY["delivered_at"] == 0
    assert registry.queued_count() == 1
    main._NORMATIVES_DELIVERY.clear()
    main._deliver_normatives_announcements()
    assert main._NORMATIVES_DELIVERY["status"] == "full"
    assert main._NORMATIVES_DELIVERY["delivered_at"] > 0
    assert delivery[4:] == [(41, "W")]
    main._deliver_normatives_announcements()
    assert len(delivery) == 5 and not registry.queued_count()


def test_crash_before_send_and_concurrent_worker(delivery, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(core, "_telegram_send_message", lambda *_: sys.exit("crash"))
        with pytest.raises(SystemExit):
            main._deliver_normatives_announcements()
    main._deliver_normatives_announcements()
    assert not delivery and registry.queued_count() == 4
    now = registry.time.time()
    monkeypatch.setattr(registry.time, "time", lambda: now + 301)
    main._deliver_normatives_announcements()
    assert len(delivery) == 4


def test_ambiguous_timeout_and_long_html(delivery, monkeypatch):
    text = "🏠<&>" * 2000
    registry._queue_announcements([dict(id="fee", message=text, result="parameter")])
    monkeypatch.setattr(core, "usage_admin_ids", lambda: {42})
    original = core._telegram_send_message
    def ambiguous(chat, part):
        reply = original(chat, part)
        if len(delivery) == 1:
            raise TimeoutError()
        return reply
    monkeypatch.setattr(core, "_telegram_send_message", ambiguous)
    main._deliver_normatives_announcements()
    import html
    parts = [html.unescape(x[1]) for x in delivery]
    assert "".join(parts[:-1]) == "A\n\n" + text and parts[-1] == "W"
    assert all(len(x.encode("utf-16-le")) <= 8192 for x in parts)
    assert registry.queued_count() == 1
    main._deliver_normatives_announcements()
    assert delivery[len(parts):] == delivery[:1]


@pytest.mark.parametrize("mode", ["empty", "disabled", "refused"])
def test_no_false_delivery(mode, delivery, monkeypatch):
    if mode == "empty":
        monkeypatch.setattr(core, "usage_admin_ids", set)
    elif mode == "disabled":
        monkeypatch.setattr(core, "chat_notification_overrides", lambda: {
            str(k): {"normatives": False} for k in (41, 42)})
    else:
        monkeypatch.setattr(core, "_telegram_send_message", lambda *_: None)
    main._deliver_normatives_announcements()
    assert not delivery and registry.queued_count() >= 2
    assert main._NORMATIVES_DELIVERY["status"] == "unconfirmed"
    assert main._NORMATIVES_DELIVERY["delivered_at"] == 0


def test_tampered_command_rejected(delivery):
    payload = {"name": '{"action":"claim","targets":[43]}',
               "sign": core._web_login_sign('normatives-announcements:{"action":"inspect"}', 0)}
    assert TestClient(core.app).post(ROUTE, json=payload).status_code == 403
    assert registry.queued_count() == 2


def test_cutover_legacy_backlog_before_new_packets(delivery, tmp_path):
    legacy = tmp_path / "announcements.jsonl.taken"
    legacy.write_text(json.dumps(dict(id="legacy", message="L", result="parameter")) + "\n")
    main._deliver_normatives_announcements()
    assert delivery == [(41, "L\n\nA"), (42, "L\n\nA"), (41, "W"), (42, "W")]
    assert not legacy.exists()
    main._NORMATIVES_DELIVERY.clear()
    main._deliver_normatives_announcements()
    assert delivery[4:] == [(41, "W")]
    assert not registry.queued_count()
