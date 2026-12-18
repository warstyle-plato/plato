"""Bounded operational timings; never report inputs, selectors or exceptions."""
from __future__ import annotations

import contextlib
import contextvars
import functools
import json
import logging
import math
import secrets
import time

# Uvicorn configures this logger at INFO with its console handler. A separate
# module logger would inherit the root WARNING level and silently lose timings.
_LOG = logging.getLogger('uvicorn.error.reports_timing')
_trace = contextvars.ContextVar('executive_timing_trace', default=None)
_BLOCKS = frozenset({'monitor_view', 'admin_expenses', 'admin_expenses_cash',
                    'physical', 'crew', 'schedule', 'gantt', 'budget', 'sales',
                    'funding', 'funding_schedule', 'credit', 'credit_due', 'legal',
                    'contract_risks', 'notes', 'photos'})
_PHASES = frozenset({'admission', 'wait', 'wait_state', 'read', 'drain',
                     'queue', 'build_capture_before', 'build_capture_after',
                     'read_capture_before', 'read_capture_after', 'native_build',
                     'artifact_decode', 'cache_hit', 'cache_eligibility', 'build_result',
                     'normalize', 'other'}) | {'block_' + name for name in _BLOCKS}
_STATES = frozenset({'pending', 'building', 'ready', 'uncached', 'error', 'other'})
_FAILURES = _BLOCKS | frozenset({'admin_cash_sources', 'finance_qualification',
    'finance_snapshot', 'finance_management_history', 'finance_allocation_source',
    'finance_allocation_history', 'gpr_brief', 'finance_unit_metadata',
    'admin_cash_source', 'gpr_physical_sources', 'schedule_physical_sources',
    'funding_source_metadata', 'finance_source_pair', 'funding_contract_register',
    'rss_bank_observations', 'funding_schedule_source', 'funding_schedule_metadata',
    'sales_workbook', 'contract_identity_resolution', 'schedule_confirmation_history',
    'baseline_status', 'baseline_history', 'finance_metadata', 'ahr_source',
    'source_changed', 'ineligible', 'builder_failed', 'clock_changed', 'capacity',
    'invalid_context', 'result_too_large', 'storage_failed', 'unsupported_environment', 'other'})
SLOW_SECONDS = 1.0


def event(phase, *, seconds=None, state=None, pending=None, cacheable=None,
          failures=None, failed=False):
    """Only fixed categories and operational numbers can enter the console."""
    try:
        value = {'phase': phase if phase in _PHASES else 'other'}
        trace = _trace.get()
        if trace is not None:
            value['trace'] = trace  # Random per operation, independent of inputs.
        if type(seconds) in (int, float) and math.isfinite(seconds):
            value['seconds'] = round(max(0., seconds), 3)
        if state is not None:
            value['state'] = state if state in _STATES else 'other'
        if type(pending) is int and pending >= 0:
            value['pending'] = pending
        if type(cacheable) is bool:
            value['cacheable'] = cacheable
        if failures is not None:
            value['failures'] = sorted({item if type(item) is str and item in _FAILURES
                                        else 'other' for item in failures})
        if failed:
            value['failed'] = True
        _LOG.info('Executive report timing %s', json.dumps(value, sort_keys=True,
                                                        separators=(',', ':')))
    except Exception:
        # A broken logging handler must not change a report or its failure path.
        pass


@contextlib.contextmanager
def span(phase, *, enabled=True, slow_only=False):
    if not enabled:
        yield
        return
    token = _trace.set(secrets.token_hex(6)) if _trace.get() is None else None
    started, failed = time.monotonic(), True
    try:
        yield
        failed = False
    finally:
        elapsed = time.monotonic() - started
        try:
            if not slow_only or elapsed >= SLOW_SECONDS or failed:
                event(phase, seconds=elapsed, failed=failed)
        finally:
            if token is not None:
                _trace.reset(token)


def measured(phase):
    def decorate(function):
        @functools.wraps(function)
        def call(*args, **kwargs):
            with span(phase):
                return function(*args, **kwargs)
        return call
    return decorate
