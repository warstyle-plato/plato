"""Недельный монитор действующего проекта: снимки, факты, график, вопросы.

Тела запросов Monitor*, маршруты /monitor/* (сметы, продажи, график и
его факт, работы, этапы, ежедневные отчёты, бригады, сценарии,
программа, предложения, вопросы и сомнения) и страница /monitor.

Не самостоятельный модуль. `main_legacy.py` выполняет этот файл в своём
пространстве имён на том месте, где этот код стоял раньше
(`_engine_part("monitor")`), поэтому здесь видны все имена движка,
а подмены `core.<имя>` из `main.py` и тестов действуют и на этот код.
Отдельно не импортировать: второй импорт поднял бы вторую копию движка.
"""
# ruff: noqa

# --- недельный монитор действующего проекта ---------------------------------
#
# Файлы приходят снимками и хранятся все: почти каждое расхождение, которое мы
# разбирали на Гродненской, оказалось не ошибкой методики, а тем, что выгрузки
# сняты в разные моменты. Прошлое к тому же переписывают — между РСС на 30.06 и
# на 20.08 из мая ушло 124,2 млн ₽, а в июнь пришло 38,1, — и заметить это
# можно только сравнением двух снимков.
#
# Файл приходит base64 в теле, а не multipart: остальные загрузки в этом
# сервисе устроены так же, и заводить вторую форму приёма незачем.
#
# Маршруты скрыты из схемы и живут за тем же входом, что проекты и Платон:
# здесь сметы, договоры и контрагенты действующего проекта, и открытым это
# быть не может. Без токена бота гейт честно выключен, а не заперт для всех.


class MonitorEstimateRequest(BaseModel):
    project: str
    taken_at: str
    content_base64: str
    filename: str = ""
    session: str = ""
    key: str = ""


class MonitorBudgetFileRequest(BaseModel):
    project: str
    name: str = ""
    session: str = ""
    key: str = ""


class MonitorSalesRequest(BaseModel):
    project: str
    taken_at: str
    rows: list[dict[str, Any]] = []
    content_base64: str = ""
    session: str = ""
    key: str = ""


from pydantic import Field as _MonitorProfileField


class MonitorViewRequest(BaseModel):
    project: str
    cut: str
    programme_base64: str = ""
    programme_start: str = ""
    session: str = ""
    key: str = ""
    background: bool = False
    profile_python: bool = _MonitorProfileField(default=False, strict=True)
    ticket: str = ""


class MonitorScheduleRequest(BaseModel):
    project: str
    taken_at: str
    gpr_base64: str
    pm_base64: str = ""
    session: str = ""
    key: str = ""


from pydantic import Field as _ScheduleVersionField


