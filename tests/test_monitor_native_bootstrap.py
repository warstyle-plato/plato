"""Native isolated business-state sources, never a production financial seal."""
from __future__ import annotations

import base64
import asyncio
import contextlib
import copy
import fcntl
import hashlib
import os
import threading
import time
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


@pytest.mark.parametrize('extension', ['xls', 'xlsx'])
def test_spreadsheet_act_originals_are_exported_byte_exact_with_their_native_name_hash(saved, extension):
    raw = b'opaque-synthetic-spreadsheet-original-'+extension.encode()
    sha = hashlib.sha256(raw).hexdigest()
    folder = saved['root']/'contract_documents'/('a'*64)
    folder.mkdir(parents=True)
    (folder/(sha+'.'+extension)).write_bytes(raw)
    (folder/(sha+'.json')).write_text(json.dumps({'sha256':sha, 'original_format':extension}))
    catalog = capture().frame
    entry, = [item for item in catalog['files'] if item['path'].endswith('.'+extension)]
    assert entry['kind'] == 'document_original' and entry['name_sha256'] == sha
    retained = bytearray()
    for part in catalog['parts']:
        result = capture('part', expected_generation=catalog['generation'], part_index=part['index'])
        for fragment in result.frame['fragments']:
            if fragment['file_id'] == entry['id']:
                assert fragment['offset'] == len(retained)
                retained.extend(base64.b64decode(fragment['content_base64']))
    assert bytes(retained) == raw
    assert capture('finish', expected_generation=catalog['generation']).frame['financial_acceptance'] is False


def test_real_http_auth_and_frame_are_private(saved, monkeypatch):
    answer = http(saved)
    assert answer.status_code == 200, answer.text
    assert answer.json()['schema'] == bootstrap.SCHEMA
    assert answer.headers['cache-control'] == 'private, no-store'
    assert answer.headers['x-content-type-options'] == 'nosniff'
    monkeypatch.setattr(bootstrap, 'capture', lambda *a, **k: pytest.fail('private source lookup before current auth'))
    rejected = http(saved, key='wrong')
    assert rejected.status_code == 403 and KEY not in rejected.text


def source_files(root):
    return {str(path.relative_to(root)):path.read_bytes() for path in root.rglob('*')
            if path.is_file() and not path.is_symlink() and path.name!='.aliases.lock'}


def write_source(root,relative,data):
    path=root/relative
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data)
    return path


def test_whole_peer_history_reports_latest_sources_and_opaque_business_bytes_are_not_rewritten(saved,monkeypatch):
    root=saved['root']
    payloads={
      'contract_identity_decisions.jsonl':b'original native actor hash and immutable history\n',
      'contract_execution_book_choices.jsonl':b'original native book choice history\n',
      'cumulative_header_dates.json':b'{"original":"date evidence"}',
      'cumulative_terms.json':b'{"original":"deadline evidence"}',
      'contract_links.json':b'{"original":"work attribution"}',
      'contract_pdf_sources.json':b'{"original":"PDF intake registry"}',
      'contractors.json':b'{"names":[]}',
      'daily/2036-08-21.json':b'{"raw":"fictional report, not an empty production inference"}',
      'estimate/2037-01-01.xlsx':book(),
      'estimate/2037-01-01.json':b'{"taken_at":"2037-01-01"}',
      'retention/2037-01-02.xlsx':book(),
      'retention/2037-01-02.json':b'{"taken_at":"2037-01-02"}',
    }
    for peer in ('b'*64,'c'*64):
      pdf=b'%PDF-1.4 synthetic retained source '+peer.encode()
      sha=hashlib.sha256(pdf).hexdigest()
      payloads.update({f'contract_documents/{peer}/{sha}.pdf':pdf,
          f'contract_documents/{peer}/{sha}.json':b'{"removed_at":"2036-01-01","actor":"opaque-business-hash"}',
          f'contract_documents/{peer}/links.json':b'{"original":"RDS links"}',
          f'contract_documents/{peer}/gpr-events.json':b'{"original":"activation history"}'})
    for name,raw in payloads.items():write_source(root,name,raw)
    (root/'contract_documents'/('d'*64)).mkdir()
    before=source_files(root)
    import developaid_contract_identity_store as identity
    import developaid_monitor_contracts as contracts
    forbidden=[(monitor,n) for n in ('_aliases','_resolved_slug','_project_dir')]
    forbidden += [(identity,n) for n in ('namespace','_unbound_root')]
    forbidden += [(ledgers,n) for n in ('read_snapshot','snapshot_inventory','parse_archive','execution_roster_pin')]
    forbidden.append((contracts,'build'))
    for module,name in forbidden:
      monkeypatch.setattr(module,name,lambda *a,**k:pytest.fail('parser/financial resolver called by raw source export'))
    catalog=capture().frame
    assert {'path':'contract_documents/'+'d'*64,'present':True} in catalog['directories']
    paths={item['path'] for item in catalog['files']}
    assert set(payloads)<=paths and 'estimate/2037-01-01.xlsx' in paths
    assembled={item['id']:bytearray() for item in catalog['files']}
    for planned in catalog['parts']:
      part=capture('part',expected_generation=catalog['generation'],part_index=planned['index']).frame
      for piece in part['fragments']:
        raw=base64.b64decode(piece['content_base64'])
        assert hashlib.sha256(raw).hexdigest()==piece['sha256']
        assert len(assembled[piece['file_id']])==piece['offset']
        assembled[piece['file_id']].extend(raw)
    for item in catalog['files']:
      assert bytes(assembled[item['id']])==before[item['path']]
    assert source_files(root)==before


