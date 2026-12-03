"""A reset's deferred renderer cannot erase a later, confirmed calculation."""
from contextlib import contextmanager
import socket

from playwright.sync_api import sync_playwright

from tests import browser
from tests.test_the_teaser_card_comes_first import (
    NUMBER, EKB_PARCEL, core, wrapper, _ready_owned_bot_card,
)


HOLD_RESET_CLEANUP = """(()=>{
 const original=window.setTimeout;
 window.heldResetCleanups=[];
 window.setTimeout=function(callback,delay,...args){
  if(delay===0&&typeof callback==='function'&&String(callback).includes('stamp!==resetRun')
    &&String(callback).includes('lastResult=null;blankResultSurfaces()')){
   heldResetCleanups.push(()=>callback(...args));return 0;
  }
  return original(callback,delay,...args);
 };
})()"""


@contextmanager
def launched(monkeypatch, *, late_cleanup=False):
    numbers=[NUMBER, '77:08:0010008:1050', '77:08:0010008:1051']
    card=_ready_owned_bot_card(monkeypatch,numbers,'moscow')
    url=core._telegram_intake_calc_markup(1,card,'moscow')['inline_keyboard'][0][0]['web_app']['url']
    analysis={'requested':numbers,'recognized':numbers,'parcels':[],
              'territory':{'inside_moscow':True,'area_ha':1.2},'warnings':[]}
    imported={'source':{'label':'Synthetic parcel TEP','cadastral_numbers':numbers},
              'recognized':[],'warnings':[],'normalized':{'site_area_ha':1.2},
              'mappings':{'inputs':{'site_area_ha':1.2},
                          'tep':{'apartments':{'gns':10000,'saleable':6500}}}}
    lookup={'query':', '.join(numbers),'found_count':len(numbers),'warnings':[],
            'results':[dict(EKB_PARCEL,cadastral_number=n,region='Москва')for n in numbers]}
    errors=[];confirmations=[]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    with browser.serve(wrapper.app,port) as root,sync_playwright() as pw:
        engine=pw.chromium.launch(executable_path=str(browser.chromium_or_skip()))
        page=engine.new_page(viewport={'width':1440,'height':844})
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.route('**/*',lambda route:route.fallback()if route.request.url.startswith(root)else route.abort())
        for path,body in [('cadastral/analyze',analysis),('cadastral/tep-server',imported),
                          ('land/lookup',lookup),('land/screening',{})]:
            page.route('**/'+path,lambda route,request=None,*,body=body:route.fulfill(json=body))
        def confirmed(route):
            if late_cleanup:
                # The actual timer runs after a newer calculation has settled,
                # while its original confirmed-delivery request is in flight.
                confirmations.append(page.evaluate("""()=>{
                  const result=lastResult,ticket=calcRun;
                  if(heldResetCleanups.length!==1)throw new Error('Expected one reset cleanup');
                  heldResetCleanups[0]();
                  return {hadResult:!!result,preserved:lastResult===result,
                    ticket,settled:calcSettled};
                }"""))
            route.fulfill(json={'ok':True})
        page.route('**/telegram/result',confirmed)
        if late_cleanup:page.add_init_script(HOLD_RESET_CLEANUP)
        page.goto(root+'/?telegram=1#'+url.split('#',1)[1],wait_until='domcontentloaded')
        try:yield page,confirmations
        finally:engine.close()
    assert errors==[]


def test_late_reset_cleanup_preserves_the_new_confirmed_telegram_calculation(monkeypatch):
    with launched(monkeypatch,late_cleanup=True) as (page,confirmations):
        page.wait_for_function("sendTelegramResult.lastDelivery?.status==='confirmed'",timeout=15000)
        assert len(confirmations)==1 and confirmations[0]['hadResult']
        assert confirmations[0]['ticket']==confirmations[0]['settled']
        assert confirmations[0]['preserved']
        assert page.evaluate("""()=>({current:sendTelegramResult.lastDelivery.current,
          sent:telegramResultSent,banner:!!document.getElementById('telegramDoneBanner'),
          result:!!lastResult,error:document.getElementById('telegramResultError')?.textContent||null})""") == {
              'current':True,'sent':True,'banner':True,'result':True,'error':None}


def test_deferred_cleanup_still_owns_its_unchanged_reset_and_ignores_an_older_reset(monkeypatch):
    with launched(monkeypatch) as (page,_):
        page.wait_for_function("document.getElementById('telegramDoneBanner')!==null",timeout=90000)
        browser.wait_for_result(page)
        page.evaluate(HOLD_RESET_CLEANUP)
        result=page.evaluate("""()=>{
          const refresh=refreshCurrentKeyRate,blank=blankResultSurfaces;
          let calls=0;
          // Keep the rate refresh pending outside this renderer ownership test;
          // it must not start another calculation in the no-new-result control.
          refreshCurrentKeyRate=()=>new Promise(()=>{});
          try{
            resetAll();blankResultSurfaces=()=>{calls++;blank()};
            const ticket=calcRun;heldResetCleanups.at(-1)();
            const same={calls,empty:lastResult===null,ticketUnchanged:calcRun===ticket};
            resetAll();const old=heldResetCleanups.at(-1);resetAll();calls=0;
            old();const oldCalls=calls;heldResetCleanups.at(-1)();
            return {same,oldCalls,currentCalls:calls};
          }finally{refreshCurrentKeyRate=refresh;blankResultSurfaces=blank}
        }""")
        assert result=={'same':{'calls':1,'empty':True,'ticketUnchanged':True},
                        'oldCalls':0,'currentCalls':1}
