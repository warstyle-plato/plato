"""Сверки воспроизводятся без сети и без отправки сообщений."""
from types import SimpleNamespace

import pytest

import main
core = main.core
ROWS = [{"type": "mkd", "spp_sqm": 20328, "base_cost_rub": 186939.25}]


@pytest.mark.parametrize("day,own,rent", [
    ("2026-10-28", 851.315, 850.473), ("2026-10-29", 872.448, 871.585)])
def test_application_date_not_publication_or_rerun(day, own, rent):
    for right, amount in [("ownership", own), ("lease", rent)]:
        request = core.VriManualRequest(application_date=day, land_right=right, rent_coeff=.1161, rows=ROWS)
        answer = core.vri_manual(request)
        assert answer["total_mln"] == amount
        assert answer["application_date"] == day
        if right == "lease":
            assert answer["rent_premium"]["fee_mln"] == amount
    assert grodno(day)["change_vri_mln"] == own


def test_fallback_is_not_an_export(monkeypatch):
    monkeypatch.setattr(core, "_glavapu_headless_available", lambda: False)
    monkeypatch.setattr(core, "_glavapu_tep_cached", lambda *a, **k: None)
    monkeypatch.setattr(core, "_glavapu_tep_store", lambda *a, **k: None)
    monkeypatch.setattr(core, "land_restrictions", lambda *a: {"area_ha": .5808, "restrict_ha": 0})
    monkeypatch.setattr(core, "_cadastral_analysis_for", lambda *a: {
        "territory": {"area_ha": .5808, "district": "Можайский"},
        "coefficients": {"rent": .1161, "base_cost_zh_high": 186939.25}})
    answer = core.cadastral_tep_server(core.CadastralAnalysisRequest(cadastral_numbers=CAD))
    assert answer["normalized"]["change_vri_mln"] == 872.448
    assert answer["source"]["fallback"] and not answer["source"].get("calculator_url")
    assert answer["source"]["scenario"]
    assert answer["source"]["as_of"] in answer["warnings"][0]
    assert "Сценарий" in answer["warnings"][0]
    assert answer["provenance"]
    for row in answer["provenance"].values():
        assert row["source"] == "developaid" and "выгрузка" not in row["text"]


def test_public_asset_uses_reviewed_rate():
    response = core._proxy_genplan("assets/index-B0jIwkVO.js", SimpleNamespace())
    assert b"constant_price_change:1.9775" in response.body
    assert b"constant_price_change:1.8964" not in response.body


CAD = "77:07:0008006:3"
ANALYSIS = {"territory": {"area_ha": .5808, "district": "Можайский"},
            "coefficients": {"rent": .1161, "base_cost_zh_high": 186939.25}}


def grodno(day, replay=False):
    book = core.vri_tep_quick("msk", CAD, application_date=day, analysis=ANALYSIS, replay=replay)
    return core.parse_glavapu_xlsx(book["file"], book["filename"])["normalized"]


def test_legacy_export_and_uncovered_date():
    assert grodno("2026-10-28", True)["change_vri_mln"] == 851.309
    with pytest.raises(core.HTTPException) as err:
        core.moscow_price_index("2026-07-29")
    assert err.value.status_code == 422


def test_cache_separates_application_days_and_current_scenario(monkeypatch):
    monkeypatch.setattr(core, "_core_api_url", lambda *a: "")
    monkeypatch.setattr(core, "_GLAVAPU_TEP_CACHE", {})
    monkeypatch.setattr(core, "_GLAVAPU_TEP_CACHE_SECONDS", 3600)
    monkeypatch.setattr(core, "_GLAVAPU_TEP_FALLBACK_CACHE_SECONDS", 3600)
    monkeypatch.setattr(core, "land_restrictions", lambda *a: {"area_ha": .5808, "restrict_ha": 0})
    monkeypatch.setattr(core, "_cadastral_analysis_for", lambda *a: ANALYSIS)
    monkeypatch.setattr(core, "_glavapu_headless_available", lambda: False)
    for day, expected in [("2026-10-28", 851.315), ("2026-10-29", 872.448),
                          (None, 872.448), ("2026-10-28", 851.315)]:
        result = core.cadastral_tep_server(core.CadastralAnalysisRequest(
            cadastral_numbers=CAD, application_date=day))
        assert result["source"]["application_date"] == day
        assert result["source"]["scenario"] == (day is None)
        assert result["normalized"]["change_vri_mln"] == expected
    assert len(core._GLAVAPU_TEP_CACHE) == 3



@pytest.mark.parametrize("day,expected", [
    ("2026-10-28", 851.315), ("2026-10-29", 872.448), (None, 872.448),
])
def test_forwarded_core_roundtrip_keeps_date_and_money(monkeypatch, day, expected):
    # Simulate the Render-to-core boundary with the real handler on both sides.
    # Only the cadastral/territory input is substituted by the known fixture.
    monkeypatch.setattr(core, "_GLAVAPU_TEP_CACHE", {})
    monkeypatch.setattr(core, "_glavapu_headless_available", lambda: False)
    monkeypatch.setattr(core, "land_restrictions", lambda *a: {"area_ha": .5808, "restrict_ha": 0})
    monkeypatch.setattr(core, "_cadastral_analysis_for", lambda *a: ANALYSIS)
    monkeypatch.setattr(core, "_core_api_url", lambda *a: "https://test.invalid")
    calls = []

    def core_post(url, payload, timeout):
        assert payload.get("application_date") == day
        with monkeypatch.context() as remote:
            remote.setattr(core, "_core_api_url", lambda *a: "")
            answer = core.cadastral_tep_server(core.CadastralAnalysisRequest(**payload))
        calls.append(answer)
        return answer

    monkeypatch.setattr(core, "_core_post", core_post)
    result = core.cadastral_tep_server(core.CadastralAnalysisRequest(
        cadastral_numbers=CAD, application_date=day))
    assert len(calls) == 1 and result is calls[0], "Подтверждённый ответ ядра должен вернуться без подмены"
    assert result["source"]["scenario"] is (day is None)
    assert result["source"]["application_date"] == day
    assert result["normalized"]["change_vri_mln"] == expected
    assert result["mappings"]["inputs"]["land_rights_cost_mln"] == expected

