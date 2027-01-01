"""Входы ЕГРН и контроль сумм публичного /mo/calculate от 22.12.2026."""
import io
import zipfile
import pytest
import main

core = main.core
SOL = "50:20:0070312:8320"
MYT = "50:12:0100131:497"
RUB = "50:20:0010101:1"
CASES = {
    SOL: (21787, 163898589.99, "Одинцовский городской округ",
          "Многоэтажная жилая застройка (высотная застройка) (2.6)", "same_code", 1231635724.16),
    MYT: (73156, 358977955.12, "Городской округ Мытищи",
          "Для ведения личного подсобного хозяйства", "blocked", 5224427389.33),
    RUB: (3000, 50064840, "Одинцовский городской округ",
          "Для индивидуального жилищного строительства", "unverified", 161425787.30),
}


def site(monkeypatch, cad, checked=True, compensation=0):
    area, value, district, use, _, _ = CASES[cad]
    parcel = dict(cadastral_number=cad, area_sqm=area, cadastral_value_rub=value, permitted_use=use,
                  quarter=cad.rsplit(":", 1)[0], address=district)
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")
    monkeypatch.setattr(core, "_mo_parcels_from_query", lambda *a: ([parcel], []))
    monkeypatch.setattr(core, "land_restrictions", lambda *a: dict(
        checked=checked, ban_whole=cad == MYT, ban=cad == MYT, restrict_ha=0))
    return core.mo_calculate(core.MoCalculateRequest(query=cad, district=district, vri_compensation_rub=compensation))


@pytest.mark.parametrize("cad", CASES)
@pytest.mark.usefixtures("mo_december_2026")
def test_scenario_is_not_a_charge(monkeypatch, cad):
    answer = site(monkeypatch, cad)
    fee = answer["vri"]
    assert fee["event"]["status"] == CASES[cad][-2]
    assert fee["event"]["payable_rub"] is None
    assert fee["scenario"]["payment_used_rub"] == pytest.approx(CASES[cad][-1], abs=.01)
    assert fee["payment_used_mln"] is fee["payment_before_compensation_rub"] is None
    model_fee = answer["inputs"]["land_rights_cost_mln"]
    if cad == SOL:
        assert model_fee is None
        assert not core.vri_payment_active(answer["inputs"])
        assert core.vri_cadastral_change_date(answer["inputs"], core.date(2027, 1, 1)) is None
    else:
        assert model_fee == pytest.approx(CASES[cad][-1] / 1e6, abs=.0005)
        assert core.vri_payment_active(answer["inputs"])
        assert "условный сценарий" in core._telegram_mo_vri_fee(fee)


@pytest.mark.usefixtures("mo_december_2026")
def test_no_compensation_or_double_count_without_event(monkeypatch):
    answer = site(monkeypatch, SOL, checked=False, compensation=100000000)
    fee = answer["vri"]
    assert fee["event"]["status"] == "unverified"
    assert fee["scenario"]["payment_used_rub"] == pytest.approx(1131635724.16, abs=.01)
    assert fee["compensation_applied_rub"] is None
    assert "mo_vri_compensation_mln" not in answer["inputs"]
    assert core.mo_vri_applied_details(dict(answer["inputs"], _mo_calc=answer)) == {}


