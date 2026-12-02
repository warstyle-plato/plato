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
    else:page.evaluate('siteSunlightForget()')
    page.evaluate('(g)=>{siteHeightApply();siteHeightReceive({status:"ready",result:{cases:[]}},g,0)}', generation)
    assert page.evaluate('inputs.residential_storeys_typical') == baseline
    assert page.evaluate('siteHeightState.data') is None or change == 'close'
    if change in ('input', 'project'):
        expect(page.locator('#siteHeightStatus')).to_contain_text('изменились')
        assert page.locator('#siteHeightApply').count() == 0
    else:expect(page.locator('#siteHeightDialog')).not_to_be_visible()
