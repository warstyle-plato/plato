"""Сверка источника до применения ТЭП и независимый пересчёт финансовой книги."""
import io
from pathlib import Path
from zipfile import ZipFile

import openpyxl
import pytest

from tests.test_vri_phase_offset_once import phasing, project
from tests.test_vri_price_release import core, grodno
from xlsx_eval import Evaluator

ARCHIVE = Path(__file__).parent / "fixtures" / "glavapu_owner" / "Мишина_ТЭП.xlsx"


def check(baseline, **changes):
    return core.recalculate_from_glavapu_baseline(dict(baseline, **changes), {})["self_check"]


def test_original_without_index_and_controlled_metadata():
    data = ARCHIVE.read_bytes()
    original = core.parse_glavapu_xlsx(data, ARCHIVE.name)["normalized"]
    assert not original.get("price_k1") and not original.get("vri_basis_date")
    assert check(original)["vri_status"] == "unverified"
    for ratio in (1.03, 1.9775 / 1.8964):
        assert check(original, change_vri_mln=1267.539 * ratio)["mismatch_by_scope"]["vri"]

    # Меняем только метаданные копии. Изменение файла не датирует ставку.
    for field in ("modified", "created"):
        out = io.BytesIO()
        with ZipFile(io.BytesIO(data)) as src, ZipFile(out, "w") as dst:
            for name in src.namelist():
                if name != "docProps/core.xml":
                    dst.writestr(name, src.read(name))
            dst.writestr("docProps/core.xml", '<root xmlns:d="http://purl.org/dc/terms/">'
                         f'<d:{field}>2026-10-29T10:00:00Z</d:{field}></root>')
        n = core.parse_glavapu_xlsx(out.getvalue(), ARCHIVE.name)["normalized"]
        assert n["change_vri_mln"] == 1267.539 and not n.get("application_date")
        if field == "modified":
            assert check(n)["vri_status"] == "unverified"
        else:
            assert n["vri_basis_date"] == "2026-10-29"
            assert check(n)["vri_status"] == "mismatch"
            amount = 1.9775 * 22782 * .1281 * 229036.29 / 1.00001e6
            assert check(n, change_vri_mln=amount)["vri_status"] == "matched"


@pytest.mark.parametrize("day,k", [("2026-10-28", 1.9296), ("2026-10-29", 1.9775)])
def test_same_day_limit_and_untrusted_index(day, k):
    n = grodno(day)
    assert n["price_k1"] == k
    assert check(n)["vri_status"] == "matched"
    for price in (k, None):
        for delta in (-.03, -.0201, -.0199, .0199, .0201, .03):
            status = check(n, price_k1=price, change_vri_mln=n["change_vri_mln"] * (1 + delta))
            assert bool(status["mismatch_by_scope"]["vri"]) == (abs(delta) > .02)
    for bad in ("ошибка", 0, 1.929587, k + .0001):
        assert check(n, price_k1=bad)["mismatch_by_scope"]["vri"]
    assert check(n, price_k1=1.8964, change_vri_mln=n["change_vri_mln"] * 1.8964 / k)["mismatch_by_scope"]["vri"]
    for stamp in ("", "2026-07-29", "invalid"):
        assert check(n, vri_basis_date=stamp)["mismatch_by_scope"]["vri"]


def test_explicit_replay_does_not_confirm_edition():
    n = grodno("2026-10-28", True)
    assert n["price_k1"] == 1.929587
    assert check(n)["vri_status"] == "unverified"
    assert check(n, vri_date_source="developaid")["vri_status"] == "mismatch"


def test_mishina_archived_amount_to_native_and_financial_formulas():
    parsed = core.parse_glavapu_xlsx(ARCHIVE.read_bytes(), ARCHIVE.name)
    x, t = project(vri_region="msk", mo_vri_compensation_mln=0, vri_relief_mode="none")
    x.update(parsed["mappings"]["inputs"])
    t.update(parsed["mappings"]["tep"])
    x["vri_transfer_offset_mln"] = 30
    p = phasing([40, 60])
    master = core.calculate(core.CalcRequest(inputs=x, tep=t, rates=[]))
    phased = core.calculate_phased(core.PhasedCalcRequest(inputs=x, tep=t, rates=[], phasing=p))
    assert master["capex"]["land_rights"] == pytest.approx(1237539000, abs=.01)
    assert phased["consolidated"]["vri"]["totals"]["principal"] == pytest.approx(1237539000, abs=.02)
    content, _, meta = core.build_project_workbook(x, t, [], p, project_name="Мишина")
    assert not meta["missing"]
    wb = openpyxl.load_workbook(io.BytesIO(content))
    try:
        ev = Evaluator(wb)
        assert float(ev.cell("Параметры модели", "B16")) == pytest.approx(1267.539, abs=1e-7)
        for index, expected in enumerate([495015600, 742523400]):
            row = core._V4_VRI_PRINCIPAL_ROW + core._V4_VRI_BLOCK_STRIDE * index
            assert wb["ВРИ"][f"B{row}"].data_type == "f"
            assert float(ev.cell("ВРИ", f"B{row}")) * 1e6 == pytest.approx(expected, abs=.51)
    finally:
        wb.close()


def test_invalid_price_in_actual_xlsx_cell():
    from tests.test_vri_price_release import ANALYSIS, CAD
    book = core.vri_tep_quick("msk", CAD, application_date="2026-10-29", analysis=ANALYSIS)
    wb = openpyxl.load_workbook(io.BytesIO(book["file"]))
    try:
        cell = next(row[1] for row in wb["Параметры территории"].rows if row[0].value == "Ценовой коэффициент k1")
        for invalid in ("1,9296", "1.9775 xyz", "NaN"):
            cell.value = invalid
            data = io.BytesIO()
            wb.save(data)
            n = core.parse_glavapu_xlsx(data.getvalue(), book["filename"])["normalized"]
            assert check(n)["mismatch_by_scope"]["vri"]
    finally:
        wb.close()
