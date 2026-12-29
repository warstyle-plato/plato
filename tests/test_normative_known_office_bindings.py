"""Finite status carriers cannot admit a future business input."""
from copy import deepcopy
import ast
import hashlib
import json
import re
from pathlib import Path

import pytest
from scripts.normative_coverage import candidates

ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/known-office-readiness-review-20261221.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())


def _check(path, raw, record):
    assert hashlib.sha256(raw).hexdigest() == record["sha256"]
    actual = dict(candidates(path, raw))
    lines = raw.decode().splitlines()
    owners = {node.name: (node.lineno, node.end_lineno) for node in ast.parse(raw.decode()).body
              if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if path in ("engine/page_js_inputs.py", "engine/page_js_tep.py"):
        source = raw.decode()
        for declaration in re.finditer(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", source):
            end = source.find("\n}", declaration.end())
            if end >= 0:
                owners[declaration.group(1)] = (source.count("\n", 0, declaration.start())+1,
                                               source.count("\n", 0, end)+2)
    for owner, group in record["groups"].items():
        assert group["reason"].strip()
        start, end = owners[owner]
        for site in group["sites"]:
            assert start <= site["line"] <= end
            assert actual[site["id"]] == site["line"]
            assert lines[site["line"]-1].strip() == site["text"]
            assert BINDINGS[site["id"]] == "technical"


@pytest.mark.parametrize("path", sorted(REVIEW["modules"]))
def test_exact_status_carriers(path):
    _check(path, (ROOT / path).read_bytes(), REVIEW["modules"][path])


@pytest.mark.parametrize("insertion", [
    b"    PROJECT_VAT_RATE = 0.21\n",
    b"    RIGHTS_ACCESS_LIMIT = 7\n",
    b"    LICENSE_SEAT_LIMIT = 13\n",
])
def test_new_business_input_inside_readiness_helper_remains_unknown_after_hash_refresh(insertion):
    path = "engine/norms.py"
    raw = (ROOT / path).read_bytes()
    before = b"    gaps: list[dict[str, str]] = []\n"
    changed = raw.replace(before, insertion + before, 1)
    assert changed != raw
    service_record = deepcopy(REVIEW["modules"][path])
    service_record["sha256"] = hashlib.sha256(changed).hexdigest()
    now = dict(candidates(path, changed))
    for group in service_record["groups"].values():
        for site in group["sites"]:
            site["line"] = now[site["id"]]
    _check(path, changed, service_record)  # Updating service hashes admits no new IDs.
    fresh = now.keys() - dict(candidates(path, raw)).keys()
    assert fresh and not fresh & BINDINGS.keys()


def test_new_context_and_numeric_default_do_not_inherit_bindings():
    path = "engine/norms.py"
    raw = (ROOT / path).read_bytes()
    changed = raw.replace(b"value == 0 for value in (", b"value == 0.21 for value in (", 1)
    fresh = {key for key, _ in candidates(path, changed)} - dict(candidates(path, raw)).keys()
    assert fresh and not fresh & BINDINGS.keys()
    moved = {key for key, _ in candidates("engine/new_business_rules.py", raw)}
    assert moved and not moved & BINDINGS.keys()


def test_reviewed_docstrings_are_confined_to_non_executable_spans():
    path = "engine/norms.py"
    raw = (ROOT / path).read_bytes()
    actual = dict(candidates(path, raw))
    owners = {node.name: node for node in ast.parse(raw).body if isinstance(node, ast.FunctionDef)}
    names = ("parking_basis_readiness", "parking_provision_view")
    for key, name in zip(REVIEW["excluded_new_docstring_ids"], names, strict=True):
        node = owners[name]
        assert ast.get_docstring(node)
        assert node.body[0].lineno <= actual[key] <= node.body[0].end_lineno
        assert BINDINGS[key] == "technical"


def test_a_reviewed_carrier_moved_to_another_owner_is_not_admitted_by_hash_refresh():
    path = "engine/norms.py"
    raw = (ROOT / path).read_bytes()
    line = b'    return parking_provision(previous.get("built") if built is None else built, requirement)'
    assert raw.count(line) == 1
    changed = raw.replace(line, b'    return None\n\ndef unrelated_business_carrier():\n' + line, 1)
    record = deepcopy(REVIEW["modules"][path])
    record["sha256"] = hashlib.sha256(changed).hexdigest()
    now = dict(candidates(path, changed))
    for group in record["groups"].values():
        for site in group["sites"]:
            site["line"] = now[site["id"]]
    with pytest.raises(AssertionError):
        _check(path, changed, record)


def test_numeric_area_carriers_are_not_admitted_as_caption_technical():
    # The 21 December inventory excluded these from caption approval.
    # A separate review on 29 December binds only these exact project formulas.
    rows = REVIEW["unclassified_numeric_carriers"]
    assert len(rows) == 3
    for site in rows:
        path = site["id"].split(":", 1)[0]
        actual = dict(candidates(path, (ROOT / path).read_bytes()))
        assert actual[site["id"]] == site["line"]
        text = (ROOT / path).read_text().splitlines()[site["line"] - 1].strip()
        assert text == site["text"] and site["reason"].strip()
        assert BINDINGS[site["id"]] == "project"
        raw = (ROOT / path).read_bytes()
        if path == "engine/norms.py":
            owner = next(n for n in ast.parse(raw).body
                         if isinstance(n, ast.FunctionDef) and n.name == "underground_parking_requirement")
            assert owner.lineno <= site["line"] <= owner.end_lineno
        else:
            assert path == "engine/page_js_inputs.py"
            body = raw.decode().split("function getGlavapuUnderground(){", 1)[1].split("\n}", 1)[0]
            assert text in body
        changed = raw.replace(text.encode(), text.replace("*", "*1.17*", 1).encode(), 1)
        fresh = dict(candidates(path, changed)).keys() - actual.keys()
        assert fresh and not fresh & BINDINGS.keys()


def test_repeated_else_carrier_is_not_inherited_by_an_unrelated_owner():
    path = "engine/norms.py"
    actual = dict(candidates(path, (ROOT / path).read_bytes()))
    retired = "engine/norms.py:675c27cf4847cf5fe49a:11"
    reviewed = "engine/norms.py:675c27cf4847cf5fe49a:12"
    sites = REVIEW["modules"][path]["groups"]["parking_demand"]["sites"]
    assert retired in actual and retired not in BINDINGS
    assert reviewed == sites[0]["id"] and actual[reviewed] == sites[0]["line"]
    assert BINDINGS[reviewed] == "technical"
