"""Кср: независимая транскрипция первичного скана, период и чтение движком."""
import csv
from datetime import date
import hashlib
from pathlib import Path

import pytest
from fastapi import HTTPException

import main
from normative_sources import district_edition

ROOT = Path(__file__).parents[1]
core = main.core


def test_114r_original_table_and_runtime_lookup():
    primary = ROOT / "docs/normative/mo_market_price_ktc_q3q4_2026.pdf"
    assert hashlib.sha256(primary.read_bytes()).hexdigest() == (
        "212255545343b0129b4902461bd9082870961210d925662f32fba4289af34f90")
    # 21.12.2026 прочитаны все четыре страницы изображения: среднее в п. 2
    # на с. 1, строки 1–28 на с. 3, 29–56 на с. 4. Не выгрузка из CSV движка.
    with (ROOT / "docs/normative/mo_114r/primary-table-20261221.tsv").open() as source:
        rows = list(csv.DictReader(source, delimiter="\t"))
    assert [int(r["row"]) for r in rows] == list(range(57))
    assert [int(r["page"]) for r in rows] == [1] + [3] * 28 + [4] * 28
    expected = {core._mo_table_key(r["municipality"]): int(r["price_rub_per_sqm"]) for r in rows}
    assert len(expected) == 57
    with (ROOT / "data/mo_market_price.csv").open() as source:
        actual = {core._mo_table_key(r["municipality"]): float(r["price_rub_per_sqm"])
                  for r in csv.DictReader(source)}
    assert actual == expected
    assert core._mo_market_price_table()["prices"] == expected
    for row in rows[1:]:
        value, period, document, basis = core._mo_market_price_for(row["municipality"], legal=True)
        assert value == int(row["price_rub_per_sqm"])
        assert period == "III, IV кварталы 2026 года"
        assert "28.04.2026 № 114-Р" in document
        assert basis == "округ"
    for unknown in ("", "Неизвестный округ", rows[0]["municipality"]):
        with pytest.raises(HTTPException) as exc:
            core._mo_market_price_for(unknown, legal=True)
        assert exc.value.status_code == 422
        value, _, _, basis = core._mo_market_price_for(unknown)
        assert (value, basis) == (198907, "среднее по области")


def test_114r_period_requires_the_registered_table():
    digest = hashlib.sha256((ROOT / "data/mo_market_price.csv").read_bytes()).hexdigest()
    for on in ("2026-07-01", "2026-12-31"):
        assert district_edition("mo.ksr", date.fromisoformat(on), digest) == "mo-114r-market-price"
    for on in ("2026-06-30", "2027-01-01"):
        assert district_edition("mo.ksr", date.fromisoformat(on), digest) is None
    assert district_edition("mo.ksr", date(2026, 12, 21), "changed-table") is None


def test_114r_acceptance_is_scoped():
    import json
    from normative_parameters import inventory
    from scripts.moscow_money_gate import mo_acceptance, MO_SCOPE

    acts = {r["id"]: r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    rows = inventory()
    row = next(r for r in rows if r["id"] == "mo.ksr")
    assert row["since"] == "2026-07-01"
    assert row["checked"] == "2026-12-23"
    doc = acts["mo-114r-market-price"]
    evidence = doc["verification"]["municipal_price_review"]
    assert doc["status"] == "verified"
    assert doc["district_table"]["through"] == "2026-12-31"
    assert evidence["primary_alternative"] == "https://mosreg.ru/download/document/1358189"
    assert evidence["rows_verified"] == 56
    assert evidence["runtime_rows_verified_including_region"] == 57
    assert set(x.split(" — ")[0] for x in mo_acceptance(acts, rows, date(2026, 12, 23))) == MO_SCOPE - {"mo.ksr", "mo.kd"}

@pytest.mark.parametrize("on,accepted", [
    ("2026-06-30", False), ("2026-07-01", True),
    ("2026-12-23", True), ("2026-12-31", True), ("2027-01-01", False),
])
def test_114r_gate_checks_the_period(on, accepted):
    import json
    from normative_parameters import inventory
    from scripts.moscow_money_gate import mo_acceptance, ksr_scope_review

    acts = {r["id"]: r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    rows = inventory()
    rule = next(r for r in rows if r["id"] == "mo.ksr")
    day = date.fromisoformat(on)
    assert ksr_scope_review(acts[rule["act"]], rule, day) is accepted
    assert (not any(x.startswith("mo.ksr — ") for x in mo_acceptance(acts, rows, day))) is accepted


@pytest.mark.parametrize("section,key,bad", [
    ("district_table", "sha256", "incorrect"),
    ("district_table", "through", "2027-12-31"),
    ("district_table", "id", "mo.kd"),
    ("review", "table_sha256", "incorrect"),
    ("review", "archive_sha256", "incorrect"),
    ("review", "through", "2027-12-31"),
    ("review", "since", "2026-06-30"),
    ("review", "primary_alternative", "https://example.com"),
    ("review", "rows_verified", 55),
])
def test_114r_gate_rejects_bad_metadata(section, key, bad):
    import json
    from normative_parameters import inventory
    from scripts.moscow_money_gate import mo_acceptance

    acts = {r["id"]: r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    rows = inventory()
    doc = acts["mo-114r-market-price"]
    target = doc["district_table"] if section == "district_table" else doc["verification"]["municipal_price_review"]
    target[key] = bad
    blockers = list(mo_acceptance(acts, rows, date(2026, 12, 23)))
    assert any(x.startswith("mo.ksr — ") for x in blockers)


def test_114r_gate_rejects_changed_actual_bytes_and_runtime(monkeypatch):
    import json
    from normative_parameters import inventory
    from scripts import moscow_money_gate as gate

    acts = {r["id"]: r for r in json.loads((ROOT / "data/normatives/registry.json").read_text())}
    rows = inventory()
    read_bytes = Path.read_bytes
    day = date(2026, 12, 23)
    def blockers():
        return {x.split(" — ")[0] for x in gate.mo_acceptance(acts, rows, day)}
    assert "mo.ksr" not in blockers()
    for path in ("mo_market_price.csv", "mo_market_price_ktc_q3q4_2026.pdf"):
        with monkeypatch.context() as m:
            m.setattr(Path, "read_bytes", lambda self: read_bytes(self) + b"x" if self.name == path else read_bytes(self))
            assert "mo.ksr" in blockers()
    with monkeypatch.context() as m:
        m.setattr(gate, "district_edition", lambda *_args: None)
        assert "mo.ksr" in blockers()


def test_scoped_price_guard_uses_current_exact_inventory_carrier():
    import json
    from scripts.normative_coverage import candidates

    path = "engine/mo_calc.py"
    actual = dict(candidates(path, (ROOT / path).read_bytes()))
    bindings = json.loads((ROOT / "reference_data/normative_sites.json").read_text())
    old = "engine/mo_calc.py:8d115d85ae1bd0526743:1"
    new = "engine/mo_calc.py:9722bbd5aaf2479edc7c:1"
    assert old not in actual and old not in bindings
    assert "_MO_MARKET_PRICE_REGION_KEY" in (ROOT / path).read_text().splitlines()[actual[new]-1]
    assert bindings[new] == "mo.ksr"
