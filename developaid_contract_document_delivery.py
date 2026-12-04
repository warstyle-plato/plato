"""Closed, lossless transport policy for native full document cards.

This module does not select, confirm or calculate business inputs. Its private
producer seal records the document owner already resolved by the native worker.
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import json
import re

PURPOSE = 'contract-documents-json-v1'
PROFILE = 'monitor-cumulative-v1:contracts:documents-json-v1'
MODE = 'card-v1'
PREFIX = '/monitor/contracts/'+MODE+'/'
MAX_JSON_BYTES = 32 * 1024 * 1024
PART_BYTES = 256 * 1024
MAX_SEAL_BYTES = 64 * 1024
OPERATIONS = frozenset({'documents', 'document-upload', 'document-links',
                        'document-confirm', 'document-remove', 'document-gpr'})
PATHS = frozenset(PREFIX+name for name in (
    'documents', 'document-upload', 'document-links', 'document-confirm',
    'document-remove', 'gpr-change', 'result-part', 'gpr.xlsx', 'comparison.xlsx'))
_HASH = re.compile(r'^[0-9a-f]{64}$')
_COLLECTOR = contextvars.ContextVar('contract_document_delivery', default=None)


def client_policy():
    """The page receives this closed server policy, never caller options."""
    return {'mode': MODE, 'purpose': PURPOSE, 'maxBytes': MAX_JSON_BYTES,
            'partBytes': PART_BYTES, 'prefix': PREFIX}


def _hash(value):
    return isinstance(value, str) and _HASH.fullmatch(value) is not None


def check_result(value):
    if not isinstance(value, dict) or type(value.get('ok')) is not bool:
        raise ValueError('invalid native document result')
    if value['ok']:
        if (not _hash(value.get('contract_id'))
                or not isinstance(value.get('documents'), list)
                or any(not isinstance(value.get(key), dict) for key in ('plan','fact','control','comparison'))):
            raise ValueError('incomplete native document card')
    elif not isinstance(value.get('detail'), str) or not value['detail']:
        raise ValueError('invalid native document error')
    return value


def current_revision():
    import developaid_contract_control as control
    return control.BOOK_READ_ADMISSION_REVISION


def check_policy(meta, *, done=False):
    if (meta.get('profile') != PROFILE or meta.get('delivery_purpose') != PURPOSE
            or meta.get('delivery_operation') not in OPERATIONS
            or type(meta.get('result_limit_bytes')) is not int or meta['result_limit_bytes'] != MAX_JSON_BYTES
            or meta.get('delivery_include_result') is not False
            or meta.get('compress_result') is not True or meta.get('result_codec')
            or not isinstance(meta.get('context'), dict)
            or not isinstance(meta.get('result_revision'), str) or not meta['result_revision']):
        raise ValueError('invalid document delivery policy')
    if done:
        if (type(meta.get('result_bytes')) is not int
                or not 0 < meta['result_bytes'] <= MAX_JSON_BYTES
                or not _hash(meta.get('result_sha256'))):
            raise ValueError('invalid document artifact metadata')
        check_seal(meta.get('document_delivery'))


def check_seal(seal):
    fields = {'schema', 'project', 'cut', 'contract_id', 'logical_contract_id',
              'view', 'correction_id', 'resolved'}
    if not isinstance(seal, dict) or set(seal) != fields or seal.get('schema') != PURPOSE:
        raise ValueError('invalid document delivery seal')
    if (not isinstance(seal['project'], str) or not 0 < len(seal['project']) <= 200
            or not isinstance(seal['cut'], str)
            or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', seal['cut'])
            or any(not _hash(seal[field]) for field in ('contract_id', 'logical_contract_id'))
            or seal['view'] not in ('raw', 'operational')
            or (seal['view'] == 'operational' and not _hash(seal['correction_id']))
            or (seal['view'] == 'raw' and seal['correction_id'] != '')):
        raise ValueError('invalid document delivery role')
    dt.date.fromisoformat(seal['cut'])
    resolved = seal['resolved']
    if resolved is not None:
        if (not isinstance(resolved, dict) or set(resolved) != {'documents_owner', 'source_ids', 'absent', 'roles'}
                or not _hash(resolved['documents_owner'])
                or not isinstance(resolved['source_ids'], list) or len(resolved['source_ids']) > 256
                or any(not _hash(v) for v in resolved['source_ids'])
                or len(set(resolved['source_ids'])) != len(resolved['source_ids'])
                or type(resolved['absent']) is not bool
                or (resolved['roles'] is not None and not isinstance(resolved['roles'], dict))):
            raise ValueError('invalid document delivery sources')
        if seal['view'] == 'raw':
            if resolved['documents_owner'] != seal['contract_id'] or resolved['roles'] is not None:
                raise ValueError('invalid raw document owner')
        else:
            from developaid_contract_correction import ROLE_FIELDS
            roles = resolved['roles']
            if (not isinstance(roles, dict) or set(roles) != ROLE_FIELDS
                    or not _hash(roles['documents_raw_id']) or not _hash(roles['execution_raw_id'])
                    or not _hash(roles['execution_token'])
                    or (roles['price_raw_id'] is None) != (roles['price_token'] is None)
                    or roles['price_raw_id'] is not None and (not _hash(roles['price_raw_id']) or not _hash(roles['price_token']))
                    or roles['documents_raw_id'] != resolved['documents_owner']):
                raise ValueError('invalid operational document roles')
    if len(json.dumps(seal, ensure_ascii=False, allow_nan=False).encode()) > MAX_SEAL_BYTES:
        raise ValueError('document delivery seal too large')
    return seal


class Collector:
    def __init__(self, payload):
        self.seal = dict(schema=PURPOSE, project=payload['project'], cut=payload['cut'],
            contract_id=payload['contract_id'],
            logical_contract_id=(payload.get('logical_contract_id') or payload['contract_id'])
                if payload.get('view') == 'operational' else payload['contract_id'],
            view=payload.get('view', 'raw'),
            correction_id=payload.get('correction_id', '') if payload.get('view') == 'operational' else '',
            resolved=None)
        check_seal(self.seal)
        self.result = None

    def capture(self, owner, acts, selected):
        import developaid_contract_files as files
        ids = list(dict.fromkeys((acts or {}).get('document_source_ids') or []))
        folders = files._folders(self.seal['project'], owner, {'document_source_ids': ids})
        self.seal['resolved'] = dict(documents_owner=owner, source_ids=ids,
            absent=all(not folder.exists() and not folder.is_symlink() for folder in folders),
            roles=(selected or {}).get('roles'))
        check_seal(self.seal)

    def finish(self, result):
        check_result(result)
        resolved = self.seal['resolved']
        if result['ok']:
            if resolved is None:
                raise ValueError('missing authoritative document resolution')
            if not result.get('gpr'):
                if not resolved['absent']:
                    raise ValueError('unsealed empty native document result')
                _require_absent(self.seal)
            _check_binding(self.seal, result)
        self.result = json.loads(json.dumps(self.seal, ensure_ascii=False, allow_nan=False))
        return result

    def metadata(self):
        return check_seal(self.result)


@contextlib.contextmanager
def collect(payload):
    collector = Collector(payload)
    token = _COLLECTOR.set(collector)
    try:
        yield collector
    finally:
        _COLLECTOR.reset(token)


def capture_resolution(documents_owner, acts, selected):
    collector = _COLLECTOR.get()
    if collector is not None:
        collector.capture(documents_owner, acts, selected)


def _require_absent(seal):
    import developaid_contract_files as files
    resolved = seal['resolved']
    folders = files._folders(seal['project'], resolved['documents_owner'],
                             {'document_source_ids': resolved['source_ids']})
    if not resolved['absent'] or any(folder.exists() or folder.is_symlink() for folder in folders):
        raise ValueError('document folders changed after empty listing')


def _check_binding(seal, result):
    resolved = seal['resolved']
    expected_id = seal['logical_contract_id'] if seal['view'] == 'operational' else seal['contract_id']
    if result.get('contract_id') != expected_id:
        raise ValueError('document result owner mismatch')
    binding = result.get('gpr')
    if binding and (binding.get('project') != seal['project'] or binding.get('cut') != seal['cut']
            or binding.get('contract_id') != expected_id
            or (binding.get('documents_raw_id') or binding.get('contract_id')) != resolved['documents_owner']
            or list(binding.get('document_source_ids') or []) != resolved['source_ids']):
        raise ValueError('document graph binding mismatch')
    selected = result.get('source_correction')
    if seal['view'] == 'operational':
        if (not isinstance(selected, dict) or selected.get('decision_id') != seal['correction_id']
                or result.get('documents_raw_id') != resolved['documents_owner']
                or selected.get('roles') != resolved['roles']
                or (selected.get('roles') or {}).get('documents_raw_id') != resolved['documents_owner']
                or not isinstance(selected.get('input_guard'), dict)):
            raise ValueError('operational document role mismatch')
    elif selected:
        raise ValueError('unexpected operational document role')


@contextlib.contextmanager
def current_scope(seal, result):
    """Use native namespace/source and operational ownership guards, twice."""
    import developaid_contract_ownership as ownership
    import developaid_contract_identity_store as identity_store
    check_seal(seal)
    check_result(result)
    if not result['ok']:
        yield
        return
    # Keep the native final namespace pin after all card/export work and the
    # last full book/source check, for raw and operational results alike.
    with identity_store.namespace(seal['project']):
        _check_binding(seal, result)
        if not result.get('gpr'):
            _require_absent(seal)
        if seal['view'] == 'operational':
            with ownership.read_scope(seal['project'], seal['cut']) as scope:
                scope.adopt({'logical_ownership': {'read_guard': result['source_correction']['input_guard']}})
                scope.check()
                yield
                _check_binding(seal, result)
                if not result.get('gpr'):
                    _require_absent(seal)
        else:
            yield
            _check_binding(seal, result)
            if not result.get('gpr'):
                _require_absent(seal)


def check_metadata_result(seal, result):
    check_seal(seal)
    check_result(result)
    if result['ok']:
        if seal['resolved'] is None:
            raise ValueError('missing document producer resolution')
        _check_binding(seal, result)
    return seal
