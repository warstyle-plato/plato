"""Attaching the reports entrypoint cannot alter an already running core."""
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from developaid_reports_pwa import install


def test_registry_can_attach_once_after_core_served_and_preserves_writes():
    app = FastAPI()
    @app.api_route('/monitor', methods=['GET', 'POST'])
    def native(request: Request):
        return PlainTextResponse('native-editor-gate' if request.method == 'POST' else 'native-page',
                                 status_code=403 if request.method == 'POST' else 200)
    client = TestClient(app, base_url='https://testserver')
    assert client.get('/monitor').text == 'native-page'
    assert app.middleware_stack is not None
    core = SimpleNamespace(VERSION='test')
    install(app, core)
    @app.get('/cabinet/market')
    def later_cabinet():
        return PlainTextResponse('native-cabinet-gate', status_code=401)
    routes = len(app.routes)
    assert client.get('/reports/').status_code == 200
    legacy = client.get('/monitor?app=reports', follow_redirects=False)
    assert legacy.status_code == 307 and legacy.headers['location'] == '/reports/?section=gpr'
    assert client.get('/monitor').text == 'native-page'
    assert client.get('/cabinet/market').status_code == 401
    assert client.get('/cabinet/market?app=reports', follow_redirects=False).headers['location'] == '/reports/?section=market'
    write = client.post('/monitor?app=reports')
    assert write.status_code == 403 and write.text == 'native-editor-gate'
    install(app, core)
    assert len(app.routes) == routes