@pytest.mark.parametrize("cad", [SOL, MYT, RUB])
@pytest.mark.usefixtures("mo_december_2026")
def test_both_templates_and_project_book(monkeypatch, cad):
    answer = site(monkeypatch, cad)
    fee = answer["inputs"]["land_rights_cost_mln"]
    monkeypatch.setattr(core, "mo_calculate", lambda request: answer)
    quick = core.vri_tep_quick("mo", cad)
    assert ("не установлена" if fee is None else "условный сценарий") in quick["card"]
    parsed = core.parse_glavapu_xlsx(quick["file"], quick["filename"])
    assert parsed["mappings"]["inputs"]["land_rights_cost_mln"] == fee
    manual = core.parse_manual_tep_xlsx(quick["template_file"], quick["template_filename"])
    assert manual["inputs"]["land_rights_cost_mln"] == fee
    assert manual["inputs"]["_mo_vri_event"]["payable_rub"] is None
    assert parsed["mappings"]["inputs"]["_mo_vri_event"]["payable_rub"] is None
    if fee is not None:
        assert manual["inputs"]["_mo_vri_event"]["model_mode"] == "scenario"
        assert parsed["mappings"]["inputs"]["_mo_vri_event"]["model_mode"] == "scenario"
    x = {**core.DEFAULT_INPUTS, **answer["inputs"], "vri_region": "mo"}
    assert core.vri_payment_active(x) == (fee is not None)
    model = core.calculate(core.CalcRequest(inputs=x, tep=answer["tep"], rates=[]))
    assert model["capex"]["land_rights"] == pytest.approx((fee or 0) * 1e6)
    assert model["mo_vri_event"]["payable_rub"] is None
    assert model["mo_vri_event"]["model_amount_mln"] == fee
    if fee is not None:
        baseline = core.calculate(core.CalcRequest(inputs=dict(x, land_rights_cost_mln=0), tep=answer["tep"], rates=[]))
        assert model["summary"]["npv"] != baseline["summary"]["npv"]
        assert model["summary"]["irr_project"] != baseline["summary"]["irr_project"]
    book, _, _ = core.build_project_workbook(x, answer["tep"], [], None, project_name=cad)
    with zipfile.ZipFile(io.BytesIO(book)) as archive:
        xml = "".join(archive.read(p).decode() for p in archive.namelist() if p.startswith("xl/worksheets/sheet") and p.endswith(".xml"))
    assert "Не подтверждена необходимость смены ВРИ" in xml
    if fee is None:
        assert "1231.636" not in xml
    else:
        assert "Условная сумма ВРИ включена в экономику" in xml


@pytest.mark.usefixtures("mo_december_2026")
def test_unpatched_remote_core_cannot_supply_a_charge(monkeypatch):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "https://test.invalid")
    monkeypatch.setattr(core, "_core_post", lambda *a: {"inputs": {"land_rights_cost_mln": 1231.636}})
    with pytest.raises(core.HTTPException) as caught:
        core.mo_calculate(core.MoCalculateRequest(query=SOL))
    assert caught.value.status_code == 503

@pytest.mark.usefixtures("mo_december_2026")
def test_scenario_contract_legacy_ui_unknown_only(monkeypatch):
    from fastapi.testclient import TestClient
    client = TestClient(core.app)
    original = core.mo_calculate
    answer = site(monkeypatch, SOL)
    monkeypatch.setattr(core, "mo_calculate", lambda request: answer)
    old_ui = {"User-Agent": "Mozilla/5.0", "Sec-Fetch-Mode": "cors"}
    assert client.post("/mo/calculate", json={"query": SOL}).status_code == 200
    assert client.post("/mo/calculate", json={"query": SOL}, headers=old_ui).status_code == 409
    assert client.post("/mo/calculate", json={"query": SOL, "scenario_contract": 2}, headers=old_ui).status_code == 200
    payload = core.MoCalculateRequest(query=SOL).model_dump()
    del payload["scenario_contract"]
    assert client.post("/mo/calculate", json=payload, headers={"User-Agent": "Python-urllib/3.12"}).status_code == 409
    monkeypatch.setattr(core, "mo_calculate", original)
    answer = site(monkeypatch, MYT)
    monkeypatch.setattr(core, "mo_calculate", lambda request: answer)
    assert client.post("/mo/calculate", json={"query": MYT}, headers=old_ui).status_code == 200
    assert client.post("/mo/calculate", json=dict(payload, query=MYT), headers={"User-Agent": "Python-urllib/3.12"}).status_code == 200


