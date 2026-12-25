"""Regressions for both independently reproduced exact475 blockers."""
import copy
import hashlib
import html
import io
import json
from pathlib import Path
import string
import xml.etree.ElementTree as ET

import pytest
import main
from tests import page_blocks
from tests.test_normative_known_office_readiness import office_project
from scripts import social_inputs as gate

core = main.core
ROOT = Path(__file__).parents[1]
LOST = ["both-empty", "rows-none", "social-none", "both-none",
        "only-unknown-quantities", "both-keys-absent"]


def _lost(bundle, case):
    candidate = copy.deepcopy(bundle)
    parking = candidate["consolidated"]["parking"]
    parking["provision"] = {"built": 916, "required": 936, "ratio": 916/936,
                            "missing": [], "scenario": False,
                            "label": "916 мест / 936 по норме = 0,98×"}
    parking["project_required"].pop("basis_readiness", None)
    parking["social_rows"] = []
    if case == "both-keys-absent":
        parking.pop("rows", None)
        parking.pop("social_rows", None)
    elif case == "only-unknown-quantities":
        parking["rows"] = [{"required_spaces": None}]
    else:
        parking["rows"] = None if case in ("rows-none", "both-none") else []
        if case in ("social-none", "both-none"):
            parking["social_rows"] = None
    return candidate


@pytest.mark.parametrize("case", LOST)
def test_retained_positive_aggregate_cannot_be_confirmed_by_lost_rows(office_project, case):
    inputs, tep, bundle = office_project
    candidate = _lost(bundle, case)
    original = copy.deepcopy(candidate)
    result = candidate["consolidated"]
    provision = core.parking_provision_view(result["parking"])
    assert provision["basis_readiness"]["status"] == "unknown"
    assert {(g["kind"], g["state"]) for g in provision["basis_readiness"]["gaps"]} >= {
        ("source", "unknown"), ("current", "unknown"), ("applicability", "unknown")}
    assert (provision["built"], provision["required"], provision["ratio"]) == (916, 936, pytest.approx(916/936))
    assert provision["missing"] == [] and provision["scenario"]
    assert "по норме" not in provision["label"] and "в расчётном сценарии" in provision["label"]
    assert core._result_snapshot(result)["parking_provision"] == provision["label"]
    assert core.presentation_numbers(result)["parking"]["provision_label"] == provision["label"]
    assert core.project_presentation(candidate, inputs, tep, None)["tep"]["parking_provision_label"] == provision["label"]
    assert core._v4_finance_hints(candidate)["parking_provision"] == {
        "built": 916, "required": 936, "basis_note": provision["basis_note"]}
    assert candidate == original


def test_fresh_empty_zero_is_distinct_from_legacy_zero_or_unknown_numbers():
    inputs = dict(core.DEFAULT_INPUTS, vri_region="mo")
    demand = core.parking_demand(inputs, {"offices": {"total_area": 0}})
    requirement = core.project_parking_requirement(inputs, {}, demand)
    fresh = dict(demand, project_required=requirement,
                 provision=core.parking_provision(0, requirement))
    got = core.parking_provision_view(fresh)
    assert (got["built"], got["required"], got["ratio"]) == (0, 0, None)
    assert got["basis_readiness"]["status"] == "confirmed" and not got["scenario"]
    assert "нулевая расчётная потребность" in got["label"]
    for value in (0, None):
        legacy = {"rows": [], "social_rows": [], "provision": {"built": value, "required": value},
                  "project_required": {"total": value, "missing": []}}
        result = core.parking_provision_view(legacy)
        if value is None:
            assert result["built"] is None and result["required"] is None
        else:
            assert result["built"] == result["required"] == value
        assert result["ratio"] is None and result["scenario"]
        assert result["basis_readiness"]["status"] == "unknown" and not result["missing"]
    empty = core.parking_provision_view({})
    assert empty["built"] is None and empty["required"] is None and empty["ratio"] is None


