"""Use the native Reports admission, worker and owner-bound result routes."""
import developaid_reports_executive as executive
import logging
import time

import developaid_monitor as monitor
import developaid_reports_timing as timing
from test_gpr_corpus_preview import book
from test_reports_executive import client, login
from test_reports_timing import _capture_timing_records, records


def test_first_open_builds_once_and_second_open_reuses_unchanged_core(client, caplog):
    login(client)
    caplog.set_level(logging.INFO, logger=timing._LOG.name)
    project = 'Учебный проект'
    monitor.store_schedule(project, book(bad_date='31.07.2027'), None, '2026-11-17')
    params = dict(project=project, date=executive.today(), period='week')

    def request():
        caplog.clear()
        response = client.post('/reports/api/snapshot', json=params)
        deadline = time.monotonic() + 30
        while response.status_code == 202 and time.monotonic() < deadline:
            time.sleep(.02)
            response = client.post('/reports/api/result', json={'ticket': response.json()['ticket']})
        assert response.status_code == 200
        return records(caplog)

    cold = request()
    assert sum(e['phase'] == 'native_build' for e in cold) == 1
    assert any(e['phase'] == 'build_result' and e['state'] == 'ready' for e in cold)
    repeated = request()
    assert not any(e['phase'] == 'native_build' for e in repeated)
    assert any(e['phase'] == 'read_capture_after' for e in repeated)

    # Real changes must still invalidate the previous generation.
    log = monitor._project_dir(project) / 'notes' / 'log.jsonl'
    log.write_text('{"id":"one","version":1,"at":"2026-11-18","author":"Test",'
                   '"topic":"Test","text":"Changed","status":"open"}\n', encoding='utf-8')
    assert any(e['phase'] == 'native_build' for e in request())


def test_credit_alias_lookup_does_not_create_projects(tmp_path, monkeypatch):
    import developaid_credit_sources as sources
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path)
    monkeypatch.setattr(sources.credit, 'PRESETS', {'example': {'projects': ['Alias']}})
    monkeypatch.setattr(monitor, '_aliases', lambda: {'Alias': 'Selected'})
    assert sources.preset_for('Other') is None
    assert sources.preset_for('Selected') == 'example'
    assert not list(tmp_path.iterdir())
