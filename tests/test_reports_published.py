"""Frozen publications stay readable without reopening or calculating Source."""
from __future__ import annotations

import datetime as dt
import json
import multiprocessing
import os
from pathlib import Path
import stat
from zoneinfo import ZoneInfo

import pytest

from developaid_reports_published import (
    AUTO_RETRY_SECONDS, PublishedProblem, Publications, REFERENCE_SECONDS, SCHEMA,
    weekly_slot,
)


SATURDAY = dt.datetime(2026, 12, 19, 12, tzinfo=ZoneInfo('Europe/Moscow'))
MONDAY = dt.datetime(2026, 12, 21, 9, tzinfo=ZoneInfo('Europe/Moscow'))


def params(project='Example', date='2026-12-19', period='week', namespace='namespace-a', producer='producer-a'):
    return dict(project=project, date=date, period=period, namespace=namespace, producer=producer)


def value(parameters, revision=1):
    return {key: parameters[key] for key in ('project', 'date', 'period')} | {
        'built_at': 'source-build-time', 'sections': {'report': {'state': 'ok', 'html': '<p>saved</p>'}},
        'finance_pin': {'source_sha256': 'saved-source'}, 'revision': revision,
        'qualified_amount': None, 'known_zero': 0,
    }


def prepared(request, revision=1, quality='complete', failures=()):
    parameters = params(**request)
    return {'params': parameters, 'value': value(parameters, revision),
            'quality': quality, 'failures': list(failures)}


@pytest.fixture
def publication(tmp_path):
    clock = [SATURDAY.timestamp()]
    return Publications(tmp_path / 'published', clock=lambda: clock[0]), clock


def test_frozen_value_and_provenance_survive_restart_and_new_producer_without_builder(publication):
    store, clock = publication
    original = value(params())
    ref = store.publish(params(), original)
    assert set(ref) == {'schema', 'artifact', 'sha256', 'project', 'date', 'period',
                        'namespace', 'producer', 'built_at', 'quality', 'failures'}
    assert ref['schema'] == SCHEMA and ref['artifact'] == ref['sha256']
    assert ref['built_at'] == clock[0]
    assert store.read(ref, 'namespace-a', pin_seconds=3600) == original
    # No producer or Source callback exists in the reading API at all.
    restarted = Publications(store.root, clock=lambda: clock[0] + 30)
    assert restarted.latest('Example', 'week', 'namespace-a') == ref
    assert restarted.read(ref, 'namespace-a')['built_at'] == 'source-build-time'
    assert restarted.latest('Example', 'week', 'namespace-b') is None
    assert restarted.latest('Example', 'month', 'namespace-a') is None
    assert stat.S_IMODE((store.root / (ref['artifact'] + '.published')).stat().st_mode) == 0o600


def test_manual_prepare_rebuilds_explicitly_and_never_retargets_older_ticket(publication):
    store, clock = publication
    request = {'project': 'Example', 'date': '2026-12-19', 'period': 'week'}
    calls = []
    def build(request):
        calls.append(request)
        return prepared(request, revision=len(calls))
    old = store.prepare(request, 'namespace-a', build)
    assert store.read(old, 'namespace-a', pin_seconds=3600)['revision'] == 1
    assert store.latest('Example', 'week', 'namespace-a') == old
    assert len(calls) == 1
    clock[0] += 10
    new = store.prepare(request, 'namespace-a', build)
    assert len(calls) == 2 and old != new
    assert store.read(old, 'namespace-a')['revision'] == 1
    assert store.read(new, 'namespace-a')['revision'] == 2
    assert store.latest('Example', 'week', 'namespace-a') == new
    assert store.latest('Example', 'week', 'namespace-a', date='2026-12-19') == new


def test_publishing_historical_date_does_not_replace_newer_manual_cut(publication):
    store, clock = publication
    recent = store.publish(params(date='2026-12-19'), value(params(date='2026-12-19')))
    clock[0] += 10
    old_params = params(date='2026-12-13')
    historical = store.publish(old_params, value(old_params))
    assert store.latest('Example', 'week', 'namespace-a') == recent
    assert store.latest('Example', 'week', 'namespace-a', date='2026-12-13') == historical
    assert store.read(historical, 'namespace-a')['date'] == '2026-12-13'