class MonitorScheduleVersionPreviewRequest(BaseModel):
    project: str = _ScheduleVersionField(min_length=1, max_length=200)
    effective_from: str = _ScheduleVersionField(pattern=r'^\d{4}-\d{2}-\d{2}$')
    gpr_base64: str = _ScheduleVersionField(min_length=1, max_length=28 * 1024 * 1024)
    session: str = _ScheduleVersionField(default='', max_length=4096)
    key: str = _ScheduleVersionField(default='', max_length=4096)
    owner_rnv_date: str | None = _ScheduleVersionField(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    owner_rnv_note: str | None = _ScheduleVersionField(default=None, max_length=1000)
    baseline_scope: str | None = _ScheduleVersionField(default=None, pattern=r'^(full_schedule|remaining_work)$')
    audit_cut: str | None = _ScheduleVersionField(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')


class MonitorScheduleVersionApproveRequest(MonitorScheduleVersionPreviewRequest):
    expected_previous_sha256: str = _ScheduleVersionField(pattern=r'^[0-9a-f]{64}$')
    expected_source_sha256: str = _ScheduleVersionField(pattern=r'^[0-9a-f]{64}$')
    expected_owner_rnv_revision: int | None = _ScheduleVersionField(default=None, strict=True, ge=0)


class MonitorGanttRequest(BaseModel):
    project: str
    cut: str
    upto: str = ""
    session: str = ""
    key: str = ""


class MonitorScenarioRequest(BaseModel):
    project: str
    cut: str
    kind: str
    wbs: str = ""
    days: int = 0
    acceleration_pct: float = 20.0
    session: str = ""
    key: str = ""


class MonitorProgrammeRequest(BaseModel):
    project: str
    taken_at: str
    start: str
    content_base64: str
    session: str = ""
    key: str = ""


class MonitorProposalRequest(BaseModel):
    project: str
    taken_at: str
    start: str
    code: str
    sheet: str
    content_base64: str
    session: str = ""
    key: str = ""


def _monitor_programme(req: MonitorViewRequest) -> dict[str, Any] | None:
    """Производственная программа, если её прислали.

    Первый месяц задаётся явно: в шапке шахматки стоит «июль» без года, и
    ошибка на двенадцать месяцев не видна ни в одной сумме.
    """
    if not req.programme_base64:
        return None
    if not req.programme_start:
        raise HTTPException(400, "для программы нужен её первый месяц")
    blob = io.BytesIO(base64.b64decode(req.programme_base64))
    return developaid_actuals.read_programme(blob, req.programme_start)


@app.post("/monitor/estimate", include_in_schema=False)
def monitor_store_estimate(req: MonitorEstimateRequest) -> dict[str, Any]:
    """Положить выгрузку РСС снимком на её дату."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.store_estimate(
            req.project, base64.b64decode(req.content_base64),
            req.taken_at, req.filename)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/retention", include_in_schema=False)
def monitor_store_retention(req: MonitorEstimateRequest) -> dict[str, Any]:
    """Положить реестр гарантийных удержаний.

    ГУ стоят в лимите РСС полной стоимостью договора, а платятся после
    погашения ПФ: в стройке эти деньги потрачены не будут. Без реестра этот
    скрытый резерв не виден никому.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.store_retention(
            req.project, base64.b64decode(req.content_base64),
            req.taken_at, req.filename)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/sales", include_in_schema=False)
def monitor_store_sales(req: MonitorSalesRequest) -> dict[str, Any]:
    """Положить продажи. Они приходят отдельно: книга обновляется реже РСС."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        if req.content_base64:
            return developaid_monitor.store_sales_file(
                req.project, base64.b64decode(req.content_base64), req.taken_at)
        return developaid_monitor.store_sales(req.project, req.rows, req.taken_at)
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/monitor/snapshots", include_in_schema=False)
def monitor_snapshots(project: str, session: str = "", key: str = "") -> dict[str, Any]:
    _require_team_access(session, key, "Монитор проекта", write=False)
    return developaid_monitor.snapshots(project)


@app.post("/monitor/audit/sources", include_in_schema=False)
async def monitor_audit_sources(request: Request) -> Response:
    """Bounded original financial sources; strict owner key, no parsing/writes."""
    private = {"Cache-Control": "private, no-store"}
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 16384:
                raw = bytearray()
                break
            raw.extend(chunk)
        try:
            initial = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            initial = {}
        initial = initial if isinstance(initial, dict) else {}
        key = initial.get("key", "")
        session = initial.get("session", "")
        key = key if isinstance(key, str) and len(key) <= 4096 else ""
        session = session if isinstance(session, str) and len(session) <= 4096 else ""
        # This exact existing gate has no team/demo/Telegram fallback.
        _require_admin_key(key, "Монитор проекта", session)
        import developaid_cached_source_audit as audit
        from fastapi.concurrency import run_in_threadpool
        try:
            selected = audit.parse_request(bytes(raw), "finance")
            result = await run_in_threadpool(
                audit.capture_finance, Path(developaid_monitor._SNAPSHOT_DIR).absolute(),
                runtime={"commit": COMMIT, "version": VERSION},
                project=selected["project"], cut=selected["cut"],
                slug_function=developaid_monitor._slug)
            return JSONResponse(result, headers=private)
        except audit.AuditError as exc:
            limit = exc.code in {"file_too_large", "read_budget", "source_size_limit", "capture_too_large"}
            status = 413 if limit else 400 if exc.code.startswith(("invalid_", "unsupported_")) else 409
            return JSONResponse({"detail": "Закрытая выгрузка источников не сформирована.",
                                 "code": exc.code}, status_code=status, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except Exception:
        return JSONResponse({"detail": "Закрытая выгрузка источников сейчас недоступна.",
                             "code": "capture_unavailable"}, status_code=503, headers=private)


@app.post("/monitor/view", include_in_schema=False)
def monitor_view(req: MonitorViewRequest) -> dict[str, Any]:
    """Срез и тренд по нему. Считает сервер, страница только рисует."""
    if req.profile_python and not req.background:
        _require_admin_key(req.key, 'Диагностика Монитора', req.session)
        raise HTTPException(400, 'Диагностика Python доступна только для фоновой сборки.',
                            headers={'Cache-Control': 'private, no-store'})
    if req.background:
        return _monitor_view_job(req, start=True)
    _require_team_access(req.session, req.key, "Монитор проекта", write=False)
    programme = _monitor_programme(req)
    selection_day = developaid_monitor._day(req.cut)
    try:
        return {
            "snapshot": developaid_monitor.build(
                req.project, cut=req.cut, programme=programme,
                upto=selection_day.isoformat() if selection_day else ""),
            "trend": developaid_monitor.trend(
                req.project, cut=req.cut, programme=programme),
        }
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))


async def _monitor_admin_expenses_source_job(request: Request, *, start: bool,
                                           saved_snapshot: bool = False) -> Response:
    """Explicit admin-only source proof, independent of the financial widget."""
    import secrets as _secrets
    import datetime as _dt
    import developaid_management_report_jobs as jobs

    private = {"Cache-Control": "private, no-store"}
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk) > 12288:
                raise HTTPException(413, "Запрос проверки источника слишком большой.")
            raw.extend(chunk)
        try:
            initial = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            initial = {}
        initial = initial if isinstance(initial, dict) else {}
        key, session = initial.get("key", ""), initial.get("session", "")
        key = key if isinstance(key, str) and len(key) <= 4096 else ""
        session = session if isinstance(session, str) and len(session) <= 4096 else ""
        _require_admin_key(key, "Проверка источника АХР", session)
        # Source readers and job storage are entered only after the strict key
        # gate. Extra fields cannot turn this into a file/range export API.
        import developaid_cached_source_audit as audit
        import developaid_admin_expenses_source as source
        try:
            params = audit._json(bytes(raw))
            fields = {"project"} if saved_snapshot else {"project", "cut"}
            allowed = {"key", "session", "ticket"} | (fields if start else set())
            if not isinstance(params, dict) or set(params)-allowed:
                raise ValueError()
            if not isinstance(params.get("session", ""), str) or len(params.get("session", "")) > 4096:
                raise ValueError()
            ticket = params.get("ticket", "")
            if not isinstance(ticket, str) or ticket and not jobs.TICKET.fullmatch(ticket):
                raise ValueError()
            if start:
                project, cut = params.get("project"), params.get("cut")
                if not isinstance(project, str) or not project.strip() or len(project) > 200:
                    raise ValueError()
                if not saved_snapshot and (not isinstance(cut, str) or _dt.date.fromisoformat(cut).isoformat() != cut):
                    raise ValueError()
            elif not ticket:
                raise ValueError()
        except (ValueError, TypeError, audit.AuditError):
            raise HTTPException(400, "Проверьте проект, дату и номер проверки источника.") from None
        profile = source.SAVED_PURPOSE if saved_snapshot else source.PURPOSE
        owner = jobs.owner_binding(_env_str("DEVELOPAID_ADMIN_KEY", "").strip(), session, profile)
        store = jobs.Store(developaid_monitor._SNAPSHOT_DIR / ".admin_ahr_source_jobs")
        if start:
            def collect():
                try:
                    if saved_snapshot:
                        projection = source.capture_saved_snapshot(project.strip(), runtime={"version": VERSION, "commit": COMMIT})
                    else:
                        projection = source.capture(project.strip(), cut, runtime={"version": VERSION, "commit": COMMIT})
                    return {"ok": True, "source_projection": projection}
                except source.SourceProblem as exc:
                    return {"ok": False, "code": exc.code,
                            "detail": "Ограниченная проверка источника АХР не сформирована."}
            context = {"project": project.strip(), "purpose": profile, "click": ticket or _secrets.token_hex(16)}
            if not saved_snapshot:
                context['cut'] = cut
            result = store.start(owner, profile, context, collect, ticket)
        else:
            result = store.poll(ticket, owner, profile)
        if result["pending"]:
            result["detail"] = ("Читаю сохранённые ячейки АХР без утверждения их даты и исторической применимости."
                if saved_snapshot else "Читаю исходные ячейки АХР. Финансовый расчёт не запускается.")
        return JSONResponse(result, status_code=202 if result["pending"] else 200, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except jobs.JobProblem as exc:
        raise HTTPException(exc.status, "Проверка источника не найдена или временно недоступна.",
                            headers=private) from None
    except (OSError, ValueError):
        raise HTTPException(503, "Проверка источника временно недоступна.", headers=private) from None


@app.post("/monitor/audit/admin-expenses", include_in_schema=False)
async def monitor_admin_expenses_source(request: Request) -> Response:
    return await _monitor_admin_expenses_source_job(request, start=True)


@app.post("/monitor/audit/admin-expenses/result", include_in_schema=False)
async def monitor_admin_expenses_source_result(request: Request) -> Response:
    return await _monitor_admin_expenses_source_job(request, start=False)

async def _monitor_budget_funding_source_job(request: Request, *, start: bool) -> Response:
    """Fixed admin-only cached B/P/L observations; no export or financial acceptance."""
    import secrets as _secrets
    import datetime as _dt
    import developaid_management_report_jobs as jobs

    private = {"Cache-Control": "private, no-store"}
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk) > 12288:
                raise HTTPException(413, "Запрос проверки источника слишком большой.")
            raw.extend(chunk)
        try:
            initial = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            initial = {}
        initial = initial if isinstance(initial, dict) else {}
        key, session = initial.get("key", ""), initial.get("session", "")
        key = key if isinstance(key, str) and len(key) <= 4096 else ""
        session = session if isinstance(session, str) and len(session) <= 4096 else ""
        _require_admin_key(key, "Проверка источников бюджета и оплат", session)
        # Source readers and job storage are entered only after the strict key
        # gate. Extra fields cannot turn this into a file/range export API.
        import developaid_cached_source_audit as audit
        import developaid_budget_funding_source as source
        try:
            params = audit._json(bytes(raw))
            allowed = {"key", "session", "ticket"} | ({"project", "cut"} if start else set())
            if not isinstance(params, dict) or set(params)-allowed:
                raise ValueError()
            if not isinstance(params.get("session", ""), str) or len(params.get("session", "")) > 4096:
                raise ValueError()
            ticket = params.get("ticket", "")
            if not isinstance(ticket, str) or ticket and not jobs.TICKET.fullmatch(ticket):
                raise ValueError()
            if start:
                project, cut = params.get("project"), params.get("cut")
                if not isinstance(project, str) or not project.strip() or len(project) > 200 \
                        or any(c in project for c in ("/", "\\", "\0")):
                    raise ValueError()
                if not isinstance(cut, str) or _dt.date.fromisoformat(cut).isoformat() != cut \
                        or _dt.date.fromisoformat(cut) > _dt.date.today():
                    raise ValueError()
            elif not ticket:
                raise ValueError()
        except (ValueError, TypeError, audit.AuditError):
            raise HTTPException(400, "Проверьте проект, дату и номер проверки источника.") from None
        profile = source.PURPOSE
        owner = jobs.owner_binding(_env_str("DEVELOPAID_ADMIN_KEY", "").strip(), session, profile)
        store = jobs.Store(developaid_monitor._SNAPSHOT_DIR / ".admin_budget_funding_source_jobs")
        if start:
            def collect():
                try:
                    return {"ok": True, "source_projection": source.capture(project.strip(), cut,
                        runtime={"version": VERSION, "commit": COMMIT})}
                except source.SourceProblem as exc:
                    failed = {"ok": False, "code": exc.code,
                              "detail": "Ограниченная проверка источников бюджета и оплат не сформирована."}
                    diagnostic = source.failure_diagnostic(exc)
                    if diagnostic is not None:
                        failed['diagnostic'] = diagnostic
                    return failed
            result = store.start(owner, profile, {"project": project.strip(), "cut": cut,
                "purpose": profile, "click": ticket or _secrets.token_hex(16)}, collect, ticket)
        else:
            result = store.poll(ticket, owner, profile)
        if result["pending"]:
            result["detail"] = "Читаю ограниченные сохранённые ячейки бюджета и оплат. Финансовая приёмка не выполняется."
        return JSONResponse(result, status_code=202 if result["pending"] else 200, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except jobs.JobProblem as exc:
        raise HTTPException(exc.status, "Проверка источника не найдена или временно недоступна.",
                            headers=private) from None
    except (OSError, ValueError):
        raise HTTPException(503, "Проверка источника временно недоступна.", headers=private) from None


@app.post("/monitor/audit/budget-funding", include_in_schema=False)
async def monitor_budget_funding_source(request: Request) -> Response:
    return await _monitor_budget_funding_source_job(request, start=True)


@app.post("/monitor/audit/budget-funding/result", include_in_schema=False)
async def monitor_budget_funding_source_result(request: Request) -> Response:
    return await _monitor_budget_funding_source_job(request, start=False)


async def _monitor_budget_funding_layout_job(request: Request, *, start: bool) -> Response:
    """Fixed metadata-only layout proof; never call the financial source capture."""
    import developaid_management_report_jobs as jobs
    private = {"Cache-Control": "private, no-store"}
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 12288:
                raise HTTPException(413, "Запрос проверки структуры слишком большой.")
            raw.extend(chunk)
        try:
            initial = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            initial = {}
        initial = initial if isinstance(initial, dict) else {}
        key, session = initial.get("key", ""), initial.get("session", "")
        key = key if isinstance(key, str) and len(key) <= 4096 else ""
        session = session if isinstance(session, str) and len(session) <= 4096 else ""
        _require_admin_key(key, "Проверка структуры сохранённого листа", session)
        # Producer hashing, source reads and job storage follow the key gate.
        import developaid_budget_funding_layout_proof as layout
        try:
            params = layout.parse_request(bytes(raw), start=start)
            if start:
                layout.validate_bindings(params["expected"], {"version": VERSION, "commit": COMMIT})
        except layout.LayoutProblem as exc:
            raise HTTPException(400 if exc.code == "request_invalid" else 409,
                                "Проверьте параметры и версию проверки структуры.") from None
        profile = layout.PURPOSE
        owner = jobs.owner_binding(_env_str("DEVELOPAID_ADMIN_KEY", "").strip(), session, profile)
        store = jobs.Store(developaid_monitor._SNAPSHOT_DIR / ".admin_budget_funding_layout_proof_jobs")
        if start:
            def collect():
                return {"layout_proof": layout.capture_layout_proof(
                    params["project"].strip(), params["cut"], params["expected"],
                    runtime={"version": VERSION, "commit": COMMIT})}
            # Credential-free request fingerprint; separate profile and supplied ticket.
            selection = {name: params[name] for name in ("project", "cut", "purpose", "scope", "expected")}
            selection["click"] = params["ticket"]
            result = store.start(owner, profile, selection, collect, params["ticket"])
        else:
            result = store.poll(params["ticket"], owner, profile)
        if result["pending"]:
            result["detail"] = "Проверка структуры сохранённого листа выполняется."
        if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode()) > layout.MAX_WIRE:
            raise HTTPException(503, "Проверка структуры временно недоступна.")
        return JSONResponse(result, status_code=202 if result["pending"] else 200, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except jobs.JobProblem as exc:
        raise HTTPException(exc.status, "Проверка структуры не найдена или временно недоступна.",
                            headers=private) from None
    except (OSError, ValueError):
        raise HTTPException(503, "Проверка структуры временно недоступна.", headers=private) from None


@app.post("/monitor/audit/budget-funding/layout", include_in_schema=False)
async def monitor_budget_funding_layout(request: Request) -> Response:
    return await _monitor_budget_funding_layout_job(request, start=True)


@app.post("/monitor/audit/budget-funding/layout/result", include_in_schema=False)
async def monitor_budget_funding_layout_result(request: Request) -> Response:
    return await _monitor_budget_funding_layout_job(request, start=False)


@app.post("/monitor/audit/admin-expenses/saved-snapshot", include_in_schema=False)
async def monitor_admin_expenses_saved_snapshot(request: Request) -> Response:
    return await _monitor_admin_expenses_source_job(request, start=True, saved_snapshot=True)


@app.post("/monitor/audit/admin-expenses/saved-snapshot/result", include_in_schema=False)
async def monitor_admin_expenses_saved_snapshot_result(request: Request) -> Response:
    return await _monitor_admin_expenses_source_job(request, start=False, saved_snapshot=True)


@app.post("/monitor/audit/admin-expenses/saved-snapshot", include_in_schema=False)
async def monitor_admin_expenses_saved_snapshot(request: Request) -> Response:
    return await _monitor_admin_expenses_source_job(request, start=True, saved_snapshot=True)


@app.post("/monitor/audit/admin-expenses/saved-snapshot/result", include_in_schema=False)
async def monitor_admin_expenses_saved_snapshot_result(request: Request) -> Response:
    return await _monitor_admin_expenses_source_job(request, start=False, saved_snapshot=True)


class MonitorViewResultRequest(BaseModel):
    ticket: str
    session: str = ""
    key: str = ""


def _monitor_view_job(req, *, start: bool, _readonly=None) -> Response:
    """Short authenticated requests; the page needs one current view, not trend."""
    import datetime as _dt
    import secrets as _secrets
    from fastapi.encoders import jsonable_encoder
    import developaid_management_report_jobs as jobs

    private = {"Cache-Control": "private, no-store"}
    try:
        profile_python = start and getattr(req, 'profile_python', False)
        if profile_python:
            _require_admin_key(req.key, 'Диагностика Монитора', req.session)
        if _readonly is None:
            _require_team_access(req.session, req.key, "Монитор проекта", write=False)
        else:
            _readonly.check(req.project if start else None)
        profile = "demo" if demo_session_chat(req.session) else "admin"
        owner = (jobs.owner_binding(_env_str("DEVELOPAID_ADMIN_KEY", "").strip(), req.session, profile)
                 if _readonly is None else _readonly.owner(profile))
        import developaid_monitor_ledgers as _job_ledgers
        validate_source = (_job_ledgers.validate_snapshot_job_context if _readonly is None
                           else _readonly.validate_source)
        store = jobs.Store(developaid_monitor._SNAPSHOT_DIR / (".view_jobs" if _readonly is None else ".demo_view_native_jobs"),
                           context_validator=validate_source)
        if start:
            project = req.project.strip()
            try:
                cut = _dt.date.fromisoformat(req.cut).isoformat()
                if cut != req.cut or not project or len(project) > 200:
                    raise ValueError()
            except ValueError:
                raise HTTPException(400, "Выберите проект и существующую дату среза.") from None
            # A fresh click may follow a source/fact change while an older
            # calculation is running. Only retries of this ticket reuse it.
            payload = {"project": project, "cut": cut,
                       "click": req.ticket or _secrets.token_hex(16)}
            if profile_python:
                import developaid_monitor_python_profile as python_profile
                payload['diagnostics'] = python_profile.PURPOSE
            source_context = _job_ledgers.snapshot_job_context(project)
            def build():
                validate_source(source_context)
                def snapshot():
                    return {"snapshot": jsonable_encoder(developaid_monitor.build(project, cut=cut, upto=cut))}
                if profile_python:
                    import developaid_monitor_python_profile as python_profile
                    result, diagnostics = python_profile.run(snapshot)
                    value = {**result, 'diagnostics': diagnostics}
                else:
                    value = snapshot()
                validate_source(source_context)
                return value
            # Full snapshots can contain several complete financial and GPR
            # projections. Keep every field within a bounded, server-owned
            # budget; other job families retain their existing limits.
            result = store.start(owner, profile, payload, build, req.ticket,
                                 result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES, context=source_context)
        else:
            result = store.poll(req.ticket, owner, profile)
        if result["pending"]:
            result["detail"] = "Готовлю план и факт проекта. Можно оставить страницу открытой."
        if _readonly is not None:
            _readonly.check()
        return JSONResponse(status_code=202 if result["pending"] else 200,
                            content=result, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except jobs.JobProblem as exc:
        messages = {400: "Неверный номер расчёта. Обновите срез.",
                    404: "Расчёт не найден или срок хранения истёк. Обновите срез.",
                    409: "Этот расчёт относится к другому проекту или дате. Обновите срез.",
                    429: "Сервер занят другими расчётами. Повторите чуть позже."}
        if exc.code:
            private["X-Monitor-Job-Error"] = exc.code
        detail = (jobs.SOURCE_CHANGED_DETAIL if exc.code == "source_changed" else "Полный расчёт не удалось передать: результат превышает допустимый размер. "
                  "Обратитесь к администратору." if exc.code == "result_too_large" else
                  messages.get(exc.status, "Не удалось рассчитать план и факт проекта. Обновите срез."))
        raise HTTPException(exc.status, detail, headers=private) from None
    except (OSError, ValueError):
        raise HTTPException(503, "Расчёт Монитора сейчас недоступен. Повторите чуть позже.",
                            headers=private) from None


@app.post("/monitor/view/result", include_in_schema=False)
def monitor_view_result(req: MonitorViewResultRequest) -> Response:
    return _monitor_view_job(req, start=False)


@app.get("/monitor/rewritten", include_in_schema=False)
def monitor_rewritten(project: str, first: str, second: str,
                      session: str = "", key: str = "") -> dict[str, Any]:
    """Что переписали в прошлом между двумя снимками."""
    _require_team_access(session, key, "Монитор проекта", write=False)
    try:
        return developaid_monitor.moved_between_snapshots(project, first, second)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))


@app.post("/monitor/schedule", include_in_schema=False)
def monitor_store_schedule(req: MonitorScheduleRequest) -> dict[str, Any]:
    """Положить график работ снимком: очищенный ГПР и выгрузку планировщика.

    Файла два: ГПР несёт код РСС при каждой работе, выгрузка планировщика —
    базовый план и фактические даты. Без второй Гант рисует только текущий
    план, и снимок про это честно говорит.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.store_schedule(
            req.project, base64.b64decode(req.gpr_base64),
            base64.b64decode(req.pm_base64) if req.pm_base64 else None,
            req.taken_at)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def _monitor_schedule_version(req, *, approve=False):
    _require_team_access(req.session, req.key, 'Монитор проекта', write=approve)
    import developaid_schedule_versions as versions
    try:
        data = base64.b64decode(req.gpr_base64, validate=True)
        options = {key: getattr(req, key) for key in ('owner_rnv_date', 'owner_rnv_note', 'baseline_scope')
                   if getattr(req, key) is not None}
        if req.audit_cut is not None:
            if approve:
                raise ValueError('Историческая проверка выполняется только при предварительном просмотре.')
            options['audit_cut'] = req.audit_cut
        if approve and req.expected_owner_rnv_revision is not None:
            options['expected_owner_rnv_revision'] = req.expected_owner_rnv_revision
        result = (developaid_monitor.approve_schedule_version(
            req.project, data, req.effective_from,
            expected_previous_sha256=req.expected_previous_sha256,
            expected_source_sha256=req.expected_source_sha256,
            author=_monitor_note_author(req.session, req.key), **options) if approve else
            developaid_monitor.schedule_version_preview(req.project, data, req.effective_from, **options))
        return JSONResponse(content=result, headers={'Cache-Control': 'private, no-store'})
    except versions.ScheduleVersionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(503, 'Версии утверждённого ГПР сейчас недоступны. Повторите запрос.') from None


@app.post('/monitor/schedule/version-preview', include_in_schema=False)
def monitor_schedule_version_preview(req: MonitorScheduleVersionPreviewRequest) -> Response:
    return _monitor_schedule_version(req)


@app.post('/monitor/schedule/version-approve', include_in_schema=False)
def monitor_schedule_version_approve(req: MonitorScheduleVersionApproveRequest) -> Response:
    return _monitor_schedule_version(req, approve=True)


class MonitorGprDateCorrection(BaseModel):
    model_config = {'extra': 'forbid'}
    cell: str
    expected_raw: str | None
    value: str
    note: str


class MonitorSavedGprSourceRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    project: str
    source_sha256: str
    expected_active_sha256: str
    expected_revision: int
    effective_from: str
    corrections: list[MonitorGprDateCorrection] = []
    expected_prepared_sha256: str = ''
    session: str = ''
    key: str = ''


@developaid_monitor.approved_schedule_read
def _monitor_saved_gpr_source(req, *, approve=False):
    """Server-known source identity only; no workbook/path crosses the wire."""
    private = {'Cache-Control': 'private, no-store'}
    import developaid_schedule_versions as versions
    try:
        _require_team_access(req.session, req.key, 'Монитор проекта', write=approve)
        if not req.project.strip() or len(req.project) > 200 or len(req.corrections) > 100:
            raise ValueError('Выберите проект и не более 100 явных исправлений дат.')
        import developaid_gpr_source_prepare as prepare
        result = prepare.prepare(req.project.strip(), req.source_sha256,
            expected_active_sha256=req.expected_active_sha256, expected_revision=req.expected_revision,
            corrections=[c.model_dump() for c in req.corrections])
        preview = developaid_monitor.schedule_version_preview(req.project.strip(), result['data'], req.effective_from)
        if approve:
            saved = developaid_monitor.approve_schedule_version(req.project.strip(), result['data'], req.effective_from,
                expected_previous_sha256=req.expected_active_sha256,
                expected_source_sha256=req.expected_prepared_sha256,
                expected_revision=req.expected_revision, author=_monitor_note_author(req.session, req.key))
            return JSONResponse(content={'saved': saved, 'review': result['manifest'], 'applied': True}, headers=private)
        return JSONResponse(content={'preview': preview, 'review': result['manifest'], 'applied': False}, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except versions.ScheduleVersionConflict as exc:
        raise HTTPException(409, str(exc), headers=private) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc), headers=private) from None
    except OSError:
        raise HTTPException(503, 'Сохранённые источники сейчас недоступны.', headers=private) from None


@app.post('/monitor/schedule/saved-source-preview', include_in_schema=False)
def monitor_saved_gpr_source_preview(req: MonitorSavedGprSourceRequest) -> Response:
    return _monitor_saved_gpr_source(req)


@app.post('/monitor/schedule/saved-source-approve', include_in_schema=False)
def monitor_saved_gpr_source_approve(req: MonitorSavedGprSourceRequest) -> Response:
    return _monitor_saved_gpr_source(req, approve=True)


from pydantic import Field as _ReadinessField


class MonitorReadinessProfileRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    project: str
    configuration: dict
    expected_source_sha256: str
    expected_source_revision: int = _ReadinessField(strict=True, ge=0)
    expected_revision: int = _ReadinessField(strict=True, ge=0)
    expected_profile_sha256: str = ''
    key: str = ''
    session: str = ''


@developaid_monitor.approved_schedule_read
def _monitor_readiness_profile(req, *, save=False):
    private = {'Cache-Control': 'private, no-store'}
    import developaid_schedule_readiness as readiness
    import developaid_schedule_versions as versions
    try:
        _require_team_access(req.session, req.key, 'Монитор проекта', write=save)
        if not req.project.strip() or len(req.project) > 200 or len(json.dumps(req.configuration)) > 2*1024*1024:
            raise ValueError('Укажите проект и ограниченный профиль состава и весов.')
        options = dict(expected_source_sha256=req.expected_source_sha256,
                       expected_source_revision=req.expected_source_revision, expected_revision=req.expected_revision)
        if save:
            result = readiness.save(req.project.strip(), req.configuration, **options,
                expected_profile_sha256=req.expected_profile_sha256, author=_monitor_note_author(req.session, req.key))
        else:
            prepared = readiness.preview(req.project.strip(), req.configuration, **options)
            result = {key: value for key, value in prepared.items() if key != 'profile'}
        return JSONResponse(content=result, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except versions.ScheduleVersionConflict as exc:
        raise HTTPException(409, str(exc), headers=private) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc), headers=private) from None
    except OSError:
        raise HTTPException(503, 'Профиль готовности сейчас недоступен.', headers=private) from None


