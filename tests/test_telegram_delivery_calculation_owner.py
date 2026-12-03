"""A confirmed older POST must not finish a newly recalculated model."""
import pytest

from test_telegram_calculation_completion import run


@pytest.mark.parametrize('new_result_settled', [False, True])
def test_old_confirmed_delivery_does_not_finish_a_new_calculation(new_result_settled):
    state = run("""
        const initial=calculate();requests[0].resolve(response(1));await initial;
        let reply;
        const nativeFetch=fetch;
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));reply=resolve})
          :nativeFetch(url,options);
        const delivery=sendTelegramResult();await flush();
        inputs.residential_storeys_typical=12;
        const latest=calculate();
        progress.push('Latest calculation');
    """ + ("requests[1].resolve(response(2));await latest;" if new_result_settled else '') + """
        reply({ok:true,json:async()=>({ok:true})});const outcome=await delivery;
        const after={calls:delivered.length,sent:telegramResultSent,
          finished:finished.length,progress:progress.at(-1)};
    """ + ('' if new_result_settled else "requests[1].resolve(response(2));await latest;") + """
        console.log(JSON.stringify({after,finalCalls:delivered.length,
          result:lastResult.summary.marker,recorded:sendTelegramResult.lastDelivery?.status,
          recordedTicket:sendTelegramResult.lastDelivery?.operation?.ticket,
          recordedMarker:sendTelegramResult.lastDelivery?.operation?.result?.summary?.marker,
          frozen:Object.isFrozen(sendTelegramResult.lastDelivery?.operation),
          current:outcome?.current}));
    """)
    assert state['after'] == {'calls': 1, 'sent': False, 'finished': 0,
                              'progress': 'Latest calculation'}
    assert state['finalCalls'] == 1
    assert state['result'] == 2
    assert state['recorded'] == 'confirmed'
    assert state['recordedTicket'] == state['recordedMarker'] == 1
    assert state['frozen'] is True
    assert state['current'] is False


@pytest.mark.parametrize('status', [403, 503])
def test_old_delivery_refusal_does_not_clear_newer_progress(status):
    state = run("""
        const initial=calculate();requests[0].resolve(response(1));await initial;
        let reply;
        const nativeFetch=fetch;
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));reply=resolve})
          :nativeFetch(url,options);
        const delivery=sendTelegramResult();await flush();
        inputs.residential_storeys_typical=12;const latest=calculate();
        progress.push('Latest calculation');
        reply({ok:false,status:STATUS,json:async()=>({detail:'Synthetic refusal'})});
        const outcome=await delivery;
        const after={sent:telegramResultSent,finished:finished.length,
          progress:progress.at(-1),error:error.textContent};
        requests[1].resolve(response(2));await latest;
        console.log(JSON.stringify({after,calls:delivered.length,current:outcome?.current,
          confirmed:outcome?.confirmed,status:outcome?.status}));
    """.replace('STATUS', str(status)))
    assert state['after'] == {'sent': False, 'finished': 0,
                              'progress': 'Latest calculation', 'error': ''}
    assert state['calls'] == 1
    assert state['current'] is state['confirmed'] is False
    assert state['status'] == ('failed' if status == 403 else 'unknown')


@pytest.mark.parametrize('caller', ['submitTelegramEditedResult()', "telegramRecalculateAndFinish('report')"])
def test_actual_delivery_caller_does_not_replace_newer_progress_with_old_terminal(caller):
    state = run("""
        let reply;
        const nativeFetch=fetch;
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));reply=resolve})
          :nativeFetch(url,options);
        const action=CALL;await flush();
        requests[0].resolve(response(1));await flush();
        inputs.residential_storeys_typical=12;const latest=calculate();
        progress.push('Latest calculation');
        reply({ok:true,json:async()=>({ok:true})});await action;
        const after={calls:delivered.length,sent:telegramResultSent,finished:finished.length,
          progress:progress.at(-1),error:error.textContent,status:status.innerHTML};
        requests[1].resolve(response(2));await latest;
        console.log(JSON.stringify(after));
    """.replace('CALL', caller))
    assert state == {'calls': 1, 'sent': False, 'finished': 0,
                     'progress': 'Latest calculation', 'error': '', 'status': ''}


def test_unknown_older_delivery_is_not_automatically_retried_for_newer_model():
    state = run("""
        const initial=calculate();requests[0].resolve(response(1));await initial;
        let reply;
        const nativeFetch=fetch;
        fetch=(url,options)=>url==='/telegram/result'
          ?new Promise(resolve=>{delivered.push(JSON.parse(options.body));reply=resolve})
          :nativeFetch(url,options);
        const delivery=sendTelegramResult();await flush();
        inputs.residential_storeys_typical=12;const latest=calculate();
        reply({ok:false,status:503,json:async()=>({detail:'Synthetic unknown'})});
        const oldOutcome=await delivery;
        requests[1].resolve(response(2));await latest;
        await sendTelegramResult();
        const automatic=delivered.length;
        telegramEditSubmitting=true;
        fetch=(url,options)=>{delivered.push(JSON.parse(options.body));return Promise.resolve({ok:true,json:async()=>({ok:true})})};
        const explicit=await sendTelegramResult();
        console.log(JSON.stringify({automatic,calls:delivered.length,finished:finished.length,
          oldStatus:oldOutcome.status,oldConfirmed:oldOutcome.confirmed,
          current:explicit.current,sent:telegramResultSent}));
    """)
    assert state == {'automatic': 1, 'calls': 2, 'finished': 1,
                     'oldStatus': 'unknown', 'oldConfirmed': False,
                     'current': True, 'sent': True}


@pytest.mark.parametrize('settled_runs', [1, 2])
def test_a_new_calculation_before_first_post_is_followed_without_posting_old_result(settled_runs):
    state = run("""
        for(let index=0;index<SETTLED;index++){
          const initial=calculate();requests[index].resolve(response(index+1));await initial;
        }
        const delivery=sendTelegramResult();
        inputs.residential_storeys_typical=12;
        const latest=calculate();await flush();
        const before={calls:delivered.length,waiting:!!sendTelegramResult.waiting};
        requests[SETTLED].resolve(response(SETTLED+1));await latest;await delivery;
        console.log(JSON.stringify({before,calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,profit:delivered[0]?.summary?.net_profit_mln,
          ticket:sendTelegramResult.lastDelivery?.operation?.ticket}));
    """.replace('SETTLED', str(settled_runs)))
    assert state == {'before': {'calls': 0, 'waiting': True}, 'calls': 1,
                     'finished': 1, 'sent': True, 'profit': settled_runs+1, 'ticket': settled_runs+1}


def test_reset_before_first_post_releases_only_the_owned_waiter():
    state = run("""
        const owner=telegramResultContext();
        const initial=calculate();requests[0].resolve(response(1));await initial;
        const delivery=sendTelegramResult(owner);
        resetRun++;
        await delivery;
        console.log(JSON.stringify({calls:delivered.length,finished:finished.length,
          sent:telegramResultSent,waiting:!!sendTelegramResult.waiting,
          listeners:calculationCompletion().waiters.size}));
    """)
    assert state == {'calls': 0, 'finished': 0, 'sent': False,
                     'waiting': False, 'listeners': 0}
