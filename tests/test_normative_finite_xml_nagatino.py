"""Конечные XML/CSS ID не принимают новые величины и другой AST-контекст."""
import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re

import pytest

from scripts.normative_coverage import candidates


ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/finite-xml-nagatino-review-20261221.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _blob(raw):
    return hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()


def _docstring_lines(node):
    if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        if (node.body and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)):
            return [node.body[0].lineno, node.body[0].end_lineno]
    return None


def _name(node):
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
        return node.targets[0].id
    return None


def _owner_metadata(node):
    result = {
        "name": _name(node), "kind": type(node).__name__,
        "lines": [node.lineno, node.end_lineno],
        "ast_sha256": _sha(ast.dump(node, include_attributes=False).encode()),
        "docstring_lines": _docstring_lines(node),
    }
    if isinstance(node, ast.Assign):
        result["value_kind"] = type(node.value).__name__
    return result


def _owner(tree, record):
    matches = [node for node in tree.body
               if _name(node) == record["name"] and type(node).__name__ == record["kind"]]
    assert len(matches) == 1, record["name"]
    return matches[0]


def _same_source(path, raw, record):
    assert path == record["path"]
    assert _sha(raw) == record["source_sha256"]
    assert _blob(raw) == record["git_blob"]


def _check_owner(node, record):
    assert record["reason"].strip()
    for key, value in _owner_metadata(node).items():
        assert record[key] == value, (record["name"], key)


def _in_owner(line, node):
    doc = _docstring_lines(node)
    return node.lineno <= line <= node.end_lineno and not (doc and doc[0] <= line <= doc[1])


def _validate_xml(path, raw, record, bindings):
    _same_source(path, raw, record)
    tree = ast.parse(raw.decode())
    hits = list(candidates(path, raw))
    approved = set()
    for item in record["owners"]:
        node = _owner(tree, item)
        _check_owner(node, item)
        actual = {key for key, line in hits if _in_owner(line, node)}
        assert len(item["ids"]) == len(actual) == item["candidates"]
        assert set(item["ids"]) == actual
        assert not approved & actual
        assert all(bindings.get(key) == "technical" for key in actual)
        approved.update(actual)
    assert len(approved) == record["candidates"]
    for item in record["excluded_owners"]:
        node = _owner(tree, item)
        _check_owner(node, item)
        excluded = {key for key, line in hits if node.lineno <= line <= node.end_lineno}
        assert not excluded & approved
        assert all(bindings.get(key) is None for key in excluded)
    # Historical money/performance examples in docstrings are outside the
    # reviewed runtime statements. Engine parts are read as AST, not imported.
    for node in ast.walk(tree):
        doc = _docstring_lines(node)
        if doc:
            excluded = {key for key, line in hits if doc[0] <= line <= doc[1]}
            assert not excluded & approved
            assert all(bindings.get(key) is None for key in excluded)


def _style_info(raw, record):
    owner = _owner(ast.parse(raw.decode()), record["owner"])
    literals = [node for node in ast.walk(owner.value)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
                and "<style>" in node.value]
    assert len(literals) == 1
    literal = literals[0]
    opening = literal.value.index("<style>")
    closing = literal.value.index("</style>", opening)
    bounds = [literal.lineno + literal.value[:opening].count("\n"),
              literal.lineno + literal.value[:closing].count("\n")]
    return owner, literal, bounds, literal.value[opening + len("<style>"):closing]


def _validate_css(path, raw, record, bindings):
    _same_source(path, raw, record)
    assert record["reason"].strip() and record["consumer_refs"]
    owner, literal, bounds, css = _style_info(raw, record)
    _check_owner(owner, record["owner"])
    assert [literal.lineno, literal.end_lineno] == record["literal_lines"]
    assert _sha(literal.value.encode()) == record["literal_sha256"]
    assert _sha(css.encode()) == record["css_sha256"]
    assert bounds == record["style_lines"]
    actual = {key for key, line in candidates(path, raw) if bounds[0] <= line <= bounds[1]}
    assert len(record["ids"]) == len(actual) == record["candidates"]
    assert set(record["ids"]) == actual
    assert all(bindings.get(key) == "technical" for key in actual)
    custom = {name: value.strip() for name, value in
              re.findall(r"(--[\w-]+)\s*:\s*([^;}]+)", css)}
    assert custom == record["custom_properties"]
    assert all(re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value)
               for value in custom.values())
    references = set(re.findall(r"var\(\s*(--[\w-]+)", css))
    assert references - custom.keys() == set(record["dynamic_custom_properties"])
    lines = raw.decode().splitlines()
    generated = [{"line": line, "value": match[1].strip()}
                 for line in range(bounds[0], bounds[1] + 1)
                 for match in re.finditer(r"(?<![\w-])content\s*:\s*([^;}]+)", lines[line - 1])]
    assert generated == record["generated_content"]


