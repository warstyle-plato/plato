"""Read seals distinguish historical financial DTOs from ordinary receipts."""
import copy
import time

import pytest
from fastapi.testclient import TestClient

import main
import developaid_contract_control as control
import developaid_contract_execution_books as books
import developaid_management_report_jobs as jobs
import developaid_monitor_ledgers as ledgers
from test_contract_execution_books import mixed, prepare, PROJECT, CUT
from test_contract_execution_books_api import result
from test_monitor_cumulative_controls import KEY


def retained(mixed, value, *, revision=control.CALCULATION_REVISION):
    profile = 'monitor-cumulative-v1:contracts'
    store = jobs.Store(mixed['root'].parent/'.cumulative_jobs')
    owner = jobs.owner_binding(KEY, '', profile)
    store.start(owner, profile, {'old':True}, lambda:value, 'b'*32,
                context=ledgers.snapshot_job_context(PROJECT), result_revision=revision,
                result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES)
    for _ in range(1000):
        found = store.poll('b'*32, owner, profile)
        if not found['pending']:
            return store
        time.sleep(.005)
    raise AssertionError('Temporary retained fixture did not finish')


def test_plain_old_receipt_remains_readable_after_book_choice_without_upgrade(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    old = {'ok':True, 'document':{'saved':True}}
    store = retained(mixed, old)
    before = {suffix:store._path('b'*32,suffix).read_bytes() for suffix in ('json','result')}
    _, args = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **args)
    response = TestClient(main.core.app).post('/monitor/contracts/result', json={'key':KEY,'session':'','ticket':'b'*32})
    assert response.status_code == 200 and response.json()['document'] == old['document']
    assert 'contract_execution_book_seal' not in response.json()
    assert {suffix:store._path('b'*32,suffix).read_bytes() for suffix in before} == before


@pytest.mark.parametrize('choose', [False, True])
def test_same_calc_revision_unsealed_financial_dto_is_always_refused(mixed, monkeypatch, choose):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    old = {'ok':True, 'register':{'rows':[]}, 'contract_calculation_revision':control.CALCULATION_REVISION,
           'padding':'x'*(3*jobs.RESULT_PART_BYTES)}
    store = retained(mixed, old)
    before = {suffix:store._path('b'*32,suffix).read_bytes() for suffix in ('json','result')}
    if choose:
        _, args = prepare(mixed)
        books.confirm(PROJECT, mixed['id'], CUT, **args)
    api = TestClient(main.core.app)
    body = {'key':KEY,'session':'','ticket':'b'*32}
    assert api.post('/monitor/contracts/result', json=body).status_code == 409
    for offset in (0, jobs.RESULT_PART_BYTES, 2*jobs.RESULT_PART_BYTES):
        response = api.post('/monitor/contracts/result-part', json={**body, 'offset':offset})
        assert response.status_code == 409
        assert response.headers['x-monitor-job-error'] == 'calculation_changed'
    assert {suffix:store._path('b'*32,suffix).read_bytes() for suffix in before} == before


def test_business_result_cannot_be_blessed_by_fresh_pin_after_execution(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    _, arguments = prepare(mixed)
    core = main.core
    def changes_source_during_calculation(*args):
        books.confirm(PROJECT, mixed['id'], CUT, **arguments)
        return {'ok':True, 'register':{'rows':[]}}
    monkeypatch.setattr(core, '_monitor_cumulative_execute', changes_source_during_calculation)
    api = TestClient(main.core.app)
    response = api.post('/monitor/contracts/build', json={'key':KEY,'session':'','project':PROJECT,'cut':CUT})
    for _ in range(1000):
        if response.status_code != 202:
            break
        time.sleep(.005)
        response = api.post('/monitor/contracts/result', json={'key':KEY,'session':'','ticket':response.json()['ticket']})
    assert response.status_code == 409
    assert books.load(PROJECT)['revision'] == 1


def test_full_card_after_selection_has_admitted_pin_and_old_card_is_refused(mixed, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    api = TestClient(main.core.app)
    body = {'key':KEY,'session':'','project':PROJECT,'cut':CUT,'contract_id':mixed['id']}
    def card():
        response = api.post('/monitor/contracts/documents', json=body)
        for _ in range(1000):
            if response.status_code != 202:
                return response
            time.sleep(.005)
            response = api.post('/monitor/contracts/result', json={'key':KEY,'session':'','ticket':response.json()['ticket']})
        raise AssertionError('Native temporary card did not finish')
    previous = card()
    assert previous.status_code == 200 and previous.json()['ok'] is True
    before = copy.deepcopy(previous.json()['contract_execution_book_seal'])
    assert before['context']['execution_book_read']['journal_pin'] is None
    _, arguments = prepare(mixed)
    receipt = books.confirm(PROJECT, mixed['id'], CUT, **arguments)
    assert api.post('/monitor/contracts/result', json={'key':KEY,'session':'','ticket':previous.json()['ticket']}).status_code == 409
    fresh = card()
    assert fresh.status_code == 200 and fresh.json()['ok'] is True
    seal = fresh.json()['contract_execution_book_seal']
    assert seal['context']['execution_book_read']['journal_pin'] == receipt['journal_pin']
    assert before['context']['execution_book_read']['journal_pin'] is None
