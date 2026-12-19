"""Per-test native report installation, with owned background work drained."""
from __future__ import annotations

import concurrent.futures
import contextlib
from pathlib import Path
import threading
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

import developaid_management_report_jobs as jobs
import developaid_reports_access as access
import developaid_reports_cache_events as events
import developaid_reports_executive as executive
import developaid_reports_market_jobs as market
import developaid_reports_saved as saved
from developaid_reports_preparation import WeeklyWorker


@contextlib.contextmanager
def installed_reports_client(app, core, monkeypatch):
    """Keep the shared native middleware/routes; give this test its own cache."""
    root = access.directory().absolute()
    routes = list(app.router.routes)
    absent = object()
    installed = getattr(app.state, '_reports_executive_installed', absent)
    previous_weekly = getattr(app.state, '_reports_prepare_due', absent)
    previous_handler = events._handler, events._handler_pid
    workers, futures = [], []
    guard = threading.Lock()
    start_thread, submit_market = threading.Thread.start, market.submit
    submitting = 0

    def owned_path(value):
        return Path(value).absolute().is_relative_to(root)

    def track_thread(worker, *args, **kwargs):
        owner = getattr(getattr(worker, '_target', None), '__self__', None)
        if isinstance(owner, (saved.Cache, jobs.Store, WeeklyWorker)) and owned_path(owner.root):
            # Record before another thread can observe a partially started worker.
            with guard:
                result = start_thread(worker, *args, **kwargs)
                workers.append(worker)
                return result
        return start_thread(worker, *args, **kwargs)

    def track_market(pool, builder, project, lease_root):
        nonlocal submitting
        if not owned_path(lease_root):
            return submit_market(pool, builder, project, lease_root)
        with guard:
            submitting += 1
        try:
            future = submit_market(pool, builder, project, lease_root)
            if future is not None:
                with guard:
                    futures.append(future)
            return future
        finally:
            with guard:
                submitting -= 1

    def drain():
        deadline = time.monotonic() + 10
        while True:
            with guard:
                alive = [worker for worker in workers if worker.is_alive()]
                pending = [future for future in futures if not future.done()]
                if not alive and not pending and not submitting:
                    return
            remaining = deadline - time.monotonic()
            assert remaining > 0, 'report fixture retained owned background work'
            for worker in alive:
                worker.join(max(0, deadline - time.monotonic()))
            if pending:
                concurrent.futures.wait(pending, timeout=max(0, deadline - time.monotonic()))
            elif not alive:
                threading.Event().wait(min(.01, remaining))

    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, 'start', track_thread)
        patch.setattr(market, 'submit', track_market)
        staging = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
        staging.state = app.state
        try:
            app.state._reports_executive_installed = False
            # The first registry import may have installed its inert default
            # cache in this test's reports root. Keep that cache empty when its
            # previous notifier is restored; only this scoped cache gets data.
            with monkeypatch.context() as installation:
                installation.setattr(access, 'directory', lambda: root / 'installed-viewer')
                executive.install(staging, core)
            # Native install uses the same route-prepending mechanism for its
            # shortcuts. Earlier matching report routes own this test's cache;
            # all other native routes and middleware remain in place.
            app.router.routes[0:0] = staging.router.routes
            client = TestClient(app, base_url='https://testserver')
            try:
                yield client
            finally:
                client.close()
        finally:
            events.install(None)
            try:
                drain()
            finally:
                app.router.routes[:] = routes
                if installed is absent:
                    del app.state._reports_executive_installed
                else:
                    app.state._reports_executive_installed = installed
                if previous_weekly is absent:
                    if hasattr(app.state, '_reports_prepare_due'):
                        del app.state._reports_prepare_due
                else:
                    app.state._reports_prepare_due = previous_weekly
                events._handler, events._handler_pid = previous_handler
