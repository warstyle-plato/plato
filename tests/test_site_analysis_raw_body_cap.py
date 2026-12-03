"""Observe actual native raw-buffer copies, not only the eventual HTTP status."""
import asyncio
import builtins
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request

import main

core = main.core
CAP = 256 * 1024
ROUTES = [('/site-massing/heights/build', 'site_height_build_route', 'site_height.py'),
          ('/site-massing/sunlight/build', 'site_sunlight_build_route', 'site_sunlight.py')]


def invoke(monkeypatch, path, function, filename, chunks):
    handler = next(r.endpoint for r in core.app.routes if getattr(r, 'path', '') == path)
    assert handler is getattr(core, function)
    assert Path(handler.__code__.co_filename).resolve() == Path(__file__).resolve().parents[1] / 'engine' / filename
    assert core.site_height.MAX_REQUEST_BYTES == core.site_sunlight.MAX_REQUEST_BYTES == CAP
    copied, received, admitted = [], [], []
    class Buffer(builtins.bytearray):
        def extend(self, value):
            copied.append(len(value))
            return super().extend(value)
    monkeypatch.setitem(handler.__globals__, 'bytearray', Buffer)
    def admission(value):
        admitted.append(value)
        return {'key': 'a' * 40, 'status': 'pending'}
    monkeypatch.setattr(core, '_site_height_service', lambda: SimpleNamespace(build=admission))
    monkeypatch.setattr(core, '_site_sunlight_admit', admission)
    messages = iter([{'type': 'http.request', 'body': part, 'more_body': i < len(chunks) - 1}
                     for i, part in enumerate(chunks)])
    async def receive():
        message = next(messages)
        received.append(len(message['body']))
        return message
    async def run():
        # Real ASGI Request, chunked body, no Content-Length shortcut.
        request = Request({'type': 'http', 'method': 'POST', 'path': path, 'headers': []}, receive)
        try:
            response = await handler(request)
            return response.status_code, json.loads(response.body)
        except HTTPException as exc:
            return exc.status_code, {'detail': exc.detail}
    status, body = asyncio.run(run())
    return status, body, copied, received, admitted


@pytest.mark.parametrize('path,function,filename', ROUTES)
@pytest.mark.parametrize('sizes,prefix,reads', [
    ([2 * 1024 * 1024], [], 1),
    ([CAP + 1, 17], [], 1),
    ([CAP - 1, 1024 * 1024], [CAP - 1], 2),
    ([CAP - 3, 7], [CAP - 3], 2),
])
def test_oversize_chunk_is_never_copied_into_native_buffer(monkeypatch, path, function, filename, sizes, prefix, reads):
    status, body, copies, receives, admitted = invoke(monkeypatch, path, function, filename, [b'x' * n for n in sizes])
    assert status == 413 and '256' in body['detail']
    assert copies == prefix and sum(copies) <= CAP
    assert len(receives) == reads and not admitted


@pytest.mark.parametrize('path,function,filename', ROUTES)
def test_exact_boundary_keeps_ordinary_json_rejection(monkeypatch, path, function, filename):
    status, _, copies, _, admitted = invoke(monkeypatch, path, function, filename, [b'x' * (CAP - 1), b'x'])
    assert status == 400 and sum(copies) == CAP and not admitted


@pytest.mark.parametrize('path,function,filename', ROUTES)
def test_exact_boundary_valid_json_still_reaches_ordinary_admission(monkeypatch, path, function, filename):
    status, body, copies, _, admitted = invoke(monkeypatch, path, function, filename, [b'{}', b' ' * (CAP - 2)])
    assert status == 200 and body['status'] == 'pending'
    assert sum(copies) == CAP and admitted == [{}]
