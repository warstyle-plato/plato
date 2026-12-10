"""Project-bound read-only adapter for section-limited owner invitations.

This does not authenticate the Monitor editor or the Reports PWA. Existing
admin handlers retain their strict key gate. The signed demo cookie selects a
live authoritative invite; neither request bodies nor tickets grant projects.
Only one selected, sanitized native presentation enters a result artifact.
"""
from __future__ import annotations

import datetime as dt
import hashlib
from html import escape
import json
import math
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder

import developaid_management_report as management
import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
import developaid_monitor_ledgers as ledgers
import developaid_reports_results as presentation
from developaid_contract_identity_store import strict_json

PRIVATE = {"Cache-Control": "private, no-store", "Vary": "Cookie",
           "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}
SECTIONS = {"monitor": ("Монитор проекта", "gpr"), "report": ("Сводка руководству", "report")}
PROFILE = "demo-project-view-v1"
UNBOUND = ("В этой ссылке не указан проект. Попросите владельца создать новую ссылку "
           "и выбрать проект в администрировании. Ключ администратора для просмотра не нужен.")
DENIED = "Эта ссылка не открывает выбранный раздел. Попросите владельца проверить доступ."


def _denied(detail=DENIED, status=403):
    return HTTPException(status, detail, headers=PRIVATE)


class _ReadScope:
    """An internal capability, constructed after cookie authentication only."""
    def __init__(self, identity, live_grant):
        self.identity = identity
        self.live_grant = live_grant

    def check(self, project=None):
        current = self.live_grant(self.identity['chat'], 'monitor')
        if current != self.identity or project is not None and project != current['project']:
            raise _denied()

    def owner(self, profile):
        return hashlib.sha256((self.identity['owner'] + ':' + profile).encode()).hexdigest()

    def validate_source(self, context):
        self.check()
        if not isinstance(context, dict) or context.get('namespace') != monitor._resolved_slug(self.identity['project']):
            raise _denied()
        ledgers.validate_snapshot_job_context(context)


def install(app, core):
    if getattr(app.state, "demo_project_view_installed", False):
        return
    app.state.demo_project_view_installed = True
    router = APIRouter(prefix="/demo-view")

    def grant(chat, block):
        if block not in SECTIONS or not core.demo_chat(chat):
            raise _denied()
        value = core.demo_scope_fresh(chat)
        if not isinstance(value, dict) or value.get("alive") is not True:
            raise _denied(core.DEMO_ENDED)
        expires = value.get("expires")
        if (type(expires) not in (int, float) or not math.isfinite(expires)
                or expires <= time.time()):
            raise _denied(core.DEMO_ENDED)
        blocks = value.get("blocks")
        if not isinstance(blocks, list) or block not in blocks:
            raise _denied()
        project = value.get("monitor_project")
        if not isinstance(project, str) or not project:
            raise _denied(UNBOUND)
        # A renamed/deleted project never becomes an arbitrary new namespace.
        if project not in {row["project"] for row in monitor.projects()}:
            raise _denied("Проект этой ссылки сейчас недоступен. Обратитесь к владельцу.")
        scope = {"chat": chat, "block": block, "project": project, "expires": expires}
        binding = json.dumps(scope, sort_keys=True, ensure_ascii=False)
        return dict(scope, owner=hashlib.sha256(binding.encode()).hexdigest())

    def actor(request, block):
        # Deliberately no query/header/body session or admin-key fallback.
        token = request.cookies.get(core.DEMO_COOKIE, "")
        if not token or len(token) > 4096:
            raise _denied("Откройте персональную ссылку-приглашение, полученную от владельца.")
        try:
            chat = core.demo_session_chat(token)
        except HTTPException:
            raise _denied(core.DEMO_ENDED) from None
        return grant(chat, block)

    def validate_context(value):
        if not isinstance(value, dict) or set(value) != {"grant", "source"}:
            raise _denied()
        admitted = value["grant"]
        if not isinstance(admitted, dict) or set(admitted) != {"chat", "block", "project", "expires", "owner"}:
            raise _denied()
        if grant(admitted["chat"], admitted["block"]) != admitted:
            raise _denied()
        ledgers.validate_snapshot_job_context(value["source"])

    def store():
        return jobs.Store(monitor._SNAPSHOT_DIR / ".demo_view_jobs", context_validator=validate_context)

    def collect(identity, date, period, context):
        validate_context(context)
        report = management.build(identity["project"], period, date)
        # The existing demo policy closes disputes AND derived legal findings.
        core._monitor_report_close_legal(report)
        result = presentation.sections(report, finance_link=False)[SECTIONS[identity["block"]][1]]
        validate_context(context)
        return {"project": identity["project"], "block": identity["block"],
                "date": date, "period": period, "content": result}

    async def payload(request, fields):
        origin = request.headers.get("origin")
        if origin:
            parsed = urlsplit(origin)
            if parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get("host"):
                raise _denied()
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise _denied("Передайте запрос со страницы просмотра.", 415)
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > 4096:
                raise _denied("Запрос слишком большой.", 413)
            raw.extend(part)
        try:
            value = strict_json(bytes(raw))
        except (ValueError, UnicodeError, RecursionError):
            raise _denied("Проверьте параметры просмотра.", 400) from None
        if not isinstance(value, dict) or fields is not None and set(value) != fields:
            raise _denied("Проверьте параметры просмотра.", 400)
        return value

    @router.post('/native/{path:path}', include_in_schema=False)
    async def native(path: str, request: Request):
        identity = await run_in_threadpool(actor, request, 'monitor')
        scope = _ReadScope(identity, grant)
        # A closed mapping to native READ helpers. There is deliberately no
        # arbitrary route invocation, key injection, export, diagnostic or write.
        routes = {
            'view': ('MonitorViewRequest', 'view', 'start'),
            'view/result': ('MonitorViewResultRequest', 'view', 'poll'),
            'contracts/build': ('MonitorContractRegisterBuild', 'contracts', 'view'),
            'contracts/result': ('MonitorCumulativeResult', 'contracts', ''),
            'contracts/result-part': ('MonitorContractResultPart', 'contracts', ''),
            'contracts/card-v1/documents': ('MonitorContractDocuments', 'card', 'documents'),
            'contracts/card-v1/result-part': ('MonitorContractCardPart', 'card', ''),
            'gpr-view': ('MonitorGanttRequest', 'schedule', ''),
            'gantt': ('MonitorGanttRequest', 'gantt', ''),
            'gpr-corpus/view': ('MonitorContractsBuild', 'corpus', ''),
        }
        if path not in routes:
            raise _denied('По этой ссылке разрешён только просмотр Монитора.')
        model_name, family, operation = routes[path]
        model = getattr(core, model_name)
        permitted = set(model.model_fields) - {'key', 'session', 'profile_python', 'profile_stages',
            'profile_matching_cache_off', 'profile_matching_verify', 'programme_base64', 'programme_start'}
        # The native page supplies a project only for admission, never poll.
        try:
            params = await payload(request, None)
            if set(params) - permitted:
                raise ValueError()
            req = model.model_validate(params)
        except (ValueError, TypeError, RecursionError):
            raise _denied('Проверьте параметры просмотра.', 400) from None
        if 'project' in params:
            scope.check(params['project'])
        if family == 'view':
            if operation == 'start' and req.background is not True:
                raise _denied('Обновите данные со страницы просмотра.', 400)
            response = await run_in_threadpool(core._monitor_view_job, req, start=operation == 'start', _readonly=scope)
        elif family in {'contracts', 'card'}:
            response = await run_in_threadpool(core._monitor_cumulative_job, req, family='contracts',
                operation=operation, card_delivery=family == 'card', _readonly=scope)
        else:
            context = await run_in_threadpool(ledgers.snapshot_job_context, identity['project'])
            scope.validate_source(context)
            try:
                if family == 'corpus':
                    response = await run_in_threadpool(core._monitor_corpus_gpr_read,
                        identity['project'], core._monitor_cumulative_day(req.cut))
                    value = None
                elif family == 'schedule':
                    import developaid_monitor_pace as pace
                    value = await run_in_threadpool(pace.schedule_view, identity['project'], req.cut)
                else:
                    value = await run_in_threadpool(monitor.gantt, identity['project'], req.cut, req.upto)
            except (ValueError, FileNotFoundError):
                raise _denied('График проекта сейчас недоступен.', 404) from None
            scope.validate_source(context)
            if value is not None:
                response = JSONResponse(jsonable_encoder(value))
        scope.check()
        response.headers.update(PRIVATE)
        return response

    @router.get('/native-get/{path:path}', include_in_schema=False)
    async def native_get(path: str, request: Request):
        identity = await run_in_threadpool(actor, request, 'monitor')
        scope = _ReadScope(identity, grant)
        if path not in {'crew', 'daily/summary'}:
            raise _denied()
        field = 'date' if path == 'crew' else 'upto'
        query = request.query_params
        if (set(query) - {'project', field, 'session'} or query.get('session', '')
                or any(len(query.getlist(key)) != 1 for key in query)):
            raise _denied('Проверьте параметры просмотра.', 400)
        scope.check(query.get('project', ''))
        day = query.get(field, '')
        try:
            if dt.date.fromisoformat(day).isoformat() != day or day > dt.date.today().isoformat():
                raise ValueError()
        except ValueError:
            raise _denied('Выберите существующую дату.', 400) from None
        context = await run_in_threadpool(ledgers.snapshot_job_context, identity['project'])
        scope.validate_source(context)
        function = core._monitor_crew_read if path == 'crew' else core._monitor_daily_summary_read
        try:
            value = await run_in_threadpool(function, identity['project'], day)
        except (ValueError, FileNotFoundError, HTTPException):
            raise _denied('Данные о работах и численности сейчас недоступны.', 404) from None
        scope.validate_source(context)
        return JSONResponse(jsonable_encoder(value), headers=PRIVATE)

    @router.post("/api/{block}/snapshot", include_in_schema=False)
    async def snapshot(block: str, request: Request):
        identity = await run_in_threadpool(actor, request, block)
        value = await payload(request, {"date", "period"})
        date, period = value["date"], value["period"]
        try:
            if (type(date) is not str or dt.date.fromisoformat(date).isoformat() != date
                    or date > dt.date.today().isoformat() or period not in {"week", "month"}):
                raise ValueError()
        except (ValueError, TypeError):
            raise _denied("Выберите дату не позднее сегодняшней и период.", 422) from None
        context = {"grant": identity, "source": await run_in_threadpool(ledgers.snapshot_job_context, identity["project"])}
        try:
            result = await run_in_threadpool(lambda: store().start(
                identity["owner"], PROFILE, value,
                lambda: collect(identity, date, period, context), context=context,
                result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES))
            await run_in_threadpool(actor, request, block)
        except jobs.JobProblem as exc:
            raise _denied(exc.detail, exc.status) from None
        return JSONResponse(result, status_code=202 if result["pending"] else 200, headers=PRIVATE)

    @router.post("/api/{block}/result", include_in_schema=False)
    async def result(block: str, request: Request):
        identity = await run_in_threadpool(actor, request, block)
        value = await payload(request, {"ticket"})
        if type(value["ticket"]) is not str or not jobs.TICKET.fullmatch(value["ticket"]):
            raise _denied("Обновите данные проекта.", 400)
        try:
            result = await run_in_threadpool(store().poll, value["ticket"], identity["owner"], PROFILE)
            await run_in_threadpool(actor, request, block)
        except jobs.JobProblem as exc:
            raise _denied(exc.detail, exc.status) from None
        return JSONResponse(result, status_code=202 if result["pending"] else 200, headers=PRIVATE)

    @router.get("/{block}", include_in_schema=False)
    async def page(block: str, request: Request):
        try:
            identity = await run_in_threadpool(actor, request, block)
        except HTTPException as exc:
            return HTMLResponse(_page("Просмотр проекта", "<p role=alert>" + escape(str(exc.detail)) + "</p>"),
                                status_code=exc.status_code, headers=PRIVATE)
        title = SECTIONS[block][0]
        links = []
        for selected in SECTIONS:
            try:
                await run_in_threadpool(grant, identity["chat"], selected)
            except HTTPException:
                continue
            links.append('<a href="/demo-view/' + selected + '">' + escape(SECTIONS[selected][0]) + '</a>')
        if block == 'monitor':
            return HTMLResponse(_monitor_page(core.MONITOR_PAGE_HTML, identity['project'], links), headers=PRIVATE)
        body = ("<h1>" + escape(title) + "</h1><p>" + escape(identity["project"]) + " · Только просмотр</p>"
                + '<nav aria-label="Разделы приглашения">' + ' · '.join(links) + '</nav>'
                '<form id="viewForm"><label>Дата <input id="viewDate" type="date" required value="' + dt.date.today().isoformat() + '"></label> '
                '<label>Период <select id="viewPeriod"><option value="week">Неделя</option><option value="month">Месяц</option></select></label> '
                '<button>Обновить</button></form><p id="status" role="status" aria-live="polite"></p>'
                '<main id="content" data-view-block="' + _json_attribute(block) + '"></main>' + _SCRIPT)
        return HTMLResponse(_page(title, body), headers=PRIVATE)

    app.include_router(router)


def _page(title, body):
    return ('<!doctype html><html lang="ru"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>' + escape(title) + ' — DevelopAid</title><style>' + management.REPORT_STYLE +
            'body{max-width:1180px;margin:24px auto;padding:0 16px;font-family:system-ui,sans-serif}'
            'form{display:flex;flex-wrap:wrap;gap:12px;align-items:end}input,select,button{font:inherit;padding:8px}'
            'main{overflow-wrap:anywhere;min-width:0}table{max-width:100%}svg{max-width:100%;height:auto}'
            '@media(max-width:600px){main{overflow-x:auto}body{padding:0 12px}}'
            '</style></head><body>' + body + '</body></html>')


def _json_attribute(value):
    """JSON data inside a quoted HTML attribute, never executable source."""
    return escape(json.dumps(value, ensure_ascii=False, allow_nan=False), quote=True)


def _monitor_page(source, project, links):
    """Use the ordinary renderer, register, modal and complete card transport.

    The page's editor is not an access boundary. Its read-only bootstrap avoids
    stored credentials and directs reads to the closed server adapter above.
    """
    auth_start = source.index('function readStorage(')
    auth_end = source.index('let keyRejected=', auth_start)
    source = source[:auth_start] + ("function readStorage(){return ''}function session(){return ''}"
        "function adminKey(){return ''}function hasAuth(){return true}function auth(){return {session:'',key:''}}\n") + source[auth_end:]
    source = source.replace("fetch('/monitor/daily/summary?'+q", "fetch('/demo-view/native-get/daily/summary?'+q")
    source = source.replace("fetch('/monitor/crew?'+q", "fetch('/demo-view/native-get/crew?'+q")
    anchor = 'const monitorNavigation=createMonitorNavigation('
    if source.count(anchor) != 1 or source.count('monitorNavigation.restoreContext();initMonitorSections();') != 1:
        raise ValueError('Monitor read-only bootstrap is unavailable')
    source = source.replace(anchor, _MONITOR_READONLY_SCRIPT + '\n' + anchor, 1)
    source = source.replace('monitorNavigation.restoreContext();initMonitorSections();',
        'monitorNavigation.restoreContext();$("project").value=scopedProject;$("project").readOnly=true;initMonitorSections();', 1)
    if source.count('<body class="monitor-host">') != 1:
        raise ValueError('Monitor host boundary is unavailable')
    source = source.replace('<body class="monitor-host">',
        '<body class="monitor-host scoped-readonly" data-scoped-project="' + _json_attribute(project) + '">', 1)
    source = source.replace('</style>', _MONITOR_READONLY_STYLE + '</style>', 1)
    source = source.replace('<div class="wrap">', '<div class="wrap"><p class="scoped-invite-nav">' +
        escape(project) + ' · Только просмотр · ' + ' · '.join(links) + '</p>', 1)
    return source


_MONITOR_READONLY_STYLE = """
.scoped-readonly :is(.contour,.management-nav-shell,.monitor-global-shell,.management-shell,.monitor-app-nav,#loginBox,#setupCard,#dataTab,#gprDataButton,#scenarioCard,#doubtsCard,#scheduleConfirmationCard,#physicalScheduleCard,.contract-upload,.contract-term-form,#contractsUploadLink,#contractUploadArea,#contractsTerm,#contractsHeaderDate){display:none!important}
.scoped-readonly button{display:none!important}
.scoped-readonly :is(#refresh,#contractsRefresh,#monitorTab,#moneyTab,#contractsTab,#contractDialogClose,#contractDialogDocuments,.contract-open,.contract-more-toggle,.contract-risk-strip button){display:inline-flex!important}
.scoped-readonly :is(input[type=file],.contract-scan input,.contract-scan select,.contract-comparison-tools button){display:none!important}
.scoped-invite-nav{padding:10px 12px;border:1px solid #d0d5dd;border-radius:8px;background:#fff}
"""

_MONITOR_READONLY_SCRIPT = r"""
// The recipient's browser never reads a stored administrator credential.
const scopedProject=JSON.parse(document.body.dataset.scopedProject);
document.body.classList.add('scoped-readonly');
const scopedButtons='#refresh,#contractsRefresh,#monitorTab,#moneyTab,#contractsTab,#contractDialogClose,#contractDialogDocuments,.contract-open,.contract-more-toggle,.contract-risk-strip button';
syncAuthUi=function(){document.body.classList.add('auth-verified');$('loginBox').classList.add('hidden');$('privateArea').classList.remove('hidden');return true};
requireLogin=function(text){keyRejected=true;$('privateArea').classList.add('hidden');const note=document.querySelector('.scoped-invite-nav');if(note)note.textContent=text||'Откройте актуальную ссылку-приглашение.'};
checkAuthResponse=function(r,detail){if(r.status===401||r.status===403)requireLogin(detail)};
post=async function(path,p,options={}){if(!path.startsWith('/monitor/'))throw Error('Этот раздел не входит в ссылку.');const params={...(p||{})};delete params.key;delete params.session;if(params.project!==undefined&&params.project!==scopedProject)throw Error('Ссылка открывает только выбранный проект.');const controller=new AbortController(),timer=options.timeout?setTimeout(()=>controller.abort(),options.timeout):null;try{const r=await fetch('/demo-view/native/'+path.slice('/monitor/'.length),{method:'POST',cache:'no-store',credentials:'same-origin',headers:{'content-type':'application/json'},body:JSON.stringify(params),signal:controller.signal});let value;try{value=await r.json()}catch(e){throw Error('Ответ не прочитан полностью. Повторите запрос.')}if(!r.ok){checkAuthResponse(r,value.detail);throw Error(value.detail||'Просмотр сейчас недоступен.')}return value}finally{if(timer)clearTimeout(timer)}};
loadCumulativeHistory=async function(){};loadScheduleConfirmation=async function(){};loadPhysicalSchedule=async function(){};
for(const id of ['keyBtn','loginBtn','logoutBtn'])if($(id))$(id).onclick=()=>{};
const scopedHash=applyContractHash;
applyContractHash=function(){const raw=location.hash.slice(1),query=new URLSearchParams(raw.startsWith('contracts?')?raw.slice(10):raw);if(query.get('project')&&query.get('project')!==scopedProject){msg('viewMsg','Ссылка открывает только выбранный проект.','bad');return false}return scopedHash()};
function scopedControls(){for(const element of document.querySelectorAll('input,textarea,select'))if(!['project','cut','contractsSearch','contractsFilter','contractComparisonSearch','contractComparisonFilter'].includes(element.id))element.disabled=true;}
document.addEventListener('click',event=>{const button=event.target.closest('button'),link=event.target.closest('a');if(button&&!button.matches(scopedButtons)||link&&!link.getAttribute('href')?.startsWith('#')&&!link.getAttribute('href')?.startsWith('/demo-view/')){event.preventDefault();event.stopImmediatePropagation()}},true);
new MutationObserver(scopedControls).observe(document.body,{childList:true,subtree:true});scopedControls();
"""


_SCRIPT = """<script>
(()=>{'use strict';const status=document.getElementById('status'),content=document.getElementById('content'),block=JSON.parse(content.dataset.viewBlock);let generation=0;
async function call(action,value){const response=await fetch('/demo-view/api/'+block+'/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(value),credentials:'same-origin'});let data;try{data=await response.json()}catch(e){throw Error('Сервер не ответил. Повторите запрос.')}if(!response.ok)throw Error(data.detail||'Просмотр сейчас недоступен.');return data}
async function show(action,value,own){try{const data=await call(action,value);if(own!==generation)return;if(data.pending){status.textContent='Собираю данные проекта…';setTimeout(()=>{if(own===generation)show('result',{ticket:data.ticket},own)},1500);return}content.innerHTML=data.content.html;status.textContent='Данные на '+data.date+'. Только просмотр.'}catch(e){if(own===generation){content.replaceChildren();status.textContent=e.message}}}
function refresh(e){if(e)e.preventDefault();const own=++generation;content.replaceChildren();status.textContent='Собираю данные проекта…';show('snapshot',{date:document.getElementById('viewDate').value,period:document.getElementById('viewPeriod').value},own)}
document.getElementById('viewForm').addEventListener('submit',refresh);refresh();})();
</script>"""
