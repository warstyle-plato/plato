"""A human-reviewed replacement is one atomic same-group journal transition."""
from __future__ import annotations

import copy
import json
import os
import stat
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

import developaid_contract_correction as correction
import developaid_contract_identity as identity
import developaid_contract_identity_store as journal
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from test_contract_source_correction import pair, PROJECT, CUT, confirm, selection
from test_contracts_from_cumulative_headers import ks
from test_monitor_cumulative_ledgers import archive


def reviewed(pair, prior, **changes):
    checked, values = selection(pair)
    values.update(supersedes_decision_id=prior['event_id'], **changes)
    preview = correction.preview(PROJECT, checked['raw_ids'], CUT, **values)
    arguments = dict(expected_revision=checked['revision'], expected_decision_head=checked['decision_head'],
        inventory_sha256=checked['inventory_sha256'], preview_sha256=preview['preview_sha256'],
        source_tokens=[m['source_token'] for m in checked['source_versions']],
        note='The current native sources were checked again.', actor='a'*64, **values)
    return checked, preview, arguments


def replace(pair, prior, **changes):
    checked, _, arguments = reviewed(pair, prior, **changes)
    return correction.confirm(PROJECT, checked['raw_ids'], CUT, **arguments)


def test_inventory_and_preview_preserve_saved_choices_without_writing(pair):
    first = confirm(pair)
    original = (pair['root']/journal.LOG).read_bytes()
    checked, preview, _ = reviewed(pair, first)
    active = checked['active_source_correction']
    assert active['decision_id'] == first['event_id']
    assert active['canonical_source_token'] in {m['source_token'] for m in checked['source_versions']}
    assert active['roles']['execution_raw_id'] == pair['old']
    assert active['selected_values']['price']['amount'] == 1500
    assert active['selected_values']['execution']['completed'] == 400
    assert 'amount_documents' not in active['selected_values']['price']
    assert 'reported_performance_sources' not in active['selected_values']['execution']
    assert 'не подтверждает' in active['history_note']
    assert preview['preview']['supersedes_decision_id'] == first['event_id']
    assert preview['preview']['selected_summary']['price']['amount'] == 1500
    assert preview['preview']['selected_summary']['execution']['completed'] == 400
    assert (pair['root']/journal.LOG).read_bytes() == original


def test_same_group_refresh_preserves_old_prefix_and_native_operands(pair):
    first = confirm(pair)
    path = pair['root']/journal.LOG
    original = path.read_bytes()
    before = contracts.build(PROJECT, CUT, include_history=False)
    historical = contracts.build(PROJECT, '2026-11-06', include_history=False)
    saved = replace(pair, first)
    state = journal.load(PROJECT)
    assert saved['revision'] == 3 and saved['superseded_decision_id'] == first['event_id']
    assert saved['action'] == 'correct_sources' and saved['financial_acceptance'] is False
    assert [event['action'] for event in state['events']] == ['correct_sources', 'revoke', 'correct_sources']
    assert state['events'][1]['payload']['decision_id'] == first['event_id']
    assert state['events'][1]['event_id'] == saved['revoke_event_id']
    assert [event['event_id'] for event in state['active']] == [saved['event_id']]
    assert path.read_bytes().startswith(original)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    after = contracts.build(PROJECT, CUT, include_history=False)
    assert contracts.raw_rows(after) == contracts.raw_rows(before)
    for field in ('amount', 'amount_basis', 'completed', 'completed_basis', 'completion_ratio', 'remaining'):
        assert after['rows'][0][field] == before['rows'][0][field]
    assert after['rows'][0]['source_correction']['fresh'] is True
    assert contracts.build(PROJECT, '2026-11-06', include_history=False)['rows'] == historical['rows']


def test_refresh_can_explicitly_choose_unknown_price_without_zero_fallback(pair):
    first = confirm(pair)
    replace(pair, first, price_token=None)
    row, = contracts.build(PROJECT, CUT, include_history=False)['rows']
    assert row['amount'] is None and row['completion_ratio'] is None and row['remaining'] is None
    assert row['completed'] == 400


