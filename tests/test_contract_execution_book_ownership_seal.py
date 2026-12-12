"""Financial admission includes the native ownership inputs, not only KS books."""
import copy
import threading
import time

import pytest
from fastapi.testclient import TestClient

import main
import developaid_contract_execution_books as books
import developaid_contract_identity as identity
import developaid_contract_identity_store as journal
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from test_contract_logical_ownership import pair, PROJECT
from test_contract_source_correction import confirm as source_confirm

CUT = '2026-12-02'
AUTH = {'key': 'synthetic-book-ownership-owner', 'session': 'synthetic-book-owner'}


@pytest.fixture
def selected(pair, monkeypatch):
    monkeypatch.setattr(books, '_today', lambda: CUT)
    monkeypatch.setattr(journal, '_now', lambda: CUT+'T12:00:00+00:00')
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', AUTH['key'])
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '')
    decision = source_confirm(pair)
    checked = books.inventory(PROJECT, pair['new'], CUT)
    chosen = checked['candidates'][0]
    preview = books.preview(PROJECT, pair['new'], CUT, book_token=chosen['token'])
    books.confirm(PROJECT, pair['new'], CUT, book_token=chosen['token'],
        expected_revision=preview['revision'], expected_head=preview['head'],
        inventory_sha256=preview['inventory_sha256'], preview_sha256=preview['preview_sha256'],
        note='Reviewed one native execution book.', actor='b'*64)
    view = contracts.build(PROJECT, CUT, include_history=False)
    assert len(view['rows']) == 1 and view['rows'][0]['completed'] == 400
    return {**pair, 'decision': decision}


def finished(client, response, route='/monitor/contracts/result'):
    assert response.status_code in {200, 202}
    ticket = response.json()['ticket']
    for _ in range(1200):
        if response.status_code != 202:
            return response
        time.sleep(.005)
        response = client.post(route, json={**AUTH, 'ticket': ticket})
    raise AssertionError('Temporary native job did not finish')


def revoke(selected):
    return identity.revoke(PROJECT, expected_revision=selected['decision']['revision'],
        decision_id=selected['decision']['event_id'], note='Reviewed revocation by another owner.', actor='c'*64)


def test_native_family_revoked_after_execution_cannot_bless_old_financial_result(selected, monkeypatch):
    book_pin = books.journal_pin(PROJECT)
    native = main.core._monitor_cumulative_execute
    changed = []
    workers = []
    def execute(operation, payload, archive=b''):
        workers.append(threading.current_thread())
        value = native(operation, payload, archive)
        if operation == 'view':
            assert value['register']['rows'][0]['completed'] == 400
            revoke(selected)
            changed.append(True)
        return value
    monkeypatch.setattr(main.core, '_monitor_cumulative_execute', execute)
    client = TestClient(main.core.app)
    response = finished(client, client.post('/monitor/contracts/build',
        json={**AUTH, 'project': PROJECT, 'cut': CUT}))
    # Polling can see the native revocation before its worker returns and
    # records `changed`. Finish that worker before checking or undoing mocks.
    assert len(workers) == 1, (response.status_code, response.text)
    workers[0].join(10)
    assert not workers[0].is_alive(), 'Temporary native worker did not finish'
    assert changed and books.journal_pin(PROJECT) == book_pin
    current = contracts.build(PROJECT, CUT, include_history=False)
    row = next(r for r in current['rows'] if r['id'] == selected['old'])
    assert row['execution_book_choice']['state'] == 'stale' and row['completed'] is None
    assert response.status_code == 409
    assert response.headers['x-monitor-job-error'] == 'source_changed'


