"""Finite status carriers cannot admit a future business input."""
from copy import deepcopy
import hashlib
import json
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
    for group in record["groups"].values():
        assert group["reason"].strip()
        for site in group["sites"]:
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
    changed = raw.replace(b"return parking_provision(built or 0.0, None)",
                          b"return parking_provision(built or 0.21, None)")
    fresh = {key for key, _ in candidates(path, changed)} - dict(candidates(path, raw)).keys()
    assert fresh and not fresh & BINDINGS.keys()
    moved = {key for key, _ in candidates("engine/new_business_rules.py", raw)}
    assert moved and not moved & BINDINGS.keys()
    assert all(key not in BINDINGS for key in REVIEW["excluded_new_docstring_ids"])