def test_missing_counts_stay_missing_in_presentation_hints_and_workbook_cells(office_project):
    _, _, bundle = office_project
    candidate = copy.deepcopy(bundle)
    candidate["consolidated"]["parking"] = {"rows": [], "social_rows": [],
        "provision": {"built": None, "required": None}, "project_required": {"total": None}}
    hints = core._v4_finance_hints(candidate)["parking_provision"]
    assert hints["built"] is None and hints["required"] is None and hints["basis_note"]
    full_projection = core.presentation_numbers(candidate["consolidated"])["parking"]
    assert full_projection["built_units"] is None and full_projection["required_total"] is None
    assert full_projection["provision"] is None
    minimal = {"parking": {"rows": [], "social_rows": [], "provision": {"built": 916, "required": 936},
                           "project_required": {"total": 936, "missing": []}}}
    presentation = core.presentation_numbers(minimal)["parking"]
    assert presentation["built_units"] == 916 and presentation["required_total"] == 936
    assert presentation["provision"] == pytest.approx(916/936)
    minimal["parking"]["provision"].update(built=None, required=None)
    minimal["parking"]["project_required"]["total"] = None
    missing = core.presentation_numbers(minimal)["parking"]
    assert missing["built_units"] is None and missing["required_total"] is None and missing["provision"] is None
    import v4_dashboard
    fields = {field for _, fmt in v4_dashboard.STRUCTURE_ITEMS
              for _, field, _, _ in string.Formatter().parse(fmt) if field}
    fields.update(key for _, keys in v4_dashboard.COST_ITEMS for key in keys)
    xml = v4_dashboard.build_data_sheet({}, 1, "D", [], dict.fromkeys(fields, 1), 1, parking=hints)
    root = ET.fromstring(xml)
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    for key in ("parking_built_total", "parking_required_total"):
        cell = root.find(f'.//s:c[@r="C{v4_dashboard.DATA_ROWS[key]}"]', ns)
        assert cell is not None and cell.find("s:v", ns) is None  # blank, not manufactured0


@pytest.mark.parametrize("case", ["both-empty", "only-unknown-quantities"])
def test_lost_basis_reaches_real_pdfs_page_and_telegram(office_project, case, monkeypatch):
    from pypdf import PdfReader
    inputs, tep, bundle = office_project
    candidate = _lost(bundle, case)
    result = candidate["consolidated"]
    provision = core.parking_provision_view(result["parking"])
    for payload in (core._build_developaid_pdf({"result": result, "inputs": inputs, "tep": tep}),
                    core.build_teaser_pdf(candidate, inputs, tep, None)):
        text = " ".join(" ".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(payload)).pages).split())
        assert "916 мест / 936 в расчётном сценарии = 0,98×" in text
        assert all(g["message"] in text for g in provision["basis_readiness"]["gaps"])
    prelude = "let phaseBundle=null;let lastResult=" + json.dumps({"parking": result["parking"]}) + ";"
    printed, _ = page_blocks.run(prelude, "console.log(parkingProvisionText())")
    label = printed.strip()
    assert "916 мест / 936 в расчётном сценарии = 0,98×" in label
    assert core.PARKING_BASIS_LEGACY_NOTE in label and "по норме" not in label
    sent = []
    monkeypatch.setattr(core, "_telegram_verify_session", lambda _: {"chat_id": 42, "cad": []})
    monkeypatch.setattr(core, "_telegram_user_allowed", lambda _: True)
    monkeypatch.setattr(core, "_telegram_send_message", lambda _chat, text, **_kw: sent.append(text))
    monkeypatch.setattr(core, "_telegram_web_app_url", lambda *_a, **_kw: "https://example.org/")
    core.telegram_result(core.TelegramResultRequest(session="test", summary={"parking_provision_label": label}))
    assert sent and label in html.unescape(" ".join(sent))