@app.post('/monitor/readiness/profile-preview', include_in_schema=False)
def monitor_readiness_profile_preview(req: MonitorReadinessProfileRequest) -> Response:
    return _monitor_readiness_profile(req)


@app.post('/monitor/readiness/profile-save', include_in_schema=False)
def monitor_readiness_profile_save(req: MonitorReadinessProfileRequest) -> Response:
    return _monitor_readiness_profile(req, save=True)


class MonitorReadinessEditorRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    project: str
    full_source_sha256: str = ''
    key: str = ''
    session: str = ''


@app.post('/monitor/readiness/editor', include_in_schema=False)
@developaid_monitor.approved_schedule_read
def monitor_readiness_editor(req: MonitorReadinessEditorRequest) -> Response:
    private = {'Cache-Control': 'private, no-store'}
    try:
        _require_team_access(req.session, req.key, 'Монитор проекта')
        if not req.project.strip() or len(req.project) > 200:
            raise ValueError('Выберите проект.')
        import developaid_schedule_readiness as readiness
        return JSONResponse(content=readiness.editor(req.project.strip(), full_source_sha256=req.full_source_sha256), headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc), headers=private) from None
    except OSError:
        raise HTTPException(503, 'Сохранённый полный ГПР или профиль пока недоступен.', headers=private) from None


