"""Негативы меняют копии исходников в памяти. Эталон не переписывается."""
import json
import pytest
import main
from scripts import social_inputs as gate

core = main.core


def test_reviewed_contract():
    assert gate.check(core)["candidate"] > 0
    record = json.loads(gate.REPORT.read_text())
    assert set(record["override_sites"]) == set(core.MO_NORMS_DEFAULT)
    assert record["inputs"]["mo.school_places_step"][4] == "model"
    assert "__DEVELOPAID_PARKING_2118__" not in core.PAGE
    assert json.dumps(core.PARKING_2118_PARAMS, ensure_ascii=False) in core.PAGE


@pytest.mark.parametrize("path,before,after", [
    ("engine/mo_calc.py","    parking_temporary = _mo_ceil(","    parking_temporary = 19 + _mo_ceil("),
    ("engine/norms.py","nonresidential_np / 90.0","nonresidential_np / inputs.get('new_rate', 101)"),
    ("engine/vri_tep.py","mm_guest = math.ceil(mm_permanent / 10.0)","mm_guest = math.ceil(mm_permanent / 9)"),
    ("engine/page_js_inputs.py","*PARKING_2118.per_flat","*0.72"),
    ("engine/xlsx_book_v4_social.py","else _PARKING_2118_SQM_PER_PERSON","else 34"),
    ("engine/bot_telegram.py","mo = mo_calculate_via_core(","mo = social_override(15) or mo_calculate_via_core("),
    ("engine/nspd.py","    k1: float = 1.0","    k1: float = 0.9"),
    ("data/moscow_parking_k2.csv",'Можайский,,,"0,7"','Можайский,,,"0,9"'),
    ("engine/norms.py",'basis = "в расчётном сценарии" if reasons or estimate_note else "по норме"','basis = "по норме"'),
    ("engine/xlsx_book_v4_sheets.py",'"basis_note": str(_provision.get("basis_note") or "")','"basis_note": ""'),
    ("v4_dashboard.py",'text=str((parking or {}).get("basis_note") or "")','text=""'),
])
def test_new_source_cannot_hide(path, before, after):
    def read(name):
        raw = (gate.ROOT/name).read_text()
        if name == path:
            assert before in raw
            return raw.replace(before,after)
        return raw
    with pytest.raises(ValueError, match="Не зарегистрировано"):
        gate.check(core, read)


def test_new_runtime_norm_without_source(monkeypatch):
    monkeypatch.setitem(core.MO_NORMS_DEFAULT, "future_guest_rate", .77)
    with pytest.raises(ValueError, match="future_guest_rate"):
        gate.check(core)


def test_local_override_is_not_a_new_default():
    initial = dict(core.MO_NORMS_DEFAULT)
    result = core.mo_social_program(28000, {"parking_temporary_per_1000":37, "unknown":88})
    assert result["parking"]["temporary_spaces"] == 37
    assert "unknown" not in result["norms"] and initial == core.MO_NORMS_DEFAULT
