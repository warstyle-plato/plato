"""The real PAGE receives full cards without replaying uncertain writes."""
import base64
import copy
import gzip
import hashlib
import json
from pathlib import Path
import runpy
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from tests.test_monitor_cumulative_controls import browser_page, CONTRACT, KEY
from tests.test_contract_comparison_export import native_card
from tests.test_contract_comparison_export_ui import _full_card

PREFIX = '/monitor/contracts/card-v1/'
PURPOSE = 'contract-documents-json-v1'
PART = 256 * 1024
LIMIT = 32 * 1024 * 1024
MUTATIONS = ['document-upload', 'document-links', 'document-confirm', 'document-remove', 'gpr-change']
BODIES = {
    'document-upload': {'filename': 'Synthetic.pdf', 'content_base64': 'JVBERi0='},
    'document-links': {'sha256': 'c'*64, 'estimate': 0, 'choices': [{'index': 0}], 'clear': False},
    'document-confirm': {'sha256': 'c'*64, 'kind': 'contract', 'values': {'number': 'Synthetic'}},
    'document-remove': {'sha256': 'c'*64, 'restore': False},
    'gpr-change': {'source_sha256': 'b'*64, 'expected_guard': 'd'*64, 'action': 'anchor',
                   'handover_date': '2026-03-01', 'note': 'Synthetic explicit action'},
}


def test_page_policy_is_injected_from_the_closed_server_authority(monkeypatch):
    import developaid_contract_document_delivery as delivery
    expected = {**delivery.client_policy(), 'purpose': 'synthetic-policy-injection-probe'}
    monkeypatch.setattr(delivery, 'client_policy', lambda: dict(expected))
    page = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'developaid_monitor_page.py'))
    encoded = json.dumps(expected, separators=(',', ':'), ensure_ascii=True)
    assert f'const CONTRACT_CARD_DELIVERY=Object.freeze({encoded});' in page['MONITOR_PAGE']
    assert '__CONTRACT_CARD_DELIVERY_POLICY__' not in page['MONITOR_PAGE']


def card():
    value = _full_card(native_card(), CONTRACT)
    value['ok'] = True
    value['gpr']['guard'] = 'd'*64  # explicit positive anchor fixture, matching BODIES
    value['gpr_export']['deliveryMode'] = 'legacy'  # untrusted DTO cannot choose a route/profile
    value['comparison_export']['deliveryMode'] = 'legacy'
    value['transport_evidence'] = {'zero': 0, 'unknown': None, 'order': [3, 0, None, 1],
                                   'text': '<img src=x onerror=alert(1)>', 'padding': 'x'*300000}
    return value


