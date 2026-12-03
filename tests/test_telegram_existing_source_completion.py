"""First delivery waits for the native source work already started by rendering."""
import json

import page_blocks
import pytest

from test_telegram_calculation_completion import PRELUDE


SOURCE_PRELUDE = r"""
let sitePositionRun={key:'',state:'',error:'',count:0};
function sitePositionNumbers(){return [inputs._cadastral_query||'77:01:0000001:1']}
function cloneValue(value){return JSON.parse(JSON.stringify(value))}
function renderCadastralPreview(){}
function runTelegramLaunch(){}
runTelegramLaunch.generation=1;
let sources=[],replies=[];
const originalFetch=fetch;
fetch=(url,options)=>{
 if(url==='/cadastral/analyze')return new Promise(resolve=>sources.push({resolve}));
 if(url==='/telegram/result')return new Promise(resolve=>{
  delivered.push(JSON.parse(options.body));replies.push(resolve)});
 return originalFetch(url,options);
};
function sourceResponse(number='77:01:0000001:1'){
 return {ok:true,text:async()=>JSON.stringify({recognized:[number],territory:{}})};
}
function deliveryResponse(){return {ok:true,json:async()=>({ok:true})}}
"""


def run(body):
    stdout, _ = page_blocks.run(PRELUDE + SOURCE_PRELUDE, """
      (async()=>{
    """ + body + """
      })().catch(error=>{console.error(error);process.exit(1)});
    """)
    return json.loads(stdout)


@pytest.mark.parametrize('source_starts_in_render', [True, False])
def test_existing_source_completion_precedes_the_only_first_post(source_starts_in_render):
    state = run("""
      let source;
    """ + ("renderResult=()=>{if(calcRun===1)source=resolveSitePosition()};"
           if source_starts_in_render else '') + """
      const owner=telegramResultContext();
      const first=calculate();requests[0].resolve(response(1));await first;
      const delivery=sendTelegramResult(owner);
    """ + ('' if source_starts_in_render else 'source=resolveSitePosition();') + """
      await flush();await sendTelegramResult(owner);
      const before={posts:delivered.length,calculations:calcRun,waiting:!!sendTelegramResult.waiting};
      sources[0].resolve(sourceResponse());await source;await flush();
      const middle={posts:delivered.length,calculations:calcRun,waiting:!!sendTelegramResult.waiting};
      requests[1].resolve(response(2));await flush();
      replies[0](deliveryResponse());await delivery;
      console.log(JSON.stringify({before,middle,posts:delivered.length,
        sent:telegramResultSent,finished:finished.length,
        deliveredTicket:sendTelegramResult.lastDelivery.operation.ticket,
        profit:delivered[0].summary.net_profit_mln,
        completionCleared:sitePositionRun.completion===null,
        sourceCount:sources.length}));
    """)
    assert state == {
        'before': {'posts': 0, 'calculations': 1, 'waiting': True},
        'middle': {'posts': 0, 'calculations': 2, 'waiting': True},
        'posts': 1, 'sent': True, 'finished': 1, 'deliveredTicket': 2, 'profit': 2,
        'completionCleared': True, 'sourceCount': 1,
    }


@pytest.mark.parametrize('change', ['resetRun++', "inputs._manual_tep_import={project_name:'Replacement'}",
                                  'runTelegramLaunch.generation++'])
@pytest.mark.parametrize('old_first', [True, False])
def test_old_source_settlement_cannot_release_or_publish_the_new_owner(change, old_first):
    state = run("""
      const first=calculate();requests[0].resolve(response(1));await first;
      const oldSource=resolveSitePosition(),oldRun=sitePositionRun;
      const oldOwner=telegramResultContext(),oldDelivery=sendTelegramResult(oldOwner);
      await flush();
    """ + change + ";" + """
      inputs._cadastral_query='77:01:0000001:2';
      const newSource=resolveSitePosition(),newRun=sitePositionRun;
      const newOwner=telegramResultContext(),newDelivery=sendTelegramResult(newOwner);
      await flush();
    """ + ("sources[0].resolve(sourceResponse());await oldSource;await oldDelivery;" if old_first else '') + """
      const before={posts:delivered.length,owned:sendTelegramResult.waiting.context===newOwner,
        currentRun:sitePositionRun===newRun,sourcePending:!!newRun.completion};
      sources[1].resolve(sourceResponse('77:01:0000001:2'));await newSource;await flush();
      requests[1].resolve(response(2));await flush();
      replies[0](deliveryResponse());await newDelivery;
    """ + ('' if old_first else 'sources[0].resolve(sourceResponse());await oldSource;await oldDelivery;') + """
      console.log(JSON.stringify({before,posts:delivered.length,finished:finished.length,
        sent:telegramResultSent,calculations:calcRun,currentRun:sitePositionRun===newRun,
        oldCompletionCleared:oldRun.completion===null,newCompletionCleared:newRun.completion===null,
        recognized:inputs._cadastral_analysis.recognized,waiting:!!sendTelegramResult.waiting}));
    """)
    assert state == {
        'before': {'posts': 0, 'owned': True, 'currentRun': True, 'sourcePending': True},
        'posts': 1, 'finished': 1, 'sent': True, 'calculations': 2, 'currentRun': True,
        'oldCompletionCleared': True, 'newCompletionCleared': True,
        'recognized': ['77:01:0000001:2'], 'waiting': False,
    }