def test_removed_cumulative_original_and_manifest_are_copied_without_reactivation(saved):
    revision=ledgers.snapshot_inventory(PROJECT)['revision']
    ledgers.change_snapshot_activity(PROJECT,saved['id'],revision)
    before=source_files(saved['root'])
    catalog=capture().frame
    paths={row['path'] for row in catalog['files']}
    assert 'cumulative/'+saved['id']+'.zip' in paths
    assert 'cumulative/'+saved['id']+'.json' in paths
    for part in catalog['parts']:
      capture('part',expected_generation=catalog['generation'],part_index=part['index'])
    assert source_files(saved['root'])==before
    assert ledgers.snapshot_inventory(PROJECT)['snapshots'][0]['removed'] is True


@pytest.mark.parametrize('key',['','wrong','market-cabinet','claimed-team-key'])
def test_all_bad_keys_fail_before_source_module(saved,monkeypatch,key):
    monkeypatch.setattr(bootstrap,'capture',lambda *a,**k:pytest.fail('source lookup before native auth'))
    answer=http(saved,key=key,session='claimed-demo-or-bot-session')
    assert answer.status_code==403 and KEY not in answer.text
    assert answer.headers['cache-control']=='private, no-store'
    assert answer.headers['x-content-type-options']=='nosniff'


def test_header_current_admin_and_rotation_after_final_source_checks(saved,monkeypatch):
    body={'purpose':bootstrap.PURPOSE,'operation':'catalog','project':PROJECT}
    answer=saved['client'].post(PATH,json=body,headers={'X-Developaid-Admin-Key':KEY})
    assert answer.status_code==200
    native=bootstrap.capture
    def rotate(*args,**kwargs):
      value=native(*args,**kwargs)
      monkeypatch.setenv('DEVELOPAID_ADMIN_KEY','rotated-synthetic-key')
      return value
    monkeypatch.setattr(bootstrap,'capture',rotate)
    answer=http(saved)
    assert answer.status_code==403 and KEY not in answer.text and 'generation' not in answer.text


@pytest.mark.parametrize('field,value',[('path','/private/input'),('url','https://other.invalid/'),('cut','2036-08-19'),
 ('limit',999999999),('purpose','other'),('project',{}),('operation',[]),('part_index',False),
 ('expected_generation','a'*64),('key','x'*4097),('session','x'*4097)])
def test_strict_request_fields_are_generic_and_secret_free(saved,field,value):
    answer=http(saved,**{field:value})
    assert answer.status_code==422 and KEY not in answer.text
    assert answer.headers['cache-control']=='private, no-store'


@pytest.mark.parametrize('raw',[b'\xff',b'[]',b'{"key":"x","key":"y"}',b'{"number":NaN}'])
def test_malformed_ambiguous_or_non_object_request_never_echoes_raw_input(saved,raw):
    answer=saved['client'].post(PATH,content=raw,headers={'Content-Type':'application/json'})
    assert answer.status_code==422 and KEY not in answer.text
    assert answer.headers['x-content-type-options']=='nosniff'


def test_large_undeclared_chunk_is_rejected_before_copy_and_before_lookup(saved,monkeypatch):
    copied=[]
    class Observed(bytearray):
      def extend(self,chunk):copied.append(len(chunk));return super().extend(chunk)
    monkeypatch.setattr(core,'bytearray',Observed,raising=False)
    monkeypatch.setattr(bootstrap,'capture',lambda *a,**k:pytest.fail('oversized source lookup'))
    answer=saved['client'].post(PATH,content=iter([b'x'*(1024*1024)]))
    assert answer.status_code==413 and copied==[]