def test_unverified_or_missing_replacement_is_not_used(monkeypatch):
    old, new = sorted(core.MOSCOW_VRI_PRICE_INDEX, key=lambda row: row["effective_from"])
    for versions in ([old], [old, dict(new, reviewed=False)]):
        monkeypatch.setattr(core, "MOSCOW_VRI_PRICE_INDEX", versions)
        with pytest.raises(core.HTTPException) as err:
            core.moscow_price_index("2026-10-29")
        assert err.value.status_code == 422


def test_mishina_rounded_archive():
    for day, replay, expected in [("2026-08-16", True, 1289.919),
                                  ("2026-10-28", False, 1289.928),
                                  ("2026-10-29", False, 1321.949)]:
        fee = core.vri_manual_payment(
            [{"type": "mkd", "spp_sqm": 22785, "base_cost_rub": 229036.29}],
            .1281, rates_at=day, replay=replay)
        assert fee["total_mln"] == expected


def test_mishina_full_precision_from_live_analysis():
    analysis = {"territory": {"area_ha": .6509, "district": "Савеловский"},
                "coefficients": {"rent": .1281, "base_cost_zh_high": 229036.29}}
    book = core.vri_tep_quick("msk", "77:09:0004014:13", application_date="2026-12-22", analysis=analysis)
    result = core.parse_glavapu_xlsx(book["file"], book["filename"])
    assert result["normalized"]["change_vri_mln"] == 1321.746
    assert result["mappings"]["inputs"]["land_rights_cost_mln"] == 1321.746


@pytest.mark.parametrize("source", [
    {"fallback": True},
    {"format": "Формулы калькулятора ГлавАПУ — серверный расчёт DevelopAid"},
    {"format": "Штатный калькулятор ГлавАПУ"},
    {"format": "Штатный калькулятор ГлавАПУ", "scenario": True, "as_of": "2026-10-28"},
])
def test_old_core_cannot_restore_the_old_factor(monkeypatch, source):
    monkeypatch.setattr(core, "_core_api_url", lambda *a: "https://test.invalid")
    monkeypatch.setattr(core, "_core_post", lambda *a: {
        "source": source, "normalized": {"change_vri_mln": 851.309},
        "mappings": {"inputs": {"land_rights_cost_mln": 851.309}}})
    monkeypatch.setattr(core, "_GLAVAPU_TEP_CACHE", {})
    monkeypatch.setattr(core, "_glavapu_headless_available", lambda: False)
    monkeypatch.setattr(core, "land_restrictions", lambda *a: {"area_ha": .5808, "restrict_ha": 0})
    monkeypatch.setattr(core, "_cadastral_analysis_for", lambda *a: ANALYSIS)
    answer = core.cadastral_tep_server(core.CadastralAnalysisRequest(cadastral_numbers=CAD))
    assert answer["source"]["scenario"]
    assert answer["normalized"]["change_vri_mln"] == 872.448
    assert answer["mappings"]["inputs"]["land_rights_cost_mln"] == 872.448


@pytest.mark.parametrize("day,amount,net", [
    ("2026-10-28", 851.315, 821315000), ("2026-10-29", 872.448, 842448000)])
def test_project_and_phases_deduct_the_same_offset_once(day, amount, net):
    import io
    from openpyxl import load_workbook
    from xlsx_eval import Evaluator
    from tests.test_vri_phase_offset_once import project, phasing

    b = core.vri_tep_quick("msk", CAD, analysis=ANALYSIS, application_date=day)
    mapping = core.parse_glavapu_xlsx(b["file"], b["filename"])["mappings"]
    inputs, tep = project(vri_region="msk", mo_vri_compensation_mln=0, vri_relief_mode="none",
                          vri_obligation_date=day)
    inputs.update(mapping["inputs"])
    tep.update(mapping["tep"])
    inputs["vri_transfer_offset_mln"] = 30
    master = core.calculate(core.CalcRequest(inputs=inputs, tep=tep, rates=[]))
    phases = core.calculate_phased(core.PhasedCalcRequest(
        inputs=inputs, tep=tep, rates=[], phasing=phasing([40, 60])))
    assert master["capex"]["land_rights"] == pytest.approx(net, abs=.01)
    assert phases["consolidated"]["vri"]["totals"]["principal"] == pytest.approx(net, abs=.02)
    file, _, _ = core.build_project_workbook(inputs, tep, [], None, project_name="Гродненская")
    book = load_workbook(io.BytesIO(file))
    try:
        assert float(Evaluator(book).cell("Параметры модели", "B16")) == pytest.approx(amount, abs=1e-7)
    finally:
        book.close()
