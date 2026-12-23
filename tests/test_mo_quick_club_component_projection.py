"""Быстрая книга показывает известный клубный компонент, не всю категорию культуры."""
import copy
import io
from pathlib import Path

import openpyxl
import pytest

import main
from scripts import social_inputs

core = main.core
ROOT = Path(__file__).parents[1]


def _quantity(value):
    return float(str(value).replace(" ", "").replace(" ", "").replace(",", "."))


@pytest.fixture(scope="module")
def actual_cases():
    cases = []
    for density in (28000.0, 56000.0):
        result = core.mo_calculate(core.MoCalculateRequest(
            query="", site_area_ha=1.0, density_sqm_per_ha=density, district=""))
        social = result["social"]
        norms_before = copy.deepcopy(core.MO_NORMS_DEFAULT)
        quick = core.vri_tep_quick("mo", "", site_area_ha=1.0, density_sqm_per_ha=density)
        assert core.MO_NORMS_DEFAULT == norms_before
        book = openpyxl.load_workbook(io.BytesIO(quick["file"]), read_only=True, data_only=False)
        rows = {str(row[0]): row for row in book["ТЭП"].iter_rows(values_only=True)
                if row and row[0] is not None}
        book.close()
        component = next(part for part in social["public_premises"]
                         if part.get("component_id") == core.MO_CLUB_COMPONENT_ID)
        cases.append((result, component, rows))
    return cases


@pytest.mark.parametrize("index", [0, 1])
def test_actual_main_core_component_reaches_real_returned_xlsx(actual_cases, index):
    result, club, rows = actual_cases[index]
    social = result["social"]
    assert _quantity(rows["40"][3]) == pytest.approx(round(club["gba_sqm"] / 1000, 3))
    assert club["gba_sqm"] > 0 and "тыс.кв.м." == rows["40"][2]
    assert "Клубные помещения" in rows["40"][1] and "учтённая общая площадь" in rows["40"][1]
    assert "прочерк: нет расчёта" in rows["40"][1]
    assert "проектный сценарий" in rows["40"][1]
    assert "применимость нормы не подтверждена" in rows["40"][1]
    assert any("Клубные помещения" in warning and "проектный сценарий" in warning
               and "не подтверждает нормативное обязательство" in warning
               for warning in result["warnings"])
    municipal = [part["gba_sqm"] for part in social["public_premises"]
                 if part["label"] == "Городские службы"]
    if not municipal:
        assert rows["41"][3] == "—"
    else:
        assert len(municipal) == 1 and _quantity(rows["41"][3]) == pytest.approx(round(municipal[0] / 1000, 3))
    assert "общий итог не рассчитан" in rows["41"][1]  # Легенда значения «прочерк».
    assert _quantity(rows["37"][3]) > 0  # Тот же реальный лист и единицы прочитаны.
    assert social["public_premises_sqm"] == pytest.approx(
        sum(part["gba_sqm"] for part in social["public_premises"]), abs=.02)
    assert result["tep"]["ground_commercial"]["total_area"] == social["public_premises_sqm"]


def test_two_actual_population_cases_preserve_component_scaling(actual_cases):
    first, second = actual_cases
    assert second[0]["social"]["population"] > first[0]["social"]["population"] > 0
    assert second[1]["gba_sqm"] / first[1]["gba_sqm"] == pytest.approx(
        second[0]["social"]["population"] / first[0]["social"]["population"])