def test_saved_financial_and_readonly_inventory_refuse_later_family_revocation(selected):
    import developaid_management_report_jobs as jobs
    client = TestClient(main.core.app)
    view = finished(client, client.post('/monitor/contracts/build',
        json={**AUTH, 'project': PROJECT, 'cut': CUT, 'chunked': True}))
    assert view.status_code == 200
    ticket = view.json()['ticket']
    inventory = finished(client, client.post('/monitor/contracts/identity/execution-books',
        json={**AUTH, 'project': PROJECT, 'cut': CUT, 'contract_id': selected['new']}),
        '/monitor/contracts/identity/result')
    assert inventory.status_code == 200
    book_pin = books.journal_pin(PROJECT)
    revoke(selected)
    assert books.journal_pin(PROJECT) == book_pin
    for path, body in [
        ('/monitor/contracts/result', {'ticket': ticket}),
        ('/monitor/contracts/result-part', {'ticket': ticket, 'offset': 0}),
        ('/monitor/contracts/result-part', {'ticket': ticket, 'offset': jobs.RESULT_PART_BYTES}),
        ('/monitor/contracts/identity/result', {'ticket': inventory.json()['ticket']}),
    ]:
        assert client.post(path, json={**AUTH, **body}).status_code == 409


def test_same_family_source_reconfirmation_keeps_book_but_invalidates_financial_seal(selected):
    import developaid_contract_correction as correction
    from test_contract_source_correction import selection
    admitted = ledgers.snapshot_job_context(PROJECT, execution_cut=CUT, force_execution_roster=True)
    seal = books.read_seal(admitted)
    before_book = copy.deepcopy(books.inventory(PROJECT, selected['new'], CUT)['current'])
    checked, values = selection(selected)
    values['supersedes_decision_id'] = selected['decision']['event_id']
    preview = correction.preview(PROJECT, checked['raw_ids'], '2026-11-14', **values)
    client = TestClient(main.core.app)
    response = finished(client, client.post('/monitor/contracts/identity/correct-sources', json={
        **AUTH, 'project': PROJECT, 'cut': '2026-11-14', 'raw_ids': checked['raw_ids'],
        'expected_revision': checked['revision'], 'expected_decision_head': checked['decision_head'],
        'inventory_sha256': checked['inventory_sha256'], 'preview_sha256': preview['preview_sha256'],
        'source_tokens': [m['source_token'] for m in checked['source_versions']],
        'note': 'Reconfirmed the same explicit family and execution role.', **values}),
        '/monitor/contracts/identity/result')
    assert response.status_code == 200 and response.json()['ok'] is True
    acknowledgement = client.post('/monitor/contracts/identity/result',
        json={**AUTH, 'ticket': response.json()['ticket']})
    assert acknowledgement.status_code == 200 and acknowledgement.json()['ok'] is True
    assert books.inventory(PROJECT, selected['new'], CUT)['current'] == before_book
    import developaid_management_report_jobs as jobs
    with pytest.raises(jobs.JobProblem):
        books.require_read_seal(seal)


def test_manual_header_input_change_invalidates_admitted_read_context(selected):
    import json
    import developaid_management_report_jobs as jobs
    admitted = ledgers.snapshot_job_context(PROJECT, execution_cut=CUT, force_execution_roster=True)
    # Even an empty native header-confirmation document is a changed input.
    # Native header-date write/receipt coverage lives in its dedicated API tests.
    (selected['root']/'cumulative_header_dates.json').write_text(
        json.dumps({'schema': 1, 'confirmations': {}}))
    with pytest.raises(jobs.JobProblem):
        ledgers.validate_snapshot_job_context(admitted)


