"""Actual compiled card middleware bounds each application copy, not just status."""
import asyncio
import builtins

import pytest
from starlette.requests import Request
from starlette.responses import Response
import main

PREFIX = '/monitor/contracts/card-v1/'
CAPS = {name: 64*1024 for name in ('documents', 'document-confirm', 'document-remove',
    'gpr-change', 'result-part', 'gpr.xlsx')}
CAPS.update({'document-links': 1024*1024, 'comparison.xlsx': 1024*1024,
             'document-upload': 28*1024*1024+64*1024})


def invoke(monkeypatch, path, chunks, *, declared=None):
    copied, reached = [], []
    class Observed(builtins.bytearray):
        def extend(self, chunk):
            copied.append((len(self), len(chunk)))
            return super().extend(chunk)
    fn = main.core.monitor_cumulative_private_headers
    monkeypatch.setitem(fn.__globals__, 'bytearray', Observed)
    stream = iter(chunks)
    async def receive():
        body = next(stream)
        return {'type': 'http.request', 'body': body, 'more_body': body != chunks[-1]}
    scope = {'type':'http', 'http_version':'1.1', 'method':'POST', 'scheme':'http',
        'path':path, 'raw_path':path.encode(), 'query_string':b'',
        'headers':[] if declared is None else [(b'content-length', str(declared).encode())],
        'client':('127.0.0.1',1), 'server':('127.0.0.1',18520)}
    async def endpoint(request):
        reached.append(request._body)
        return Response(status_code=200)
    response = asyncio.run(fn(Request(scope, receive), endpoint))
    return response, copied, reached


@pytest.mark.parametrize('name', sorted(CAPS))
@pytest.mark.parametrize('stage', ['first', 'last', 'declared'])
def test_every_dedicated_route_rejects_oversize_before_copy_or_endpoint(monkeypatch, name, stage):
    cap = CAPS[name]
    chunks = [b'x'*(cap+1)] if stage != 'last' else [b'x'*(cap-1), b'zz']
    response, copied, reached = invoke(monkeypatch, PREFIX+name, chunks,
                                       declared=cap+1 if stage == 'declared' else None)
    assert response.status_code == 413 and response.headers['cache-control'] == 'private, no-store'
    assert reached == [] and all(before+size <= cap for before, size in copied)
    assert sum(size for _, size in copied) == (cap-1 if stage == 'last' else 0)


@pytest.mark.parametrize('name', sorted(CAPS))
def test_exact_valid_json_boundary_uses_native_parser_and_current_cap(monkeypatch, name):
    cap = CAPS[name]; body = b'{"pad":"'+b'x'*(cap-len(b'{"pad":""}'))+b'"}'
    assert len(body) == cap
    response, copied, reached = invoke(monkeypatch, PREFIX+name, [body])
    assert response.status_code == 200 and response.headers['cache-control'] == 'private, no-store'
    assert reached == [body] and sum(size for _, size in copied) == cap
    assert all(before+size <= cap for before, size in copied)


def test_existing_other_protected_route_stream_behavior_is_unchanged(monkeypatch):
    cap = 64*1024
    response, copied, reached = invoke(monkeypatch, '/monitor/contracts/identity/inventory', [b'x'*(cap+1)])
    assert response.status_code == 413 and response.headers['cache-control'] == 'private, no-store'
    assert reached == [] and copied == [(0, cap+1)]
