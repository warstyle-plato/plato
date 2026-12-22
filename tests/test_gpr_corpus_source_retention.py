"""Retain the actual accepted upload; parsed corpus JSON is not the source file."""
import hashlib
import json
import stat

import pytest

import developaid_gpr_corpus as corpus
import developaid_monitor as monitor
from test_gpr_corpus_observations import workbook, upload, DEC
from test_monitor_cumulative_api import api, post
from test_readiness_date_only_projection import PROJECT, site
from test_gpr_fact_by_packages import _packages_book

def test_authenticated_corpus_upload_retains_exact_bytes_without_rebasing(api,site):
 client,_=api
 baseline={p.relative_to(site['root']).as_posix():p.read_bytes()
           for p in (site['root']/'baseline').rglob('*') if p.is_file()}
 weekly=site['root']/'schedule_fact'/(DEC+'.xlsx')
 weekly.parent.mkdir(exist_ok=True)
 weekly_bytes=_packages_book();weekly.write_bytes(weekly_bytes)
 raw=workbook(site)
 result=upload(client,site,DEC,raw)
 folder=site['root']/'gpr_corpus'
 assert (folder/(DEC+'.xlsx')).read_bytes()==raw
 snapshot=folder/(DEC+'.json')
 saved=snapshot.read_bytes()
 assert json.loads(saved)['sha256']==hashlib.sha256(raw).hexdigest()
 assert result['archived_source_sha256']==hashlib.sha256(raw).hexdigest()
 assert baseline=={p.relative_to(site['root']).as_posix():p.read_bytes()
                   for p in (site['root']/'baseline').rglob('*') if p.is_file()}
 assert weekly.read_bytes()==weekly_bytes
 upload(client,site,DEC,raw)
 assert snapshot.read_bytes()==saved and (folder/(DEC+'.xlsx')).read_bytes()==raw
 assert stat.S_IMODE(folder.stat().st_mode)==0o700
 assert stat.S_IMODE((folder/(DEC+'.xlsx')).stat().st_mode)==0o600

@pytest.fixture
def incoming(site):
 raw=workbook(site)
 return raw,corpus.read(raw),site['root']/'gpr_corpus'

def test_future_upload_retains_source_without_approving_it(incoming):
 raw,parsed,folder=incoming
 day='2026-12-18'
 result=corpus.store(PROJECT,raw,day,parsed)
 assert (folder/(day+'.xlsx')).read_bytes()==raw
 assert result==dict(parsed,taken_at=day)
 assert not result['baseline_approved']
 assert (folder/(day+'.json')).read_bytes()==json.dumps(result,ensure_ascii=False,allow_nan=False).encode()

def test_incoming_digest_must_match_before_new_writes(incoming):
 raw,parsed,folder=incoming
 with pytest.raises(ValueError,match='отпечаток'):
  corpus.store(PROJECT,raw,DEC,dict(parsed,sha256='0'*64))
 assert not folder.exists()

def test_matching_current_upload_fills_only_missing_raw_and_preserves_old_json(incoming):
 raw,parsed,folder=incoming
 folder.mkdir(mode=0o700)
 previous=json.dumps(dict(parsed,taken_at=DEC),ensure_ascii=False,indent=2).encode()
 (folder/(DEC+'.json')).write_bytes(previous)
 result=corpus.store(PROJECT,raw,DEC,parsed)
 assert result==dict(parsed,taken_at=DEC)
 assert (folder/(DEC+'.json')).read_bytes()==previous
 assert (folder/(DEC+'.xlsx')).read_bytes()==raw

@pytest.mark.parametrize('failed_suffix',['.xlsx','.json'])
def test_failed_raw_or_json_publish_retries_without_overwriting_raw(incoming,monkeypatch,failed_suffix):
 import os
 from pathlib import Path
 raw,parsed,folder=incoming
 original=os.replace
 order=[]
 def fail(source,target):
  order.append(Path(target).suffix)
  if Path(target).suffix==failed_suffix:raise OSError('synthetic source publish failure')
  return original(source,target)
 with monkeypatch.context() as patch:
  patch.setattr(os,'replace',fail)
  with pytest.raises(OSError,match='synthetic'):corpus.store(PROJECT,raw,DEC,parsed)
 source=folder/(DEC+'.xlsx');snapshot=folder/(DEC+'.json')
 assert not snapshot.exists()
 assert source.exists()==(failed_suffix=='.json')
 assert order==(['.xlsx'] if failed_suffix=='.xlsx' else ['.xlsx','.json'])
 assert not list(folder.glob('.write-*'))
 inode=source.stat().st_ino if source.exists() else None
 if source.exists():
  different=raw+b'different synthetic upload'
  with pytest.raises(FileExistsError):corpus.store(PROJECT,different,DEC,corpus.read(different))
  assert source.read_bytes()==raw and not snapshot.exists()
 result=corpus.store(PROJECT,raw,DEC,parsed)
 assert source.read_bytes()==raw and result==dict(parsed,taken_at=DEC)
 if inode is not None:assert source.stat().st_ino==inode
 assert stat.S_IMODE(source.stat().st_mode)==0o600
 assert stat.S_IMODE(snapshot.stat().st_mode)==0o600

