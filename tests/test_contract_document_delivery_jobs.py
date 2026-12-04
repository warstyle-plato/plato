"""The native card tier is closed, lossless and independent of register codecs."""
import base64
import copy
import gzip
import hashlib
import json
import threading
import time

import pytest

import developaid_contract_document_delivery as delivery
import developaid_contract_control as control
import developaid_management_report_jobs as jobs

OWNER = 'synthetic-document-owner'
ID = 'a'*64


def seal(**extra):
    return dict(schema=delivery.PURPOSE, project='Synthetic', cut='2026-11-16',
        contract_id=ID, logical_contract_id=ID, view='raw', correction_id='', resolved={'documents_owner':ID,'source_ids':[],'absent':True,'roles':None}, **extra)


def start(store, value=None, operation='documents', **changes):
    value = {'ok': False, 'detail': 'Synthetic native source unavailable.'} if value is None else value
    args = dict(result_limit_bytes=delivery.MAX_JSON_BYTES, include_result=False,
                compress_result=True, context={'generation': 'a'*64},
                result_revision=control.BOOK_READ_ADMISSION_REVISION,
                result_metadata=lambda: seal())
    args.update(changes)
    return store.start(OWNER, delivery.PROFILE, {'operation': operation}, lambda: value, **args)['ticket']


def completed(store, ticket):
    deadline = time.monotonic()+10
    while time.monotonic() < deadline:
        value = store.poll(ticket, OWNER, delivery.PROFILE)
        if not value['pending']:
            return value
        time.sleep(.005)
    pytest.fail('Bounded synthetic native job did not finish')


def parts(store, ticket, compressed):
    output = bytearray(); offset = 0; first = None
    while True:
        part = store.poll_part(ticket, OWNER, delivery.PROFILE, offset, accept_gzip=compressed,
            required_result_revision=control.BOOK_READ_ADMISSION_REVISION)['result_part']
        first = first or part
        assert all(part[key] == first[key] for key in ('purpose', 'encoding', 'total_bytes', 'json_bytes', 'json_sha256'))
        assert part['purpose'] == delivery.PURPOSE
        chunk = base64.b64decode(part['content_base64'], validate=True)
        assert 0 < len(chunk) <= jobs.RESULT_PART_BYTES
        output.extend(chunk); offset += len(chunk)
        if offset == part['total_bytes']:
            break
    raw = gzip.decompress(output) if first['encoding'] == 'gzip' else bytes(output)
    assert len(raw) == first['json_bytes']
    assert hashlib.sha256(raw).hexdigest() == first['json_sha256']
    return raw


@pytest.mark.parametrize('operation', sorted(delivery.OPERATIONS))
def test_all_six_native_results_remain_byte_exact_in_identity_and_gzip(tmp_path, operation):
    source = {'ok': True, 'contract_id': ID, 'documents': [], 'plan':{}, 'fact':{}, 'control':{}, 'comparison':{},
              'source_audit': [{'zero': 0.0, 'unknown': None, 'amount': -12.34, 'name': 'Проверка'}]*8000}
    store = jobs.Store(tmp_path/'jobs'); ticket = start(store, source, operation)
    assert completed(store, ticket) == dict(pending=False, ticket=ticket, **source)
    expected = json.dumps(source, ensure_ascii=False, allow_nan=False).encode()
    assert parts(store, ticket, False) == parts(store, ticket, True) == expected
    value, private = store.poll_document(ticket, OWNER)
    assert value['source_audit'] == source['source_audit'] and private == seal()
    meta = store._meta(ticket)
    assert meta['result_limit_bytes'] == 32*1024*1024
    assert meta['result_bytes'] == len(expected)
    assert meta['result_sha256'] == hashlib.sha256(expected).hexdigest()
    assert 'result_codec' not in meta and 'document_delivery' not in value


