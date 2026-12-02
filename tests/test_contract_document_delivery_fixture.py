"""The display-fixture adapter cannot conceal wrong routes, owners or replays."""
import base64
import hashlib
import json
from types import SimpleNamespace

import pytest
from tests.contract_card_transport_fixture import CardProtocolFixture, ADMISSIONS, EXPORTS

ID='a'*64;TICKET='1'*32


class Page:
    def __init__(self):self.routes=[]
    def route(self,pattern,handler,**kwargs):self.routes.append((pattern,handler,kwargs))


class Route:
    def __init__(self,path,body):
        self.request=SimpleNamespace(url='http://synthetic'+path,post_data_json=body)
        self.replies=[]
    def fulfill(self,**kwargs):self.replies.append(kwargs)
    def abort(self,*args):self.replies.append(('abort',args))


def native(**extra):return dict(ok=True,contract_id=ID,documents=[],plan={},fact={},control={},comparison={},**extra)


def test_closed_aliases_preserve_old_registrations_and_real_request_records():
    page=Page();adapter=CardProtocolFixture(page)
    seen=[]
    def handler(route):
        seen.append((route.request.url,dict(route.request.post_data_json)))
        route.fulfill(json=native())
    page.route('**/monitor/contracts/documents',handler,times=1)
    assert [row[0]for row in page.routes]==['**/monitor/contracts/card-v1/result-part','**/monitor/contracts/documents','**/monitor/contracts/card-v1/documents']
    assert page.routes[-1][2]=={'times':1}
    body={'ticket':TICKET,'contract_id':ID};route=Route('/monitor/contracts/card-v1/documents',body)
    page.routes[-1][1](route)
    assert seen==[(route.request.url,body)] and adapter.records==[('/monitor/contracts/card-v1/documents',body)]
    part=Route('/monitor/contracts/card-v1/result-part',{'ticket':TICKET,'offset':0})
    adapter.part(part);value=part.replies[-1]['json']['result_part'];raw=base64.b64decode(value['content_base64'])
    assert value['json_sha256']==hashlib.sha256(raw).hexdigest() and json.loads(raw)==native()
    assert len(seen)==1 and len(adapter.records)==2


def test_unknown_pattern_is_not_aliased_and_known_glob_expands_closed_names():
    page=Page();CardProtocolFixture(page)
    page.route('**/monitor/contracts/*',lambda route:None)
    assert len(page.routes)==2
    page.route('**/monitor/contracts/document*',lambda route:None)
    assert set(row[0]for row in page.routes[3:])=={'**/monitor/contracts/card-v1/'+n for n in ADMISSIONS if n.startswith('document')}
    assert not any(row[0]=='**/monitor/contracts/card-v1/document*'for row in page.routes)


@pytest.mark.parametrize('bad',[{'ok':True,'plan':[]}, {'ok':'yes'}, {'ok':True,'contract_id':'b'*64,'documents':[]},
                                  {'pending':'no'}, {'pending':False,'ticket':'2'*32}, None])
def test_malformed_owner_or_ticket_is_never_repaired(bad):
    page=Page();CardProtocolFixture(page,partial_display_defaults={'contract_id':ID,'documents':[]})
    page.route('**/monitor/contracts/documents',lambda route:route.fulfill(json=bad))
    with pytest.raises((AssertionError,ValueError)):
        page.routes[-1][1](Route('/monitor/contracts/card-v1/documents',{'ticket':TICKET,'contract_id':ID}))


def test_partial_defaults_are_fixture_owned_and_do_not_replace_existing_wrong_owner():
    page=Page();CardProtocolFixture(page,partial_display_defaults={'contract_id':ID,'documents':[]})
    page.route('**/monitor/contracts/documents',lambda route:route.fulfill(json={
        'ok':True,'contract_id':'b'*64,'plan':{},'fact':{},'control':{},'comparison':{}}))
    with pytest.raises(AssertionError,match='Wrong fixture-owned'):
        page.routes[-1][1](Route('/monitor/contracts/card-v1/documents',{'ticket':TICKET,'contract_id':'b'*64}))


def test_duplicate_mutation_admissions_are_observable_and_not_deduplicated():
    page=Page();adapter=CardProtocolFixture(page);calls=[]
    def handler(route):calls.append(route.request.url);route.fulfill(json=native())
    page.route('**/monitor/contracts/document-remove',handler)
    for _ in range(2):
        page.routes[-1][1](Route('/monitor/contracts/card-v1/document-remove',{'ticket':TICKET,'contract_id':ID}))
    assert len(calls)==len(adapter.records)==2