class MonitorNotesRequest(BaseModel):
    project: str
    note_id: str = ""
    topic: str = ""
    text: str | None = None
    status: str | None = None
    remove: bool = False
    session: str = ""
    key: str = ""


class MonitorPhotosRequest(BaseModel):
    project: str
    kind: str = "week"
    end: str = ""
    photo_id: str = ""
    chosen: bool | None = None
    session: str = ""
    key: str = ""


class MonitorReportRequest(BaseModel):
    project: str
    kind: str = "week"
    end: str = ""
    # Не передан — сводка берёт сохранённую связь проекта (`/monitor/report/link`).
    sales_project: str | None = None
    session: str = ""
    key: str = ""


class MonitorScheduleFactRequest(BaseModel):
    project: str
    taken_at: str
    content_base64: str
    expected_source_sha256: str = ''
    session: str = ""
    key: str = ""


class MonitorScheduleFactDayRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    preview: bool = False
    kind: str = ''
    source_id: str = ''
    project: str
    taken_at: str
    session: str = ""
    key: str = ""


class MonitorWorkFactRequest(BaseModel):
    project: str
    taken_at: str
    rows: list[dict[str, Any]] = []
    expected_source_sha256: str = ''
    session: str = ""
    key: str = ""


@app.post("/monitor/work-fact", include_in_schema=False)
def monitor_store_work_fact(req: MonitorWorkFactRequest) -> dict[str, Any]:
    """Точечный факт по работе ГПР — процент, введённый на странице."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.store_work_fact(
            req.project, req.rows, req.taken_at, expected_source_sha256=req.expected_source_sha256)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class MonitorStageCloseRequest(BaseModel):
    project: str
    taken_at: str
    object_query: str = ""
    expected_source_sha256: str = ''
    session: str = ""
    key: str = ""


class MonitorFinanceBaselineRequest(MonitorScheduleFactRequest):
    file_name: str = ""


@app.post("/monitor/finance-baseline", include_in_schema=False)
def monitor_replace_finance(req: MonitorFinanceBaselineRequest) -> dict[str, Any]:
    """Заменить финкнигу утверждённым пересчётом; прежняя уходит в историю."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.replace_finance_baseline(
            req.project, base64.b64decode(req.content_base64), req.taken_at, req.file_name)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class MonitorFinanceUnitRequest(BaseModel):
    project: str
    unit: str = ''
    expected_source_sha256: str = ''
    session: str = ''
    key: str = ''


@app.post('/monitor/finance-unit', include_in_schema=False)
def monitor_finance_unit(req: MonitorFinanceUnitRequest) -> dict[str, Any]:
    _require_team_access(req.session, req.key, 'Монитор проекта')
    import developaid_finance_units as finance_units
    try:
        return finance_units.configure(req.project, req.unit,
            expected_source_sha256=req.expected_source_sha256)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class MonitorDoubtsRequest(BaseModel):
    project: str
    cut: str
    session: str = ""
    key: str = ""


class MonitorAskRequest(BaseModel):
    message: str
    session: str = ""
    key: str = ""
    # Разговор, а не один ответ: реплики, а не числа — числа едут свежими в
    # самом вопросе, потому что срез мог смениться между репликами.
    history: list[dict[str, Any]] = []


@app.post("/monitor/ask", include_in_schema=False)
def monitor_ask(req: MonitorAskRequest, request: Request) -> dict[str, Any]:
    """Свободный вопрос Платону из монитора.

    Тот же движковый Платон, что у кабинета рынка и торгов, — свой маршрут
    только ради гейта монитора: ключ кабинета у руководителя проекта не
    спрашивается. Числа экрана приезжают в тексте вопроса готовыми, и в нём
    прямо стоит «не пересчитывай»; вводные подставляются умолчаниями движка —
    без них `_run_authoritative_model` падает пятисоткой на пустоте.
    Быстрый ответ приходит этим же запросом, долгий забирается опросом
    `/agent/result/{trace_id}` — цепочка ядро → Render → OpenAI одним
    соединением не держится, и держал её тут `plato_answer`, обещавший в этой
    же строке обратное.
    """
    _require_team_access(req.session, req.key, "Монитор проекта", write=False)
    message = str(req.message or "").strip()
    if not message:
        raise HTTPException(422, "Пустой вопрос")
    payload = AgentChatRequest(
        message=message, session=req.session, access_key=req.key,
        inputs=dict(DEFAULT_INPUTS),
        tep={key: dict(value) for key, value in TEP_DEFAULT.items()},
        history=[
            {"role": str(item.get("role") or ""),
             "content": str(item.get("content") or "")}
            for item in (req.history or [])
            if isinstance(item, dict)
            and str(item.get("role") or "") in ("user", "assistant")
            and str(item.get("content") or "").strip()
        ][-6:],
    )
    _agent_bind_actor(payload, request, private_surface="monitor")
    try:
        # Спрашивает браузер, а не бот: соединение держится только до передачи
        # работы опросу. `plato_answer` ждёт ответ целиком, и на длинном
        # вопросе окно получало страницу ошибки от nginx вместо ответа —
        # цепочка ядро → Render → OpenAI одним соединением не держится. Окно
        # монитора за долгим ответом и так ходит по номеру запуска.
        return plato_answer_handoff(payload, request)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Платон не ответил: {type(exc).__name__}: {exc}")


@app.post("/monitor/doubts", include_in_schema=False)
def monitor_doubts(req: MonitorDoubtsRequest) -> dict[str, Any]:
    """Сомнения Платона: незакрытое, противоречащее фактуре, и сеть без него."""
    _require_team_access(req.session, req.key, "Монитор проекта", write=False)
    try:
        return developaid_monitor_scenarios.doubts(req.project, req.cut)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class MonitorDailyRequest(BaseModel):
    project: str
    text: str
    taken_at: str
    session: str = ""
    key: str = ""


@app.post("/monitor/daily", include_in_schema=False)
def monitor_store_daily(req: MonitorDailyRequest) -> dict[str, Any]:
    """Положить ежедневный отчёт с площадки — текст как пришёл в мессенджер."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor_daily.store_daily_report(
            req.project, req.text, req.taken_at)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class MonitorImportRequest(BaseModel):
    project: str
    html: str
    session: str = ""
    key: str = ""


@app.post("/monitor/daily/import", include_in_schema=False)
def monitor_import_daily(req: MonitorImportRequest) -> dict[str, Any]:
    """Внести сводки из выгрузки Telegram — задним числом.

    Бота в группе Telegram историей не кормит: он получает только новые
    сообщения, и всё, что написано до его подключения, для него не
    существует. На живой выгрузке это 44 дня численности — потерять их
    значило бы начать монитор с чистого листа там, где стройка идёт с июля.

    Разбор и хранение те же, что у сводки из чата (`store_telegram_export`
    зовёт `store_daily_report`): второй путь к диску однажды положил бы один и
    тот же день по-разному в зависимости от того, пришёл он из чата или из
    файла.

    Ответ говорит ЧИСЛАМИ, что вышло: сколько сообщений прочитано, сколько
    оказалось сводками, сколько дней занято и сколько замещено. «Внесено 44»
    без «из 139 прочитанных» не отвечает, потерялось ли что-нибудь.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    project = _site_project_name(req.project)
    if not project:
        raise HTTPException(400, "Имя проекта не годится для каталога на диске: "
                                 "уберите косые черты и точки подряд.")
    try:
        return developaid_monitor_daily.store_telegram_export(project, req.html)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/monitor/crew", include_in_schema=False)
