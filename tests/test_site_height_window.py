"""Real PAGE comparison, explicit apply, narrow/mobile layout and stale context."""
import json

import pytest
from tests.test_site_sunlight_window import native, SETUP, freeze  # noqa:F401
from tests import browser


def result():
    return {'summary': 'Та же площадь, разные этажность и число корпусов.', 'permission': 'not_assessed',
            'legal_context': {'unknowns': ['Нет подтверждённых параметров по документам.'],
                              'risks': ['<img src=x onerror="window.heightXss=true">'],
                              'assumptions': ['25 этажей — допущение, а не разрешённая высота.']},
            'cases': [
                {'id': 'height-4', 'requested_storeys': 4, 'drawn_home_storeys': [6], 'homes_count': 33,
                 'footprint_sqm': 57000, 'free_ground_sqm': 52000, 'geometry_status': 'needs_revision',
                 'reason': 'Нужна проверка разрывов.', 'target_met': False, 'target_note': 'Цель не достигнута.', 'can_apply': False},
                {'id': 'height-12', 'requested_storeys': 12, 'drawn_home_storeys': [12], 'homes_count': 18,
                 'footprint_sqm': 28000, 'free_ground_sqm': 81000, 'geometry_status': 'passed_heuristics',
                 'target_met': True, 'can_apply': True}], 'manual_footprint_sqm': 0}


@pytest.mark.parametrize('width', [390, 1440])
def test_native_compare_is_readonly_until_explicit_preview_and_apply(native, width):
    from playwright.sync_api import expect
    engine, base = native; page = engine.new_page(viewport={'width': width, 'height': 900})
    requests, errors = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    def build(route):
        requests.append(route.request.post_data_json)
        route.fulfill(json={'status': 'ready', 'result': result()})
    page.route('**/site-massing/heights/build', build)
    page.goto(base, wait_until='domcontentloaded'); browser.wait_for_result(page); page.evaluate(SETUP)
    before = freeze(page)
    page.locator('#siteHeightOpen').click()
    expect(page.locator('#siteHeightDialog')).to_be_visible()
    expect(page.locator('#siteHeightTable')).to_be_visible()
    expect(page.locator('#siteHeightTable tr[data-height="4"]')).to_contain_text('Цель не достигнута')
    expect(page.locator('#siteHeightTable tr[data-height="4"] button')).to_be_disabled()
    assert before == freeze(page) and len(requests) == 1
    assert requests[0]['inputs'] == json.loads(before)['inputs']
    assert requests[0]['tep'] == json.loads(before)['tep']
    assert requests[0]['phasing'] == json.loads(before)['phasing']
    assert 'legal_context' not in requests[0]
    assert page.locator('#siteHeightResult img').count() == 0
    assert not page.evaluate('window.heightXss===true')
    expect(page.locator('#siteHeightPermission')).to_contain_text('Разрешённая высота не установлена')
    page.locator('#siteHeightTable tr[data-height="12"] button').click()
    expect(page.locator('#siteHeightPreview')).to_contain_text('автоматически → 12')
    assert before == freeze(page)
    box = page.locator('#siteHeightDialog').bounding_box(); assert box['x'] >= 0 and box['x'] + box['width'] <= width + 1
    page.locator('#siteHeightApply').click()
    expect(page.locator('#siteHeightDialog')).not_to_be_visible()
    assert page.evaluate('inputs.residential_storeys_typical') == 12
    assert page.evaluate("isFieldManual('inputs.residential_storeys_typical')")
    browser.wait_for_result(page)
    assert errors == []


