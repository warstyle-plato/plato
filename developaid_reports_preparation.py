"""Strict publication builds and a bounded worker driven by the native tick."""
from __future__ import annotations

import logging
import threading

from developaid_reports_saved import SavedProblem, Uncacheable

_LOG = logging.getLogger('uvicorn.error.reports_preparation')


def build(sources, builder, value):
    """Freeze a coherent result; never promote an unstable capture to partial."""
    params = sources.params(value, existing_only=True)
    sources.normalize(params)
    before = sources.capture(params)
    result = builder(params)
    after = sources.capture(params)
    if after != before:
        raise SavedProblem('source_changed')
    if sources.params(value, existing_only=True) != params:
        raise SavedProblem('source_changed')
    partial = isinstance(result, Uncacheable)
    return {'params': params, 'value': result.value if partial else result,
            'quality': 'partial' if partial else 'complete',
            'failures': ['incomplete_sources'] if partial else []}


class WeeklyWorker:
    """The existing engine tick starts at most one local preparation batch.

    Publication's kernel lease serializes the actual builds across workers.
    No independent polling loop is created here, and the PDF mailing tick does
    not wait for report calculations.
    """
    def __init__(self, publications, projects, namespace_resolver, builder):
        self.publications = publications
        self.root = publications.root
        self.projects = projects
        self.namespace_resolver = namespace_resolver
        self.builder = builder
        self._guard = threading.Lock()
        self._worker = None

    def tick(self):
        with self._guard:
            if self._worker is not None and self._worker.is_alive():
                return False
            worker = threading.Thread(target=self._run, name='reports-weekly-preparation', daemon=True)
            self._worker = worker
            try:
                worker.start()
            except BaseException:
                self._worker = None
                raise
            return True

    def _run(self):
        try:
            self.publications.prepare_due(self.projects(), self.namespace_resolver, self.builder)
        except Exception:
            # Source exceptions may contain paths or financial values.
            _LOG.warning('Scheduled executive publication preparation failed')

    def join(self, timeout=None):
        with self._guard:
            worker = self._worker
        if worker is not None:
            worker.join(timeout)
            return not worker.is_alive()
        return True
