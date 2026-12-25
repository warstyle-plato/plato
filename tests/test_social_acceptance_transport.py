"""Только перенос карточки; тестовый probe не является правовой приёмкой."""
from copy import deepcopy
import json

import main
import pytest
from scripts import social_inputs as gate

KEY = "MO_FALLBACK_DENOMINATOR"
REVIEW_PATH = "docs/normative/social-review.json"


def _probe():
    data = gate.build(main.core)
    row = data["inputs"][KEY]
    review = json.loads((gate.ROOT / REVIEW_PATH).read_text())
    # False сохраняется явно. Никаких проверенных правовых фактов этим
    # транспортным примером не утверждается и в файл он не записывается.
    return {"value": row[0], "since": row[5], "source_id": row[3],
            "consumer": review["groups"][row[3]]["consumer"],
            "current": False, "applicability": False, "engine_match": False}


def _read_with(records):
    def read(path):
        raw = (gate.ROOT / path).read_text()
        if path == REVIEW_PATH:
            card = json.loads(raw)
            card["acceptance"] = records
            return json.dumps(card)
        return raw
    return read


def test_build_preserves_the_explicit_bound_card_without_accepting_it():
    proof = _probe()
    data = gate.build(main.core, _read_with({KEY: proof}))
    assert data["acceptance"] == {KEY: proof}
    assert not any(data["acceptance"][KEY][k] for k in ("current", "applicability", "engine_match"))
    with pytest.raises(ValueError, match="341"):
        gate.accept(data)


@pytest.mark.parametrize("mistake", ["source", "value", "date", "consumer", "type", "flag", "extra",
                                     "nonprimary", "unknown", "nonfinite", "boolean_value"])
def test_contradictory_acceptance_records_fail_closed(mistake):
    proof = deepcopy(_probe())
    key = KEY
    if mistake == "source":
        proof["source_id"] = "another-source"
    elif mistake == "value":
        proof["value"] += 1
    elif mistake == "date":
        proof["since"] = "2026-09-03"
    elif mistake == "consumer":
        proof["consumer"] = "engine/other.py:calculation"
    elif mistake == "type":
        proof = []
    elif mistake == "flag":
        proof["current"] = "true"
    elif mistake == "extra":
        proof["override"] = True
    elif mistake == "nonprimary":
        key = "mo.club_sqm_per_1000"
    elif mistake == "unknown":
        key = "future.input"
    elif mistake == "boolean_value":
        proof["value"] = True
    else:
        proof["value"] = float("nan")
    with pytest.raises(ValueError, match="приёмк"):
        gate.build(main.core, _read_with({key: proof}))


@pytest.mark.parametrize("records", [None, [], True])
def test_acceptance_section_requires_a_mapping(records):
    with pytest.raises(ValueError, match="приёмк"):
        gate.build(main.core, _read_with(records))


def test_current_source_cards_remain_unaccepted_and_unchanged():
    review = json.loads((gate.ROOT / REVIEW_PATH).read_text())
    assert not review.get("acceptance")
    data = gate.check(main.core)
    assert data["primary"] == 43
    with pytest.raises(ValueError, match="341"):
        gate.accept(gate.build(main.core))
