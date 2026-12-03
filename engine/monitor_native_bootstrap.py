"""One private source-export purpose, separate from financial/card routes."""
# ruff: noqa

_BOOTSTRAP_PATH = '/monitor/contracts/native-source-export'
_BOOTSTRAP_PRIVATE = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}


def _bootstrap_error(status, code):
    return JSONResponse(status_code=status, content={
        'detail': 'Закрытая выгрузка исходников не сформирована.', 'code': code}, headers=_BOOTSTRAP_PRIVATE)


@app.middleware('http')
async def monitor_native_bootstrap_private(request: Request, call_next):
    if request.url.path.rstrip('/') != _BOOTSTRAP_PATH:
        return await call_next(request)
    if request.url.path != _BOOTSTRAP_PATH:
        return _bootstrap_error(404, 'unsupported_path')
    if request.method != 'POST':
        return _bootstrap_error(405, 'unsupported_method')
    try:
        lengths = request.headers.getlist('content-length')
        if len(lengths) > 1 or lengths and (not lengths[0].isdecimal() or int(lengths[0]) > 65536):
            return _bootstrap_error(413, 'request_limit')
        raw = bytearray()
        async for chunk in request.stream():
            if len(chunk) > 65536 - len(raw):
                return _bootstrap_error(413, 'request_limit')
            raw.extend(chunk)
        def unique(items):
            result = {}
            for name, value in items:
                if name in result:
                    raise ValueError('ambiguous')
                result[name] = value
            return result
        def nonfinite(value):
            raise ValueError('nonfinite')
        body = json.loads(raw, object_pairs_hook=unique, parse_constant=nonfinite)
        if not isinstance(body, dict):
            return _bootstrap_error(422, 'invalid_request')
        credentials = []
        for name in ('key', 'session'):
            value = body.get(name, '')
            if not isinstance(value, str) or len(value) > 4096 or len(value.encode()) > 16384:
                return _bootstrap_error(422, 'invalid_request')
            if value:
                credentials.append(value.encode())
        header_keys = request.headers.getlist('x-developaid-admin-key')
        if len(header_keys) > 1 or any(len(value.encode()) > 16384 for value in header_keys):
            return _bootstrap_error(422, 'invalid_request')
        credentials.extend(value.encode() for value in header_keys if value)
        request.state.native_bootstrap_body = body
        request.state.native_bootstrap_credentials = tuple(credentials)
        response = await call_next(request)
        response.headers.update(_BOOTSTRAP_PRIVATE)
        return response
    except (ValueError, UnicodeError, RecursionError):
        return _bootstrap_error(422, 'invalid_request')
    except Exception as exc:
        logging.getLogger('developaid.monitor').error('Native source export unavailable (%s)', type(exc).__name__)
        return _bootstrap_error(503, 'source_unavailable')


@app.post(_BOOTSTRAP_PATH, include_in_schema=False)
async def monitor_native_source_export(request: Request) -> Response:
    body = request.state.native_bootstrap_body
    _require_admin_key(body.get('key', ''), 'Монитор проекта', body.get('session', ''))
    if request.query_params:
        return _bootstrap_error(422, 'invalid_request')
    if 'range' in request.headers:
        return _bootstrap_error(416, 'unsupported_range')
    operation = body.get('operation')
    if not isinstance(operation, str):
        return _bootstrap_error(422, 'invalid_request')
    allowed = {'key', 'session', 'project', 'purpose', 'operation'}
    required = {'project', 'purpose', 'operation'}
    if operation in {'part', 'finish'}:
        allowed.add('expected_generation')
        required.add('expected_generation')
    if operation == 'part':
        allowed.add('part_index')
        required.add('part_index')
    project = body.get('project')
    if (set(body) - allowed or not required <= set(body)
            or body.get('purpose') != 'contracts_native_replay_v1'
            or operation not in {'catalog', 'part', 'finish'}
            or not isinstance(project, str) or not project.strip() or len(project) > 200):
        return _bootstrap_error(422, 'invalid_request')
    if operation != 'catalog' and (not isinstance(body.get('expected_generation'), str)
            or not re.fullmatch('[0-9a-f]{64}', body['expected_generation'])):
        return _bootstrap_error(422, 'invalid_request')
    if operation == 'part' and (type(body.get('part_index')) is not int or not 0 <= body['part_index'] < 128):
        return _bootstrap_error(422, 'invalid_request')
    import developaid_monitor_native_bootstrap as bootstrap
    from fastapi.concurrency import run_in_threadpool
    try:
        captured = await run_in_threadpool(bootstrap.capture, project, operation,
            runtime={'version': VERSION, 'commit': COMMIT},
            expected_generation=body.get('expected_generation', ''), part_index=body.get('part_index'))
        encoded = await run_in_threadpool(bootstrap.encode, captured)
        for credential in request.state.native_bootstrap_credentials:
            if credential in encoded or any(credential in raw for raw in captured.reflection_buffers):
                return _bootstrap_error(503, 'credential_reflection')
        # No source I/O/serialization follows this final current authorization.
        _require_admin_key(body.get('key', ''), 'Монитор проекта', body.get('session', ''))
        return Response(encoded, media_type='application/json', headers=_BOOTSTRAP_PRIVATE)
    except HTTPException:
        raise
    except bootstrap.BootstrapProblem as exc:
        return _bootstrap_error(exc.status, exc.code)
    except Exception as exc:
        logging.getLogger('developaid.monitor').error('Native source export unavailable (%s)', type(exc).__name__)
        return _bootstrap_error(503, 'source_unavailable')
