"""Идентификация округа, режимы и контроль п. 5.12 по первичному тексту."""
import hashlib
import io
import json
from datetime import date
from pathlib import Path

import pytest
from fastapi import HTTPException

import main
import mo_rngp_reference as ref
import normative_parameters as audit
import normative_sources as sources
import normatives_registry as registry

core = main.core
NAME = "Павлово-Посадский городской округ"
CAD = "50:17:0010901:426"
ROOT = Path(__file__).parents[1]


@pytest.fixture
def alekseevo(monkeypatch):
    # Выписка 18.05.2026 № КУВИ-001/2026-67441769, с. 17 извещения.
    parcel = dict(cadastral_number=CAD, area_sqm=1000, cadastral_value_rub=726090,
                  quarter="50:17:0010901", address="г.о. Павлово-Посадский, д Алексеево")
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")
    monkeypatch.setattr(core, "_mo_parcels_from_query", lambda *_: ([parcel.copy()], []))
    monkeypatch.setattr(core, "land_restrictions", lambda *_: None)

    def run(**opts):
        args = dict(query=CAD, district=NAME, application_date="2026-12-20")
        return core.mo_calculate(core.MoCalculateRequest(**dict(args, **opts)))
    return run


def test_real_district_and_replay(alekseevo, tmp_path):
    before = alekseevo(replay=True)
    saved = tmp_path / "estimate.json"
    snapshot = json.dumps(before, sort_keys=True).encode()
    saved.write_bytes(snapshot)
    assert before["vri"]["payment_used_rub"] is None
    assert before["vri"]["market_price_rub_per_sqm"] == 117028
    assert core._mo_market_price_for(NAME, replay=True)[0] == 198907
    assert core._mo_vri_kd_for(NAME, replay=True)[0] is None
    for district in (NAME, "Городской округ Павловский Посад", "г.о. Павлово-Посадский", ""):
        after = alekseevo(district=district)["vri"]
        assert after["kd"] == .01 and after["market_price_rub_per_sqm"] == 117028
        # An arithmetic result is still available for the dated table check;
        # the source has no permitted-use evidence, so #1327 must not turn it
        # into a legal obligation or an automatically admitted CAPEX amount.
        assert after["scenario"]["payment_used_rub"] == 3510804.89
        assert after["payment_used_rub"] is None
        assert after["event"]["payable_rub"] is None
        assert after["event"]["model_amount_mln"] is None
        assert after["table_versions"] == dict(kd="mo-1745-vri-kd", ksr="mo-114r-market-price",
            ksr_sha256=hashlib.sha256((ROOT / "data/mo_market_price.csv").read_bytes()).hexdigest(),
            as_of="2026-12-20", scenario_date=False, official=False)
    assert saved.read_bytes() == snapshot
    with pytest.raises(HTTPException, match="Кср на дату не подтверждён"):
        alekseevo(application_date="2026-05-18", replay=True)
    assert alekseevo(replay=True)["vri"] == before["vri"]
    assert alekseevo(application_date=None)["vri"]["table_versions"]["scenario_date"]
    assert audit.solmanovo(core)[0]["payment_used_rub"] == 1231635724.16


@pytest.mark.parametrize("params", [
    dict(legal=True), dict(legal=True, district="Неведомый"), dict(legal=True, application_date=None),
    dict(legal=True, vri_kd=.1), dict(legal=True, replay=True),
    dict(application_date="2026-06-30"), dict(application_date="2027-01-01", legal=True), dict(application_date="2027-07-01")])
def test_no_unverified_charge(alekseevo, params):
    with pytest.raises(HTTPException) as error:
        alekseevo(**params)
    assert error.value.status_code == 422


def test_no_implicit_substitution(alekseevo, monkeypatch):
    for name in ("", "Неизвестный округ", "Московская область (среднее)"):
        with pytest.raises(HTTPException):
            core._mo_market_price_for(name, legal=True)
        assert core._mo_vri_kd_for(name)[0] is None
    assert alekseevo(application_date="2026-07-01")["vri"]["kd"] == .01
    assert alekseevo(application_date="2026-12-31")["vri"]["kd"] == .01
    monkeypatch.setattr(core, "_mo_quarter_upks_table", lambda: {"50:17:0010901":(12345,)})
    with pytest.raises(HTTPException) as error:
        alekseevo(legal=True)
    assert "УПКС земли" in error.value.detail