def monitor_crew(project: str, date: str = "", session: str = "",
                 key: str = "") -> dict[str, Any]:
    """Работы дня: кто должен был работать по ГПР и договорам и кто вышел.

    План — из ГПР (какие работы идут в этот день) и РСС (какой подрядчик стоит
    за статьёй); факт — из ежедневного отчёта с площадки. Своего справочника
    договоров не заводим: он стал бы вторым мнением о том, кто за статью
    отвечает.
    """
    _require_team_access(session, key, "Монитор проекта", write=False)
    return _monitor_crew_read(project, date)


def _monitor_crew_read(project, date=""):
    """Native crew projection; callers own authentication/project binding."""
    import developaid_monitor_crew as crew

    day = (date or "").strip()
    try:
        view = developaid_monitor.build(project, day or None)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    rows = ((view.get("schedule") or {}).get("rows")) or []
    by_code: dict[str, list[str]] = {}
    rss = developaid_monitor._latest(project, "estimate", ".xlsx", "")
    if rss is not None:
        try:
            by_code = crew.contractors_by_code(
                developaid_actuals.read_completed_works(rss),
                developaid_actuals.read_payments(rss))
        except (KeyError, ValueError):
            # Реестр не той структуры — это «привязать нечем», и так и будет
            # написано, а не пустой список подрядчиков молча.
            by_code = {}
    report = None
    try:
        path = _safe_child(developaid_monitor._project_dir(project) / "daily",
                           f"{day}.json", http_detail="Неверная дата отчёта.")
    except ValueError:
        # Текст отказа свой, не из исключения: наружу не уходит путь на диске.
        raise HTTPException(400, "Имя проекта не годится для каталога на диске.")
    if day and path.exists():
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            report = None
    # Кто чей: в реестрах РСС у статьи стоит генподрядчик, а на площадку выходят
    # его субподрядчики. Связь лежит в реестре гарантийных удержаний — его ведёт
    # генподрядчик, и в нём его договоры.
    register = developaid_monitor.latest_retention(project)
    subs = crew.subcontractors(register if (register or {}).get("rows") else None)
    return crew.crew_day(rows, by_code, report, day or view.get("cut"), subs)


@app.get("/monitor/daily/summary", include_in_schema=False)
def monitor_daily_summary(project: str, upto: str = "",
                          session: str = "", key: str = "") -> dict[str, Any]:
    """Люди на площадке по дням и последний отчёт словами."""
    _require_team_access(session, key, "Монитор проекта", write=False)
    return _monitor_daily_summary_read(project, upto)


def _monitor_daily_summary_read(project, upto=""):
    """Native readonly people projection; never grants an HTTP surface."""
    try:
        out = developaid_monitor_daily.daily_summary(
            project, upto or None, known=_monitor_known_parties(project))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    out["declared"] = developaid_monitor_daily.declared_parties(project)
    return out


class MonitorContractorRequest(BaseModel):
    project: str
    name: str
    remove: bool = False
    session: str = ""
    key: str = ""


@app.post("/monitor/contractors", include_in_schema=False)
def monitor_declare_contractor(req: MonitorContractorRequest) -> dict[str, Any]:
    """Назвать подрядчика проекта руками (или убрать названного).

    Работы, где он назван в строке, приписываются ему, даже если ни реестры,
    ни численность отчётов его не знают.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    if not any(item["project"] == req.project for item in developaid_monitor.projects()):
        raise HTTPException(404, f"В Мониторе нет проекта «{req.project}».")
    try:
        rows = developaid_monitor_daily.declare_party(
            req.project, req.name, _monitor_note_author(req.session, req.key), req.remove)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"declared": rows}


def _monitor_known_parties(project: str) -> list[str]:
    """Имена подрядчиков, известные проекту — правило одно (`daily.known_parties`)."""
    return developaid_monitor_daily.known_parties(project)


@app.post("/monitor/work-fact/stage", include_in_schema=False)
def monitor_close_stage(req: MonitorStageCloseRequest) -> dict[str, Any]:
    """Закрыть сотней монолитный цикл объекта — экспертная разметка."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.close_completed_stage(
            req.project, req.object_query, req.taken_at, expected_source_sha256=req.expected_source_sha256)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/schedule-fact", include_in_schema=False)
def monitor_store_schedule_fact(req: MonitorScheduleFactRequest) -> dict[str, Any]:
    """Еженедельный ГПР-факт: проценты и статусы поверх неизменного baseline."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        result = developaid_monitor.store_schedule_fact(
            req.project, base64.b64decode(req.content_base64), req.taken_at,
            expected_source_sha256=req.expected_source_sha256)
        if 'corpus_gpr' in result:
            from developaid_corpus_facts import review_upload
            return review_upload(req.project, result)
        return result
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


class MonitorCorpusFactAccess(BaseModel):
    # Defer payload validation until the normal Monitor write gate has run.
    model_config = {'extra': 'allow'}
    key: str = ''
    session: str = ''


class MonitorCorpusFactRequest(MonitorCorpusFactAccess):
    model_config = {'extra': 'forbid'}
    project: str
    snapshot: str
    file_sha: str
    plan_sha: str
    revision: int
    fact_day: str
    token: str = ''


@app.post("/monitor/schedule-fact/corpus", include_in_schema=False)
def monitor_corpus_fact(req: MonitorCorpusFactAccess) -> dict[str, Any]:
    _require_team_access(req.session, req.key, "Монитор проекта")
    from pydantic import ValidationError
    try:
        payload = MonitorCorpusFactRequest.model_validate(req.model_dump())
    except ValidationError:
        raise HTTPException(422, 'Проверьте поля запроса корпусного ГПР.') from None
    import developaid_corpus_facts as facts
    import developaid_schedule_versions as versions
    try:
        return facts.confirm(**payload.model_dump(exclude={'key', 'session'}),
                             author=_monitor_note_author(req.session, req.key))
    except versions.ScheduleVersionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


@app.post("/monitor/schedule-fact/withdraw", include_in_schema=False)
def monitor_withdraw_schedule_fact(req: MonitorCorpusFactAccess) -> dict[str, Any]:
    """Убрать выбранный источник, сохранив его для проверки."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    from pydantic import ValidationError
    try:
        req = MonitorScheduleFactDayRequest.model_validate(req.model_dump())
    except ValidationError:
        raise HTTPException(422, 'Проверьте параметры источника факта.') from None
    import developaid_corpus_facts as facts
    import developaid_schedule_versions as versions
    try:
        return facts.withdraw(req.project, req.taken_at, preview=req.preview, kind=req.kind,
                              source_id=req.source_id, author=_monitor_note_author(req.session, req.key))
    except versions.ScheduleVersionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/budget", include_in_schema=False)
def monitor_store_budget(req: MonitorEstimateRequest) -> dict[str, Any]:
    """Бюджет месяцев: план-факт БДДС, план стройки и коммерческих расходов."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_monthly_budget as monthly_budget
    try:
        return monthly_budget.store_budget(
            req.project, base64.b64decode(req.content_base64), req.taken_at,
            req.filename)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/budget/list", include_in_schema=False)
def monitor_list_budgets(req: MonitorBudgetFileRequest) -> dict[str, Any]:
    """Загруженные бюджеты: месяцы, лист, время загрузки, чей план идёт в сводку."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_monthly_budget as monthly_budget
    try:
        return monthly_budget.list_budgets(req.project)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/budget/remove", include_in_schema=False)
def monitor_remove_budget(req: MonitorBudgetFileRequest) -> dict[str, Any]:
    """Убрать ошибочно загруженный бюджет из расчёта; файл уходит в архив."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_monthly_budget as monthly_budget
    try:
        return monthly_budget.remove_budget(req.project, req.name)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/budget/restore", include_in_schema=False)
def monitor_restore_budget(req: MonitorBudgetFileRequest) -> dict[str, Any]:
    """Вернуть убранный бюджет в расчёт."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_monthly_budget as monthly_budget
    try:
        return monthly_budget.restore_budget(req.project, req.name)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/funding-schedule", include_in_schema=False)