def _bookkeep_xml(raw, record):
    """Refresh source/AST hashes and coordinates, never the finite ID sets."""
    changed = deepcopy(record)
    changed.update(source_sha256=_sha(raw), git_blob=_blob(raw))
    tree = ast.parse(raw.decode())
    for item in changed["owners"] + changed["excluded_owners"]:
        item.update(_owner_metadata(_owner(tree, item)))
    return changed


def _bookkeep_css(raw, record):
    """Refresh bookkeeping, retaining reviewed IDs and semantic declarations."""
    changed = deepcopy(record)
    changed.update(source_sha256=_sha(raw), git_blob=_blob(raw))
    owner, literal, bounds, css = _style_info(raw, changed)
    changed["owner"].update(_owner_metadata(owner))
    changed.update(literal_lines=[literal.lineno, literal.end_lineno],
                   literal_sha256=_sha(literal.value.encode()),
                   css_sha256=_sha(css.encode()), style_lines=bounds)
    return changed


def _fresh_unknown(path, before, after):
    fresh = set(dict(candidates(path, after))) - set(dict(candidates(path, before)))
    assert fresh and all(BINDINGS.get(key) is None for key in fresh)
    return fresh


@pytest.mark.parametrize("family", ["xml", "css"])
def test_finite_technical_review_binds_exact_source_and_context(family):
    record = REVIEW[family]
    validate = _validate_xml if family == "xml" else _validate_css
    validate(record["path"], (ROOT / record["path"]).read_bytes(), record, BINDINGS)


def test_scope_is_exact_136_xml_and_53_css_without_legal_admission():
    xml_ids = {key for item in REVIEW["xml"]["owners"] for key in item["ids"]}
    css_ids = set(REVIEW["css"]["ids"])
    assert len(REVIEW["xml"]["owners"]) == 20
    assert len(xml_ids) == 136 and len(css_ids) == 53 and not xml_ids & css_ids
    assert REVIEW["classification"] == "technical"
    assert REVIEW["legal_readiness_accepted"] is False
    assert {item["name"] for item in REVIEW["xml"]["excluded_owners"]} == {
        "_V4_CF_FIRST_COL", "_V4_CF_LAST_COL", "_V4_LAST_COLUMN", "_V4_MONTH_COLUMNS",
        "_v4_month_span", "_v4_normalized", "_v4_fold_tail",
    }


@pytest.mark.parametrize("name", ["_v4_column_letter", "_v4_set_cells", "_v4_workbook_with_entry"])
def test_new_business_value_in_xml_helper_remains_unknown_after_hash_rebinding(name):
    record = REVIEW["xml"]
    raw = (ROOT / record["path"]).read_bytes()
    owner = _owner(ast.parse(raw.decode()), next(item for item in record["owners"] if item["name"] == name))
    doc = _docstring_lines(owner)
    at = doc[1] if doc else owner.body[0].lineno - 1
    lines = raw.splitlines(keepends=True)
    lines.insert(at, b"    PROJECT_VAT_RATE = 0.21\n")
    changed = b"".join(lines)
    _fresh_unknown(record["path"], raw, changed)
    with pytest.raises(AssertionError):
        _validate_xml(record["path"], changed, _bookkeep_xml(changed, record), BINDINGS)


def test_known_xml_line_does_not_follow_into_unreviewed_owner_after_hash_rebinding():
    record = REVIEW["xml"]
    raw = (ROOT / record["path"]).read_bytes()
    lines = raw.splitlines(keepends=True)
    offset = next(i for i, line in enumerate(lines) if line.strip() ==
                  b'return rels.replace("</Relationships>", links + "</Relationships>", 1)')
    moved_id = next(key for key, line in candidates(record["path"], raw) if line == offset + 1)
    moved = lines.pop(offset)
    changed = b"".join(lines) + b"\ndef project_formula():\n" + moved
    assert moved_id in dict(candidates(record["path"], changed))
    assert BINDINGS[moved_id] == "technical"
    with pytest.raises(AssertionError):
        _validate_xml(record["path"], changed, _bookkeep_xml(changed, record), BINDINGS)


