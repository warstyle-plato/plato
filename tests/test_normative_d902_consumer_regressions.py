"""Saved-result consumer regressions independently reproduced on d902.

Confirmed rows here are synthetic typed-contract controls, not legal admission.
"""
import copy
import io
import json

import main
import pytest

from scripts import social_inputs as gate
from tests import page_blocks
from tests.test_normative_known_office_readiness import office_project
from tests.test_normative_parking_method_labels import full_moscow_project

core = main.core
EXCLUSION = "приобъектные места нежилья не учтены"


def confirmed_saved_counts(bundle, built, required):
    candidate = copy.deepcopy(bundle)
    parking = candidate["consolidated"]["parking"]
    parking["rows"] = [{"jurisdiction": core.parking_norms.MOSCOW_OBLAST,
                        "required_spaces": 20, "source_confirmed": True,
                        "current_edition_confirmed": True, "applicability_confirmed": True}]
    parking["social_rows"] = []
    parking["required_total"], parking["social_required_total"] = 20, 0
    parking["project_required"] = {"total": required, "attached": 20, "social": 0,
        "residents_permanent": 0, "residents_guest": 0, "estimate": False, "missing": []}
    parking["provision"] = {"built": built, "required": required}
    return candidate


@pytest.mark.parametrize("built,required", [(916, None), (0, None), (None, 936),
                                          (0, 936), (0, 0)])
def test_known_operands_are_derived_even_without_a_basis_note(office_project, built, required):
    _, _, bundle = office_project
    candidate = confirmed_saved_counts(bundle, built, required)
    before = copy.deepcopy(candidate)
    view = core.parking_provision_view(candidate["consolidated"]["parking"])
    assert view["basis_readiness"]["status"] == "confirmed"
    assert view["basis_note"] == "" and view["missing"] == []
    hints = core._v4_finance_hints(candidate)
    assert hints["parking_provision"] == {
        "built": built, "required": required, "basis_note": ""}
    assert candidate == before


@pytest.mark.parametrize("built", [916, 0])
def test_actual_saved_result_export_keeps_known_numerator_without_a_note(office_project, built):
    import openpyxl
    import v4_dashboard
    from xlsx_eval import Evaluator

    inputs, tep, bundle = office_project
    candidate = confirmed_saved_counts(bundle, built, None)
    before = copy.deepcopy(candidate)
    # Supported saved-result path: hints come from their normal owner, not a
    # hand-made parking hint or a worksheet edit. Fresh standalone is tested
    # separately without supplied finance_hints.
    hints = core._v4_finance_hints(candidate)
    assert hints["parking_provision"]["basis_note"] == ""
    payload, _, _ = core.build_project_workbook(inputs, tep, [], None, finance_hints=hints)
    book = openpyxl.load_workbook(io.BytesIO(payload), data_only=False)
    try:
        data = book[v4_dashboard.DATA_SHEET]
        built_cell = f'C{v4_dashboard.DATA_ROWS["parking_built_total"]}'
        required_cell = f'C{v4_dashboard.DATA_ROWS["parking_required_total"]}'
        ratio_cell = f'C{v4_dashboard.DATA_ROWS["parking_provision"]}'
        assert data[built_cell].value == built
        assert data[required_cell].value is None
        assert "COUNT(" in data[ratio_cell].value
        assert Evaluator(book).cell(v4_dashboard.DATA_SHEET, ratio_cell) == ""
        assert candidate == before
    finally:
        book.close()


def test_total_estimate_note_uses_the_same_clean_basis_as_its_resident_part(full_moscow_project):
    _, _, bundle = full_moscow_project
    parking = bundle["consolidated"]["parking"]
    before = copy.deepcopy(parking)
    requirement = parking["project_required"]
    assert requirement["attached"] == 16
    resident_part = next(part for part in requirement["parts"] if part["key"] == "residents")
    assert requirement["estimate_note"] == resident_part["basis"]
    assert EXCLUSION not in requirement["estimate_note"]
    view = core.parking_provision_view(parking)
    assert (view["built"], view["required"], view["ratio"]) == (1199, 1215, pytest.approx(1199 / 1215))
    assert view["scenario"] and "оценка, состава квартир до АГР нет" in view["label"]
    assert EXCLUSION not in view["label"]
    assert core._result_snapshot(bundle["consolidated"])["parking_provision"] == view["label"]
    assert core._v4_finance_hints(bundle)["parking_provision"]["basis_note"] == view["basis_note"]
    assert parking == before


def guest_only_saved(method):
    demand = core.parking_demand(dict(core.DEFAULT_INPUTS, vri_region="msk"), {})
    requirement = {"total": 20, "attached": 0, "social": 0,
                   "residents_permanent": 0, "residents_guest": 20, "missing": []}
    if method != "absent":
        requirement["estimate"] = method
    return dict(demand, project_required=requirement,
                provision={"built": 30, "required": 20, "ratio": 1.5,
                           "label": "30 мест / 20 по норме = 1,50×",
                           "basis_readiness": {"status": "confirmed", "gaps": []}})


@pytest.mark.parametrize("method", ["absent", None, 0, 1, "false", False])
def test_guest_only_unknown_method_reaches_common_plato_and_actual_page(method):
    parking = guest_only_saved(method)
    before = copy.deepcopy(parking)
    view = core.parking_provision_view(parking)
    printed, _ = page_blocks.run(
        "let phaseBundle=null;let lastResult=" + json.dumps({"parking": parking}) + ";",
        "console.log(parkingProvisionText())")
    assert parking == before
    assert (view["built"], view["required"], view["ratio"], view["missing"]) == (30, 20, 1.5, [])
    assert core._result_snapshot({"parking": parking})["parking_provision"] == view["label"]
    if method is False:
        assert not view["scenario"] and "по норме" in view["label"] and "по норме" in printed
    else:
        assert view["scenario"] and "Метод расчёта потребности жителей неизвестен" in view["label"]
        assert "Метод расчёта потребности жителей неизвестен" in printed and "по норме" not in printed


def test_guest_method_ui_guard_remains_sealed_without_a_numeric_literal():
    source = (gate.ROOT / "engine/page_js_tep.py").read_text()
    before = "Boolean(requirement.residents_permanent||requirement.residents_guest)"
    assert source.count(before) == 1
    changed = source.replace(before, "Boolean(requirement.residents_permanent)", 1)
    read = lambda path: changed if path == "engine/page_js_tep.py" else (gate.ROOT / path).read_text()
    code, technical = gate.boundary(lambda path: (gate.ROOT / path).read_text())
    mutant_code, mutant_technical = gate.boundary(read)
    assert {key for key in code if code[key] != mutant_code[key]} == {"engine/page_js_tep.py"}
    assert technical == mutant_technical
    with pytest.raises(ValueError, match="Не зарегистрировано изменение code"):
        gate.check(core, read)
