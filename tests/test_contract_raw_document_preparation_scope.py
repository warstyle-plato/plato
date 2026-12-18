"""Preparation covers the same raw/PDF families as consumers, using synthetic inputs."""
import copy
from types import SimpleNamespace

import pytest

import developaid_contract_documents as documents
import developaid_contract_fact as fact
import developaid_contract_files as files
import developaid_contract_identity as identity
import developaid_contract_identity_store as store
import developaid_contract_metadata_budget as metadata
import developaid_contract_ownership as ownership
import developaid_contract_parse_refresh as preparation
import developaid_contract_pdf_intake as intake
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
from tests.test_contract_logical_ownership import pair, PROJECT, CUT
from tests.test_contract_documents_are_read_from_their_tables import schedule_pdf
from tests.test_contract_pdf_intake import pdf, admit, PROJECT as PDF_PROJECT, CUT as PDF_CUT


def stale_raw(pair, monkeypatch, raw_id):
    row = next(row for row in pair['before']['rows'] if row['id'] == raw_id)
    with monkeypatch.context() as patch:
        patch.setattr(documents, 'READER_VERSION', 11)
        raw = schedule_pdf(title=(f"к Договору подряда № {row['contract']} от 01.01.2026",
                                  'График производства работ'))
        sha = files.store(PROJECT, row, 'synthetic-schedule.pdf', raw)['sha256']
    folder = pair['root']/'contract_documents'/raw_id
    return folder, sha, raw


def test_unconfirmed_raw_document_is_planned_and_native_refresh_preserves_sources(pair, monkeypatch):
    folder, sha, raw = stale_raw(pair, monkeypatch, pair['old'])
    original = (folder/(sha+'.pdf')).read_bytes()
    journal = store.load(PROJECT)
    assert not ownership.ReadContext(PROJECT, CUT).pairs
    reads, native = [], documents.read
    def observed(value):
        reads.append(value)
        return native(value)
    monkeypatch.setattr(documents, 'read', observed)
    plan = preparation.prepare(PROJECT, CUT)
    assert plan['remaining'] == 1 and plan['processed'] == 0 and reads == []
    assert [(d['raw_id'], d['document_sha256']) for d in plan['metadata_plan']['documents']] == [(pair['old'], sha)]
    refreshed = preparation.prepare(PROJECT, CUT, plan['guard'])
    assert refreshed['processed'] == 1 and refreshed['remaining'] == 0 and reads == [raw]
    assert files._stored(folder/(sha+'.json'))['reader'] == documents.READER_VERSION
    assert (folder/(sha+'.pdf')).read_bytes() == original and store.load(PROJECT) == journal
    # The unrelated raw owner is traversed before opening the other target card.
    register = contracts.build(PROJECT, CUT, include_history=False)
    target = next(row for row in register['rows'] if row['id'] == pair['new'])
    files.listing(PROJECT, target['id'], CUT, fact.acts(target))
    assert reads == [raw]
    assert [(r['id'], r['completed'], r['amount']) for r in register['rows']] == [
        (r['id'], r['completed'], r['amount']) for r in pair['before']['rows']]


def test_plan_and_selected_raw_refresh_preserve_missing_owner_folders(pair, monkeypatch):
    root = pair['root']/'contract_documents'
    assert not root.exists()
    plan = preparation.prepare(PROJECT, CUT)
    assert plan['done'] and not root.exists()
    folder, _, _ = stale_raw(pair, monkeypatch, pair['old'])
    missing = root/pair['new']
    assert not missing.exists()
    plan = preparation.prepare(PROJECT, CUT)
    assert not missing.exists()
    preparation.prepare(PROJECT, CUT, plan['guard'])
    assert folder.is_dir() and not missing.exists()


def test_folder_absence_drift_is_refused_without_document_publication(pair, monkeypatch):
    folder, sha, _ = stale_raw(pair, monkeypatch, pair['old'])
    before = (folder/(sha+'.json')).read_bytes()
    native = preparation._plan
    def changed(*args, **kwargs):
        value = native(*args, **kwargs)
        (pair['root']/'contract_documents'/pair['new']).mkdir()
        return value
    monkeypatch.setattr(preparation, '_plan', changed)
    with pytest.raises(preparation.PreparationChanged, match='изменились'):
        preparation.prepare(PROJECT, CUT)
    assert (folder/(sha+'.json')).read_bytes() == before


@pytest.fixture
def pdf_only(monkeypatch, tmp_path):
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'pdf-monitor')
    root = monitor._project_dir(PDF_PROJECT)
    (root/'estimate').mkdir()
    (root/'estimate'/'source.txt').write_text('Synthetic source')
    with monkeypatch.context() as patch:
        patch.setattr(documents, 'READER_VERSION', 11)
        raw, claims = pdf()
        _, saved = admit(raw, claims)
    return root, raw, claims, saved


def test_pdf_only_source_is_in_the_same_native_plan_and_keeps_unknown_money(pdf_only, monkeypatch):
    root, raw, claims, saved = pdf_only
    plan = preparation.prepare(PDF_PROJECT, PDF_CUT)
    assert plan['remaining'] == 1
    descriptor, = plan['metadata_plan']['documents']
    assert descriptor['raw_id'] == saved['contract_id'] and descriptor['document_sha256'] == claims['source_sha256']
    refreshed = preparation.prepare(PDF_PROJECT, PDF_CUT, plan['guard'])
    assert refreshed['processed'] == 1 and refreshed['done']
    row, = contracts.build(PDF_PROJECT, PDF_CUT, include_history=False)['rows']
    assert row['source_kind'] == 'contract_document'
    assert all(row[key] is None for key in ('amount', 'completed', 'remaining'))
    assert (root/'contract_documents'/saved['contract_id']/(claims['source_sha256']+'.pdf')).read_bytes() == raw


