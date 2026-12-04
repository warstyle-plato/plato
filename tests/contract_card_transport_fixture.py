"""TEST ONLY: explicit native-card transport for old synthetic display fixtures.

This adapts fixture route registrations, never product requests or validation.
Every actual URL/body is retained, and parts never invoke a mutation handler.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import inspect
import json
from urllib.parse import urlparse

import developaid_contract_document_delivery as delivery

ADMISSIONS = ('documents','document-upload','document-links','document-confirm','document-remove','gpr-change')
EXPORTS = ('gpr.xlsx','comparison.xlsx')
OLD_PREFIX = '**/monitor/contracts/'
NEW_PREFIX = '**/monitor/contracts/card-v1/'


class CardProtocolFixture:
    def __init__(self, page, *, partial_display_defaults=None):
        self.page = page
        self.original_route = page.route
        self.records = []
        self.results = {}
        self.partial_display_defaults = copy.deepcopy(partial_display_defaults)
        if partial_display_defaults is not None:
            assert set(partial_display_defaults) == {'contract_id','documents'}
            assert isinstance(partial_display_defaults['contract_id'],str)
            assert isinstance(partial_display_defaults['documents'],list)
        self.original_route(NEW_PREFIX+'result-part',self.part)
        page.route = self.route

    def record(self, route):
        body=copy.deepcopy(route.request.post_data_json)
        self.records.append((urlparse(route.request.url).path,body))
        assert isinstance(body,dict),'Unsupported fixture request root.'
        return body

    @staticmethod
    def invoke(handler, route):
        """Match Playwright's one/two-argument boundary without replay on error."""
        signature = inspect.signature(handler)
        try:
            signature.bind(route, route.request)
        except TypeError:
            signature.bind(route)
            return handler(route)
        return handler(route, route.request)

    def route(self, pattern, handler, **kwargs):
        self.original_route(pattern,handler,**kwargs)
        if pattern == OLD_PREFIX+'document*':
            names=[name for name in ADMISSIONS if name.startswith('document')]
        else:
            names=[name for name in ADMISSIONS+EXPORTS if pattern == OLD_PREFIX+name]
        for name in names:
            if name in EXPORTS:
                def exported(route, request=None, *, handler=handler):
                    self.record(route)
                    return self.invoke(handler, route)
                wrapped=exported
            else:
                def admitted(route, request=None, *, handler=handler):
                    body=self.record(route)
                    return self.invoke(handler, _Reply(route,self,body))
                wrapped=admitted
            self.original_route(NEW_PREFIX+name,wrapped,**kwargs)

    def part(self, route):
        body=self.record(route);ticket=body.get('ticket')
        assert ticket in self.results,'Unknown card fixture ticket; no legacy fallback.'
        raw=self.results[ticket];offset=body.get('offset',0)
        assert type(offset)is int and 0<=offset<len(raw),'Invalid fixture part offset.'
        return route.fulfill(json={'pending':False,'ticket':ticket,'result_part':{
            'purpose':delivery.PURPOSE,'json_sha256':hashlib.sha256(raw).hexdigest(),
            'offset':offset,'total_bytes':len(raw),'json_bytes':len(raw),'encoding':'identity',
            'content_base64':base64.b64encode(raw[offset:offset+delivery.PART_BYTES]).decode()}})


class _Reply:
    def __init__(self,route,adapter,body):
        self._route,self._adapter,self._body=route,adapter,body
        self.request=route.request

    def __getattr__(self,name):
        return getattr(self._route,name)

    def fulfill(self,**kwargs):
        status=kwargs.get('status',200)
        if not 200<=status<300:
            return self._route.fulfill(**kwargs)
        value=kwargs.get('json')
        assert isinstance(value,dict),'Full-card fixture must provide explicit JSON.'
        value=copy.deepcopy(value)
        ticket=self._body['ticket']
        if 'ticket'in value:
            assert value['ticket']==ticket,'Fixture outer ticket contradicts actual admission.'
        if 'pending'in value:
            assert type(value['pending'])is bool,'Malformed fixture pending marker.'
            if value['pending']:
                return self._route.fulfill(**kwargs)
        value.pop('ticket',None);value.pop('pending',None)
        if self._adapter.partial_display_defaults is not None:
            for key,default in self._adapter.partial_display_defaults.items():
                value.setdefault(key,copy.deepcopy(default))
        # Do not silently fill business/source sections or correct malformed data.
        delivery.check_result(value)
        if value['ok']:
            expected=self._adapter.partial_display_defaults
            if expected:
                assert value['contract_id']==expected['contract_id'],'Wrong fixture-owned card owner.'
        raw=json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
        assert 0<len(raw)<=delivery.MAX_JSON_BYTES,'Fixture result exceeds native card budget.'
        self._adapter.results[ticket]=raw
        return self._route.fulfill(status=status,json={'pending':False,'ticket':ticket,'result_ready':True})


def partial_display_card(value, *, expected_contract_id, documents=()):
    """Explicitly complete an isolated DISPLAY fixture, never a native result.

    Callsite-owned identity and empty sections describe the mock's narrow scope.
    Existing sections are neither replaced nor inferred from product requests.
    """
    assert isinstance(value,dict) and type(value.get('ok'))is bool
    assert isinstance(documents,(list,tuple)),'Malformed fixture-owned document default.'
    result=copy.deepcopy(value)
    if result['ok']:
        result.setdefault('contract_id',expected_contract_id)
        assert result['contract_id']==expected_contract_id,'Wrong fixture-owned display identity.'
        result.setdefault('documents',copy.deepcopy(list(documents)))
        for name in ('plan','fact','control','comparison'):
            result.setdefault(name,{})
    delivery.check_result(result)
    return result