def test_exact_request_limit_and_closed_path_modes(saved):
    raw=json.dumps({'key':KEY,'project':PROJECT,'purpose':bootstrap.PURPOSE,'operation':'catalog'}).encode()
    raw+=b' '*(65536-len(raw))
    assert saved['client'].post(PATH,content=raw,headers={'Content-Type':'application/json'}).status_code==200
    assert saved['client'].post(PATH,content=raw+b' ').status_code==413
    assert saved['client'].get(PATH).status_code==405
    assert saved['client'].post(PATH+'/',content=raw,follow_redirects=False).status_code==404
    assert saved['client'].post(PATH+'?path=other',content=raw).status_code==422
    assert saved['client'].post(PATH,content=raw,headers={'Range':'bytes=0-1'}).status_code==416
    duplicated=saved['client'].post(PATH,content=raw,headers=[('X-Developaid-Admin-Key',KEY),('X-Developaid-Admin-Key',KEY)])
    assert duplicated.status_code==422


def test_source_exception_text_is_never_exposed(saved,monkeypatch,caplog):
    def fail(*args,**kwargs):raise ValueError(KEY+'/private/path')
    monkeypatch.setattr(bootstrap,'capture',fail)
    answer=http(saved)
    assert answer.status_code==503 and KEY not in answer.text and KEY not in caplog.text


def test_reflection_raw_alias_anchor_is_refused_even_when_not_selected(saved):
    base=saved['root'].parent
    (base/'.aliases.json').write_text(json.dumps({'aliases':{},'metadata':KEY}))
    answer=http(saved)
    assert answer.status_code==503 and answer.json()['code']=='credential_reflection' and KEY not in answer.text


def test_credential_reflection_spanning_part_boundary_is_refused_by_raw_halo(saved):
    raw=b'x'*(bootstrap.MAX_PART_BYTES-10)+KEY.encode()+b'y'*100
    sha=hashlib.sha256(raw).hexdigest()
    write_source(saved['root'],'contract_documents/'+'a'*64+'/'+sha+'.pdf',raw)
    catalog=http(saved).json()
    assert len(catalog['parts'])==2
    for index in (0,1):
      answer=http(saved,'part',expected_generation=catalog['generation'],part_index=index)
      assert answer.status_code==503 and answer.json()['code']=='credential_reflection'
      assert KEY not in answer.text


def test_zero_and_interior_fragments_reconstruct_without_false_overflow(saved):
    data=b'Z'*(bootstrap.MAX_PART_BYTES+100000)
    sha=hashlib.sha256(data).hexdigest()
    write_source(saved['root'],'contract_documents/'+'a'*64+'/'+sha+'.pdf',data)
    write_source(saved['root'],'contract_documents/'+'a'*64+'/links.json',b'')
    catalog=capture().frame
    target=next(row for row in catalog['files'] if row.get('name_sha256')==sha)
    reconstructed=bytearray()
    for planned in catalog['parts']:
      value=capture('part',expected_generation=catalog['generation'],part_index=planned['index'])
      for fragment in value.frame['fragments']:
        if fragment['file_id']==target['id']:
          assert fragment['offset']==len(reconstructed)
          reconstructed.extend(base64.b64decode(fragment['content_base64']))
    assert reconstructed==data
    empty=next(row for row in catalog['files'] if row['path'].endswith('links.json'))
    assert empty['bytes']==0


@pytest.mark.parametrize('role,relative,cap',[
 ('identity','contract_identity_decisions.jsonl',1024*1024),
 ('book','contract_execution_book_choices.jsonl',1024*1024),
 ('headers','cumulative_header_dates.json',4*1024*1024),
 ('terms','cumulative_terms.json',4*1024*1024),
 ('registry','contract_pdf_sources.json',2*1024*1024),
 ('daily','daily/2036-08-21.json',4*1024*1024),
 ('rss','estimate/2036-08-21.xlsx',16*1024*1024),
 ('rss-meta','estimate/2036-08-21.json',65536),
 ('manifest','cumulative/2036-08-21-'+'f'*64+'.json',24*1024*1024),
 ('pdf','contract_documents/'+'a'*64+'/'+'b'*64+'.pdf',20*1024*1024),
 ('record','contract_documents/'+'a'*64+'/'+'b'*64+'.json',16*1024*1024),
 ('events','contract_documents/'+'a'*64+'/gpr-events.json',4*1024*1024),
])
@pytest.mark.parametrize('extra',[0,1])
def test_individual_metadata_source_caps_are_checked_without_parsing_or_payload_reads(saved,role,relative,cap,extra,monkeypatch):
    path=saved['root']/relative;path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('wb') as source:source.truncate(cap+extra)
    monkeypatch.setattr(os,'read',lambda *a:pytest.fail('catalog tried to read a business payload'))
    if extra:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413
    else:assert capture().frame['totals']['files']>=3


@pytest.mark.parametrize('name,cap,payload',[('.aliases.json',65536,b'{"aliases":{}}'),
 ('.snapshot-activity.json',262144,b'{"schema":1,"events":[]}')])
