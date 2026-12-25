"""Независимые результаты и наблюдаемые пути московских ВРИ и аренды."""
from collections import defaultdict
from datetime import date
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import pytest

import developaid_land_rent as rent
import main
import normative_parameters as params
import normative_sources as sources
import v4_land_rent as excel

core = main.core
START = date(2027, 1, 1)
END = date(2034, 1, 1)
# Контрольный сводный текст и условия приведены в docs/normative/land_rent_presets_2026-06.md.
SCALES = {
    "msk_mkd_3_2": ([1.5, 1.5, 3, 5, 7, 8, 10], 36000000),
    "msk_mkd_arch_confirmed": ([1.35, 1.35, 2.7, 4.5, 6.3, 7.2, 9], 32400000),
}


@pytest.fixture
def calls():
    """Фиксируем вызовы даже у загруженных через exec и импортированных функций."""
    prior = sys.getprofile()
    seen = set()
    def record(frame, event, arg):
        if event == "call":
            seen.add(frame.f_code)
    sys.setprofile(record)
    try:
        yield seen
    finally:
        sys.setprofile(prior)


@pytest.mark.parametrize("mode", SCALES)
def test_rent_seven_years_page_excel_and_engine(mode, calls):
    expected, total = SCALES[mode]
    inputs = dict(land_right="lease", vri_region="msk", land_rent_mode=mode,
                  land_rent_regime_start=START.isoformat(), land_rent_cadastral_mln=100,
                  land_rent_preset_confirmed=True)
    result = rent.build(inputs, START, END)
    assert result["rent_rule"]["status"] == "model"
    assert result["rent_rule"]["as_of"] == START.isoformat()
    assert [r["rate_pct"] for r in result["annual_rows"]] == expected
    assert result["construction_total"] == pytest.approx(total)
    assert sum(result["monthly"].values()) == pytest.approx(total)
    sheet = excel.build_sheet(inputs, result, defaultdict(int), project_start_formula="DATE(2027,1,1)",
                              rve_formula="DATE(2034,1,1)", months=84)
    root = ET.fromstring(sheet)
    rates = [float(root.find(f".//{{*}}c[@r='D{22+i}']/{{*}}v").text) for i in range(7)]
    assert rates == expected
    formula = root.find(".//{*}c[@r='I16']/{*}f").text
    assert "Ставки изменены вручную" in formula
    assert all(f"D{22+i}-{float(rate)}" in formula for i, rate in enumerate(expected))
    spec, _ = json.JSONDecoder().raw_decode(core.PAGE.split("const LAND_RENT_SPEC=", 1)[1])
    preset = spec["presets"][mode]
    assert [*preset["rates"], preset["tail_rate_pct"]] == expected
    assert {rent.build.__code__, sources.moscow_rule.__code__, excel.build_sheet.__code__} <= calls


@pytest.mark.parametrize("amount,years", [
    (99999999, 1), (100000000, 1), (100000001, 3),
    (499999999, 3), (500000000, 3), (500000001, 6)])
def test_moscow_installment_output(amount, years, calls):
    result = core.build_vri_schedule(dict(vri_region="msk", vri_payment_mode="installment",
        vri_obligation_date_mode="at_rns", rate_start_pct=12), amount, START)
    assert len(result["rows"]) == 4 * years
    assert result["totals"]["principal"] == pytest.approx(amount)
    assert result["rows"][-1]["balance_after"] == pytest.approx(0)
    assert {core.vri_msk_term_limit.__code__, sources.moscow_rule.__code__} <= calls


def test_bot_fallback_import_and_baseline_recalc(monkeypatch, calls):
    monkeypatch.setattr(core, "cadastral_tep_server", lambda *_: {"source": {"fallback": True}})
    monkeypatch.setattr(core, "analyze_cadastral_territory", lambda *_: {
        "territory": {"area_ha": .5808, "district": "Можайский", "cadastral_quarter": "77:07:0008006"},
        "coefficients": {"rail": .75, "business_outside_ttc": .7, "rent": .1161,
                         "base_cost_zh_high": 186939.25}})
    monkeypatch.setattr(core, "land_restrictions", lambda *args: {"restrict_ha": 0, "area_ha": .5808})
    book = core.vri_tep_moscow(params.MSK)
    export = core.parse_glavapu_xlsx(book["file"], book["filename"])
    assert export["source"]["fallback"] and "Сценарий" in export["source"]["date_label"]
    base = export["normalized"]
    assert base["change_vri_mln"] == 872.448 and base["vri_basis_date"] == book["as_of"]
    assert base["price_k1"] == 1.9775
    client = TestClient(core.app)
    areas = dict(residential_living_spp_sqm=19000, ground_commercial_spp_sqm=1328,
                 nonres_spp_by_use={"office": 65000}, land_right="lease")
    response = client.post("/tep/recalc-from-baseline", json={"baseline": base, "areas": areas})
    assert response.status_code == 200
    result = response.json()
    assert result["vri_total_mln"] == round(872.448 * 1.00001 / 1.001, 3)
    assert [r["id"] for r in result["division_rules"]] == ["msk.own", "msk.lease"]
    assert result["rent_premium"]["fee_mln"] == result["vri_total_mln"]
    assert {core.vri_tep_quick.__code__, core.vri_manual_payment.__code__,
            core.parse_glavapu_xlsx.__code__, sources.moscow_rule.__code__} <= calls


