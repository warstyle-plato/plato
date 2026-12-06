"""The Render bot transports the core's authenticated XLSX without calculating it."""
from __future__ import annotations

import copy
import io
import json
import struct
import threading
import time
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import document_processing
import main as wrapper
import workbook_delivery

core = wrapper.core
CHAT = 4242
CAD = '50:20:0010101:11'
OTHER = '50:20:0010101:99'
META = {'phased': True, 'nonres_book': True, 'preliminary': True,
        'missing': ['private diagnostic', 'another diagnostic']}


def xlsx():
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name in ('[Content_Types].xml', '_rels/.rels', 'xl/workbook.xml', 'xl/worksheets/sheet1.xml'):
            archive.writestr(zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0)),
                             '<xml/>', compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()


@pytest.fixture(scope='module')
def server():
    requests = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            requests.append((self.path, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
            content = xlsx()
            if self.path == '/denied':
                content = json.dumps({'detail': 'Доступ к участку отозван.'}).encode()
            elif self.path == '/broken':
                content = b'PK\x03\x04broken'
            elif self.path == '/streamlarge':
                content = b'x' * 4097
            self.send_response(402 if self.path == '/denied' else 200)
            self.send_header('Content-Type', 'text/html' if self.path == '/html' else workbook_delivery.MEDIA_TYPE)
            self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quote('../Книга проекта.xlsx'))
            self.send_header('Set-Cookie', 'synthetic-test-cookie=value')
            if self.path != '/no-meta':
                self.send_header('X-DevelopAid-Workbook', workbook_delivery.metadata(
                    META, core.workbook_label(META), core.workbook_caption(META)))
            if self.path != '/streamlarge':
                self.send_header('Content-Length', str(100_000 if self.path == '/large' else
                                                      len(content) + (10 if self.path == '/truncated' else 0)))
            self.end_headers()
            try:
                if self.path == '/slow':
                    self.wfile.write(content[:1])
                    self.wfile.flush()
                    time.sleep(0.35)
                self.wfile.write(content)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
    http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=http.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{http.server_port}', requests
    http.shutdown()
    http.server_close()
    thread.join(timeout=2)


@pytest.fixture
def bot(monkeypatch, server):
    base, requests = server
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123456:test-only-workbook-token')
    monkeypatch.setattr(core, '_core_api_url', lambda path: base + '/book')
    monkeypatch.setattr(core, 'build_project_workbook', lambda *a, **k: pytest.fail('Render calculated an XLSX'))
    monkeypatch.setattr(wrapper, '_bot_calc_allowed', lambda *a: True)
    sent, messages = [], []
    monkeypatch.setattr(wrapper, '_send_message', lambda chat, text, **kw: messages.append(text))
    monkeypatch.setattr(core, '_telegram_send_document_bytes',
                        lambda chat, content, filename, **kw: sent.append((chat, content, filename, kw)))
    context = {'inputs': {'cadastral_numbers': CAD, 'price': 123, '_source': {'proof': 'preserve'}},
               'tep': {'custom': {'area': 7}}, 'rates': [{'date': '2026-01-01', 'rate': 12}],
               'phasing': {'enabled': True, 'phase_count': 2}, 'project_name': 'Проект',
               'session_data': {'cad': [CAD]}, 'session': 'expired-context-session'}
    monkeypatch.setattr(wrapper, '_resolve_context', lambda chat: ('expired-context-session', copy.deepcopy(context)))
    return base, requests, context, sent, messages


def test_callback_uses_exact_context_and_a_fresh_same_owner_session(bot):
    _, requests, context, sent, _ = bot
    before = copy.deepcopy(context)
    wrapper._send_model_archive(CHAT)
    path, payload = requests[-1]
    assert path == '/book'
    for key in ('inputs', 'tep', 'rates', 'phasing', 'project_name'):
        assert payload[key] == context[key]
    identity = core._telegram_verify_session(payload['session'])
    assert identity['chat_id'] == CHAT and identity['cad'] == [CAD]
    assert payload['session'] != context['session'] and 'access_key' not in payload
    assert context == before
    chat, content, filename, kwargs = sent[-1]
    assert chat == CHAT and content == xlsx() and filename == 'Книга проекта.xlsx'
    assert kwargs['content_type'] == workbook_delivery.MEDIA_TYPE
    assert 'одной очередью' in kwargs['caption'] and 'предварительная' in kwargs['caption']
    assert 'замечаний при сборке: 2' in kwargs['caption']
    assert 'Книга нежилого проекта' in core._TELEGRAM_RUNTIME['last_error']
    assert '2 замечаний' in core._TELEGRAM_RUNTIME['last_error']


@pytest.mark.parametrize('path,fragment', [('/denied', 'Доступ к участку отозван'),
    ('/html', 'другого формата'), ('/broken', 'повреждена'), ('/no-meta', 'не подтвердил'),
    ('/large', 'размер'), ('/streamlarge', 'размер'), ('/truncated', 'не полностью'), ('/slow', 'Время сборки')])
def test_callback_makes_remote_failures_visible_without_local_fallback(bot, monkeypatch, path, fragment):
    base, _, _, sent, messages = bot
    monkeypatch.setattr(core, '_core_api_url', lambda _: base + path)
    monkeypatch.setattr(core, '_MO_CALC_TIMEOUT_SECONDS', 0.1 if path == '/slow' else 2)
    monkeypatch.setattr(workbook_delivery, 'MAX_BYTES', 4096)
    started = time.monotonic()
    wrapper._send_model_archive(CHAT)
    assert not sent
    assert 'Excel-модель не собралась' in messages[-1] and fragment in messages[-1]
    if path == '/slow':
        assert time.monotonic() - started < 1


def test_attachment_path_uses_the_same_remote_transport(bot, monkeypatch):
    _, requests, context, sent, _ = bot
    monkeypatch.setattr(core, '_run_authoritative_model', lambda *a: {'consolidated': {}, 'phases': []})
    monkeypatch.setattr(core, '_parity_mismatch', lambda *a: [])
    monkeypatch.setattr(core, 'strategy_compare_for_report', lambda *a: {})
    monkeypatch.setattr(core, 'report_sensitivity', lambda *a: {})
    monkeypatch.setattr(core, '_v4_finance_hints', lambda *a: {'existing': 'local-only'})
    monkeypatch.setattr(core, '_build_developaid_pdf', lambda *a: b'pdf')
    payload = {key: copy.deepcopy(context[key]) for key in ('inputs', 'tep', 'rates', 'phasing', 'project_name')}
    payload['result'] = {}
    core._telegram_send_attachments(CHAT, payload, 'Проект', [CAD])
    assert len(sent) == 2 and sent[0][1] == b'pdf' and sent[1][1] == xlsx()
    assert requests[-1][1]['inputs'] == context['inputs']
    assert 'finance_hints' not in requests[-1][1]


def test_standalone_core_preserves_the_native_builder(monkeypatch):
    monkeypatch.setattr(core, '_core_api_url', lambda _: '')
    expected = (b'native', 'native.xlsx', {'missing': []})
    calls = []
    monkeypatch.setattr(core, 'build_project_workbook', lambda *a, **k: calls.append((a, k)) or expected)
    assert core.telegram_project_workbook(CHAT, {'a': 1}, {'b': 2}, [], {},
        project_name='native', finance_hints={'hint': 3}) == expected
    assert calls == [(({'a': 1}, {'b': 2}, [], {}), {'project_name': 'native', 'finance_hints': {'hint': 3}})]


def test_core_rechecks_live_access_and_exports_only_delivery_status(monkeypatch):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123456:test-only-workbook-token')
    decisions, builds = [], []
    allowed = [False]
    def access(chat, what, **kwargs):
        decisions.append((chat, kwargs))
        if not allowed[0]:
            raise HTTPException(402, 'Доступ к участку отозван.')
        return {'allowed': True}
    monkeypatch.setattr(core, 'calc_access_for_chat', access)
    monkeypatch.setattr(core, 'build_project_workbook',
        lambda *a, **k: builds.append((a, k)) or (xlsx(), 'Книга.xlsx', dict(META)))
    client = TestClient(core.app)
    body = {'inputs': {'cadastral_numbers': CAD}, 'tep': {},
            'session': core._telegram_session(CHAT, [CAD])}
    response = client.post('/report/workbook', json=body)
    assert response.status_code == 402 and not builds
    assert decisions[-1][0] == CHAT
    allowed[0] = True
    response = client.post('/report/workbook', json=body)
    assert response.status_code == 200 and response.content == xlsx()
    meta = json.loads(response.headers[workbook_delivery.META_HEADER])
    assert meta == {'version': 1, 'label': core.workbook_label(META),
                    'caption': core.workbook_caption(META), 'preliminary': True, 'missing_count': 2}
    assert 'private diagnostic' not in str(response.headers)
    assert client.post('/report/workbook', json={**body, 'session': ''}).status_code == 401


def test_fallback_plot_is_bound_to_the_signed_session_without_changing_inputs(monkeypatch):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123456:test-only-workbook-token')
    checks, builds = [], []
    monkeypatch.setattr(core, 'calc_access_for_chat',
                        lambda chat, what, **kw: checks.append((chat, kw)) or {'allowed': True})
    monkeypatch.setattr(core, 'build_project_workbook',
                        lambda *a, **k: builds.append((a, k)) or (xlsx(), 'book.xlsx', {}))
    client = TestClient(core.app)
    inputs = {'_source': {'unchanged': True}}
    body = {'inputs': inputs, 'tep': {}, 'session': core._telegram_session(CHAT, [CAD])}
    assert client.post('/report/workbook', json=body).status_code == 200
    assert checks[-1][0] == CHAT and checks[-1][1]['cadastral'] == [CAD]
    assert builds[-1][0][0] == inputs
    builds.clear()
    assert client.post('/report/workbook', json={**body, 'inputs': {'cadastral_numbers': OTHER},
                                               'cadastral_numbers': [CAD]}).status_code == 200
    assert checks[-1][1]['cadastral'] is None
    assert checks[-1][1]['inputs'] == {'cadastral_numbers': OTHER}


def test_paid_a_session_cannot_open_b_and_a_manual_project_keeps_its_identity(monkeypatch, tmp_path):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123456:test-only-workbook-token')
    monkeypatch.setenv('DEVELOPAID_PAYWALL', '1')
    monkeypatch.setenv('DEVELOPAID_FREE_PLOTS', '0')
    monkeypatch.setenv('DEVELOPAID_ADMIN_IDS', '9999')
    monkeypatch.delenv('DEVELOPAID_ADMIN_KEY', raising=False)
    monkeypatch.setattr(core, '_PROJECTS_DIR', tmp_path / 'projects')
    monkeypatch.setattr(core, '_projects_remote_url', lambda _: '')
    monkeypatch.setattr(core, 'access_grant_notify', lambda *a, **k: {})
    builds = []
    monkeypatch.setattr(core, 'build_project_workbook',
                        lambda *a, **k: builds.append((a, k)) or (xlsx(), 'book.xlsx', {}))
    client = TestClient(core.app)
    core.access_grant(CHAT, plot=core.access_plot(cadastral=[CAD]), days=1, source='test')
    body = {'inputs': {'cadastral_numbers': OTHER}, 'tep': {},
            'session': core._telegram_session(CHAT, [CAD]), 'cadastral_numbers': [CAD]}
    assert client.post('/report/workbook', json=body).status_code == 402
    assert not builds
    assert client.post('/report/workbook', json={**body, 'inputs': {}}).status_code == 200
    assert builds[-1][0][0] == {}
    core.access_grant(CHAT, plot=core.access_plot({'_manual_tep_import': {'project_name': 'Manual'}}),
                      days=1, source='test')
    manual = {'inputs': {}, 'tep': {}, 'project_name': 'Manual',
              'session': core._telegram_session(CHAT, [])}
    assert client.post('/report/workbook', json=manual).status_code == 200
    assert builds[-1][0][0] == {} and builds[-1][1]['project_name'] == 'Manual'
    count = len(builds)
    assert client.post('/report/workbook', json={**manual, 'project_name': 'Different'}).status_code == 402
    assert len(builds) == count


def test_transport_respects_the_existing_remaining_operation(bot):
    base, _, context, _, _ = bot
    with document_processing.operation(seconds=0.1):
        started = time.monotonic()
        with pytest.raises(RuntimeError, match='Время сборки'):
            workbook_delivery.from_core(base + '/slow', context, 180)
        assert time.monotonic() - started < 1


def test_stale_session_does_not_change_existing_admin_or_standalone_access(monkeypatch):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123456:test-only-workbook-token')
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'synthetic-workbook-test-key')
    monkeypatch.setattr(core, 'build_project_workbook', lambda *a, **k: (xlsx(), 'book.xlsx', {}))
    client = TestClient(core.app)
    body = {'inputs': {}, 'tep': {}, 'session': 'invalid-stale-session'}
    assert client.post('/report/workbook', json={**body, 'access_key': 'synthetic-workbook-test-key'}).status_code == 200
    assert client.post('/report/workbook', json=body).status_code == 401
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '')
    assert client.post('/report/workbook', json=body).status_code == 200