@pytest.mark.parametrize('extra',[0,1])
def test_anchor_caps_use_real_native_activity_validator(saved,name,cap,payload,extra):
    parent=saved['root'].parent if name=='.aliases.json' else saved['root']/'cumulative'
    (parent/name).write_bytes(payload+b' '*(cap+extra-len(payload)))
    if extra:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413
    else:assert capture().frame['operation']=='catalog'


@pytest.mark.parametrize('extra',[0,1])
def test_every_scandir_name_counts_toward_bounded4096_walk(saved,extra):
    current=1+len(list((saved['root']/'cumulative').iterdir()))
    for index in range(bootstrap.MAX_ENTRIES+extra-current):(saved['root']/f'ignored-{index}.txt').touch()
    if extra:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413
    else:assert capture().frame['totals']['files']==2


@pytest.mark.parametrize('extra',[0,1])
def test_2048_source_files_cap_is_enforced_before_materializing_full_content(saved,extra):
    folder=saved['root']/'contract_documents'/('d'*64);folder.mkdir(parents=True)
    for index in range(bootstrap.MAX_FILES-2+extra):(folder/(f'{index:064x}'+'.json')).write_bytes(b'{}')
    if extra:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413
    else:assert capture().frame['totals']['files']==bootstrap.MAX_FILES


@pytest.mark.parametrize('extra',[0,1])
def test_peer_directory_and_native_manifest_stem_caps(saved,extra):
    peers=saved['root']/'contract_documents';peers.mkdir()
    for index in range(bootstrap.MAX_PEERS+extra):(peers/f'{index:064x}').mkdir()
    if extra:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413
    else:assert len([x for x in capture().frame['directories'] if x['path'].startswith('contract_documents/')])==bootstrap.MAX_PEERS


@pytest.mark.parametrize('extra',[0,1])
def test_32_33_manifest_stems_count_without_manifest_json_decoding(saved,extra):
    for index in range(bootstrap.MAX_MANIFESTS-1+extra):
      write_source(saved['root'],'cumulative/2036-08-21-'+f'{index:064x}'+'.json',b'opaque native stored bytes')
    if extra:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413
    else:assert capture().frame['totals']['files']==33


@pytest.mark.parametrize('target_bytes',[256*1024*1024+1,512*1024*1024,512*1024*1024+1])
def test_whole512MiB_logical_boundary_is_metadata_only_and_never_silent_partial(saved,target_bytes,monkeypatch):
    initial=sum(path.stat().st_size for path in (saved['root']/'cumulative').iterdir())
    manifest_bytes=24*1024*1024
    count=(target_bytes-initial)//manifest_bytes
    assert count<bootstrap.MAX_MANIFESTS
    for index in range(count):
      path=saved['root']/'cumulative'/('2036-08-21-'+f'{index:064x}'+'.json')
      with path.open('wb') as source:source.truncate(manifest_bytes)
    leftover=target_bytes-initial-count*manifest_bytes
    assert 0<=leftover<=20*1024*1024  # Every file still fits its original cap.
    path=saved['root']/'contract_documents'/('e'*64)/('f'*64+'.pdf');path.parent.mkdir(parents=True)
    with path.open('wb') as source:source.truncate(leftover)
    monkeypatch.setattr(os,'read',lambda *a:pytest.fail('whole catalog hashed source files'))
    if target_bytes>512*1024*1024:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==413 and failure.value.code=='resource_limit'
      measured=capture('fit').frame
      assert measured['metadata_complete'] is True and measured['fits_current_export'] is False
      assert {'metric':'total_bytes','kind':None,'cap':512*1024*1024,'observed':target_bytes,'lower_bound':False} in measured['violations']
      assert sum(row['over_file_cap_count'] for row in measured['kinds'])==0
    else:
      observed=capture()
      assert observed.frame['totals']['logical_bytes']==target_bytes
      assert len(observed.frame['parts'])<=128
      bootstrap.encode(observed)  # Catalog serializer uses the same aggregate budget.
      assert capture('fit').frame['fits_current_export'] is True


@pytest.mark.parametrize('encoding',['utf-16','utf-32','utf-8-sig'])
def test_alias_non_native_encoding_and_bom_are_rejected_without_changing69(saved,encoding):
    (saved['root'].parent/'.aliases.json').write_bytes('{"aliases":{}}'.encode(encoding))
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


def test_actual_parallel_http_request_cannot_capture_while_first_encodes(saved,monkeypatch):
    entered,release=threading.Event(),threading.Event()
    native=bootstrap.encode
    def paused(value, **kwargs):
      entered.set()
      assert release.wait(5)
      return native(value, **kwargs)
    monkeypatch.setattr(bootstrap,'encode',paused)
    results=[]
    thread=threading.Thread(target=lambda:results.append(http(saved)))
    thread.start()
    try:
      assert entered.wait(5)
      second=http(saved)
      assert second.status_code==409 and second.json()['code']=='source_busy'
    finally:
      release.set();thread.join(5)
    assert not thread.is_alive() and results[0].status_code==200
    assert http(saved).status_code==200


