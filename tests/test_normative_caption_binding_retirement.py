"""История заменённых строк не является активным допуском исчезнувшего кода."""
from copy import deepcopy
import ast
import io
import json
from pathlib import Path
import re
import tempfile
import tokenize

import pytest

from scripts import normative_coverage as coverage
from scripts.normative_coverage import candidates, scan


ROOT = Path(__file__).parents[1]
LEDGER = json.loads((ROOT / "docs/normative/retired-caption-bindings-20261222.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
RETIRED = {record["id"] for record in LEDGER["records"]}
SOURCES = tuple(sorted(LEDGER["current_sources"]))
DISPLAY_PROBES = (
    ("management_shell.py", "management_shell.py:8a4c6ef9af3d28057d8d:1", "height:26px;width:auto;max-width:100%"),
    ("engine/page_js_tep.py", "engine/page_js_tep.py:9ceccaed4203cab64914:1", "font-size:11px"),
)


def _stale(mapping):
    # This is the same candidate iterator and active-site rule used by strict.
    seen = {hit["id"] for hit in scan(SOURCES, mapping) if hit["classification"] is not None}
    return {key for key in mapping if key.split(":", 1)[0] in SOURCES} - seen


def _check_active_map(mapping):
    assert not RETIRED & mapping.keys()
    assert not _stale(mapping)
    actual = {hit["id"] for hit in scan(SOURCES, mapping)}
    # A successor still present verbatim cannot silently lose its admission.
    # Later reviewed source statements and unrelated new bindings are allowed;
    # the exact parent-map delta belongs to this change's review, not forever.
    for record in LEDGER["records"]:
        for successor in record["current_replacements"]:
            if successor["id"] in actual:
                assert mapping.get(successor["id"]) == "technical"


def _python_line_literals(line):
    values = []
    tokens = tokenize.generate_tokens(io.StringIO(line).readline)
    while True:
        try:
            token = next(tokens)
        except (StopIteration, tokenize.TokenError):
            break
        if token.type in (tokenize.STRING, tokenize.NUMBER) or (
                token.type == tokenize.NAME and token.string in ("True", "False", "None")):
            value = ast.literal_eval(token.string)
            values.append({"column": len(line[:token.start[1]].encode()),
                           "kind": type(value).__name__, "value": value})
    return {"kind": "python_ast_constants", "values": values}


def _check_history(record):
    path = record["id"].split(":", 1)[0]
    old = record["old_source"]
    context = old["context"]
    # The scanner itself must reproduce the historical ID from its exact line.
    assert dict(candidates(path, context["text"].encode()))[record["id"]] == old["line"] - context["start_line"] + 1
    assert context["text"].splitlines()[old["line"] - context["start_line"]].strip() == old["text"]
    historical_line = context["text"].splitlines()[old["line"] - context["start_line"]]
    if path == "engine/page_js_tep.py":
        expected = {"kind": "embedded_js_line", "numeric_tokens": re.findall(
            r"(?<![\w])\d+(?:\.\d+)?", historical_line)}
    else:
        expected = _python_line_literals(historical_line)
    assert old["literal_values"] == expected
    assert old["owner"]["lines"][0] <= old["line"] <= old["owner"]["lines"][1]
    assert record["classification"] == "technical" and record["reason"].strip()
    assert len(record["last_present_parent"]) == len(record["first_replaced_commit"]) == 40
    assert len(record["transition_diff_sha256"]) == 64
    # These are frozen c0 snapshots, not requirements on every future source.
    # Validate their own exact candidate IDs/values without live line pins.
    assert record["current_replacements"] or record["current_noncandidate_replacements"]
    for replacement in record["current_replacements"]:
        assert replacement["id"] in dict(candidates(path, replacement["text"].encode()))
        assert replacement["classification"] == "technical"
    for replacement in record["current_noncandidate_replacements"]:
        assert replacement["candidate"] is False
        assert not list(candidates(path, replacement["text"].encode()))


def test_only_the_eleven_replaced_bindings_leave_the_active_map():
    assert len(RETIRED) == len(LEDGER["records"]) == LEDGER["retired_count"] == 11
    assert LEDGER["parent_active_mapping_count"] - LEDGER["current_active_mapping_count"] == 11
    _check_active_map(BINDINGS)


@pytest.mark.parametrize("record", LEDGER["records"], ids=lambda row: row["id"])
def test_every_retirement_has_its_old_line_and_exact_current_outcome(record):
    _check_history(record)


@pytest.mark.parametrize("key", sorted(RETIRED))
def test_each_retired_id_is_stale_if_reactivated(key):
    changed = dict(BINDINGS, **{key: "technical"})
    assert _stale(changed) == {key}
    with pytest.raises(AssertionError):
        _check_active_map(changed)


@pytest.mark.parametrize("mutation", ["remove", "reclassify", "add"])
def test_retirement_cannot_hide_a_different_mapping_change(mutation):
    changed = dict(BINDINGS)
    key = LEDGER["records"][0]["current_replacements"][0]["id"]
    if mutation == "remove":
        del changed[key]
    elif mutation == "reclassify":
        changed[key] = "user"
    else:
        changed["engine/norms.py:not-a-reviewed-source-line:1"] = "technical"
    with pytest.raises(AssertionError):
        _check_active_map(changed)


def test_a_changed_historical_numeric_fallback_cannot_borrow_the_old_id():
    record = deepcopy(next(row for row in LEDGER["records"] if "built or 0.0" in row["old_source"]["text"]))
    record["old_source"]["context"]["text"] = record["old_source"]["context"]["text"].replace("built or 0.0", "built or 0.21")
    with pytest.raises((AssertionError, KeyError)):
        _check_history(record)


def test_changed_historical_value_metadata_cannot_borrow_the_old_line():
    record = deepcopy(next(row for row in LEDGER["records"] if "built or 0.0" in row["old_source"]["text"]))
    number = next(value for value in record["old_source"]["literal_values"]["values"] if value["kind"] == "float")
    number["value"] = 0.21
    with pytest.raises(AssertionError):
        _check_history(record)


def test_changed_historical_id_cannot_borrow_the_old_line():
    record = deepcopy(LEDGER["records"][0])
    record["id"] = record["id"].replace(":", ":not-the-reviewed-hash:", 1)
    with pytest.raises((AssertionError, KeyError)):
        _check_history(record)


@pytest.mark.parametrize("path,key,display", DISPLAY_PROBES)
def test_a_future_actual_display_binding_is_allowed_without_rewriting_history(path, key, display):
    raw = (ROOT / path).read_bytes()
    line = dict(candidates(path, raw))[key]
    assert display in raw.decode().splitlines()[line - 1]
    assert key not in RETIRED
    assert key not in {successor["id"] for record in LEDGER["records"]
                       for successor in record["current_replacements"]}
    # Derive a memory-only baseline even after a later review admits this
    # display site. Its live classification is not required to stay unknown.
    baseline = dict(BINDINGS)
    baseline.pop(key, None)
    _check_active_map(baseline)
    _check_active_map(dict(baseline, **{key: "technical"}))


@pytest.mark.parametrize("registered", [(), (0,), (1,), (0, 1)],
                         ids=["neither", "logo", "font", "both"])
def test_persistent_display_probe_accepts_current_and_future_registry_states(monkeypatch, registered):
    registry = dict(BINDINGS)
    for _, key, _ in DISPLAY_PROBES:
        registry.pop(key, None)
    for index in registered:
        registry[DISPLAY_PROBES[index][1]] = "technical"
    monkeypatch.setitem(globals(), "BINDINGS", registry)
    # Execute the entire persistent positive test, including its provenance
    # assertions, rather than only exercising the active-map helper.
    for probe in DISPLAY_PROBES:
        test_a_future_actual_display_binding_is_allowed_without_rewriting_history(*probe)


def test_nonchanging_line_insertions_do_not_rewrite_retirement_history(monkeypatch, tmp_path):
    history_bytes = (ROOT / "docs/normative/retired-caption-bindings-20261222.json").read_bytes()
    with tempfile.TemporaryDirectory(dir=tmp_path) as directory, monkeypatch.context() as scoped:
        shifted_root = Path(directory)
        for path in SOURCES:
            destination = shifted_root / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(b"# Unrelated maintenance comment.\n\n" + (ROOT / path).read_bytes())
        scoped.setattr(coverage, "ROOT", shifted_root)
        _check_active_map(BINDINGS)  # Actual standard scan, with shifted line numbers.
        for record in LEDGER["records"]:
            _check_history(record)
    assert (ROOT / "docs/normative/retired-caption-bindings-20261222.json").read_bytes() == history_bytes
