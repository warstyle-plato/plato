"""Native reset/error/save paths around the sunlight window and real PAGE."""
import json

import pytest
from playwright.sync_api import expect
from tests.test_site_sunlight_window import native,SETUP,KEY,result,freeze  # noqa:F401
import browser


def opened(native,width):
    engine,base=native
    page=engine.new_page(viewport={'width':width,'height':900})
    page.route('**/current-key-rate*',lambda route:route.fulfill(json={'rate':15,'source':'synthetic'}))
    page.goto(base,wait_until='domcontentloaded');browser.wait_for_result(page);page.evaluate(SETUP)
    return page


@pytest.mark.parametrize('width',[390,1440])
@pytest.mark.parametrize('reset',['forget','all'])
def test_reset_clears_project_state_and_rejects_late_reply_after_reopening(native,width,reset,tmp_path):
    page=opened(native,width);builds=[];errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    def build(route):
        builds.append(route.request.post_data_json)
        if len(builds)==1:route.fulfill(json={'status':'pending','key':KEY})
        else:route.fulfill(json={'status':'ready','key':KEY,'result':result()})
    page.route('**/site-massing/sunlight/build',build)
    page.route('**/site-massing/sunlight/'+KEY,lambda route:route.fulfill(json={'status':'pending','key':KEY}))
    page.locator('#siteSunlightOpen').click()
    page.wait_for_function('siteSunlightState.timer!==null')
    old=page.evaluate("""()=>{
      window.previousSunlightController=siteSunlightState.controller;
      document.getElementById('siteSunlightClearSite').checked=true;
      siteSunlightState.cache={old:true};siteSunlightState.frame=2;siteSunlightState.all=true;
      return {generation:siteSunlightState.generation,signature:siteSunlightContext().signature,overflow:siteSunlightState.overflow};
    }""")
    if reset=='all':
        assert page.evaluate("""()=>{
          const original=refreshCurrentKeyRate;
          refreshCurrentKeyRate=(...args)=>(window.resetRateRefresh=original(...args));
          return resetAll();
        }""")==[]
    else:page.evaluate('siteSunlightForget()')
    state=page.evaluate('({...siteSunlightState})')
    assert state=={'generation':old['generation']+1,'signature':'','controller':None,'timer':None,
        'key':'','data':None,'cache':None,'opener':None,'frame':6,'all':False,'overflow':''}
    assert page.evaluate('previousSunlightController.signal.aborted')
    assert page.evaluate('document.body.style.overflow')==old['overflow']
    expect(page.locator('#siteSunlightDialog')).not_to_be_visible()
    assert not page.locator('#siteSunlightClearSite').is_checked()
    if reset=='all':
        # Reset starts a real asynchronous rate refresh/recalculation. Wait
        # for that work before installing another geometry fixture.
        page.evaluate('async()=>{await window.resetRateRefresh}')
        page.wait_for_function('calcIdle()')
    page.evaluate(SETUP)
    if reset=='forget':assert page.evaluate('siteSunlightContext().signature')==old['signature']
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightAssessmentTitle')).to_have_text('Нужна дополнительная проверка')
    late=result();late['assessment']['title']='OLD RESULT MUST NOT REENTER'
    page.evaluate('(value)=>siteSunlightReceive(value.answer,value.generation,0)',
        {'answer':{'status':'ready','key':KEY,'result':late},'generation':old['generation']})
    expect(page.locator('#siteSunlightAssessmentTitle')).not_to_have_text('OLD RESULT MUST NOT REENTER')
    assert builds[-1]['clear_site']is False and page.evaluate('siteSunlightState.generation')>old['generation']
    assert not errors
    page.screenshot(path=str(tmp_path/f'reset-{reset}-{width}.png'))
    page.close()


@pytest.mark.parametrize('delivery',['http','job','poll'])
def test_canonical_server_detail_is_text_for_all_sunlight_error_paths(native,delivery,tmp_path):
    page=opened(native,390);errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
    text='Нужна проверка поля <img src=x onerror="window.sunlightRecoveryXss=true">'
    detail=[{'loc':['body','date'],'msg':text}]if delivery=='http'else{'message':text}
    def build(route):
        if delivery=='http':route.fulfill(status=422,json={'detail':detail})
        elif delivery=='job':route.fulfill(json={'status':'error','detail':detail})
        else:route.fulfill(json={'status':'pending','key':KEY})
    page.route('**/site-massing/sunlight/build',build)
    page.route('**/site-massing/sunlight/'+KEY,lambda route:route.fulfill(status=503,json={'detail':detail}))
    page.locator('#siteSunlightOpen').click()
    expect(page.locator('#siteSunlightStatus')).to_contain_text('Нужна проверка поля')
    expect(page.locator('#siteSunlightStatus')).not_to_contain_text('[object Object]')
    expect(page.locator('#siteSunlightRetry')).to_be_enabled()
    assert page.locator('#siteSunlightStatus img').count()==0
    assert page.evaluate('window.sunlightRecoveryXss===true')is False
    assert not errors
    page.screenshot(path=str(tmp_path/f'error-{delivery}-390.png'))
    page.close()


def test_real_page_save_overwrite_and_save_as_new_preserve_values_and_warn_for_live_link(native):
    page=opened(native,1440);saved=[];questions=[];errors=[]
    page.on('pageerror',lambda error:errors.append(str(error)))
    def dialog(value):
        questions.append(value.message)
        value.accept('Новая копия'if value.type=='prompt'else None)
    page.on('dialog',dialog)
    def projects(route):
        body=route.request.post_data_json or {}
        if route.request.url.endswith('/projects/save'):
            saved.append(body);route.fulfill(json={'id':body.get('id')or'new-copy','name':body.get('name')})
        else:route.fulfill(json={'projects':[]})
    page.route('**/projects/**',projects)
    page.evaluate("rememberOpenedProject({id:'original',name:'Открытый проект',share_code:'live-link'})")
    before=freeze(page)
    page.evaluate('saveOpenedProject()');page.wait_for_function("openedProject?.id==='original' && document.getElementById('projectsDialog')?.style.display==='flex'")
    assert len(saved)==1 and saved[0]['id']=='original'
    assert any('ссыл' in question.lower()for question in questions)
    page.evaluate('closeProjects();saveProjectAsNew()')
    page.wait_for_function("openedProject?.id==='new-copy'")
    assert len(saved)==2 and saved[1]['id']==''and saved[1]['name']=='Новая копия'
    assert saved[0]['payload']==saved[1]['payload']
    assert freeze(page)==before and not errors
    page.close()
