"""Native source races remain inside the final operational ownership seal."""
import copy
import json
import time

import pytest
from fastapi.testclient import TestClient

import main
import developaid_contract_document_delivery as delivery
import developaid_contract_execution_books as books
import developaid_contract_gpr as gpr
import developaid_contract_identity_store as journal
import developaid_contract_ownership as ownership
import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from tests.test_contract_logical_ownership import pair
from tests.test_contract_source_correction import confirm, PROJECT, CUT

KEY = 'synthetic-current-card-source-key'
SESSION = 'synthetic-current-card-source-session'


@pytest.fixture
def retained(pair, monkeypatch):
    confirm(pair)
    row, = contracts.build(PROJECT, CUT, include_history=False)['rows']
    selected = row['source_correction']
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    client = TestClient(main.app)
    response = client.post('/monitor/contracts/card-v1/documents', json={
        'key': KEY, 'session': SESSION, 'project': PROJECT, 'cut': CUT,
        'contract_id': row['id'], 'view': 'operational',
        'logical_contract_id': row['id'], 'correction_id': selected['decision_id'],
        'correction_guard': selected['read_guard']})
    assert response.status_code == 202, response.text
    ticket = response.json()['ticket']
    store = jobs.Store(monitor._SNAPSHOT_DIR / '.cumulative_jobs',
                       context_validator=ledgers.validate_snapshot_job_context)
    owner = jobs.owner_binding(KEY, SESSION, delivery.PROFILE)
    until = time.monotonic() + 10
    while time.monotonic() < until:
        value, seal = store.poll_document(ticket, owner)
        if not value['pending']:
            assert value['ok'] and value['source_correction']['input_guard']
            assert value['contract_execution_book_seal']['context']['execution_book_read']['roster']['cut'] == CUT
            return pair, value, seal
        time.sleep(.005)
    pytest.fail('Bounded native operational card did not finish')


def change_terms(pair):
    (pair['root'] / 'cumulative_terms.json').write_text(json.dumps({pair['old']: {
        'deadline': '2026-12-01', 'note': 'Synthetic concurrent term change',
        'updated_at': '2026-11-14T12:00:00+00:00'}}, ensure_ascii=False))


def test_current_native_operational_card_keeps_human_scope_and_immutable_data(retained, monkeypatch):
    _, value, seal = retained
    before = copy.deepcopy(value)
    native, seen = gpr.require_current, []
    def checked(binding, **kwargs):
        seen.append((journal._NAMESPACE.get()['project'], ownership._CONTEXT.get().project))
        return native(binding, **kwargs)
    monkeypatch.setattr(gpr, 'require_current', checked)
    with main.core._monitor_contract_card_current(value, seal):
        assert ownership._CONTEXT.get().project == PROJECT
    assert seen == [(PROJECT, PROJECT), (PROJECT, PROJECT)]
    assert value == before and ownership._CONTEXT.get() is None and journal._NAMESPACE.get() is None


@pytest.mark.parametrize('kind', ['terms', 'aliases'])
def test_change_during_last_native_book_check_is_refused_by_final_ownership(retained, monkeypatch, kind):
    pair, value, seal = retained
    native, calls = books.require_read_seal, []
    def racing(native_seal):
        native(native_seal)
        calls.append(native_seal)
        if len(calls) == 2:
            if kind == 'terms':
                change_terms(pair)
            else:
                (monitor._SNAPSHOT_DIR / monitor._ALIASES_FILE).write_text('{}\n')
    monkeypatch.setattr(books, 'require_read_seal', racing)
    with pytest.raises(jobs.JobProblem) as failure:
        with main.core._monitor_contract_card_current(value, seal):
            pass
    assert failure.value.code == 'source_changed' and len(calls) == 2
    assert ownership._CONTEXT.get() is None and journal._NAMESPACE.get() is None


@pytest.mark.parametrize('field', ['namespace', 'cut'])
def test_foreign_native_namespace_or_cut_is_rejected_before_book_read(retained, monkeypatch, field):
    _, value, seal = retained
    if field == 'namespace':
        value['contract_execution_book_seal']['context']['namespace'] = 'another-project'
    else:
        value['contract_execution_book_seal']['context']['execution_book_read']['roster']['cut'] = '2026-01-01'
    monkeypatch.setattr(books, 'require_read_seal', lambda _: pytest.fail('foreign native book read'))
    with pytest.raises(jobs.JobProblem):
        with main.core._monitor_contract_card_current(value, seal):
            pytest.fail('foreign native card body')


@pytest.mark.parametrize('bad', ['future_schema', 'missing_ownership', 'bad_generation', 'old_calculation',
                                'malformed_context', 'malformed_read', 'malformed_roster'])