def monitor_store_funding_schedule(req: MonitorEstimateRequest) -> dict[str, Any]:
    """График финансирования (ДДС): версия на её дату, все версии хранятся.

    С ним сводка сверяет, что реально оплачено по реестру платежей РСС.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_funding_schedule as funding_schedule
    try:
        return funding_schedule.store(
            req.project, base64.b64decode(req.content_base64), req.taken_at,
            req.filename)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


def _monitor_note_author(session: str, key: str) -> str:
    """Кто пишет запись: имя из анкеты, имя из Telegram, иначе — как вошёл."""
    chat = _web_identity_chat_id(session)
    if chat:
        record = profile_read(chat) or {}
        name = str(record.get("name") or record.get("telegram_name") or "").strip()
        return name or f"пользователь Telegram {chat}"
    if str(key or "").strip():
        return "администратор"
    return "не указан"


@app.post("/monitor/notes", include_in_schema=False)
def monitor_notes(req: MonitorNotesRequest) -> dict[str, Any]:
    """Общая информация по проекту: записи с датой и автором.

    Без ``note_id`` и без темы — только список; с темой — новая запись; с
    ``note_id`` — новая версия записи (текст и/или статус).
    """
    # Без записи и без темы — только список; остальное — запись.
    _require_team_access(req.session, req.key, "Сводка руководству",
                         write=bool(req.note_id or req.topic or req.text))
    import developaid_project_notes as project_notes
    author = _monitor_note_author(req.session, req.key)
    try:
        if req.note_id and req.remove:
            project_notes.remove(req.project, req.note_id, author)
        elif req.note_id:
            project_notes.update(req.project, req.note_id, author,
                                 text=req.text, status=req.status)
        elif req.topic or req.text:
            project_notes.add(req.project, req.topic, req.text or "", author,
                              status=req.status or "open")
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"notes": project_notes.notes(req.project),
            "statuses": project_notes.STATUSES}


# --- споры и претензии (реестр по документам) --------------------------------

class MonitorLegalRequest(BaseModel):
    project: str
    files: list[dict[str, str]] = []
    case_id: str = ""
    job_id: str = ""
    doc_id: str = ""
    doc_ids: list[str] = []
    card: dict[str, Any] | None = None
    remove: bool = False
    # Разнесение перепутанной карточки и «это один спор» (список «Проверьте
    # эти карточки»).
    part: dict[str, Any] | None = None
    codes: list[str] = []
    session: str = ""
    key: str = ""


def _legal_complete(instructions: str, text: str, schema: dict[str, Any]) -> str:
    """Один вызов Платона со строгой схемой — тот же маршрут, что у всех вызовов модели."""
    model = (os.getenv("OPENAI_LEGAL_MODEL") or os.getenv("OPENAI_AGENT_MODEL", "gpt-5.6")).strip()
    payload = {"model": model, "instructions": instructions,
               "input": [{"role": "user", "content": text}],
               "text": {"format": {"type": "json_schema", "name": "plato_legal_case",
                                   "strict": True, "schema": schema}},
               "max_output_tokens": 6000, "store": False}
    return _extract_openai_text(_openai_responses_request(payload))


def _legal_listing(project: str, session: str = "", key: str = "") -> dict[str, Any]:
    import developaid_legal_cases as legal
    return {"cases": legal.cases(project), "documents": legal.documents(project),
            "statuses": legal.STATUSES, "stages": legal.STAGES,
            "directions": legal.DIRECTIONS, "suspects": legal.suspicions(project),
            # Кнопка «Загрузить готовые карточки» — только владельцу сервиса.
            "can_import": _is_admin_request(session, key)}


class MonitorLegalImportRequest(BaseModel):
    project: str
    content_base64: str
    # Ответы владельца на вопросы импорта: номер строки файла → id карточки или "new".
    decisions: dict[str, str] = {}
    session: str = ""
    key: str = ""


@app.post("/monitor/legal/import", include_in_schema=False)
def monitor_legal_import(req: MonitorLegalImportRequest) -> dict[str, Any]:
    """Готовые карточки споров файлом (формат legal_seed.json) — только владельцу.

    Карточки получают пометку «внесено по документам владельца». Строка с
    номером карточки обновляет её; похожая строка без номера возвращается
    вопросом, а не склеивается (`legal.import_cards`).
    """
    _require_team_access(req.session, req.key, "Споры и претензии")
    if not _is_admin_request(req.session, req.key):
        raise HTTPException(403, "Загружать готовые карточки споров может только владелец сервиса.")
    import developaid_legal_cases as legal
    if not any(item["project"] == req.project for item in developaid_monitor.projects()):
        raise HTTPException(404, f"В Мониторе нет проекта «{req.project}».")
    try:
        got = legal.import_cards(req.project, base64.b64decode(req.content_base64),
                                 legal.SEED_AUTHOR, decisions=req.decisions)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return dict(_legal_listing(req.project, req.session, req.key), imported=got)


@app.post("/monitor/legal", include_in_schema=False)
def monitor_legal(req: MonitorLegalRequest) -> dict[str, Any]:
    """Споры и претензии проекта: подтверждённые карточки и документы."""
    _require_team_access(req.session, req.key, "Споры и претензии")
    return _legal_listing(req.project, req.session, req.key)


@app.post("/monitor/legal/upload", include_in_schema=False)
def monitor_legal_upload(req: MonitorLegalRequest) -> dict[str, Any]:
    """Положить документы спора и отдать их Платону читать — в фоне.

    Распознавание сканов и ответ модели — минуты: запрос их не ждёт, страница
    спрашивает `/monitor/legal/job`.
    """
    _require_team_access(req.session, req.key, "Споры и претензии")
    import developaid_legal_cases as legal
    author = _monitor_note_author(req.session, req.key)
    if not req.files:
        raise HTTPException(400, "Выберите документы спора.")
    stored = []
    try:
        if req.case_id:
            legal.case(req.project, req.case_id)
        for item in req.files:
            try:
                data = base64.b64decode(item.get("content_base64") or "", validate=True)
            except ValueError:
                raise HTTPException(400, f"«{item.get('filename')}»: файл пришёл повреждённым.")
            stored.append(legal.store_document(req.project, data, item.get("filename") or "",
                                               author))
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    job = legal.start_job(req.project, [doc["id"] for doc in stored], req.case_id, author)
    threading.Thread(target=legal.finish_job, args=(req.project, job["id"], _legal_complete),
                     name=f"legal-{job['id']}", daemon=True).start()
    return {"job": job, "documents": stored}


@app.post("/monitor/legal/job", include_in_schema=False)
def monitor_legal_job(req: MonitorLegalRequest) -> dict[str, Any]:
    """Как идёт чтение документов: running / done (черновик карточки) / failed."""
    _require_team_access(req.session, req.key, "Споры и претензии")
    import developaid_legal_cases as legal
    try:
        return legal.job(req.project, req.job_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/legal/case", include_in_schema=False)
def monitor_legal_case(req: MonitorLegalRequest) -> dict[str, Any]:
    """Подтвердить карточку спора (новую или новую версию). В сводку идёт только она."""
    _require_team_access(req.session, req.key, "Споры и претензии")
    import developaid_legal_cases as legal
    author = _monitor_note_author(req.session, req.key)
    try:
        if req.remove:
            legal.remove(req.project, req.case_id, author)
        else:
            legal.save(req.project, req.card or {}, req.doc_ids, author, case_id=req.case_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _legal_listing(req.project, req.session, req.key)


@app.post("/monitor/legal/split", include_in_schema=False)
def monitor_legal_split(req: MonitorLegalRequest) -> dict[str, Any]:
    """Разнести перепутанную карточку на две или снять признак («это один спор»)."""
    _require_team_access(req.session, req.key, "Споры и претензии")
    import developaid_legal_cases as legal
    author = _monitor_note_author(req.session, req.key)
    made = None
    try:
        if req.part is not None:
            made = legal.split(req.project, req.case_id, req.part, author)
        else:
            legal.acknowledge(req.project, req.case_id, req.codes)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return dict(_legal_listing(req.project, req.session, req.key),
                made=made["id"] if made else "")


@app.post("/monitor/legal/export", include_in_schema=False)
def monitor_legal_export(req: MonitorLegalRequest) -> Response:
    """Карточки споров файлом с номерами — для проверки и правки; загрузка
    обратно обновляет карточки по номеру. Только команде."""
    _require_team_access(req.session, req.key, "Споры и претензии")
    import developaid_legal_cases as legal
    from urllib.parse import quote
    body = json.dumps(legal.export_cards(req.project), ensure_ascii=False, indent=1)
    name = f"Споры {req.project}.json"
    return Response(body.encode("utf-8"), media_type="application/json",
                    headers={"Content-Disposition":
                             f"attachment; filename*=UTF-8''{quote(name)}"})


@app.post("/monitor/legal/doc", include_in_schema=False)
def monitor_legal_doc(req: MonitorLegalRequest) -> Response:
    """Документ спора как его загрузили."""
    _require_team_access(req.session, req.key, "Споры и претензии")
    import developaid_legal_cases as legal
    from urllib.parse import quote
    try:
        meta, data = legal.document(req.project, req.doc_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    kinds = {".pdf": "application/pdf",
             ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
    return Response(data, media_type=kinds.get(meta["ext"], "application/octet-stream"),
                    headers={"Content-Disposition":
                             f"attachment; filename*=UTF-8''{quote(meta['filename'])}"})


@app.post("/monitor/photos", include_in_schema=False)
def monitor_photos(req: MonitorPhotosRequest) -> dict[str, Any]:
    """Фото из чата стройки за период сводки; с ``photo_id`` и ``chosen`` — отметка.

    Выбирает человек: в сводку попадает только отмеченное (владелец, 20.10.2026).
    """
    # Отметка снимка для сводки — запись; без неё — просмотр ленты.
    _require_team_access(req.session, req.key, "Сводка руководству",
                         write=bool(req.photo_id and req.chosen is not None))
    import datetime as _dt

    import developaid_management_report as management_report
    import developaid_site_photos as site_photos
    end = (req.end or "").strip() or _dt.date.today().isoformat()
    try:
        bounds = management_report.period_bounds(req.kind, end)
        if req.photo_id and req.chosen is not None:
            site_photos.select(req.project, req.photo_id, req.chosen,
                               _monitor_note_author(req.session, req.key))
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"photos": site_photos.photos(req.project, bounds["start"], bounds["end"]),
            "start": bounds["start"].isoformat(), "end": bounds["end"].isoformat()}


@app.post("/monitor/photo", include_in_schema=False)
def monitor_photo(req: MonitorPhotosRequest) -> Response:
    """Сам снимок — для ленты на странице сводки."""
    _require_team_access(req.session, req.key, "Сводка руководству", write=False)
    import developaid_site_photos as site_photos
    try:
        data = site_photos.read(req.project, req.photo_id)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    kind = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
    return Response(content=data, media_type=kind,
                    headers={"Cache-Control": "private, max-age=86400"})


def _monitor_report_close_legal(report: dict[str, Any]) -> None:
    """Apply the document policy to both the legal block and its summary.

    build() derives findings before access redaction. Hiding only the block
    leaves counterparties in the JSON and in the rendered «Главное» section.
    The other findings and all financial values remain unchanged.
    """
    report["legal"] = {"state": "closed", "reason": DEMO_DISPUTES_CLOSED}
    if "findings" in report:
        report["findings"] = [item for item in report["findings"] or []
                              if item.get("topic") != "Споры"]


def _monitor_report(req: MonitorReportRequest) -> dict[str, Any]:
    import datetime as _dt

    import developaid_management_report as management_report
    end = (req.end or "").strip() or _dt.date.today().isoformat()
    try:
        report = management_report.build(req.project, req.kind, end,
                                         sales_project=req.sales_project)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    # Споры и претензии демо-ссылке закрыты всегда (решение владельца
    # 25.10.2026): в сводке вместо блока — причина, и в «Главном» строки нет.
    if demo_session_chat(req.session):
        _monitor_report_close_legal(report)
    return report


class MonitorReportLinkRequest(BaseModel):
    project: str = ""
    sales_project: str = ""
    session: str = ""
    key: str = ""


def _monitor_report_projects() -> dict[str, Any]:
    import developaid_management_report as management_report
    return {
        "projects": [dict(item, sales=management_report.sales_link(item["project"]))
                     for item in developaid_monitor.projects()],
        "sales_projects": management_report.sales_projects(),
    }


@app.post("/monitor/report/projects", include_in_schema=False)
def monitor_report_projects(req: MonitorReportLinkRequest) -> dict[str, Any]:
    """Проекты для выбора на странице сводки: Монитора и отчёта о продажах.

    У каждого проекта Монитора — его связь с отчётом о продажах (``None`` —
    ещё не выбрана), чтобы имя не приходилось вводить руками дважды.
    """
    _require_team_access(req.session, req.key, "Сводка руководству", write=False)
    return _monitor_report_projects()


@app.post("/monitor/report/link", include_in_schema=False)
def monitor_report_link(req: MonitorReportLinkRequest) -> dict[str, Any]:
    """Запомнить проект отчёта о продажах для проекта Монитора — для всех.

    Пустое ``sales_project`` — решение «продаж в сводке нет».
    """
    _require_team_access(req.session, req.key, "Сводка руководству")
    import developaid_management_report as management_report
    if not req.project.strip():
        raise HTTPException(400, "Не выбран проект Монитора.")
    if not any(item["project"] == req.project for item in developaid_monitor.projects()):
        raise HTTPException(404, f"В Мониторе нет проекта «{req.project}».")
    try:
        management_report.link_sales(req.project, req.sales_project,
                                     _monitor_note_author(req.session, req.key))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return _monitor_report_projects()


class MonitorMergeRequest(BaseModel):
    source: str
    target: str
    apply: bool = False
    session: str = ""
    key: str = ""


@app.post("/monitor/merge", include_in_schema=False)
def monitor_merge(req: MonitorMergeRequest) -> dict[str, Any]:
    """Один проект под двумя именами: план объединения, с ``apply`` — объединить.

    Ничего в главном проекте не перезаписывается; старое имя остаётся
    псевдонимом (`developaid_monitor_merge`).
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_monitor_merge as monitor_merge_files
    try:
        return monitor_merge_files.merge(req.source, req.target,
                                         _monitor_note_author(req.session, req.key),
                                         apply=req.apply)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/report", include_in_schema=False)