@pytest.mark.parametrize('change,code', [
    ({'namespace': 'namespace-b'}, 'namespace_changed'),
    ({'project': 'Foreign'}, 'not_found'),
    ({'date': '2026-12-18'}, 'not_found'),
    ({'schema': 'future-schema'}, 'invalid_reference'),
    ({'artifact': '../outside'}, 'invalid_reference'),
])
def test_namespace_schema_and_exact_reference_are_closed(publication, change, code):
    store, _ = publication
    ref = store.publish(params(), value(params()))
    with pytest.raises(PublishedProblem) as failure:
        store.read(ref | change, 'namespace-a')
    assert failure.value.code == code


def test_corrupt_bytes_cannot_be_returned_as_a_saved_report(publication):
    store, _ = publication
    ref = store.publish(params(), value(params()))
    path = store.root / (ref['artifact'] + '.published')
    original = path.read_bytes()
    path.write_bytes(original.replace(b'known_zero', b'known_none'))
    with pytest.raises(PublishedProblem, match='Сохранённый отчёт') as failure:
        store.read(ref, 'namespace-a')
    assert failure.value.code == 'corrupt'


def test_artifact_symlink_and_linked_root_cannot_read_other_files(publication, tmp_path):
    store, _ = publication
    ref = store.publish(params(), value(params()))
    path = store.root / (ref['artifact'] + '.published')
    outside = tmp_path / 'outside.json'
    outside.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(PublishedProblem) as failure:
        store.read(ref, 'namespace-a')
    assert failure.value.code == 'storage_failed'
    linked = tmp_path / 'linked'
    linked.symlink_to(store.root, target_is_directory=True)
    with pytest.raises(PublishedProblem) as failure:
        Publications(linked).latest('Example', 'week', 'namespace-a')
    assert failure.value.code == 'storage_failed'
    assert outside.exists()


def test_failed_atomic_pointer_write_keeps_previous_latest_and_reaps_orphan(publication, monkeypatch):
    store, clock = publication
    old = store.publish(params(), value(params()))
    atomic = store._atomic
    def fail_index(name, raw):
        if name == 'index.json':
            raise OSError('synthetic atomic commit failure')
        atomic(name, raw)
    clock[0] += 1
    with monkeypatch.context() as patch:
        patch.setattr(store, '_atomic', fail_index)
        with pytest.raises(OSError):
            store.publish(params(), value(params(), 2))
    assert store.latest('Example', 'week', 'namespace-a') == old
    assert store.read(old, 'namespace-a')['revision'] == 1
    assert len(list(store.root.glob('*.published'))) == 2
    clock[0] += 1
    current = store.publish(params(), value(params(), 3))
    assert store.latest('Example', 'week', 'namespace-a') == current
    assert len(list(store.root.glob('*.published'))) == 2


def test_quota_keeps_latest_and_pinned_old_ref_then_prunes_expired_history(publication):
    store, clock = publication
    old = store.publish(params(), value(params(), 1))
    one = (store.root / (old['artifact'] + '.published')).stat().st_size
    store.max_bytes = one * 2 + 40
    clock[0] += 10
    current = store.publish(params(), value(params(), 2))
    clock[0] += REFERENCE_SECONDS - 20
    store.read(old, 'namespace-a', pin_seconds=3600)
    clock[0] += 20
    with pytest.raises(PublishedProblem) as failure:
        store.publish(params(), value(params(), 3))
    assert failure.value.code == 'capacity'
    assert store.latest('Example', 'week', 'namespace-a') == current
    assert store.read(old, 'namespace-a')['revision'] == 1
    clock[0] += 3600
    third = store.publish(params(), value(params(), 3))
    assert store.latest('Example', 'week', 'namespace-a') == third
    with pytest.raises(PublishedProblem) as failure:
        store.read(old, 'namespace-a')
    assert failure.value.code == 'not_found'


