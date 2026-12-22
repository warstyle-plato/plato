from tests.test_mo_vri_full_page import served, full_page, core
from tests.test_vri_price_release import ANALYSIS,CAD

def test_physical_page(served,monkeypatch):
    monkeypatch.setattr(core, "_core_api_url", lambda *a: "")
    monkeypatch.setattr(core, "_GLAVAPU_TEP_CACHE", {})
    monkeypatch.setattr(core, "_land_lookup_by_numbers", lambda *a: [])
    monkeypatch.setattr(core, "_nspd_search_features", lambda *a,**kw: [])
    monkeypatch.setattr(core, "land_restrictions", lambda *a: {"area_ha": .5808, "restrict_ha": 0})
    monkeypatch.setattr(core, "_cadastral_analysis_for", lambda *a: ANALYSIS)
    with full_page(served, 1440) as (p, _, _):
        p.route("**/land/**", lambda route: route.fulfill(json={"results": [], "found_count": 0, "warnings": []}))
        p.evaluate("""()=>{inputs.vri_region='msk'; inputs.land_right='ownership'; inputs.land_rent_mode='none';
          inputs.vri_transfer_offset_mln=0; inputs._cadastral_query='77:07:0008006:3';}""")
        for day, fee in [('2026-10-28',851.315),('2026-10-29',872.448),('2026-10-29',872.448)]:
            status=p.evaluate("""async ([analysis,day])=>{
              const date=document.getElementById('vriApplicationDate');
              date.value=day;
              date.dispatchEvent(new Event('input'));
              if(glavapuImport)throw new Error('Сохранился прежний результат');
              const status=document.getElementById('cadastralStatus');
              await obtainServerTep(analysis,status,++tepRunSequence);
              const note=status.textContent;
              await applyGlavapu();
              await settledCalculate();
              return [note,inputs.land_rights_cost_mln,projectRegion().region,inputs._field_origin?.['inputs.land_rights_cost_mln']?.source, inputs._glavapu_import?.source?.application_date];
            }""", [dict(ANALYSIS,recognized=[CAD]),day])
            assert day in status[0] and status[1:]==[fee,'msk','developaid',day]

        rejected = p.evaluate("""async ()=>{
            const base=inputs._glavapu_import.normalized;
            base.price_k1=1.8964;
            base.change_vri_mln*=1.8964/1.9775;
            await recalcFromTep();
            return [document.getElementById('tepDerivedNote').textContent,inputs.land_rights_cost_mln];
        }""")
        assert "k1 в базе" in rejected[0] and "ГлавАПУ" not in rejected[0]
        assert rejected[1] == 872.448