def monitor_report(req: MonitorReportRequest) -> dict[str, Any]:
    """Сводка руководству: числа, текст для бота и разметка документа."""
    _require_team_access(req.session, req.key, "Сводка руководству", write=False)
    return _monitor_report_body(req)


def _monitor_report_body(req: MonitorReportRequest, *, hide_legal: bool = False) -> dict[str, Any]:
    import developaid_management_report as management_report
    report = _monitor_report(req)
    if hide_legal:
        # Freeze the admission profile: a demo session expiring during the
        # long calculation must never turn its result into an admin document.
        _monitor_report_close_legal(report)
    return {"report": report, "text": management_report.render_text(report),
            "html": management_report.render_html(report)}


class MonitorReportBuildRequest(MonitorReportRequest):
    ticket: str = ""


class MonitorReportResultRequest(BaseModel):
    ticket: str
    session: str = ""
    key: str = ""


def _monitor_report_job(req, *, start: bool) -> Response:
    import datetime as _dt
    from fastapi.encoders import jsonable_encoder
    import developaid_management_report as management_report
    import developaid_management_report_jobs as jobs

    private = {"Cache-Control": "private, no-store"}
    try:
        # The ticket is not permission. Recheck the current administrator key
        # before any lookup, including after key rotation or on another worker.
        _require_team_access(req.session, req.key, "Сводка руководству", write=False)
        profile = "demo" if demo_session_chat(req.session) else "admin"
        owner = jobs.owner_binding(_env_str("DEVELOPAID_ADMIN_KEY", "").strip(), req.session, profile)
        import developaid_monitor_ledgers as _job_ledgers
        store = jobs.Store(developaid_monitor._SNAPSHOT_DIR / ".report_jobs",
                           context_validator=_job_ledgers.validate_snapshot_job_context)
        if start:
            end = (req.end or "").strip() or _dt.date.today().isoformat()
            try:
                management_report.period_bounds(req.kind, end)
            except ValueError:
                raise HTTPException(400, "Проверьте период и дату сводки.") from None
            payload = {"project": req.project, "kind": req.kind, "end": end,
                       "sales_project": req.sales_project}
            # Only canonical calculation inputs and a fixed policy are captured;
            # raw authentication credentials never enter the worker or manifest.
            source_context = _job_ledgers.snapshot_job_context(req.project.strip())
            def build():
                _job_ledgers.validate_snapshot_job_context(source_context)
                value = jsonable_encoder(_monitor_report_body(
                    MonitorReportRequest(**payload), hide_legal=profile == "demo"))
                _job_ledgers.validate_snapshot_job_context(source_context)
                return value
            # Reports retain the complete source projections and selected
            # photos in both JSON and HTML. Use the existing bounded full-view
            # budget for this family only; legacy tickets keep their budget.
            result = store.start(owner, profile, payload, build, req.ticket,
                                 result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES, context=source_context)
        else:
            result = store.poll(req.ticket, owner, profile)
        return JSONResponse(status_code=202 if result["pending"] else 200,
                            content=result, headers=private)
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), **private}
        raise
    except jobs.JobProblem as exc:
        if exc.code:
            private["X-Monitor-Job-Error"] = exc.code
        detail = (jobs.SOURCE_CHANGED_DETAIL if exc.code == "source_changed" else
                  "Сводка превышает допустимый размер. Обратитесь к администратору."
                  if exc.code == "result_too_large" else exc.detail)
        raise HTTPException(exc.status, detail, headers=private) from None
    except (OSError, ValueError):
        raise HTTPException(503, "Сборка сводки сейчас недоступна. Повторите запрос.",
                            headers=private) from None


@app.post("/monitor/report/build", include_in_schema=False)
def monitor_report_build(req: MonitorReportBuildRequest) -> Response:
    """Start/resume a private report without holding a long HTTP connection."""
    return _monitor_report_job(req, start=True)


@app.post("/monitor/report/result", include_in_schema=False)
def monitor_report_result(req: MonitorReportResultRequest) -> Response:
    """Short authenticated polling; no recalculation and no credentials in URLs."""
    return _monitor_report_job(req, start=False)


class MonitorCreditRequest(BaseModel):
    project: str
    # Наборы данных: списком в теле или JSON-файлом (base64) — {"datasets": [...]}.
    datasets: list[dict[str, Any]] = []
    content_base64: str = ""
    preset: str = "kutuzov_city"
    stress: dict[str, Any] = {}
    session: str = ""
    key: str = ""


_CREDIT_STRESS_LIMITS = {"inflow_cut_pct": (0.0, 100.0), "disclosure_delay_months": (0, 36),
                         "key_rate_pp": (-10.0, 30.0)}


