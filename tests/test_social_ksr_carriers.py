"""Изменение совместного с Кср пути требует повторной сверки соцнорм."""
import main
import pytest
from scripts import social_inputs as gate


@pytest.mark.parametrize("path,marker", [
    ("engine/mo_calc.py", "round(expected, 2)"),
    ("engine/vri_tep.py", "mm_guest = math.ceil(mm_permanent / 10.0)"),
    ("engine/page_js_tep.py", "application_date:stored.vri?.table_versions?.scenario_date?null:(stored.vri?.table_versions?.as_of||null)"),
    ("engine/page_js_mo_glavapu.py", "application_date:applicationDate"),
])
def test_undeclared_factor_on_shared_path(path, marker):
    def read(name):
        source = (gate.ROOT / name).read_text()
        if name == path:
            assert marker in source
            return source.replace(marker, marker + " * 1.17")
        return source

    with pytest.raises(ValueError, match="Не зарегистрировано"):
        gate.check(main.core, read)


@pytest.mark.parametrize("day,price", [("2026-12-31", 223135), ("2027-01-01", 232573)])
def test_scenario_day_does_not_establish_social_applicability(monkeypatch, day, price):
    from datetime import date
    import normative_parameters as audit

    monkeypatch.setattr(main.core, "_mo_today", lambda: date.fromisoformat(day))
    rows = {r["id"]: r for r in audit.regional(main.core, {}, None)}
    assert rows["mo_price"]["actual"] == price
    for key in ("mo_price", "mo48_sol", "mo48_myt"):
        assert f"Сценарий на {day}" in rows[key]["detail"]
        assert rows[key]["status"] == audit.UNKNOWN and not rows[key]["confirmed"]
    for key in ("mo.club", "mo.mfc", "mo_ksu"):
        assert rows[key]["expected"] is None
        assert rows[key]["status"] == audit.UNKNOWN and not rows[key]["confirmed"]