def test_edition_pins_and_ambiguity(monkeypatch):
    rows = sources._district_versions()
    for row in rows:
        key = row["id"]
        first = date.fromisoformat(row["start"])
        assert sources.district_edition(key, first, row["sha256"]) == row["act"]
        assert sources.district_edition(key, first, "other") is None
        with monkeypatch.context() as m:
            m.setattr(sources, "_district_versions", lambda: (*rows, row))
            assert sources.district_edition(key, first, row["sha256"]) is None


def test_temporary_minimum_primary_and_alert(monkeypatch):
    doc = next(x for x in registry._load_registry() if x["id"] == "mo-713-30")
    act = next(x for x in doc["amendment_chain"] if x["number"] == "774-ПП")
    rule = next(r for r in audit.inventory() if r["id"] == "mo.parking.temporary")
    assert rule["act"] == doc["id"] and rule["checks"] == "mo_temp"
    assert rule["since"] == act["published"] == ref.PP_774["in_force_since"] == "2026-07-03"
    ocr = (ROOT / act["text_file"]).read_bytes()
    assert hashlib.sha256(ocr).hexdigest() == "b1b96064af7afd4eeea12f06904171397d9759af7d5b11440dd8ef8ec44ad1c7"
    assert act["parking_quote"] in " ".join(ocr.decode().split())
    assert act["sha256"] in (ROOT / act["pack"]).read_text()
    monkeypatch.setattr(audit.urllib.request, "urlopen", lambda *_a, **_kw: io.BytesIO(b""))
    assert not audit.parking_proof(doc)
    body = b"%PDF-test"
    monkeypatch.setattr(audit.urllib.request, "urlopen", lambda *_a, **_kw: io.BytesIO(body))
    assert not audit.parking_proof(doc)
    act["sha256"] = hashlib.sha256(body).hexdigest()
    proof = audit.parking_proof(doc)
    assert proof["rate"] == ref.PARKING_TEMPORARY_RATE["value"] == 30
    checks = {doc["id"]:dict(result="ok", parking_proof=proof)}
    def control(day, evidence):
        return next(x for x in audit.regional(core, evidence, day) if x["id"] == "mo_temp")
    assert control("2026-07-02", checks)["status"] == audit.UNKNOWN
    assert control("2026-07-03", {})["status"] == audit.UNKNOWN
    assert control("2026-07-03", {doc["id"]:dict(result="unreachable", parking_proof=proof)})["status"] == audit.UNKNOWN
    row = control("2026-07-03", checks)
    assert row["actual"] == row["expected"] == 71 and row["status"] == audit.MATCH
    for residents in (0, 1, 99, 100, 101, 2335, 7839):
        result = core.mo_social_program(residents * 28)
        assert result["parking"]["temporary_spaces"] == (residents * 30 + 999) // 1000
    monkeypatch.setitem(core.MO_NORMS_DEFAULT, "parking_temporary_per_1000", 31)
    monkeypatch.setattr(audit, "snapshot", lambda: {})
    first, events = audit.run(core, {}, "2026-12-20T12:00:00", checks=checks)
    assert any(x["id"] == "parameter-mo_temp" and "73 → 71" in x["message"] for x in events)
    _, repeated = audit.run(core, first, "2026-12-20T13:00:00", checks=checks)
    assert not any(x["id"] == "parameter-mo_temp" for x in repeated)


def test_moscow_live_comparison(monkeypatch):
    def request(req, **kwargs):
        if req == audit.SNAPSHOT:
            return io.BytesIO(b"{}")
        assert json.loads(req.data)["cad_numbers"] == [audit.MSK]
        return io.BytesIO((ROOT / "tests/mo_grodno_analysis.json").read_bytes())
    monkeypatch.setattr(audit.urllib.request, "urlopen", request)
    data = audit.snapshot()
    assert data["control_quarter"]["quarter"] == "77:07:0008006"
    for changed in (False, True):
        if changed:
            data["control_quarter"]["coeff_rent"] = .12
        rows = {r["id"]:r for r in audit.compare(core, data, "2026-12-20")}
        assert rows["quarter_pi"]["status"] == audit.MATCH
        assert rows["quarter_kr"]["status"] == (audit.NEW if changed else audit.MATCH)
        assert not rows["quarter_kr"]["confirmed"]
