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
        assert p.locator('#vriApplicationDate').count() == 1
        p.evaluate("()=>openTab('inputs')")
        assert not p.locator('#vriApplicationDate').is_visible()
        p.evaluate("()=>openTab('vri')")
        assert not p.locator('#vriApplicationDate').is_visible()
        p.locator('#vriApplicationDateDetails summary').click()
        assert p.locator('#vriApplicationDate').is_visible()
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

        restored = p.evaluate("""()=>{
            const snapshot=structuredClone(projectStorePayload().payload);
            const date=document.getElementById('vriApplicationDate');
            date.value='';date.dispatchEvent(new Event('input'));
            applyProjectSnapshot(snapshot);
            openTab('vri');
            return [inputs._vri_application_date,date.value,inputs.land_rights_cost_mln];
        }""")
        assert restored == ['2026-10-29','2026-10-29',872.448]
        assert p.locator('#vriApplicationDate').is_visible()

        rejected = p.evaluate("""async ()=>{
            const base=inputs._glavapu_import.normalized;
            base.price_k1=1.8964;
            base.change_vri_mln*=1.8964/1.9775;
            await recalcFromTep();
            return [document.getElementById('tepDerivedNote').textContent,inputs.land_rights_cost_mln];
        }""")
        assert "k1 в базе" in rejected[0] and "ГлавАПУ" not in rejected[0]
        assert rejected[1] == 872.448


def test_region_change_discards_pending_moscow_response(served):
    # The region change goes through the actual input handler, rather than a
    # stand-in that merely increments the request counter.
    with full_page(served, 1440) as (p, _, _):
        result = p.evaluate("""async analysis=>{
          inputs.vri_region='msk'; renderInputs(); openTab('vri');
          const date=document.getElementById('vriApplicationDate');
          date.value='2026-10-28';date.dispatchEvent(new Event('input'));
          const originalFetch=window.fetch;
          let release;
          window.fetch=(url,options)=>String(url)==='/cadastral/tep-server'
            ? new Promise(resolve=>{release=resolve})
            : originalFetch(url,options);
          try {
            const job=obtainServerTep(analysis,document.getElementById('cadastralStatus'),++tepRunSequence);
            if(!release)throw new Error('request not started');
            const region=document.getElementById('f_vri_region');
            region.value='mo';region.dispatchEvent(new Event('change'));
            await settledCalculate();
            const before=JSON.stringify({analysis:inputs._cadastral_analysis,fee:inputs.land_rights_cost_mln,
              preview:glavapuImport, status:document.getElementById('cadastralStatus').innerHTML});
            release(new Response(JSON.stringify({source:{application_date:'2026-10-28'}}),{status:200}));
            await job;
            return [projectRegion().region,before===JSON.stringify({analysis:inputs._cadastral_analysis,
              fee:inputs.land_rights_cost_mln,preview:glavapuImport,status:document.getElementById('cadastralStatus').innerHTML}),
              glavapuImport===null, document.getElementById('glavapuPreview').style.display];
          } finally {window.fetch=originalFetch}
        }""", dict(ANALYSIS,recognized=[CAD]))
        assert result == ['mo', True, True, 'none']