@pytest.mark.parametrize('existing',['json','raw'])
def test_conflicting_existing_file_is_not_overwritten_or_completed(incoming,existing):
 raw,parsed,folder=incoming
 folder.mkdir(mode=0o700)
 if existing=='json':
  (folder/(DEC+'.json')).write_text(json.dumps(dict(parsed,taken_at=DEC,sha256='f'*64)))
 else:(folder/(DEC+'.xlsx')).write_bytes(b'different stored source')
 before={p.name:p.read_bytes() for p in folder.iterdir()}
 with pytest.raises(FileExistsError):corpus.store(PROJECT,raw,DEC,parsed)
 assert {p.name:p.read_bytes() for p in folder.iterdir()}==before

@pytest.mark.parametrize('which',['snapshot','project','root','lock','json','raw'])
def test_symlink_paths_fail_without_touching_target(incoming,site,tmp_path,monkeypatch,which):
 raw,parsed,folder=incoming
 outside=tmp_path/'outside';outside.mkdir()
 marker=outside/'marker';marker.write_bytes(b'outside synthetic marker')
 if which=='snapshot':
  link=tmp_path/'linked-monitor';link.symlink_to(outside,target_is_directory=True)
  monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',link)
 elif which=='project':
  site['root'].rename(tmp_path/'preserved-project')
  site['root'].symlink_to(outside,target_is_directory=True)
 elif which=='root':folder.symlink_to(outside,target_is_directory=True)
 else:
  folder.mkdir(mode=0o700)
  name={ 'lock':'.lock','json':DEC+'.json','raw':DEC+'.xlsx'}[which]
  (folder/name).symlink_to(marker)
 with pytest.raises(ValueError):corpus.store(PROJECT,raw,DEC,parsed)
 assert list(outside.iterdir())==[marker]
 assert marker.read_bytes()==b'outside synthetic marker'
 if folder.is_dir() and not folder.is_symlink() and which not in ('snapshot','project'):
  assert sorted(p.name for p in folder.iterdir())==[name]

@pytest.mark.parametrize('name',['.lock',DEC+'.json',DEC+'.xlsx'])
def test_nonregular_file_paths_are_rejected_before_lock(incoming,name):
 raw,parsed,folder=incoming
 folder.mkdir(mode=0o700);(folder/name).mkdir()
 with pytest.raises(ValueError):corpus.store(PROJECT,raw,DEC,parsed)
 assert list(folder.iterdir())==[folder/name]

@pytest.mark.parametrize('day',['../2026-12-17','2026-02-30'])
def test_invalid_day_does_not_create_source_paths(incoming,day):
 raw,parsed,folder=incoming
 with pytest.raises(ValueError):corpus.store(PROJECT,raw,day,parsed)
 assert not folder.exists()

def test_concurrent_same_byte_retry_has_one_snapshot(incoming):
 from concurrent.futures import ThreadPoolExecutor
 raw,parsed,folder=incoming
 with ThreadPoolExecutor(max_workers=2) as pool:
  results=list(pool.map(lambda _:corpus.store(PROJECT,raw,DEC,parsed),range(2)))
 assert results==[dict(parsed,taken_at=DEC)]*2
 assert sorted(p.suffix for p in folder.iterdir() if p.name!='.lock')==['.json','.xlsx']
 assert (folder/(DEC+'.xlsx')).read_bytes()==raw

def test_invalid_access_does_not_retain_source(api,site):
 import base64
 client,_=api
 raw=workbook(site)
 reply=post(client,'schedule-fact',key='invalid',project=PROJECT,taken_at=DEC,
            content_base64=base64.b64encode(raw).decode(),
            expected_source_sha256=site['parent']['source_sha256'])
 assert reply.status_code in (401,403)
 assert not (site['root']/'gpr_corpus').exists()

def test_fifo_source_path_is_rejected_without_opening_it(incoming):
 import os
 raw,parsed,folder=incoming
 folder.mkdir(mode=0o700);path=folder/(DEC+'.xlsx');os.mkfifo(path)
 with pytest.raises(ValueError):corpus.store(PROJECT,raw,DEC,parsed)
 assert sorted(p.name for p in folder.iterdir())==[path.name]
