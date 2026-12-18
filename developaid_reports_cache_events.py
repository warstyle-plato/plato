"""Best-effort native post-commit executive report invalidation.

Source writers use explicit argument bindings, after successful commit and
after their locks close. No payload/key is passed or persisted by this helper.
The normal reports install registers the callback; imports create no cache.
"""
from __future__ import annotations

import functools
import logging
import contextvars
import contextlib
import inspect
import os

_handler = None
_handler_pid = None
_LOG = logging.getLogger(__name__)
_pending = contextvars.ContextVar('executive_source_events', default=None)
MAX_EVENT_PROJECTS = 16


def install(handler):
    global _handler, _handler_pid
    _handler = handler
    _handler_pid = os.getpid()


def _after_fork_child():
    # A parent app's closure can own live threads/file leases. A child must
    # register its own native app callback before using it, and must not inherit
    # a parent's partly collected notification scope.
    global _handler, _handler_pid
    _handler = _handler_pid = None
    _pending.set(None)


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_after_fork_child)


def notify_source_changed(project: str | None):
    if _handler is not None and _handler_pid == os.getpid():
        try:
            _handler(project if type(project) is str else None)
        except Exception:
            # The original source write has succeeded. The complete on-read
            # manifest catches missed hooks without undoing that accepted write.
            _LOG.warning('Saved executive report refresh admission unavailable')


@contextlib.contextmanager
def _scope():
    owner_pid = os.getpid()
    queue = _pending.get()
    outermost = queue is None
    if outermost:
        queue = set()
        token = _pending.set(queue)
    try:
        yield queue
    finally:
        if outermost:
            _pending.reset(token)
            # Accepted inner writes can commit before outer presentation fails.
            # Flush only after all of that outer call's locks have unwound.
            if owner_pid == os.getpid():
                for project in ([None] if None in queue else sorted(queue)):
                    notify_source_changed(project)


def after_source_write(*, project_position: int | None, project_keyword: str | None,
                       success=None):
    if (project_position is not None and (type(project_position) is not int or project_position < 0)
            or project_keyword is not None and (type(project_keyword) is not str or not project_keyword)
            or success is not None and not callable(success)):
        raise ValueError('invalid explicit source event binding')
    def decorate(function):
        def record(queue, result, args, kwargs):
            try:
                accepted = success(result) if success is not None else True
                if accepted:
                    project = kwargs.get(project_keyword) if project_keyword is not None else None
                    if project is None and project_position is not None and len(args) > project_position:
                        project = args[project_position]
                    project = project if type(project) is str else None
                    if project is None or None in queue or len(queue) >= MAX_EVENT_PROJECTS:
                        queue.clear()
                        queue.add(None)
                    else:
                        queue.add(project)
            except Exception:
                _LOG.warning('Saved executive report post-commit notification unavailable')
        @functools.wraps(function)
        def write(*args, **kwargs):
            with _scope() as queue:
                result = function(*args, **kwargs)
                record(queue, result, args, kwargs)
                return result
        @functools.wraps(function)
        async def write_async(*args, **kwargs):
            with _scope() as queue:
                result = await function(*args, **kwargs)
                record(queue, result, args, kwargs)
                return result
        if inspect.iscoroutinefunction(function):
            return write_async
        return write
    return decorate
