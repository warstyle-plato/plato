"""Конечная ревизия CSS не принимает соседние числа, текст подсказок или новый CSS."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

import pytest

from scripts.normative_coverage import candidates

ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/css-technical-review-20261221.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
PATHS = sorted(REVIEW["modules"])


def _coordinates(raw, record):
    nodes = [node for node in ast.parse(raw.decode()).body
             if isinstance(node, ast.Assign)
             and isinstance(node.targets[0], ast.Name)
             and node.targets[0].id == record["owner"]["target"]]
    # MONITOR_PAGE is later reassigned. Review only the original literal.
    literals = [(node, item) for node in nodes for item in ast.walk(node.value)
                if isinstance(item, ast.Constant) and isinstance(item.value, str)
                and ("<style>" in item.value or node.targets[0].id == "REPORT_STYLE")]
    assert len(literals) == 1
    owner, literal = literals[0]
    if "<style>" in literal.value:
        opening = literal.value.index("<style>")
        closing = literal.value.index("</style>", opening)
        bounds = [literal.lineno + literal.value[:opening].count("\n"),
                  literal.lineno + literal.value[:closing].count("\n")]
        css = literal.value[opening + len("<style>"):closing]
    else:
        bounds, css = [literal.lineno, literal.end_lineno], literal.value
    return owner, literal, bounds, css


def _validate(path, raw, record, bindings):
    assert hashlib.sha256(raw).hexdigest() == record["sha256"]
    owner, literal, bounds, css = _coordinates(raw, record)
    assert {"target": owner.targets[0].id, "kind": type(owner).__name__,
            "lines": [owner.lineno, owner.end_lineno],
            "value_kind": type(owner.value).__name__} == record["owner"]
    assert [literal.lineno, literal.end_lineno] == record["literal_lines"]
    assert hashlib.sha256(literal.value.encode()).hexdigest() == record["literal_sha256"]
    assert hashlib.sha256(css.encode()).hexdigest() == record["css_sha256"]
    assert bounds == record["style_lines"]
    assert record["reason"].strip() and record["consumer_refs"]
    actual = {key for key, line in candidates(path, raw) if bounds[0] <= line <= bounds[1]}
    assert len(record["ids"]) == len(actual) == record["candidates"]
    assert set(record["ids"]) == actual
    assert all(bindings[key] == "technical" for key in actual)
    # Declared variables are theme colours. Dynamic colour/axis-position
    # inputs and generated captions are individually recorded, not admitted
    # as a generic right to put new project values into a stylesheet.
    custom = {key: value.strip() for key, value in
              re.findall(r"(--[\w-]+)\s*:\s*([^;}]+)", css)}
    assert custom == record["custom_properties"]
    assert all(re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value)
               for value in custom.values())
    references = set(re.findall(r"var\(\s*(--[\w-]+)", css))
    assert references - custom.keys() == set(record["dynamic_custom_properties"])
    generated = []
    lines = raw.decode().splitlines()
    for line in range(bounds[0], bounds[1] + 1):
        for match in re.finditer(r"(?<![\w-])content\s*:\s*([^;}]+)", lines[line - 1]):
            generated.append({"line": line, "value": match[1].strip()})
    assert generated == record["generated_content"]


@pytest.mark.parametrize("path", PATHS)
def test_css_classifications_bind_exact_source_ast_style_and_ids(path):
    _validate(path, (ROOT / path).read_bytes(), REVIEW["modules"][path], BINDINGS)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("inside", [True, False], ids=["inside-style", "outside-style"])
def test_new_financial_value_stays_unclassified_inside_or_outside_style(path, inside):
    raw = (ROOT / path).read_bytes()
    record = REVIEW["modules"][path]
    if inside:
        lines = raw.splitlines(keepends=True)
        # Insert before the closing style tag / triple quote, inside the
        # exact literal, without changing any existing candidate's content.
        lines.insert(record["style_lines"][1] - 1, b":root{--project-vat-rate:0.21}\n")
        changed = b"".join(lines)
    else:
        changed = raw + b"\nPROJECT_VAT_RATE = 0.21\n"
    fresh = set(dict(candidates(path, changed))) - set(dict(candidates(path, raw)))
    assert len(fresh) == 1 and not fresh & BINDINGS.keys()
    with pytest.raises(AssertionError):
        _validate(path, changed, record, BINDINGS)


def test_a_known_line_moved_out_of_style_loses_its_context_even_with_rebound_hashes():
    path = "market_search/cabinet.py"
    raw = (ROOT / path).read_bytes()
    record = deepcopy(REVIEW["modules"][path])
    lines = raw.splitlines(keepends=True)
    moved = lines.pop(212 - 1)  # *{box-sizing:border-box}
    assert moved.strip() == b"*{box-sizing:border-box}"
    lines.insert(record["style_lines"][1] - 1, moved)  # now after </style>
    changed = b"".join(lines)
    moved_id = next(key for key, line in candidates(path, raw) if line == 212)
    owner, literal, bounds, css = _coordinates(changed, record)
    assert dict(candidates(path, changed))[moved_id] > bounds[1]
    # Changing bookkeeping hashes cannot extend the finite reviewed IDs to
    # an HTML/JS context which was never read as CSS.
    record.update(sha256=hashlib.sha256(changed).hexdigest(),
                  literal_sha256=hashlib.sha256(literal.value.encode()).hexdigest(),
                  css_sha256=hashlib.sha256(css.encode()).hexdigest(), style_lines=bounds)
    record["owner"]["lines"] = [owner.lineno, owner.end_lineno]
    record["literal_lines"] = [literal.lineno, literal.end_lineno]
    with pytest.raises(AssertionError):
        _validate(path, changed, record, BINDINGS)


def test_finite_css_review_cannot_admit_another_consumer_or_semantic_class():
    path = "engine/page_styles.py"
    raw, record = (ROOT / path).read_bytes(), REVIEW["modules"][path]
    alternate = dict(candidates("engine/new_financial_page.py", raw))
    assert alternate and not alternate.keys() & BINDINGS.keys()
    key = record["ids"][0]
    for classification in ("project", "user", "mo.unassigned"):
        with pytest.raises(AssertionError):
            _validate(path, raw, record, dict(BINDINGS, **{key: classification}))
    without_reason = deepcopy(record)
    without_reason["reason"] = ""
    with pytest.raises(AssertionError):
        _validate(path, raw, without_reason, BINDINGS)


def test_css_review_leaves_actual_source_values_and_financial_predicates_outside():
    reviewed = {key for record in REVIEW["modules"].values() for key in record["ids"]}
    assert len(reviewed) == 932
    examples = {
        # Existing model entry retains its own inventory ID.
        "data/normatives/registry.json:a2fa7eed54fd43f284d8:1": "msk.own",
        # A real down-payment percentage and a financial warning predicate
        # retain their open review state. Neither is presentation CSS.
        "market_search/registry_data/moscow-installments-2026-09.json:749b3947bc527bae3420:1": None,
        "developaid_management_report.py:34cf737d48b606aa8a08:1": None,
    }
    for key, classification in examples.items():
        path = key.rsplit(":", 2)[0]
        assert key in dict(candidates(path, (ROOT / path).read_bytes()))
        assert key not in reviewed and BINDINGS.get(key) == classification


def test_prior_finite_monitor_set_does_not_accept_new_main_css_after_hash_rebinding():
    path = "developaid_monitor_page.py"
    raw = (ROOT / path).read_bytes()
    record = deepcopy(REVIEW["modules"][path])
    delta = record["main_integration"]
    previous, added = set(delta["previous_ids"]), set(delta["added_ids"])
    assert len(previous) == 115 and len(added) == 8 and not previous & added
    compact = record["gpr_compact_integration"]
    retired, replacement = compact["retired_id"], compact["replacement_id"]
    assert retired in previous and replacement not in previous | added
    assert (previous | added) - {retired} | {replacement} == set(record["ids"])
    assert retired not in BINDINGS and BINDINGS[replacement] == "technical"
    line = raw.decode().splitlines()[compact["line"]-1]
    assert line.startswith(compact["inserted_text"])
    lines = raw.decode().splitlines()
    assert len(delta["added_source_lines"]) == 9
    assert all(lines[item["line"] - 1] == item["text"]
               for item in delta["added_source_lines"])
    # The current source/AST/CSS hashes alone cannot silently expand the
    # previously reviewed115-ID set. The eight additions require explicit IDs.
    record["ids"] = sorted(previous - {retired} | {replacement})
    record["candidates"] = len(previous)
    with pytest.raises(AssertionError):
        _validate(path, raw, record, BINDINGS)


@pytest.mark.parametrize("declaration", [
    ".contract-calendar-review details p{overflow-wrap:anywhere}",
    ".contract-lift-review{padding:10px;background:#f6f9fc;border-radius:8px;line-height:1.45;overflow-wrap:anywhere}",
])
def test_new_main_css_binding_does_not_follow_declaration_outside_style(declaration):
    path = "developaid_monitor_page.py"
    raw = (ROOT / path).read_bytes()
    record = deepcopy(REVIEW["modules"][path])
    lines = raw.splitlines(keepends=True)
    offset = next(i for i, line in enumerate(lines) if line.decode().strip() == declaration)
    moved_id = next(key for key, line in candidates(path, raw) if line == offset + 1)
    assert moved_id in record["main_integration"]["added_ids"]
    moved = lines.pop(offset)
    lines.insert(record["style_lines"][1] - 1, moved)
    changed = b"".join(lines)
    owner, literal, bounds, css = _coordinates(changed, record)
    assert dict(candidates(path, changed))[moved_id] > bounds[1]
    record.update(sha256=hashlib.sha256(changed).hexdigest(),
                  literal_sha256=hashlib.sha256(literal.value.encode()).hexdigest(),
                  css_sha256=hashlib.sha256(css.encode()).hexdigest(), style_lines=bounds)
    record["owner"]["lines"] = [owner.lineno, owner.end_lineno]
    record["literal_lines"] = [literal.lineno, literal.end_lineno]
    with pytest.raises(AssertionError):
        _validate(path, changed, record, BINDINGS)
