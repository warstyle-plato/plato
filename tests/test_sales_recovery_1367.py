"""The one-time recovery endpoint must stay retired, including for owners."""
from fastapi.testclient import TestClient

from test_site_chat_owner_grants import KEY, bot


def test_recovery_route_retired(bot):
    path = "/monitor/sales/recovery-1367"
    assert all(getattr(route, "path", None) != path for route in bot.core.app.routes)
    client = TestClient(bot.core.app)
    for headers in ({}, {"x-developaid-admin-key": KEY, "x-confirm-snapshot": "a" * 64}):
        response = client.post(path, content=b"[]", headers=headers)
        assert response.status_code == 404
    assert not bot.fixture["sent"] and not bot.fixture["model"]
