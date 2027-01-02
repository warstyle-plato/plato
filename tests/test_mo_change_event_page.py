import pytest
from tests.test_mo_vri_full_page import served, full_page  # noqa: F401
from tests.test_mo_change_event import site, SOL, MYT


@pytest.mark.usefixtures("mo_december_2026")
def test_replacing_project_applies_only_relevant_conditional_fee(served, monkeypatch):
    with full_page(served, 1440) as (page, _, _):
        for number in (SOL, MYT):
            result = site(monkeypatch, number)
            state = page.evaluate("""async result=>{
              moResult=result;
              await applyMo();
              await settledCalculate();
              return {fee:inputs.land_rights_cost_mln, active:vriPaymentActive(),
                      event:inputs._mo_vri_event?.status, note:vriRequiredNote(),
                      status:document.getElementById('moStatus').textContent};
            }""", result)
            assert state["fee"] == result["inputs"]["land_rights_cost_mln"], state
            assert state["active"] == (number == MYT), state
            assert state["event"] == result["vri"]["event"]["status"]
            assert "не установлено" in state["note"] if number == MYT else "не установлена" in state["note"]
            assert "стоимость смены ВРИ применены" not in state["status"]
        assert page.evaluate("""()=>{
          resetTerritoryData();
          return !('_mo_vri_event' in inputs)&&!territoryCleared.includes('_mo_vri_event');
        }""")