def test_weekend_bootstrap_uses_today_once_for_all_projects_and_both_periods(publication):
    store, clock = publication
    calls = []
    def build(request):
        calls.append(request)
        return prepared(request)
    # Namespace is deliberately supplied, not fetched by storage.read.
    resolver = lambda project: 'namespace-a'
    refs = store.prepare_due(['Example', 'Other'], resolver, build, now=SATURDAY)
    assert len(calls) == len(refs) == 4
    assert {item['date'] for item in calls} == {'2026-12-19'}
    assert {(item['project'], item['period']) for item in calls} == {
        ('Example', 'week'), ('Example', 'month'), ('Other', 'week'), ('Other', 'month')}
    restarted = Publications(store.root, clock=lambda: clock[0])
    restarted.prepare_due(['Example', 'Other'], resolver, build, now=SATURDAY)
    assert len(calls) == 4
    assert all(ref['built_at'] == clock[0] for ref in refs)
    # After the next weekly boundary an existing project uses the actual Sunday cut.
    clock[0] = MONDAY.timestamp()
    store.prepare_due(['Example'], resolver, build, now=MONDAY)
    assert len(calls) == 6 and {item['date'] for item in calls[-2:]} == {'2026-12-20'}


def test_oversubscribed_project_list_does_not_block_existing_reports(publication):
    original, clock = publication
    store = Publications(original.root, clock=lambda: clock[0], max_selectors=2)
    build_calls = []

    def build(request):
        build_calls.append(dict(request))
        return prepared(request)

    resolver = lambda project: 'namespace-a'
    projects = ['Example', 'Example', 'Other']
    refs = store.prepare_due(projects, resolver, build, now=SATURDAY)
    assert {(ref['project'], ref['period']) for ref in refs} == {
        ('Example', 'week'), ('Example', 'month')}
    assert len(build_calls) == 2

    clock[0] = MONDAY.timestamp()
    refs = store.prepare_due(['Other', 'Example'], resolver, build, now=MONDAY)
    assert {(ref['project'], ref['date']) for ref in refs} == {('Example', '2026-12-20')}
    assert len(build_calls) == 4
    ref = store.latest('Example', 'week', 'namespace-a')
    assert store.read(ref, 'namespace-a')['project'] == 'Example'
    assert store.latest('Other', 'week', 'namespace-a') is None


def test_newer_manual_report_covers_old_weekly_slot_without_builder(publication):
    store, _ = publication
    for period in ('week', 'month'):
        p = params(period=period)
        store.publish(p, value(p))
    def forbidden(*args):
        raise AssertionError('newer manual publication must not be rebuilt')
    store.prepare_due(['Example'], lambda _: 'namespace-a', forbidden, now=SATURDAY)
    assert store.latest('Example', 'week', 'namespace-a')['date'] == '2026-12-19'
    with store._lease('.metadata.lock'):
        data = store._load()
    assert all(item['last_slot'] == 'weekly-2026-12-14' for item in data['selectors'].values())


def test_sunday_manual_output_does_not_cover_monday_schedule_before_it_existed(publication):
    store, clock = publication
    sunday = dt.datetime(2026, 12, 20, 12, tzinfo=ZoneInfo('Europe/Moscow'))
    monday = dt.datetime(2026, 12, 21, 9, 5, tzinfo=ZoneInfo('Europe/Moscow'))
    clock[0] = sunday.timestamp()
    for period in ('week', 'month'):
        p = params(date='2026-12-20', period=period)
        store.publish(p, value(p, 1))
    # More Source can arrive late Sunday. A same-cut manual report built at
    # Sunday noon must not suppress the scheduled Monday calculation.
    clock[0] = monday.timestamp()
    calls = []
    def build(request):
        calls.append(request)
        return prepared(request, revision=2)
    store.prepare_due(['Example'], lambda _: 'namespace-a', build, now=monday)
    assert len(calls) == 2 and {item['date'] for item in calls} == {'2026-12-20'}
    for period in ('week', 'month'):
        ref = store.latest('Example', period, 'namespace-a')
        assert ref['built_at'] == monday.timestamp()
        assert store.read(ref, 'namespace-a')['revision'] == 2
    store.prepare_due(['Example'], lambda _: 'namespace-a', build, now=monday)
    assert len(calls) == 2


def test_partial_is_explicit_and_finishes_slot_without_endless_retry(publication):
    store, _ = publication
    calls = []
    def build(request):
        calls.append(request)
        return prepared(request, quality='partial', failures=['finance_metadata', 'private-path/sensitive'])
    refs = store.prepare_due(['Example'], lambda _: 'namespace-a', build, now=SATURDAY)
    assert len(calls) == len(refs) == 2
    assert all(item['quality'] == 'partial' and item['failures'] == ['finance_metadata', 'other'] for item in refs)
    store.prepare_due(['Example'], lambda _: 'namespace-a', build, now=SATURDAY)
    assert len(calls) == 2
    assert 'private-path' not in (store.root / 'index.json').read_text()
    assert store.read(refs[0], 'namespace-a')['qualified_amount'] is None
    with pytest.raises(PublishedProblem):
        store.publish(params(), value(params()), quality='complete', failures=['finance_metadata'])