@pytest.mark.parametrize('changes', [
    {'result_limit_bytes': jobs.MAX_RESULT_BYTES}, {'result_limit_bytes': jobs.MAX_EXTENDED_RESULT_BYTES},
    {'include_result': True}, {'compress_result': False}, {'result_codec': 'contract-dictionary-v1'},
    {'context': None}, {'result_revision': ''}, {'result_revision': 'future'}, {'result_metadata': None},
])
def test_reserved_profile_cannot_change_policy_or_run_an_invalid_builder(tmp_path, changes):
    with pytest.raises(ValueError):
        start(jobs.Store(tmp_path/'jobs'), **changes)


@pytest.mark.parametrize('operation', ['view', 'source-review', 'source-audit', 'term', 'upload', 'pdf-initial-commit'])
def test_other_operations_cannot_select_card_tier(tmp_path, operation):
    with pytest.raises(ValueError):
        start(jobs.Store(tmp_path/'jobs'), operation=operation)


def test_metadata_provider_cannot_leak_into_legacy_and_default_caps_stay_fixed(tmp_path):
    store = jobs.Store(tmp_path/'jobs')
    with pytest.raises(ValueError):
        store.start(OWNER, 'legacy', {}, lambda: {}, result_metadata=lambda: seal())
    assert (jobs.MAX_RESULT_BYTES, jobs.MAX_EXTENDED_RESULT_BYTES, jobs.RESULT_PART_BYTES,
            jobs.MAX_ACTIVE, jobs.MAX_RETAINED, jobs.TTL_SECONDS) == (16*1024*1024,64*1024*1024,256*1024,2,64,3600)


@pytest.mark.parametrize('value', [None, [], {'ok': True}, {'ok': True, 'contract_id': ID},
                                    {'ok': True, 'contract_id': ID, 'document': {}},
                                    {'ok': True, 'register': {'rows': []}}, {'ok': False}, {'ok': 1}])
def test_invalid_or_partial_native_card_shapes_fail_closed(tmp_path, value):
    store = jobs.Store(tmp_path/'jobs')
    ticket = start(store, value if value is not None else [])
    with pytest.raises(jobs.JobProblem):
        completed(store, ticket)


@pytest.mark.parametrize('field,value', [
    ('delivery_purpose', 'future'), ('delivery_operation', 'view'),
    ('delivery_include_result', True), ('result_limit_bytes', 64*1024*1024),
    ('result_limit_bytes', float(32*1024*1024)),
    ('compress_result', False), ('result_codec', 'contract-dictionary-v1'),
    ('result_bytes', 0), ('result_bytes', 32*1024*1024+1), ('result_sha256', ''),
    ('document_delivery', {}), ('context', None),
])
def test_corrupt_done_metadata_is_rejected_before_decode(tmp_path, monkeypatch, field, value):
    store = jobs.Store(tmp_path/'jobs'); ticket = start(store); completed(store, ticket)
    meta = store._meta(ticket); meta[field] = value; store._save(meta)
    for reader in (lambda:store.poll(ticket, OWNER, delivery.PROFILE),
                   lambda:store.poll_part(ticket, OWNER, delivery.PROFILE)):
        with pytest.raises(jobs.JobProblem) as failure:
            reader()
        assert failure.value.code == 'storage_failed'


@pytest.mark.parametrize('revision', ['', 'old-v10', 'future-v999'])
def test_revision_is_rejected_at_every_offset_without_relabel(tmp_path, revision):
    store = jobs.Store(tmp_path/'jobs'); ticket = start(store); completed(store, ticket)
    meta = store._meta(ticket); meta['result_revision'] = revision; store._save(meta)
    before = store._path(ticket, 'json').read_bytes()
    for offset in (0, 3):
        with pytest.raises(jobs.JobProblem) as failure:
            store.poll_part(ticket, OWNER, delivery.PROFILE, offset,
                required_result_revision=control.BOOK_READ_ADMISSION_REVISION)
        assert failure.value.code == 'calculation_changed'
    with pytest.raises(jobs.JobProblem):
        store.poll_document(ticket, OWNER)
    assert store._path(ticket, 'json').read_bytes() == before


