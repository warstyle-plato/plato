"""Native startup must not depend on the contents of the persistent data volume."""
import json
from pathlib import Path

import pytest

import main

ROOT = Path(__file__).resolve().parents[1]
core = main.core


def test_native_k1_matches_canonical_registry_and_docker(tmp_path):
    original = (ROOT / "data/normatives/registry.json").read_bytes()
    snapshot = (ROOT / "reference_data/moscow_vri_k1.json").read_bytes()
    assert json.loads(snapshot) == [r for r in json.loads(original) if "price_k1" in r]
    volume = tmp_path / "data/normatives/registry.json"
    volume.parent.mkdir(parents=True)
    volume.write_bytes(b'[{"id":"old"}]')
    folder = tmp_path / "reference_data"
    folder.mkdir()
    (folder / "moscow_vri_k1.json").write_bytes(snapshot)
    native = core._load_vri_prices(tmp_path)
    assert native[1] == 1.8964
    assert sorted(r["value"] for r in native[0]) == [1.9296, 1.9775]
    (folder / "normatives_registry.json").write_bytes(original)
    assert core._load_vri_prices(tmp_path) == native
    assert volume.read_bytes() == b'[{"id":"old"}]'


@pytest.mark.parametrize("case", ["missing", "invalid", "empty", "duplicate", "no_base"])
def test_unavailable_k1_does_not_authorise_payment(tmp_path, monkeypatch, case):
    folder = tmp_path / "reference_data"
    folder.mkdir()
    rows = json.loads((ROOT / "reference_data/moscow_vri_k1.json").read_bytes())
    if case != "missing":
        (folder / "moscow_vri_k1.json").write_text(json.dumps(rows))
        data = {"invalid": "{", "empty": "[]", "duplicate": json.dumps(rows * 2),
                "no_base": json.dumps([r for r in rows if "legacy_base" not in r])}
        (folder / "normatives_registry.json").write_text(data[case])
    prices, base = core._load_vri_prices(tmp_path)
    assert prices == [] and base is None
    monkeypatch.setattr(core, "MOSCOW_VRI_PRICE_INDEX", prices)
    monkeypatch.setattr(core, "_VRI_LEGACY_BASE", base)
    with pytest.raises(core.HTTPException) as err:
        core.vri_manual_payment([], .1161, rates_at="2026-10-29")
    assert err.value.status_code == 422
