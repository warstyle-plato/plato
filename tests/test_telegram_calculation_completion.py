"""Telegram delivery follows the latest native calculation, without a retry."""
import json

import page_blocks
import pytest


PRELUDE = r"""
let inputs={_manual_tep_import:{project_name:'Synthetic'}},tep={},rates={};
let phasing={enabled:false},phaseBundle=null,lastResult=null,reportView='all';
let calcRun=0,calcSettled=0,resetRun=0;
let telegramSession='synthetic',telegramResultSent=false,telegramMode='',telegramEditSubmitting=false;
let telegramQualificationSession='',cadastralAnalysis=null;
let telegramFinishing=false;
let projectsAdminKey='',accessUseFree=false;
function activeSession(){return 'synthetic'}
let delivered=[],finished=[],progress=[],requests=[],notices=[],renders=[];
const status={innerHTML:''},error={textContent:'',remove(){}};
const document={querySelectorAll:()=>[],getElementById:id=>id==='glavapuStatus'?status:id==='telegramResultError'?error:null};
const window={};
function syncOfficeClasses(){return []} function updateRateScenarioLabels(){}
function renderCalcLocked(){} async function calcRefusal(){return 'Synthetic access denied'}
function generateRateCurve(){} function repairParkingFromGlavapu(){}
function normalizeSocialObjectDates(){} function calcNeedsLogin(){return false}
function calcRequestInputs(){return {...inputs}}
function renderAccessLine(){} function adoptEngineDerivedTep(){}
function applyInputMigrations(){} function renderResult(){renders.push(lastResult.summary.marker)}
function renderPhaseReportControls(){} function renderPhaseFinancing(){}
function renderPhaseObjects(){} function persistLocalSilently(){}
function partialTepMode(){return false}
function partialTepGuardSurfaces(){}
function withoutHousing(){return false} function tepSourceLabel(){return 'Synthetic'}
function parkingProvisionText(){return ''} function telegramParkingByKind(){return {}}
function irrEquityNa(){return ''} function currentPdfReportPayload(){return {}}
function serverDetail(x){return x?.detail||''} function escapeHtml(x){return String(x)}
function telegramProgress(x){progress.push(x)} function finishTelegramSession(x){finished.push(x)}
function showTelegramResendButton(){}
function openTab(){}
function fetch(url,options){
 if(url==='/telegram/result'){delivered.push(JSON.parse(options.body));return Promise.resolve({ok:true,json:async()=>({ok:true})})}
 return new Promise(resolve=>requests.push({resolve,url,body:JSON.parse(options.body)}));
}
function response(marker){return {ok:true,json:async()=>({summary:{marker,net_profit:marker*1000000},report:{financing:{}}})}}
async function flush(){for(let n=0;n<20;n++)await Promise.resolve()}
"""


def run(body):
    return json.loads(page_blocks.run(PRELUDE, """
        (async()=>{
    """ + body + """
        })().catch(e=>{console.error(e);process.exit(1)});
    """)[0])


def test_superseded_native_calculation_waits_for_the_current_result_before_delivery():
    state = run("""
        const first=calculate();const latest=calculate();
        requests[0].resolve(response(1));await first;
        let deliverySettled=false;
        const delivery=sendTelegramResult().then(()=>deliverySettled=true);
        await flush();
        const waiting={calls:delivered.length,settled:deliverySettled};
        requests[1].resolve(response(2));await latest;await delivery;
        console.log(JSON.stringify({waiting,calls:delivered.length,
          profit:delivered[0]?.summary?.net_profit_mln,finished:finished.length,
          sent:telegramResultSent,renders}));
    """)
    assert state['waiting'] == {'calls': 0, 'settled': False}
    assert state['calls'] == state['finished'] == 1
    assert state['profit'] == 2
    assert state['sent'] is True
    assert state['renders'] == [2]


def test_three_overlapping_calculations_and_repeated_send_deliver_the_latest_once():
    state = run("""
        const first=calculate(),second=calculate();
        requests[0].resolve(response(1));await first;
        const delivery=sendTelegramResult();
        await flush();
        const third=calculate();
        requests[1].resolve(response(2));await second;
        await sendTelegramResult();await flush();
        const before=delivered.length;
        requests[2].resolve(response(3));await third;await delivery;
        console.log(JSON.stringify({before,calls:delivered.length,
          profit:delivered[0]?.summary?.net_profit_mln,finished:finished.length,renders}));
    """)
    assert state == {'before': 0, 'calls': 1, 'profit': 3, 'finished': 1, 'renders': [3]}