@pytest.mark.parametrize('cancel',[False,True])
def test_native_asgi_lease_survives_real_response_send_and_releases_on_cancel(saved,cancel):
    raw=json.dumps({'key':KEY,'project':PROJECT,'purpose':bootstrap.PURPOSE,'operation':'catalog'}).encode()
    async def exercise():
      blocked,release=asyncio.Event(),asyncio.Event()
      def scope():
        return {'type':'http','asgi':{'version':'3.0','spec_version':'2.4'},'http_version':'1.1','scheme':'http',
          'method':'POST','path':PATH,'raw_path':PATH.encode(),'query_string':b'','root_path':'',
          'headers':[(b'content-type',b'application/json'),(b'content-length',str(len(raw)).encode())],
          'client':('127.0.0.1',18820),'server':('testserver',80),'state':{}}
      def receiver():
        first=True
        async def receive():
          nonlocal first
          if first:first=False;return {'type':'http.request','body':raw,'more_body':False}
          await asyncio.Event().wait()
        return receive
      async def send_first(message):
        if message['type']=='http.response.body' and message.get('body'):
          blocked.set();await release.wait()
      first=asyncio.create_task(core.app(scope(),receiver(),send_first))
      try:
        await asyncio.wait_for(blocked.wait(),5)
        acquired=bootstrap._SLOT.acquire(blocking=False)
        if acquired:bootstrap._SLOT.release()
        assert not acquired,'admission released before actual response send completed'
        messages=[]
        async def send_second(message):messages.append(message)
        await asyncio.wait_for(core.app(scope(),receiver(),send_second),5)
        assert next(x['status'] for x in messages if x['type']=='http.response.start')==409
      finally:
        if cancel:first.cancel()
        else:release.set()
        try:await asyncio.wait_for(first,5)
        except asyncio.CancelledError:
          assert cancel
      assert bootstrap._SLOT.acquire(blocking=False)
      bootstrap._SLOT.release()
    asyncio.run(exercise())


@pytest.mark.parametrize('mutation',['peer-file','zip','activity','alias','root-aba','documents-aba','peer-aba','base-config'])
def test_mutations_after_last_content_read_are_rejected_by_final_complete_walk(saved,monkeypatch,mutation):
    peer=saved['root']/'contract_documents'/('c'*64);peer.mkdir(parents=True)
    target=peer/('d'*64+'.json');target.write_bytes(b'initial peer source')
    (saved['root'].parent/'.aliases.json').write_bytes(b'{"aliases":{}}')
    activity=saved['root']/'cumulative'/'.snapshot-activity.json'
    activity.write_bytes(b'{"schema":1,"events":[]}')
    native=bootstrap._Locator.final_aliases
    def late(locator):
      value=native(locator)
      if mutation=='peer-file':target.write_bytes(b'changed peer source')
      elif mutation=='zip':
        path=saved['root']/'cumulative'/(saved['id']+'.zip');raw=path.read_bytes();path.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
      elif mutation=='activity':
        activity.write_text(json.dumps({'schema':1,'events':[{'revision':1,'snapshot_id':saved['id'],'action':'remove','recorded_at':'2036-08-19T00:00:00+00:00'}]}))
      elif mutation=='alias':
        path=saved['root'].parent/'.aliases.json';path.write_bytes(b'{"aliases":{ }}')
      elif mutation=='base-config':monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',saved['root'].parent.with_name('other-base'))
      else:
        path={'root-aba':saved['root'],'documents-aba':peer.parent,'peer-aba':peer}[mutation]
        moved=path.with_name(path.name+'-moved');path.rename(moved);moved.rename(path)
      return value
    monkeypatch.setattr(bootstrap._Locator,'final_aliases',late)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==409


def test_between_part_and_finish_any_source_generation_change_is_not_a_resumable_capture(saved):
    catalog=capture().frame
    capture('part',expected_generation=catalog['generation'],part_index=0)
    write_source(saved['root'],'daily/2036-08-21.json',b'{"genuine_new_source":"observed"}')
    with pytest.raises(bootstrap.BootstrapProblem) as failure:
      capture('finish',expected_generation=catalog['generation'])
    assert failure.value.status==409


@pytest.mark.parametrize('kind',['symlink','hardlink','fifo'])
@pytest.mark.parametrize('relative',['contract_identity_decisions.jsonl','contract_documents/'+'a'*64+'/'+'b'*64+'.json',
                                     'contract_documents/'+'a'*64+'/'+'b'*64+'.pdf'])