def test_ticket_profile_owner_sha_and_immutable_capture_are_bound(tmp_path):
    store = jobs.Store(tmp_path/'jobs'); ticket = start(store); completed(store, ticket)
    for owner, profile in [('other', delivery.PROFILE), (OWNER, 'monitor-cumulative-v1:contracts')]:
        with pytest.raises(jobs.JobProblem) as failure:
            store.poll_part(ticket, owner, profile)
        assert failure.value.status == 404
    with pytest.raises(jobs.JobProblem) as failure:
        store.poll_document(ticket, OWNER, required_result_sha256='0'*64)
    assert failure.value.status == 409
    store._path(ticket, 'result').write_bytes(b'{"ok":false}')
    with pytest.raises(jobs.JobProblem) as failure:
        store.poll_document(ticket, OWNER)
    assert failure.value.code == 'storage_failed'


def test_document_decode_releases_shared_lock_and_uses_captured_bytes_only(tmp_path, monkeypatch):
    store = jobs.Store(tmp_path/'jobs'); ticket = start(store); completed(store, ticket)
    entered, release = threading.Event(), threading.Event()
    original = jobs.json.loads
    def blocked(data, *args, **kwargs):
        if isinstance(data, bytes) and b'Synthetic native source' in data:
            entered.set(); assert release.wait(5)
        return original(data, *args, **kwargs)
    monkeypatch.setattr(jobs.json, 'loads', blocked)
    results = []; reader = threading.Thread(target=lambda:results.append(store.poll_document(ticket, OWNER)))
    reader.start()
    try:
        assert entered.wait(1)
        # Artifact replacement after the SAME-lock capture cannot substitute a
        # later owner's bytes into this read. No pathname is reopened to decode.
        store._path(ticket, 'result').write_bytes(b'{"ok":true,"documents":[]}')
        unrelated = store.start('other', 'legacy', {}, lambda:{'ok':True})
        assert unrelated['ticket'] != ticket
    finally:
        release.set(); reader.join(5)
    assert not reader.is_alive()
    assert results[0][0]['ok'] is False


def test_document_parts_use_authoritative_policy_and_legacy_size_stays_fixed(tmp_path, monkeypatch):
    monkeypatch.setattr(delivery, 'PART_BYTES', 1024)
    store = jobs.Store(tmp_path/'jobs')
    ticket = start(store, {'ok': False, 'detail': 'x'*3000})
    completed(store, ticket)
    part = store.poll_part(ticket, OWNER, delivery.PROFILE)['result_part']
    assert len(base64.b64decode(part['content_base64'])) == delivery.client_policy()['partBytes'] == 1024
    legacy = store.start(OWNER, 'legacy', {}, lambda: {'ok': True, 'detail': 'x'*3000})['ticket']
    deadline = time.monotonic()+5
    while time.monotonic() < deadline:
        value = store.poll_part(legacy, OWNER, 'legacy')
        if not value['pending']:
            break
        time.sleep(.005)
    assert len(base64.b64decode(value['result_part']['content_base64'])) > 1024
    assert jobs.RESULT_PART_BYTES == 256*1024


def test_exact_32mib_boundary_and_one_byte_over(tmp_path):
    store = jobs.Store(tmp_path/'jobs')
    base = {'ok': True, 'contract_id': ID, 'documents': [], 'plan':{}, 'fact':{}, 'control':{}, 'comparison':{}, 'audit': ''}
    overhead = len(json.dumps(base).encode())
    base['audit'] = 'x'*(delivery.MAX_JSON_BYTES-overhead)
    ticket = start(store, base); completed(store, ticket)
    assert store._meta(ticket)['result_bytes'] == delivery.MAX_JSON_BYTES
    base['audit'] += 'x'
    ticket = start(store, base)
    with pytest.raises(jobs.JobProblem) as failure:
        completed(store, ticket)
    assert failure.value.code == 'result_too_large'