@pytest.mark.usefixtures("mo_december_2026")
def test_scenario_compensation_once_and_manual_reserve(monkeypatch):
    answer = site(monkeypatch, MYT, compensation=100000000)
    fee = answer["inputs"]["land_rights_cost_mln"]
    assert fee == pytest.approx((CASES[MYT][-1] - 100000000) / 1e6, abs=.000001)
    assert answer["inputs"]["mo_vri_compensation_mln"] == 100
    x = {**core.DEFAULT_INPUTS, **answer["inputs"], "vri_region": "mo",
         "vri_relief_mode": "none", "vri_transfer_offset_mln": 0}
    model = core.calculate(core.CalcRequest(inputs=x, tep=answer["tep"], rates=[]))
    assert model["capex"]["land_rights"] == pytest.approx(fee * 1e6)
    assert model["mo_vri_event"]["payable_rub"] is None
    sol = site(monkeypatch, SOL)
    x = {**core.DEFAULT_INPUTS, **sol["inputs"], "vri_region": "mo", "land_rights_cost_mln": 123.0}
    model = core.calculate(core.CalcRequest(inputs=x, tep=sol["tep"], rates=[]))
    assert model["capex"]["land_rights"] == pytest.approx(123e6)
    assert model["mo_vri_event"]["payable_rub"] is None
    assert model["mo_vri_event"]["model_amount_mln"] == 123.0
    permit = core.date(2027, 1, 1)
    assert core.vri_cadastral_change_date(x, permit) is None
    assert core.vri_cadastral_change_date(dict(x, land_rent_vri_change=True), permit) is not None
    assert core.vri_cadastral_change_date(dict(x, land_rent_cadastral_change_date="2027-01-16"), permit) == core.date(2027, 1, 16)

def test_switch_region_clears_conditional_fee_after_reduction_and_keeps_manual():
    import copy
    import json
    from tests import page_blocks
    saved = {
        "vri_region": "msk", "land_rights_cost_mln": 5124.427,
        "_mo_vri_event": {"status": "blocked", "model_mode": "scenario", "model_amount_mln": 5224.427},
        "_mo_vri_relief": {"schema": 1, "vri": {"payment_before_compensation_rub": 5224427000,
                               "payment_used_mln": 5124.427, "compensation_rub": 100000000}},
        "_field_origin": {"inputs.land_rights_cost_mln": {"source": "mo_vri_compensation"},
                          "inputs.mo_vri_compensation_mln": {"source": "mo_vri_compensation"}},
        "mo_vri_compensation_mln": 100,
    }
    for manual in (False, True):
        x = copy.deepcopy(saved)
        if manual:
            x["land_rights_cost_mln"] = 123
            x["_field_origin"]["inputs.land_rights_cost_mln"] = {"source": "manual"}
        serialized = json.dumps(x)
        core.normalize_mo_vri_region(x)
        assert x["land_rights_cost_mln"] == (123 if manual else None)
        assert "mo_vri_compensation_mln" not in x and "_mo_vri_event" not in x
        source = f"let inputs={serialized}; function classRegion(){{return 'msk'}} function fieldOrigins(){{return inputs._field_origin}}"
        shown, _ = page_blocks.run(source,
            "normalizeMoVriRegion(); console.log(JSON.stringify({fee:inputs.land_rights_cost_mln,hasComp:'mo_vri_compensation_mln' in inputs,hasEvent:'_mo_vri_event' in inputs}));")
        state = json.loads(shown)
        assert state == {"fee": 123 if manual else None, "hasComp": False, "hasEvent": False}


@pytest.mark.usefixtures("mo_december_2026")
def test_quick_xlsx_keeps_real_six_decimal_precision_for_compensation(monkeypatch):
    answer = site(monkeypatch, MYT, compensation=100000000)
    fee = answer["inputs"]["land_rights_cost_mln"]
    assert round(fee, 3) != round(fee, 6)
    monkeypatch.setattr(core, "mo_calculate", lambda request: answer)
    quick = core.vri_tep_quick("mo", MYT)
    parsed = core.parse_glavapu_xlsx(quick["file"], quick["filename"])
    assert parsed["mappings"]["inputs"]["land_rights_cost_mln"] == pytest.approx(fee, abs=1e-8, rel=0)
