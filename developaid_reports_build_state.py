"""Opt-in, request-local eligibility signals; default Source DTOs are unchanged."""
import contextlib
import contextvars

_failures = contextvars.ContextVar('executive_cache_technical_failures', default=None)


@contextlib.contextmanager
def capture():
    failures = []
    token = _failures.set(failures)
    try:
        yield failures
    finally:
        _failures.reset(token)


def technical_failure(label):
    failures = _failures.get()
    if failures is not None and label not in failures:
        failures.append(label)
