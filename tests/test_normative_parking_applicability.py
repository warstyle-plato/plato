"""Проверенный текст 1/50 не подтверждает неизвестное назначение помещений."""
import copy
import html
import io
import json
from pathlib import Path

import pytest
import main
import parking_norms as parking
from tests import page_blocks
from scripts import social_inputs
from scripts.normative_coverage import candidates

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


@pytest.fixture(scope="module")
def uncertain_mo_project():
    inputs = dict(core.DEFAULT_INPUTS, vri_region="mo")
    tep = copy.deepcopy(core.TEP_DEFAULT)
    tep["ground_commercial"]["total_area"] = 1000
    bundle = core._run_authoritative_model(inputs, tep, [], None)
    return inputs, tep, bundle


def test_canonical_caption_preserves_the_guard_counterexample_numbers(uncertain_mo_project):
    _, _, bundle = uncertain_mo_project
    parking = bundle["consolidated"]["parking"]
    provision = parking["provision"]
    row, = [r for r in parking["rows"] if r["tep_key"] == "ground_commercial"]
    assert (provision["built"], provision["required"]) == (916, 936)
    assert provision["ratio"] == pytest.approx(916 / 936)
    assert provision["scenario"] is True
    assert provision["missing"] == parking["project_required"]["missing"]
    assert "в расчётном сценарии = 0,98×" in provision["label"]
    assert "по норме" not in provision["label"]
    assert row["reason"] in provision["label"]
    assert all(reason in provision["basis_note"] for reason in provision["missing"])


def test_label_only_consumers_keep_the_same_missing_facts(uncertain_mo_project, monkeypatch):
    inputs, tep, bundle = uncertain_mo_project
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


def test_report_and_teaser_pdfs_show_the_scenario_reason(uncertain_mo_project, tmp_path):
    from pypdf import PdfReader
    inputs, tep, bundle = uncertain_mo_project
    result = bundle["consolidated"]
    row, = [r for r in result["parking"]["rows"] if r["tep_key"] == "ground_commercial"]
    for name, payload in (
            ("report", core._build_developaid_pdf({"result": result, "inputs": inputs, "tep": tep})),
            ("teaser", core.build_teaser_pdf(bundle, inputs, tep, None))):
        (tmp_path / (name + ".pdf")).write_bytes(payload)
        text = " ".join(" ".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(payload)).pages).split())
        assert "в расчётном сценарии = 0,98×" in text
        assert row["reason"] in text


def test_book_keeps_the_canonical_note_and_live_ratio_formula(uncertain_mo_project, tmp_path):
    import openpyxl
    import v4_dashboard
    from xlsx_eval import Evaluator
    inputs, tep, bundle = uncertain_mo_project
    provision = bundle["consolidated"]["parking"]["provision"]
    hints = core._v4_finance_hints(bundle)
    assert hints["parking_provision"]["basis_note"] == provision["basis_note"]
    payload, _, _ = core.build_project_workbook(inputs, tep, [], None)
    (tmp_path / "parking.xlsx").write_bytes(payload)
    book = openpyxl.load_workbook(io.BytesIO(payload), data_only=False)
    try:
        evaluator = Evaluator(book)
        assert evaluator.cell(v4_dashboard.DATA_SHEET,
                              f'C{v4_dashboard.DATA_ROWS["parking_required_total"]}') == 936
        assert evaluator.cell(v4_dashboard.DATA_SHEET,
                              f'C{v4_dashboard.DATA_ROWS["parking_provision"]}') == pytest.approx(916 / 936)
        note_formula = "=" + v4_dashboard.data_cell("parking_basis_note")
        visible = [cell for row in book[v4_dashboard.DASHBOARD_SHEET] for cell in row
                   if cell.value == note_formula]
        assert len(visible) == 1
        cell = visible[0]
        assert evaluator.cell(v4_dashboard.DASHBOARD_SHEET, cell.coordinate) == provision["basis_note"]
        assert cell.alignment.wrap_text and book[v4_dashboard.DASHBOARD_SHEET].row_dimensions[cell.row].height >= 36
    finally:
        book.close()


def test_missing_need_without_a_number_still_names_the_gap():
    got = core.parking_provision(0, {"total": 0, "missing": ["Нет назначения помещений"]})
    assert got["ratio"] is None and got["scenario"] is True
    assert "Нет назначения помещений" in got["label"]
    healthy = core.parking_provision(10, {"total": 20, "missing": []})
    assert healthy["label"] == "10 мест / 20 по норме = 0,50×"


def test_caption_transport_bindings_cover_only_the_reviewed_lines():
    proof = json.loads((ROOT / "docs/normative/parking-caption-contract-20261221.json").read_text())
    bindings = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
    for path, group in proof["consumers"].items():
        assert group["reason"].strip()
        actual = dict(candidates(path, (ROOT / path).read_bytes()))
        assert group["ids"] and all(key in actual and bindings[key] == "technical" for key in group["ids"])
        new = {key for key, _ in candidates(path, b"PROJECT_VAT_RATE = 0.21\n")}
        assert new and all(key not in bindings for key in new)