class Delivery:
    """Strict offline server envelope; never a replacement financial parser."""
    def __init__(self, value=None, *, encoding='identity', part_bytes=PART):
        self.value = copy.deepcopy(value if value is not None else card())
        self.raw = json.dumps(self.value, ensure_ascii=False).encode()
        self.encoding = encoding
        self.part_bytes = part_bytes
        self.jobs, self.admissions, self.parts, self.exports = {}, [], [], []
        self.mutate_part = None
        self.lost_admission = None
        self.decline_once = None
        self.unsupported = False
        self.failed_results = 0
        self.fail_offset = 0
        self.hold_result = False
        self.held = []

    def __call__(self, route):
        name = urlparse(route.request.url).path.removeprefix(PREFIX)
        body = route.request.post_data_json
        assert body['key'] == KEY and 'key' not in route.request.url
        if name in ['gpr.xlsx', 'comparison.xlsx']:
            self.exports.append((name, body))
            return route.fulfill(status=409, json={'detail': 'Synthetic export source check'})
        if name != 'result-part':
            assert name in ['documents', *MUTATIONS]
            assert not {'profile', 'purpose', 'result_limit_bytes', 'wire_format', 'chunked'} & body.keys()
            self.admissions.append((name, body))
            if self.unsupported:
                return route.fulfill(status=404, json={'detail': 'Not Found'})
            if self.decline_once == name:
                self.decline_once = None
                return route.fulfill(status=429, json={'detail': 'Synthetic native admission declined'})
            ticket = body['ticket']
            assert len(ticket) == 32 and ticket not in self.jobs
            self.jobs[ticket] = name
            if self.lost_admission == name:
                self.lost_admission = None
                return route.abort('connectionfailed')
            return route.fulfill(json={'pending': False, 'result_ready': True, 'ticket': ticket})
        assert set(body) == {'key', 'session', 'ticket', 'offset', 'accept_gzip'}
        assert body['ticket'] in self.jobs and type(body['offset']) is int
        self.parts.append(copy.deepcopy(body))
        if self.hold_result:
            self.held.append(route)
            return
        if self.failed_results and body['offset'] >= self.fail_offset:
            self.failed_results -= 1
            return route.abort('connectionfailed')
        self.fulfill_part(route, body)

    def fulfill_part(self, route, body):
        encoding = self.encoding if body['accept_gzip'] else 'identity'
        data = gzip.compress(self.raw, mtime=0) if encoding == 'gzip' else self.raw
        offset = body['offset']
        assert 0 <= offset < len(data)
        envelope = {'pending': False, 'ticket': body['ticket'], 'result_part': {
            'purpose': PURPOSE, 'offset': offset, 'total_bytes': len(data), 'encoding': encoding,
            'json_bytes': len(self.raw), 'json_sha256': hashlib.sha256(self.raw).hexdigest(),
            'content_base64': base64.b64encode(data[offset:offset+self.part_bytes]).decode()}}
        if self.mutate_part:
            self.mutate_part(envelope, body)
        route.fulfill(json=envelope)


def opened(page, delivery):
    page.route('**/monitor/contracts/card-v1/**', delivery)
    page.locator('#contractsTab').click()
    page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()


def ready(page):
    page.wait_for_function("contractDocumentsState.deliveryMode==='card-v1'&&contractDocumentTransfer===null")


@pytest.mark.parametrize('oversized', [False, True])
def test_injected_part_limit_controls_length_and_rejects_base64_before_decode(monkeypatch, oversized):
    import developaid_contract_document_delivery as delivery_policy
    import tests.test_monitor_cumulative_controls as controls
    policy = {**delivery_policy.client_policy(), 'partBytes': 1024}
    monkeypatch.setattr(delivery_policy, 'client_policy', lambda: dict(policy))
    page_data = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'developaid_monitor_page.py'))
    monkeypatch.setattr(controls, 'MONITOR_PAGE', page_data['MONITOR_PAGE'])
    value = card()
    value['transport_evidence']['padding'] = 'x'*12000
    delivery = Delivery(value, part_bytes=PART if oversized else policy['partBytes'])
    with browser_page() as (page, _, errors):
        page.route('**/monitor/contracts/card-v1/**', delivery)
        result = page.evaluate("""async()=>{
          let decoded=0;const native=atob;globalThis.atob=value=>{decoded++;return native(value)};
          const transfer={ticket:cumulativeNonce()};
          try{const d=await cumulativeJob(contractCardRoute('documents','card-v1'),contractCardRoute('result-part','card-v1'),
            {project:'Synthetic',cut:'2026-03-05',contract_id:'a'.repeat(64)},()=>true,()=>{},
            {ticket:transfer.ticket,transfer,chunked:true,card:true,cardContractId:'a'.repeat(64)});
            return{ok:d.ok,decoded};}
          catch(error){return{failed:true,decoded};}
        }""")
        assert len(delivery.admissions) == 1 and not errors
        if oversized:
            assert result == {'failed': True, 'decoded': 0}
            assert len(delivery.parts) == 1
        else:
            assert result == {'ok': True, 'decoded': len(delivery.parts)}
            assert [p['offset'] for p in delivery.parts] == list(range(0, len(delivery.raw), policy['partBytes']))


