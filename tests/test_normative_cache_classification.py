"""Точные технические строки кэшей не принимают данные/формулы источника."""
import ast
import contextvars
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path

import pytest

import developaid_monthly_budget_cache as budget_cache
import developaid_reports_build_state as build_state
import developaid_reports_cache_events as cache_events

from scripts.normative_coverage import candidates

ROOT = Path(__file__).parents[1]
REVIEW = json.loads((ROOT / "docs/normative/cache-technical-review-20261221.json").read_text())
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
        elif isinstance(node, ast.If):
            name = "<fork_registration>"
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            name = "<docstring>"
        else:
            continue
        nodes[name] = (node.lineno, node.end_lineno)
    seen = []
    for name, group in record["groups"].items():
        assert group["reason"].strip()
        start, end = nodes[name]
        assert group["lines"] == [start, end]
        for key in group["ids"]:
            assert start <= actual[key] <= end
            assert bindings[key] == "technical"
            seen.append(key)
    assert len(seen) == len(set(seen)) == record["candidates"]
    assert set(seen) == actual.keys()
    assert {key for key in bindings if key.startswith(path + ":")} == actual.keys()


@pytest.mark.parametrize("path", sorted(REVIEW["modules"]))
def test_cache_classifications_are_exact(path):
    _validate(path, (ROOT / path).read_bytes(), REVIEW["modules"][path], BINDINGS)


@pytest.mark.parametrize("path", sorted(REVIEW["modules"]))
def test_a_new_rate_in_a_cache_is_still_unclassified(path):
    raw = (ROOT / path).read_bytes()
    changed = raw + b"\nPROJECT_VAT_RATE = 0.21\n"
    fresh = {key for key, _ in candidates(path, changed)} - dict(candidates(path, raw)).keys()
    assert len(fresh) == 1 and not fresh & BINDINGS.keys()
    with pytest.raises(AssertionError):
        _validate(path, changed, REVIEW["modules"][path], BINDINGS)


def test_a_cache_review_cannot_admit_a_user_value_or_another_source():
    path = "developaid_monthly_budget_cache.py"
    raw = (ROOT / path).read_bytes()
    record = REVIEW["modules"][path]
    key = record["groups"]["MAX_BYTES"]["ids"][0]
    with pytest.raises(AssertionError):
        _validate(path, raw, record, dict(BINDINGS, **{key: "user"}))
    unsupported = list(candidates("engine/new_budget.py", raw))
    assert unsupported and all(key not in BINDINGS for key, _ in unsupported)
    record = deepcopy(record)
    record["groups"]["MAX_BYTES"]["reason"] = ""
    with pytest.raises(AssertionError):
        _validate(path, raw, record, BINDINGS)


def test_parser_dto_copy_and_capacity_do_not_change_source_values(monkeypatch):
    calls = []
    monkeypatch.setattr(budget_cache, "MAX_ENTRIES", 1)

    @budget_cache.cached
    def parse(data):
        calls.append(data)
        return {"items": [{"value": 73}], "empty": None, "flag": False}

    result = parse(b"source-a")
    result["items"][0]["value"] = 999
    assert parse(b"source-a") == {"items": [{"value": 73}], "empty": None, "flag": False}
    assert calls == [b"source-a"]
    parse(b"source-b")
    parse(b"source-a")
    assert calls == [b"source-a", b"source-b", b"source-a"]
    parse.cache_clear()
    parse(b"source-a")
    assert len(calls) == 4


def test_nonfinite_parser_result_stays_uncached():
    calls = []

    @budget_cache.cached
    def parse(data):
        calls.append(data)
        return {"value": float("inf")}

    assert parse(b"a")["value"] == parse(b"a")["value"] == float("inf")
    assert calls == [b"a", b"a"]


def test_build_failure_signal_is_local_and_does_not_replace_data():
    original = {"value": 73, "basis": None}
    with build_state.capture() as seen:
        build_state.technical_failure("parser")
        build_state.technical_failure("parser")
        with build_state.capture() as inner:
            build_state.technical_failure("other")
        assert inner == ["other"] and seen == ["parser"]
    build_state.technical_failure("outside")
    assert seen == ["parser"] and original == {"value": 73, "basis": None}


def test_event_capacity_changes_only_the_notification_scope(monkeypatch):
    calls = []
    monkeypatch.setattr(cache_events, "_handler", calls.append)
    monkeypatch.setattr(cache_events, "_handler_pid", os.getpid())
    monkeypatch.setattr(cache_events, "_pending", contextvars.ContextVar("test_events", default=None))

    @cache_events.after_source_write(project_position=0, project_keyword=None)
    def write(project):
        return {"value": 73, "project": project}

    with cache_events._scope():
        for i in range(cache_events.MAX_EVENT_PROJECTS + 1):
            assert write(f"p{i}") == {"value": 73, "project": f"p{i}"}
        assert not calls
    assert calls == [None]