def test_selected_source_files_refuse_indirection_shared_inode_and_nonregular_types(saved,relative,kind):
    outside=saved['root'].parent/'external';outside.write_bytes(b'not a selected source')
    target=saved['root']/relative;target.parent.mkdir(parents=True,exist_ok=True)
    if kind=='symlink':target.symlink_to(outside)
    elif kind=='hardlink':os.link(outside,target)
    else:os.mkfifo(target)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


@pytest.mark.parametrize('family',['daily','estimate','retention','contract_documents','cumulative'])
def test_selected_source_directories_never_follow_symlinks(saved,family):
    target=saved['root']/family
    if target.exists():target.rename(saved['root']/(family+'-real'))
    external=saved['root'].parent/'external-dir';external.mkdir()
    target.symlink_to(external,target_is_directory=True)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


@pytest.mark.parametrize('family,name',[('daily','bad.json'),('estimate','bad.xlsx'),('retention','bad.xlsx'),('cumulative','bad.json')])
def test_unknown_native_reader_eligible_filenames_are_explicit_blockers(saved,family,name):
    write_source(saved['root'],family+'/'+name,b'never interpreted')
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==409 and failure.value.code=='unsupported_source_name'


def test_excluded_auth_jobs_weekly_and_unrelated_sources_are_never_opened(saved,monkeypatch):
    for relative in ['auth.json','.owner-signing-key','weekly/settings.json','.cumulative_jobs/result.json',
                     'baseline/finance.xlsx','sales/2036-08-21.json','legal/original.pdf']:
      write_source(saved['root'],relative,b'NEVER_EXPORT_THIS_SENTINEL')
    native=os.open
    forbidden={'auth.json','.owner-signing-key','weekly','.cumulative_jobs','baseline','sales','legal'}
    def guarded(path,*args,**kwargs):
      assert str(path) not in forbidden,'entered a non-business-source tree'
      return native(path,*args,**kwargs)
    monkeypatch.setattr(os,'open',guarded)
    catalog=capture().frame
    assert all('NEVER_EXPORT' not in str(row) for row in catalog['files'])
    assert {row['kind'] for row in catalog['files']}=={'cumulative_manifest','cumulative_original'}


def test_native_global_exclusive_lock_and_worker_slot_fail_immediately(saved):
    path=saved['root'].parent/'.aliases.lock'
    with path.open('a+b') as held:
      fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
      started=time.monotonic()
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==409 and time.monotonic()-started<1
    assert bootstrap._SLOT.acquire(blocking=False)
    try:
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==409
    finally:bootstrap._SLOT.release()
    assert capture().frame['operation']=='catalog'


@pytest.mark.parametrize('selected',['Destination','space segment','.hidden',123,True,None,['x'],{'x':1}])
def test_valid_native_one_hop_alias_conversion_and_cache_are_equivalent(saved,monkeypatch,selected):
    base=saved['root'].parent;source=monitor._slug(PROJECT)
    (base/'.aliases.json').write_text(json.dumps({'aliases':{source:selected,str(selected):'Never-follow-second-hop'},'metadata':{'extra':True}}))
    saved['root'].rename(base/str(selected))
    monkeypatch.setattr(monitor,'_ALIAS_CACHE',{'key':None,'map':{}})
    assert monitor._resolved_slug(PROJECT)==str(selected)
    cache=copy.deepcopy(monitor._ALIAS_CACHE)
    value=capture().frame
    assert value['namespace']==str(selected) and monitor._ALIAS_CACHE==cache


@pytest.mark.parametrize('mode',['matching','contradictory','stale','absent'])
def test_cached_alias_content_never_overrides_current_bounded_bytes(saved,monkeypatch,mode):
    path=saved['root'].parent/'.aliases.json';path.write_text('{"aliases":{}}')
    info=path.stat();key=(str(path),info.st_mtime_ns,info.st_size)
    if mode=='stale':key=('older-file',0,0)
    source=monitor._slug(PROJECT)
    monkeypatch.setattr(monitor,'_ALIAS_CACHE',{'key':key,'map':{source:source if mode=='matching' else 'Wrong'}})
    if mode=='absent':path.unlink()
    if mode=='contradictory':
      with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
      assert failure.value.status==409
    else:assert capture().frame['namespace']==source


@pytest.mark.parametrize('raw',[b'[]',b'{"aliases":[]}',b'{"aliases":null}',b'{"aliases":{},"aliases":{}}',b'{"aliases":{"x":NaN}}'])
def test_malformed_or_ambiguous_alias_bytes_have_no_unbounded_native_fallback(saved,raw):
    (saved['root'].parent/'.aliases.json').write_bytes(raw)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