def mutate(page, name):
    page.evaluate("""({name,body})=>{
      window.savedCallbacks=0;window.mutationResult=null;
      window.mutationPromise=contractDocumentsCall('a'.repeat(64),'/monitor/contracts/'+name,body,
        ()=>{window.savedCallbacks++;return 'Synthetic saved success'}).then(d=>window.mutationResult=d||null);
    }""", {'name': name, 'body': BODIES[name]})


@pytest.mark.parametrize('width', [390, 1440])
@pytest.mark.parametrize('encoding', ['identity', 'gzip'])
def test_native_full_card_and_closed_export_mode_are_lossless(width, encoding):
    delivery = Delivery(encoding=encoding)
    with browser_page(width) as (page, responses, errors):
        opened(page, delivery)
        ready(page)
        assert len(delivery.admissions) == 1
        assert page.evaluate('contractGprExport.deliveryMode') == 'card-v1'
        assert page.evaluate('contractDocumentsState.comparisonExport.deliveryMode') == 'card-v1'
        assert page.evaluate("contractCardRoute('comparison.xlsx',contractDocumentsState.comparisonExport.deliveryMode)") == PREFIX+'comparison.xlsx'
        assert page.evaluate("contractCardRoute('gpr.xlsx','legacy')") == '/monitor/contracts/gpr.xlsx'
        page.locator('#contractGprDownload').click()
        expect(page.locator('#contractGprMsg')).to_contain_text('Synthetic export source check')
        assert delivery.exports[0][0] == 'gpr.xlsx'
        assert delivery.exports[0][1]['ticket'] == delivery.admissions[0][1]['ticket']
        assert not any(path in ['/monitor/contracts/documents', '/monitor/contracts/gpr.xlsx'] for path, _, _ in responses.calls)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors


@pytest.mark.parametrize('name', MUTATIONS)
def test_each_full_card_mutation_has_one_admission_and_verified_done(name):
    delivery = Delivery(encoding='gzip')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        mutate(page, name)
        page.wait_for_function('window.savedCallbacks===1&&contractDocumentTransfer===null')
        observed = page.evaluate('window.mutationResult')
        expected = copy.deepcopy(delivery.value)
        ticket = delivery.admissions[-1][1]['ticket']
        expected.update(ticket=ticket, pending=False)
        assert observed == expected
        assert [v[0] for v in delivery.admissions] == ['documents', name]
        assert all(delivery.admissions[-1][1][k] == v for k, v in BODIES[name].items())
        assert not errors


def operational_fixture(responses):
    """Explicit fixture ownership; result identity never comes from POST raw ID."""
    correction = {'decision_id': 'e'*32, 'read_guard': 'f'*64,
                  'roles': {'execution_raw_id': 'b'*64, 'documents_raw_id': 'c'*64}}
    responses.data['rows'][0]['source_correction'] = copy.deepcopy(correction)
    responses.data['raw_rows'] = [{'id': 'b'*64, 'physical_items': []},
                                  {'id': 'c'*64, 'physical_items': []}]
    return correction


