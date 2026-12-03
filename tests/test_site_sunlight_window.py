"""The sunlight window uses the current massing, preserves inputs and rejects stale replies."""
from __future__ import annotations

import copy
import json
import os
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import browser
import main as wrapper

core = wrapper.core
KEY = 'a' * 40
RING = [[4180000, 7500000], [4180080, 7500000], [4180080, 7500080], [4180000, 7500080]]
PROJECT_RING = [[4180010, 7500010], [4180030, 7500010], [4180030, 7500030], [4180010, 7500030]]


def result():
    return {
        'date': '2026-04-22', 'timezone_offset_minutes': 180,
        'site': {'rings': [[[0, 0], [45, 0], [45, 45], [0, 45]]], 'area_sqm': 2025},
        'buildings': [
            {'id': 'neighbor', 'label': 'Соседний дом', 'rings': [[[55, 5], [65, 5], [65, 30], [55, 30]]],
             'height_m': 30, 'height_source': 'OSM: этажность × 3 м', 'proposed': False},
            {'id': 'unknown', 'label': '<img src=x onerror="window.sunlightXss=true">',
             'rings': [[[-15, -5], [-5, -5], [-5, 10], [-15, 10]]],
             'height_m': None, 'height_source': 'Нет данных', 'proposed': False},
            {'id': 'project:P1', 'label': 'Корпус 1', 'rings': [[[8, 8], [20, 8], [20, 20], [8, 20]]],
             'height_m': 24, 'height_source': 'Посадка: 8 этажей × 3 м', 'proposed': True},
        ],
        'frames': [
            {'time': '09:00', 'solar_altitude_deg': 30, 'existing_shadows': [{'building_id': 'neighbor', 'dx': -45, 'dy': 10}],
             'proposed_shadows': [{'building_id': 'project:P1', 'dx': -20, 'dy': 10}],
             'site_existing_shadow_pct': 21, 'site_with_project_shadow_pct': 35, 'neighbor_added_shadow_pct': 50, 'neighbor_added_shadow_count': 1, 'neighbor_compared_count': 2},
            {'time': '12:00', 'solar_altitude_deg': 46, 'existing_shadows': [{'building_id': 'neighbor', 'dx': -10, 'dy': 25}],
             'proposed_shadows': [{'building_id': 'project:P1', 'dx': -3, 'dy': 20}],
             'site_existing_shadow_pct': 0, 'site_with_project_shadow_pct': 12, 'neighbor_added_shadow_pct': 0, 'neighbor_added_shadow_count': 0, 'neighbor_compared_count': 2},
            {'time': '20:00', 'solar_altitude_deg': -5, 'existing_shadows': [], 'proposed_shadows': [],
             'site_existing_shadow_pct': None, 'site_with_project_shadow_pct': None, 'neighbor_added_shadow_pct': None, 'neighbor_added_shadow_count': None, 'neighbor_compared_count': None},
        ],
        'quality': {'source': 'OpenStreetMap · резервный источник', 'complete': False, 'objects_count': 2,
                    'height_known': 0, 'height_estimated': 1, 'height_missing': 1,
                    'on_site_count': 3, 'on_site_excluded': 0,
                    'warnings': ['Пространственный запрос НСПД не завершён.'], 'missing': ['Нет высоты одного дома.']},
        'cadastral_neighbors': {'status':'partial','complete':False,'plots':[
            {'cadastral_number':'50:00:0000000:101','permitted_use':'Для индивидуального жилищного строительства','vri_signal':'mentions_izhs','source_url':'https://nspd.gov.ru/'},
            {'cadastral_number':'50:00:0000000:102','permitted_use':'Личное подсобное хозяйство','vri_signal':'other_or_unclear','source_url':'https://nspd.gov.ru/'},
            {'cadastral_number':'50:00:0000000:103','permitted_use':'Садоводство','vri_signal':'mentions_gardening','source_url':'https://nspd.gov.ru/'}],
            'warnings':['Нормативная граница застройки ИЖС не установлена.'],'missing':['Нужна проверка границ и исключений.']},
        'assessment': {'status': 'needs_data', 'title': 'Нужна дополнительная проверка',
                       'summary': 'Нужно уточнить высоты и расположение окон.',
                       'findings': ['В утренние часы есть затенение участка.'],
                       'recommendations': ['Проверьте более низкий корпус.'],
                       'missing': ['Неизвестно расположение окон.'], 'general_buildability': 'not_assessed'},
        'assumptions': ['Рельеф принят ровным.'],
        'sources': [{'name': 'OSM', 'url': 'https://www.openstreetmap.org/copyright'},
                    {'name': 'Недопустимая ссылка', 'url': 'javascript:window.sunlightXss=true'}],
        'explanation': {'author': 'engine', 'text': 'Оценка движка.'},
    }


