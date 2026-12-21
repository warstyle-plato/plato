"""Проверенный текст 1/50 не подтверждает неизвестное назначение помещений."""
import json
from pathlib import Path

import pytest
import main
import parking_norms as parking
from scripts import social_inputs

core = main.core
ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("function", ["", " ", "unknown", "gym", "built_in"])
def test_unknown_function_keeps_the_number_and_names_missing_facts(function):
    got = parking.mo_required(function, 51)
    assert got["required_spaces_min"] == got["required_spaces_max"] == got["required_spaces"] == 2
    assert got["source_confirmed"] is True
    assert got["applicability_confirmed"] is False
    assert "назначение" in got["reason"] and "первом этаже" in got["reason"]
    assert "многоуровневый паркинг" in got["reason"]
    assert any("расчётный сценарий" in x for x in got["assumptions"])
    manual = parking.mo_required(function, 51, design_mode="manual", manual_spaces=7)
    assert manual["required_spaces"] == 7 and manual["applicability_confirmed"] is False


def test_project_consumers_keep_the_gap_visible_without_changing_the_total():
    inputs = dict(core.DEFAULT_INPUTS, vri_region="mo")
    tep = {"ground_commercial": {"total_area": 1000}}
    demand = core.parking_demand(inputs, tep)
    row, = [r for r in demand["rows"] if r["tep_key"] == "ground_commercial"]
    assert row["required_spaces"] == 20
    assert row["applicability_confirmed"] is False
    assert any(row["reason"] in line for line in demand["missing"])
    total = core.project_parking_requirement(inputs, tep, demand)
    assert total["attached"] == 20
    assert any(row["reason"] in line for line in total["missing"])
    mixed = parking.mixed_use_required([dict(jurisdiction="mo", function="unknown", value=1000)])
    assert mixed["required_spaces"] == 20
    assert mixed["parts"][0]["applicability_confirmed"] is False
    assert any("расчётный сценарий" in line for line in mixed["assumptions"])


def test_source_exclusions_and_table_ranges_are_preserved():
    for function in ("clinic", "kindergarten"):
        assert parking.mo_required(function, 51)["required_spaces"] is None
    office = parking.mo_required("office", 1000)
    assert [office[k] for k in ("norm_denominator_min", "norm_denominator_max")] == [50, 60]
    assert office["applicability_confirmed"] is None
    assert not office["reason"]
    review = json.loads((ROOT / "docs/normative/social-review.json").read_text())
    assert review["positions"]["MO_FALLBACK_DENOMINATOR"]["level"] == "primary"
    with pytest.raises(ValueError, match="341"):
        social_inputs.accept(social_inputs.build(core))
