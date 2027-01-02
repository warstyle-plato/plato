"""A reset refreshes rates before Telegram calculates; late callbacks own no newer project."""
import json
import shutil
import subprocess

import pytest
import page_blocks
from tests.test_reset_cleanup_calculation_owner import launched
from tests.test_the_teaser_card_comes_first import core


@pytest.mark.parametrize('mode',['moscow','intake','manual'])
@pytest.mark.parametrize('finish',['ready','new_launch','owner_lost'])
def test_launch_uses_the_reset_rate_before_any_source_apply_or_calculation(mode,finish):
    """Follow the real launch function across its pending reset dependency."""
    script=r"""
let inputs={},telegramMode=MODE==='intake'?'intake':'calc';
let telegramCad=MODE==='moscow'?'77:08:0010008:1049':'';
let telegramSession='synthetic',telegramCalcOverrides={},telegramOverridesReviewRequired=false;
let telegramQualificationSession='',calls=[],resolveRate;
const window={},document={getElementById:id=>['cadastralNumbers','cadastralStatus'].includes(id)?{}:null,createElement:()=>({style:{}})};
const sessionData={calc_overrides:{},overrides_review_required:false,
 manual_tep:MODE==='manual'?{tep:{}}:null};
async function loadTelegramSessionData(){return sessionData}
function resetAll(){calls.push('reset');resetAll.rateRefresh=new Promise(resolve=>resolveRate=resolve)}
function applyTelegramCalcOverrides(){calls.push('overrides')}
function writeCadastralField(){} function openTab(){} function telegramProgress(){}
function renderInputs(){} function renderTep(){} function renderPhasing(){}
function syncProjectClassSelector(){} function syncProjectKindSelector(){}
function escapeHtml(x){return String(x)} function telegramOverridesReviewNotice(){throw Error('unexpected review')}
async function obtainCadastralTep(){calls.push('source');return{mappings:{inputs:{site_area_ha:1.2}},normalized:{site_area_ha:1.2}}}
async function applyGlavapu(){calls.push('calculate:'+inputs.rate_start_pct)}
async function applyTelegramManualTep(){calls.push('calculate:'+inputs.rate_start_pct)}
async function calculate(){calls.push('calculate:'+inputs.rate_start_pct)}
async function flush(){for(let n=0;n<30;n++)await Promise.resolve()}
""".replace('MODE',json.dumps(mode))
    script+=page_blocks.function('runTelegramLaunch',core.PAGE)+r"""
(async()=>{
 const launch=runTelegramLaunch();await flush();
 const waiting=[...calls];
 if(FINISH==='new_launch')runTelegramLaunch.generation++;
 inputs.rate_start_pct=17.25;resolveRate(FINISH!=='owner_lost');
 await launch;
 console.log(JSON.stringify({waiting,calls}));
})().catch(error=>{console.error(error.name);process.exit(2)});
""".replace('FINISH',json.dumps(finish))
    done=subprocess.run([shutil.which('node'),'-e',script],capture_output=True,text=True,timeout=10)
    assert done.returncode==0,done.stderr
    result=json.loads(done.stdout)
    assert result['waiting']==['reset']
    if finish!='ready':
        assert result['calls']==['reset']
    else:
        assert result['calls'].count('calculate:17.25')==1


def _hold_rates(page):
    held=[]
    def rate(route):
        held.append(route)
        # The request event can precede the route callback in Playwright.
        page.evaluate('(count) => { window.testHeldRateCount = count }', len(held))
    page.route('**/current-key-rate?*',rate)
    return held