def test_missing_supersedes_does_not_implicitly_replace_legacy_decision(pair):
    first = confirm(pair)
    old = (pair['root']/journal.LOG).read_bytes()
    with pytest.raises(journal.IdentityProblem, match='пересекаются') as error:
        confirm(pair)
    assert error.value.status == 503
    assert (pair['root']/journal.LOG).read_bytes() == old
    assert journal.load(PROJECT)['active'][0]['event_id'] == first['event_id']


@pytest.mark.parametrize('field,value', [
    ('expected_revision', 0), ('expected_decision_head', 'e'*64),
    ('inventory_sha256', 'e'*64), ('preview_sha256', 'e'*64),
    ('source_tokens', []), ('supersedes_decision_id', 'e'*64)])
def test_all_preview_revision_and_source_checks_remain_required(pair, field, value):
    first = confirm(pair)
    checked, _, arguments = reviewed(pair, first)
    old = (pair['root']/journal.LOG).read_bytes()
    with pytest.raises(journal.IdentityProblem) as error:
        correction.confirm(PROJECT, checked['raw_ids'], CUT, **{**arguments, field: value})
    assert error.value.status == 409
    assert (pair['root']/journal.LOG).read_bytes() == old


def test_replacement_id_is_pinned_in_preview_not_inferred_at_save(pair):
    first = confirm(pair)
    checked, values = selection(pair)
    plain = correction.preview(PROJECT, checked['raw_ids'], CUT, **values)
    _, replacement, arguments = reviewed(pair, first)
    assert plain['preview_sha256'] != replacement['preview_sha256']
    with pytest.raises(journal.IdentityProblem, match='изменились'):
        correction.confirm(PROJECT, checked['raw_ids'], CUT,
            **{**arguments, 'preview_sha256': plain['preview_sha256']})
    assert journal.load(PROJECT)['revision'] == 1


def test_revoked_target_and_partial_member_overlap_are_rejected(pair):
    first = confirm(pair)
    ledgers.store_archive(PROJECT, archive([('Other.xlsx', ks(number='OTHER'))]), CUT, 'other.zip')
    raw = correction._raw_register(PROJECT, CUT)
    third = next(row for row in raw['rows'] if row['id'] not in {pair['old'], pair['new']})
    ids = [pair['old'], third['id']]
    checked = correction.inventory(PROJECT, ids, CUT)
    assert checked['active_source_correction'] is None
    candidates = {c['raw_id']: c for c in checked['candidates']}
    values = dict(canonical_source_token=checked['source_versions'][0]['source_token'],
        execution_token=candidates[pair['old']]['execution_token'], price_token=None,
        documents_raw_id=pair['old'], supersedes_decision_id=first['event_id'])
    before = (pair['root']/journal.LOG).read_bytes()
    with pytest.raises(journal.IdentityProblem, match='подтверждение группы'):
        correction.preview(PROJECT, ids, CUT, **values)
    assert (pair['root']/journal.LOG).read_bytes() == before
    identity.revoke(PROJECT, expected_revision=1, decision_id=first['event_id'],
                    note='Explicit revocation.', actor='a'*64)
    _, original_values = selection(pair)
    with pytest.raises(journal.IdentityProblem, match='подтверждение группы'):
        correction.preview(PROJECT, [pair['old'], pair['new']], CUT,
            **original_values, supersedes_decision_id=first['event_id'])
    assert journal.load(PROJECT)['revision'] == 2


def test_native_source_change_after_review_invalidates_the_save(pair, monkeypatch):
    first = confirm(pair)
    checked, _, arguments = reviewed(pair, first)
    before = (pair['root']/journal.LOG).read_bytes()
    original = correction._raw_register
    def changed(*args):
        result = copy.deepcopy(original(*args))
        row = next(row for row in result['rows'] if row['id'] == pair['new'])
        row['amount'] = 9999
        return result
    monkeypatch.setattr(correction, '_raw_register', changed)
    with pytest.raises(journal.IdentityProblem):
        correction.confirm(PROJECT, checked['raw_ids'], CUT, **arguments)
    assert (pair['root']/journal.LOG).read_bytes() == before