def test_partial_does_not_make_previous_complete_output_prunable(publication):
    store, clock = publication
    complete_params = params(date='2026-12-13')
    complete = store.publish(complete_params, value(complete_params))
    clock[0] += 10
    partial = store.publish(params(), value(params()), quality='partial', failures=['finance_metadata'])
    clock[0] += 2 * REFERENCE_SECONDS
    # Both the newest qualified result and the last complete result are protected,
    # even when ordinary historical pins have expired.
    with store._lease('.metadata.lock'):
        data = store._load()
        record = next(iter(data['selectors'].values()))
        assert record['latest'] == partial['artifact']
        assert record['last_complete'] == complete['artifact']
    store.max_bytes = sum(item.stat().st_size for item in store.root.glob('*.published')) + 10
    with pytest.raises(PublishedProblem) as failure:
        store.publish(params(), value(params(), 3), quality='partial')
    assert failure.value.code == 'capacity'
    assert store.read(complete, 'namespace-a')['date'] == '2026-12-13'
    assert store.latest('Example', 'week', 'namespace-a') == partial


def test_hard_preparation_failure_never_erases_old_good_or_stores_exception_text(publication):
    store, clock = publication
    p = params(date='2026-12-06')
    old = store.publish(p, value(p))
    clock[0] += 10
    original = RuntimeError('private-source-path-token-financial-detail')
    def broken(request):
        raise original
    with pytest.raises(RuntimeError) as failure:
        store.prepare({'project': 'Example', 'date': '2026-12-19', 'period': 'week'},
                      'namespace-a', broken)
    assert failure.value is original
    store.prepare_due(['Example'], lambda _: 'namespace-a', broken, now=SATURDAY)
    assert store.latest('Example', 'week', 'namespace-a') == old
    assert store.read(old, 'namespace-a')['date'] == '2026-12-06'
    assert 'private-source' not in (store.root / 'index.json').read_text()


def test_unknown_files_are_not_deleted_or_ignored_by_storage_quota(publication):
    store, clock = publication
    old = store.publish(params(), value(params()))
    unknown = store.root / 'operator-file.txt'
    unknown.write_text('leave this file alone')
    clock[0] += 1
    with pytest.raises(PublishedProblem) as failure:
        store.publish(params(), value(params(), 2))
    assert failure.value.code == 'storage_failed'
    assert unknown.read_text() == 'leave this file alone'
    assert store.latest('Example', 'week', 'namespace-a') == old


def test_actual_corrupt_file_growth_counts_towards_disk_budget(publication):
    store, clock = publication
    old = store.publish(params(), value(params()))
    store.max_bytes = 2048
    path = store.root / (old['artifact'] + '.published')
    with path.open('ab') as handle:
        handle.write(b'x' * 2048)
    clock[0] += 1
    with pytest.raises(PublishedProblem) as failure:
        store.publish(params(), value(params(), 2))
    assert failure.value.code == 'capacity'
    assert store.latest('Example', 'week', 'namespace-a') == old


def _pruning_case(tmp_path):
    clock = [10000.]
    store = Publications(tmp_path / 'pruning', clock=lambda: clock[0],
                         max_artifact=4096, max_bytes=1000)
    def minimal(day, blob=''):
        p = params(project='Guard synthetic', date=day, namespace='guard-ns', producer='guard-producer')
        return p, {key: p[key] for key in ('project', 'date', 'period')} | {'sections': {}, 'blob': blob}
    old_params, old_value = minimal('2026-12-17')
    old = store.publish(old_params, old_value)
    clock[0] = 14000.
    p, v = minimal('2026-12-18')
    latest = store.publish(p, v)
    clock[0] = 18000.
    return store, clock, old, latest, minimal


