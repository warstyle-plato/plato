"""The native page negotiates, resumes and rejects malformed compact results."""
import base64
import gzip
import hashlib
import json
import random

import pytest
from playwright.sync_api import expect

import developaid_contract_wire as wire
from test_monitor_cumulative_controls import browser_page


@pytest.mark.parametrize('case',['resume','changed_format','changed_sha','corrupt_sha','invalid_root'])
def test_native_compact_transport_preserves_data_and_fails_closed(case):
    with browser_page(390)as(page,responses,errors):
        responses.data['transport_provenance']=''.join(random.Random(735).choices('abcdefghijklmnopqrstuvwxyz0123456789',k=600000))
        native={'ok':True,'register':responses.data}
        packed=wire.pack([] if case=='invalid_root'else native)
        raw=json.dumps(packed,ensure_ascii=False,separators=(',',':')).encode();compressed=gzip.compress(raw,mtime=0)
        calls=[];builds=[];failed=[]
        def handle(route):
            body=route.request.post_data_json
            assert body['wire_format']==wire.FORMAT
            if route.request.url.endswith('/build'):
                builds.append(body);return route.fulfill(json={'pending':False,'ticket':body['ticket'],'result_ready':True})
            calls.append(body);offset=body['offset']
            if case=='resume'and offset>0 and not failed:
                failed.append(offset);return route.abort('connectionfailed')
            data=compressed if body['accept_gzip']else raw
            version='future'if case=='changed_format'and offset>0 else wire.FORMAT
            route.fulfill(json={'pending':False,'ticket':body['ticket'],'result_part':{
                'offset':offset,'total_bytes':len(data),'encoding':'gzip'if body['accept_gzip']else'identity',
                'json_bytes':len(raw),'wire_format':version,'wire_sha256':('0'*64 if case=='corrupt_sha' or case=='changed_sha' and offset>0 else hashlib.sha256(raw).hexdigest()),
                'content_base64':base64.b64encode(data[offset:offset+256*1024]).decode()}})
        page.route('**/monitor/contracts/build',handle);page.route('**/monitor/contracts/result-part',handle)
        page.locator('#contractsTab').click()
        if case=='resume':
            try:
                expect(page.locator('#contractsRows tr.contract-row[data-contract-id]')).to_have_count(len(responses.data['rows']),timeout=15000)
            except AssertionError:
                raise AssertionError({'message':page.locator('#contractsMsg').inner_text(),'calls':[(c.get('offset'),c.get('wire_format'))for c in calls],'page_errors':errors})from None
            assert page.evaluate('contractRegister.transport_provenance')==responses.data['transport_provenance']
            assert failed and len(builds)==1 and len({b['ticket']for b in calls})==1
            assert page.evaluate('contractRegister.rows[0].physical_items[0].completed_quantity')==35
        else:
            expect(page.locator('#contractsMsg')).to_have_class('msg bad',timeout=15000)
            assert page.evaluate('contractRegister===null')and page.locator('#contractsRows tr.contract-row').count()==0
        assert not errors


def test_client_without_hash_capability_uses_legacy_server_format():
    with browser_page(390,init="Object.defineProperty(crypto,'subtle',{value:undefined,configurable:true})")as(page,responses,errors):
        calls=[]
        def build(route):
            calls.append(route.request.post_data_json);return responses(route)
        page.route('**/monitor/contracts/build',build)
        page.locator('#contractsTab').click()
        expect(page.locator('#contractsRows tr.contract-row[data-contract-id]')).to_have_count(2)
        assert calls[0]['wire_format']==''and not errors