@pytest.mark.parametrize('outcome',['success','network','deadline','body_deadline','new_calculation','new_project','new_reset','explicit'])
def test_reset_rate_settlement_is_bounded_and_owns_its_inputs(outcome):
    """Drive the actual refresh function's transport/body and clock separately."""
    script=r"""
let inputs={rate_start_pct:14,rate_start_date:'2026-01-01'},resetRun=1,calcRun=0;
let resolveResponse,resolveBody,curves=0,renders=0,calculations=0,aborted=0;
let timers=new Map(),next=0;
const status={textContent:''};
const document={getElementById:id=>id==='cbrRateStatus'?status:null};
const AbortController=class{constructor(){this.signal={}}abort(){aborted++}};
function setTimeout(fn,ms){if(ms!==10000)throw Error('Unexpected deadline');timers.set(++next,fn);return next}
function clearTimeout(id){timers.delete(id)}
function fetch(){return new Promise(resolve=>resolveResponse=resolve)}
function dateRu(value){return value} function generateRateCurve(){curves++}
function renderRates(){renders++} function calculate(){calculations++}
async function flush(){for(let n=0;n<30;n++)await Promise.resolve()}
"""
    script+=page_blocks.function('refreshCurrentKeyRate',core.PAGE)+r"""
(async()=>{
 const explicit=OUTCOME==='explicit';
 const task=refreshCurrentKeyRate(explicit,explicit?null:{inputs,reset:resetRun,calculation:calcRun});
 await flush();const timersBefore=timers.size;
 if(OUTCOME==='new_calculation'){inputs.rate_start_pct=9;calcRun++}
 if(OUTCOME==='new_project')inputs={rate_start_pct:9,rate_start_date:'2027-01-01'};
 if(OUTCOME==='new_reset'){inputs={rate_start_pct:9,rate_start_date:'2027-01-01'};resetRun++}
 if(OUTCOME==='body_deadline'){
  resolveResponse({ok:true,json:()=>new Promise(resolve=>resolveBody=resolve)});await flush();
 }
 if(['deadline','body_deadline'].includes(OUTCOME)){
  for(const fn of Array.from(timers.values()))fn();await flush();
 }else resolveResponse({ok:OUTCOME!=='network',json:async()=>({rate:17.25,date:'2026-12-03',live:false})});
 const accepted=await task;
 const after={accepted,rate:inputs.rate_start_pct,date:inputs.rate_start_date,curves,renders,calculations,status:status.textContent,timers:timers.size};
 if(OUTCOME==='deadline')resolveResponse({ok:true,json:async()=>({rate:99,date:'2099-01-01'})});
 if(OUTCOME==='body_deadline')resolveBody({rate:99,date:'2099-01-01'});
 await flush();
 console.log(JSON.stringify({after,lateRate:inputs.rate_start_pct,lateStatus:status.textContent,aborted,timersBefore}));
})().catch(error=>{console.error(error.name);process.exit(2)});
""".replace('OUTCOME',json.dumps(outcome))
    done=subprocess.run([shutil.which('node'),'-e',script],capture_output=True,text=True,timeout=10)
    assert done.returncode==0,done.stderr
    result=json.loads(done.stdout);after=result['after']
    assert after['timers']==0 and result['timersBefore']==(0 if outcome=='explicit'else 1)
    if outcome.startswith('new_'):
        assert after['accepted']is False and after['rate']==9
        assert after['curves']==after['renders']==after['calculations']==0
    elif outcome in ['network','deadline','body_deadline']:
        assert after['accepted']is True and after['rate']==14
        assert 'используется сохранённое значение'in after['status']
        assert after['calculations']==0
    else:
        assert after['accepted']is True and after['rate']==17.25
        assert after['calculations']==(1 if outcome=='explicit'else 0)
    assert result['lateRate']==after['rate'] and result['lateStatus']==after['status']
    assert result['aborted']==(1 if outcome in ['deadline','body_deadline']else 0)


