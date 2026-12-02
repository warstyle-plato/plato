"""Private native jobs, closed mutation context and exact receipt seals."""
import copy
import json
import os
import stat
import time

import pytest
from fastapi.testclient import TestClient

import main
import developaid_contract_execution_books as books
import developaid_management_report_jobs as jobs
import developaid_monitor_ledgers as ledgers
from test_contract_execution_books import mixed, prepare, PROJECT, CUT
from test_ks6_construction_lifetime import workbook as lifetime_book
from test_monitor_cumulative_ledgers import archive
from test_monitor_cumulative_controls import KEY

PREFIX = '/monitor/contracts/identity/'


def result(client, path, body):
    response = client.post(PREFIX+path, json={'key': KEY, 'session': '', **body})
    for _ in range(1000):
        if response.status_code != 202:
            return response
        value = response.json()
        time.sleep(.005)
        response = client.post(PREFIX+'result', json={'key': KEY, 'session': '', 'ticket': value['ticket']})
    raise AssertionError('Temporary native execution-choice job did not finish')


def test_native_preview_confirm_receipt_and_fresh_inventory(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    api = TestClient(main.core.app)
    body = dict(project=PROJECT, cut=CUT, contract_id=mixed['id'])
    inv = result(api, 'execution-books', body).json()['execution_books']
    token = next(x['token'] for x in inv['candidates'] if x['period_scope'] == 'construction_lifetime')
    preview_response = result(api, 'execution-book-preview', {**body, 'book_token': token})
    preview_ticket = preview_response.json()['ticket']
    preview = preview_response.json()['execution_books']
    confirmation = {**body, 'book_token': token, 'expected_revision': preview['revision'],
        'expected_head': preview['head'], 'inventory_sha256': preview['inventory_sha256'],
        'preview_sha256': preview['preview_sha256'], 'note': 'The exact native source was checked.'}
    saved_response = result(api, 'execution-book-confirm', confirmation)
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()
    assert saved['ok'] is True and saved['pending'] is False
    receipt = saved['execution_books']
    assert receipt['financial_acceptance'] is False and receipt['book_token'] == token
    assert receipt['revision'] == 1 and 'physical_items' not in receipt
    meta = json.loads((mixed['root'].parent/'.cumulative_jobs'/(saved['ticket']+'.json')).read_text())
    mutation = meta['context']['execution_book_mutation']
    assert mutation['before'] is None and mutation['after'] == receipt['journal_pin']
    fresh = result(api, 'execution-books', body).json()['execution_books']
    assert fresh['current']['decision_id'] == receipt['event_id']
    assert fresh['current']['book']['token'] == token
    assert fresh['head'] == receipt['event_id']
    old_preview = api.post(PREFIX+'result', json={'key': KEY, 'session': '', 'ticket': preview_ticket})
    assert old_preview.status_code == 409  # Read-only tickets cannot bypass the new digest.
    replay = result(api, 'execution-book-confirm', confirmation).json()
    assert replay['ok'] is False and books.load(PROJECT)['revision'] == 1


@pytest.mark.parametrize('route,extra', [
    ('execution-books', {'execution_book_mutation': True}),
    ('execution-book-preview', {'book_token': None, 'amount': 0}),
    ('execution-book-confirm', {'book_token': None, 'actor': 'a'*64}),
    ('execution-book-confirm', {'book_token': None, 'applies_from': CUT}),
    ('execution-books', {'skip_source_context': True}),
])
def test_client_cannot_inject_mode_actor_amount_or_apply_date(mixed, monkeypatch, route, extra):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    api = TestClient(main.core.app)
    response = api.post(PREFIX+route, json={'key': KEY, 'session': '', 'project': PROJECT,
        'cut': CUT, 'contract_id': mixed['id'], **extra})
    assert response.status_code == 422
    assert books.load(PROJECT)['revision'] == 0


def test_no_auth_cannot_start_execution_review(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    response = TestClient(main.core.app).post(PREFIX+'execution-books', json={
        'project': PROJECT, 'cut': CUT, 'contract_id': mixed['id'], 'key': 'wrong'})
    assert response.status_code == 403
    assert books.load(PROJECT)['revision'] == 0


def test_pending_mutation_is_not_financial_claim_but_sealed_receipt_is_strict(mixed):
    read_context = ledgers.snapshot_job_context(PROJECT, execution_cut=CUT, force_execution_roster=True)
    pending = ledgers.snapshot_job_context(PROJECT, execution_book_mutation=True)
    _, arguments = prepare(mixed)
    receipt = books.confirm(PROJECT, mixed['id'], CUT, **arguments)
    ledgers.validate_snapshot_job_context(pending)  # Pending polling must not race its own write.
    with pytest.raises(jobs.JobProblem):
        ledgers.validate_snapshot_job_context(read_context)
    sealed = copy.deepcopy(pending)
    sealed['execution_book_mutation']['after'] = receipt['journal_pin']
    ledgers.validate_snapshot_job_context(sealed)
    changed = copy.deepcopy(sealed)
    changed['execution_book_mutation']['after']['sha256'] = 'f'*64
    with pytest.raises(jobs.JobProblem):
        ledgers.validate_snapshot_job_context(changed)
    changed = copy.deepcopy(sealed)
    changed['generation'] = 'f'*64
    with pytest.raises(jobs.JobProblem):
        ledgers.validate_snapshot_job_context(changed)


def test_new_material_import_invalidates_retained_readonly_rosters_and_financial_view(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    api = TestClient(main.core.app)
    _, arguments = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **arguments)
    cut = '2026-02-02'
    body = dict(project=PROJECT, cut=cut, contract_id=mixed['id'])
    inventory = result(api, 'execution-books', body).json()
    token = next(x['token'] for x in inventory['execution_books']['candidates'] if x['period_scope']=='construction_lifetime')
    preview = result(api, 'execution-book-preview', {**body, 'book_token': token}).json()
    build = api.post('/monitor/contracts/build', json={'key': KEY, 'session':'', 'project':PROJECT, 'cut':cut})
    for _ in range(1000):
        if build.status_code != 202:
            break
        time.sleep(.005)
        build = api.post('/monitor/contracts/result', json={'key':KEY,'session':'','ticket':build.json()['ticket']})
    assert build.status_code == 200 and build.json()['ok'] is True
    view_ticket = build.json()['ticket']
    original_pin = books.journal_pin(PROJECT)
    ledgers.store_archive(PROJECT, archive([('material-change.xlsx', lifetime_book(changes={'B8':'8.8'}))]), cut)
    assert books.journal_pin(PROJECT) == original_pin
    for ticket in (inventory['ticket'], preview['ticket']):
        stale = api.post(PREFIX+'result', json={'key':KEY,'session':'','ticket':ticket})
        assert stale.status_code == 409
    stale_view = api.post('/monitor/contracts/result', json={'key':KEY,'session':'','ticket':view_ticket})
    assert stale_view.status_code == 409


def test_postcommit_uncertain_error_keeps_exact_receipt_pin_and_never_looks_successful(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    api = TestClient(main.core.app)
    p, arguments = prepare(mixed)
    original = os.fsync
    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError('synthetic directory durability failure')
        return original(fd)
    monkeypatch.setattr(os, 'fsync', fail_directory)
    response = result(api, 'execution-book-confirm', {k:v for k,v in dict(
        project=PROJECT, cut=CUT, contract_id=mixed['id'], **arguments).items() if k != 'actor'})
    value = response.json()
    assert response.status_code == 200 and value['ok'] is False
    assert value['status'] == 503 and 'мог сохраниться' in value['detail']
    assert '_execution_book_after_pin' not in value
    assert books.load(PROJECT)['revision'] == 1
    meta = json.loads((mixed['root'].parent/'.cumulative_jobs'/(value['ticket']+'.json')).read_text())
    assert meta['context']['execution_book_mutation']['after'] == books.journal_pin(PROJECT)
