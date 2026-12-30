"""Две московские даты на копии приложения. Нет сети и подмены часов хоста."""
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import main
import main_registry
import mpt_calculator as mpt
import vri_benefits

OFFICE = dict(category="office", district="Ясенево", ttk_position="outside",
              mode="new", area_sqm=10000)
DEC, JAN = date(2026, 12, 31), date(2027, 1, 1)


def at(monkeypatch, day):
    monkeypatch.setattr(mpt, "moscow_today", lambda: day)
    return TestClient(main_registry.app)


def platon():
    return main.core._execute_agent_tool("calculate_mpt_benefit", OFFICE, None, {})


def test_year_change(monkeypatch):
    client = at(monkeypatch, DEC)
    rate = (Decimal("166.23078") * Decimal("1.0394")).quantize(Decimal("0.00001"))
    assert rate == Decimal("172.78027")
    for data in (OFFICE, dict(OFFICE, kzatr=float(rate), kzatr_quarter="2026-Q4")):
        result = client.post("/api/mpt/calculate", json=data).json()
        assert result["kzatr_mode"] == "automatic"
        assert result["benefit_rub"] == platon()["result"]["benefit_rub"] == 1209461890
    client = at(monkeypatch, JAN)
    assert client.get("/api/mpt/meta").json()["kzatr_default"] is None
    for extra in ({}, {"kzatr": 166.23078}, {"kzatr": 172.78027, "kzatr_quarter": "2026-Q4"},
                  {"kzatr": 180, "kzatr_quarter": "2027-Q1"}):
        response = client.post("/api/mpt/calculate", json={**OFFICE, **extra})
        assert response.status_code == 400 and "не подтверждён" in response.json()["detail"]
        assert "benefit_rub" not in response.json()
    answer = platon()
    assert not answer["available"] and "result" not in answer and "2027-Q1" in answer["reason"]
    with pytest.raises(mpt.MptCalculationError):
        mpt.calculate_mpt_benefit(mpt.MptInput(**OFFICE))
    assert mpt.calculate_mpt_benefit(mpt.MptInput(**OFFICE), today=DEC).benefit_rub == 1209461890


def test_explicit_only(monkeypatch):
    client = at(monkeypatch, JAN)
    for field, mode in [("kzatr_fixed_by_agreement", "agreement"), ("kzatr_manual", "manual")]:
        data = {**OFFICE, field: True}
        assert client.post("/api/mpt/calculate", json=data).status_code == 400
        a = client.post("/api/mpt/calculate", json=dict(data, kzatr=180)).json()
        assert a["benefit_rub"] == 1260000000 and a["kzatr_mode"] == mode
        assert ("Ручной сценарий" if mode == "manual" else "прироста") in " ".join(a["warnings"])
    both = dict(OFFICE, kzatr_manual=True, kzatr_fixed_by_agreement=True, kzatr=180)
    assert client.post("/api/mpt/calculate", json=both).status_code == 400


@pytest.mark.parametrize("instant,day", [("20:59:59", DEC), ("21:00:00", JAN)])
def test_moscow_midnight(monkeypatch, instant, day):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromisoformat("2026-12-31T" + instant + "+00:00").astimezone(tz)
    monkeypatch.setattr(mpt, "datetime", Clock)
    assert mpt.moscow_today() == day
    assert mpt.metadata()["current_quarter"] == ("2026-Q4" if day == DEC else "2027-Q1")


def test_project_does_not_reuse_previous_quarter():
    inputs = dict(vri_region="msk", parking_district="Ясенево", parking_inside_ttk="outside")
    tep = {"offices": {"gns": 10000}, "apartments": {"transfer": 1000}}
    objects = [dict(key="offices", product="offices", label="Офис", enabled=True)]
    def compute(day):
        return vri_benefits.compute(inputs, tep, objects, today=DEC, obligation_day=day)
    old, new = compute(DEC), compute(JAN)
    assert old["mpt_mln"] > 0 and old["transfer_mln"] == new["transfer_mln"] > 0
    assert new["mpt_source"]["kind"] == "unavailable" and new["kzatr"]["value"] is None
    assert new["total_mln"] == new["transfer_mln"] and new["jobs_total"] == old["jobs_total"]
    inputs[vri_benefits.OVERRIDE_KEY] = {"payload": dict(OFFICE, kzatr=180, kzatr_manual=True)}
    assert compute(JAN)["mpt_mln"] is None
    assert compute(JAN)["mpt_credit_mln"] == 0

def test_agreement_not_used_for_increment(monkeypatch):
    client = at(monkeypatch, JAN)
    request = dict(OFFICE, mode="reconstruction", existing_area_sqm=5000,
                   kzatr_fixed_by_agreement=True, kzatr_agreement_increase=True, kzatr=166.23078)
    r = client.post("/api/mpt/calculate", json=request)
    assert r.status_code == 400 and "Прирост" in r.json()["detail"]
    request["kzatr_agreement_increase"] = False
    assert client.post("/api/mpt/calculate", json=request).json()["kzatr_mode"] == "agreement"


def test_reference_card_and_current_index():
    import json
    from pathlib import Path
    entries = json.loads((Path(__file__).parents[1] / "data/normatives/registry.json").read_text())
    card = next(x for x in entries if x["id"] == "moscow-depr-index")
    assert "172,78027" in card["latest_amendment"] and "1,0394" in card["latest_amendment"]
    assert "ждать сентябрьского" not in str(card)
