"""Opening a published report is a read; rebuilding is an explicit action."""
import copy
import time

import pytest

from tests.test_reports_executive import ADMIN, USER, client, login
import developaid_reports_executive as executive
from developaid_reports_saved import SavedProblem

PROJECT = 'Учебный проект'
SELECTOR = {'project': PROJECT, 'period': 'week'}
SECTIONS = ('report', 'gpr', 'budget', 'sales', 'market')


def result(date='2026-12-14', label='previous'):
    return {'project': PROJECT, 'date': date, 'period': 'week',
            'built_at': date + 'T09:00:00+03:00',
            'sections': {name: {'state': 'ok', 'html': '<p>' + label + '</p>'} for name in SECTIONS},
            'finance_model': {'state': 'missing', 'html': '<p>No generated model.</p>',
                              'source': {}, 'download_available': False},
            'finance_pin': {'source_sha256': None, 'metadata_sha256': 'generated'},
            'commentary_findings': []}


@pytest.fixture
def prepared(client, monkeypatch):
    login(client)
    monkeypatch.setattr(executive, 'today', lambda: '2026-12-19')
    worker = client.app.state._reports_prepare_due.__self__
    namespace = worker.namespace_resolver(PROJECT)
    params = {**SELECTOR, 'date': '2026-12-14', 'namespace': namespace, 'producer': 'a' * 64}
    ref = worker.publications.publish(params, result())
    return client, worker, ref


def settled(client, response):
    assert response.status_code in {200, 202}, response.text
    value = response.json()
    deadline = time.monotonic() + 5
    while value['pending']:
        assert time.monotonic() < deadline
        response = client.post('/reports/api/result', json={'ticket': value['ticket']})
        assert response.status_code in {200, 202}, response.text
        value = response.json()
        if value['pending']:
            time.sleep(.005)
    return value


def test_opening_twice_and_after_source_change_or_restart_never_builds(prepared, monkeypatch):
    client, worker, ref = prepared
    calls = []
    def forbidden(*args, **kwargs):
        calls.append('unexpected calculation')
        raise AssertionError('opening must not inspect live financial sources')
    monkeypatch.setattr(executive.preparation, 'build', forbidden)
    monkeypatch.setattr(executive.saved_source.Sources, 'capture', forbidden)
    monkeypatch.setattr(executive.ledgers, 'snapshot_job_context', forbidden)
    first = settled(client, client.post('/reports/api/prepared', json=SELECTOR))
    second = settled(client, client.post('/reports/api/prepared', json=SELECTOR))
    assert first['ticket'] == second['ticket'] and first['ticket'].startswith('p_')
    assert first['date'] == '2026-12-14' and first['publication']['quality'] == 'complete'
    assert 'namespace' not in first and '_publication' not in first
    import main_registry
    monkeypatch.setattr(main_registry.core, 'COMMIT', 'b' * 40)
    import developaid_monitor as monitor
    (monitor._project_dir(PROJECT) / 'new-input.json').write_text('{"generated":true}')
    from tests.reports_app_fixture import installed_reports_client
    with installed_reports_client(client.app, main_registry.core, monkeypatch) as restarted:
        restarted.cookies.update(client.cookies)
        reopened = settled(restarted, restarted.post('/reports/api/prepared', json=SELECTOR))
        assert reopened['sections'] == first['sections']
        assert reopened['publication'] == first['publication']
    assert not calls


def test_no_publication_is_honest_and_does_not_create_one(client, monkeypatch):
    login(client)
    worker = client.app.state._reports_prepare_due.__self__
    monkeypatch.setattr(executive.preparation, 'build', lambda *args: pytest.fail('implicit build'))
    response = client.post('/reports/api/prepared', json=SELECTOR)
    assert response.status_code == 404
    assert response.json()['code'] == 'not_prepared'
    assert worker.publications.latest(PROJECT, 'week', worker.namespace_resolver(PROJECT)) is None


def test_only_refresh_builds_and_publishes_the_new_cut(prepared, monkeypatch):
    client, worker, ref = prepared
    calls = []
    def build(sources, builder, value):
        calls.append(copy.deepcopy(value))
        params = {**value, 'namespace': worker.namespace_resolver(PROJECT), 'producer': 'b' * 64}
        return {'params': params, 'value': result(value['date'], 'updated'),
                'quality': 'complete', 'failures': []}
    monkeypatch.setattr(executive.preparation, 'build', build)
    request = {**SELECTOR, 'date': '2026-12-19'}
    updated = settled(client, client.post('/reports/api/refresh', json=request))
    assert calls == [request] and updated['date'] == request['date']
    reopened = settled(client, client.post('/reports/api/prepared', json=SELECTOR))
    assert calls == [request] and reopened['sections'] == updated['sections']
    assert worker.publications.read(ref, worker.namespace_resolver(PROJECT)) == result()