@pytest.mark.parametrize('change', [
    'resetRun++', "telegramSession='replacement'",
    "inputs._manual_tep_import={project_name:'Replacement'}",
    "inputs._cadastral_query='77:01:0000001:99'",
    "telegramQualificationSession='replacement'",
    'telegramFinishing=true',
])
def test_waiting_delivery_does_not_publish_a_replaced_source_or_launch(change):
    state = run("""
        const owner=telegramResultContext();
        const calculation=calculate();const delivery=sendTelegramResult(owner);
        await flush();
    """ + change + ";" + """
        progress.push('New project is calculating');
        requests[0].resolve(response(2));await calculation;await delivery;
        console.log(JSON.stringify({calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,progress}));
    """)
    assert state == {'calls': 0, 'finished': 0, 'sent': False,
                     'progress': ['New project is calculating']}


@pytest.mark.parametrize('failure', ['refusal', 'network'])
def test_current_failure_reports_an_error_without_sending_an_old_result(failure):
    state = run("""
        const previous=calculate();requests[0].resolve(response(1));await previous;
        const first=calculate(),latest=calculate();
        requests[1].resolve(response(2));await first;
        const delivery=sendTelegramResult();await flush();
    """ + ("requests[2].resolve({ok:false,status:403,json:async()=>({detail:'Synthetic access denied'})});await latest;"
           if failure == 'refusal' else
           "requests[2].resolve({ok:true,json:async()=>{throw new Error('Synthetic network')}});await latest.catch(()=>{});") + """
        await delivery;
        console.log(JSON.stringify({calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,progress,error:error.textContent,status:status.innerHTML}));
    """)
    assert state['calls'] == state['finished'] == 0
    assert state['sent'] is False
    assert state['progress'][-1] == ''
    assert 'Расчёт не получен' in state['error']
    assert 'import-error' in state['status']


def test_missing_result_is_visible_instead_of_a_silent_calculating_state():
    state = run("""
        progress.push('Считаю…');await sendTelegramResult();
        console.log(JSON.stringify({calls:delivered.length,progress,error:error.textContent}));
    """)
    assert state['calls'] == 0
    assert state['progress'][-1] == ''
    assert 'Расчёт не получен' in state['error']


def test_a_refused_early_calculation_cannot_reuse_the_previous_completed_result():
    state = run("""
        const previous=calculate();requests[0].resolve(response(1));await previous;
        const owner=telegramResultContext();
        calcNeedsLogin=()=>true;
        await calculate();await sendTelegramResult(owner);
        console.log(JSON.stringify({calls:delivered.length,error:error.textContent}));
    """)
    assert state['calls'] == 0
    assert 'Расчёт не получен' in state['error']


def test_late_delivery_reply_cannot_finish_a_replacement_project():
    state = run("""
        const calculation=calculate();requests[0].resolve(response(1));await calculation;
        let reply;
        fetch=(url,options)=>new Promise(resolve=>{delivered.push(JSON.parse(options.body));reply=resolve});
        const delivery=sendTelegramResult();await flush();
        resetRun++;progress.push('Replacement project');
        reply({ok:true,json:async()=>({ok:true})});await delivery;
        console.log(JSON.stringify({calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,progress:progress.at(-1)}));
    """)
    assert state == {'calls': 1, 'finished': 0, 'sent': False, 'progress': 'Replacement project'}


def test_a_late_session_response_cannot_overwrite_the_new_launch():
    extra = """
        let telegramCad='',telegramCalcOverrides={},telegramOverridesReviewRequired=false;
        let sessions=[],edits=0;
        async function loadTelegramSessionData(){return new Promise(resolve=>sessions.push(resolve))}
        function renderInputs(){} function renderTep(){} function renderPhasing(){}
        function syncProjectClassSelector(){} function syncProjectKindSelector(){}
        function applyTelegramCalcOverrides(){} function openTab(){}
        function setupTelegramEditSubmit(){edits++}
        calculate=async()=>{};
        telegramMode='edit';
    """
    stdout, _ = page_blocks.run(PRELUDE+extra, """
        (async()=>{
         const old=runTelegramLaunch(),latest=runTelegramLaunch();
         sessions[1]({overrides_review_required:false,calc_overrides:{marker:'latest'}});
         await latest;
         sessions[0]({overrides_review_required:false,calc_overrides:{marker:'old'}});
         await old;
         console.log(JSON.stringify({overrides:telegramCalcOverrides,edits,generation:runTelegramLaunch.generation}));
        })().catch(e=>{console.error(e);process.exit(1)});
    """)
    assert json.loads(stdout) == {'overrides': {'marker': 'latest'}, 'edits': 1, 'generation': 2}


