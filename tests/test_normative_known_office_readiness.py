"""Численный офисный сценарий не становится подтверждённой нормой из пустого missing."""
import copy
import html
import io
import json

import pytest
import main
from tests import page_blocks

core = main.core


@pytest.fixture(scope="module")
def office_project():
    inputs = dict(core.DEFAULT_INPUTS, vri_region="mo", kindergarten_places=0,
                  school_places=0, clinic_capacity=0)
    tep = copy.deepcopy(core.TEP_DEFAULT)
    for key, row in tep.items():
        if isinstance(row, dict) and key not in ("apartments", "underground_parking", "ground_parking"):
            for field in ("gns", "total_area", "saleable"):
                if field in row:
                    row[field] = 0
    # Общая площадь — реальный аргумент нормы, не ГНС и не продаваемая площадь.
    tep["offices"].update(total_area=1000, gns=2000, saleable=700)
    bundle = core._run_authoritative_model(inputs, tep, [], None)
    return inputs, tep, bundle


def test_known_office_numbers_and_rounding_survive(office_project):
    _, _, bundle = office_project
    parking = bundle["consolidated"]["parking"]
    row, = [r for r in parking["rows"] if r["tep_key"] == "offices"]
    assert row["input_value"] == 1000 and row["input_unit"] == "total_area_sqm"
    assert (row["norm_denominator_min"], row["norm_denominator_max"]) == (50, 60)
    assert (row["required_spaces_min"], row["required_spaces_max"], row["required_spaces"]) == (17, 20, 20)
    assert row["source_confirmed"] is False and row["applicability_confirmed"] is None
    assert "current_edition_confirmed" not in row  # Не придумали проверку редакции.
    provision = parking["provision"]
    assert (provision["built"], provision["required"]) == (916, 936)
    assert provision["ratio"] == pytest.approx(916 / 936)
    assert not provision["missing"] and not parking["project_required"]["missing"]
    assert provision["scenario"] is True
    assert "в расчётном сценарии = 0,98×" in provision["label"]
    assert "по норме" not in provision["label"]
    gaps = provision["basis_readiness"]["gaps"]
    assert {(g["kind"], g["state"]) for g in gaps} == {
        ("source", "unconfirmed"), ("current", "unknown"), ("applicability", "unknown")}
    assert all(g["message"] in provision["label"] for g in gaps)


@pytest.mark.parametrize("field,kind", [("source_confirmed", "source"),
    ("current_edition_confirmed", "current"), ("applicability_confirmed", "applicability")])
@pytest.mark.parametrize("value,state", [(False, "unconfirmed"), (None, "unknown"),
                                        (1, "unknown"), ("true", "unknown")])
def test_typed_gaps_do_not_coerce_false_missing_or_truthy_values(field, kind, value, state):
    row = {"jurisdiction": core.parking_norms.MOSCOW_OBLAST, "required_spaces": 20, "source_confirmed": True,
           "current_edition_confirmed": True, "applicability_confirmed": True}
    row[field] = value
    original = copy.deepcopy(row)
    got = core.parking_basis_readiness({"rows": [row]})
    assert row == original
    assert got["status"] == state
    assert [(g["kind"], g["state"]) for g in got["gaps"]] == [(kind, state)]
    row.pop(field)
    assert core.parking_basis_readiness({"rows": [row]})["status"] == "unknown"