@pytest.mark.parametrize('path',['build','poll'])
def test_plaintext_server_failure_names_http_status_and_keeps_model(native,path):
    from playwright.sync_api import expect
    engine,base=native;page=engine.new_page()
    def failed(route):route.fulfill(status=500,content_type='text/plain',body='Internal Server Error')
    page.route('**/site-massing/heights/build',failed if path=='build' else
               lambda route:route.fulfill(json={'status':'pending','key':'a'*40}))
    page.route('**/site-massing/heights/'+'a'*40,failed)
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    before=freeze(page);page.locator('#siteHeightOpen').click()
    if path=='poll':
        page.wait_for_function("siteHeightState.key==='a'.repeat(40)")
        page.evaluate('()=>{clearTimeout(siteHeightState.timer);siteHeightState.timer=null;return siteHeightPoll(siteHeightState.generation,1)}')
    expect(page.locator('#siteHeightStatus')).to_contain_text('HTTP 500')
    text=page.locator('#siteHeightStatus').inner_text()
    assert 'Сервис сравнения этажности' in text and 'Unexpected token' not in text and 'Internal Server' not in text
    assert freeze(page)==before and page.evaluate('siteHeightState.data') is None
    expect(page.locator('#siteHeightRetry')).to_be_enabled()
    page.close()


@pytest.mark.parametrize('change', ['input', 'project', 'close', 'forget'])
def test_old_response_and_preview_cannot_apply_after_context_change(native, change):
    from playwright.sync_api import expect
    engine, base = native; page = engine.new_page(viewport={'width': 1000, 'height': 850})
    page.route('**/site-massing/heights/build', lambda route: route.fulfill(json={'status': 'ready', 'result': result()}))
    page.goto(base, wait_until='domcontentloaded'); browser.wait_for_result(page);page.evaluate(SETUP)
    page.locator('#siteHeightOpen').click(); expect(page.locator('#siteHeightTable')).to_be_visible()
    page.locator('#siteHeightTable tr[data-height="12"] button').click()
    generation = page.evaluate('siteHeightState.generation')
    baseline = page.evaluate('inputs.residential_storeys_typical')
    if change == 'input':page.evaluate('inputs.site_coverage_max_pct=17')
    elif change == 'project':page.evaluate("openedProject={id:'other',name:'Other project'}")
    elif change == 'close':page.locator('#siteHeightClose').click()
    else:page.evaluate('siteHeightForget()')
    page.evaluate('(g)=>{siteHeightApply();siteHeightReceive({status:"ready",result:{cases:[]}},g,0)}', generation)
    assert page.evaluate('inputs.residential_storeys_typical') == baseline
    assert page.evaluate('siteHeightState.data') is None or change == 'close'
    if change in ('input', 'project'):
        expect(page.locator('#siteHeightStatus')).to_contain_text('изменились')
        assert page.locator('#siteHeightApply').count() == 0
    else:expect(page.locator('#siteHeightDialog')).not_to_be_visible()