@pytest.mark.parametrize('selected',['','.','..','../outside','/absolute','other/child','other\\child','\x00'])
def test_unsafe_selected_alias_never_opens_a_different_namespace(saved,selected):
    (saved['root'].parent/'.aliases.json').write_text(json.dumps({'aliases':{monitor._slug(PROJECT):selected}}))
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


def test_real_native_activity_descriptor_path_and_absence_are_single_authority(saved,monkeypatch):
    (saved['root']/'cumulative'/'.snapshot-activity.json').write_bytes(b'{"schema":1,"events":[]}')
    native=ledgers._activity;calls=[]
    def actual(path):
      calls.append(str(path));assert str(path).startswith('/proc/self/fd/')
      return native(path)
    monkeypatch.setattr(ledgers,'_activity',actual)
    capture()
    assert len(calls)==2


def test_absent_cumulative_uses_verified_native_equivalent_absence_without_suffix_traversal(api,monkeypatch):
    project=monitor._SNAPSHOT_DIR/monitor._slug(PROJECT);project.mkdir(parents=True)
    assert ledgers._activity(project/'cumulative')=={'schema':1,'events':[]}
    monkeypatch.setattr(ledgers,'_activity',lambda *a:pytest.fail('must not follow formerly absent mutable suffix'))
    assert {'path':'cumulative','present':False} in capture().frame['directories']
    assert not (project/'cumulative').exists()


def test_proc_unavailable_fails_closed_without_mutable_path_fallback(saved,monkeypatch):
    native=Path.stat
    def missing(path,*args,**kwargs):
      if str(path).startswith('/proc/self/fd/'):raise FileNotFoundError('synthetic missing procfd')
      return native(path,*args,**kwargs)
    monkeypatch.setattr(Path,'stat',missing)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


def test_native_activity_substitution_and_schema_errors_refuse_observation(saved,monkeypatch):
    path=saved['root']/'cumulative'/'.snapshot-activity.json';path.write_bytes(b'{"schema":1,"events":[]}')
    native=ledgers._activity
    def changing(root):
      path.write_bytes(b'{"schema":1,"events":[] }')
      return native(root)
    monkeypatch.setattr(ledgers,'_activity',changing)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==409
    monkeypatch.setattr(ledgers,'_activity',native)
    path.write_bytes(b'{"schema":2,"events":[]}')
    with pytest.raises(bootstrap.BootstrapProblem) as failure:capture()
    assert failure.value.status==503


def test_exact_two_metadata_walks_total_after_last_anchor_read(saved,monkeypatch):
    calls=[];native=bootstrap._Inventory.scan
    def counted(inventory,final=False):calls.append(final);return native(inventory,final)
    monkeypatch.setattr(bootstrap._Inventory,'scan',counted)
    capture()
    assert calls==[False,True]


def test_all_real_content_read_requests_match_inclusive_budget_and_no_hidden_manifest_hashes(saved,monkeypatch):
    (saved['root'].parent/'.aliases.json').write_text('{"aliases":{}}')
    (saved['root']/'cumulative'/'.snapshot-activity.json').write_bytes(b'{"schema":1,"events":[]}')
    catalog=capture().frame
    native_fdopen,native_read=os.fdopen,os.read
    read_sizes=[]
    class Meter:
      def __init__(self,source):self.source=source
      def __enter__(self):self.source.__enter__();return self
      def __exit__(self,*args):return self.source.__exit__(*args)
      def fileno(self):return self.source.fileno()
      def read(self,size=-1):
        assert size>0;read_sizes.append(size);return self.source.read(size)
    monkeypatch.setattr(os,'fdopen',lambda *a,**k:Meter(native_fdopen(*a,**k)))
    def read(descriptor,size):read_sizes.append(size);return native_read(descriptor,size)
    monkeypatch.setattr(os,'read',read)
    value=capture('part',expected_generation=catalog['generation'],part_index=0)
    assert sum(read_sizes)==value.reserved_content_io<=bootstrap.MAX_PART_IO
    assert read_sizes.count(65537)==2 and read_sizes.count(262145)==4
    assert all(size<=bootstrap.MAX_PART_BYTES+2*bootstrap.HALO+1 for size in read_sizes)


def test_part_read_overflow_mutant_fails_and_kept_descriptors_close(saved,monkeypatch):
    catalog=capture().frame
    native=os.read
    def overflow(fd,size):return native(fd,size)+b'x'
    monkeypatch.setattr(os,'read',overflow)
    with pytest.raises(bootstrap.BootstrapProblem) as failure:
      capture('part',expected_generation=catalog['generation'],part_index=0)
    assert failure.value.status==409
    monkeypatch.setattr(os,'read',native)
    assert capture().frame['operation']=='catalog'


