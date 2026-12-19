"""Published reads retain native ownership without invoking a live calculation."""
from __future__ import annotations

import contextlib
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import threading
import time

import pytest

import developaid_management_report_jobs as jobs
import developaid_reports_published_transport as transport

VIEWER = 'opaque-current-viewer-owner'
OTHER = 'another-current-viewer-owner'
PROJECT = 'Synthetic project'
NAMESPACE = 'private-namespace-path'
PROFILE = transport.EXECUTIVE_PROFILE


class Publications:
    def __init__(self, locked):
        self.locked = locked
        self.items = {}
        self.latest_ref = None
        self.pins = []
        self.reads = 0
        self.builds = 0
        self.before_read = None
        self.build_wait = None
        self.build_entered = threading.Event()
        self.build_done = threading.Event()

    def publish(self, date='2026-12-13', marker='first', quality='complete'):
        value = {'project': PROJECT, 'date': date, 'period': 'week', 'built_at': 'original-report-date',
                 'sections': {key: {'state': 'missing', 'html': '<p>Source qualification</p>'}
                              for key in ('report', 'gpr', 'budget', 'sales', 'market')},
                 'finance_model': {'state': 'missing'}, 'marker': marker}
        raw = json.dumps(value, sort_keys=True).encode()
        sha = hashlib.sha256(raw).hexdigest()
        ref = {'schema': 'published-v1', 'artifact': sha, 'sha256': sha, 'project': PROJECT,
               'date': date, 'period': 'week', 'namespace': NAMESPACE, 'producer': 'private-producer',
               'built_at': 1800000000., 'quality': quality, 'failures': ['private-error-label'] if quality == 'partial' else []}
        self.items[sha] = raw
        self.latest_ref = ref
        return copy.deepcopy(ref)

    def latest(self, project, period, namespace):
        assert not self.locked(), 'publication lookup under native metadata lock'
        if (self.latest_ref and project == PROJECT and period == 'week'
                and namespace == self.latest_ref['namespace']):
            return copy.deepcopy(self.latest_ref)
        return None

    def read(self, ref, namespace, pin_seconds=0):
        assert not self.locked(), 'publication body/hash under native metadata lock'
        assert namespace == ref['namespace']
        self.reads += 1
        if self.before_read:
            self.before_read()
        raw = self.items[ref['artifact']]
        if hashlib.sha256(raw).hexdigest() != ref['sha256']:
            raise ValueError('private corrupt source detail')
        if pin_seconds:
            self.pins.append(pin_seconds)
        return json.loads(raw)

    def prepare(self, value, namespace, callback):
        assert not self.locked(), 'builder under native metadata lock'
        self.build_entered.set()
        try:
            if self.build_wait:
                assert self.build_wait.wait(3)
            self.builds += 1
            callback(value)
            return self.publish(value['date'], marker='refreshed')
        finally:
            self.build_done.set()


@pytest.fixture
def runtime(tmp_path):
    local = threading.local()

    class Native(jobs.Store):
        @contextlib.contextmanager
        def _locked(self):
            with super()._locked():
                local.depth = getattr(local, 'depth', 0) + 1
                try:
                    yield
                finally:
                    local.depth -= 1

    native = Native(tmp_path / 'jobs')
    locked = lambda: bool(getattr(local, 'depth', 0))
    publications = Publications(locked)
    namespace = [NAMESPACE]
    calls = []

    def resolve(project):
        assert not locked(), 'namespace resolution under native metadata lock'
        assert project == PROJECT
        return namespace[0]

    def build(value):
        assert not locked()
        calls.append(copy.deepcopy(value))

    store = transport.Store(native, publications, resolve, build)
    yield SimpleNamespace(native=native, publications=publications, namespace=namespace,
                          calls=calls, store=store, tmp=tmp_path)
    if publications.build_wait:
        publications.build_wait.set()
        assert publications.build_done.wait(3)
    # Every test-owned reference worker must finish before the next test can
    # change native logging/time/file behaviour.
    deadline = time.monotonic() + 3
    while any(native._busy(meta['ticket']) for meta in native._entries()):
        assert time.monotonic() < deadline
        threading.Event().wait(.005)


