"""One private source-export purpose, separate from financial/card routes."""
# ruff: noqa

_BOOTSTRAP_PATH = '/monitor/contracts/native-source-export'
_BOOTSTRAP_PRIVATE = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}


def _bootstrap_error(status, code):
    return JSONResponse(status_code=status, content={
        'detail': 'Закрытая выгрузка исходников не сформирована.', 'code': code}, headers=_BOOTSTRAP_PRIVATE)


async def _native_bootstrap_body(request: Request):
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
                if value.strip():
                    credentials.append(value.strip().encode())
        header_keys = request.headers.getlist('x-developaid-admin-key')
        if len(header_keys) > 1 or any(len(value) > 4096 or len(value.encode()) > 16384 for value in header_keys):
            return _bootstrap_error(422, 'invalid_request')
        for value in header_keys:
            if value:
                credentials.append(value.encode())
                if value.strip():
                    credentials.append(value.strip().encode())
        request.state.native_bootstrap_body = body
        request.state.native_bootstrap_credentials = tuple(credentials)
        request.state.native_bootstrap_raw = bytes(raw)
        return None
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
            or operation not in {'catalog', 'part', 'finish', 'fit'}
            or not isinstance(project, str) or not project.strip() or len(project) > 200):
        return _bootstrap_error(422, 'invalid_request')
    if operation not in {'catalog', 'fit'} and (not isinstance(body.get('expected_generation'), str)
            or not re.fullmatch('[0-9a-f]{64}', body['expected_generation'])):
        return _bootstrap_error(422, 'invalid_request')
    if operation == 'part' and (type(body.get('part_index')) is not int or not 0 <= body['part_index'] < 128):
        return _bootstrap_error(422, 'invalid_request')
    import developaid_monitor_native_bootstrap as bootstrap
    from fastapi.concurrency import run_in_threadpool
    try:
        lease = bootstrap.admit()
        request.scope['_native_bootstrap_lease'] = lease
        captured = await run_in_threadpool(bootstrap.capture, project, operation,
            runtime={'version': VERSION, 'commit': COMMIT},
            expected_generation=body.get('expected_generation', ''), part_index=body.get('part_index'), _lease=lease)
        encoded = await run_in_threadpool(bootstrap.encode, captured, _lease=lease)
        for credential in request.state.native_bootstrap_credentials:
            escaped = json.dumps(credential.decode('utf-8'), ensure_ascii=False)[1:-1].encode()
            if (credential in encoded or escaped in encoded
                    or any(credential in raw for raw in captured.reflection_buffers)):
                return _bootstrap_error(503, 'credential_reflection')
        # No source I/O/serialization follows this final current authorization.
        _require_admin_key(body.get('key', ''), 'Монитор проекта', body.get('session', ''))
        return Response(encoded, media_type='application/json', headers=_BOOTSTRAP_PRIVATE)
    except HTTPException:
        raise
    except bootstrap.BootstrapProblem as exc:
        if operation != 'fit':
            return _bootstrap_error(exc.status, exc.code)
        # An incomplete measurement is a closed diagnostic, never a prefix.
        # It still needs current auth after capture, encode and reflection.
        captured = bootstrap.fit_failure(exc)
        encoded = await run_in_threadpool(bootstrap.encode, captured,
                                          _lease=request.scope.get('_native_bootstrap_lease'))
        for credential in request.state.native_bootstrap_credentials:
            escaped = json.dumps(credential.decode('utf-8'), ensure_ascii=False)[1:-1].encode()
            if credential in encoded or escaped in encoded:
                return _bootstrap_error(503, 'credential_reflection')
        _require_admin_key(body.get('key', ''), 'Монитор проекта', body.get('session', ''))
        return Response(encoded, status_code=exc.status, media_type='application/json', headers=_BOOTSTRAP_PRIVATE)
    except Exception as exc:
        logging.getLogger('developaid.monitor').error('Native source export unavailable (%s)', type(exc).__name__)
        return _bootstrap_error(503, 'source_unavailable')


class _BootstrapLeaseLifetime:
    """Exact-path ASGI cap/privacy/lease; other routes have no added buffering."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get('type') != 'http' or scope.get('path', '').rstrip('/') != _BOOTSTRAP_PATH:
            return await self.app(scope, receive, send)
        started = False
        try:
            if scope['path'] != _BOOTSTRAP_PATH:
                return await _bootstrap_error(404, 'unsupported_path')(scope, receive, send)
            if scope.get('method') != 'POST':
                return await _bootstrap_error(405, 'unsupported_method')(scope, receive, send)
            request = Request(scope, receive)
            rejected = await _native_bootstrap_body(request)
            if rejected is not None:
                return await rejected(scope, receive, send)
            raw = request.state.native_bootstrap_raw
            delivered = False
            async def replay():
                nonlocal delivered
                if not delivered:
                    delivered = True
                    return {'type': 'http.request', 'body': raw, 'more_body': False}
                return await receive()
            async def private_send(message):
                nonlocal started
                if message['type'] == 'http.response.start':
                    started = True
                    headers = [(name, value) for name, value in message.get('headers', [])
                               if name.lower() not in {b'cache-control', b'x-content-type-options'}]
                    headers += [(b'cache-control', b'private, no-store'), (b'x-content-type-options', b'nosniff')]
                    message = {**message, 'headers': headers}
                await send(message)
            await self.app(scope, replay, private_send)
        except Exception as exc:
            if started:
                raise
            logging.getLogger('developaid.monitor').error('Native source export unavailable (%s)', type(exc).__name__)
            await _bootstrap_error(503, 'source_unavailable')(scope, receive, send)
        finally:
            lease = scope.pop('_native_bootstrap_lease', None)
            if lease is not None:
                lease.close()
            state = scope.get('state', {})
            for name in ('native_bootstrap_raw', 'native_bootstrap_body', 'native_bootstrap_credentials'):
                state.pop(name, None)


app.add_middleware(_BootstrapLeaseLifetime)
