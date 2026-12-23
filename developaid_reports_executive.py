"""Executive-only API. All source mutations retain their existing admin gates."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import logging
import threading
import time
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from starlette.routing import Match

import developaid_management_report as management
import developaid_management_report_jobs as jobs
import developaid_monitor_ledgers as ledgers
import developaid_reports_access as access
import developaid_reports_results as presentation
import developaid_reports_finance as finance
import developaid_reports_commentary as commentary
import developaid_reports_cache_events as cache_events
import developaid_reports_saved as saved
import developaid_reports_saved_transport as saved_transport
import developaid_reports_source as saved_source
import developaid_reports_market_jobs as market_jobs
import developaid_reports_build_state as build_state
import developaid_reports_timing as timing
import developaid_reports_published as published
import developaid_reports_published_transport as published_transport
import developaid_reports_preparation as preparation
from request_body import json_object

PRIVATE = {'Cache-Control': 'private, no-store', 'Vary': 'Cookie',
           'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer'}
PROFILE = 'executive-results-v3'
MARKET_WAIT_SECONDS = 40
_MARKET_SLOTS = threading.BoundedSemaphore(2)
_MARKET_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix='reports-market')
_LOG = logging.getLogger(__name__)


class SnapshotStores:
    """Reserved published tickets never fall back from live freshness errors."""
    def __init__(self, live, publications):
        self.live, self.publications = live, publications

    def start(self, *args, **kwargs):
        return self.live.start(*args, **kwargs)

    def poll(self, ticket, owner, profile):
        target = self.publications if ticket.startswith(published_transport.PREFIX) else self.live
        return target.poll(ticket, owner, profile)

    def reference(self, ticket, owner, profile):
        target = self.publications if ticket.startswith(published_transport.PREFIX) else self.live
        return target.reference(ticket, owner, profile)


def _start_market(builder, project, *, lease_root=None):
    # A slow upstream market request may outlive the snapshot. Do not queue
    # more requests or hold an executive snapshot slot for it.
    if not _MARKET_SLOTS.acquire(blocking=False):
        return None
    try:
        future = (_MARKET_POOL.submit(builder, project) if lease_root is None else
                  market_jobs.submit(_MARKET_POOL, builder, project, lease_root))
    except BaseException:
        _MARKET_SLOTS.release()
        raise
    if future is None:
        _MARKET_SLOTS.release()
        return None
    future.add_done_callback(lambda _: _MARKET_SLOTS.release())
    return future


def _market_section(future, deadline):
    if future is not None:
        try:
            return future.result(timeout=max(0, deadline - time.monotonic()))
        except concurrent.futures.TimeoutError:
            future.cancel()
    _LOG.warning('Executive snapshot: market deadline or capacity reached')
    return {'state': 'error', 'html': '<p class="missing">Источник рынка не ответил вовремя. '
            'Остальные отчёты готовы. Повторите запрос в разделе рынка.</p>'}


def today() -> str:
    return dt.datetime.now(ZoneInfo('Europe/Moscow')).date().isoformat()


def same_origin(request: Request) -> None:
    origin = request.headers.get('origin')
    expected = str(request.base_url).rstrip('/')
    # TLS terminates at the production nginx before the Docker HTTP port.
    # Pin that public HTTPS origin; never trust a client-forwarded scheme.
    if expected == 'http://developaid.ru':
        expected = 'https://developaid.ru'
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
                          'Сохранённый отчёт ещё не подготовлен. Его можно сформировать кнопкой обновления.'
                          if exc.code == 'not_prepared' else
                          'Отчёт уже обновляется. Сохранённый отчёт можно открыть.'
                          if exc.code == 'refresh_busy' else
                          'Подготовка результатов прервалась. Обновите данные проекта.')
                # A worker can record Source invalidation before this poll.
                # Its generic stored-job status remains 500, but the public
                # Source result consistently asks the viewer to refresh.
                status = 409 if exc.code == 'source_changed' else exc.status
                response = JSONResponse({'detail': detail, 'code': exc.code}, status_code=status)
            except HTTPException as exc:
                response = JSONResponse({'detail': exc.detail}, status_code=exc.status_code)
            except OSError:
                response = JSONResponse({'detail': 'Доступ к результатам временно недоступен. Повторите позже.'}, status_code=503)
            response.headers.update(PRIVATE)
            return response
        return route


class LegacyReportsRedirect(APIRoute):
    """Existing installed shortcuts lead to the viewer, never editor pages."""
    def matches(self, scope):
        query = parse_qs(scope.get('query_string', b'').decode('utf-8', errors='replace'))
        if (scope.get('type') == 'http' and scope.get('method') == 'GET'
                and query.get('app') == ['reports']):
            return super().matches(scope)
        return Match.NONE, {}


def install(app, core) -> None:
    if getattr(app.state, '_reports_executive_installed', False):
        return
    router = APIRouter(prefix='/reports', route_class=PrivateRoute)
    def actor(request):
        return access.require(request.cookies.get(access.COOKIE, ''))
    def project_list():
        return [{'project': item['project']} for item in core._monitor_report_projects()['projects']]
    def session_info(request):
        identity = access.identity(request.cookies.get(access.COOKIE, ''))
        profile = core.profile_read(identity['chat']) or {}
        name = str(profile.get('name') or profile.get('telegram_name') or '').encode('utf-8', 'replace').decode()[:80]
        result = {'authenticated': True, 'authorized': identity['allowed'],
                  'account': {'id': identity['chat'], 'name': name},
                  'expires_at': identity['expires_at'], 'readonly': True}
        if identity['allowed']:
            projects = project_list()
            selected = access.selected_project(identity['chat'])
            result.update(today=today(), projects=projects,
                          selected_project=selected if selected in {p['project'] for p in projects} else '')
            actor(request)
        return result
    import developaid_monitor as monitor
    import developaid_contract_identity_store as identity_store
    import developaid_legal_cases as legal
    from market_search import sales_store
    sources = saved_source.Sources(core, monitor=monitor, identity=identity_store,
                                   ledgers=ledgers, finance=finance, management=management,
                                   sales_store=sales_store, legal=legal)
    def build_saved(params):
        context = ledgers.snapshot_job_context(params['project'])
        return build_snapshot(params['project'], params['date'], params['period'], context,
                              finance_absent=sources.finance_absent(params))
    saved_core = saved.Cache(access.directory() / 'saved-core', capture=sources.capture,
                             normalize=sources.normalize, build=build_saved)
    publications = published.Publications(access.directory() / 'published')

    def publication_namespace(project):
        try:
            with identity_store.namespace(project):
                root = identity_store.project_root(project)
                if not root.is_dir():
                    raise saved_source.Ineligible('source project removed')
                return json.dumps(sources._identity(root), separators=(',', ':'))
        except (identity_store.IdentityProblem, saved_source.Ineligible, OSError):
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed') from None

    def prepare_publication(value):
        return preparation.build(sources, build_saved, value)

    def publication_store():
        return published_transport.Store(jobs.Store(access.directory() / 'published-jobs'),
                                         publications, publication_namespace, prepare_publication)

    weekly = preparation.WeeklyWorker(publications,
                                    lambda: [item['project'] for item in project_list()],
                                    publication_namespace, prepare_publication)
    app.state._reports_prepare_due = weekly.tick

    def store():
        # Executive jobs contain tiny references only. Namespace/ledger checks
        # run in the closed wrapper outside the shared jobs lock, before and
        # after owner/context/ref recapture. Other native profiles keep their
        # original Store validator behavior.
        native = jobs.Store(access.directory() / 'jobs')
        live = saved_transport.Store(native, saved_core, sources,
                                     context_validator=ledgers.validate_snapshot_job_context)
        return SnapshotStores(live, publication_store())

    @router.get('/api/session', include_in_schema=False)
    def session(request: Request):
        return session_info(request)

    def public_challenge(value):
        return {'link': value['link'], 'display_code': value['display_code'],
                'ttl_seconds': max(0, value['expires'] - int(access.time.time()))}

    @router.post('/api/auth/start', include_in_schema=False)
    async def auth_start(request: Request):
        same_origin(request)
        await payload(request, set())
        await run_in_threadpool(access.cancel, core, request.cookies.get(access.CHALLENGE_COOKIE, ''))
        proof, value = await run_in_threadpool(access.start, core, request.client.host if request.client else '')
        response = JSONResponse(public_challenge(value))
        # The proof also fences late claim responses at logout. The native
        # confirmation still expires after five minutes, independently.
        response.set_cookie(access.CHALLENGE_COOKIE, proof, max_age=access.SESSION_SECONDS,
                            path='/reports', secure=True, httponly=True, samesite='strict')
        return response

    @router.get('/api/auth/pending', include_in_schema=False)
    def auth_pending(request: Request):
        return public_challenge(access.pending(request.cookies.get(access.CHALLENGE_COOKIE, '')))

    @router.post('/api/auth/claim', include_in_schema=False)
    async def auth_claim(request: Request):
        same_origin(request)
        await payload(request, set())
        value, cookie = await run_in_threadpool(access.claim, core, request.cookies.get(access.CHALLENGE_COOKIE, ''))
        response = JSONResponse(value)
        if cookie:
            response.set_cookie(access.COOKIE, cookie, max_age=access.SESSION_SECONDS,
                                path='/reports', secure=True, httponly=True, samesite='strict')
        return response

    @router.post('/api/auth/cancel', include_in_schema=False)
    async def auth_cancel(request: Request):
        same_origin(request)
        await payload(request, set())
        await run_in_threadpool(access.cancel, core, request.cookies.get(access.CHALLENGE_COOKIE, ''))
        response = Response(status_code=204)
        response.delete_cookie(access.CHALLENGE_COOKIE, path='/reports', secure=True, httponly=True, samesite='strict')
        return response

    @router.post('/api/login', include_in_schema=False)
    def password_login_removed(request: Request):
        same_origin(request)
        raise HTTPException(410, 'Для входа подтвердите аккаунт через Telegram.')

    @router.post('/api/logout', include_in_schema=False)
    async def logout(request: Request):
        same_origin(request)
        access.logout(request.cookies.get(access.COOKIE, ''))
        await run_in_threadpool(access.cancel, core, request.cookies.get(access.CHALLENGE_COOKIE, ''))
        response = Response(status_code=204)
        response.delete_cookie(access.COOKIE, path='/reports', secure=True, httponly=True, samesite='strict')
        response.delete_cookie(access.CHALLENGE_COOKIE, path='/reports', secure=True, httponly=True, samesite='strict')
        return response

    def market_reader():
        service = getattr(app.state, 'market_discovery_service', None)
        reader = getattr(app.state, 'market_snapshot_reader', None)
        return reader if reader is not None and reader.base is service else None

    def market_revision():
        reader = market_reader()
        return reader.imports.current_month() if reader is not None else None

    def market_result(project):
        reader = market_reader()
        service = getattr(app.state, 'market_discovery_service', None)
        if service is None:
            return {'state': 'missing', 'html': '<p class="missing">Источник рыночных данных сейчас недоступен.</p>'}
        try:
            from market_search.cabinet import SECTIONS
            if reader is not None:
                service = reader.get()  # pin one coherent latest monthly publication per build
            data = service.build_report(project, match_nearby_project=False,
                                        include_timing=True, peers_limit=20,
                                        codes=[code for code, _, _ in SECTIONS])
            own = data.get('subject') or {}
            # A similarly named address or a nearby house is not an explicit
            # association with the selected Monitor project.
            normalize = lambda text: ''.join(str(text).casefold().split())
            if not own.get('project_id') or normalize(own.get('project_name')) != normalize(project):
                return {'state': 'missing', 'html': '<p class="missing">Для выбранного проекта не подтверждён соответствующий объект рыночного источника.</p>'}
            # Provider fetch time is not a Source date. Preserve its original
            # dated disclosures; an absent Source revision stays explicitly
            # unknown. No ready-market cross-request cache is enabled yet.
            return {'state': 'ok', 'html': presentation.market(data),
                    'source_as_of': {'city': (data.get('city') or {}).get('observed_at'),
                                     'pulse_month': service.dynamics.last_month if reader is not None else None},
                    'freshness': 'provider_dates_or_unknown'}
        except Exception:
            # Provider failures can carry credentials or response payloads.
            return {'state': 'error', 'html': '<p class="missing">Рыночный отчёт не удалось получить. Другие результаты проекта доступны; попробуйте обновить данные позже.</p>'}

    def build_snapshot(project, date, period, context, *, finance_absent=False):
        with build_state.capture() as failures:
            return build_snapshot_value(project, date, period, context, failures, finance_absent)

    def build_snapshot_value(project, date, period, context, cache_failures, finance_absent):
        ledgers.validate_snapshot_job_context(context)
        finance_pin = finance.source_pin(project)
        started = time.monotonic()
        report = management.build(project, period, date, executive_photos=True,
                                  cache_failures=cache_failures)
        cash_errors = ((report.get('admin_expenses_cash') or {}).get('coverage') or {}).get('source_errors') or {}
        if finance_absent and set(cash_errors) == {'fm'}:
            # This exact absence was proven by the closed manifest. A generic
            # error/None pin or exists() check is not an absence decision.
            cache_failures[:] = [label for label in cache_failures if label != 'admin_cash_sources']
        sections = presentation.sections(report)
        _LOG.info('Executive snapshot: project sections ready in %.1fs', time.monotonic() - started)
        sections['market'] = {'state': 'loading', 'html': '<p class="missing">Рыночные данные загружаются отдельно при открытии раздела. Сводка и финансовые расчёты уже готовы.</p>'}
        try:
            finance_model = finance.snapshot(project, date, report, expected_pin=finance_pin)
        except jobs.JobProblem:
            raise
        except Exception:
            # A workbook failure must not disclose source payloads or suppress
            # the other prepared sections. The absent FM remains explicit.
            finance_model = finance.missing('Свод финмодели сейчас недоступен. Остальные результаты проекта доступны.')
            cache_failures.append('finance_snapshot')
        if finance.source_pin(project) != finance_pin:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        ledgers.validate_snapshot_job_context(context)
        _LOG.info('Executive snapshot: all sections ready in %.1fs', time.monotonic() - started)
        value = jsonable_encoder({'project': project, 'date': date, 'period': period,
                                 'built_at': report['built']['at'], 'sections': sections,
                                 'finance_model': finance_model, 'finance_pin': finance_pin,
                                 'commentary_findings': commentary.native_findings(report)})
        # Preserve the useful ordinary response and all existing missing/error
        # qualifiers. The shared cache never adopts it as reusable ready. Each
        # later snapshot request retries the builder; only exact owner tickets
        # may read this bounded transient artifact during their normal TTL.
        timing.event('cache_eligibility', cacheable=not cache_failures, failures=cache_failures)
        return saved.Uncacheable(value) if cache_failures else value

    market_profile = 'executive-market-v1'
    def market_store():
        return jobs.Store(access.directory() / 'market-jobs', max_retained=market_jobs.MAX_RETAINED)

    def market_core(ticket, owner):
        return store().reference(ticket, owner, PROFILE)

    def market_envelope(value, core_ticket, binding, revision):
        if value.get('pending'):
            return {**value, 'core_ticket': core_ticket}
        if value.get('_core_binding') != binding or value.get('core_ticket') != core_ticket:
            raise jobs.JobProblem(409, 'Сводка проекта изменилась. Откройте рынок заново.', code='source_changed')
        if value.get('_market_revision') != revision:
            raise jobs.JobProblem(409, 'Опубликован другой месяц «Пульса». Обновите рыночные данные.', code='source_changed')
        return {key: item for key, item in value.items() if key not in {'_core_binding', '_market_revision'}}

    @router.post('/api/market', include_in_schema=False)
    async def market_start(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'core_ticket'})
        ticket = value['core_ticket']
        if type(ticket) is not str:
            raise HTTPException(422, 'Выберите готовую сводку проекта.')
        binding = await run_in_threadpool(market_core, ticket, identity['owner'])
        project = binding['params']['project']
        revision = await run_in_threadpool(market_revision)
        def build_market():
            if market_core(ticket, identity['owner']) != binding or market_revision() != revision:
                raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
            started = time.monotonic()
            future = _start_market(market_result, project, lease_root=access.directory() / 'market-slots')
            section = _market_section(future, started + MARKET_WAIT_SECONDS)
            if market_core(ticket, identity['owner']) != binding or market_revision() != revision:
                raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
            if revision is not None and section.get('state') == 'ok' and (section.get('source_as_of') or {}).get('pulse_month') != revision:
                raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
            return jsonable_encoder({'core_ticket': ticket, '_core_binding': binding, '_market_revision': revision, 'market': section})
        result = await run_in_threadpool(lambda: market_store().start(
            identity['owner'], market_profile, {'core_ticket': ticket, 'binding': binding, 'pulse_month': revision},
            build_market, result_limit_bytes=market_jobs.MAX_RESULT_BYTES))
        if await run_in_threadpool(market_core, ticket, identity['owner']) != binding:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        actor(request)
        return JSONResponse(market_envelope(result, ticket, binding, await run_in_threadpool(market_revision)), status_code=202 if result['pending'] else 200)

    @router.post('/api/market/result', include_in_schema=False)
    async def market_poll(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'ticket', 'core_ticket'})
        if any(type(value[key]) is not str for key in value):
            raise HTTPException(422, 'Откройте рынок заново.')
        binding = await run_in_threadpool(market_core, value['core_ticket'], identity['owner'])
        result = await run_in_threadpool(market_store().poll, value['ticket'], identity['owner'], market_profile)
        if await run_in_threadpool(market_core, value['core_ticket'], identity['owner']) != binding:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        actor(request)
        return JSONResponse(market_envelope(result, value['core_ticket'], binding, await run_in_threadpool(market_revision)),
                            status_code=202 if result['pending'] else 200)

    def selected_project(project):
        if type(project) is not str or project not in {item['project'] for item in project_list()}:
            raise HTTPException(422, 'Выберите существующий проект Монитора.')

    def selected_period(period):
        if type(period) is not str or period not in {'week', 'month'}:
            raise HTTPException(422, 'Выберите период сводки.')

    @router.post('/api/prepared', include_in_schema=False)
    async def prepared(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'project', 'period'})
        selected_project(value['project'])
        selected_period(value['period'])
        await run_in_threadpool(access.remember_project, identity, value['project'])
        result = await run_in_threadpool(publication_store().open, identity['owner'],
                                        value['project'], value['period'])
        actor(request)
        return JSONResponse(result, status_code=202 if result['pending'] else 200)

    @router.post('/api/refresh', include_in_schema=False)
    async def refresh_publication(request: Request):
        same_origin(request)
        identity = actor(request)
        value = await payload(request, {'project', 'date', 'period'})
        selected_project(value['project'])
        selected_period(value['period'])
        date = value['date']
        if type(date) is not str:
            raise HTTPException(422, 'Выберите дату обновления.')
        try:
            if dt.date.fromisoformat(date).isoformat() != date or date > today():
                raise ValueError()
        except ValueError:
            raise HTTPException(422, 'Выберите существующую дату не позднее сегодняшней.') from None
        await run_in_threadpool(access.remember_project, identity, value['project'])
        result = await run_in_threadpool(publication_store().refresh, identity['owner'], value)
        actor(request)
        return JSONResponse(result, status_code=202 if result['pending'] else 200)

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
        await run_in_threadpool(access.remember_project, identity, project)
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

    @router.get('/access', include_in_schema=False)
    def access_page():
        return RedirectResponse('/reports/', status_code=307)

    @router.post('/admin/access', include_in_schema=False)
    def configure_access_removed(request: Request):
        same_origin(request)
        raise HTTPException(410, 'Доступ к приложению выдаётся аккаунтам в разделе «Администрирование».')

    commentary.install(router, core, actor, store, payload, same_origin, PROFILE)
    def source_changed(project):
        # Weekly publication owns background preparation. Legacy references
        # are fenced here; only an explicit legacy request may rebuild them.
        saved_core.invalidate(project)
    cache_events.install(source_changed)
    # Retire idle/orphaned work without warming every old viewer context.
    # Published reports survive restarts independently of the live cache.
    try:
        saved_core.invalidate()
    except Exception:
        _LOG.warning('Legacy executive report cache startup fencing unavailable')
    app.include_router(router)
    # Conditional routes work before and after the shared core starts, and
    # before the cabinet routes are attached later by the registry. Ordinary
    # native requests do not match these routes at all; writes retain gates.
    shortcuts = APIRouter(route_class=LegacyReportsRedirect)
    def shortcut(request: Request):
        targets = {'/report': 'report', '/monitor': 'gpr', '/cabinet/sales': 'sales', '/cabinet/market': 'market'}
        section = ('budget' if request.url.path == '/report' and request.query_params.get('view') == 'budget'
                   else targets[request.url.path])
        return RedirectResponse('/reports/?section=' + section, status_code=307, headers=PRIVATE)
    for path in ('/report', '/monitor', '/cabinet/sales', '/cabinet/market'):
        shortcuts.add_api_route(path, shortcut, methods=['GET'], include_in_schema=False)
    app.router.routes[0:0] = shortcuts.routes
    app.state._reports_executive_installed = True