def ready(runtime, result, owner=VIEWER):
    deadline = time.monotonic() + 3
    while result['pending']:
        assert time.monotonic() < deadline
        threading.Event().wait(.005)
        result = runtime.store.poll(result['ticket'], owner, PROFILE)
    return result


def test_missing_publication_never_builds(runtime):
    with pytest.raises(transport.NotPrepared) as error:
        runtime.store.open(VIEWER, PROJECT, 'week')
    assert error.value.status == 404 and error.value.code == 'not_prepared'
    assert runtime.publications.builds == 0 and runtime.calls == []
    assert runtime.publications.reads == 0


def test_open_is_dated_and_only_stores_one_small_owner_reference(runtime):
    ref = runtime.publications.publish(quality='partial')
    first = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    for _ in range(70):
        again = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
        assert again['ticket'] == first['ticket']
    assert runtime.calls == [] and runtime.publications.builds == 0
    assert first['built_at'] == 'original-report-date'
    assert first['date'] == ref['date']
    assert first['publication'] == {'date': ref['date'], 'built_at': ref['built_at'],
                                    'quality': 'partial', 'failures': ['incomplete_sources']}
    assert first['sections']['gpr']['html'] == '<p>Source qualification</p>'
    assert not any(word in json.dumps(first) for word in ('private-namespace', 'private-producer', 'private-error-label', ref['artifact']))
    assert len(runtime.native._entries()) == 1
    result_files = list(runtime.native.root.glob('*.result'))
    assert len(result_files) == 1 and result_files[0].stat().st_size < transport.REFERENCE_BYTES
    assert set(json.loads(result_files[0].read_text())) == {'_publication'}
    assert all(seconds >= jobs.TTL_SECONDS for seconds in runtime.publications.pins)