def test_confirmed_and_healthy_moscow_and_inactive_zero_are_preserved():
    confirmed = {"jurisdiction": core.parking_norms.MOSCOW_OBLAST, "required_spaces": 20, "source_confirmed": True,
                 "current_edition_confirmed": True, "applicability_confirmed": True,
                 "assumptions": ["выбран верхний край — проектное допущение"]}
    assert core.parking_basis_readiness({"rows": [confirmed]}) == {"status": "confirmed", "gaps": []}
    moscow = dict(confirmed, jurisdiction="moscow")
    moscow.pop("current_edition_confirmed")
    moscow.pop("applicability_confirmed")
    assert core.parking_basis_readiness({"rows": [moscow]})["status"] == "confirmed"
    demand = core.parking_demand(dict(core.DEFAULT_INPUTS, vri_region="moscow"),
                                 {"offices": {"total_area": 1000}})
    assert core.parking_basis_readiness(demand)["status"] == "confirmed"
    empty_demand = {"rows": [], "social_rows": [], "required_total": 0, "social_required_total": 0}
    assert core.parking_basis_readiness(empty_demand)["status"] == "confirmed"
    assert core.parking_basis_readiness({"rows": [{"required_spaces": None}]})["status"] == "unknown"
    zero = core.parking_provision(0, {"total": 0, "missing": [],
          "basis_readiness": core.parking_basis_readiness(empty_demand)})
    assert zero["required"] == 0 and zero["ratio"] is None
    assert "нулевая расчётная потребность" in zero["label"]
    assert zero["scenario"] is False


def test_surplus_and_known_manual_zero_do_not_confirm_the_basis(office_project):
    _, _, bundle = office_project
    parking = copy.deepcopy(bundle["consolidated"]["parking"])
    parking["project_required"]["total"] = 20
    surplus = core.parking_provision_view(parking, 30)
    assert surplus["ratio"] == 1.5 and surplus["required"] == 20
    assert surplus["scenario"] and "в расчётном сценарии" in surplus["label"]
    assert "по норме" not in surplus["label"] and "норма выполнена" not in surplus["label"]
    row = copy.deepcopy(parking["rows"][0])
    row["required_spaces"] = 0
    readiness = core.parking_basis_readiness({"rows": [row]})
    zero = core.parking_provision(0, {"total": 0, "missing": [], "basis_readiness": readiness})
    assert zero["required"] == 0 and zero["ratio"] is None and zero["scenario"]
    assert not zero["missing"] and zero["basis_note"]


def _legacy(bundle, *, lose_rows=False):
    legacy = copy.deepcopy(bundle)
    parking = legacy["consolidated"]["parking"]
    parking["project_required"].pop("basis_readiness", None)
    parking["provision"].pop("basis_readiness", None)
    parking["provision"].update(scenario=False, basis_note="", missing=[],
                               label="916 мест / 936 по норме = 0,98×")
    if lose_rows:
        parking.pop("rows", None)
        parking.pop("social_rows", None)
    return legacy


def test_normal_legacy_render_reads_row_gaps_without_rewriting_result(office_project):
    inputs, tep, bundle = office_project
    legacy = _legacy(bundle)
    unchanged = copy.deepcopy(legacy)
    result = legacy["consolidated"]
    expected = bundle["consolidated"]["parking"]["provision"]
    assert core.presentation_numbers(result)["parking"]["provision_label"] == expected["label"]
    assert core.project_presentation(legacy, inputs, tep, None)["tep"]["parking_provision_label"] == expected["label"]
    assert core._result_snapshot(result)["parking_provision"] == expected["label"]
    assert core._v4_finance_hints(legacy)["parking_provision"]["basis_note"] == expected["basis_note"]
    assert legacy == unchanged


def test_lost_legacy_rows_remain_unknown_and_page_does_not_promote(office_project):
    inputs, tep, bundle = office_project
    legacy = _legacy(bundle, lose_rows=True)
    parking = legacy["consolidated"]["parking"]
    original = copy.deepcopy(legacy)
    view = core.parking_provision_view(parking)
    assert view["basis_readiness"]["status"] == "unknown" and view["scenario"]
    assert (view["built"], view["required"], view["ratio"]) == (916, 936, pytest.approx(916/936))
    assert core.PARKING_BASIS_LEGACY_NOTE in view["label"] and "по норме" not in view["label"]
    assert core.presentation_numbers(legacy["consolidated"])["parking"]["provision_label"] == view["label"]
    for candidate in (_legacy(bundle), legacy):
        prelude = "let phaseBundle=null;let lastResult=" + json.dumps({"parking": candidate["consolidated"]["parking"]}) + ";"
        printed, _ = page_blocks.run(prelude, "console.log(parkingProvisionText())")
        assert "916 мест / 936 в расчётном сценарии = 0,98×" in printed
        assert core.PARKING_BASIS_LEGACY_NOTE in printed and "по норме" not in printed
    assert legacy == original


