"""Published outcomes require coherent inputs; the native tick stays free."""
import threading
from types import SimpleNamespace

import pytest

from developaid_reports_inputs import Capture, Ineligible
from developaid_reports_preparation import WeeklyWorker, build
from developaid_reports_saved import SavedProblem, Uncacheable


class Sources:
    def __init__(self):
        self.generation = 'a'
        self.producer = 'b' * 64
        self.calls = []

    def params(self, value, *, existing_only):
        assert existing_only is True
        return {**value, 'namespace': '/generated/project', 'producer': self.producer}

    def normalize(self, params):
        self.calls.append('normalize')

    def capture(self, params):
        self.calls.append('capture')
        return Capture(self.generation * 64, 'c' * 64, 1, 1)


VALUE = {'project': 'Generated', 'date': '2026-12-19', 'period': 'week'}


@pytest.mark.parametrize('partial', [False, True])
def test_stable_complete_and_qualified_results_keep_the_original_data(partial):
    sources = Sources()
    data = {'built_at': 'original-source-time', 'sections': {'budget': {
        'state': 'missing', 'html': '<p>Source qualification remains visible.</p>'}}}
    result = build(sources, lambda params: Uncacheable(data) if partial else data, VALUE)
    assert result['value'] is data
    assert result['quality'] == ('partial' if partial else 'complete')
    assert result['failures'] == (['incomplete_sources'] if partial else [])
    assert sources.calls == ['normalize', 'capture', 'capture']


@pytest.mark.parametrize('change', ['source', 'producer'])
def test_changed_inputs_cannot_be_published_as_partial(change):
    sources = Sources()
    def builder(params):
        if change == 'source':
            sources.generation = 'd'
        else:
            sources.producer = 'd' * 64
        return Uncacheable({'built_at': 'generated'})
    with pytest.raises(SavedProblem) as failure:
        build(sources, builder, VALUE)
    assert failure.value.code == 'source_changed'


@pytest.mark.parametrize('failing_capture', [1, 2])
def test_unverifiable_capture_is_not_a_qualified_publication(failing_capture):
    sources = Sources()
    native_capture = sources.capture
    calls = []
    def capture(params):
        calls.append('capture')
        if len(calls) == failing_capture:
            raise Ineligible('generated unreadable input')
        return native_capture(params)
    sources.capture = capture
    with pytest.raises(Ineligible):
        build(sources, lambda params: Uncacheable({'built_at': 'generated'}), VALUE)


def test_existing_tick_starts_only_one_worker_without_waiting_for_the_batch(tmp_path):
    started, release = threading.Event(), threading.Event()
    calls = []
    def prepare(projects, namespace, builder):
        calls.append(projects)
        started.set()
        assert release.wait(5)
    worker = WeeklyWorker(SimpleNamespace(root=tmp_path, prepare_due=prepare),
                          lambda: ['Generated'], lambda project: 'generated-namespace', lambda value: {})
    try:
        assert worker.tick()
        assert started.wait(5)
        assert worker.tick() is False
        assert not worker.join(.01)
        assert calls == [['Generated']]
    finally:
        release.set()
        assert worker.join(5)


def test_native_mailing_tick_enqueues_preparation_without_waiting(monkeypatch):
    import main
    import developaid_report_mailing as mailing
    import time
    core, calls = main.core, []
    def mailing_build(make):
        assert calls == ['publication'], 'mailing must not gate PWA initial preparation'
        calls.append('mailing')
    monkeypatch.setattr(mailing, 'build_due', mailing_build)
    monkeypatch.setattr(core.app.state, '_reports_prepare_due', lambda: calls.append('publication'), raising=False)
    def stop_after_tick(seconds):
        assert seconds == 120
        raise SystemExit()
    monkeypatch.setattr(time, 'sleep', stop_after_tick)
    with pytest.raises(SystemExit):
        core._mailing_loop()
    assert calls == ['publication', 'mailing']