def test_prior_sealed_epoch_cannot_supply_a_middle_result_part(selected):
    import developaid_contract_control as control
    import developaid_management_report_jobs as jobs
    # This models a genuinely retained v1 producer; it must not be upgraded
    # merely because its calculation method matches the current mathematics.
    context = ledgers.snapshot_job_context(PROJECT)
    value = {'ok': True, 'register': {'rows': []}, 'padding': 'x'*(3*jobs.RESULT_PART_BYTES),
        'contract_calculation_revision': control.CALCULATION_REVISION,
        'contract_execution_book_seal': {'schema': 'contract-execution-book-read-v1',
            'context': {**context, 'execution_book_read': {'journal_pin': books.journal_pin(PROJECT),
                'roster': ledgers.execution_roster_pin(PROJECT, CUT)}}}}
    profile, ticket = 'monitor-cumulative-v1:contracts', 'e'*32
    store = jobs.Store(selected['root'].parent/'.cumulative_jobs')
    owner = jobs.owner_binding(AUTH['key'], AUTH['session'], profile)
    store.start(owner, profile, {'old': True}, lambda: value, ticket, context=context,
        result_revision=control.CALCULATION_REVISION+'-book-seal-v1',
        result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES)
    for _ in range(1000):
        if not store.poll(ticket, owner, profile)['pending']:
            break
        time.sleep(.005)
    else:
        raise AssertionError('Temporary retained v1 job did not finish')
    client = TestClient(main.core.app)
    assert client.post('/monitor/contracts/result', json={**AUTH, 'ticket': ticket}).status_code == 409
    for offset in (0, jobs.RESULT_PART_BYTES, 2*jobs.RESULT_PART_BYTES):
        response = client.post('/monitor/contracts/result-part', json={**AUTH, 'ticket': ticket, 'offset': offset})
        assert response.status_code == 409 and response.headers['x-monitor-job-error'] == 'calculation_changed'


@pytest.mark.parametrize('which', ['comparison', 'gpr'])
@pytest.mark.parametrize('change', [False, True])
def test_native_excel_rechecks_ownership_after_workbook_generation(card, monkeypatch, which, change):
    import json
    import developaid_contract_comparison_export as comparison_export
    import developaid_contract_files as files
    import developaid_contract_documents as documents
    import developaid_contract_estimate_discovery as discovery
    import developaid_contract_gpr_export as gpr_export
    from tests.contract_rds_fixtures import native_card
    from test_contract_relative_gpr_calendar import PROJECT as P, CUT as C, ROW, KEY
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    monkeypatch.setattr(contracts, 'build', lambda *a, **k: {'rows': [copy.deepcopy(ROW)], 'cut': C})
    record_path = card[0]/(card[1]+'.json')
    record = files._stored(record_path)
    record['estimates'] = native_card()['documents'][0]['estimates']
    # This ownership-race probe injects a current synthetic RDS DTO into the
    # accepted GPR fixture. Its PDF contains the GPR, not that synthetic RDS.
    for estimate in record['estimates']:
        estimate['reader_version'] = documents.ESTIMATE_READER_VERSION
    # Rebind the completed synthetic parser observation after this fixture
    # injects its own active DTO. Financial coverage remains explicitly false.
    record['estimate_layout'] = discovery.bound_layout(record, record['estimate_layout'])
    files._json(record_path, record)
    client = TestClient(main.core.app)
    body = {'key': KEY, 'session': AUTH['session'], 'project': P, 'cut': C, 'contract_id': ROW['id']}
    # Use the actual native card builder/accepted schedule and export writer.
    response = client.post('/monitor/contracts/documents', json=body)
    for _ in range(1000):
        if response.status_code != 202:
            break
        time.sleep(.005)
        response = client.post('/monitor/contracts/result', json={
            'key': KEY, 'session': AUTH['session'], 'ticket': response.json()['ticket']})
    assert response.status_code == 200 and response.json()['ok'] is True
    opened = response.json()
    module = comparison_export if which == 'comparison' else gpr_export
    native, calls = module.workbook, []
    def workbook(*args, **kwargs):
        raw = native(*args, **kwargs)
        assert raw.startswith(b'PK')
        calls.append(True)
        if change:
            (journal.project_root(P)/'cumulative_header_dates.json').write_text(
                json.dumps({'schema': 1, 'confirmations': {}}))
        return raw
    monkeypatch.setattr(module, 'workbook', workbook)
    meta = opened['comparison_export' if which == 'comparison' else 'gpr_export']
    request = {**body, 'ticket': opened['ticket'], 'revision': meta['revision']}
    if which == 'comparison':
        request['selected_tokens'] = meta['row_tokens']
    downloaded = client.post('/monitor/contracts/'+which+'.xlsx', json=request)
    assert calls and downloaded.status_code == (409 if change else 200), downloaded.text[:300]


# The native accepted-document fixture has no dependency on the synthetic
# source-pair fixture above; it writes only its own temporary project.
from test_contract_relative_gpr_calendar import card