@pytest.mark.parametrize("parts,expected", [
    ([{"component_id": "club_premises", "gba_sqm": 0}], 0.0),
    ([{"component_id": "club_premises", "gba_sqm": 37.25}], 37.25),
    ([], None),
    ([{"component_id": "club_premises", "gba_sqm": None}], None),
    ([{"label": "Учреждения клубного типа", "gba_sqm": 37.25}], 37.25),
    ([("Учреждения клубного типа", 37.25)], 37.25),
    ([("Учреждения клубного типа", 0)], 0.0),
    ([{"label": "Учреждения клубного типа", "gba_sqm": 0}], 0.0),
    ([{"label": "учреждения клубного типа", "gba_sqm": 37.25}], None),
    ([{"label": "Культура и досуг", "gba_sqm": 37.25}], None),
    ([{"component_id": None, "label": "Учреждения клубного типа", "gba_sqm": 37.25}], None),
    ([{"component_id": "another_component", "gba_sqm": 37.25}], None),
    ([{"component_id": "club_premises", "gba_sqm": "0"}], None),
    ([{"component_id": "club_premises", "gba_sqm": False}], None),
    ([{"component_id": "club_premises", "gba_sqm": float("nan")}], None),
    ([{"component_id": "club_premises", "gba_sqm": float("inf")}], None),
    ([{"component_id": "club_premises", "gba_sqm": 0},
      {"component_id": "club_premises", "gba_sqm": 37.25}], None),
])
def test_explicit_component_zero_and_missing_are_distinct(parts, expected):
    assert core._mo_public_component_area({"public_premises": parts}, core.MO_CLUB_COMPONENT_ID) == expected


@pytest.mark.parametrize("missing", [False, True], ids=["known-zero", "missing"])
def test_controlled_component_state_reaches_export_without_a_fabricated_zero(actual_cases, monkeypatch, missing):
    result = copy.deepcopy(actual_cases[0][0])
    parts = result["social"]["public_premises"]
    if missing:
        result["social"]["public_premises"] = [part for part in parts
            if part.get("component_id") != core.MO_CLUB_COMPONENT_ID]
    else:
        next(part for part in parts if part.get("component_id") == core.MO_CLUB_COMPONENT_ID)["gba_sqm"] = 0
    # Consumer-only control; the two ordinary end-to-end cases above do not
    # substitute the producer, table or returned workbook cells.
    monkeypatch.setattr(core, "mo_calculate", lambda request: result)
    quick = core.vri_tep_quick("mo", "", site_area_ha=1, density_sqm_per_ha=28000)
    book = openpyxl.load_workbook(io.BytesIO(quick["file"]), read_only=True, data_only=False)
    row = next(row for row in book["ТЭП"].iter_rows(values_only=True) if str(row[0]) == "40")
    book.close()
    assert row[3] == ("—" if missing else "0,000")


def test_legacy_tuple_components_reach_the_same_known_club_cell(actual_cases, monkeypatch):
    result = copy.deepcopy(actual_cases[0][0])
    social = result["social"]
    club = next(part for part in social["public_premises"]
                if part.get("component_id") == core.MO_CLUB_COMPONENT_ID)
    social["public_premises"] = [(part["label"], part["gba_sqm"]) for part in social["public_premises"]]
    monkeypatch.setattr(core, "mo_calculate", lambda request: result)
    quick = core.vri_tep_quick("mo", "", site_area_ha=1, density_sqm_per_ha=28000)
    book = openpyxl.load_workbook(io.BytesIO(quick["file"]), read_only=True, data_only=False)
    rows = {str(row[0]): row for row in book["ТЭП"].iter_rows(values_only=True) if row and row[0] is not None}
    book.close()
    assert _quantity(rows["40"][3]) == pytest.approx(round(club["gba_sqm"] / 1000, 3))
    assert _quantity(rows["37"][3]) > 0 and rows["41"][3] == "—"


@pytest.mark.parametrize("values,expected", [
    ([0], "0,000"), ([37.25], "0,037"), ([None], "—"),
    ([False], "—"), ([0, 0], "—"),
])
def test_only_one_explicit_city_services_total_can_replace_the_missing_marker(actual_cases, monkeypatch, values, expected):
    result = copy.deepcopy(actual_cases[0][0])
    parts = result["social"]["public_premises"]
    result["social"]["public_premises"] = [part for part in parts if part["label"] != "Городские службы"] + [
        {"label": "Городские службы", "gba_sqm": value} for value in values]
    # This tests the consumer's explicit total only. It never aggregates
    # MFC/police or changes any real producer's category completeness.
    monkeypatch.setattr(core, "mo_calculate", lambda request: result)
    quick = core.vri_tep_quick("mo", "", site_area_ha=1, density_sqm_per_ha=28000)
    book = openpyxl.load_workbook(io.BytesIO(quick["file"]), read_only=True, data_only=False)
    row = next(row for row in book["ТЭП"].iter_rows(values_only=True) if str(row[0]) == "41")
    book.close()
    assert row[3] == expected