def test_known_xml_line_does_not_become_a_classified_docstring_after_hash_rebinding():
    record = REVIEW["xml"]
    raw = (ROOT / record["path"]).read_bytes()
    tree = ast.parse(raw.decode())
    owner = _owner(tree, next(item for item in record["owners"] if item["name"] == "_v4_types_with_entry"))
    lines = raw.splitlines(keepends=True)
    offset = next(i for i, line in enumerate(lines) if line.strip() ==
                  b'return types.replace("</Types>", overrides + "</Types>", 1)')
    moved_id = next(key for key, line in candidates(record["path"], raw) if line == offset + 1)
    moved = lines.pop(offset)
    lines[owner.body[0].lineno - 1:owner.body[0].lineno - 1] = [b'    """\n', moved, b'    """\n']
    changed = b"".join(lines)
    assert moved_id in dict(candidates(record["path"], changed))
    with pytest.raises(AssertionError):
        _validate_xml(record["path"], changed, _bookkeep_xml(changed, record), BINDINGS)


def test_new_outside_xml_value_remains_unknown_with_unchanged_reviewed_owners():
    record = REVIEW["xml"]
    raw = (ROOT / record["path"]).read_bytes()
    changed = raw + b"\nPROJECT_VAT_RATE = 0.21\n"
    _fresh_unknown(record["path"], raw, changed)
    # The existing finite subproof can still match; the new outside value
    # retains an unknown ID for the unchanged strict coverage gate to reject.
    _validate_xml(record["path"], changed, _bookkeep_xml(changed, record), BINDINGS)


@pytest.mark.parametrize("declaration", [
    b'.new-note::before{content:"VAT 21%"}\n',
    b":root{--project-vat-rate:0.21}\n",
])
def test_new_css_business_content_or_rate_remains_unknown_after_hash_rebinding(declaration):
    record = REVIEW["css"]
    raw = (ROOT / record["path"]).read_bytes()
    lines = raw.splitlines(keepends=True)
    lines.insert(record["style_lines"][1] - 1, declaration)
    changed = b"".join(lines)
    _fresh_unknown(record["path"], raw, changed)
    with pytest.raises(AssertionError):
        _validate_css(record["path"], changed, _bookkeep_css(changed, record), BINDINGS)


def test_known_css_line_does_not_follow_outside_style_after_hash_rebinding():
    record = REVIEW["css"]
    raw = (ROOT / record["path"]).read_bytes()
    lines = raw.splitlines(keepends=True)
    chosen = next((key, line) for key, line in candidates(record["path"], raw)
                  if record["style_lines"][0] < line < record["style_lines"][1]
                  and lines[line - 1].lstrip().startswith(b".head h1"))
    moved_id, line = chosen
    moved = lines.pop(line - 1)
    lines.insert(record["style_lines"][1] - 1, moved)
    changed = b"".join(lines)
    rebound = _bookkeep_css(changed, record)
    assert dict(candidates(record["path"], changed))[moved_id] > rebound["style_lines"][1]
    with pytest.raises(AssertionError):
        _validate_css(record["path"], changed, rebound, BINDINGS)


def test_new_financial_html_outside_css_remains_unknown_after_hash_rebinding():
    record = REVIEW["css"]
    raw = (ROOT / record["path"]).read_bytes()
    lines = raw.splitlines(keepends=True)
    lines.insert(record["style_lines"][1], b'<input name="project-price" value="123456.78">\n')
    changed = b"".join(lines)
    _fresh_unknown(record["path"], raw, changed)
    _validate_css(record["path"], changed, _bookkeep_css(changed, record), BINDINGS)


@pytest.mark.parametrize("family", ["xml", "css"])
@pytest.mark.parametrize("classification", ["project", "msk.own", None])
def test_finite_review_rejects_missing_or_different_semantic_class(family, classification):
    record = REVIEW[family]
    raw = (ROOT / record["path"]).read_bytes()
    key = record["owners"][0]["ids"][0] if family == "xml" else record["ids"][0]
    bindings = dict(BINDINGS)
    if classification is None:
        bindings.pop(key)
    else:
        bindings[key] = classification
    validate = _validate_xml if family == "xml" else _validate_css
    with pytest.raises(AssertionError):
        validate(record["path"], raw, record, bindings)


@pytest.mark.parametrize("family", ["xml", "css"])
def test_finite_review_requires_reason_and_does_not_admit_other_consumer(family):
    record = deepcopy(REVIEW[family])
    raw = (ROOT / record["path"]).read_bytes()
    validate = _validate_xml if family == "xml" else _validate_css
    alternate = "engine/new_financial_consumer.py"
    assert not set(dict(candidates(alternate, raw))) & BINDINGS.keys()
    with pytest.raises(AssertionError):
        validate(alternate, raw, record, BINDINGS)
    if family == "xml":
        record["owners"][0]["reason"] = ""
    else:
        record["reason"] = ""
    with pytest.raises(AssertionError):
        validate(record["path"], raw, record, BINDINGS)