@pytest.mark.parametrize('name', MUTATIONS)
def test_operational_mutation_and_resume_keep_raw_owner_distinct_from_logical_card(name):
    value = card()
    with browser_page() as (page, responses, errors):
        value['source_correction'] = operational_fixture(responses)
        delivery = Delivery(value, encoding='gzip')
        opened(page, delivery)
        ready(page)
        read = delivery.admissions[0][1]
        assert read['view'] == 'operational' and read['contract_id'] == CONTRACT
        assert read['logical_contract_id'] == CONTRACT
        delivery.lost_admission = name
        mutate(page, name)
        expect(page.locator('[data-card-recovery="result"]')).to_be_visible()
        sent = delivery.admissions[-1][1]
        assert sent['contract_id'] == 'c'*64 and sent['logical_contract_id'] == CONTRACT
        assert sent['correction_id'] == 'e'*32 and sent['correction_guard'] == 'f'*64
        assert page.evaluate('contractDocumentTransfer.id') == CONTRACT
        assert page.evaluate('contractDocumentTransfer.payload.contract_id') == 'c'*64
        page.locator('[data-card-recovery="result"]').click()
        ready(page)
        assert page.evaluate('contractDocumentsState.id') == CONTRACT
        assert page.evaluate('contractGprExport.id') == CONTRACT
        assert page.evaluate('contractDocumentsState.comparisonExport.id') == CONTRACT
        assert page.evaluate('window.savedCallbacks') == 1
        page.locator('#contractGprDownload').click()
        expect(page.locator('#contractGprMsg')).to_contain_text('Synthetic export source check')
        assert delivery.exports[-1][1]['contract_id'] == CONTRACT
        assert page.evaluate("contractCardRoute('comparison.xlsx',contractDocumentsState.comparisonExport.deliveryMode)") == PREFIX+'comparison.xlsx'
        assert [operation for operation, _ in delivery.admissions] == ['documents', name]
        assert not errors


def test_operational_raw_owner_reply_is_rejected_as_another_card():
    with browser_page() as (page, responses, errors):
        value = card();value['source_correction'] = operational_fixture(responses)
        delivery = Delivery(value, encoding='gzip')
        opened(page, delivery)
        ready(page)
        delivery.raw = json.dumps({**value, 'contract_id': 'c'*64}).encode()
        mutate(page, 'document-remove')
        expect(page.locator('[data-card-recovery="result"]')).to_be_visible()
        assert page.evaluate('window.savedCallbacks') == 0
        assert page.evaluate('contractDocumentsState.id') == CONTRACT
        assert delivery.admissions[-1][1]['contract_id'] == 'c'*64
        assert not errors


@pytest.mark.parametrize('name', MUTATIONS)
def test_lost_initial_ack_recovers_result_only_same_ticket_even_at_zero(name):
    delivery = Delivery(encoding='gzip')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        delivery.lost_admission = name
        mutate(page, name)
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Изменение могло сохраниться')
        ticket = delivery.admissions[-1][1]['ticket']
        assert page.evaluate('contractDocumentTransfer.offset||0') == 0
        assert page.evaluate('window.savedCallbacks') == 0
        page.locator('[data-card-recovery="result"]').click()
        ready(page)
        assert [v[0] for v in delivery.admissions] == ['documents', name]
        assert delivery.parts[-1]['ticket'] == ticket and delivery.parts[-1]['offset'] == 0
        assert page.evaluate('window.savedCallbacks') == 1
        assert not errors


def test_uncertain_write_fresh_verification_is_read_only_and_never_resubmits():
    delivery = Delivery(encoding='gzip')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        delivery.lost_admission = 'document-remove'
        mutate(page, 'document-remove')
        expect(page.locator('[data-card-recovery="read"]')).to_be_visible()
        mutate(page, 'document-confirm')
        assert [v[0] for v in delivery.admissions] == ['documents', 'document-remove']
        page.locator('[data-card-recovery="read"]').click()
        ready(page)
        assert [v[0] for v in delivery.admissions] == ['documents', 'document-remove', 'documents']
        assert page.evaluate('window.savedCallbacks') == 0
        assert not errors


def test_lost_final_part_retries_only_the_result_and_resumes_existing_bytes():
    delivery = Delivery()
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        delivery.failed_results = 4
        delivery.fail_offset = PART
        mutate(page, 'document-links')
        expect(page.locator('[data-card-recovery="result"]')).to_be_visible(timeout=12000)
        ticket = delivery.admissions[-1][1]['ticket']
        assert page.evaluate('contractDocumentTransfer.offset') == PART
        assert page.evaluate('window.savedCallbacks') == 0
        page.locator('[data-card-recovery="result"]').click()
        ready(page)
        polls = [p for p in delivery.parts if p['ticket'] == ticket]
        assert [p['offset'] for p in polls] == [0, PART, PART, PART, PART, PART]
        assert [name for name, _ in delivery.admissions] == ['documents', 'document-links']
        assert page.evaluate('window.savedCallbacks') == 1 and not errors