@pytest.mark.parametrize('response',[{'status':403,'json':{'detail':'Denied'}},{'json':{'pending':True,'ticket':TICKET}}])
def test_error_or_pending_is_not_invented_as_completed(response):
    page=Page();adapter=CardProtocolFixture(page)
    page.route('**/monitor/contracts/documents',lambda route:route.fulfill(**response))
    route=Route('/monitor/contracts/card-v1/documents',{'ticket':TICKET,'contract_id':ID})
    page.routes[-1][1](route)
    assert route.replies==[response] and not adapter.results
    with pytest.raises(AssertionError,match='Unknown card fixture'):
        adapter.part(Route('/monitor/contracts/card-v1/result-part',{'ticket':TICKET,'offset':0}))


def test_partial_display_constructor_is_explicit_and_never_repairs_existing_types():
    from tests.contract_card_transport_fixture import partial_display_card
    value={'ok':True,'gpr':{'fixture_only':'source-view'}}
    result=partial_display_card(value,expected_contract_id=ID)
    assert result==dict(value,contract_id=ID,documents=[],plan={},fact={},control={},comparison={})
    assert value=={'ok':True,'gpr':{'fixture_only':'source-view'}}
    for wrong in [dict(value,contract_id='b'*64),dict(value,plan=[]),dict(value,documents=None)]:
        with pytest.raises((AssertionError,ValueError)):
            partial_display_card(wrong,expected_contract_id=ID)


def test_actual_nonobject_request_json_is_recorded_unchanged_before_refusal():
    for value in ([],False,None):
        page=Page();adapter=CardProtocolFixture(page)
        with pytest.raises(AssertionError,match='request root'):
            adapter.record(Route('/monitor/contracts/card-v1/documents',value))
        assert adapter.records==[('/monitor/contracts/card-v1/documents',value)]


def test_direct_malformed_response_bypasses_no_constructor_and_is_refused():
    page=Page();CardProtocolFixture(page)
    page.route('**/monitor/contracts/documents',lambda route:route.fulfill(json={'ok':True,'contract_id':ID,'documents':[]}))
    with pytest.raises(ValueError):
        page.routes[-1][1](Route('/monitor/contracts/card-v1/documents',{'ticket':TICKET,'contract_id':ID}))


def test_handler_internal_typeerror_is_not_caught_and_replayed():
    page = Page(); adapter = CardProtocolFixture(page); calls = []
    def handler(route, request):
        calls.append((route, request))
        raise TypeError('Synthetic original handler failure')
    page.route('**/monitor/contracts/document-remove', handler)
    route = Route('/monitor/contracts/card-v1/document-remove', {'ticket': TICKET})
    with pytest.raises(TypeError, match='original handler failure'):
        page.routes[-1][1](route, route.request)
    assert len(calls) == len(adapter.records) == 1
    assert calls[0][1] is route.request


def test_real_playwright_request_argument_cannot_replace_the_captured_handler():
    from tests.test_monitor_cumulative_controls import browser_page
    with browser_page(390) as (page, _, errors):
        seen, baseline = [], []
        def original(route, request):
            seen.append((request.url, request.post_data_json))
            route.fulfill(json=native())
        # Negative control is the actual old callback shape. Playwright supplies
        # Request into its second positional default, replacing the function.
        def broken(route, handler=original):
            baseline.append(type(handler).__name__)
            route.fulfill(json={'overwritten': not callable(handler)})
        page.route('**/fixture-old-callback', broken)
        old = page.evaluate("async()=> (await fetch('/fixture-old-callback')).json()")
        assert old == {'overwritten': True} and baseline == ['Request']
        adapter = CardProtocolFixture(page)
        page.route('**/monitor/contracts/documents', original)
        body = {'ticket': TICKET, 'contract_id': ID}
        response = page.evaluate("async body => (await fetch('/monitor/contracts/card-v1/documents', {method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)})).json()", body)
        assert response == {'pending': False, 'result_ready': True, 'ticket': TICKET}
        assert len(seen) == 1 and seen[0][1] == body
        assert adapter.records[-1] == ('/monitor/contracts/card-v1/documents', body)
        assert not errors