@pytest.mark.parametrize("owner,before,after", [
    ("parking_basis_readiness", "if value is True:", "if value is not True:"),
    ("parking_provision_view", 'requirement["basis_readiness"] = parking_basis_readiness(parking)',
                              'requirement["basis_readiness"] = {}'),
    ("PARKING_BASIS_LEGACY_NOTE", "неизвестно; нужен пересчёт", "подтверждено; пересчёт не нужен"),
])
def test_each_new_critical_span_is_sealed_without_a_numeric_mutation(owner, before, after):
    source = (ROOT / "engine/norms.py").read_text()
    assert source.count(before) == 1
    changed = source.replace(before, after, 1)
    assert hashlib.sha256(source.encode()).digest() != hashlib.sha256(changed.encode()).digest()
    read = lambda name: changed if name == "engine/norms.py" else (ROOT / name).read_text()
    normal_code, normal_technical = gate.boundary(lambda name: (ROOT / name).read_text())
    mutant_code, mutant_technical = gate.boundary(read)
    owner_key = "engine/norms.py:" + owner
    assert owner_key in normal_code and normal_code[owner_key] != mutant_code[owner_key]
    assert {key for key in normal_code if normal_code[key] != mutant_code[key]} == {owner_key}
    assert normal_technical == mutant_technical
    card = json.loads(gate.REPORT.read_text())
    assert card["code"] == normal_code and card["technical"] == normal_technical
    with pytest.raises(ValueError, match="Не зарегистрировано изменение code"):
        gate.check(core, read)


def test_real_workbook_keeps_missing_counts_blank_and_known_zero_live(office_project):
    import openpyxl
    import v4_dashboard
    from xlsx_eval import Evaluator
    inputs, tep, bundle = office_project
    legacy = _lost(bundle, "both-empty")
    legacy["consolidated"]["parking"]["provision"]["built"] = None
    hints = core._v4_finance_hints(legacy)
    assert hints["parking_provision"]["built"] is None and hints["parking_provision"]["required"] == 936
    # Supported saved-result export path uses ordinary derived hints. The separate
    # public standalone test covers the fresh path without supplied finance_hints.
    payload, _, _ = core.build_project_workbook(inputs, tep, [], None, finance_hints=hints)
    book = openpyxl.load_workbook(io.BytesIO(payload), data_only=False)
    try:
        data = book[v4_dashboard.DATA_SHEET]
        built_cell = f'C{v4_dashboard.DATA_ROWS["parking_built_total"]}'
        required_cell = f'C{v4_dashboard.DATA_ROWS["parking_required_total"]}'
        ratio_cell = f'C{v4_dashboard.DATA_ROWS["parking_provision"]}'
        assert data[built_cell].value is None and data[required_cell].value == 936
        assert Evaluator(book).cell(v4_dashboard.DATA_SHEET, ratio_cell) == ""
        formula = data[ratio_cell].value
        assert "COUNT(" in formula
        for built, required, expected in ((None, 936, ""), (0, 936, 0), (916, None, ""),
                                          (916, 936, 916/936), (0, 0, "")):
            data[built_cell] = built
            data[required_cell] = required
            actual = Evaluator(book).cell(v4_dashboard.DATA_SHEET, ratio_cell)
            if isinstance(expected, (int, float)):
                assert actual == pytest.approx(expected)
            else:
                assert actual == expected
            assert data[ratio_cell].value == formula
        note_formula = "=" + v4_dashboard.data_cell("parking_basis_note")
        visible = [cell for row in book[v4_dashboard.DASHBOARD_SHEET] for cell in row if cell.value == note_formula]
        assert len(visible) == 1
        cell = visible[0]
        assert Evaluator(book).cell(v4_dashboard.DASHBOARD_SHEET, cell.coordinate) == hints["parking_provision"]["basis_note"]
        assert cell.alignment.wrap_text and book[v4_dashboard.DASHBOARD_SHEET].row_dimensions[cell.row].height >= 36
    finally:
        book.close()