def test_registry_reads_use_existing_metadata_budget_and_never_open_pdf(pdf_only, monkeypatch):
    root, _, _, _ = pdf_only
    registry = root/intake.REGISTRY
    size = registry.stat().st_size
    totals = {'files': 0, 'bytes': 0, 'metadata_files': 0, 'metadata_bytes': 0}
    budget = metadata.MetadataBudget(totals)
    observed, native = [], store.read_bytes
    def read(path, *args, **kwargs):
        assert path.suffix != '.pdf'
        observed.append(path)
        return native(path, *args, **kwargs)
    monkeypatch.setattr(store, 'read_bytes', read)
    result = intake.metadata_sources(PDF_PROJECT, PDF_CUT, _read=budget.phase().read)
    assert result['registry']['bytes'] == size and registry in budget.paths
    assert budget.corpus_bytes == size and totals['metadata_bytes'] == size
    monkeypatch.setattr(identity, 'MAX_METADATA_BYTES', size-1)
    with pytest.raises(ownership.OwnershipProblem, match='Общий объём'):
        intake.metadata_sources(PDF_PROJECT, PDF_CUT, _read=metadata.MetadataBudget(
            {'files': 0, 'bytes': 0, 'metadata_files': 0, 'metadata_bytes': 0}).phase().read)


def test_pdf_alias_order_and_sequential_pdf_only_owners_share_one_family():
    legal = {'customer': 'ООО Заказчик', 'contractor': 'ООО Подрядчик',
             'contract': 'SYNTHETIC', 'contract_date': '2026-01-01'}
    def source(identifier, sha):
        return {'contract_id': identifier, 'source_sha256': sha, 'evidence': {'identity': legal}}
    first, second = source('b'*64, '1'*64), source('c'*64, '2'*64)
    families = contracts.document_families([{'id': 'a'*64, **legal}], [first, second, first])
    family, = families
    assert family['folder_ids'] == ['a'*64, 'b'*64, 'c'*64]
    assert family['document_source_ids'] == ['b'*64, 'c'*64]
    only, = contracts.document_families([], [first, second])
    assert only['owner_id'] == 'b'*64 and only['folder_ids'] == ['b'*64, 'c'*64]
    with pytest.raises(contracts.ContractProblem, match='нескольким'):
        contracts.document_families([{'id': 'a'*64, **legal}, {'id': 'd'*64, **legal}], [first])


def test_expanded_pair_members_count_toward_the_same_owner_limit(pair, monkeypatch):
    monkeypatch.setattr(identity, 'MAX_FILES', 2)
    context = SimpleNamespace(pairs={pair['old']: tuple(sorted([pair['old'], 'f'*64]))}, corrections=set())
    budget = metadata.MetadataBudget({'files': 0, 'bytes': 0, 'metadata_files': 0, 'metadata_bytes': 0})
    with pytest.raises(files.ContractFilesProblem, match='Число исходных карточек'):
        preparation._document_scope(PROJECT, CUT, context, budget.phase())


def test_pair_and_correction_validation_are_distinct_from_technical_raw_inventory(pair):
    with pytest.raises(identity.IdentityProblem, match='две разные'):
        identity.metadata_inventory(PROJECT, [pair['old']])
    with pytest.raises(identity.IdentityProblem):
        identity.raw_document_metadata_inventory(PROJECT, 'not-a-source-id')
    assert identity.correction_ids([pair['old']]) == [pair['old']]
    with pytest.raises(identity.IdentityProblem, match='восьми'):
        identity.correction_ids([f'{index:064x}' for index in range(9)])
    raw = identity.raw_document_metadata_inventory(PROJECT, pair['old'])
    assert [card['raw_id'] for card in raw['cards']] == [pair['old']]
    assert store.load(PROJECT)['revision'] == 0


def test_full_scope_seal_refuses_nonidentity_composition_drift_before_refresh(pair, monkeypatch):
    folder, sha, _ = stale_raw(pair, monkeypatch, pair['old'])
    plan = preparation.prepare(PROJECT, CUT)
    before = (folder/(sha+'.json')).read_bytes()
    native, count = contracts._composition, []
    def changed(*args, **kwargs):
        result = native(*args, **kwargs)
        count.append(True)
        if len(count) > 1:
            result = copy.deepcopy(result)
            result['primary'][0]['synthetic_source_revision'] = 'changed'
        return result
    monkeypatch.setattr(contracts, '_composition', changed)
    with pytest.raises(preparation.PreparationChanged, match='до обновления'):
        preparation.prepare(PROJECT, CUT, plan['guard'])
    assert (folder/(sha+'.json')).read_bytes() == before


@pytest.mark.parametrize('outer', ['files', 'native_binding'])
def test_existing_directory_lock_reenters_genuine_outer_lock_without_releasing_it(pair, outer):
    folder = pair['root']/'contract_documents'/pair['old']
    outer_lock = (files._locked(folder) if outer == 'files'
                  else identity._binding_locks(PROJECT, [pair['old'], pair['new']]))
    with outer_lock:
        expected = preparation._folder_roster(PROJECT, {pair['old']})[2]
        old_files = set(files._held.__dict__.get('folders', set()))
        old_native = store._HELD_NATIVE_LOCKS.get()
        with preparation._locked_existing(folder, expected):
            assert files._held.__dict__.get('folders', set()) == old_files
            assert store._HELD_NATIVE_LOCKS.get() == old_native
        assert files._held.__dict__.get('folders', set()) == old_files
        assert store._HELD_NATIVE_LOCKS.get() == old_native