SETUP = r"""() => {
 openTab('tep');
 inputs._land_lookup={results:[{found:true,cadastral_number:'77:00:0000000:1',contour_merc:[RING]}]};
 landLookup=inputs._land_lookup;openedProject={id:'fixture-a',name:'Проверочный участок'};
 lastResult=lastResult||{};lastResult.tep=lastResult.tep||{};
 lastResult.tep.site_massing={scheme:{axonometry:{shapes:[{kind:'roof',points:[[0,0],[10,0],[10,10]],fill:'#ccc',stroke:'#222',width:1}],viewbox:[0,0,20,20]},
  layout:{site_rings_merc:[RING],site_cadastral_numbers:['77:00:0000000:1'],approximate_note:'Границы приблизительные по схеме решения',site_shape_origin:'krt_manual',buildings:[{id:'P1',label:'Корпус 1',ring_merc:PROJECT_RING,storeys_shown:8}],analysis_brief:['Проверочный вариант.']}}};
 renderSiteMassingScheme(lastResult.tep.site_massing);
}""".replace('PROJECT_RING', json.dumps(PROJECT_RING)).replace('RING', json.dumps(RING))


def freeze(page):
    return page.evaluate('JSON.stringify({inputs,tep,phasing,layout:siteMassingResult().scheme.layout})')


@pytest.fixture
def native(monkeypatch):
    pytest.importorskip('playwright.sync_api')
    from playwright.sync_api import sync_playwright
    monkeypatch.setattr(core, '_MO_CALC_API_URL', '')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    with browser.serve(core.app, port) as base, sync_playwright() as pw:
        with pw.chromium.launch(executable_path=str(browser.chromium_or_skip())) as engine:
            yield engine, base


