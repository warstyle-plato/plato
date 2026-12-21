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
        with pytest.raises(HTTPException):
            core._mo_market_price_for(unknown, legal=True)
        assert core._mo_market_price_for(unknown)[0] == 198907


def test_114r_period_requires_the_registered_table():
    digest = hashlib.sha256((ROOT / "data/mo_market_price.csv").read_bytes()).hexdigest()
    for on in ("2026-07-01", "2026-12-31"):
        assert district_edition("mo.ksr", date.fromisoformat(on), digest) == "mo-114r-market-price"
    for on in ("2026-06-30", "2027-01-01"):
        assert district_edition("mo.ksr", date.fromisoformat(on), digest) is None
    assert district_edition("mo.ksr", date(2026, 12, 21), "changed-table") is None
