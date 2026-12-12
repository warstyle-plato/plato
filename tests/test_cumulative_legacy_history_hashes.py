"""A legacy history hash needs exact immutable bytes, including removed history."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

import developaid_monitor as monitor
import developaid_monitor_ledgers as ledgers
from test_monitor_cumulative_ledgers import archive
from test_contracts_from_cumulative_headers import ks

PROJECT='Legacy archive evidence'


@pytest.fixture
def history(tmp_path,monkeypatch):
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    raw=archive([('original.xlsx',ks())])
    first=ledgers.store_archive(PROJECT,raw,'2026-11-06')
    root=ledgers._root(PROJECT)
    path=root/(first['snapshot_id']+'.json')
    body=json.loads(path.read_text())
    for file in body['files']:file.pop('sha256',None)
    path.write_text(json.dumps(body,ensure_ascii=False))
    return root,path,body,raw


def policy():
    return {'archive_revision':ledgers.snapshot_inventory(PROJECT)['revision']}


def incoming():
    return archive([('next.xlsx',ks(number='B-24'))])


def test_legacy_original_proves_seen_without_rewriting_history_or_financial_parse(history,monkeypatch):
    root,path,body,raw=history
    before={p.name:p.read_bytes() for p in root.iterdir() if p.suffix in {'.json','.zip'}}
    monkeypatch.setattr(ledgers,'_read_workbook',lambda *a,**kw:pytest.fail('History proof parsed financial workbook'))
    seen=ledgers._history_file_hashes(PROJECT,root,incoming())
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert seen=={hashlib.sha256(z.read('original.xlsx')).hexdigest()}
    assert all((root/name).read_bytes()==value for name,value in before.items())


def test_new_distinct_archive_commits_after_legacy_proof(history):
    root,path,body,_=history
    before=path.read_bytes()
    saved=ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())
    assert saved['snapshot_id'].startswith('2026-12-10-')
    assert path.read_bytes()==before and len(ledgers.list_snapshots(PROJECT))==2


def test_legacy_proof_works_inside_native_pinned_project_namespace(history):
    import developaid_contract_identity_store as identity
    _,path,_,_=history;before=path.read_bytes()
    with identity.namespace(PROJECT):
        assert ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())['snapshot_id']
    assert path.read_bytes()==before


@pytest.mark.parametrize('missing',[None,''])
def test_removed_legacy_original_still_blocks_same_book_under_new_name(history,missing):
    root,path,body,raw=history
    body['files'][0]['sha256']=missing;path.write_text(json.dumps(body))
    sid=body['snapshot_id']
    ledgers.change_snapshot_activity(PROJECT,sid,ledgers.snapshot_inventory(PROJECT)['revision'])
    before={p.name:p.read_bytes() for p in root.iterdir() if p.suffix in {'.json','.zip'}}
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        renamed=archive([('different-name.xlsx',z.read('original.xlsx'))])
    with pytest.raises(ledgers.LedgerConflict,match='среди исключённых'):
        ledgers.store_archive(PROJECT,renamed,'2026-12-10',source_policy=policy())
    assert ledgers.removed_snapshot_ids(PROJECT)=={sid}
    assert all((root/name).read_bytes()==value for name,value in before.items())


@pytest.mark.parametrize('fault',['missing','wrong_bytes','symlink'])
def test_unproved_original_fails_closed_before_commit(history,tmp_path,fault):
    root,path,body,_=history;original=path.with_suffix('.zip')
    if fault=='missing':original.unlink()
    elif fault=='wrong_bytes':original.write_bytes(incoming())
    else:
        other=tmp_path/'other.zip';other.write_bytes(original.read_bytes());original.unlink();original.symlink_to(other)
    with pytest.raises(ledgers.LedgerConflict,match='Оригинал исторической'):
        ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())
    assert not list(root.glob('2026-12-10-*.json'))


@pytest.mark.parametrize('sha',['not-a-sha','F'*64,' ','0',False,0,[]])
def test_invalid_explicit_sha_is_never_replaced_from_original(history,sha,monkeypatch):
    root,path,body,_=history;body['files'][0]['sha256']=sha;path.write_text(json.dumps(body))
    monkeypatch.setattr(ledgers,'_legacy_history_hashes',lambda *a:pytest.fail('Invalid explicit hash recovered'))
    with pytest.raises(ledgers.LedgerConflict,match='История исходных ведомостей не подтверждена'):
        ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())


@pytest.mark.parametrize('fault',['wrong_name','duplicate_record','missing_record'])
def test_filename_binding_must_cover_supported_members_exactly_and_uniquely(history,fault):
    root,path,body,_=history
    if fault=='wrong_name':body['files'][0]['filename']='other.xlsx'
    elif fault=='duplicate_record':body['files'].append(dict(body['files'][0]))
    else:
        # A missing entry cannot be repaired by assigning another member by order.
        body['files'].append({'filename':'nonexistent.xlsx','status':'parsed'})
    path.write_text(json.dumps(body))
    with pytest.raises(ledgers.LedgerConflict,match='не сопоставлены'):
        ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())


def test_valid_explicit_sha_conflicting_with_zip_is_not_accepted_during_legacy_proof(history):
    root,path,body,raw=history
    with zipfile.ZipFile(io.BytesIO(raw)) as z:payload=z.read('original.xlsx')
    changed=archive([('original.xlsx',payload),('second.xlsx',ks(number='C-36'))])
    digest=hashlib.sha256(changed).hexdigest();sid='2026-11-06-'+digest
    original_path=root/(sid+'.zip');manifest=root/(sid+'.json')
    original_path.write_bytes(changed);body.update(snapshot_id=sid,sha256=digest)
    body['files']=[{'filename':'original.xlsx','status':'parsed'},
                   {'filename':'second.xlsx','status':'parsed','sha256':'f'*64}]
    path.unlink();path.with_suffix('.zip').unlink();manifest.write_text(json.dumps(body))
    with pytest.raises(ledgers.LedgerConflict,match='не совпал с оригиналом'):
        ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())


def test_modern_history_does_not_open_old_original(history,monkeypatch):
    root,path,body,raw=history
    with zipfile.ZipFile(io.BytesIO(raw)) as z:body['files'][0]['sha256']=hashlib.sha256(z.read('original.xlsx')).hexdigest()
    path.write_text(json.dumps(body))
    monkeypatch.setattr(ledgers,'_legacy_history_hashes',lambda *a:pytest.fail('Modern original opened'))
    assert ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy=policy())['snapshot_id']


@pytest.mark.parametrize('field,limit',[('files',1),('unpacked',1),('bytes',1)])
def test_aggregate_incoming_and_history_bounds_stop_before_member_unpack(history,monkeypatch,field,limit):
    root,path,body,_=history
    caps={'files':'MAX_FILES','unpacked':'MAX_UNPACKED_BYTES','bytes':'MAX_ARCHIVE_BYTES'}
    # Call the read-only guard directly: incoming parsing is independently bounded.
    monkeypatch.setattr(ledgers,caps[field],limit)
    monkeypatch.setattr(ledgers,'_zip_members',lambda *a,**kw:pytest.fail('History unpacked after budget exhaustion'))
    with pytest.raises(ledgers.LedgerConflict):ledgers._history_file_hashes(PROJECT,root,incoming())


def test_stale_archive_revision_still_rejected_before_legacy_reads(history,monkeypatch):
    monkeypatch.setattr(ledgers,'_history_file_hashes',lambda *a:pytest.fail('History read before CAS'))
    with pytest.raises(ledgers.LedgerConflict,match='Состав снимков изменился'):
        ledgers.store_archive(PROJECT,incoming(),'2026-12-10',source_policy={'archive_revision':'f'*64})


def test_aggregate_member_budget_is_shared_across_legacy_originals(history,monkeypatch):
    root,_,_,_=history
    second=ledgers.store_archive(PROJECT,incoming(),'2026-11-07')
    path=root/(second['snapshot_id']+'.json');body=json.loads(path.read_text())
    for source in body['files']:source.pop('sha256',None)
    path.write_text(json.dumps(body))
    native=ledgers._zip_members;opened=[]
    def members(*args,**kw):
        opened.append(1)
        return native(*args,**kw)
    monkeypatch.setattr(ledgers,'MAX_FILES',2)
    monkeypatch.setattr(ledgers,'_zip_members',members)
    with pytest.raises(ledgers.LedgerConflict,match='предел проверки'):
        ledgers._history_file_hashes(PROJECT,root,incoming())
    assert len(opened)==1  # Incoming + first legacy use the full budget.


@pytest.mark.parametrize('which',['original','manifest'])
def test_history_change_after_member_read_is_rejected_by_final_pin(history,monkeypatch,which):
    root,path,body,_=history;native=ledgers._zip_members
    def members(*args,**kw):
        result=native(*args,**kw)
        target=path.with_suffix('.zip') if which=='original' else path
        target.write_bytes(target.read_bytes()+b' ')
        return result
    monkeypatch.setattr(ledgers,'_zip_members',members)
    with pytest.raises(ledgers.LedgerConflict,match='изменилась во время проверки'):
        ledgers._history_file_hashes(PROJECT,root,incoming())


def test_original_reader_existing_two_megabyte_cap_is_preserved(history,monkeypatch):
    import developaid_monitor_original_archive as original
    root,_,_,_=history
    monkeypatch.setattr(original,'MAX_ORIGINAL_BYTES',1)
    monkeypatch.setattr(ledgers,'_zip_members',lambda *a,**kw:pytest.fail('Oversize original unpacked'))
    with pytest.raises(ledgers.LedgerConflict,match='Оригинал исторической'):
        ledgers._history_file_hashes(PROJECT,root,incoming())


def test_native_zip_duplicate_member_policy_is_not_replaced_by_dictionary_lookup(history):
    root,path,body,raw=history
    with zipfile.ZipFile(io.BytesIO(raw)) as z:payload=z.read('original.xlsx')
    output=io.BytesIO()
    with zipfile.ZipFile(output,'w') as z:
        z.writestr('original.xlsx',payload)
        with pytest.warns(UserWarning,match='Duplicate name'):
            z.writestr('original.xlsx',payload)
    changed=output.getvalue();digest=hashlib.sha256(changed).hexdigest();sid='2026-11-06-'+digest
    (root/(sid+'.zip')).write_bytes(changed);body.update(snapshot_id=sid,sha256=digest)
    path.unlink();path.with_suffix('.zip').unlink();(root/(sid+'.json')).write_text(json.dumps(body))
    with pytest.raises(ledgers.LedgerProblem,match='повторяются имена'):
        ledgers._history_file_hashes(PROJECT,root,incoming())
