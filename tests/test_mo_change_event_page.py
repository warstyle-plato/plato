from tests.test_mo_vri_full_page import served, full_page  # noqa: F401
from tests.test_mo_change_event import site, SOL, MYT


def test_replacing_the_project_does_not_apply_a_hypothetical_fee(served, monkeypatch):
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
            assert state["fee"] is None and not state["active"], state
            assert state["event"] == result["vri"]["event"]["status"]
            assert "не установлена" in state["note"]
            assert "стоимость смены ВРИ применены" not in state["status"]
        assert page.evaluate("""()=>{
          resetTerritoryData();
          return !('_mo_vri_event' in inputs)&&!territoryCleared.includes('_mo_vri_event');
        }""")
