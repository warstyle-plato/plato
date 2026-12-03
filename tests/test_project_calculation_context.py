"""A new snapshot owns the calculation ticket and cannot inherit old geometry."""
import copy
import json

import pytest
from tests import browser, page_blocks
from tests.test_site_sunlight_window import native, SETUP, RING  # noqa:F401
import main as wrapper


def snapshot():
    inputs=copy.deepcopy(wrapper.core.DEFAULT_INPUTS)
    ring=[[x+20000,y+20000] for x,y in RING]
    inputs.update(site_area_ha=8,_cadastral_query='77:00:0000000:2',
        _land_lookup={'query':'77:00:0000000:2','found_count':1,'results':[
            {'found':True,'kind':'land','cadastral_number':'77:00:0000000:2','contour_merc':[ring]}]},
        _manual_tep_import={'source':{'filename':'current.xlsx','label':'Текущий файл'}},
        _field_origin={'tep.apartments.gns':{'source':'manual','text':'current.xlsx, лист ТЭП'}})
    return {'inputs':inputs,'tep':copy.deepcopy(wrapper.core.TEP_DEFAULT),'phasing':None,'scenario':'base'}


def test_invalidation_changes_only_derived_state_and_request_generation():
    out,_=page_blocks.run("""
let calcRun=10,lastResult={old:true},phaseBundle={old:true},sensitivityReport={old:true};
const inputs={manual:42,_field_origin:{area:{source:'manual'}}},tep={apartments:{gns:42}};
const before=JSON.stringify({inputs,tep});let cleared=0;
function blankResultSurfaces(){cleared++}
""", """
invalidateProjectCalculation();
console.log(JSON.stringify({same:before===JSON.stringify({inputs,tep}),calcRun,lastResult,phaseBundle,sensitivityReport,cleared}));
""")
    assert json.loads(out)=={'same':True,'calcRun':11,'lastResult':None,'phaseBundle':None,
                            'sensitivityReport':None,'cleared':1}


@pytest.mark.parametrize('failure',['network','malformed'])
def test_failed_new_calculation_cannot_show_or_send_previous_layout(native,failure):
    engine,base=native;page=engine.new_page();sent=[]
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    assert page.locator('#siteMassingScheme svg').count()>0
    def fail(route):
        if failure=='network':route.abort('failed')
        else:route.fulfill(status=200,content_type='application/json',body='invalid JSON')
    page.route('**/calculate*',fail)
    page.route('**/site-massing/sunlight/build',lambda route:(sent.append(route.request.post_data_json),route.fulfill(json={})))
    data=snapshot()
    page.evaluate("data=>{applyProjectSnapshot(data);rememberOpenedProject({id:'new',name:'Новый проект'});window.failedNewCalculation=calculate().catch(e=>String(e));}",data)
    page.wait_for_function('calcIdle()')
    state=page.evaluate("()=>({result:lastResult,bundle:phaseBundle,cads:inputs._land_lookup.results.map(x=>x.cadastral_number),source:inputs._manual_tep_import,origins:inputs._field_origin})")
    assert state['result'] is None and state['bundle'] is None
    assert state['cads']==['77:00:0000000:2']
    assert state['source']==data['inputs']['_manual_tep_import']
    assert state['origins']['tep.apartments.gns']==data['inputs']['_field_origin']['tep.apartments.gns']
    assert page.locator('#siteMassingScheme svg').count()==0
    assert 'когда проект будет посчитан' in page.locator('#siteMassingBody').inner_text()
    assert page.evaluate("()=>Array.from(document.querySelectorAll('#report .kpis,#finance .kpis')).every(x=>!x.textContent.trim())")
    page.evaluate('siteSunlightOpen()')
    assert sent==[] and page.evaluate('siteSunlightContext().payload.rings_merc')==[]
    assert 'нужен контур' in page.locator('#siteSunlightStatus').inner_text()
    page.close()


def test_old_inflight_result_cannot_refill_a_replaced_snapshot(native):
    engine,base=native;page=engine.new_page()
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.evaluate("""()=>{
      window.previousCalculationResult=cloneValue(lastResult);
      const original=window.fetch;
      window.fetch=function(url,options){
        if(['/calculate','/calculate-phased'].includes(String(url)))return new Promise(resolve=>window.oldCalculationTransport={resolve,url});
        return original.apply(this,arguments);
      };
      window.oldCalculationPromise=calculate();
    }""")
    page.wait_for_function('!!window.oldCalculationTransport')
    generation=page.evaluate('calcRun')
    data=snapshot();page.evaluate("data=>{applyProjectSnapshot(data);rememberOpenedProject({id:'new',name:'Новый проект'})}",data)
    assert page.evaluate('calcRun')>generation
    before=page.evaluate('JSON.stringify({inputs,tep,phasing})')
    page.evaluate("""async()=>{
      const data=oldCalculationTransport.url==='/calculate-phased'
        ?{consolidated:previousCalculationResult,phases:[]}:previousCalculationResult;
      oldCalculationTransport.resolve(new Response(JSON.stringify(data),{status:200,headers:{'Content-Type':'application/json'}}));
      await oldCalculationPromise;
    }""")
    assert page.evaluate('lastResult') is None and page.evaluate('phaseBundle') is None
    assert page.evaluate('JSON.stringify({inputs,tep,phasing})')==before
    assert page.locator('#siteMassingScheme svg').count()==0
    assert page.evaluate('siteSunlightContext().payload.rings_merc')==[]
    page.close()


@pytest.mark.parametrize('failure',['network','malformed'])
def test_current_calculation_failure_after_input_change_clears_its_old_geometry(native,failure):
    engine,base=native;page=engine.new_page()
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    def fail(route):
        if failure=='network':route.abort('failed')
        else:route.fulfill(status=200,content_type='application/json',body='invalid JSON')
    page.route('**/calculate*',fail)
    data=snapshot()
    page.evaluate("data=>{inputs._land_lookup=cloneValue(data.inputs._land_lookup);inputs._cadastral_query=data.inputs._cadastral_query;window.currentFailedCalculation=calculate().catch(e=>String(e));}",data)
    page.wait_for_function('calcIdle()')
    assert page.evaluate('lastResult') is None and page.evaluate('phaseBundle') is None
    assert page.evaluate('inputs._land_lookup')==data['inputs']['_land_lookup']
    assert page.locator('#siteMassingScheme svg').count()==0
    assert page.evaluate('siteSunlightContext().payload.rings_merc')==[]
    page.close()


def test_late_old_calculation_rejection_cannot_clear_a_new_valid_result(native):
    engine,base=native;page=engine.new_page()
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.evaluate("""()=>{
      const original=window.fetch;
      window.fetch=function(url,options){
        if(['/calculate','/calculate-phased'].includes(String(url)))return new Promise((resolve,reject)=>window.oldFailure={reject});
        return original.apply(this,arguments);
      };
      window.oldFailedPromise=calculate().catch(e=>String(e));
      window.restoreCalculationTransport=()=>{window.fetch=original};
    }""")
    page.wait_for_function('!!window.oldFailure')
    page.evaluate('()=>{restoreCalculationTransport();inputs.site_area_ha=9;return calculate()}')
    browser.wait_for_result(page)
    page.evaluate('window.newValidCalculationResult=lastResult')
    page.evaluate('async()=>{oldFailure.reject(new Error("old network failure"));await oldFailedPromise}')
    assert page.evaluate('lastResult===newValidCalculationResult')
    assert page.evaluate('lastResult!==null&&calcIdle()')
    page.close()
