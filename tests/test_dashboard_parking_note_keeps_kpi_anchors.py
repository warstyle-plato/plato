"""Полное основание парковки сохраняет формулы, стили и адреса всех метрик."""
import copy
import io
from pathlib import Path
import xml.etree.ElementTree as ET
import zipfile

import openpyxl
import pytest

import main
import v4_dashboard as dashboard

core = main.core
ROOT = Path(__file__).parents[1]
NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
KPI_SOURCES = tuple(zip(("A5", "E5", "I5", "A10", "E10", "I10"), range(2, 8)))


@pytest.fixture(scope="module")
def default_book_and_note():
    inputs, tep = copy.deepcopy(core.DEFAULT_INPUTS), copy.deepcopy(core.TEP_DEFAULT)
    bundle = core._run_authoritative_model(inputs, tep, [], None)
    note = core.parking_provision_view(bundle["consolidated"]["parking"])["basis_note"]
    assert note and "оценка, состава квартир до АГР нет" in note
    content, _, meta = core.build_project_workbook(inputs, tep, [], None, cache_values=False)
    assert not meta["missing"]
    book = openpyxl.load_workbook(io.BytesIO(content), data_only=False)
    yield book, note
    book.close()


def _confirmed_empty_note():
    demand = {"rows": [{"jurisdiction": core.parking_norms.MOSCOW_OBLAST,
                        "required_spaces": 20, "source_confirmed": True,
                        "current_edition_confirmed": True, "applicability_confirmed": True}],
              "social_rows": [], "required_total": 20, "social_required_total": 0}
    requirement = {"total": 20, "estimate": False, "missing": [],
                   "basis_readiness": core.parking_basis_readiness(demand)}
    view = core.parking_provision_view(dict(demand, project_required=requirement,
                                          provision=core.parking_provision(10, requirement)))
    assert view["basis_readiness"] == {"status": "confirmed", "gaps": []}
    assert view["required"] == 20 and view["ratio"] == .5 and view["basis_note"] == ""
    return view["basis_note"]


def _render(note):
    with zipfile.ZipFile(ROOT / "templates/DevelopAid_model_v4.xlsx") as template:
        styles = dashboard.Styles(template.read("xl/styles.xml").decode())
    xml, anchors = dashboard.build_dashboard_sheet(styles, "rIdSynthetic", False, parking_note=note)
    return ET.fromstring(xml), ET.fromstring(styles.render()), anchors


def _assert_kpis(sheet):
    cells = {cell.get("r"): cell for cell in sheet.findall(".//x:sheetData/x:row/x:c", NS)}
    for coord, source in KPI_SOURCES:
        formula = cells[coord].find("x:f", NS)
        assert formula is not None
        assert formula.text == f"'{dashboard.DATA_SHEET}'!$C${source}"
    return cells


@pytest.mark.parametrize("with_note", [False, True], ids=["confirmed-empty", "default-full"])
def test_real_helper_note_states_keep_kpi_formulas_and_full_band(default_book_and_note, with_note):
    book, full_note = default_book_and_note
    note = full_note if with_note else _confirmed_empty_note()
    sheet, styles, anchors = _render(note)
    cells = _assert_kpis(sheet)
    xfs = styles.find("x:cellXfs", NS)
    formats = {item.get("numFmtId"): item.get("formatCode")
               for item in styles.findall("x:numFmts/x:numFmt", NS)}
    for coordinate in ("E10", "E17", "E18"):
        percent = xfs[int(cells[coordinate].get("s"))].get("numFmtId")
        assert formats[percent] == "0.0%;[Red](0.0%);-"
    note_cells = [cell for cell in cells.values()
                  if cell.findtext("x:f", namespaces=NS) == dashboard.data_cell("parking_basis_note")]
    assert len(note_cells) == int(with_note)
    if with_note:
        assert note_cells[0].get("r") == "A13"
        row = sheet.find("x:sheetData/x:row[@r='13']", NS)
        assert float(row.get("ht")) == max(36, 12 * (2 + len(full_note) // 90)) == 48
        merges = {item.get("ref") for item in sheet.findall("x:mergeCells/x:mergeCell", NS)}
        assert "A13:L13" in merges
        align = xfs[int(note_cells[0].get("s"))].find("x:alignment", NS)
        assert align.get("wrapText") == "1" and align.get("horizontal") == "left"
        source = f'C{dashboard.DATA_ROWS["parking_basis_note"]}'
        assert book[dashboard.DATA_SHEET][source].value == full_note
        assert book[dashboard.DASHBOARD_SHEET]["A13"].value == "=" + dashboard.data_cell("parking_basis_note")
    empty_sheet, empty_styles, empty_anchors = _render(_confirmed_empty_note())
    _assert_kpis(empty_sheet)
    assert anchors == empty_anchors
    # Только уже пустая строка 13 меняет содержимое/высоту/объединение.
    # Все остальные ячейки, включая метрики ниже карточек, сохраняют адрес,
    # текст/формулу и фактический стиль независимо от состояния основания.
    def unchanged_rows(root, style_root):
        styles_by_id = style_root.find("x:cellXfs", NS)
        result = {}
        for row in root.findall("x:sheetData/x:row", NS):
            if row.get("r") == "13":
                continue
            data = []
            for cell in row:
                copy_cell = copy.deepcopy(cell)
                style_id = int(copy_cell.attrib.pop("s"))
                data.append((ET.tostring(copy_cell), ET.tostring(styles_by_id[style_id])))
            result[row.get("r")] = (dict(row.attrib), data)
        return result
    assert unchanged_rows(sheet, styles) == unchanged_rows(empty_sheet, empty_styles)
    merges = {item.get("ref") for item in sheet.findall("x:mergeCells/x:mergeCell", NS)}
    empty_merges = {item.get("ref") for item in empty_sheet.findall("x:mergeCells/x:mergeCell", NS)}
    assert merges - {"A13:L13"} == empty_merges


def test_kpi_check_rejects_a_label_in_place_of_the_formula(default_book_and_note):
    _, note = default_book_and_note
    sheet, _, _ = _render(note)
    cell = sheet.find(".//x:c[@r='A5']", NS)
    cell.remove(cell.find("x:f", NS))
    with pytest.raises(AssertionError):
        _assert_kpis(sheet)