def _credit_stress(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, (low, high) in _CREDIT_STRESS_LIMITS.items():
        if raw.get(name) in (None, ""):
            continue
        try:
            value = type(low)(float(raw[name]))
        except (TypeError, ValueError):
            raise HTTPException(400, f"Стресс: «{raw[name]}» — не число.")
        if not low <= value <= high:
            raise HTTPException(400, f"Стресс: значение {value} вне пределов {low}…{high}.")
        out[name] = value
    return out


def _credit_answer(req: MonitorCreditRequest) -> dict[str, Any]:
    """Прогноз погашения кредитов проекта и разметка карточки Монитора."""
    import developaid_credit_repayment as credit
    import developaid_management_report as management_report
    import datetime as _dt
    link = management_report.sales_link(req.project) or {}
    today = _dt.date.today()
    try:
        # Срок ввода — тот же, что у сводки: утверждённый; прогноз Монитора —
        # только строкой допущений, если он позже.
        dashboard = management_report._monitor_dashboard(req.project, today)
        commissioning = management_report._commissioning(dashboard)
        shift = management_report._forecast_shift(dashboard, commissioning)
    except Exception:  # noqa: BLE001 — без среза Монитора раскрытие берёт плановую дату
        commissioning, shift = None, None
    result = credit.for_project(req.project, link.get("sales_project") or "",
                                stress=_credit_stress(req.stress), end=today,
                                commissioning=commissioning, shift=shift)
    if result.get("state") != "ok":
        return {"state": "missing", "reason": result["reason"]}
    changes = credit.compare(credit.remember(req.project, result), result)
    return {"state": "ok", "status": result["status"], "stress_status": result["stress_status"],
            "text": credit.text_line(result), "changes": changes,
            "datasets": result["base"]["datasets"],
            "html": credit.render_html(result, monitor=True, changes=changes)}


@app.post("/monitor/credit", include_in_schema=False)
def monitor_credit(req: MonitorCreditRequest) -> dict[str, Any]:
    """Погашение кредитов: платежи банку, эскроу к датам, раскрытие, дефицит."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    return _credit_answer(req)


@app.post("/monitor/credit/data", include_in_schema=False)
def monitor_credit_data(req: MonitorCreditRequest) -> dict[str, Any]:
    """Загрузить или обновить наборы данных по кредитам — каждый с датой и источником."""
    _require_team_access(req.session, req.key, "Монитор проекта")
    import developaid_credit_repayment as credit
    items = list(req.datasets)
    if req.content_base64:
        try:
            parsed = json.loads(base64.b64decode(req.content_base64).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(400, "Файл данных по кредитам не читается: нужен JSON в UTF-8.")
        items += parsed.get("datasets") if isinstance(parsed, dict) else parsed
    try:
        credit.save(req.project, items, _monitor_note_author(req.session, req.key), req.preset)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(400, f"Данные по кредитам не сохранены: {exc}")
    return _credit_answer(req)


@app.post("/monitor/report.pdf", include_in_schema=False)
def monitor_report_pdf(req: MonitorReportRequest) -> Response:
    """Сводка руководству в PDF — та же разметка, что на странице.

    Маршрут синхронный, поэтому FastAPI выполняет его в пуле потоков: печать
    не держит цикл событий, а очередь печати общая с отчётом о продажах.
    """
    _require_team_access(req.session, req.key, "Сводка руководству", write=False)
    from market_search import report_pdf
    report = _monitor_report(req)
    try:
        raw, name = _monitor_report_pdf(report)
    except report_pdf.PdfUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    from urllib.parse import quote
    return Response(raw, media_type="application/pdf", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


def _monitor_report_pdf(report: dict[str, Any]) -> tuple[bytes, str]:
    """PDF сводки и имя файла — одни для кнопки на странице и для рассылки."""
    import developaid_management_report as management_report
    from market_search import report_pdf
    title = f"Сводка {report['project']} {report['start']}—{report['end']}"
    document = report_pdf.document(management_report.render_html(report),
                                   style=management_report.REPORT_STYLE, title=title)
    raw = report_pdf.render(document, footer=f"Сводка руководству · {report['project']}")
    name = "".join(ch for ch in title if ch.isalnum() or ch in " -_")[:80].strip() or "svodka"
    return raw, f"{name}.pdf"


# --- рассылка сводки ---------------------------------------------------------
#
# Ядро собирает, бот на Render рассылает: до Telegram отсюда не дойти.
# Устройство, замки и отметки — в `developaid_report_mailing`.

_REPORT_UNSUBSCRIBE = "/report_stop"


def _mailing_make(project: str, kind: str, end: str) -> dict[str, Any]:
    """Сводка срока рассылки: текст для сообщения и PDF. Только из фона."""
    import developaid_management_report as management_report
    from market_search import report_pdf
    report = management_report.build(project, kind, end)
    text = (management_report.render_text(report)
            + f"\n\nОтписаться от сводки: {_REPORT_UNSUBSCRIBE}")
    try:
        raw, name = _monitor_report_pdf(report)
    except report_pdf.PdfUnavailable as exc:
        return {"text": text, "pdf": None, "filename": "", "retry": True,
                "error": f"PDF не напечатался: {exc}"}
    return {"text": text, "pdf": raw, "filename": name, "error": ""}


def _mailing_loop() -> None:
    import time as _time

    import developaid_report_mailing as mailing
    while True:
        # Start the independent PWA worker before the potentially long PDF
        # batch; it must not wait for mailing's first build after a restart.
        try:
            prepare_reports = getattr(app.state, '_reports_prepare_due', None)
            if prepare_reports is not None:
                prepare_reports()
        except Exception:
            logging.warning('Cannot enqueue scheduled executive publications')
        try:
            mailing.build_due(_mailing_make)
        except Exception as exc:  # noqa: BLE001 — поток не должен умереть
            _MAILING_STATE["error"] = f"{type(exc).__name__}: {exc}"
        else:
            _MAILING_STATE["error"] = ""
        _MAILING_STATE["checked_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _time.sleep(120)


_MAILING_STATE: dict[str, str] = {"error": "", "checked_at": ""}


@app.on_event("startup")
def _start_report_mailing() -> None:
    """Сборка рассылки — на ядре, где данные Монитора и печать PDF."""
    import sys as _sys
    if _projects_remote_url("/internal/report/outbox") or "pytest" in _sys.modules:
        return
    threading.Thread(target=_mailing_loop, name="report-mailing", daemon=True).start()


class MonitorMailingRequest(BaseModel):
    project: str
    invite: bool = False
    remove_chat: int = 0
    session: str = ""
    key: str = ""


@app.post("/monitor/report/mailing", include_in_schema=False)
def monitor_report_mailing(req: MonitorMailingRequest) -> dict[str, Any]:
    """Рассылка проекта для страницы сводки: ссылка, получатели, отписка.

    ``invite`` — выдать новую ссылку (прежняя перестаёт действовать),
    ``remove_chat`` — отписать получателя.
    """
    _require_team_access(req.session, req.key, "Сводка руководству")
    import developaid_report_mailing as mailing
    if not req.project.strip():
        raise HTTPException(400, "Не указан проект.")
    if req.invite:
        mailing.invite(req.project, _monitor_note_author(req.session, req.key))
    if req.remove_chat:
        mailing.unsubscribe(req.remove_chat, req.project)
    out = mailing.status(req.project)
    bot = _web_login_bot_username()
    invite = out.get("invite")
    out["link"] = f"https://t.me/{bot}?start={invite['start']}" if invite and bot else ""
    out["link_reason"] = ("" if out["link"] or not invite else
                          "Имя бота неизвестно ядру: задайте переменную TELEGRAM_BOT_USERNAME.")
    out["builder"] = dict(_MAILING_STATE)
    return out


class ReportMailingInternalRequest(BaseModel):
    chat_id: int = 0
    sign: str = ""
    start: str = ""
    name: str = ""
    slot: str = ""
    project: str = ""
    results: dict[str, str] = {}


def _mailing_signed(req: ReportMailingInternalRequest, code: str) -> None:
    expected = _web_login_sign(code, int(req.chat_id or 0))
    if not hmac.compare_digest(str(req.sign or "").encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=403, detail="Подпись не сошлась.")


@app.post("/internal/report/subscribe", include_in_schema=False)
def internal_report_subscribe(req: ReportMailingInternalRequest) -> dict[str, Any]:
    """Бот: человек пришёл по ссылке-приглашению «/start rep_<код>»."""
    _mailing_signed(req, "report-subscribe")
    import developaid_report_mailing as mailing
    try:
        project = mailing.subscribe(req.start, req.chat_id, req.name)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"project": project, "next": mailing.next_slot()}


@app.post("/internal/report/unsubscribe", include_in_schema=False)
def internal_report_unsubscribe(req: ReportMailingInternalRequest) -> dict[str, Any]:
    """Бот: «/report_stop» — отписка ото всех сводок."""
    _mailing_signed(req, "report-unsubscribe")
    import developaid_report_mailing as mailing
    return {"projects": mailing.unsubscribe(req.chat_id)}


@app.post("/internal/report/outbox", include_in_schema=False)
def internal_report_outbox(req: ReportMailingInternalRequest) -> dict[str, Any]:
    """Бот: забрать неотправленное. Отданное больше никому не отдаётся."""
    _mailing_signed(req, "report-outbox")
    import developaid_report_mailing as mailing
    items = mailing.take()
    for item in items:
        item["pdf"] = base64.b64encode(item["pdf"]).decode("ascii") if item["pdf"] else ""
    return {"items": items}


@app.post("/internal/report/sent", include_in_schema=False)
def internal_report_sent(req: ReportMailingInternalRequest) -> dict[str, Any]:
    """Бот: что дошло, что нет — с причиной, её видит владелец на странице."""
    _mailing_signed(req, "report-sent")
    import developaid_report_mailing as mailing
    try:
        mailing.confirm(req.slot, req.project, req.results)
    except KeyError as exc:
        raise HTTPException(404, str(exc.args[0]))
    return {"ok": True}


@app.post("/monitor/gpr-view", include_in_schema=False)
def monitor_gpr_view(req: MonitorGanttRequest) -> Response:
    """Read the canonical schedule while the larger financial view is pending."""
    _require_team_access(req.session, req.key, "Монитор проекта", write=False)
    from fastapi.encoders import jsonable_encoder
    import developaid_monitor_pace as pace
    try:
        view = pace.schedule_view(req.project, req.cut)
        return JSONResponse(content=jsonable_encoder(view), headers={"Cache-Control":"private, no-store"})
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(400, str(exc), headers={"Cache-Control":"private, no-store"}) from None


@app.get("/gpr-preview", include_in_schema=False)
def monitor_gpr_preview_page() -> HTMLResponse:
    """Тестовая страница «ГПР — новый вид»: тот же Монитор, вкладка ГПР в новом виде.

    Оболочка открыта, данные — за входом, как у /monitor.
    """
    from developaid_gpr_preview_page import page
    return HTMLResponse(page(MONITOR_PAGE_HTML))


@app.post("/monitor/gantt", include_in_schema=False)
def monitor_gantt(req: MonitorGanttRequest) -> dict[str, Any]:
    """Гант по последнему снимку графика. Считает сервер, страница рисует."""
    _require_team_access(req.session, req.key, "Монитор проекта", write=False)
    try:
        return developaid_monitor.gantt(req.project, cut=req.cut, upto=req.upto)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/scenario", include_in_schema=False)
def monitor_scenario(req: MonitorScenarioRequest) -> dict[str, Any]:
    """Посчитать what-if по PM-сети и утверждённому контуру финансирования."""
    _require_team_access(req.session, req.key, "Монитор проекта", write=False)
    try:
        return developaid_monitor_scenarios.run(
            req.project, req.cut, req.kind, req.wbs, req.days,
            req.acceleration_pct,
        )
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/programme", include_in_schema=False)
def monitor_store_programme(req: MonitorProgrammeRequest) -> dict[str, Any]:
    """Положить производственную программу снимком.

    Первый месяц приходит с запросом: в шапке шахматки стоит «июль» без года,
    и ошибка на двенадцать месяцев не видна ни в одной сумме.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.store_programme(
            req.project, base64.b64decode(req.content_base64),
            req.start, req.taken_at)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


@app.post("/monitor/proposal", include_in_schema=False)
def monitor_store_proposal(req: MonitorProposalRequest) -> dict[str, Any]:
    """Положить согласованный новый график статьи.

    С его даты отставание статьи меряется от него, а не от сорванного плана:
    старый уже никем не исполняется, и тревога по нему ложная.
    """
    _require_team_access(req.session, req.key, "Монитор проекта")
    try:
        return developaid_monitor.store_proposal(
            req.project, base64.b64decode(req.content_base64),
            req.sheet, req.start, req.code, req.taken_at)
    except FileExistsError as exc:
        raise HTTPException(409, str(exc))
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc))


@app.get("/report", include_in_schema=False)
def report_page(view: str = '') -> HTMLResponse:
    """Страница «Сводка руководству». Оболочка открыта, числа — за входом."""
    from developaid_reports_pwa import enhance
    return HTMLResponse(enhance(REPORT_PAGE_HTML, 'budget' if view == 'budget' else 'report'),
                        headers={'Cache-Control': 'private, no-store'})


@app.get("/monitor", include_in_schema=False)
def monitor_page() -> HTMLResponse:
    """Страница монитора. Скрыта, как и его маршруты; данные — за входом.

    Сама страница отдаётся без проверки: это пустая оболочка, числа приходят
    из /monitor/*, и каждый из них требует сессию. Запирать оболочку значило
    бы дублировать проверку, которая уже стоит на данных.
    """
    from developaid_reports_pwa import enhance
    return HTMLResponse(enhance(MONITOR_PAGE_HTML, 'gpr'),
                        headers={'Cache-Control': 'private, no-store'})