def test_failed_explicit_refresh_keeps_the_previous_publication(prepared, monkeypatch):
    client, worker, ref = prepared
    calls = []
    def failed(*args):
        calls.append('build')
        raise SavedProblem('source_changed')
    monkeypatch.setattr(executive.preparation, 'build', failed)
    response = client.post('/reports/api/refresh', json={**SELECTOR, 'date': '2026-12-19'})
    # A fast worker may persist its failure before the admission returns.
    assert response.status_code in {200, 202, 409, 500, 503}
    deadline = time.monotonic() + 5
    while response.status_code in {200, 202} and response.json()['pending']:
        assert time.monotonic() < deadline
        response = client.post('/reports/api/result', json={'ticket': response.json()['ticket']})
        time.sleep(.005)
    assert response.status_code in {409, 500, 503} and calls == ['build']
    assert worker.publications.latest(PROJECT, 'week', worker.namespace_resolver(PROJECT)) == ref
    old = settled(client, client.post('/reports/api/prepared', json=SELECTOR))
    assert old['sections'] == result()['sections']


def test_live_access_and_origin_remain_required(prepared):
    client, _, _ = prepared
    opened = settled(client, client.post('/reports/api/prepared', json=SELECTOR))
    assert client.post('/reports/api/prepared', json=SELECTOR,
                       headers={'origin': 'https://other.invalid'}).status_code == 403
    assert client.post('/reports/api/refresh', json={**SELECTOR, 'date': '2026-12-19'},
                       headers={'origin': 'https://other.invalid'}).status_code == 403
    assert client.post('/access/admin/reports', json={'key': ADMIN, 'chat': USER, 'allowed': False}).status_code == 200
    assert client.post('/reports/api/prepared', json=SELECTOR).status_code == 401
    assert client.post('/reports/api/result', json={'ticket': opened['ticket']}).status_code == 401


@pytest.mark.parametrize('bad', [{'namespace': '/generated'}, {'profile': 'other'},
                                 {'artifact': 'a' * 64}, {'date': '2026-12-19'}])
def test_read_only_request_cannot_choose_private_scope(prepared, bad):
    client, _, _ = prepared
    assert client.post('/reports/api/prepared', json={**SELECTOR, **bad}).status_code == 422


def test_live_source_conflict_never_falls_back_to_publication():
    calls = []
    class Live:
        def poll(self, *args):
            raise executive.jobs.JobProblem(409, 'changed', code='source_changed')
    class Published:
        def poll(self, *args):
            calls.append(args)
            return {'pending': False}
    store = executive.SnapshotStores(Live(), Published())
    with pytest.raises(executive.jobs.JobProblem) as failure:
        store.poll('a' * 32, 'owner', executive.PROFILE)
    assert failure.value.code == 'source_changed' and not calls


@pytest.mark.parametrize('ticket', ['a' * 32, 'p_' + 'a' * 32])
def test_commentary_context_accepts_only_known_ticket_forms_and_keeps_finance_gates(monkeypatch, ticket):
    import developaid_reports_commentary as commentary
    native, finance = {'namespace': 'generated'}, {'generated': 'finance-pin'}
    context = {'project': PROJECT, 'native': native, 'finance': finance, 'snapshot_ticket': ticket}
    checked = []
    monkeypatch.setattr(commentary.monitor, '_resolved_slug', lambda project: 'generated')
    monkeypatch.setattr(commentary.ledgers, 'validate_snapshot_job_context', lambda value: checked.append(value))
    monkeypatch.setattr(commentary.finance, 'source_pin', lambda project: finance)
    commentary.validate_context(context)
    assert checked == [native]
    monkeypatch.setattr(commentary.finance, 'source_pin', lambda project: {'generated': 'changed-pin'})
    with pytest.raises(executive.jobs.JobProblem) as failure:
        commentary.validate_context(context)
    assert failure.value.code == 'source_changed'


@pytest.mark.parametrize('ticket', ['p_' + 'a' * 31, 'p_' + 'A' * 32, '../' + 'a' * 32,
                                   'other_' + 'a' * 32, '', None])
def test_unknown_published_ticket_shapes_remain_closed(monkeypatch, ticket):
    import developaid_reports_commentary as commentary
    monkeypatch.setattr(commentary.ledgers, 'validate_snapshot_job_context',
                        lambda value: pytest.fail('invalid selector reached native context'))
    with pytest.raises(executive.jobs.JobProblem):
        commentary.validate_context({'project': PROJECT, 'native': {'namespace': 'generated'},
                                     'finance': {}, 'snapshot_ticket': ticket})
