from pathlib import Path
import sys
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
@pytest.mark.parametrize("price_row", [
    {"price_rub": 2_403_657_113.51, "price_basis":"current_price_rub", "last_verified_at":{"private":"NOT-A-VERIFIED-TIMESTAMP"}},
    {"price_rub": 3_600_000_000, "price_basis":"start_price_rub", "last_verified_at":1},
    {"price_rub": 1, "last_verified_at":1},
])
def test_unqualified_price_cannot_feed_real_ranking_model(monkeypatch,tmp_path,price_row) -> None:
    """Проверка идёт настоящим прогоном, а не поиском строки в исходнике.

    Чтение цены живёт внутри `install` и снаружи не вызывается: строковая
    проверка не знает, разрешается ли там имя, — а `NameError` в этой ветке
    виден только в живом прогоне (так уже было с маршрутом публикаций).
    """
    import importlib.util
    import time
    from types import SimpleNamespace

    import pytest

    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    spec = importlib.util.spec_from_file_location("developaid_core", ROOT / "main_legacy.py")
    core = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "developaid_core", core)
    spec.loader.exec_module(core)

    monkeypatch.setenv("MARKET_CABINET_KEY", "test-key")
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    site = {"slug": "varshavskoe", "name": "Варшавское ш., вл. 37", "okrug": "ЮАО",
            "status": "Планируемый", "area_ha": 14.0,
            "total_gfa_sqm": 200_000.0, "housing_gfa_sqm": 150_000.0}
    report = {"analysis": {"site": {"segment": "Бизнес", "price_per_sqm": 450_000,
                                    "sold_lot_avg": 58, "units_per_month": 25}},
              "price_hint": {"price_per_sqm": 450_000, "basis": "peers",
                             "sample": 3, "segment": "бизнес"},
              "subject": {"query": "krt:varshavskoe"}}

    app = fastapi.FastAPI()
    app.state.market_discovery_service = SimpleNamespace(
        build_report=lambda query, **kw: dict(report),
        search=SimpleNamespace(configured=False),
        krt=SimpleNamespace(
            catalogue=lambda **_: [dict(site)],
            status=lambda: {"complete": True, "refreshing": False},
            decisions=lambda **_: {"decisions": []},
            requirements=lambda slug, **_: None,
            card_facts=lambda slug, **_: {"available": False},
            # Связка «площадка ↔ лот» в том виде, в каком её помнит сервер.
            tender_lots_known=lambda: {
                "varshavskoe": {"lots": [{**price_row, "verification_state": "verified", "deadline": "2099-01-01"}], "seen_at": 1},
            },
        ),
    )
    from auction_search import api as auction_api

    auction_api.install(app)
    client = TestClient(app)
    started = client.post("/auctions/krt/ranking/refresh",
                          headers={"X-Market-Key": "test-key"},
                          json={"slugs": ["varshavskoe"]})
    assert started.status_code == 200, started.text
    for _ in range(600):
        if not client.get("/auctions/krt/ranking").json()["progress"]["running"]:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("прогон не кончился — итог читался бы наугад")

    rows = {row["slug"]: row for row in client.get("/auctions/krt/ranking").json()["rows"]}
    row = rows.get("varshavskoe") or {}
    assert row.get("available") is True, row.get("reason")
    priced = row.get("at_asking_price") or {}
    assert not priced, f"Unqualified quote admitted a model price: {priced}"
