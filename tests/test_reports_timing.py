"""Operational timing cannot disclose inputs or change native cache behaviour."""
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

import developaid_reports_timing as timing
from developaid_reports_inputs import Capture
from developaid_reports_saved import Cache, SavedProblem, Uncacheable


@pytest.fixture(autouse=True)
def _capture_timing_records(caplog, monkeypatch):
    # Earlier browser servers configure Uvicorn with propagation disabled.
    # Capture this logger directly and exactly once; restore its handlers and
    # propagation after each test. The native-console subprocess stays native.
    monkeypatch.setattr(timing._LOG, 'handlers', [caplog.handler])
    monkeypatch.setattr(timing._LOG, 'propagate', False)


def records(caplog):
    return [json.loads(record.getMessage().removeprefix('Executive report timing '))
            for record in caplog.records if record.name == timing._LOG.name]


def test_native_uvicorn_console_keeps_info_timings_and_filters_private_categories():
    code = """
import logging, logging.config
from uvicorn.config import LOGGING_CONFIG
logging.config.dictConfig(LOGGING_CONFIG)
import developaid_reports_timing as timing
assert logging.getLogger().getEffectiveLevel() == logging.WARNING
with timing.span('read'):
    timing.event('private-project-name', state='/private/source.xlsx', pending=2,
                 failures=['finance_metadata', 'private-financial-detail'], cacheable=False)
"""
    env = os.environ.copy()
    env.pop('DEVELOPAID_ADMIN_KEY', None)
    result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1],
                            env=env, text=True, capture_output=True, check=True)
    assert not result.stdout
    lines = result.stderr.splitlines()
    assert len(lines) == 2
    events = [json.loads(line.split('Executive report timing ', 1)[1]) for line in lines]
    assert events[0]['phase'] == events[0]['state'] == 'other'
    assert events[0]['failures'] == ['finance_metadata', 'other']
    assert events[0]['pending'] == 2 and events[0]['cacheable'] is False
    assert events[1]['phase'] == 'read' and events[1]['seconds'] >= 0
    assert len(events[0]['trace']) == 12 and events[0]['trace'] == events[1]['trace']
    assert 'private-' not in result.stderr and '/private/' not in result.stderr


def test_native_cache_hit_failure_and_uncacheable_retry_keep_semantics_without_input_logs(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger=timing._LOG.name)
    params = {'project': 'private-project', 'namespace': '/private/path', 'date': '2026-12-16',
              'period': 'week', 'producer': 'private-producer'}
    generation = ['a' * 64]
    builds, retry = [], [False]
    def build(value):
        builds.append(value)
        dto = {'private-financial-number': 123456789, 'ticket': 'private-ticket'}
        return Uncacheable(dto) if retry[0] else dto
    cache = Cache(tmp_path / 'cache', capture=lambda _: Capture(generation[0], 'b' * 64, 1, 1), build=build)
    # Drive the ordinary worker synchronously; do not leave daemon work behind.
    cache._kick_locked = lambda: None
    def drain():
        lease = cache._claim_run_locked()
        assert lease is not None
        cache._drain(lease)
    cache.admit(params)
    drain()
    ref = cache.wait(params, admitted=True)['_saved_core']
    assert cache.read(ref, params=params)['ticket'] == 'private-ticket'
    cache.admit(params)
    drain()
    assert len(builds) == 1
    cache.changed('private-project')
    drain()
    assert len(builds) == 1
    generation[0] = 'c' * 64
    with pytest.raises(SavedProblem) as failure:
        cache.read(ref, params=params)
    assert failure.value.code == 'source_changed'
    retry[0] = True
    cache.changed('private-project')
    drain()
    cache.wait(params, admitted=True)
    cache.admit(params)
    drain()
    assert len(builds) == 3
    events = records(caplog)
    assert {'admission', 'queue', 'wait', 'read', 'drain', 'artifact_decode',
            'build_capture_before', 'build_capture_after', 'native_build',
            'read_capture_before', 'read_capture_after', 'cache_hit', 'build_result'} <= {
                item['phase'] for item in events}
    assert any(item.get('state') == 'ready' for item in events)
    assert any(item.get('state') == 'uncached' for item in events)
    assert any(item.get('failed') for item in events)
    assert all(not word in caplog.text for word in ('private-', '/private/', '123456789', '2026-12-16'))
    assert timing._trace.get() is None


def test_logging_handler_failure_preserves_success_and_original_exception(monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError('private-handler-detail')
    monkeypatch.setattr(timing._LOG, 'info', broken)
    marker = object()
    @timing.measured('read')
    def successful():
        return marker
    assert successful() is marker
    original = ValueError('private-business-detail')
    with pytest.raises(ValueError) as failure:
        with timing.span('native_build'):
            raise original
    assert failure.value is original
    assert timing._trace.get() is None


def test_slow_block_logs_only_slow_or_failed_enabled_work(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger=timing._LOG.name)
    moments = iter([1., 1.5, 2., 4., 5., 5.1])
    monkeypatch.setattr(timing, 'time', SimpleNamespace(monotonic=lambda: next(moments)))
    with timing.span('block_photos', enabled=False, slow_only=True):
        pass
    with timing.span('block_photos', slow_only=True):
        pass
    with timing.span('block_budget', slow_only=True):
        pass
    with pytest.raises(ValueError):
        with timing.span('block_sales', slow_only=True):
            raise ValueError('private-block-detail')
    events = records(caplog)
    assert [(item['phase'], item['seconds']) for item in events] == [('block_budget', 2.), ('block_sales', .1)]
    assert events[-1]['failed'] is True
    assert 'private-block-detail' not in caplog.text


def test_management_timings_are_opt_in_and_keep_the_same_report(monkeypatch, caplog):
    import developaid_management_report as report
    caplog.set_level(logging.INFO, logger=timing._LOG.name)
    counter = iter(range(0, 1000, 2))
    monkeypatch.setattr(timing, 'time', SimpleNamespace(monotonic=lambda: next(counter)))
    monkeypatch.setattr(report, '_monitor_view', lambda *args: {'dashboard': {}})
    monkeypatch.setattr(report, '_now_moscow', lambda: 'generated-clock')
    # Keep real build ordering/DTO assembly; no authoritative files are read.
    for name in ('physical', 'crew', 'schedule', 'gantt', 'budget', 'sales',
                 'funding', 'credit_due', '_credit_on_plan'):
        monkeypatch.setattr(report, name, lambda *args, **kwargs: {'state': 'missing'})
    for module, name in ((report.admin_expenses, 'for_project'), (report.admin_cash, 'for_project'),
                         (report.funding_schedule, 'execution'), (report.credit_repayment, 'for_project'),
                         (report.legal_cases, 'for_report'), (report.project_notes, 'for_period'),
                         (report.site_photos, 'for_report')):
        monkeypatch.setattr(module, name, lambda *args, **kwargs: {'state': 'missing'})
    monkeypatch.setattr(report, 'contract_risks', lambda *args: {'state': 'missing'})
    monkeypatch.setattr(report, '_source_schedule', lambda *args: {})
    monkeypatch.setattr(report, 'findings', lambda *args: [])
    ordinary = report.build('private-project', 'week', '2026-12-16', sales_project='private-sales')
    assert not records(caplog)
    eligible = []
    executive = report.build('private-project', 'week', '2026-12-16', sales_project='private-sales',
                             cache_failures=eligible)
    assert executive == ordinary and eligible == []
    assert {'block_monitor_view', 'block_credit', 'block_photos', 'block_funding'} <= {
        item['phase'] for item in records(caplog)}
    assert 'private-' not in caplog.text and '2026-12-16' not in caplog.text