def _consumer_rows(payload, monkeypatch):
    monkeypatch.setattr(core, "mo_calculate", lambda request: payload)
    quick = core.vri_tep_quick("mo", "", site_area_ha=1, density_sqm_per_ha=28000)
    book = openpyxl.load_workbook(io.BytesIO(quick["file"]), read_only=True, data_only=False)
    rows = {str(row[0]): row for row in book["ТЭП"].iter_rows(values_only=True) if row and row[0] is not None}
    book.close()
    return rows


@pytest.mark.parametrize("kind", ["club", "municipal"])
@pytest.mark.parametrize("value,expected", [
    (0, "0,000"), (None, "—"), (False, "—"), (True, "—"),
    (float("nan"), "—"), (float("inf"), "—"), ("not-an-area", "—"), (-1.0, "—"),
])
def test_invalid_component_reaches_the_actual_workbook_marker(actual_cases, monkeypatch, kind, value, expected):
    payload = copy.deepcopy(actual_cases[0][0])
    parts = payload["social"]["public_premises"]
    if kind == "club":
        next(part for part in parts if part.get("component_id") == core.MO_CLUB_COMPONENT_ID)["gba_sqm"] = value
        code = "40"
    else:
        payload["social"]["public_premises"] = [part for part in parts if part["label"] != "Городские службы"] + [
            {"label": "Городские службы", "gba_sqm": value}]
        code = "41"
    assert _consumer_rows(payload, monkeypatch)[code][3] == expected


@pytest.mark.parametrize("kind", ["club", "municipal"])
@pytest.mark.parametrize("value", ["not-an-area", -1.0])
def test_legacy_tuple_invalid_components_use_the_same_marker(actual_cases, monkeypatch, kind, value):
    payload = copy.deepcopy(actual_cases[0][0])
    parts = [(part["label"], part["gba_sqm"]) for part in payload["social"]["public_premises"]]
    label = "Учреждения клубного типа" if kind == "club" else "Городские службы"
    payload["social"]["public_premises"] = [(name, area) for name, area in parts if name != label] + [(label, value)]
    assert _consumer_rows(payload, monkeypatch)["40" if kind == "club" else "41"][3] == "—"


@pytest.mark.parametrize("duplicate", [False, True])
def test_unchanged_rows_37_to_39_keep_previous_coercion_and_last_value_order(actual_cases, monkeypatch, duplicate):
    payload = copy.deepcopy(actual_cases[0][0])
    parts = [part for part in payload["social"]["public_premises"] if part["label"] not in (
        "Торговые объекты", "Бытовое обслуживание", "Общественное питание")]
    parts += [("Торговые объекты", "123.45"), ("Бытовое обслуживание", None), ("Общественное питание", False)]
    if duplicate:
        parts.append(("Бытовое обслуживание", 20))
    payload["social"]["public_premises"] = parts
    rows = _consumer_rows(payload, monkeypatch)
    assert [rows[str(code)][3] for code in (37, 38, 39)] == ["0,123", "0,020" if duplicate else "0,000", "0,000"]


@pytest.mark.parametrize("name", ["MO_CLUB_COMPONENT_ID", "MO_PUBLIC_PREMISE_COMPONENT_IDS",
                                  "_mo_public_component_area"])
def test_every_new_transport_owner_is_explicitly_in_the_critical_boundary(name):
    assert name in social_inputs.BOUNDARY["engine/mo_calc.py"].split()
    code, _ = social_inputs.boundary(lambda path: (ROOT / path).read_text())
    assert "engine/mo_calc.py:" + name in code


def test_nonnumeric_component_identity_change_is_visible_to_the_critical_guard():
    read = lambda path: (ROOT / path).read_text()
    code, _ = social_inputs.boundary(read)
    def changed(path):
        source = read(path)
        return (source.replace('MO_CLUB_COMPONENT_ID = "club_premises"',
                               'MO_CLUB_COMPONENT_ID = "different_component"', 1)
                if path == "engine/mo_calc.py" else source)
    mutated, _ = social_inputs.boundary(changed)
    key = "engine/mo_calc.py:MO_CLUB_COMPONENT_ID"
    assert mutated[key] != code[key]
