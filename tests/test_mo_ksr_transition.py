"""Проверка входов сценария. Начисление и приёмка 1310-ПП заблокированы отдельно."""
from datetime import date, datetime, timezone
import hashlib
import io
import json
from pathlib import Path

import openpyxl
import pytest
from fastapi import HTTPException
from tests.test_mo_district_controls import core, alekseevo
from tests.test_mo_vri_benefits import config

DEC, JAN = "2026-12-31", "2027-01-01"


def test_primary_and_all_districts():
    pdf = Path(__file__).parents[1] / "docs/normative/mo_379r.pdf"
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() == "c5980263cc786d7323f34f8b4c0d4ab1188c886a5eb85d7e632079ff2b4c07d8"
    def prices(day):
        rows = core.mo_reference(date.fromisoformat(day))["districts"]
        return {r["name"]:r["market_price_rub_per_sqm"] for r in rows if r["market_price_rub_per_sqm"]}
    old, new = prices(DEC), prices(JAN)
    assert old.keys() == new.keys() and len(old) == 56
    assert sum(new[k] > old[k] for k in old) == 45
    assert sum(new[k] < old[k] for k in old) == 11


@pytest.mark.parametrize("district,old,new", [
    ("Красногорск",251426,262651), ("Мытищи",238052,254672),
    ("Одинцово",223135,232573), ("Шаховская",140847,125201), ("Реутов",242817,285784)])
def test_isolated_upload(monkeypatch, tmp_path, district, old, new):
    monkeypatch.setattr(core, "_MO_MARKET_PRICE_PATH", tmp_path / "candidate.csv")
    monkeypatch.setattr(core, "_mo_market_price", None)
    for day, price in [(DEC,old),(JAN,new),(DEC,old)]:
        core._mo_market_price_save([dict(municipality=district,price_rub_per_sqm=77777)], "test","test")
        v = core.mo_calculate(core.MoCalculateRequest(site_area_ha=1, district=district, application_date=day, scenario_contract=2, allow_physical_preview=True))["vri"]
        assert v["market_price_rub_per_sqm"] == price
        if day == JAN:
            assert v["payment_used_rub"] is None and v["status"] == "не подтверждено"
        else:
            assert not v["table_versions"]["official"]


def test_core(alekseevo, monkeypatch):
    local = alekseevo(application_date=DEC)
    def post(url, payload, timeout):
        with monkeypatch.context() as m:
            m.setattr(core, "_MO_CALC_API_URL", "")
            return core.mo_calculate(core.MoCalculateRequest(**json.loads(json.dumps(payload))))
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "https://core.invalid")
    monkeypatch.setattr(core, "_core_post", post)
    assert alekseevo(application_date=JAN, scenario_contract=2, allow_physical_preview=True)["vri"]["market_price_rub_per_sqm"] == 127819
    monkeypatch.setattr(core, "_core_post", lambda *_: local)
    with pytest.raises(HTTPException) as err:
        alekseevo(application_date=JAN, scenario_contract=2, allow_physical_preview=True)
    assert err.value.status_code == 503


def test_manual_and_replay(alekseevo):
    v = alekseevo(application_date=JAN, market_price_rub_per_sqm=201201,
                  scenario_contract=2, allow_physical_preview=True)["vri"]
    assert v["scenario_price_rub_per_sqm"] == 201201 and not v.get("market_price_document")
    assert v["market_price_rub_per_sqm"] is None and v["payment_used_rub"] is None
    with pytest.raises(HTTPException, match="УПКС"):
        alekseevo(application_date=JAN,replay=True)
    assert alekseevo(application_date="2027-06-30", scenario_contract=2,
                     allow_physical_preview=True)["vri"]["market_price_rub_per_sqm"] == 127819
    with pytest.raises(HTTPException):
        alekseevo(application_date=JAN,district="Неизвестный округ")


def test_moscow_midnight(monkeypatch):
    import datetime as dt
    for moment, expected in [("20:59:59",DEC),("21:00:00",JAN)]:
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromisoformat(DEC+"T"+moment).replace(tzinfo=timezone.utc).astimezone(tz)
        monkeypatch.setattr(dt, "datetime", Clock)
        assert core._mo_today().isoformat() == expected


def test_independent_valuation_dates():
    row = dict(kind="resettlement",district="Мытищи",area_sqm=100)
    with pytest.raises(HTTPException, match="УПКС"):
        core.mo_vri_benefit_estimate(config(dict(row,valuation_date=DEC),dict(row,valuation_date=JAN)),{}, {})
    result = core.mo_vri_benefit_estimate(config(dict(row,valuation_date=DEC),row),{}, {})
    assert [r.get("unit_rate_rub") for r in result["rows"]] == [238052,None]
    assert result["rows"][1]["amount_rub"] is None


@pytest.mark.parametrize("day,value,act,other", [(DEC,117028,"114-Р","379-Р"),(JAN,127819,"379-Р","114-Р")])
def test_ksr_book(alekseevo, day, value, act, other):
    if day == JAN:
        result = alekseevo(application_date=day, scenario_contract=2, allow_physical_preview=True)
        assert result["vri"]["market_price_rub_per_sqm"] == value
        assert act in result["vri"]["market_price_document"]
        with pytest.raises(HTTPException, match="не подтверждено"):
            core.build_project_workbook(result["inputs"], result["tep"], [], None, project_name="Алексеево")
        return
    result = alekseevo(application_date=day)
    x = dict(core.DEFAULT_INPUTS, vri_region="mo")
    x.update(result["inputs"])
    x["_mo_calc"] = result
    content, _, _ = core.build_project_workbook(x, core.TEP_DEFAULT, [], None, project_name="Алексеево")
    book = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    try:
        sheet = book["Источники"]
        assert all(t in sheet["G7"].value for t in (day,str(value),act))
        assert other not in " ".join(str(c) for row in sheet.values for c in row)
    finally:
        book.close()
