"""Keep synthetic shape-plan workers inside their provider fixture lifetime."""
from __future__ import annotations

import contextlib
import contextvars
import threading
import time


_OWNED = contextvars.ContextVar('synthetic_massing_workers', default=None)


def wait_plan_workers(workers=None):
    workers = _OWNED.get() if workers is None else workers
    if workers is None:
        raise AssertionError('No synthetic shape-plan worker owner.')
    deadline = time.monotonic() + 30
    # A worker can start another worker during join. The list iterator sees
    # those additions; an unrelated pre-existing thread is never joined.
    for worker in workers:
        worker.join(timeout=max(0.0, deadline - time.monotonic()))
    alive = [worker.name for worker in workers if worker.is_alive()]
    assert not alive, f'Synthetic shape-plan workers outlived their fixture: {alive}'


@contextlib.contextmanager
def owned_plan_workers(monkeypatch):
    workers = []
    start = threading.Thread.start

    def owned_start(worker, *args, **kwargs):
        result = start(worker, *args, **kwargs)
        if worker.name.startswith('massing-plan-'):
            workers.append(worker)
        return result

    monkeypatch.setattr(threading.Thread, 'start', owned_start)
    token = _OWNED.set(workers)
    try:
        yield workers
    finally:
        try:
            wait_plan_workers(workers)
        finally:
            _OWNED.reset(token)