@pytest.mark.parametrize('phase', ['create', 'write', 'file_fsync', 'replace'])
def test_precommit_storage_failure_preserves_entire_old_journal(pair, monkeypatch, phase):
    first = confirm(pair)
    checked, _, arguments = reviewed(pair, first)
    path = pair['root']/journal.LOG
    before = path.read_bytes()
    open_original, fsync_original, fdopen_original = journal.os.open, journal.os.fsync, journal.os.fdopen
    if phase == 'create':
        def fail_open(name, *args, **kwargs):
            if str(name).startswith('.'+journal.LOG+'.'):
                raise OSError('synthetic temporary failure')
            return open_original(name, *args, **kwargs)
        monkeypatch.setattr(journal.os, 'open', fail_open)
    elif phase == 'write':
        class ShortWriter:
            def __init__(self, target): self.target = target
            def __enter__(self): return self
            def __exit__(self, *args): return self.target.__exit__(*args)
            def fileno(self): return self.target.fileno()
            def write(self, data): return self.target.write(data[:-1])
        def short_write(fd, mode, *args, **kwargs):
            target = fdopen_original(fd, mode, *args, **kwargs)
            return ShortWriter(target) if mode == 'wb' else target
        monkeypatch.setattr(journal.os, 'fdopen', short_write)
    elif phase == 'file_fsync':
        def fail_fsync(fd):
            if stat.S_ISREG(os.fstat(fd).st_mode): raise OSError('synthetic file sync failure')
            return fsync_original(fd)
        monkeypatch.setattr(journal.os, 'fsync', fail_fsync)
    else:
        monkeypatch.setattr(journal.os, 'replace', lambda *args, **kwargs: (_ for _ in ()).throw(OSError('synthetic replace failure')))
    with pytest.raises(journal.IdentityProblem):
        correction.confirm(PROJECT, checked['raw_ids'], CUT, **arguments)
    assert path.read_bytes() == before
    assert journal.decode_log(PROJECT, path.read_bytes())['revision'] == 1
    assert not list(pair['root'].glob('.'+journal.LOG+'.*.tmp'))


def test_aftercommit_durability_error_is_explicit_and_never_rolls_back(pair, monkeypatch):
    first = confirm(pair)
    checked, _, arguments = reviewed(pair, first)
    path = pair['root']/journal.LOG
    before = path.read_bytes()
    fsync_original = journal.os.fsync
    def fail_directory_sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode): raise OSError('synthetic directory sync failure')
        return fsync_original(fd)
    monkeypatch.setattr(journal.os, 'fsync', fail_directory_sync)
    with pytest.raises(journal.IdentityProblem, match='могло сохраниться целиком'):
        correction.confirm(PROJECT, checked['raw_ids'], CUT, **arguments)
    assert path.read_bytes().startswith(before)
    assert journal.load(PROJECT)['revision'] == 3
    assert len(journal.load(PROJECT)['active']) == 1
    with pytest.raises(journal.IdentityProblem):
        correction.confirm(PROJECT, checked['raw_ids'], CUT, **arguments)
    assert journal.load(PROJECT)['revision'] == 3


def test_two_current_previews_have_one_atomic_winner(pair):
    first = confirm(pair)
    checked, _, arguments = reviewed(pair, first)
    before = (pair['root']/journal.LOG).read_bytes()
    barrier = threading.Barrier(2)
    def save():
        barrier.wait(timeout=5)
        try:
            result = correction.confirm(PROJECT, checked['raw_ids'], CUT, **arguments)
            return ('saved', result['revision'])
        except journal.IdentityProblem as error:
            return ('rejected', error.status)
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _: save(), range(2)))
    assert sorted(outcomes) == [('rejected', 409), ('saved', 3)]
    assert (pair['root']/journal.LOG).read_bytes().startswith(before)
    assert journal.load(PROJECT)['revision'] == 3


def test_replacement_requires_native_stable_lock(pair):
    first = confirm(pair)
    event = journal.load(PROJECT)['active'][0]
    with journal.namespace(PROJECT), pytest.raises(journal.IdentityProblem, match='Блокировка'):
        journal.supersede_sources_locked(PROJECT, expected_revision=1, expected_head=first['event_id'],
            actor='a'*64, decision_id=first['event_id'], payload=event['payload'])
    assert journal.load(PROJECT)['revision'] == 1
