"""Техническая ревизия относится к точным строкам, не к будущему коду/книгам."""
import ast
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path

import openpyxl
import pytest

from scripts.normative_coverage import candidates
from v4_value_cache import with_cached_values
from xlsx_eval import Evaluator

ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/technical-input-review-20261221.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())


def _validate(path, raw, record, bindings):
    assert hashlib.sha256(raw).hexdigest() == record["sha256"]
    actual = dict(candidates(path, raw))
    nodes = {}
    for node in ast.parse(raw.decode()).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            name = node.name
        elif isinstance(node, ast.Assign):
            name = ast.unparse(node.targets[0])
        elif isinstance(node, ast.AnnAssign):
            name = ast.unparse(node.target)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            name = "<docstring>"
        else:
            continue
        nodes[name] = (node.lineno, node.end_lineno)
    reviewed = []
    for name, group in record["groups"].items():
        assert group["reason"].strip()
        start, end = nodes[name]
        assert group["lines"] == [start, end]
        for key in group["ids"]:
            assert start <= actual[key] <= end
            assert bindings[key] == "technical"
            reviewed.append(key)
    assert len(reviewed) == len(set(reviewed)) == record["candidates"]
    assert set(reviewed) == actual.keys()
    assert {key for key in bindings if key.startswith(path + ":")} == actual.keys()


@pytest.mark.parametrize("path", sorted(REVIEW["modules"]))
def test_reviewed_technical_candidates_are_exact(path):
    _validate(path, (ROOT / path).read_bytes(), REVIEW["modules"][path], BINDINGS)


@pytest.mark.parametrize("path", sorted(REVIEW["modules"]))
def test_new_norm_in_a_reviewed_module_stays_unclassified(path):
    raw = (ROOT / path).read_bytes()
    changed = raw + b"\nPROJECT_VAT_RATE = 0.21\ndef extra_parking_requirement(area: float) -> float:\n    return area / 90\n"
    prior = dict(candidates(path, raw))
    fresh = {key for key, _ in candidates(path, changed)} - prior.keys()
    assert len(fresh) == 3
    assert all(key not in BINDINGS for key in fresh)
    with pytest.raises(AssertionError):
        _validate(path, changed, REVIEW["modules"][path], BINDINGS)


def test_changed_number_and_missing_reason_invalidate_the_review():
    path = "xlsx_eval.py"
    raw = (ROOT / path).read_bytes()
    changed = raw.replace(b"return 0.0", b"return 0.21", 1)
    assert changed != raw
    new = {key for key, _ in candidates(path, changed)} - dict(candidates(path, raw)).keys()
    assert new and all(key not in BINDINGS for key in new)
    with pytest.raises(AssertionError):
        _validate(path, changed, REVIEW["modules"][path], BINDINGS)
    record = deepcopy(REVIEW["modules"][path])
    record["groups"]["_as_number"]["reason"] = ""
    with pytest.raises(AssertionError):
        _validate(path, raw, record, BINDINGS)


def test_a_known_line_in_another_consumer_has_no_technical_admission():
    raw = (ROOT / "xlsx_eval.py").read_bytes()
    hits = list(candidates("engine/new_norms.py", raw))
    assert hits and all(key not in BINDINGS for key, _ in hits)
    path = "xlsx_eval.py"
    record = REVIEW["modules"][path]
    key = record["groups"]["_as_number"]["ids"][0]
    wrongly_bound = dict(BINDINGS, **{key: "msk.price"})
    with pytest.raises(AssertionError):
        _validate(path, raw, record, wrongly_bound)


def test_generic_helpers_keep_the_workbook_inputs_and_formula_origin():
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Inputs"
    sheet["A1"], sheet["B1"] = 73, .37
    sheet["C1"] = "=A1*B1"
    sheet["D1"] = "=UNSUPPORTED(A1)"
    expected = 73 * .37
    assert Evaluator(book).cell("Inputs", "C1") == pytest.approx(expected)
    content = io.BytesIO()
    book.save(content)
    original = content.getvalue()
    cached, report = with_cached_values(original)
    values = openpyxl.load_workbook(io.BytesIO(cached), data_only=True)
    formulas = openpyxl.load_workbook(io.BytesIO(cached), data_only=False)
    try:
        assert [values["Inputs"][cell].value for cell in ("A1", "B1")] == [73, .37]
        assert values["Inputs"]["C1"].value == pytest.approx(expected)
        assert values["Inputs"]["D1"].value is None
        assert formulas["Inputs"]["C1"].value == "=A1*B1"
        assert formulas["Inputs"]["D1"].value == "=UNSUPPORTED(A1)"
        assert report["written"] == report["unresolved"] == 1
        assert content.getvalue() == original
        # Универсальный вычислитель не даёт правового статуса формулам и
        # числам переданной книги: её собственный кандидат остаётся открытым.
        hits = list(candidates("templates/new_project.xlsx", original))
        assert len(hits) == 1 and hits[0][0] not in BINDINGS
    finally:
        values.close()
        formulas.close()
        book.close()
