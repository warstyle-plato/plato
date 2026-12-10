"""A browser fixture finishes its own HTTP requests before the next fixture."""
from __future__ import annotations

import json
import socket
import threading
from http.client import HTTPConnection

import pytest
import uvicorn
from fastapi import FastAPI

from tests import browser


@pytest.mark.timeout(60)
def test_a_slow_request_finishes_before_the_browser_server_scope_returns(monkeypatch):
    app = FastAPI()
    entered, release, finished = (threading.Event() for _ in range(3))
    ready, leave, returned = (threading.Event() for _ in range(3))
    servers, server_threads, errors, responses = [], [], [], []

    @app.get('/held')
    def held_request():
        entered.set()
        assert release.wait(40), 'the synthetic request was never released'
        finished.set()
        return {'finished': True}

    native_server, native_start = uvicorn.Server, threading.Thread.start

    def server(config):
        instance = native_server(config)
        servers.append(instance)
        return instance

    def start(thread, *args, **kwargs):
        owner = getattr(getattr(thread, '_target', None), '__self__', None)
        if any(owner is instance for instance in servers):
            server_threads.append(thread)
        return native_start(thread, *args, **kwargs)

    monkeypatch.setattr(uvicorn, 'Server', server)
    monkeypatch.setattr(threading.Thread, 'start', start)
    with socket.socket() as available:
        available.bind(('127.0.0.1', 0))
        port = available.getsockname()[1]

    def scope():
        try:
            with browser.serve(app, port):
                ready.set()
                assert leave.wait(40), 'the browser scope was never closed'
        except BaseException as exc:
            errors.append(exc)
        finally:
            returned.set()

    def request():
        connection = HTTPConnection('127.0.0.1', port, timeout=40)
        try:
            connection.request('GET', '/held')
            response = connection.getresponse()
            responses.append((response.status, json.loads(response.read())))
        except BaseException as exc:
            errors.append(exc)
        finally:
            connection.close()

    owner = threading.Thread(target=scope, name='synthetic-browser-scope', daemon=True)
    client = threading.Thread(target=request, name='synthetic-held-request', daemon=True)
    owner.start()
    try:
        assert ready.wait(10), errors
        client.start()
        assert entered.wait(10), errors
        leave.set()
        # A real request crosses the former ten-second join. Returning here
        # would let it read the next test's provider/path monkeypatches.
        assert not returned.wait(12), 'browser scope returned with its HTTP request still running'
        release.set()
        assert returned.wait(10), errors
        client.join(10)
        assert finished.is_set() and not errors, errors
        assert responses == [(200, {'finished': True})]
    finally:
        release.set()
        leave.set()
        for instance in servers:
            instance.should_exit = True
        owner.join(10)
        if client.ident is not None:
            client.join(10)
        for thread in server_threads:
            thread.join(10)
    assert server_threads and not any(thread.is_alive() for thread in server_threads)
    assert not owner.is_alive() and not client.is_alive()
