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
def test_scenario_is_not_a_charge(monkeypatch, cad):
    answer = site(monkeypatch, cad)
    fee = answer["vri"]
    assert fee["event"]["status"] == CASES[cad][-2]
    assert fee["event"]["payable_rub"] is None
    assert fee["scenario"]["payment_used_rub"] == pytest.approx(CASES[cad][-1], abs=.01)
    assert fee["payment_used_mln"] is fee["payment_before_compensation_rub"] is None
    assert answer["inputs"]["land_rights_cost_mln"] is None
    assert not core.vri_payment_active(answer["inputs"])
    assert core.vri_cadastral_change_date(answer["inputs"], core.date(2027, 1, 1)) is None
    assert core._telegram_mo_vri_fee(fee) == "не рассчитана"


def test_no_compensation_or_double_count_without_event(monkeypatch):
    answer = site(monkeypatch, SOL, checked=False, compensation=100000000)
    fee = answer["vri"]
    assert fee["event"]["status"] == "unverified"
    assert fee["scenario"]["payment_used_rub"] == pytest.approx(1131635724.16, abs=.01)
    assert fee["compensation_applied_rub"] is None
    assert "mo_vri_compensation_mln" not in answer["inputs"]
    assert core.mo_vri_applied_details(dict(answer["inputs"], _mo_calc=answer)) == {}


def test_both_templates_and_project_book(monkeypatch):
    answer = site(monkeypatch, SOL)
    monkeypatch.setattr(core, "mo_calculate", lambda request: answer)
    quick = core.vri_tep_quick("mo", SOL)
    assert "не установлена" in quick["card"]
    parsed = core.parse_glavapu_xlsx(quick["file"], quick["filename"])
    assert parsed["mappings"]["inputs"]["land_rights_cost_mln"] is None
    manual = core.parse_manual_tep_xlsx(quick["template_file"], quick["template_filename"])
    assert manual["inputs"]["land_rights_cost_mln"] is None
    x = {**core.DEFAULT_INPUTS, **answer["inputs"], "vri_region": "mo"}
    assert not core.vri_payment_active(x)
    model = core.calculate(core.CalcRequest(inputs=x, tep=answer["tep"], rates=[]))
    assert model["capex"]["land_rights"] == 0
    assert model["mo_vri_event"]["payable_rub"] is None
    assert model["mo_vri_event"]["model_amount_mln"] is None
    book, _, _ = core.build_project_workbook(x, answer["tep"], [], None, project_name="Солманово")
    with zipfile.ZipFile(io.BytesIO(book)) as archive:
        xml = "".join(archive.read(p).decode() for p in archive.namelist() if p.startswith("xl/worksheets/sheet") and p.endswith(".xml"))
    assert "Не подтверждена необходимость смены ВРИ" in xml
    assert "1231.636" not in xml


def test_unpatched_remote_core_cannot_supply_a_charge(monkeypatch):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "https://test.invalid")
    monkeypatch.setattr(core, "_core_post", lambda *a: {"inputs": {"land_rights_cost_mln": 1231.636}})
    with pytest.raises(core.HTTPException) as caught:
        core.mo_calculate(core.MoCalculateRequest(query=SOL))
    assert caught.value.status_code == 503