def test_native_429_decline_keeps_exact_ticket_and_body_until_one_admission():
    delivery = Delivery(encoding='gzip')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        delivery.decline_once = 'document-remove'
        mutate(page, 'document-remove')
        page.wait_for_function('window.savedCallbacks===1')
        attempts = [body for name, body in delivery.admissions if name == 'document-remove']
        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert list(delivery.jobs.values()).count('document-remove') == 1 and not errors


def test_decoded_native_error_never_calls_saved_success_or_replays_a_mutation():
    delivery = Delivery(encoding='gzip')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        delivery.raw = json.dumps({'ok': False, 'detail': 'Source changed after native write',
                                    'document_change_saved': True}).encode()
        mutate(page, 'document-confirm')
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Изменение сохранено, но карточка ещё не получена')
        assert page.evaluate('window.savedCallbacks') == 0
        page.locator('[data-card-recovery="result"]').click()
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Source changed after native write')
        assert [name for name, _ in delivery.admissions] == ['documents', 'document-confirm']
        assert page.evaluate('window.savedCallbacks') == 0 and not errors


def test_fixed_32MiB_plain_json_boundary_is_verified_before_return():
    value = {'ok': True, 'contract_id': CONTRACT, 'documents': [], 'plan': {}, 'fact': {},
             'control': {}, 'comparison': {}, 'padding': ''}
    value['padding'] = 'x'*(LIMIT-len(json.dumps(value).encode()))
    delivery = Delivery(value, encoding='gzip')
    assert len(delivery.raw) == LIMIT
    with browser_page() as (page, _, errors):
        page.route('**/monitor/contracts/card-v1/**', delivery)
        result = page.evaluate("""async()=>{
          const transfer={ticket:cumulativeNonce()};
          const d=await cumulativeJob(contractCardRoute('documents','card-v1'),contractCardRoute('result-part','card-v1'),
            {project:'Synthetic',cut:'2026-03-05',contract_id:'a'.repeat(64)},()=>true,()=>{},
            {ticket:transfer.ticket,transfer,chunked:true,card:true,cardContractId:'a'.repeat(64),acceptGzip:true});
          return{ok:d.ok,padding:d.padding.length,jsonBytes:transfer.jsonBytes,sha:transfer.jsonSha256};
        }""")
        assert result == {'ok': True, 'padding': len(value['padding']), 'jsonBytes': LIMIT,
                          'sha': hashlib.sha256(delivery.raw).hexdigest()}
        assert not errors


@pytest.mark.parametrize('kind', ['purpose', 'mixed_purpose', 'hash', 'mixed_hash', 'ticket', 'encoding', 'order', 'duplicate', 'size', 'json_size', 'base64', 'truncated', 'gzip_bomb', 'utf8', 'root', 'sections', 'contract'])
def test_bad_or_mixed_parts_never_render_a_partial_card(kind):
    delivery = Delivery()
    if kind == 'utf8': delivery.raw = b'\xff'
    if kind == 'root': delivery.raw = b'{"ok":true,"document":{"saved":true}}'
    if kind == 'sections': delivery.raw = json.dumps({**delivery.value, 'plan': None}).encode()
    if kind == 'contract': delivery.raw = json.dumps({**delivery.value, 'contract_id': 'b'*64}).encode()
    if kind == 'gzip_bomb': delivery.encoding = 'gzip'
    def damage(envelope, body):
        part = envelope['result_part']
        if kind == 'purpose': part['purpose'] = 'another-purpose'
        if kind == 'mixed_purpose' and body['offset']: part['purpose'] = 'another-purpose'
        if kind == 'hash': part['json_sha256'] = '0'*64
        if kind == 'mixed_hash' and body['offset']: part['json_sha256'] = '0'*64
        if kind == 'ticket': envelope['ticket'] = 'b'*32
        if kind == 'encoding' and body['offset']: part['encoding'] = 'gzip'
        if kind == 'order': part['offset'] += 1
        if kind == 'duplicate' and body['offset']: part['offset'] = 0
        if kind == 'size': part['total_bytes'] = LIMIT+1
        if kind == 'json_size': part['json_bytes'] = LIMIT+1
        if kind == 'base64': part['content_base64'] = '!!!!'
        if kind == 'truncated': part['content_base64'] = part['content_base64'][:-4]
        if kind == 'gzip_bomb': part['json_bytes'] -= 1
    delivery.mutate_part = damage
    with browser_page() as (page, _, errors):
        page.evaluate('()=>{window.cardRenders=0;const native=renderContractDocuments;renderContractDocuments=(...a)=>{window.cardRenders++;return native(...a)}}')
        opened(page, delivery)
        expect(page.locator('[data-card-recovery="result"]')).to_be_visible()
        assert page.evaluate('window.cardRenders') == 0
        assert not page.evaluate('contractDocumentsState.deliveryMode')
        assert len(delivery.admissions) == 1 and not errors