@pytest.mark.parametrize('value', ['attachment; filename="book.pdf"', 'attachment; filename="x.xlsx\r\nX: bad"'])
def test_filename_cannot_inject_multipart_headers_or_change_file_type(value):
    with pytest.raises(ValueError):
        workbook_delivery._filename(value)


def test_zip_has_bounded_expansion_and_real_workbook_parts(monkeypatch):
    monkeypatch.setattr(workbook_delivery, 'MAX_UNPACKED_BYTES', 1)
    with pytest.raises(ValueError, match='некорректную'):
        workbook_delivery._check_xlsx(xlsx())
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr('not-an-xlsx.txt', 'x')
    with pytest.raises(ValueError, match='некорректную'):
        workbook_delivery._check_xlsx(out.getvalue())


def test_zip_crc_damage_is_rejected_before_delivery():
    content = bytearray(xlsx())
    # Damage a compressed stream while leaving the central directory intact.
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entry = archive.infolist()[0]
        offset = entry.header_offset + 30 + len(entry.filename.encode()) + len(entry.extra)
    content[offset + 2] ^= 0x40
    with pytest.raises(ValueError, match='повреждена'):
        workbook_delivery._check_xlsx(bytes(content))


@pytest.mark.parametrize('field,value', [(10, 65535), (12, 1024 * 1024 + 1)])
def test_oversized_zip_directory_is_rejected_before_zipfile_allocates(monkeypatch, field, value):
    content = bytearray(xlsx())
    end = content.rfind(b'PK\x05\x06')
    struct.pack_into('<H' if field == 10 else '<L', content, end + field, value)
    monkeypatch.setattr(zipfile, 'ZipFile', lambda *a, **k: pytest.fail('Unbounded central directory was parsed'))
    with pytest.raises(ValueError, match='некорректную'):
        workbook_delivery._check_xlsx(bytes(content))


def test_response_header_sink_copies_only_requested_delivery_fields(server):
    base, _ = server
    headers = {'content-type': ''}
    request = urllib.request.Request(base + '/book', data=b'{}', method='POST')
    with document_processing.operation(seconds=2):
        assert document_processing.post_bytes(request, 2, response_headers=headers) == xlsx()
    assert headers == {'content-type': workbook_delivery.MEDIA_TYPE}
