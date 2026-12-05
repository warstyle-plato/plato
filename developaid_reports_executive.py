"""Executive-only API. All source mutations retain their existing admin gates."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
from html import escape
import hmac
import os
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool

import developaid_management_report as management
import developaid_management_report_jobs as jobs
import developaid_monitor_ledgers as ledgers
import developaid_reports_access as access
import developaid_reports_results as presentation
import developaid_reports_finance as finance
import developaid_reports_commentary as commentary
from request_body import json_object

PRIVATE = {'Cache-Control': 'private, no-store', 'Vary': 'Cookie',
           'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'}
PROFILE = 'executive-results-v1'


def today() -> str:
    return dt.datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()


def same_origin(request: Request) -> None:
    origin = request.headers.get('origin')
    expected = str(request.base_url).rstrip('/')
    if (origin and origin != expected) or request.headers.get('sec-fetch-site') == 'cross-site':
        raise HTTPException(403, 'Откройте приложение на его собственном адресе.')


async def payload(request: Request, keys: set[str]) -> dict:
    value = await json_object(request, max_bytes=16 * 1024)
    if set(value) != keys:
        raise HTTPException(422, 'Проверьте заполненные поля запроса.')
    return value


class PrivateRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()
        async def route(request):
            try:
                response = await handle(request)
            except access.AccessProblem as exc:
                response = JSONResponse({'detail': exc.detail, 'code': exc.code}, status_code=exc.status)
            except jobs.JobProblem as exc:
                detail = (jobs.SOURCE_CHANGED_DETAIL if exc.code == 'source_changed' else
                          'Подготовка результатов прервалась. Обновите данные проекта.')
                response = JSONResponse({'detail': detail, 'code': exc.code}, status_code=exc.status)
            except HTTPException as exc:
                response = JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
            except OSError:
                response = JSONResponse({'detail': 'Доступ к результатам временно недоступен. Повторите позже.'}, status_code=503)
            response.headers.update(PRIVATE)
            return response
        return route


class LegacyReportsRedirect:
    """Existing installed shortcuts lead to the viewer, never editor pages."""
    def __init__(self, app): self.app = app
    async def __call__(self, scope, receive, send):
        targets = {'/report': 'report', '/monitor': 'gpr', '/cabinet/sales': 'sales', '/cabinet/market': 'market'}
        query = parse_qs(scope.get('query_string', b'').decode('utf-8', errors='replace'))
        if (scope.get('type') == 'http' and scope.get('method') == 'GET'
                and scope.get('path') in targets and query.get('app') == ['reports']):
            section = 'budget' if scope['path'] == '/report' and query.get('view') == ['budget'] else targets[scope['path']]
            response = RedirectResponse('/reports/?section=' + section, status_code=307, headers=PRIVATE)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def install(app, core) -> None:
    if getattr(app.state, '_reports_executive_installed', False):
        return
    router = APIRouter(prefix='/reports', route_class=PrivateRoute)
    def actor(request):
        return access.require(request.cookies.get(access.COOKIE, ''))
    def project_list():
        return [{'project': item['project']} for item in core._monitor_report_projects()['projects']]
    def session_info(request):
        identity = actor(request)
        return {'authenticated': True, 'today': today(), 'projects': project_list(),
                'expires_at': identity['expires_at'], 'readonly': True}
    def store():
        return jobs.Store(access.directory() / 'jobs', context_validator=ledgers.validate_snapshot_job_context)

    @router.get('/api/session', include_in_schema=False)
    def session(request: Request):
        return session_info(request)

    @router.post('/api/login', include_in_schema=False)
    async def login(request: Request):
        same_origin(request)
        value = await payload(request, {'password'})
        cookie, expires = await run_in_threadpool(access.login, value['password'], request.client.host if request.client else '')
        response = JSONResponse({'ok': True, 'expires_at': expires})
        response.set_cookie(access.COOKIE, cookie, max_age=access.SESSION_SECONDS,
                            path='/reports', secure=True, httponly=True, samesite='strict')
        return response

    @router.post('/api/logout', include_in_schema=False)
    def logout(request: Request):
        same_origin(request)
        access.logout(request.cookies.get(access.COOKIE, ''))
        response = Response(status_code=204)
        response.delete_cookie(access.COOKIE, path='/reports', secure=True, httponly=True, samesite='strict')
        return response

    def market_result(project):
        service = getattr(app.state, 'market_discovery_service', None)
        if service is None:
            return {'state': 'missing', 'html': '<p class="missing">Источник рыночных данных сейчас недоступен.</p>'}
        try:
            data = service.build_report(project, match_nearby_project=False)
            own = data.get('subject') or {}
            # A similarly named address or a nearby house is not an explicit
            # association with the selected Monitor project.
            normalize = lambda text: ''.join(str(text).casefold().split())
            if not own.get('project_id') or normalize(own.get('project_name')) != normalize(project):
                return {'state': 'missing', 'html': '<p class="missing">Для выбранного проекта не подтверждён соответствующий объект рыночного источника.</p>'}
            return {'state': 'ok', 'html': presentation.market(data)}
        except Exception:
            # Provider failures can carry credentials or response payloads.
            return {'state': 'error', 'html': '<p class="missing">Рыночный отчёт не удалось получить. Другие результаты проекта доступны; попробуйте обновить данные позже.</p>'}

    def build_snapshot(project, date, period, context):
        ledgers.validate_snapshot_job_context(context)
        finance_pin = finance.source_pin(project)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            market_future = pool.submit(market_result, project)
            report = management.build(project, period, date)
            sections = presentation.sections(report)
            sections['market'] = market_future.result()
        try:
            finance_model = finance.snapshot(project, date, report, expected_pin=finance_pin)
        except jobs.JobProblem:
            raise
        except Exception:
            # A workbook failure must not disclose source payloads or suppress
            # the other prepared sections. The absent FM remains explicit.
            finance_model = finance.missing('Свод финмодели сейчас недоступен. Остальные результаты проекта доступны.')
        if finance.source_pin(project) != finance_pin:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        ledgers.validate_snapshot_job_context(context)
        return jsonable_encoder({'project': project, 'date': date, 'period': period,
                                 'built_at': report['built']['at'], 'sections': sections,
                                 'finance_model': finance_model, 'finance_pin': finance_pin,
                                 'commentary_findings': commentary.native_findings(report)})

    @router.post('/api/snapshot', include_in_schema=False)
    async def snapshot(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'project', 'date', 'period'})
        project, date, period = value['project'], value['date'], value['period']
        if type(project) is not str or project not in {item['project'] for item in project_list()}:
            raise HTTPException(422, 'Выберите существующий проект Монитора.')
        if type(date) is not str or type(period) is not str or period not in {'week', 'month'}:
            raise HTTPException(422, 'Выберите дату и период.')
        try:
            if dt.date.fromisoformat(date).isoformat() != date or date > today(): raise ValueError()
        except ValueError:
            raise HTTPException(422, 'Выберите существующую дату не позднее сегодняшней.') from None
        context = await run_in_threadpool(ledgers.snapshot_job_context, project)
        result = await run_in_threadpool(
            lambda: store().start(identity['owner'], PROFILE, value,
                                  lambda: build_snapshot(project, date, period, context),
                                  result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES, context=context))
        actor(request)
        return JSONResponse(result, status_code=202 if result['pending'] else 200)

    @router.post('/api/result', include_in_schema=False)
    async def result(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'ticket'})
        if type(value['ticket']) is not str:
            raise HTTPException(422, 'Обновите данные проекта.')
        result = await run_in_threadpool(store().poll, value['ticket'], identity['owner'], PROFILE)
        actor(request)
        return JSONResponse(result, status_code=202 if result['pending'] else 200)

    @router.post('/api/finance/file', include_in_schema=False)
    async def finance_file(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'ticket'})
        if type(value['ticket']) is not str:
            raise HTTPException(422, 'Обновите данные проекта.')
        # A ticket is only a selector; the live viewer identity, native owner
        # binding, expiry and source generation are checked on every download.
        result = await run_in_threadpool(store().poll, value['ticket'], identity['owner'], PROFILE)
        raw = await run_in_threadpool(finance.file_for_result, result)
        actor(request)
        return Response(raw, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        headers={'Content-Disposition': 'attachment; filename="Finmodel.xlsx"'})

    @router.get('/access', response_class=HTMLResponse, include_in_schema=False)
    def access_page():
        return HTMLResponse(ACCESS_PAGE)

    @router.post('/admin/access', include_in_schema=False)
    async def configure_access(request: Request):
        same_origin(request)
        await run_in_threadpool(access.rate_limit, 'admin:' + (request.client.host if request.client else ''))
        key = request.headers.get(core.ADMIN_KEY_HEADER, '')
        if not key or not core.admin_key_allowed(key):
            raise HTTPException(403, 'Настраивать доступ может только администратор с действующим ключом.')
        value = await payload(request, {'password', 'confirmation'})
        password = value['password']
        if type(password) is not str or password != value['confirmation']:
            raise HTTPException(422, 'Пароль и подтверждение должны совпадать.')
        access.password_bytes(password, new=True)
        # A viewer must never learn a password that is also an editor key.
        for existing in (os.getenv('DEVELOPAID_ADMIN_KEY', '').strip(), os.getenv('MARKET_CABINET_KEY', '').strip()):
            if existing and hmac.compare_digest(password.strip().encode(), existing.encode()):
                raise HTTPException(422, 'Задайте отдельный пароль, который отличается от действующих ключей.')
        await run_in_threadpool(access.configure, password)
        return {'ok': True}

    commentary.install(router, core, actor, store, payload, same_origin, PROFILE)
    app.include_router(router)
    # Registry imports can attach these routes after the shared core has
    # already served a request. Wrap only the legacy route apps; adding global
    # middleware here is both unnecessary and illegal after ASGI startup.
    for route in app.router.routes:
        if (getattr(route, 'path', None) in {'/report', '/monitor', '/cabinet/sales', '/cabinet/market'}
                and not getattr(route, '_reports_redirect_installed', False)):
            route.app = LegacyReportsRedirect(route.app)
            route._reports_redirect_installed = True
    app.state._reports_executive_installed = True


ACCESS_PAGE = '''<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Доступ руководителя · DevelopAid</title>
<style>body{margin:0;padding:40px 24px;font:16px/1.6 -apple-system,BlinkMacSystemFont,Arial,sans-serif;color:#171a20;background:#fff}main{max-width:480px;margin:auto}h1{font-size:30px;font-weight:500}label{display:block;margin:22px 0 8px}input,button{box-sizing:border-box;width:100%;min-height:48px;padding:12px;font:inherit;border:1px solid #bbb;border-radius:4px}button{margin-top:24px;color:white;background:#171a20;border-color:#171a20}p{color:#5c5e62}a{color:inherit}#message{white-space:pre-line}</style></head>
<body><main><p>DEVELOPAID</p><h1>Доступ руководителя</h1><p>Здесь администратор задаёт отдельный пароль только для просмотра всех отчётов. Смена пароля завершит все прежние сеансы руководителей.</p>
<form id="accessForm"><label for="admin">Текущий ключ администратора</label><input id="admin" type="password" autocomplete="off" required>
<label for="password">Новый пароль просмотра</label><input id="password" type="password" autocomplete="new-password" minlength="12" maxlength="256" required>
<label for="confirmation">Повторите пароль просмотра</label><input id="confirmation" type="password" autocomplete="new-password" minlength="12" maxlength="256" required><button>Сохранить пароль просмотра</button></form><p id="message" role="status"></p><p><a href="/reports/">Открыть отчёты</a></p></main>
<script>document.getElementById('accessForm').addEventListener('submit',async e=>{e.preventDefault();const form=e.currentTarget,button=form.querySelector('button'),message=document.getElementById('message');button.disabled=true;message.textContent='Сохраняю пароль…';try{const r=await fetch('/reports/admin/access',{method:'POST',headers:{'Content-Type':'application/json','x-developaid-admin-key':document.getElementById('admin').value},body:JSON.stringify({password:document.getElementById('password').value,confirmation:document.getElementById('confirmation').value})});const d=await r.json();message.textContent=r.ok?'Пароль просмотра сохранён. Все прежние сеансы завершены.':d.detail||'Не удалось сохранить пароль.';}catch{message.textContent='Не удалось связаться с сервером. Повторите позже.';}finally{form.reset();button.disabled=false;}});</script></body></html>'''