def test_browser_without_gzip_uses_identity_and_without_hash_cannot_admit():
    with browser_page(init='globalThis.DecompressionStream=undefined') as (page, _, errors):
        delivery = Delivery(encoding='gzip')
        opened(page, delivery)
        ready(page)
        assert all(p['accept_gzip'] is False for p in delivery.parts) and not errors
    with browser_page(init="Object.defineProperty(crypto,'subtle',{value:undefined})") as (page, _, errors):
        delivery = Delivery()
        opened(page, delivery)
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Браузер не может проверить')
        mutate(page, 'document-remove')
        assert not delivery.admissions and not errors


@pytest.mark.parametrize('bad_digest', ['reject', 'wrong'])
def test_failing_sha_capability_preflight_prevents_a_mutation_admission(bad_digest):
    delivery = Delivery(encoding='gzip')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        ready(page)
        page.evaluate("kind=>{crypto.subtle.digest=kind==='reject'?(async()=>{throw Error('Synthetic unsupported SHA256')}):(async()=>new Uint8Array(32).buffer)}", bad_digest)
        mutate(page, 'document-remove')
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Браузер не может проверить')
        assert [name for name, _ in delivery.admissions] == ['documents']
        assert page.evaluate('window.savedCallbacks') == 0 and not errors


def test_old_core_404_prevents_mutation_and_has_no_legacy_fallback():
    delivery = Delivery();delivery.unsupported = True
    with browser_page() as (page, responses, errors):
        opened(page, delivery)
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Сервер пока не поддерживает')
        mutate(page, 'document-confirm')
        expect(page.locator('#contractDocumentsMsg')).to_contain_text('Сервер пока не поддерживает')
        assert [v[0] for v in delivery.admissions] == ['documents']
        assert not delivery.jobs and not errors
        assert not any(path in ['/monitor/contracts/documents', '/monitor/contracts/document-confirm'] for path, _, _ in responses.calls)


@pytest.mark.parametrize('change', ['cut', 'project', 'view', 'correction', 'key', 'session', 'auth_epoch'])
def test_context_change_discards_late_bytes_without_render_or_replay(change):
    delivery = Delivery();delivery.hold_result = True
    with browser_page() as (page, _, errors):
        page.evaluate('()=>{window.cardRenders=0;const native=renderContractDocuments;renderContractDocuments=(...a)=>{window.cardRenders++;return native(...a)}}')
        with page.expect_request('**/monitor/contracts/card-v1/result-part'):
            opened(page, delivery)
        page.wait_for_function("contractDocumentTransfer!==null")
        assert len(delivery.held) == 1
        page.evaluate("""change=>{
          if(change==='view')contractRawMode=true;
          if(change==='correction')contractById('a'.repeat(64)).source_correction={decision_id:'changed',read_guard:'changed',roles:{execution_raw_id:'a'.repeat(64),documents_raw_id:'a'.repeat(64)}};
          if(change==='cut')$('cut').value='2026-01-01';
          if(change==='project')$('project').value='Other';
          if(change==='key')localStorage.setItem('plato_projects_key','changed');
          if(change==='session')localStorage.setItem('session','changed');
          if(change==='auth_epoch')authEpoch++;
        }""", change)
        delivery.hold_result = False
        request = delivery.held.pop()
        delivery.fulfill_part(request, request.request.post_data_json)
        page.wait_for_function('contractDocumentTransfer===null')
        assert page.evaluate('window.cardRenders') == 0
        assert len(delivery.admissions) == 1 and not errors