@pytest.mark.parametrize('width', [390, 1440])
def test_window_uses_current_geometry_and_real_plato_action(native, width):
    from playwright.sync_api import expect
    engine, base = native
    page = engine.new_page(viewport={'width': width, 'height': 900})
    errors, builds, chats = [], [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    def build(route):
        data=route.request.post_data_json;builds.append(data);answer=result()
        answer['date']=data['date'];answer['timezone_offset_minutes']=data['timezone_offset_minutes']
        route.fulfill(json={'status':'ready','key':KEY,'result':answer})
    page.route('**/site-massing/sunlight/build',build)
    def chat(route):
        chats.append(route.request.post_data_json)
        route.fulfill(json={'answer': 'Нужно уточнить высоты и окна. Предварительная оценка сохранена.', 'proposals': []})
    page.route('**/agent/chat', chat)
    page.route('**/agent/trace/**', lambda route: route.fulfill(json={'stage': 'done'}))
    page.goto(base, wait_until='domcontentloaded'); browser.wait_for_result(page)
    page.evaluate(SETUP)
    before = freeze(page)
    assert builds == []
    page.locator('#siteSunlightOpen').click()
    dialog = page.locator('#siteSunlightDialog')
    expect(dialog).to_be_visible()
    expect(page.locator('#siteSunlightAssessmentTitle')).to_have_text('Нужна дополнительная проверка')
    assert len(builds) == 1
    assert builds[0]['rings_merc'] == [RING]
    assert builds[0]['buildings'][0]['ring_merc'] == PROJECT_RING
    assert builds[0]['buildings'][0]['storeys'] == 8
    assert builds[0]['layout_buildings_count']==1 and builds[0]['layout_unplaced_count']==0
    assert builds[0]['clear_site'] is False
    assert builds[0]['boundary_source']=='krt_manual'
    assert builds[0]['boundary_note']=='Границы приблизительные по схеме решения'
    expect(page.locator('#siteSunlightBoundary')).to_contain_text('Границы приблизительные')
    assert set(builds[0]) == {'rings_merc', 'buildings', 'cadastral_numbers', 'date', 'timezone_offset_minutes', 'clear_site', 'boundary_source', 'boundary_note', 'layout_buildings_count', 'layout_unplaced_count'}
    assert before == freeze(page)
    expect(page.locator('#siteSunlightCadastreStatus')).to_contain_text('проверены неполностью')
    expect(page.locator('#siteSunlightCadastreStatus')).to_contain_text('1 участка упомянуто индивидуальное жилищное строительство')
    page.locator('#siteSunlightCadastre').evaluate('(e)=>e.open=true')
    expect(page.locator('#siteSunlightCadastre')).to_contain_text('Личное подсобное хозяйство')
    expect(page.locator('#siteSunlightCadastre')).to_contain_text('Другой или неуточнённый вид использования')
    page.locator('#siteSunlightCadastre').evaluate('(e)=>e.open=false')
    expect(page.locator('#siteSunlightClearSite')).not_to_be_checked()
    expect(page.locator('#siteSunlightQuality')).to_contain_text('для 1 здания сведений о высоте нет')
    expect(page.locator('#siteSunlightQuality')).to_contain_text('в этом сценарии исключено 0')
    assert page.locator('#siteSunlightMap svg polygon').count() > 10
    assert page.locator('#siteSunlightResult img').count() == 0
    assert page.locator('#siteSunlightResult a[href^="javascript:"]').count() == 0
    assert not page.evaluate('window.sunlightXss===true')
    page.locator('#siteSunlightTime').focus();page.keyboard.press('End')
    expect(page.locator('#siteSunlightSunPosition')).to_have_text('Солнце за горизонтом')
    expect(page.locator('#siteSunlightFrameSummary')).to_contain_text('не показан')
    page.locator('#siteSunlightTime').focus();page.keyboard.press('Home')
    expect(page.locator('#siteSunlightTimeValue')).to_have_text('09:00')
    page.locator('#siteSunlightClearSite').check()
    expect(page.locator('#siteSunlightAssessmentTitle')).to_be_visible()
    assert len(builds) == 2 and builds[-1]['clear_site'] is True
    page.locator('#siteSunlightDate').fill('2026-08-22');page.locator('#siteSunlightDate').dispatch_event('change')
    expect(page.locator('#siteSunlightAssessmentTitle')).to_be_visible()
    assert builds[-1]['date'] == '2026-08-22'
    assert before == freeze(page)
    assert dialog.evaluate('(d)=>d.getBoundingClientRect().left>=0&&d.getBoundingClientRect().right<=innerWidth+1')
    assert dialog.evaluate('(d)=>d.scrollWidth<=d.clientWidth+1')
    assert page.locator('.site-sunlight-body').evaluate('(e)=>e.scrollHeight>e.clientHeight')
    proof=os.environ.get('SITE_SUNLIGHT_PROOF_DIR')
    if proof:
        dest=Path(proof);dest.mkdir(parents=True,exist_ok=True)
        page.locator('.site-sunlight-body').evaluate('(e)=>e.scrollTop=0')
        dialog.screenshot(path=str(dest/f'dialog-top-{width}.png'))
        page.locator('#siteSunlightMap').scroll_into_view_if_needed()
        dialog.screenshot(path=str(dest/f'dialog-map-{width}.png'))
    page.keyboard.press('Escape')
    expect(dialog).not_to_be_visible()
    expect(page.locator('#siteSunlightOpen')).to_be_focused()
    assert page.evaluate('document.body.style.overflow') != 'hidden'
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightPlato')).to_be_visible()
    page.locator('#siteSunlightPlato').click()
    expect(dialog).not_to_be_visible()
    expect(page.locator('#aiDrawer')).to_have_class(__import__('re').compile(r'.*open.*'))
    expect(page.locator('#aiMessages')).to_contain_text('Предварительная оценка сохранена')
    assert len(chats) == 1
    assert before == freeze(page)
    assert 'Не объявляй строительство разрешённым или запрещённым' in chats[0]['message']
    assert 'site_existing_shadow_pct' in chats[0]['message']
    assert 'neighbor_added_shadow_count' in chats[0]['message']
    assert 'neighbor_added_shadow_pct' not in chats[0]['message']
    expect(page.locator('#aiMessages .ai-msg.user').first).not_to_contain_text('site_existing_shadow_pct')
    assert all('site_existing_shadow_pct' not in h.get('content','') for h in chats[0]['history'])
    assert 'Нормативная граница застройки ИЖС не установлена' in chats[0]['message']
    assert not errors, errors
    page.evaluate("()=>{document.getElementById('f_gc_fee_pct').value='9';askAgentQuick('Проверка обычного вопроса')}")
    page.wait_for_function('()=>!aiBusy')
    assert len(chats)==2 and chats[-1]['inputs']['gc_fee_pct']==9
    assert chats[-1]['message']=='Проверка обычного вопроса'
    assert page.evaluate('inputs.gc_fee_pct')==9
    if proof:
        (Path(proof)/f'native-window-{width}.json').write_text(json.dumps({'width':width,'builds':builds,'errors':errors,'readonly_plato_unchanged':True,'default_agent_sync_preserved':True,'gateway_calls':0},ensure_ascii=False,indent=2))
    page.close()


def test_old_reply_does_not_enter_another_project_and_missing_contour_is_explicit(native):
    from playwright.sync_api import expect
    engine, base = native
    page = engine.new_page(viewport={'width': 390, 'height': 900})
    builds = []
    page.route('**/site-massing/sunlight/build', lambda route: (builds.append(route.request.post_data_json), route.fulfill(json={'status': 'pending', 'key': KEY})))
    page.route('**/site-massing/sunlight/'+KEY, lambda route: route.fulfill(json={'status': 'ready', 'key': KEY, 'result': result()}))
    page.goto(base, wait_until='domcontentloaded'); browser.wait_for_result(page);page.evaluate(SETUP)
    page.evaluate("()=>{siteMassingResult().scheme.layout.buildings.push({id:'unplaced',label:'Корпус без положения',storeys_shown:6});siteMassingResult().scheme.layout.unplaced_count=1;const row=inputs._land_lookup.results[0];inputs._land_lookup.results=Array.from({length:22},(_,i)=>({...row,cadastral_number:'50:00:0000000:'+String(i+1),contour_merc:[row.contour_merc[0].map(p=>[p[0]+i*10,p[1]])]}));siteMassingResult().scheme.layout.site_rings_merc=inputs._land_lookup.results.flatMap(r=>r.contour_merc);siteMassingResult().scheme.layout.site_cadastral_numbers=inputs._land_lookup.results.map(r=>r.cadastral_number)}")
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Загружаем')
    assert len(builds[0]['rings_merc'])==22 and len(builds[0]['cadastral_numbers'])==22
    assert builds[0]['layout_buildings_count']==2 and builds[0]['layout_unplaced_count']==1
    assert len(builds[0]['buildings'])==1
    expect(page.locator('#siteSunlightBoundary')).to_contain_text('нет положения на карте')
    old_generation=page.evaluate('siteSunlightState.generation')
    page.evaluate("()=>{openedProject={id:'another',name:'Другой проект'};inputs._land_lookup={results:[]};siteMassingResult().scheme.layout.site_rings_merc=[];siteMassingResult().scheme.layout.site_cadastral_numbers=[];siteSunlightRefreshContext()}")
    expect(page.locator('#siteSunlightStatus')).to_contain_text('изменились')
    page.evaluate("()=>siteSunlightReceive({status:'ready',key:'"+KEY+"',result:"+json.dumps(result(), ensure_ascii=False)+"},"+str(old_generation)+",0)")
    expect(page.locator('#siteSunlightMap')).to_have_count(0)
    page.locator('#siteSunlightRetry').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('нужен контур')
    assert len(builds) == 1
    page.close()


def test_source_error_is_visible_and_can_be_retried_without_fabricated_zero(native):
    from playwright.sync_api import expect
    engine, base = native
    page = engine.new_page(viewport={'width': 390, 'height': 900})
    calls=[]
    def build(route):
        calls.append(route.request.post_data_json)
        if len(calls)==1:
            route.fulfill(status=503,json={'detail':'Источник окружения не ответил: срок ожидания истёк.'})
        else:
            answer=result();answer['quality']={'source':'Источник с неполными атрибутами'}
            answer['cadastral_neighbors']={'status':'unavailable','complete':False,'plots':[],'warnings':['НСПД не ответила.']}
            route.fulfill(json={'status':'ready','key':KEY,'result':answer})
    page.route('**/site-massing/sunlight/build',build)
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Источник окружения не ответил')
    expect(page.locator('#siteSunlightMap')).to_have_count(0)
    expect(page.locator('#siteSunlightRetry')).to_be_enabled()
    page.locator('#siteSunlightRetry').click()
    expect(page.locator('#siteSunlightQuality')).to_contain_text('Сервис не сообщил, для скольких зданий указана высота')
    expect(page.locator('#siteSunlightQuality')).to_contain_text('Полнота окружения не подтверждена')
    expect(page.locator('#siteSunlightCadastreStatus')).to_contain_text('Не удалось проверить')
    expect(page.locator('#siteSunlightCadastreStatus')).not_to_contain_text('ИЖС: 0')
    page.evaluate("()=>{siteSunlightState.data.cadastral_neighbors={status:'ready',complete:false};siteSunlightRender()}")
    expect(page.locator('#siteSunlightCadastreStatus')).to_contain_text('не вернул перечень')
    expect(page.locator('#siteSunlightCadastreStatus')).not_to_contain_text('участков: 0')
    page.keyboard.press('Escape');page.close()


def test_ready_cache_shows_actual_source_time_and_manual_repeat_reaches_server(native):
    from playwright.sync_api import expect
    engine,base=native
    page=engine.new_page(viewport={'width':390,'height':900});calls=[]
    def build(route):
        calls.append(route.request.post_data_json);answer=result()
        answer['quality']['fetched_at']='2026-11-29T10:00:00Z'
        answer['cadastral_neighbors']['fetched_at']='2026-11-29T10:01:00Z'
        route.fulfill(json={'status':'ready','key':KEY,'result':answer,'cache':{
            'reused':len(calls)>1,'result_expires_at':'2099-11-29T16:00:00Z',
            'source_refresh_at':'2099-11-29T16:00:00Z'}})
    page.route('**/site-massing/sunlight/build',build)
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightRetry')).to_have_text('Повторить расчёт')
    expect(page.locator('#siteSunlightCache')).to_contain_text('29.11.2026, 13:00 (UTC+3)')
    expect(page.locator('#siteSunlightCache')).to_contain_text('2099')
    expect(page.locator('#siteSunlightCache')).to_contain_text('сохранённые данные')
    page.locator('#siteSunlightRetry').click()
    expect(page.locator('#siteSunlightCache')).to_contain_text('Сейчас показан сохранённый результат')
    assert len(calls)==2 and calls[0]==calls[1]
    page.evaluate("()=>siteSunlightReceive({status:'pending',key:'"+KEY+"'},siteSunlightState.generation,120)")
    expect(page.locator('#siteSunlightRetry')).to_have_text('Проверить готовность')
    page.evaluate("()=>{openedProject.id='changed-after-timeout';siteSunlightRefreshContext()}")
    expect(page.locator('#siteSunlightRetry')).to_have_text('Рассчитать текущий вариант')
    page.locator('#siteSunlightRetry').click()
    expect(page.locator('#siteSunlightAssessmentTitle')).to_be_visible()
    assert len(calls)==3
    page.evaluate("()=>{siteSunlightState.data.quality={status:'unavailable',fetched_at:null,checked_at:'2026-11-29T10:05:00Z'};siteSunlightState.data.cadastral_neighbors={status:'unavailable',plots:[],fetched_at:null,checked_at:'2026-11-29T10:06:00Z'};siteSunlightRender()}")
    expect(page.locator('#siteSunlightCache')).to_contain_text('Последняя попытка получить данные об окружении была 29.11.2026, 13:05')
    expect(page.locator('#siteSunlightCache')).not_to_contain_text('Данные об окружении получены')
    expect(page.locator('#siteSunlightCadastreStatus')).to_contain_text('Последняя попытка проверки соседних участков была 29.11.2026, 13:06')
    page.keyboard.press('Escape');page.close()


def test_neighbor_metric_counts_buildings_and_empty_sources_have_no_table(native):
    from playwright.sync_api import expect
    engine,base=native
    page=engine.new_page(viewport={'width':390,'height':900})
    answer=result();answer['frames'][1].update(neighbor_added_shadow_count=1,neighbor_compared_count=2,neighbor_added_shadow_pct=50)
    page.route('**/site-massing/sunlight/build',lambda route:route.fulfill(json={'status':'ready','key':KEY,'result':answer}))
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightFrameSummary')).to_contain_text('затрагивает 1 из 2 учтённых контуров соседних зданий')
    expect(page.locator('#siteSunlightFrameSummary')).not_to_contain_text('50 %')
    expect(page.locator('#siteSunlightFrameSummary')).to_contain_text('Влияние на окна соседних домов не проверено')
    page.evaluate("()=>{siteSunlightState.data.frames[1].neighbor_added_shadow_count=null;siteSunlightDraw()}")
    expect(page.locator('#siteSunlightFrameSummary')).to_contain_text('Не определено, сколько контуров соседних зданий')
    expect(page.locator('#siteSunlightFrameSummary')).not_to_contain_text('0 из')
    page.evaluate("()=>{siteSunlightState.data.buildings=[];siteSunlightState.data.cadastral_neighbors={status:'unavailable',plots:[]};siteSunlightRender()}")
    expect(page.locator('#siteSunlightResult table')).to_have_count(0)
    page.keyboard.press('Escape');page.close()


@pytest.mark.parametrize('delivery', ['direct', 'pending', 'late', 'resume'])
def test_readonly_plato_never_offers_model_patch_even_after_resume(native, delivery):
    from playwright.sync_api import expect
    engine,base=native
    page=engine.new_page(viewport={'width':390,'height':900})
    proposal={'patch':{'gc_fee_pct':99},'changes':[{'label':'Неожиданная правка','old':5,'new':99}]}
    reply={'answer':'Объяснение получено без изменения проекта.','proposals':[proposal]}
    chats=[]
    page.route('**/site-massing/sunlight/build',lambda route:route.fulfill(json={'status':'ready','key':KEY,'result':result()}))
    def chat(route):
        chats.append(route.request.post_data_json)
        if len(chats)>1 or delivery=='direct':route.fulfill(json=reply)
        elif delivery=='late':route.fulfill(status=502,json={'detail':'Ожидается готовый ответ'})
        else:route.fulfill(json={'pending':True})
    page.route('**/agent/chat',chat)
    page.route('**/agent/result/**',lambda route:route.fulfill(json=reply))
    page.route('**/agent/trace/**',lambda route:route.fulfill(json={'stage':'done'}))
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    if delivery=='resume':
        # Force only the wait deadline, then use the actual result-fetching client on resume.
        page.evaluate("()=>{const original=awaitAgentResult;let waits=0;awaitAgentResult=async(trace,thinking,accepted)=>++waits===1?{timedOut:true,traceId:trace,detail:'Проверка продолжения'}:original(trace,thinking,accepted)}")
    before=freeze(page)
    page.locator('#siteSunlightOpen').click();page.locator('#siteSunlightPlato').click()
    if delivery=='resume':
        expect(page.get_by_role('button',name='Забрать ответ',exact=True)).to_be_visible()
        page.get_by_role('button',name='Забрать ответ',exact=True).click()
    expect(page.locator('#aiMessages')).to_contain_text('Объяснение получено без изменения проекта')
    expect(page.get_by_role('button',name='Применить в модель',exact=True)).to_have_count(0)
    assert page.evaluate('aiProposals.length')==0
    assert before==freeze(page)
    # Existing normal chat and resume callers retain their apply buttons.
    page.wait_for_function('()=>!aiBusy')
    page.evaluate("()=>askAgentQuick('Обычный вопрос без readOnly')")
    expect(page.get_by_role('button',name='Применить в модель',exact=True)).to_have_count(1)
    page.evaluate("()=>{aiMessages.innerHTML='';appendAiResumeButton('legacy-trace')}")
    page.get_by_role('button',name='Забрать ответ',exact=True).click()
    expect(page.get_by_role('button',name='Применить в модель',exact=True)).to_have_count(1)
    assert page.evaluate('aiProposals.length')==2
    assert len(chats)==2
    page.close()


def test_window_uses_effective_layout_contour_and_never_raw_lookup_fallback(native):
    from playwright.sync_api import expect
    engine,base=native
    page=engine.new_page(viewport={'width':390,'height':900});builds=[]
    def build(route):
        builds.append(route.request.post_data_json);route.fulfill(json={'status':'ready','key':KEY,'result':result()})
    page.route('**/site-massing/sunlight/build',build)
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    # Raw provider rows include a building and a nested parcel excluded by massing.
    page.evaluate("()=>{const row=inputs._land_lookup.results[0];inputs._land_lookup.results.push({...row,cadastral_number:'77:00:0000000:2',object_type:'building',contour_merc:[row.contour_merc[0].map(p=>[p[0]+500,p[1]])]},{...row,cadastral_number:'77:00:0000000:3',contour_merc:[row.contour_merc[0].map(p=>[p[0]+1,p[1]+1])]});landLookup=inputs._land_lookup}")
    before=freeze(page)
    page.locator('#siteSunlightOpen').click();expect(page.locator('#siteSunlightAssessmentTitle')).to_be_visible()
    assert builds[-1]['rings_merc']==[RING]
    assert builds[-1]['cadastral_numbers']==['77:00:0000000:1']
    assert before==freeze(page)
    page.keyboard.press('Escape')
    # A KRT boundary belongs to its effective shape, not unrelated saved IDs.
    page.evaluate("()=>{const layout=siteMassingResult().scheme.layout;layout.site_rings_merc=layout.site_rings_merc.map(r=>r.map(p=>[p[0]+1000,p[1]]));layout.site_cadastral_numbers=[];layout.site_shape_origin='krt_manual'}")
    page.locator('#siteSunlightOpen').click();expect(page.locator('#siteSunlightAssessmentTitle')).to_be_visible()
    assert builds[-1]['rings_merc']!=[RING] and builds[-1]['cadastral_numbers']==[]
    page.keyboard.press('Escape')
    # Unanchored and missing metadata do not silently reuse any raw cadastral land.
    page.evaluate("()=>{const l=siteMassingResult().scheme.layout;l.site_rings_merc=[];l.map_note='Форма территории не привязана к кадастровому контуру.'}")
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Форма территории не привязана')
    assert len(builds)==2
    page.keyboard.press('Escape')
    page.evaluate("()=>{delete siteMassingResult().scheme.layout.site_rings_merc}")
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('нужен контур текущей посадки')
    assert len(builds)==2
    page.close()


def assert_actual_agent_launch_accepts(message, monkeypatch):
    from fastapi import HTTPException
    from starlette.requests import Request
    actor=core._agent_access.Actor('synthetic-window','browser',False,'synthetic')
    with monkeypatch.context() as patch:
        patch.setattr(core,'_agent_bind_actor',lambda *a:actor)
        patch.setattr(core,'_agent_actor_current',lambda *a:actor)
        patch.setattr(core,'_agent_rate_limit',lambda *a:None)
        patch.setattr(core._agent_access,'claim',lambda *a:None)
        patch.setattr(core,'_plato_stage_cleanup',lambda:None)
        patch.setattr(core,'_plato_answer_key',lambda *a:'synthetic-window')
        patch.setattr(core,'_plato_answer_get',lambda *a:{'answer':'Сохранённый ответ проверки'})
        patch.setattr(core,'_plato_answer_put',lambda *a:None)
        patch.setattr(core,'_plato_trace_write',lambda *a:None)
        request=Request({'type':'http','headers':[]})
        _,done,outcome=core._plato_chat_launch(core.AgentChatRequest(message=message,inputs={},tep={}),request)
        assert done.is_set() and outcome['result']['answer']=='Сохранённый ответ проверки'
        with pytest.raises(HTTPException) as denied:
            core._plato_chat_launch(core.AgentChatRequest(message='x'*4001,inputs={},tep={}),request)
        assert denied.value.status_code==400 and '4000' in denied.value.detail


def test_plato_context_is_bounded_and_passes_actual_launch_gate(native,monkeypatch):
    from playwright.sync_api import expect
    engine,base=native;page=engine.new_page(viewport={'width':390,'height':900});chats=[]
    answer=result()
    for owner in [answer['quality'],answer['assessment'],answer['cadastral_neighbors']]:
        for key in ['warnings','missing','findings','recommendations']:owner[key]=['Длинная оговорка '+('x'*1000)]*50+['Короткая оговорка.']*50
    answer['assumptions']=['Полная оговорка '+('x'*1000)]*100
    answer['quality'].update(status='partial',objects_count=None,height_known=None,height_missing=None,source='x'*1000)
    answer['assessment'].update(title='x'*1000,general_buildability='not_assessed')
    answer['cadastral_neighbors']['plots']=(answer['cadastral_neighbors']['plots']*17)[:50]
    answer['site'].update(boundary_note='x'*600)
    page.route('**/site-massing/sunlight/build',lambda route:route.fulfill(json={'status':'ready','key':KEY,'result':answer}))
    def chat(route):
        chats.append(route.request.post_data_json);route.fulfill(json={'answer':'Ответ принят.','proposals':[]})
    page.route('**/agent/chat',chat)
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    page.locator('#siteSunlightOpen').click();page.locator('#siteSunlightPlato').click()
    expect(page.locator('#aiMessages')).to_contain_text('Ответ принят.')
    assert len(chats)==1 and chats[0]['scenario']==''
    message=chats[0]['message'];assert len(message)<=3900
    facts=json.loads(message.split('\n')[-1])
    assert facts['quality']['objects_count'] is None
    assert facts['quality']['status']=='partial' and facts['quality']['complete'] is False
    assert facts['general_buildability']=='not_assessed'
    assert facts['cadastral_neighbors']['plots_count']==50 and facts['cadastral_neighbors']['listed_plots_count']==0
    assert facts['cadastral_neighbors']['gardening_vri_candidates_count']==16
    assert facts['frames_count']==3 and facts['frames_included']==1 and facts['frames_omitted']==2
    assert facts['selected_frame']['site_existing_shadow_pct']==0 and facts['selected_frame']['site_with_project_shadow_pct']==12
    assert facts['evidence']['source_missing']['total']==100 and facts['evidence']['source_missing']['omitted']==100-len(facts['evidence']['source_missing']['included'])
    assert facts['boundary']['note'] is None and facts['boundary']['note_exists'] is True
    assert 'окна' in message and 'градостроительный план участка' in message and 'не ноль' in message
    assert_actual_agent_launch_accepts(message,monkeypatch)
    # Maximal included short fields can be larger than an overlong omitted field.
    maximum=page.evaluate("()=>{const r=siteSunlightState.data;r.quality.source='x'.repeat(120);r.assessment.title='x'.repeat(180);r.site.boundary_note='x'.repeat(180);const p=siteSunlightPlatoRequest(r);return p.question+'\\n\\n'+p.contextMessage}")
    assert len(maximum)<=3900
    json.loads(maximum.split('\n')[-1])
    assert_actual_agent_launch_accepts(maximum,monkeypatch)
    page.close()


def test_plato_busy_or_unavailable_keeps_window_and_draft_without_request(native):
    from playwright.sync_api import expect
    engine,base=native;page=engine.new_page(viewport={'width':390,'height':900});chats=[]
    page.route('**/site-massing/sunlight/build',lambda route:route.fulfill(json={'status':'ready','key':KEY,'result':result()}))
    def chat(route):
        chats.append(route.request.post_data_json);route.fulfill(json={'answer':'Непредвиденный запрос','proposals':[]})
    page.route('**/agent/chat',chat)
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    before=freeze(page);page.locator('#siteSunlightOpen').click()
    page.evaluate("()=>{aiBusy=true;aiInput.value='Сохранённый черновик'}")
    page.locator('#siteSunlightPlato').click()
    expect(page.locator('#siteSunlightDialog')).to_be_visible()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Платон ещё отвечает')
    expect(page.locator('#aiInput')).to_have_value('Сохранённый черновик')
    assert chats==[] and before==freeze(page)
    page.evaluate("()=>{aiBusy=false;window.sunlightOriginalAsk=askAgentQuick;askAgentQuick=undefined}")
    page.locator('#siteSunlightPlato').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Окно Платона пока недоступно')
    expect(page.locator('#siteSunlightAssessmentTitle')).to_be_visible()
    expect(page.locator('#siteSunlightDialog')).to_be_visible()
    page.evaluate("()=>{askAgentQuick=window.sunlightOriginalAsk;toggleAgent=undefined}")
    page.locator('#siteSunlightPlato').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Оценка движка сохранена')
    expect(page.locator('#aiInput')).to_have_value('Сохранённый черновик')
    assert chats==[] and before==freeze(page)
    page.close()
