"""Synthetic only. No remote services or production archives."""
import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from market_search import sales_recovery as recovery, sales_store as store
from test_platon_asks_the_sales_chat import _report, LOT
from test_site_chat_owner_grants import GROUP, KEY, PROJECT, authorize, bot, revoke


@pytest.fixture()
def case(bot, monkeypatch):
    import developaid_management_report as management
    monkeypatch.setattr(recovery, "PROJECT", PROJECT)
    authorize(bot)
    where = store.default_dir()
    store.save(where, PROJECT, {"salesroom": {"messages": [
        {"author": "old", "day": "2025-01-01", "text": "keep"}]},
        "contracting": {"rows": [{"keep": 1}]}}, "old")
    management.link_sales(PROJECT, PROJECT, "fixture")
    records = []
    for i in range(1, 4):
        stamp = dt.datetime(2025, 2, i, 12, tzinfo=dt.timezone.utc)
        records.append(dict(observed_web_peer_id=str(GROUP), message_id=i, author="test",
                            report_date=stamp.date().isoformat(), timestamp=int(stamp.timestamp()),
                            text=_report(stamp.strftime("%d.%m.%Y"), [LOT])))
    raw = json.dumps(records).encode()
    monkeypatch.setattr(recovery, "ARCHIVE", recovery.digest(raw))
    client = TestClient(bot.core.app)

    def post(snapshot=None, key=KEY, body=raw):
        headers = {"content-type": "application/octet-stream", "x-developaid-admin-key": key}
        if snapshot is not None:
            headers["x-confirm-snapshot"] = snapshot
        return client.post("/monitor/sales/recovery-1367", content=body, headers=headers)

    return store._path(where, PROJECT), post, raw


def test_atomic_replay(case, bot):
    path, post, raw = case
    before = path.read_bytes()
    snapshot = recovery.digest(before)
    assert post().json() == dict(snapshot=snapshot, pending=3, added=0)
    assert path.read_bytes() == before and not list(path.parent.glob("*.bak"))
    result = post(snapshot).json()
    assert result["added"] == 3
    backup = path.with_name(result["backup"])
    assert backup.read_bytes() == before and backup.stat().st_mode & 0o077 == 0
    assert next(path.parent.glob("*.archive")).read_bytes() == raw
    after = path.read_bytes()
    state = json.loads(after)
    rows = state["sources"]["salesroom"]["data"]["messages"]
    assert len(rows) == 4
    del rows[1:]
    assert state == json.loads(before)
    assert post(snapshot).json()["added"] == 0 and path.read_bytes() == after
    assert not bot.fixture["sent"] and not bot.fixture["model"]


def test_denied(case, bot):
    path, post, raw = case
    before = path.read_bytes()
    snapshot = recovery.digest(before)
    assert post(snapshot, key="").status_code == 403
    assert post(snapshot, key="wrong").status_code == 403
    assert post(snapshot, body=raw + b" ").status_code == 409
    assert post(snapshot, body=b"x" * 32769).status_code == 413
    assert post("old").status_code == 409
    revoke(bot)
    assert post(snapshot).status_code == 403
    assert path.read_bytes() == before and not list(path.parent.glob("*.bak"))


@pytest.mark.parametrize("mode", ["date", "id", "heading", "project", "link", "backup", "io"])
def test_conflict(case, mode, monkeypatch):
    import developaid_management_report as management
    path, post, raw = case
    state = json.loads(path.read_bytes())
    row = state["sources"]["salesroom"]["data"]["messages"][0]
    if mode == "date":
        row["day"] = "2025-02-03"
    elif mode == "id":
        row["message_id"] = 1
    elif mode == "heading":
        row["text"] = _report("02.02.2025", [])
    elif mode == "project":
        state["project"] = "Other"
    elif mode == "link":
        management.link_sales(PROJECT, "", "test")
    elif mode == "io":
        def fail(*args):
            raise OSError("private")
        monkeypatch.setattr(store, "_replace", fail)
    path.write_text(json.dumps(state))
    before = path.read_bytes()
    snapshot = recovery.digest(before)
    if mode == "backup":
        path.with_suffix(f".1367-{snapshot}.bak").write_bytes(b"bad")
    response = post(snapshot)
    assert response.status_code == 409 and b"private" not in response.content
    assert path.read_bytes() == before


def test_keep_newest(case):
    path, post, raw = case
    state = json.loads(path.read_bytes())
    newer = {"author": "new", "day": "2025-03-01", "text": "newer"}
    state["sources"]["salesroom"]["data"]["messages"].append(newer)
    path.write_text(json.dumps(state))
    assert post(post().json()["snapshot"]).json()["added"] == 3
    rows = json.loads(path.read_bytes())["sources"]["salesroom"]["data"]["messages"]
    assert rows[-1] == newer and len(rows) == 5


def test_json_cannot_apply_even_with_owner_key(case, bot):
    path, post, raw = case
    before = path.read_bytes()
    client = TestClient(bot.core.app)
    for key, status in [("invalid", 403), (KEY, 400)]:
        response = client.post("/monitor/sales/recovery-1367",
                               json={"key": key, "archive": json.loads(raw)},
                               headers={"x-confirm-snapshot": recovery.digest(before)})
        assert response.status_code == status
    assert path.read_bytes() == before and not list(path.parent.glob("*.bak"))