def test_original_native_method_and_source_refusals_remain_strict(retained, bad):
    _, value, seal = retained
    if bad == 'future_schema':
        value['contract_execution_book_seal']['schema'] = 'future'
    elif bad == 'missing_ownership':
        value['contract_execution_book_seal']['context']['execution_book_read'].pop('ownership_inputs')
    elif bad == 'bad_generation':
        value['contract_execution_book_seal']['context']['generation'] = 'f' * 64
    elif bad == 'malformed_context':
        value['contract_execution_book_seal']['context'] = []
    elif bad == 'malformed_read':
        value['contract_execution_book_seal']['context']['execution_book_read'] = 'bad'
    elif bad == 'malformed_roster':
        value['contract_execution_book_seal']['context']['execution_book_read']['roster'] = 'bad'
    else:
        value['contract_calculation_revision'] = 'contract-gpr-source-material-components-v10'
    with pytest.raises(jobs.JobProblem):
        with main.core._monitor_contract_card_current(value, seal):
            pytest.fail('invalid native card body')
    assert ownership._CONTEXT.get() is None and journal._NAMESPACE.get() is None


def test_stale_non_document_role_metadata_is_refused_before_body(retained):
    pair, value, seal = retained
    change_terms(pair)
    with pytest.raises(jobs.JobProblem) as failure:
        with main.core._monitor_contract_card_current(value, seal):
            pytest.fail('stale operational body')
    assert failure.value.code == 'source_changed'


def test_operational_root_document_owner_must_match_private_native_resolution(retained):
    _, value, seal = retained
    value['documents_raw_id'] = 'f' * 64
    with pytest.raises(jobs.JobProblem):
        with main.core._monitor_contract_card_current(value, seal):
            pytest.fail('mismatched raw owner body')


from tests.test_contract_document_delivery_native import native, decoded, card, KEY as RAW_KEY, ROW
from tests.test_contract_documents_are_read_from_their_tables import estimate_pdf
import base64


@pytest.fixture
def raw_retained(native, monkeypatch):
    client, base, _ = native
    monkeypatch.setitem(ROW, 'contract_date', '2025-09-01')
    value = decoded(client, client.post('/monitor/contracts/card-v1/document-upload', json={**base,
        'filename': 'Synthetic estimate.pdf',
        'content_base64': base64.b64encode(estimate_pdf()).decode()}))
    assert value['ok'] and value['gpr_export']['available'] and value['comparison_export']['available']
    store = jobs.Store(monitor._SNAPSHOT_DIR / '.cumulative_jobs',
                       context_validator=ledgers.validate_snapshot_job_context)
    cached, seal = store.poll_document(value['ticket'],
        jobs.owner_binding(RAW_KEY, 'synthetic-owner', delivery.PROFILE))
    assert seal['view'] == 'raw'
    return client, base, value, cached, seal


def _raw_consumer(retained, kind):
    client, base, value, cached, seal = retained
    if kind == 'read':
        with main.core._monitor_contract_card_current(cached, seal):
            assert journal._NAMESPACE.get()['project'] == seal['project']
        return None
    meta = value['gpr_export' if kind == 'gpr' else 'comparison_export']
    body = {**base, 'ticket': value['ticket'], 'revision': meta['revision']}
    if kind == 'comparison':
        body['selected_tokens'] = meta['row_tokens']
    return client.post('/monitor/contracts/card-v1/' + kind + '.xlsx', json=body)


@pytest.mark.parametrize('kind', ['read', 'gpr', 'comparison'])
def test_raw_native_namespace_encloses_valid_current_card_and_both_exports(raw_retained, kind):
    response = _raw_consumer(raw_retained, kind)
    if response is not None:
        assert response.status_code == 200, response.text
    assert journal._NAMESPACE.get() is None and ownership._CONTEXT.get() is None


@pytest.mark.parametrize('kind', ['read', 'gpr', 'comparison'])
@pytest.mark.parametrize('stage', ['first', 'last'])
def test_raw_alias_race_in_first_or_last_full_book_check_never_releases_card_or_exports(
        raw_retained, monkeypatch, kind, stage):
    native_check, calls = books.require_read_seal, []
    last = 2 if kind == 'read' else 4
    target = 1 if stage == 'first' else last
    def race(book_seal):
        native_check(book_seal)
        calls.append(book_seal)
        if len(calls) == target:
            path = monitor._SNAPSHOT_DIR / monitor._ALIASES_FILE
            old = path.read_bytes() if path.exists() else None
            path.write_bytes(b'{}\n' if old != b'{}\n' else b'{}\n\n')
    monkeypatch.setattr(books, 'require_read_seal', race)
    if kind == 'read':
        with pytest.raises(jobs.JobProblem) as failure:
            _raw_consumer(raw_retained, kind)
        assert failure.value.code == 'source_changed'
    else:
        response = _raw_consumer(raw_retained, kind)
        assert response.status_code == 409, response.text
        assert not response.headers.get('content-type', '').startswith('application/vnd.openxmlformats')
    assert len(calls) == target
    assert journal._NAMESPACE.get() is None and ownership._CONTEXT.get() is None
