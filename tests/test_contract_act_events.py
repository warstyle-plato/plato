"""Integration with notifications introduced by the saved reports feature."""
import pytest

import developaid_reports_cache_events as events
from test_contract_act_xlsx import book, stage
from test_contract_disk_source import setup, ROW
import developaid_contract_disk_source as disk
import developaid_contract_files as files
import developaid_contract_identity_store as journal


def test_act_refresh_after_commit_only_once_outside_identity_lock(setup, monkeypatch):
    seen = []

    def observe(project):
        records = files.listing(project, ROW['id'], '2026-11-25')['documents']
        seen.append((project, journal._HELD_IDENTITY_LOCK.get(), len(records)))

    monkeypatch.setattr(events, '_handler', events._handler)
    monkeypatch.setattr(events, '_handler_pid', events._handler_pid)
    events.install(observe)
    with journal.namespace('Fixture'):
        _, rejected = stage(book(G29=44))
        with pytest.raises(disk.DiskSourceProblem):
            disk.apply('Fixture', rejected['stage_token'])
        _, staged = stage(book())
        token = staged['stage_token']
        assert seen == []
        assert disk.apply('Fixture', token)['entries'][0]['status'] == 'imported'
        assert seen == [('Fixture', None, 1)]
        assert disk.apply('Fixture', token)['entries'][0]['status'] == 'already'
        assert seen == [('Fixture', None, 1)]