@pytest.mark.parametrize('replacement', ['reset', 'snapshot'])
def test_real_project_replacement_closes_height_and_discards_old_job_and_choice(native, replacement):
    from playwright.sync_api import expect
    engine, base = native; page = engine.new_page(viewport={'width': 1000, 'height': 850})
    page.route('**/site-massing/heights/build', lambda route: route.fulfill(json={'status': 'ready', 'result': result()}))
    page.goto(base, wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.locator('#siteHeightOpen').click();expect(page.locator('#siteHeightTable')).to_be_visible()
    page.locator('#siteHeightTable tr[data-height="12"] button').click()
    old = page.evaluate('''()=>{
      window.heightOldController=siteHeightState.controller;
      siteHeightState.timer=setTimeout(()=>window.unwantedHeightTimer=true,20000);
      return {generation:siteHeightState.generation};
    }''')
    # This is the real lazy dialog which the strict Node stand models exactly.
    assert page.evaluate("document.getElementById('siteHeightDialog') instanceof HTMLDialogElement")
    if replacement == 'reset':
        page.evaluate('''()=>{const original=refreshCurrentKeyRate;
          refreshCurrentKeyRate=(...args)=>(window.heightResetRateRefresh=original(...args));resetAll();}''')
    else:
        page.evaluate('''()=>{applyProjectSnapshot({inputs:{building_footprint_sqm:7777,residential_storeys_typical:17,
          _field_origin:{'inputs.building_footprint_sqm':{source:'manual',text:'saved by user'}}},
          tep:JSON.parse(JSON.stringify(tep)),phasing:JSON.parse(JSON.stringify(phasing))});}''')
    expect(page.locator('#siteHeightDialog')).not_to_be_visible()
    state = page.evaluate('({...siteHeightState})')
    assert state['generation'] > old['generation']
    assert all(state[k] is None for k in ('controller', 'timer', 'data', 'choice', 'opener'))
    assert state['signature'] == '' and state['key'] == ''
    assert page.evaluate('heightOldController.signal.aborted')
    if replacement == 'reset':
        page.evaluate('async()=>{await window.heightResetRateRefresh}')
        page.wait_for_function('calcIdle()')
    before = page.evaluate('JSON.stringify({inputs,tep,phasing})')
    page.evaluate('(g)=>{siteHeightReceive({status:"ready",result:{cases:[]}},g,0);siteHeightApply();}', old['generation'])
    assert before == page.evaluate('JSON.stringify({inputs,tep,phasing})')
    assert page.evaluate('siteHeightState.data') is None
    if replacement == 'snapshot':
        assert page.evaluate('inputs.building_footprint_sqm') == 7777
        assert page.evaluate('inputs.residential_storeys_typical') == 17
        assert page.evaluate("isFieldManual('inputs.building_footprint_sqm')")


def test_real_massing_input_owners_and_normal_tep_subscription_preserve_manual_program(native):
    from playwright.sync_api import expect
    engine, base = native;page = engine.new_page(viewport={'width': 1440, 'height': 1000})
    requests = []
    page.on('request', lambda req: requests.append(req.post_data_json)
            if req.method == 'POST' and req.url.rsplit('/', 1)[-1] in ('calculate', 'calculate-phased') else None)
    page.goto(base, wait_until='domcontentloaded');browser.wait_for_result(page)
    page.evaluate('''()=>{
      openTab('tep');inputs.site_area_ha=8;inputs.building_footprint_sqm=5000;
      inputs.residential_storeys_typical=17;inputs.underground_manual_spaces=47;inputs.underground_manual_gns_sqm=4321;
      markFieldManual('inputs.building_footprint_sqm');markFieldManual('inputs.underground_manual_spaces');
      markFieldManual('inputs.underground_manual_gns_sqm');
      inputs.offices_enabled=true;inputs.offices_gba_sqm=10000;inputs.offices_saleable_sqm=6500;
      syncTep(false);renderInputs();renderTep();calculate();
    }''')
    browser.wait_for_result(page)
    program = page.evaluate('JSON.stringify(tep)')
    origins = page.evaluate("JSON.stringify([inputs._field_origin['inputs.underground_manual_spaces'],inputs._field_origin['inputs.underground_manual_gns_sqm']])")
    page.locator('#siteMassingBox').evaluate('box=>box.open=true')
    for field, value in [('building_footprint_sqm', 6500), ('residential_storeys_typical', 19)]:
        control=page.locator('#massing_'+field);expect(control).to_be_visible()
        control.fill(str(value));control.dispatch_event('change');browser.wait_for_result(page)
        assert page.evaluate('(key)=>inputs[key]', field) == value
        assert page.evaluate('(key)=>isFieldManual("inputs."+key)', field)
        assert requests[-1]['inputs'][field] == value
        assert page.evaluate('JSON.stringify(tep)') == program
    assert page.evaluate('siteMassingResult().footprint_sqm') == 6500
    assert page.evaluate('siteMassingResult().typical_storeys') == 19
    assert page.evaluate('inputs.underground_manual_spaces') == 47
    assert page.evaluate('inputs.underground_manual_gns_sqm') == 4321
    assert page.evaluate("JSON.stringify([inputs._field_origin['inputs.underground_manual_spaces'],inputs._field_origin['inputs.underground_manual_gns_sqm']])") == origins
    # The ordinary program-field subscription still writes the native TEP row.
    page.evaluate("openTab('inputs')")
    control=page.locator('#f_offices_gba_sqm')
    control.evaluate("el=>{for(let p=el.parentElement;p;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true}")
    control.fill('12000');control.dispatch_event('change');browser.wait_for_result(page)
    assert page.evaluate('tep.offices.gns') == 12000
    assert requests[-1]['tep']['offices']['gns'] == 12000
    assert page.evaluate('inputs.building_footprint_sqm') == 6500
    assert page.evaluate("isFieldManual('inputs.building_footprint_sqm')")
