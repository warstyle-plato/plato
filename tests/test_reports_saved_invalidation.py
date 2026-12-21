"""Weekly publication does not wake idle legacy live-cache calculations."""
import threading

import pytest

from developaid_reports_inputs import Capture
from developaid_reports_saved import Cache, SavedProblem


def params(project):
    return {'project': project, 'namespace': '/generated/' + project,
            'date': '2026-12-19', 'period': 'week', 'producer': 'a' * 40}


@pytest.fixture
def cache(tmp_path):
    generations, calls, workers = {'A': 'a', 'B': 'b'}, [], []
    def build(value):
        calls.append(value['project'])
        return {'project': value['project']}
    store = Cache(tmp_path / 'cache',
                  capture=lambda value: Capture(generations[value['project']] * 64, 'c' * 64, 1, 1),
                  build=build)
    def kick():
        lease = store._claim_run_locked()
        if lease is not None:
            thread = threading.Thread(target=store._drain, args=(lease,))
            workers.append(thread)
            thread.start()
    store._kick_locked = kick
    yield store, generations, calls, workers
    for thread in workers:
        thread.join(5)
        assert not thread.is_alive()


def test_idle_invalidation_fences_old_ticket_without_a_build(cache):
    store, generations, calls, workers = cache
    value = params('A')
    ref = store.wait(value)['_saved_core']
    for worker in workers:
        worker.join(5)
    generations['A'] = 'd'
    before = len(workers)
    store.invalidate('A')
    assert len(workers) == before and calls == ['A']
    with pytest.raises(SavedProblem) as failure:
        store.read(ref, params=value)
    assert failure.value.code == 'source_changed'
    new = store.wait(value)['_saved_core']
    assert store.read(new, params=value) == {'project': 'A'}
    assert calls == ['A', 'A']


def test_invalidation_while_explicit_a_runs_does_not_schedule_idle_b(cache):
    store, generations, calls, workers = cache
    store.wait(params('B'))
    for worker in workers:
        worker.join(5)
    started, proceed = threading.Event(), threading.Event()
    original = store.build
    def blocked(value):
        if value['project'] == 'A':
            started.set()
            assert proceed.wait(5)
        return original(value)
    store.build = blocked
    store.admit(params('A'))
    assert started.wait(5)
    try:
        generations['B'] = 'd'
        store.invalidate('B')
    finally:
        proceed.set()
    for worker in list(workers):
        worker.join(5)
        assert not worker.is_alive()
    assert calls.count('B') == 1
    store.wait(params('B'))
    assert calls.count('B') == 2


def test_restart_orphan_is_stopped_before_an_unrelated_explicit_request(cache):
    store, generations, calls, workers = cache
    store.wait(params('B'))
    for worker in workers:
        worker.join(5)
    with store._locked():
        state = store._load()
        state['hot'][store._key(params('B'))]['state'] = 'building'
        store._save(state)
    generations['B'] = 'd'
    store.invalidate()
    store.wait(params('A'))
    for worker in workers:
        worker.join(5)
    assert calls.count('B') == 1
    with pytest.raises(SavedProblem) as failure:
        store.wait(params('B'), admitted=True)
    assert failure.value.code == 'source_changed'