def test_source_failure_settles_then_the_existing_calculation_policy_runs_once():
    state = run("""
      const first=calculate();requests[0].resolve(response(1));await first;
      const source=resolveSitePosition();const delivery=sendTelegramResult();await flush();
      sources[0].resolve({ok:false,status:503,text:async()=>JSON.stringify({detail:'Synthetic source refusal'})});
      await source;await flush();
      const before={posts:delivered.length,calculations:calcRun,source:sitePositionRun.state,
        error:sitePositionRun.error,sourcePending:!!sitePositionRun.completion};
      requests[1].resolve(response(2));await flush();replies[0](deliveryResponse());await delivery;
      console.log(JSON.stringify({before,posts:delivered.length,finished:finished.length,
        sent:telegramResultSent,sourceCount:sources.length}));
    """)
    assert state['before'] == {'posts': 0, 'calculations': 2, 'source': 'error',
                               'error': 'разбор кадастра ответил 503: Synthetic source refusal',
                               'sourcePending': False}
    assert state['posts'] == state['finished'] == state['sourceCount'] == 1
    assert state['sent'] is True


@pytest.mark.parametrize('change', ["inputs._manual_tep_import={project_name:'Replacement'}",
                                  'runTelegramLaunch.generation++'])
@pytest.mark.parametrize('old_first', [True, False])
def test_same_cadastre_new_owner_can_replace_the_old_source_wait(change, old_first):
    state = run("""
      const first=calculate();requests[0].resolve(response(1));await first;
      const oldSource=resolveSitePosition(),oldRun=sitePositionRun;
      const oldDelivery=sendTelegramResult();await flush();
    """ + change + ";" + """
      const owner=telegramResultContext();
      const newSource=resolveSitePosition(),newRun=sitePositionRun;
      const newDelivery=sendTelegramResult(owner);await flush();
      const before={sources:sources.length,replaced:newRun!==oldRun,
        owned:sendTelegramResult.waiting?.context===owner,posts:delivered.length};
      if(sources.length!==2){console.log(JSON.stringify({before}));return}
    """ + ('sources[0].resolve(sourceResponse());await oldSource;await oldDelivery;' if old_first else '') + """
      const ownsAfterOld={currentRun:sitePositionRun===newRun,sourcePending:!!newRun.completion,
        waiting:sendTelegramResult.waiting?.context===owner};
      sources[1].resolve(sourceResponse());await newSource;await flush();
      requests[1].resolve(response(2));await flush();replies[0](deliveryResponse());await newDelivery;
    """ + ('' if old_first else 'sources[0].resolve(sourceResponse());await oldSource;await oldDelivery;') + """
      console.log(JSON.stringify({before,ownsAfterOld,posts:delivered.length,finished:finished.length,
        calculations:calcRun,sent:telegramResultSent,currentRun:sitePositionRun===newRun,
        waiting:!!sendTelegramResult.waiting}));
    """)
    assert state == {
        'before': {'sources': 2, 'replaced': True, 'owned': True, 'posts': 0},
        'ownsAfterOld': {'currentRun': True, 'sourcePending': True, 'waiting': True},
        'posts': 1, 'finished': 1, 'calculations': 2, 'sent': True,
        'currentRun': True, 'waiting': False,
    }


def test_same_owner_render_and_derived_result_changes_keep_one_source_request():
    state = run("""
      const first=calculate();requests[0].resolve(response(1));await first;
      const source=resolveSitePosition(),run=sitePositionRun;
      await resolveSitePosition();await resolveSitePosition();
      const pending=sources.length;
      sources[0].resolve(sourceResponse());await source;await flush();
      requests[1].resolve(response(2));await flush();
      inputs._cadastral_analysis={recognized:['77:01:0000001:1'],territory:{derived:true}};
      await resolveSitePosition();
      telegramFinishing=true;
      await resolveSitePosition();
      console.log(JSON.stringify({pending,sources:sources.length,sameRun:sitePositionRun===run,
        calculations:calcRun,posts:delivered.length,sourcePending:!!run.completion}));
    """)
    assert state == {'pending': 1, 'sources': 1, 'sameRun': True,
                     'calculations': 2, 'posts': 0, 'sourcePending': False}