@pytest.mark.parametrize('change', ['owner', 'host', 'mutation', 'newer', 'auth', 'key', 'session',
                                    'project', 'cut', 'view', 'correction', 'close'])
def test_failed_initial_read_recovery_remains_bound_to_current_read_host_owner_and_context(change):
    delivery = Delivery()
    delivery.mutate_part = lambda envelope, body: envelope['result_part'].update(purpose='wrong-purpose')
    with browser_page() as (page, _, errors):
        opened(page, delivery)
        expect(page.locator('[data-card-recovery="result"]')).to_be_visible()
        assert page.evaluate("contractDocumentsState.id===''&&contractDocumentTransfer.mutation===false")
        page.evaluate("""()=>{window.initialRead=contractDocumentTransfer;
          window.oldReadGroup=document.querySelector('[data-contract-recovery-group]');
          window.oldReadCallbacks=[...document.querySelectorAll('[data-card-recovery]')].map(b=>b.onclick);
          window.readRecoveryRequests=[];const native=fetch;window.fetch=(...args)=>{readRecoveryRequests.push(args[0]);return native(...args)}}""")
        script = {
            'owner': "contractDocumentsState={...contractDocumentsState,id:'b'.repeat(64)}",
            'host': "{const host=initialRead.host,foreign=host.cloneNode(true);foreign.removeAttribute('id');host.after(foreign);initialRead.host=foreign}",
            'mutation': 'initialRead.mutation=true',
            'newer': "contractDocumentTransfer={...initialRead,ticket:'9'.repeat(32)}",
            'auth': 'authEpoch++',
            'key': "localStorage.setItem(ADMIN_KEY,'synthetic-replacement-read-key')",
            'session': "localStorage.setItem(WEB_SESSION_KEY,'synthetic-replacement-read-session')",
            'correction': "contractRegister.rows[0].source_correction={decision_id:'e'.repeat(32),read_guard:'f'.repeat(64),roles:{documents_raw_id:'c'.repeat(64)}}",
            'project': "$('project').value='Synthetic different read project'",
            'cut': "$('cut').value='2026-03-06'",
            'view': 'contractRawMode=!contractRawMode',
            'close': 'closeContractDialog(false)',
        }[change]
        # Do not let removal alone conceal a missing affinity check: call saved
        # handlers once while their original group is still attached too.
        page.evaluate('()=>{'+script+';for(const fn of oldReadCallbacks)fn()}')
        assert page.evaluate('readRecoveryRequests') == []
        page.evaluate('()=>{syncContractDocumentRecovery();for(const fn of oldReadCallbacks)fn()}')
        assert page.evaluate('!oldReadGroup.isConnected')
        if change != 'newer':
            expect(page.locator('[data-card-recovery]')).to_have_count(0)
        else:
            expect(page.locator('[data-contract-recovery-group]')).to_have_count(1)
            assert page.evaluate("contractDocumentTransfer.ticket==='9'.repeat(32)")
        assert page.evaluate('readRecoveryRequests') == []
        assert page.evaluate("""()=>{const newer={...initialRead,ticket:'8'.repeat(32)};contractDocumentTransfer=newer;
          for(const fn of oldReadCallbacks)fn();return contractDocumentTransfer===newer&&readRecoveryRequests.length===0}""")
        assert len(delivery.admissions) == 1 and not errors