def test_a_new_launch_waits_for_the_old_delivery_without_losing_its_own_send():
    state = run("""
        const oldCalc=calculate();requests[0].resolve(response(1));await oldCalc;
        const replies=[];
        const nativeFetch=fetch;
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));replies.push(resolve)})
          :nativeFetch(url,options);
        const oldSend=sendTelegramResult();await flush();
        resetRun++;inputs._manual_tep_import={project_name:'Replacement'};
        const latestCalc=calculate();requests[1].resolve(response(2));await latestCalc;
        const latestSend=sendTelegramResult();await flush();
        const before=delivered.length;
        replies[0]({ok:true,json:async()=>({ok:true})});await oldSend;await flush();
        if(replies[1])replies[1]({ok:true,json:async()=>({ok:true})});
        await latestSend;
        console.log(JSON.stringify({before,calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,latest:delivered[1]?.summary?.project_name}));
    """)
    assert state == {'before': 1, 'calls': 2, 'finished': 1, 'sent': True, 'latest': 'Replacement'}


@pytest.mark.parametrize('newest_first', [False, True])
def test_distinct_launch_replaces_the_waiting_owner_without_losing_delivery(newest_first):
    state = run("""
        const oldOwner=telegramResultContext();
        const oldCalc=calculate(),oldSend=sendTelegramResult(oldOwner);
        await flush();
        resetRun++;inputs._manual_tep_import={project_name:'Replacement'};
        const newOwner=telegramResultContext();
        const latestCalc=calculate(),latestSend=sendTelegramResult(newOwner);
        await flush();
        const before={calls:delivered.length,waiting:!!sendTelegramResult.waiting};
        await sendTelegramResult(newOwner);await flush();
    """ + ("""
        requests[1].resolve(response(2));await latestCalc;await oldSend;await latestSend;
        requests[0].resolve(response(1));await oldCalc;
    """ if newest_first else """
        requests[0].resolve(response(1));await oldCalc;await flush();
        const oldSettledCalls=delivered.length;
        requests[1].resolve(response(2));await latestCalc;await oldSend;await latestSend;
        if(oldSettledCalls!==0)throw new Error('Obsolete calculation sent a result');
    """) + """
        console.log(JSON.stringify({before,calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,latest:delivered[0]?.summary?.project_name,
          profit:delivered[0]?.summary?.net_profit_mln,waiting:!!sendTelegramResult.waiting}));
    """)
    assert state == {'before': {'calls': 0, 'waiting': True}, 'calls': 1,
                     'finished': 1, 'sent': True, 'latest': 'Replacement',
                     'profit': 2, 'waiting': False}


def test_obsolete_calculation_cannot_clear_the_new_delivery_capsule():
    state = run("""
        const oldOwner=telegramResultContext();
        const oldCalc=calculate(),oldSend=sendTelegramResult(oldOwner);await flush();
        resetRun++;inputs._manual_tep_import={project_name:'Replacement'};
        const newOwner=telegramResultContext();
        const latestCalc=calculate(),latestSend=sendTelegramResult(newOwner);await flush();
        let reply;
        const nativeFetch=fetch;
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));reply=resolve})
          :nativeFetch(url,options);
        requests[1].resolve(response(2));await latestCalc;await oldSend;await flush();
        const completion=sendTelegramResult.completion;
        const owner=sendTelegramResult.pendingContext;
        requests[0].resolve(response(1));await oldCalc;await flush();
        const retained={pending:sendTelegramResult.pending,
          sameCompletion:completion===sendTelegramResult.completion,
          sameOwner:owner===sendTelegramResult.pendingContext,calls:delivered.length};
        const duplicate=sendTelegramResult(newOwner);await flush();
        if(reply)reply({ok:true,json:async()=>({ok:true})});
        await latestSend;await duplicate;
        console.log(JSON.stringify({retained,calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,pending:sendTelegramResult.pending}));
    """)
    assert state == {'retained': {'pending': True, 'sameCompletion': True,
                                 'sameOwner': True, 'calls': 1},
                     'calls': 1, 'finished': 1, 'sent': True, 'pending': False}


def test_new_launch_keeps_its_calculation_wait_after_the_old_post_finishes():
    state = run("""
        const oldCalc=calculate();requests[0].resolve(response(1));await oldCalc;
        const nativeFetch=fetch,replies=[];
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));replies.push(resolve)})
          :nativeFetch(url,options);
        const oldSend=sendTelegramResult();await flush();
        resetRun++;inputs._manual_tep_import={project_name:'Replacement'};
        const owner=telegramResultContext();
        const latestCalc=calculate(),latestSend=sendTelegramResult(owner);await flush();
        replies[0]({ok:true,json:async()=>({ok:true})});await oldSend;await flush();
        const between={calls:delivered.length,pending:sendTelegramResult.pending,
                       waiting:!!sendTelegramResult.waiting};
        await sendTelegramResult(owner);await flush();
        requests[1].resolve(response(2));await latestCalc;await flush();
        replies[1]({ok:true,json:async()=>({ok:true})});await latestSend;
        console.log(JSON.stringify({between,calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,latest:delivered[1].summary.project_name}));
    """)
    assert state == {'between': {'calls': 1, 'pending': False, 'waiting': True},
                     'calls': 2, 'finished': 1, 'sent': True, 'latest': 'Replacement'}