def test_frame_strings_unknown_fields_and_plan_gaps_are_rejected_before_serialization(saved,monkeypatch):
    observed=capture()
    variants=[]
    frame=copy.deepcopy(observed.frame);frame['files'][0]['kind']='x'*100000;variants.append(frame)
    frame=copy.deepcopy(observed.frame);frame['files'][0]['path']='x'*100000;variants.append(frame)
    frame=copy.deepcopy(observed.frame);frame['runtime']['commit']='x'*100000;variants.append(frame)
    frame=copy.deepcopy(observed.frame);frame['totals']['unknown']='x'*100000;variants.append(frame)
    frame=copy.deepcopy(observed.frame);frame['parts'][0]['fragments']=[];variants.append(frame)
    class ForbiddenEncoder:
      def __init__(self,*a,**k):pytest.fail('serialization began before frame bounds')
    monkeypatch.setattr(bootstrap.json,'JSONEncoder',ForbiddenEncoder)
    for frame in variants:
      with pytest.raises(bootstrap.BootstrapProblem):
        bootstrap.encode(bootstrap.Capture(frame,(),observed.response_limit,observed.reserved_content_io))



def test_cancelled_asgi_waiter_does_not_release_a_still_running_source_worker(saved,monkeypatch):
    entered,release=threading.Event(),threading.Event()
    native=bootstrap._capture
    def blocked(*args,**kwargs):
      entered.set();assert release.wait(5)
      return native(*args,**kwargs)
    monkeypatch.setattr(bootstrap,'_capture',blocked)
    raw=json.dumps({'key':KEY,'project':PROJECT,'purpose':bootstrap.PURPOSE,'operation':'catalog'}).encode()
    async def exercise():
      scope={'type':'http','asgi':{'version':'3.0','spec_version':'2.4'},'http_version':'1.1','scheme':'http',
        'method':'POST','path':PATH,'raw_path':PATH.encode(),'query_string':b'','root_path':'',
        'headers':[(b'content-type',b'application/json'),(b'content-length',str(len(raw)).encode())],
        'client':('127.0.0.1',18821),'server':('testserver',80),'state':{}}
      first=True
      async def receive():
        nonlocal first
        if first:first=False;return {'type':'http.request','body':raw,'more_body':False}
        await asyncio.Event().wait()
      async def send(message):pass
      task=asyncio.create_task(core.app(scope,receive,send))
      try:
        assert await asyncio.to_thread(entered.wait,3)
        task.cancel()
        await asyncio.sleep(0)
        acquired=bootstrap._SLOT.acquire(blocking=False)
        if acquired:bootstrap._SLOT.release()
        assert not acquired,'cancelled ASGI waiter released an active source worker'
      finally:
        release.set()
        try:await asyncio.wait_for(task,5)
        except asyncio.CancelledError:pass
      deadline=time.monotonic()+5
      while time.monotonic()<deadline:
        if bootstrap._SLOT.acquire(blocking=False):
          bootstrap._SLOT.release();break
        await asyncio.sleep(.01)
      else:pytest.fail('finished cancelled worker retained admission')
    asyncio.run(exercise())


@pytest.mark.parametrize('length',[4096,4097])
def test_current_header_character_bound_precedes_private_lookup(saved,monkeypatch,length):
    credential='X'*length
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY',credential)
    body={'project':PROJECT,'purpose':bootstrap.PURPOSE,'operation':'catalog'}
    if length>4096:
        monkeypatch.setattr(bootstrap,'capture',lambda *a,**k:pytest.fail('oversize header reached private source lookup'))
    answer=saved['client'].post(PATH,json=body,headers={'X-Developaid-Admin-Key':credential})
    assert answer.status_code==(200 if length==4096 else 422)
    assert credential not in answer.text
    assert answer.headers['cache-control']=='private, no-store'
    assert answer.headers['x-content-type-options']=='nosniff'



def test_effective_trimmed_auth_credential_is_checked_in_raw_anchors(saved):
    (saved['root'].parent/'.aliases.json').write_text(json.dumps({'aliases':{},'metadata':KEY}))
    answer=http(saved,key=' '+KEY+' ')
    assert answer.status_code==503 and answer.json()['code']=='credential_reflection'
    assert KEY not in answer.text


def test_json_escaped_dto_string_cannot_echo_current_credential(saved,monkeypatch):
    secret='synthetic-quoted-"-credential'
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY',secret)
    ledgers.store_archive(secret,archive([('Native.xlsx',book())]),'2036-08-19','Native.zip')
    answer=saved['client'].post(PATH,json={'key':secret,'project':secret,'purpose':bootstrap.PURPOSE,'operation':'catalog'})
    assert answer.status_code==503 and answer.json()['code']=='credential_reflection'
    assert secret not in answer.text