def test_visible_text_consumers_share_fresh_label(office_project, monkeypatch):
    inputs, tep, bundle = office_project
    result = bundle["consolidated"]
    label = result["parking"]["provision"]["label"]
    assert core.presentation_numbers(result)["parking"]["provision_label"] == label
    assert core.project_presentation(bundle, inputs, tep, None)["tep"]["parking_provision_label"] == label
    assert core._result_snapshot(result)["parking_provision"] == label
    prelude = "let phaseBundle=null;let lastResult=" + json.dumps({"parking": result["parking"]}) + ";"
    printed, _ = page_blocks.run(prelude, "console.log(parkingProvisionText())")
    assert printed.strip() == label
    sent = []
    monkeypatch.setattr(core, "_telegram_verify_session", lambda _: {"chat_id": 42, "cad": []})
    monkeypatch.setattr(core, "_telegram_user_allowed", lambda _: True)
    monkeypatch.setattr(core, "_telegram_send_message", lambda _chat, text, **_kw: sent.append(text))
    monkeypatch.setattr(core, "_telegram_web_app_url", lambda *_a, **_kw: "https://example.org/")
    core.telegram_result(core.TelegramResultRequest(session="test", summary={"parking_provision_label": label}))
    assert sent and label in html.unescape(" ".join(sent))


def test_report_and_teaser_print_fresh_and_legacy_source_gaps(office_project):
    from pypdf import PdfReader
    inputs, tep, bundle = office_project
    for candidate in (bundle, _legacy(bundle)):
        result = candidate["consolidated"]
        provision = core.parking_provision_view(result["parking"])
        for payload in (core._build_developaid_pdf({"result": result, "inputs": inputs, "tep": tep}),
                        core.build_teaser_pdf(candidate, inputs, tep, None)):
            text = " ".join(" ".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(payload)).pages).split())
            assert "916 мест / 936 в расчётном сценарии = 0,98×" in text
            assert all(g["message"] in text for g in provision["basis_readiness"]["gaps"])


def test_public_workbook_keeps_numbers_live_and_basis_visible(office_project):
    import openpyxl
    import v4_dashboard
    from xlsx_eval import Evaluator
    inputs, tep, bundle = office_project
    provision = bundle["consolidated"]["parking"]["provision"]
    payload, _, _ = core.build_project_workbook(inputs, tep, [], None)
    book = openpyxl.load_workbook(io.BytesIO(payload), data_only=False)
    try:
        evaluator = Evaluator(book)
        sheet = v4_dashboard.DATA_SHEET
        built_cell = f'C{v4_dashboard.DATA_ROWS["parking_built_total"]}'
        required_cell = f'C{v4_dashboard.DATA_ROWS["parking_required_total"]}'
        ratio_cell = f'C{v4_dashboard.DATA_ROWS["parking_provision"]}'
        assert evaluator.cell(sheet, required_cell) == 936
        assert evaluator.cell(sheet, ratio_cell) == pytest.approx(916/936)
        assert str(book[sheet][ratio_cell].value).startswith("=")
        book[sheet][built_cell] = 1872
        assert Evaluator(book).cell(sheet, ratio_cell) == 2
        note_formula = "=" + v4_dashboard.data_cell("parking_basis_note")
        visible = [cell for row in book[v4_dashboard.DASHBOARD_SHEET] for cell in row if cell.value == note_formula]
        assert len(visible) == 1
        cell = visible[0]
        assert Evaluator(book).cell(v4_dashboard.DASHBOARD_SHEET, cell.coordinate) == provision["basis_note"]
        assert cell.alignment.wrap_text and book[v4_dashboard.DASHBOARD_SHEET].row_dimensions[cell.row].height >= 36
    finally:
        book.close()