def test_capacity_refusal_never_deletes_history_named_by_unchanged_index(tmp_path):
    store, _, old, latest, minimal = _pruning_case(tmp_path)
    before_index = (store.root / 'index.json').read_bytes()
    before_bodies = {path.name: path.read_bytes() for path in store.root.glob('*.published')}
    p, v = minimal('2026-12-19', 'x' * 700)
    with pytest.raises(PublishedProblem) as failure:
        store.publish(p, v)
    assert failure.value.code == 'capacity'
    assert (store.root / 'index.json').read_bytes() == before_index
    assert {path.name: path.read_bytes() for path in store.root.glob('*.published')} == before_bodies
    assert store.latest('Guard synthetic', 'week', 'guard-ns') == latest
    assert store.read(old, 'guard-ns')['date'] == '2026-12-17'


def test_failed_pruning_index_commit_preserves_every_previous_reference(tmp_path, monkeypatch):
    store, clock, old, latest, minimal = _pruning_case(tmp_path)
    one = (store.root / (old['artifact'] + '.published')).stat().st_size
    store.max_bytes = one * 2 + 200
    before_index = (store.root / 'index.json').read_bytes()
    before_bodies = {path.name: path.read_bytes() for path in store.root.glob('*.published')}
    atomic = store._atomic
    def refuse_pointer(name, raw):
        if name == 'index.json':
            assert old['artifact'] not in json.loads(raw)['artifacts']
            raise OSError('synthetic pointer failure after retention was planned')
        atomic(name, raw)
    p, v = minimal('2026-12-19', 'x' * 100)
    with monkeypatch.context() as patch:
        patch.setattr(store, '_atomic', refuse_pointer)
        with pytest.raises(OSError):
            store.publish(p, v)
    assert (store.root / 'index.json').read_bytes() == before_index
    for name, body in before_bodies.items():
        assert (store.root / name).read_bytes() == body
    assert store.latest('Guard synthetic', 'week', 'guard-ns') == latest
    assert store.read(old, 'guard-ns')['date'] == '2026-12-17'
    # One new unreferenced body is bounded scratch, not a dangling old reference.
    assert len(list(store.root.glob('*.published'))) == 3


def test_successful_pruning_commits_new_index_before_unlinking_old_history(tmp_path, monkeypatch):
    store, _, old, latest, minimal = _pruning_case(tmp_path)
    one = (store.root / (old['artifact'] + '.published')).stat().st_size
    store.max_bytes = one * 2 + 200
    atomic = store._atomic
    ordering = []
    def check_pointer(name, raw):
        if name == 'index.json':
            assert (store.root / (old['artifact'] + '.published')).exists()
            assert old['artifact'] not in json.loads(raw)['artifacts']
            ordering.append('planned-before-commit')
        atomic(name, raw)
        if name == 'index.json':
            assert old['artifact'] not in json.loads((store.root / name).read_bytes())['artifacts']
            assert (store.root / (old['artifact'] + '.published')).exists()
            ordering.append('committed-before-unlink')
    p, v = minimal('2026-12-19', 'x' * 100)
    with monkeypatch.context() as patch:
        patch.setattr(store, '_atomic', check_pointer)
        current = store.publish(p, v)
    assert ordering == ['planned-before-commit', 'committed-before-unlink']
    assert not (store.root / (old['artifact'] + '.published')).exists()
    assert store.latest('Guard synthetic', 'week', 'guard-ns') == current
    assert store.read(current, 'guard-ns')['blob'] == 'x' * 100
    assert store.read(latest, 'guard-ns')['date'] == '2026-12-18'


def test_oversized_or_nonfinite_output_does_not_move_latest(publication):
    original, clock = publication
    store = Publications(original.root, clock=lambda: clock[0], max_artifact=1024)
    old = store.publish(params(), value(params()))
    clock[0] += 1
    with pytest.raises(PublishedProblem) as failure:
        store.publish(params(), value(params()) | {'large': 'x' * 1024})
    assert failure.value.code == 'result_too_large'
    with pytest.raises(PublishedProblem) as failure:
        store.publish(params(), value(params()) | {'invalid': float('nan')})
    assert failure.value.code == 'invalid_context'
    assert store.latest('Example', 'week', 'namespace-a') == old


