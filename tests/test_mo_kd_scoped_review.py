"""Только коэффициент доходности. Таблица не определяет право на применение платы."""
import csv
from copy import deepcopy
from datetime import date
import json
from pathlib import Path

import pytest

import main
from normative_parameters import inventory
from scripts.moscow_money_gate import kd_scope_review, mo_acceptance, MO_SCOPE

ROOT = Path(__file__).parents[1]
core = main.core


def evidence():
    acts = {r["id"]: r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    rows = inventory()
    rule = next(r for r in rows if r["id"] == "mo.kd")
    return acts, rows, rule


def test_kd_scoped_proof_and_aliases():
    acts, rows, rule = evidence()
    doc = acts[rule["act"]]
    assert doc["status"] == "not_confirmed"
    assert acts["mo-1310-vri-ksu"]["status"] == "not_confirmed"
    import normatives_registry
    shown = normatives_registry._verification_html(doc)
    assert "23.12.2026 подтверждена только таблица 3 (Кд)" in shown
    assert "право или размер платы по участку не подтверждены" in shown
    with (ROOT / "data/mo_vri_kd.csv").open() as source:
        values = {core._mo_table_key(r["municipality"]): float(r["kd"]) for r in csv.DictReader(source)}
    assert len(values) == 56
    assert set(values.values()) == {0.01, 0.05, 0.1}
    with (ROOT / "docs/normative/mo_114r/primary-table-20261221.tsv").open() as source:
        names = [r["municipality"] for r in csv.DictReader(source, delimiter="\t")][1:]
    assert len(names) == len({core._mo_table_key(n) for n in names}) == 56
    assert {core._mo_table_key(n) for n in names} == set(values)
    for name in names:
        assert core._mo_vri_kd_for(name)[0] == values[core._mo_table_key(name)]
    for name in ("", "Неизвестный округ", "Пущино"):
        assert core._mo_vri_kd_for(name)[0] is None
    for at in ("2025-12-19", "2026-03-26", "2026-03-27", "2026-10-15", "2026-10-16", "2026-12-23"):
        assert kd_scope_review(doc, rule, date.fromisoformat(at))
    for at in ("2025-12-18", "2026-12-24", "2027-01-01"):
        assert not kd_scope_review(doc, rule, date.fromisoformat(at))
    blockers = {x.split(" — ")[0] for x in mo_acceptance(acts, rows, date(2026, 12, 23))}
    assert blockers == MO_SCOPE - {"mo.kd", "mo.ksr"}


@pytest.mark.parametrize("field,bad", [
    ("table_sha256", "incorrect"),
    ("archive_sha256", "incorrect"),
    ("rows_verified", 55),
    ("official_aliases_verified", 55),
    ("primary", "https://example.com"),
    ("through", "2027-01-01"),
    ("status", "not_confirmed"),
    ("amendments", []),
    ("id", "mo.48"),
])
def test_kd_scoped_acceptance_rejects_bad_evidence(field, bad):
    acts, rows, rule = evidence()
    original = acts[rule["act"]]
    doc = deepcopy(original)
    doc["verification"]["kd_table_review"][field] = bad
    acts[rule["act"]] = doc
    assert not kd_scope_review(doc, rule, date(2026, 12, 23))
    assert {"mo.kd", "mo.48", "mo.ksu", "mo.ksu.conditions", "mo.same", "mo.upks"} <= {
        x.split(" — ")[0] for x in mo_acceptance(acts, rows, date(2026, 12, 23))}