def test_new_rent_version_isolated_by_date_and_not_by_rerun(monkeypatch):
    rows = sources._editions()
    row = next(r for r in rows if r["id"] == "msk.rent.ordinary")
    change = dict(row, status="verified", checked="2026-12-20", effective_from="2027-01-01",
                  value={"rates": [2, 2, 3, 5, 7, 8], "tail_rate_pct": 10})
    monkeypatch.setattr(sources, "_editions", lambda: (*rows, change))
    for year, amount in [(2026, 1500000), (2027, 2000000)]:
        start = date(year, 1, 1)
        result = rent.build(dict(land_right="lease", land_rent_mode="msk_mkd_3_2",
            vri_region="msk", land_rent_regime_start=start.isoformat(), land_rent_cadastral_mln=100,
            land_rent_preset_confirmed=True), start, date(year+1, 1, 1))
        assert result["construction_total"] == pytest.approx(amount)
    for invalid in [dict(change, checked=None), dict(change, source=""),
                    dict(change, date_field="publication"), dict(change, status="candidate")]:
        monkeypatch.setattr(sources, "_editions", lambda: (*rows, invalid))
        with pytest.raises(ValueError):
            sources.moscow_rule(row["id"], "regime_start", START)
    monkeypatch.setattr(sources, "_editions", lambda: (*rows, change, change))
    with pytest.raises(ValueError):
        sources.moscow_rule(row["id"], "regime_start", START)


def test_watch_actual_cash_schedule_without_false_legal_confirmation():
    rows = params.moscow_contract(core, "2028-02-29")
    assert [row["actual"] for row in rows[:4]] == [*[s[0] for s in SCALES.values()], [1, 3, 3, 6], 3]
    assert [(r["actual"], r["expected"]) for r in rows[4:]] == [
        (10, 9), (9, 8), ([12, 36, 36, 72], [36, 36, 36, 48])]
    assert all(r["status"] == params.UNKNOWN and not r["confirmed"] for r in rows)


def test_solmanovo_inputs_from_site_and_source_pack():
    pay, social = params.solmanovo(core)
    assert [pay[k] for k in ("kd", "market_price_rub_per_sqm", "upks_target", "upks_average_oks", "upks_p")] == [
        .1, 223135, 8747.63, 116541.94, 98419.8]
    assert social["population"] == 2335
    assert [social[k]["places"] for k in ("kindergarten", "school")] == [117, 275]
    assert [social["parking"][k+"_spaces"] for k in ("permanent", "temporary")] == [749, 71]


def test_module_gate_is_sensitive_to_regime_source_and_tail():
    import copy
    from scripts.moscow_money_gate import structure, acceptance
    import normatives_registry
    acts = {a["id"]: a for a in normatives_registry._load_registry()}
    assert not list(structure(acts, params.inventory()))
    assert any("msk.rent.arch" in e for e in acceptance(acts, params.inventory()))
    for change in ({"date_field": "published_at"}, {"unit": ""}, {"value": {"rates": [1]}}):
        bad = copy.deepcopy(acts)
        bad["moscow-273pp-land-rent"]["calculation_editions"][-1].update(change)
        assert list(structure(bad, params.inventory()))


def test_page_uses_calculated_version_only_for_matching_preset_and_anchor():
    import subprocess
    js = (Path(__file__).parents[1] / "land_rent_client.js").read_text()
    js = js[js.index("function landRentSelectedPreset"):js.index("function landRentCopyPreset")]
    check = """
    const LAND_RENT_SPEC={presets:{one:{rates:[1],rule_id:"abc"}}};
    const inputs={land_rent_regime_start:"2027-01-01"};
    const rule={id:"abc",as_of:"2027-01-01",value:{rates:[2],tail_rate_pct:3}};
    function landRentResult(){return {rent_rule:rule}}
    if(landRentSelectedPreset('one').rates[0]!==2)throw Error("version");
    rule.as_of="2026-01-01";
    if(landRentSelectedPreset('one').rates[0]!==1)throw Error("date");
    """
    subprocess.run(["node", "-e", js + check], check=True)


def test_project_defaults_match_selected_model_and_manual_override():
    for field in ("vri_interest_spread_pp", "vri_periodicity_months"):
        assert core.DEFAULT_INPUTS[field] == core.VRI_DEFAULTS[field] == 3
    schedule = core.build_vri_schedule(dict(vri_region="msk", vri_payment_mode="installment",
        vri_interest_spread_pp=4.5), 100000000, START)
    assert schedule["settings"]["spread"] == .045
