"""The production import entry point with a synthetic four-sheet workbook."""
from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import FastAPI
from fastapi.testclient import TestClient

from market_search import api, cabinet, pulse_report_import as reader, pulse_upload


def workbook(month="2026-11", *, okrugs=("ЦАО", "САО", "ВАО"), matching=True):
    ids = ("901", "902", "903")
    report = [{"A": "Период"}, {"A": "Группы"}] + [
        {"A": "Тестовый ЖК " + key, "B": f"Москва, {district}", "G": "Бизнес",
         "I": month, "J": "все", "S": "1", "T": "55", "AD": "400000",
         "CY": key, "AW": "1", "BC": "3"}
        for key, district in zip(ids, okrugs)
    ]
    cards = [{"A": k, "C": f"Тестовый ЖК {k}", "R": "2027-12-01",
              "P": "2025-01-01", "AC": "25"} for k in ids]
    deals = [{"A": "ID"}] + [{"A": k, "J": month, "P": "квартира",
                            "V": "55", "AL": "1" if matching else "0"} for k in ids]
    sheets = {reader.SHEET_REPORT: report, reader.SHEET_PROJECTS: cards,
              reader.SHEET_UNMEASURED: [{"A": "Заголовок"}], reader.SHEET_DEALS: deals}
    target = BytesIO()
    with ZipFile(target, "w", ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   + "".join(f'<sheet name="{name}" r:id="rId{i}"/>' for i, name in enumerate(sheets))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels", "<Relationships>"
                   + "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>'
                             for i in range(len(sheets))) + "</Relationships>")
        for i, rows in enumerate(sheets.values()):
            elements = []
            for n, row in enumerate(rows, start=1):
                cells = "".join(f'<c r="{column}{n}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
                                for column, value in row.items())
                elements.append(f'<row r="{n}">{cells}</row>')
            z.writestr(f"xl/worksheets/sheet{i}.xml",
                       f'<worksheet xmlns="{reader.NS[1:-1]}"><sheetData>'
                       + "".join(elements) + "</sheetData></worksheet>")
    return target.getvalue()


def setup_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MARKET_CABINET_KEY", "test-market")
    monkeypatch.setattr(cabinet, "_engine_core", lambda: SimpleNamespace(
        admin_key_allowed=lambda key: key == "test-admin",
    ))
    app = FastAPI()
    service = api.install(app)
    return TestClient(app), service, {"X-Market-Key": "test-market",
                                     "X-DevelopAid-Admin-Key": "test-admin"}


ROOT = "/cabinet/market/pulse-import"


def upload(client, headers, data, month="2026-11", *, verify_partial=False):
    started = client.post(ROOT, params={"month": month, "size": len(data)}, headers=headers)
    assert started.status_code == 200, started.text
    path = f"{ROOT}/{started.json()['id']}"
    part = len(data) // 2
    raw = {**headers, "Content-Type": "application/octet-stream"}
    first = client.put(path, params={"offset": 0}, content=data[:part], headers=raw)
    assert first.json()["status"] == "uploading"
    if verify_partial:
        assert client.put(path, params={"offset": 0}, content=data[:part], headers=raw).status_code == 409
        assert client.get(path, headers=headers).json()["status"] == "uploading"
    final = client.put(path, params={"offset": part}, content=data[part:], headers=raw)
    assert final.json()["status"] == "processing"
    return client.get(path, headers=headers).json()


def test_upload_requires_both_market_and_admin_access(tmp_path, monkeypatch):
    client, _, headers = setup_app(tmp_path, monkeypatch)
    params = {"month": "2026-11", "size": 20}
    assert client.post(ROOT, params=params).status_code == 401
    assert client.post(ROOT, params=params, headers={"X-Market-Key": "test-market"}).status_code == 403
    assert client.post(ROOT, params={**params, "size": pulse_upload.MAX_BYTES + 1}, headers=headers).status_code == 413
    assert not (tmp_path / "market" / "pulse-monthly").exists()


def test_valid_upload_publishes_all_readers_without_restart(tmp_path, monkeypatch):
    def isolate_report_network(self, *args, **kwargs):
        return {"pulse_month": self.dynamics.last_month, "city_month": self.city.payload["last_month"]}
    monkeypatch.setattr(api.MarketDiscoveryService, "build_report", isolate_report_network)
    client, service, headers = setup_app(tmp_path, monkeypatch)
    imports = pulse_upload.Imports(tmp_path / "market", service.dynamics.last_month)
    serving = pulse_upload.SnapshotReader(service, imports)
    other_process = pulse_upload.SnapshotReader(service, imports)
    assert serving.get() is service and other_process.get() is service
    assert client.app.state.market_snapshot_reader.get() is service
    result = upload(client, headers, workbook(), verify_partial=True)
    assert result["status"] == "ready", result
    response = client.post("/market/report", json={"query": "Тестовый ЖК 901"}, headers=headers)
    assert response.status_code == 200 and response.json() == {
        "pulse_month": "2026-11", "city_month": "2026-11",
    }
    for snapshot in (serving.get(), other_process.get(), client.app.state.market_snapshot_reader.get()):
        assert snapshot.dynamics.last_month == "2026-11"
        assert snapshot.cards.last_month == "2026-11"
        assert snapshot.deals.months[-1] == "2026-11"
        assert snapshot.city.payload["last_month"] == "2026-11"
        assert snapshot.registry.find("Тестовый ЖК 901").sales["2026-11"] == 1
        assert snapshot.markets.moscow is snapshot.city
    assert service.dynamics.last_month == "2026-10"
    assert not list(imports.jobs.rglob("*.xlsx"))
    assert client.post(ROOT, params={"month": "2026-11", "size": 10}, headers=headers).status_code == 409


def test_invalid_month_region_and_deal_check_keep_october(tmp_path, monkeypatch):
    client, service, headers = setup_app(tmp_path, monkeypatch)
    imports = pulse_upload.Imports(tmp_path / "market", service.dynamics.last_month)
    cases = (
        (workbook(), "2026-12", "последний месяц 2026-11"),
        (workbook(okrugs=("НАО", "ТАО", "НАО")), "2026-11", "Москва старая"),
        (workbook(matching=False), "2026-11", "90%"),
        (b"not an xlsx archive", "2026-11", "прочитать книгу"),
    )
    for data, month, expected in cases:
        state = upload(client, headers, data, month)
        assert state["status"] == "error" and expected in state["error"], state
        assert imports.current_month() == "2026-10" and imports.published() == ()
    assert not list(imports.jobs.rglob("*.xlsx"))


def test_import_form_is_present_only_in_authenticated_market_view(tmp_path, monkeypatch):
    client, _, headers = setup_app(tmp_path, monkeypatch)
    locked = client.get("/cabinet/market")
    assert locked.status_code == 401 and 'id="pulse-import-form"' not in locked.text
    market = client.get("/cabinet/market", headers={"X-Market-Key": headers["X-Market-Key"]})
    assert market.status_code == 200 and 'id="pulse-import-form"' in market.text
    assert 'id="pulse-import-form"' not in client.get("/cabinet/sales", headers=headers).text
    assert "test-admin" not in market.text
    assert 'class="card noprint" id="pulse-import-card"' in market.text