def test_failed_auto_slot_has_two_attempts_two_hour_delay_and_manual_can_recover(publication):
    store, clock = publication
    calls = []
    def broken(request):
        calls.append(request)
        raise RuntimeError('synthetic unavailable Source')
    resolver = lambda _: 'namespace-a'
    assert store.prepare_due(['Example'], resolver, broken, now=SATURDAY) == []
    assert len(calls) == 2
    store.prepare_due(['Example'], resolver, broken, now=SATURDAY)
    assert len(calls) == 2
    clock[0] += AUTO_RETRY_SECONDS
    store.prepare_due(['Example'], resolver, broken, now=SATURDAY)
    assert len(calls) == 4
    clock[0] += AUTO_RETRY_SECONDS
    store.prepare_due(['Example'], resolver, broken, now=SATURDAY)
    assert len(calls) == 4
    request = {'project': 'Example', 'date': '2026-12-19', 'period': 'week'}
    manual = store.prepare(request, 'namespace-a', prepared)
    assert store.read(manual, 'namespace-a')['date'] == '2026-12-19'
    # A new weekly slot has its own bounded attempt budget.
    clock[0] = MONDAY.timestamp()
    store.prepare_due(['Example'], resolver, broken, now=MONDAY)
    assert len(calls) == 6


def _process_prepare(root, started, release, result):
    os.environ.pop('DEVELOPAID_ADMIN_KEY', None)
    store = Publications(root, clock=lambda: SATURDAY.timestamp())
    def build(request):
        started.set()
        assert release.wait(5)
        return prepared(request)
    try:
        result.put(len(store.prepare_due(['Example'], lambda _: 'namespace-a', build, now=SATURDAY)))
    except Exception as error:
        result.put(type(error).__name__)


@pytest.mark.skipif(os.name != 'posix', reason='native filesystem lease uses flock')
def test_two_processes_share_one_global_build_lease_and_completed_slot(publication):
    store, _ = publication
    context = multiprocessing.get_context('fork')
    started, release = context.Event(), context.Event()
    result = context.Queue()
    worker = context.Process(target=_process_prepare, args=(store.root, started, release, result))
    worker.start()
    try:
        assert started.wait(5)
        def forbidden(*args):
            raise AssertionError('a second worker may not build this slot')
        assert store.prepare_due(['Example'], lambda _: 'namespace-a', forbidden, now=SATURDAY) == []
    finally:
        release.set()
        worker.join(5)
        if worker.is_alive():
            worker.terminate()
            worker.join(5)
    assert worker.exitcode == 0 and result.get(timeout=2) == 2
    assert len(store.prepare_due(['Example'], lambda _: 'namespace-a', forbidden, now=SATURDAY)) == 2


@pytest.mark.parametrize('moment,slot,cut', [
    (dt.datetime(2026, 12, 21, 8, 59, tzinfo=ZoneInfo('Europe/Moscow')), 'weekly-2026-12-14', '2026-12-13'),
    (MONDAY, 'weekly-2026-12-21', '2026-12-20'),
    (SATURDAY, 'weekly-2026-12-14', '2026-12-13'),
    (dt.datetime(2027, 1, 1, 5, tzinfo=dt.timezone.utc), 'weekly-2026-12-28', '2026-12-27'),
])
def test_weekly_boundaries_use_moscow_and_catch_up_after_36_hour_mailing_window(moment, slot, cut):
    assert weekly_slot(moment) == (slot, cut)


def test_broken_callback_cannot_publish_wrong_project_or_namespace(publication):
    store, _ = publication
    request = {'project': 'Example', 'date': '2026-12-19', 'period': 'week'}
    def foreign(request):
        return prepared(request | {'project': 'Foreign'})
    with pytest.raises(PublishedProblem) as failure:
        store.prepare(request, 'namespace-a', foreign)
    assert failure.value.code == 'namespace_changed'
    assert store.latest('Example', 'week', 'namespace-a') is None


def test_namespace_publications_are_separate_and_never_erase_each_other(publication):
    store, clock = publication
    original = store.publish(params(), value(params()))
    clock[0] += 1
    other_params = params(namespace='namespace-b')
    other = store.publish(other_params, value(other_params, 2))
    assert store.latest('Example', 'week', 'namespace-a') == original
    assert store.latest('Example', 'week', 'namespace-b') == other
    clock[0] += 1
    replacement = store.publish(params(), value(params(), 3))
    assert store.latest('Example', 'week', 'namespace-b') == other
    assert store.latest('Example', 'week', 'namespace-a') == replacement