def test_separate_instances_and_concurrent_readers_reuse_the_same_ready_ticket(runtime):
    runtime.publications.publish()
    other_store = transport.Store(jobs.Store(runtime.native.root), runtime.publications,
                                  lambda project: NAMESPACE, runtime.calls.append)
    tickets, errors = [], []

    def open_one(store):
        try:
            tickets.append(store.open(VIEWER, PROJECT, 'week')['ticket'])
        except Exception as exc:
            errors.append(exc)

    workers = [threading.Thread(target=open_one, args=(runtime.store if i % 2 else other_store,)) for i in range(12)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(3)
        assert not worker.is_alive()
    assert not errors
    assert len(set(tickets)) == 1 and len(runtime.native._entries()) == 1
    assert runtime.calls == []


@pytest.mark.parametrize('bad', ['wrong_owner', 'wrong_profile', 'malformed_ticket', 'expired'])
def test_native_owner_profile_ticket_and_expiry_remain_closed(runtime, monkeypatch, bad):
    runtime.publications.publish()
    result = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    before = runtime.publications.reads
    owner, profile, ticket = VIEWER, PROFILE, result['ticket']
    if bad == 'wrong_owner': owner = OTHER
    elif bad == 'wrong_profile': profile = transport.PROFILE
    elif bad == 'malformed_ticket': ticket = '../' + ticket
    else: monkeypatch.setattr(jobs, 'time', SimpleNamespace(time=lambda: time.time() + jobs.TTL_SECONDS + 1))
    with pytest.raises(jobs.JobProblem) as error:
        runtime.store.poll(ticket, owner, profile)
    assert error.value.status == 404
    assert runtime.publications.reads == before


def test_namespace_change_before_or_during_decode_never_returns_old_project(runtime):
    runtime.publications.publish()
    result = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    runtime.namespace[0] = 'retargeted-project'
    with pytest.raises(jobs.JobProblem) as error:
        runtime.store.poll(result['ticket'], VIEWER, PROFILE)
    assert error.value.status == 409
    runtime.namespace[0] = NAMESPACE
    runtime.publications.before_read = lambda: runtime.namespace.__setitem__(0, 'retargeted-during-read')
    with pytest.raises(jobs.JobProblem) as error:
        runtime.store.poll(result['ticket'], VIEWER, PROFILE)
    assert error.value.status == 409


def test_corrupt_artifact_or_retargeted_native_reference_is_not_a_ready_result(runtime):
    ref = runtime.publications.publish()
    result = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    runtime.publications.items[ref['artifact']] = b'{}'
    with pytest.raises(jobs.JobProblem) as error:
        runtime.store.poll(result['ticket'], VIEWER, PROFILE)
    assert error.value.status == 503
    ref = runtime.publications.publish()
    native_ticket = result['ticket'][len(transport.PREFIX):]
    path = runtime.native._path(native_ticket, 'result')
    value = json.loads(path.read_text());value['_publication']['date'] = '2026-12-01'
    path.write_text(json.dumps(value))
    with pytest.raises(jobs.JobProblem) as error:
        runtime.store.poll(result['ticket'], VIEWER, PROFILE)
    assert error.value.status == 409


def test_old_ticket_stays_bound_when_a_new_publication_appears(runtime):
    first_ref = runtime.publications.publish()
    old = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    runtime.publications.publish('2026-12-19', marker='second')
    new = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    assert old['ticket'] != new['ticket']
    assert runtime.store.poll(old['ticket'], VIEWER, PROFILE)['marker'] == 'first'
    assert new['marker'] == 'second'
    assert runtime.store.reference(old['ticket'], VIEWER, PROFILE)['reference'] == first_ref
    assert runtime.calls == []


def test_refresh_is_explicit_coalesces_pending_and_does_not_block_saved_reads(runtime):
    runtime.publications.publish()
    runtime.publications.build_wait = threading.Event()
    value = {'project': PROJECT, 'date': '2026-12-19', 'period': 'week'}
    pending = runtime.store.refresh(VIEWER, value)
    assert pending['pending'] and runtime.publications.build_entered.wait(1)
    same = runtime.store.refresh(VIEWER, value)
    assert same['ticket'] == pending['ticket']
    with pytest.raises(transport.RefreshBusy) as error:
        runtime.store.refresh(OTHER, value)
    assert error.value.status == 429 and error.value.code == 'refresh_busy'
    opened = ready(runtime, runtime.store.open(OTHER, PROJECT, 'week'), owner=OTHER)
    assert opened['marker'] == 'first'
    runtime.publications.build_wait.set()
    updated = ready(runtime, pending)
    assert updated['date'] == value['date'] and updated['marker'] == 'refreshed'
    assert runtime.calls == [value] and runtime.publications.builds == 1


def test_refresh_failure_does_not_destroy_last_good_publication(runtime):
    runtime.publications.publish()
    def broken(value): raise ValueError('private financial source detail')
    runtime.store.build_callback = broken
    with pytest.raises(jobs.JobProblem):
        result = runtime.store.refresh(VIEWER, {'project': PROJECT, 'date': '2026-12-19', 'period': 'week'})
        ready(runtime, result)
    opened = ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))
    assert opened['marker'] == 'first'
    assert 'private' not in str(opened['publication'])


def test_publication_callbacks_never_execute_inside_admission_or_metadata_lock(runtime, monkeypatch):
    runtime.publications.publish()
    admission = threading.local()
    original = runtime.store._admission
    @contextlib.contextmanager
    def checked():
        with original():
            admission.held = True
            try: yield
            finally: admission.held = False
    monkeypatch.setattr(runtime.store, '_admission', checked)
    read = runtime.publications.read
    def checked_read(*args, **kwargs):
        assert not getattr(admission, 'held', False)
        return read(*args, **kwargs)
    monkeypatch.setattr(runtime.publications, 'read', checked_read)
    ready(runtime, runtime.store.open(VIEWER, PROJECT, 'week'))


def test_invalid_profile_store_and_inputs_are_rejected_without_building(runtime):
    with pytest.raises(ValueError):
        transport.Store(jobs.Store(runtime.tmp / 'unsafe', context_validator=lambda context: None),
                        runtime.publications, lambda _: NAMESPACE, runtime.calls.append)
    for value in ({'project': PROJECT, 'date': '../path', 'period': 'week'},
                  {'project': PROJECT, 'date': '2026-12-19', 'period': []},
                  {'project': PROJECT, 'date': '2026-12-19', 'period': 'week', 'profile': 'other'}):
        with pytest.raises(jobs.JobProblem) as error: runtime.store.refresh(VIEWER, value)
        assert error.value.status == 422
    assert runtime.calls == []
