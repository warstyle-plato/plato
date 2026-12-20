from datetime import date, timedelta
from decimal import Decimal

import pytest

import main
import normative_parameters as audit
from normative_sources import moscow_rule

core = main.core


@pytest.mark.parametrize("key,field,start,journal,value", [
    ("msk.lease", "application_date", "2021-12-30", "2021-12-30", 1.001),
    ("msk.own", "application_date", "2022-04-01", "2021-12-30", 1.00001),
    ("msk.spread", "obligation_date", "2024-08-27", "2024-09-10", 3),
])
def test_first_evidenced_version(key, field, start, journal, value):
    eve = date.fromisoformat(start) - timedelta(days=1)
    assert moscow_rule(key, field, eve)["status"] == "model"
    rule = moscow_rule(key, field, start)
    assert rule["value"] == value and rule["status"] == "verified"
    assert rule["journal_date"] == journal and rule["source"] == rule["primary"]
    with pytest.raises(ValueError):
        moscow_rule(key, "journal_date", journal)


@pytest.mark.parametrize("kind", ["residential", "hotel"])
def test_survey_762(kind):
    facts = dict(registered=date(2020, 4, 9), approved_pmt=True, increased=True,
                 kind=kind, joint_gzk=False)
    def review(day=8, **change):
        return audit.surveying_review(date(2025, 4, day), **dict(facts, **change))
    assert review(7) == audit.UNKNOWN
    assert review() == "survey"
    assert review(9) == review(10) == "outside"
    assert review(increased=False) == review(approved_pmt=False) == "outside"
    assert review(registered=None) == review(increased=None) == audit.UNKNOWN
    special = dict(joint_gzk=True, decision=date(2024, 12, 23), residential_pzz=True, pmt_decided=True)
    assert review(**special) == "exception"
    for change in [dict(joint_gzk=False), dict(residential_pzz=False), dict(pmt_decided=False),
                   dict(decision=date(2024, 12, 24))]:
        assert review(**dict(special, **change)) == "survey"
    assert review(**dict(special, pmt_decided=None)) == audit.UNKNOWN
    facts.update(registered=date(2024, 2, 29))
    assert audit.surveying_review(date(2029, 2, 28), **facts) == audit.UNKNOWN
    assert audit.surveying_review(date(2029, 3, 1), **facts) == "outside"


@pytest.mark.parametrize("arch,seventh,tail", [(True, 8, 9), (False, 9, 10)])
def test_82_seventh_is_not_tail(arch, seventh, tail):
    def rate(day=2, height=301, expired=False, commissioned=False):
        return audit.seventh_year_review(date(2026, 2, day), height=height,
            expired=expired, commissioned=commissioned, arch_confirmed=arch)
    assert rate(1) is rate(height=300) is rate(commissioned=True) is None
    assert rate(height=300.01) == seventh
    assert rate(expired=True) == tail


@pytest.mark.parametrize("amount,own,lease", [
    (99_999_999, 12, 12), (100_000_000, None, 36), (100_000_001, 36, 36),
    (500_000_000, 36, 36), (500_000_001, 72, 90)])
def test_terms_do_not_transfer_between_rights(amount, own, lease):
    for right, expected in [("ownership", own), ("lease", lease)]:
        assert audit.installment_review(amount, right=right, months_left=90) == expected
        if expected:
            assert audit.installment_review(amount, right=right, months_left=8) == 8
    if own:
        assert core.vri_msk_term_limit(amount) * 12 == own


def test_official_grodno_rows_through_import_and_fee():
    rows = {r["id"]: r for r in audit.compare(core, {}, "2026-12-20")}
    for key, value in [("quarter_pi", 186939.25), ("quarter_kr", .1161)]:
        assert rows[key]["actual"] == rows[key]["expected"] == value
        assert rows[key]["status"] == audit.UNKNOWN
    for right, denominator in [("ownership", "1.00001"), ("lease", "1.001")]:
        expected = Decimal("186939.25") * 20328 * Decimal(".1161") * Decimal("1.9775") / Decimal(denominator)
        fee = core.vri_manual_payment([dict(type="mkd", spp_sqm=20328, base_cost_rub=186939.25)],
                                      .1161, land_right=right, rates_at="2026-10-29")
        assert fee["total_mln"] == float(round(expected / 1000000, 3))


@pytest.mark.parametrize("gross,ksu,used", [
    (None, 500, None), (0, 50, 0), (.99, 1, .99), (1, 2, 1), (2, 0, 2),
    (100, -1, 100), (100, 98.99, 1.01), (100, 99, 1), (100, 150, 1)])
def test_ksu_floor_and_applied_ceiling(gross, ksu, used):
    result = core.mo_vri_compensation(gross, ksu)
    assert result["payment_used_rub"] == used
    if gross and used != gross:
        assert result["compensation_applied_rub"] == round(gross - used, 2)


def test_solmanovo_48_zero_and_negative_delta_are_policy():
    facts = dict(upks_target=8747.63, upks_average_oks=116541.94, apartments_sqm=65361,
                 upks_quarter_oks=98419.8, kd=.1, market_price_rub_per_sqm=223135)
    def run(ks, **changes):
        return core.mo_vri_payment([dict(area_sqm=21787, permitted_use="2.6", cadastral_value_rub=ks)],
                                   **dict(facts, **changes))
    regular = run(163898589.99)
    assert regular["delta_rub"] == 26686024.82 and regular["payment_rub"] == 1231635724.16
    same = run(21787 * 8747.63)
    assert same["payment_rub"] is None and same["payment_used_rub"] == 1231648040.52
    negative = run(200000000)
    assert negative["payment_used_rub"] == regular["payment_used_rub"]
    for result in same, negative:
        assert "решению владельца" in " ".join(result["warnings"])
    assert run(100, kd=None)["payment_used_rub"] is None
    assert run(100, upks_quarter_oks=None)["upks_p"] == 116541.94


def test_mo_tep_default_is_project_assumption(monkeypatch):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")
    def calculate(**options):
        return core.mo_calculate(core.MoCalculateRequest(site_area_ha=2.1787,
            district="Одинцовский городской округ", **options))
    model = calculate()
    assert model["density_sqm_per_ha"] == 30000
    assert model["social"]["apartments_sqm"] == 65361
    assert model["balance"]["remaining_ha"] == -.6056
    assert any("не помещается" in note for note in model["warnings"])
    assert calculate(density_sqm_per_ha=20000)["social"]["apartments_sqm"] == 43574
    assert next(row for row in audit.inventory() if row["id"] == "mo.density")["kind"] == "допущение"
