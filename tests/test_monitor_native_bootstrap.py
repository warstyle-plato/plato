"""Native isolated business-state sources, never a production financial seal."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

import developaid_monitor as monitor
import developaid_monitor_ledgers as ledgers
import developaid_monitor_native_bootstrap as bootstrap
from test_monitor_cumulative_api import api, KEY, core  # noqa: F401
from test_monitor_cumulative_ledgers import archive, book

PROJECT = 'Учебное нативное состояние'
RUNTIME = {'version': '0.30.69', 'commit': 'a' * 40}
PATH = '/monitor/contracts/native-source-export'


@pytest.fixture
def saved(api, monkeypatch):
    monkeypatch.setattr(core, 'COMMIT', RUNTIME['commit'])
    raw = archive([('Native.xlsx', book())])
    item = ledgers.store_archive(PROJECT, raw, '2036-08-19', 'Native.zip')
    return {'client': api[0], 'root': ledgers._root(PROJECT).parent, 'id': item['snapshot_id'], 'raw': raw}


def http(saved, operation='catalog', **kwargs):
    return saved['client'].post(PATH, json={'key': KEY, 'session': '', 'purpose': bootstrap.PURPOSE,
        'project': PROJECT, 'operation': operation, **kwargs})


def capture(operation='catalog', **kwargs):
    return bootstrap.capture(PROJECT, operation, runtime=RUNTIME, **kwargs)


def test_native_catalog_parts_finish_reproduce_exact_sources_and_true_absence(saved):
    before = {str(p.relative_to(saved['root'])): p.read_bytes() for p in saved['root'].rglob('*') if p.is_file()}
    catalog = capture().frame
    assert catalog['operation'] == 'catalog' and catalog['financial_acceptance'] is False
    assert {'path': 'daily', 'present': False} in catalog['directories']
    reconstructed = {item['id']: bytearray() for item in catalog['files']}
    for part in catalog['parts']:
        captured = capture('part', expected_generation=catalog['generation'], part_index=part['index'])
        assert captured.reserved_content_io <= bootstrap.MAX_PART_IO
        assert len(bootstrap.encode(captured)) <= bootstrap.MAX_PART_RESPONSE
        for fragment in captured.frame['fragments']:
            current = reconstructed[fragment['file_id']]
            assert fragment['offset'] == len(current)
            current.extend(base64.b64decode(fragment['content_base64']))
    for item in catalog['files']:
        assert item['root'] == 'project'
        assert bytes(reconstructed[item['id']]) == (saved['root']/item['path']).read_bytes()
    assert capture('finish', expected_generation=catalog['generation']).frame['source_generation_unchanged'] is True
    assert {str(p.relative_to(saved['root'])): p.read_bytes() for p in saved['root'].rglob('*') if p.is_file()} == before


def test_true_absent_cumulative_is_not_created_or_filled_with_fake_history(api):
    base = monitor._SNAPSHOT_DIR
    project = base/monitor._slug(PROJECT)
    project.mkdir(parents=True)
    catalog = capture().frame
    assert {'path': 'cumulative', 'present': False} in catalog['directories']
    assert {'root': 'project', 'path': 'cumulative/.snapshot-activity.json'} in catalog['absent_files']
    assert not (project/'cumulative').exists() and catalog['files'] == []


def test_real_http_auth_and_frame_are_private(saved, monkeypatch):
    answer = http(saved)
    assert answer.status_code == 200, answer.text
    assert answer.json()['schema'] == bootstrap.SCHEMA
    assert answer.headers['cache-control'] == 'private, no-store'
    assert answer.headers['x-content-type-options'] == 'nosniff'
    monkeypatch.setattr(bootstrap, 'capture', lambda *a, **k: pytest.fail('private source lookup before current auth'))
    rejected = http(saved, key='wrong')
    assert rejected.status_code == 403 and KEY not in rejected.text