def test_actual_telegram_launch_waits_for_rate_then_confirms_one_current_result(monkeypatch):
    from playwright.sync_api import Browser
    original=Browser.new_page
    held=[];calculation_rates=[];deliveries=[];rate_count=0
    def create(self,*args,**kwargs):
        page=original(self,*args,**kwargs)
        def rate(route):
            nonlocal rate_count
            rate_count+=1
            if rate_count==2:
                held.append(route)
                page.evaluate('window.testResetRateHeld=true')
            else:route.fulfill(json={'rate':14,'date':'2026-12-03','live':False})
        def request(r):
            path=r.url.split('?',1)[0]
            if path.endswith('/calculate'):
                calculation_rates.append(json.loads(r.post_data)['inputs']['rate_start_pct'])
            if path.endswith('/telegram/result'):deliveries.append(True)
        page.route('**/current-key-rate?*',rate);page.on('request',request)
        return page
    monkeypatch.setattr(Browser,'new_page',create)
    with launched(monkeypatch)as(page,_):
        page.wait_for_function('window.testResetRateHeld===true')
        assert len(held)==1 and calculation_rates==deliveries==[]
        held.pop().fulfill(json={'rate':17.25,'date':'2026-12-03','live':False})
        page.wait_for_function("document.getElementById('telegramDoneBanner')!==null",timeout=90000)
        assert deliveries==[True]and calculation_rates and set(calculation_rates)=={17.25}
        assert page.evaluate('sendTelegramResult.lastDelivery.current&&telegramResultSent&&!!lastResult')


def test_late_plain_reset_rate_leaves_the_actual_page_empty(monkeypatch):
    with launched(monkeypatch)as(page,_):
        page.wait_for_function("document.getElementById('telegramDoneBanner')!==null",timeout=90000)
        held=_hold_rates(page)
        with page.expect_request('**/current-key-rate?*'):
            page.evaluate('resetAll()')
        # A fetch response is the event; no timer or invented new calculation.
        page.wait_for_function('window.testHeldRateCount === 1',timeout=5000)
        assert len(held)==1
        held.pop().fulfill(json={'rate':17.25,'date':'2026-12-03','live':False})
        assert page.evaluate('resetAll.rateRefresh')is True
        assert page.evaluate('({result:!!lastResult,idle:calcIdle(),rate:inputs.rate_start_pct})')=={
            'result':False,'idle':True,'rate':17.25}


@pytest.mark.parametrize('replacement',['calculate','project','reset'])
def test_late_reset_rate_cannot_rewrite_newer_page_inputs_or_a_result(monkeypatch,replacement):
    with launched(monkeypatch)as(page,_):
        page.wait_for_function("document.getElementById('telegramDoneBanner')!==null",timeout=90000)
        held=_hold_rates(page)
        with page.expect_request('**/current-key-rate?*'):
            page.evaluate('()=>{resetAll();window.oldResetRate=resetAll.rateRefresh}')
        page.wait_for_function('window.testHeldRateCount === 1',timeout=5000)
        assert len(held)==1
        if replacement=='calculate':
            page.evaluate("async()=>{inputs.rate_start_pct=9;rateStartPct.value=9;renderInputs();await calculate();window.newRateResult=lastResult}")
        elif replacement=='project':
            page.evaluate("()=>{const data=projectStorePayload().payload;data.inputs.rate_start_pct=9;applyProjectSnapshot(data)}")
        else:
            with page.expect_request('**/current-key-rate?*'):
                page.evaluate('resetAll();inputs.rate_start_pct=9;renderInputs()')
            page.wait_for_function('window.testHeldRateCount === 2',timeout=5000)
            assert len(held)==2
        held.pop(0).fulfill(json={'rate':17.25,'date':'2026-12-03','live':False})
        assert page.evaluate('oldResetRate')is False
        assert page.evaluate('inputs.rate_start_pct')==9
        if replacement=='calculate':
            assert page.evaluate('lastResult===newRateResult&&!!lastResult')
        else:
            assert page.evaluate('lastResult===null')
        if held:
            held.pop().fulfill(json={'rate':9,'date':'2026-12-03','live':False})
            page.evaluate('resetAll.rateRefresh')


def test_reset_rate_failure_keeps_the_explicit_fallback_without_a_calculation(monkeypatch):
    with launched(monkeypatch)as(page,_):
        page.wait_for_function("document.getElementById('telegramDoneBanner')!==null",timeout=90000)
        held=_hold_rates(page)
        with page.expect_request('**/current-key-rate?*'):
            page.evaluate('resetAll()')
        page.wait_for_function('window.testHeldRateCount === 1',timeout=5000)
        assert len(held)==1
        held.pop().abort()
        assert page.evaluate('resetAll.rateRefresh')is True
        assert page.evaluate('lastResult===null')
        assert 'используется сохранённое значение'in page.locator('#cbrRateStatus').inner_text()
