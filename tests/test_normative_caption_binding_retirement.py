"""История заменённых строк не является активным допуском исчезнувшего кода."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

from scripts.normative_coverage import candidates, scan


ROOT = Path(__file__).parents[1]
LEDGER = json.loads((ROOT / "docs/normative/retired-caption-bindings-20261222.json").read_text())
BINDINGS = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
RETIRED = {record["id"] for record in LEDGER["records"]}
SOURCES = tuple(sorted(LEDGER["current_sources"]))


def _canonical(mapping):
    return json.dumps(mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _stale(mapping):
    # This is the same candidate iterator and active-site rule used by strict.
    seen = {hit["id"] for hit in scan(SOURCES, mapping) if hit["classification"] is not None}
    return {key for key in mapping if key.split(":", 1)[0] in SOURCES} - seen


def _check_active_map(mapping):
    assert not RETIRED & mapping.keys()
    assert not _stale(mapping)
    restored_parent = dict(mapping)
    restored_parent.update({record["id"]: record["classification"] for record in LEDGER["records"]})
    assert len(mapping) == LEDGER["current_active_mapping_count"]
    assert len(restored_parent) == LEDGER["parent_active_mapping_count"]
    assert hashlib.sha256(_canonical(restored_parent)).hexdigest() == LEDGER["parent_active_mapping_canonical_sha256"]


def _check_history(record):
    path = record["id"].split(":", 1)[0]
    old = record["old_source"]
    context = old["context"]
    # The scanner itself must reproduce the historical ID from its exact line.
    assert dict(candidates(path, context["text"].encode()))[record["id"]] == old["line"] - context["start_line"] + 1
    assert context["text"].splitlines()[old["line"] - context["start_line"]].strip() == old["text"]
    assert old["owner"]["lines"][0] <= old["line"] <= old["owner"]["lines"][1]
    assert record["classification"] == "technical" and record["reason"].strip()
    assert len(record["last_present_parent"]) == len(record["first_replaced_commit"]) == 40
    assert len(record["transition_diff_sha256"]) == 64
    current = (ROOT / path).read_bytes()
    lines = current.decode().splitlines()
    actual = dict(candidates(path, current))
    assert record["id"] not in actual
    assert record["current_replacements"] or record["current_noncandidate_replacements"]
    for replacement in record["current_replacements"]:
        assert actual[replacement["id"]] == replacement["line"]
        assert lines[replacement["line"] - 1].strip() == replacement["text"]
        assert BINDINGS[replacement["id"]] == replacement["classification"] == "technical"
    for replacement in record["current_noncandidate_replacements"]:
        assert replacement["candidate"] is False
        assert replacement["line"] not in actual.values()
        assert lines[replacement["line"] - 1].strip() == replacement["text"]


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


def test_runtime_scanner_and_previous_reviews_are_unchanged():
    for path, digest in LEDGER["unchanged_evidence"].items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
    for path, evidence in LEDGER["current_sources"].items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == evidence["sha256"]
