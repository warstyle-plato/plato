"""Current-key, bounded original bytes from genuine isolated native stores."""
from __future__ import annotations

import contextlib
import copy
import fcntl
import io
import json
import os
from pathlib import Path
import zipfile

import pytest

import developaid_contract_identity_store as identity
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
import developaid_monitor_original_archive as original
from test_monitor_cumulative_api import api, post, KEY, core  # noqa: F401
from test_monitor_cumulative_ledgers import archive, book

PROJECT = 'Учебные оригиналы'
DAY = '2036-08-19'
PATH = '/monitor/cumulative/original'


@pytest.fixture
def saved(api):
    raw = archive([('Synthetic.xlsx', book())])
    item = ledgers.store_archive(PROJECT, raw, DAY, 'Synthetic.zip')
    return {'client': api[0], 'base': monitor._SNAPSHOT_DIR,
            'root': ledgers._root(PROJECT), 'id': item['snapshot_id'], 'raw': raw}


def request(saved, **kwargs):
    payload = {'key': KEY, 'session': '', 'project': PROJECT, 'snapshot_id': saved['id']}
    payload.update(kwargs)
    return saved['client'].post(PATH, json=payload)


def private(response):
    assert response.headers['cache-control'] == 'private, no-store'
    assert response.headers['x-content-type-options'] == 'nosniff'
    return response


def file_bytes(base):
    return {str(p.relative_to(base)): p.read_bytes() for p in base.rglob('*')
            if p.is_file() and not p.is_symlink() and p.name != '.aliases.lock'}


def padded_zip(size):
    payload = book()
    def build(padding):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_STORED) as target:
            target.writestr('Synthetic.xlsx', payload)
            target.writestr('__MACOSX/padding.bin', b'x' * padding)
        return out.getvalue()
    empty = build(0)
    result = build(size - len(empty))
    assert len(result) == size
    return result


def test_current_admin_reads_the_exact_original_without_source_or_context_changes(saved, monkeypatch):
    before = file_bytes(saved['base'])
    cache = copy.deepcopy(monitor._ALIAS_CACHE)
    token = identity._NAMESPACE.set({'private_test_marker': 'unchanged'})
    forbidden = [(monitor, name) for name in ('_aliases', '_resolved_slug', '_project_dir')]
    forbidden += [(identity, name) for name in ('namespace', '_unbound_root')]
    forbidden += [(ledgers, name) for name in ('_root', 'snapshot_inventory', 'execution_roster_pin',
                                               'read_snapshot', 'verified_archive', 'parse_archive')]
    forbidden.append((contracts, 'build'))
    for module, name in forbidden:
        monkeypatch.setattr(module, name, lambda *a, **k: pytest.fail('unbounded resolver or parser invoked'))
    try:
        answer = private(request(saved))
        assert answer.status_code == 200 and answer.content == saved['raw']
        assert int(answer.headers['content-length']) == len(saved['raw'])
        assert answer.headers['content-type'] == 'application/zip'
        assert answer.headers['content-disposition'] == 'attachment; filename="'+saved['id']+'.zip"'
        assert identity._NAMESPACE.get() == {'private_test_marker': 'unchanged'}
    finally:
        identity._NAMESPACE.reset(token)
    assert file_bytes(saved['base']) == before and monitor._ALIAS_CACHE == cache


@pytest.mark.parametrize('bad', ['', 'wrong', 'market-cabinet-key', 'claimed-team-key'])
def test_wrong_credentials_never_enter_the_private_module(saved, monkeypatch, bad):
    monkeypatch.setattr(original, 'capture_original', lambda *a: pytest.fail('private lookup before current admin'))
    result = private(request(saved, key=bad, session='claimed-demo-or-team'))
    assert result.status_code == 403 and KEY not in result.text


def test_admin_header_is_current_authorization(saved):
    result = saved['client'].post(PATH, headers={'X-Developaid-Admin-Key': KEY},
        json={'project': PROJECT, 'snapshot_id': saved['id']})
    assert private(result).status_code == 200 and result.content == saved['raw']


def test_rotation_after_locator_final_check_denies_the_bytes(saved, monkeypatch):
    native = original._location
    @contextlib.contextmanager
    def rotate(project, final_metadata):
        with native(project, final_metadata) as held:
            yield held
        monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'rotated-synthetic-key')
    monkeypatch.setattr(original, '_location', rotate)
    result = private(request(saved))
    assert result.status_code == 403 and saved['raw'] not in result.content


@pytest.mark.parametrize('field,value', [
    ('project', {'private': KEY}), ('snapshot_id', KEY), ('unknown', KEY),
    ('key', KEY + 'x' * 4097), ('snapshot_id', '2036-02-31-'+'a'*64),
    ('path', '/private/'+KEY), ('limit', 999999999), ('profile', KEY),
])
def test_validation_never_echoes_submitted_values(saved, field, value):
    result = private(request(saved, **{field: value}))
    assert result.status_code == 422 and KEY not in result.text
    assert result.json() == {'detail': 'Неверный запрос оригинала архива.'}


@pytest.mark.parametrize('body', [b'\xff', ('["'+KEY+'"]').encode(),
                                      ('{"key":"'+KEY+'","key":"'+KEY+'"}').encode()])
def test_malformed_or_ambiguous_request_is_private(saved, body):
    result = private(saved['client'].post(PATH, content=body, headers={'Content-Type': 'application/json'}))
    assert result.status_code == 422 and KEY not in result.text


@pytest.mark.parametrize('chunked', [False, True])
def test_request_cap_before_any_private_lookup(saved, monkeypatch, chunked):
    monkeypatch.setattr(original, 'capture_original', lambda *a: pytest.fail('lookup after oversized body'))
    raw = b' ' * (64 * 1024 + 1)
    content = iter([raw[:100], raw[100:]]) if chunked else raw
    result = private(saved['client'].post(PATH, content=content, headers={'Content-Type': 'application/json'}))
    assert result.status_code == 413


def test_exact_request_cap_is_accepted(saved):
    raw = json.dumps({'key': KEY, 'project': PROJECT, 'snapshot_id': saved['id']}).encode()
    raw += b' ' * (64 * 1024 - len(raw))
    result = private(saved['client'].post(PATH, content=raw, headers={'Content-Type': 'application/json'}))
    assert result.status_code == 200 and result.content == saved['raw']


def test_undeclared_large_chunk_is_rejected_before_copying_into_capped_buffer(saved, monkeypatch):
    copied = []
    class ObservedBuffer(bytearray):
        def extend(self, chunk):
            copied.append(len(chunk))
            return super().extend(chunk)
    monkeypatch.setattr(core, 'bytearray', ObservedBuffer, raising=False)
    monkeypatch.setattr(original, 'capture_original', lambda *a: pytest.fail('oversize source lookup'))
    answer = private(saved['client'].post(PATH, content=iter([b'x' * (1024 * 1024)]),
                     headers={'Content-Type': 'application/json'}))
    assert answer.status_code == 413
    assert copied == []


def test_query_range_and_trailing_slash_do_not_create_other_read_modes(saved):
    body = {'key': KEY, 'project': PROJECT, 'snapshot_id': saved['id']}
    assert private(saved['client'].post(PATH+'?profile=other', json=body)).status_code == 422
    assert private(saved['client'].post(PATH, json=body, headers={'Range': 'bytes=0-9'})).status_code == 416
    result = private(saved['client'].post(PATH+'/', json=body, follow_redirects=False))
    assert result.status_code == 404 and 'location' not in result.headers


def test_missing_project_does_not_create_a_namespace(saved):
    before = set(saved['base'].iterdir())
    assert private(request(saved, project='Never created')).status_code == 404
    assert set(saved['base'].iterdir()) - before <= {saved['base']/'.aliases.lock'}
    assert not (saved['base']/monitor._slug('Never created')).exists()


@pytest.mark.parametrize('which', ['manifest', 'zip'])
def test_an_orphan_or_missing_original_is_not_served(saved, which):
    (saved['root']/(saved['id']+('.json' if which == 'manifest' else '.zip'))).unlink()
    assert private(request(saved)).status_code == 404


@pytest.mark.parametrize('replacement', [b'', b'not-the-original', b'PK\x03\x04truncated'])
def test_wrong_or_truncated_original_never_becomes_a_cached_success(saved, replacement):
    (saved['root']/(saved['id']+'.zip')).write_bytes(replacement)
    assert private(request(saved)).status_code in {409, 503}


@pytest.mark.parametrize('suffix', ['.json', '.zip'])
@pytest.mark.parametrize('kind', ['symlink', 'hardlink', 'fifo'])
def test_nonregular_or_shared_target_is_refused_before_read(saved, suffix, kind):
    target = saved['root']/(saved['id']+suffix)
    other = saved['base']/('private-target'+suffix)
    other.write_bytes(target.read_bytes())
    target.unlink()
    if kind == 'symlink':
        target.symlink_to(other)
    elif kind == 'hardlink':
        os.link(other, target)
    else:
        os.mkfifo(target)
    assert private(request(saved)).status_code == 503


@pytest.mark.parametrize('size', [2 * 1024 * 1024, 2 * 1024 * 1024 + 1])
def test_original_capture_limit_has_no_larger_fallback(api, size):
    raw = padded_zip(size)
    item = ledgers.store_archive(PROJECT, raw, DAY, 'Synthetic.zip')
    result = private(post(api[0], 'cumulative/original', project=PROJECT, snapshot_id=item['snapshot_id']))
    assert result.status_code == (200 if size == original.MAX_ORIGINAL_BYTES else 413)
    if result.status_code == 200:
        assert result.content == raw


@pytest.mark.parametrize('extra', [0, 1])
def test_entry_bound_counts_every_name_before_materializing_a_large_list(saved, extra):
    current = len(list(saved['root'].iterdir()))
    for index in range(original.MAX_ENTRIES + extra - current):
        (saved['root']/f'note-{index}').touch()
    result = private(request(saved))
    assert result.status_code == (200 if extra == 0 else 413)


@pytest.mark.parametrize('extra', [0, 1])
def test_manifest_count_is_an_export_locator_limit_without_decoding_manifests(saved, extra):
    for index in range(original.MAX_SNAPSHOTS - 1 + extra):
        stem = DAY+'-'+f'{index:064x}'
        assert stem != saved['id']
        (saved['root']/(stem+'.json')).write_bytes(b'This is deliberately not parsed')
    result = private(request(saved))
    assert result.status_code == (200 if extra == 0 else 413)


@pytest.mark.parametrize('name,cap,payload', [
    ('.aliases.json', 64 * 1024, b'{"aliases":{}}'),
    ('.snapshot-activity.json', 256 * 1024, b'{"schema":1,"events":[]}'),
])
@pytest.mark.parametrize('extra', [0, 1])
def test_alias_and_native_activity_byte_boundaries(saved, name, cap, payload, extra):
    where = saved['base'] if name == '.aliases.json' else saved['root']
    (where/name).write_bytes(payload + b' ' * (cap + extra - len(payload)))
    assert private(request(saved)).status_code == (200 if extra == 0 else 413)


@pytest.mark.parametrize('activity', [b'{"schema":2,"events":[]}', b'[]', b'{"schema":1,"events":null}'])
def test_actual_native_activity_validator_rejects_malformed_history(saved, activity):
    (saved['root']/'.snapshot-activity.json').write_bytes(activity)
    assert private(request(saved)).status_code == 503


def test_remove_and_restore_are_read_using_native_activity_without_modifying_it(saved):
    current = ledgers.snapshot_inventory(PROJECT)
    ledgers.change_snapshot_activity(PROJECT, saved['id'], current['revision'])
    before = file_bytes(saved['base'])
    assert private(request(saved)).status_code == 409
    assert file_bytes(saved['base']) == before
    current = ledgers.snapshot_inventory(PROJECT)
    ledgers.change_snapshot_activity(PROJECT, saved['id'], current['revision'], restore=True)
    assert private(request(saved)).status_code == 200


def test_native_activity_is_invoked_only_through_the_held_descriptor(saved, monkeypatch):
    call = ledgers._activity
    seen = []
    def native(root):
        seen.append(str(root))
        assert str(root).startswith('/proc/self/fd/')
        return call(root)
    monkeypatch.setattr(ledgers, '_activity', native)
    assert original.capture_original(PROJECT, saved['id']) == saved['raw']
    assert len(seen) == 2


def test_raw_and_native_activity_disagreement_is_refused(saved, monkeypatch):
    call = ledgers._activity
    def late(root):
        (Path(root)/'.snapshot-activity.json').write_text('{"schema":1,"events":[] }')
        return call(root)
    monkeypatch.setattr(ledgers, '_activity', late)
    assert private(request(saved)).status_code == 409


@pytest.mark.parametrize('mutate', ['zip', 'manifest', 'activity', 'alias', 'root-aba', 'project-aba', 'base-aba'])
def test_late_source_and_directory_aba_changes_refuse_captured_bytes(saved, monkeypatch, mutate):
    call = original._capture_zip
    def late(directory, snapshot_id):
        data = call(directory, snapshot_id)
        if mutate == 'zip':
            (saved['root']/(snapshot_id+'.zip')).write_bytes(data[:-1]+bytes([data[-1]^1]))
        elif mutate == 'manifest':
            target = saved['root']/(snapshot_id+'.json')
            target.write_bytes(target.read_bytes()+b' ')
        elif mutate == 'activity':
            (saved['root']/'.snapshot-activity.json').write_text('{"schema":1,"events":[]}')
        elif mutate == 'alias':
            path = saved['base']/'.aliases.json'
            path.write_text('{"aliases":{}}')
            path.unlink()
        else:
            selected = {'root-aba': saved['root'], 'project-aba': saved['root'].parent,
                        'base-aba': saved['base']}[mutate]
            temporary = selected.with_name(selected.name+'-moved')
            selected.rename(temporary)
            temporary.rename(selected)
        return data
    monkeypatch.setattr(original, '_capture_zip', late)
    result = private(request(saved))
    assert result.status_code == 409 and saved['raw'] not in result.content


@pytest.mark.parametrize('kind', ['unchanged', 'zip', 'activity'])
def test_last_alias_content_read_is_followed_by_complete_source_metadata_check(saved, monkeypatch, kind):
    aliases = saved['base']/'.aliases.json'
    aliases.write_text('{"aliases":{}}')
    (saved['root']/'.snapshot-activity.json').write_text('{"schema":1,"events":[]}')
    call, counts = original._read_at, []
    def late(directory, name, cap, **kwargs):
        data = call(directory, name, cap, **kwargs)
        if name == '.aliases.json':
            counts.append(name)
            if len(counts) == 2 and kind == 'zip':
                target = saved['root']/(saved['id']+'.zip')
                raw = target.read_bytes()
                target.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
            elif len(counts) == 2 and kind == 'activity':
                state = {'schema':1,'events':[{'revision':1,'snapshot_id':saved['id'],
                         'action':'remove','recorded_at':'2036-08-19T00:00:00+00:00'}]}
                (saved['root']/'.snapshot-activity.json').write_text(json.dumps(state))
        return data
    monkeypatch.setattr(original, '_read_at', late)
    answer = private(request(saved))
    assert len(counts) == 2
    assert answer.status_code == (200 if kind == 'unchanged' else 409)
    if kind != 'unchanged':
        assert saved['raw'] not in answer.content


@pytest.mark.parametrize('selected', ['Destination', 'space segment', '.hidden', '123', 123, True, None, ['x'], {'x': 1}])
def test_selected_one_hop_alias_matches_native_resolution_without_cache_changes(saved, monkeypatch, selected):
    source = monitor._slug(PROJECT)
    aliases = {source:selected, str(selected):'Never-follow-second-hop', 'unrelated':'ignored'}
    path = saved['base']/'.aliases.json'
    path.write_text(json.dumps({'aliases':aliases,'extra':{'metadata':True}}))
    destination = saved['base']/str(selected)
    if destination != saved['root'].parent:
        saved['root'].parent.rename(destination)
    monkeypatch.setattr(monitor, '_ALIAS_CACHE', {'key':None,'map':{}})
    native = monitor._resolved_slug(PROJECT)
    assert native == str(selected)
    current_cache = copy.deepcopy(monitor._ALIAS_CACHE)
    assert original.capture_original('  '+PROJECT+'  ', saved['id']) == saved['raw']
    assert monitor._ALIAS_CACHE == current_cache


@pytest.mark.parametrize('cycle', [False, True])
def test_alias_chain_and_cycle_still_resolve_exactly_one_hop(saved, monkeypatch, cycle):
    source = monitor._slug(PROJECT)
    path = saved['base']/'.aliases.json'
    path.write_text(json.dumps({'aliases':{source:'Second','Second':source if cycle else 'Third'}}))
    saved['root'].parent.rename(saved['base']/'Second')
    monkeypatch.setattr(monitor, '_ALIAS_CACHE', {'key':None,'map':{}})
    assert monitor._resolved_slug(PROJECT) == 'Second'
    assert original.capture_original(PROJECT,saved['id']) == saved['raw']


@pytest.mark.parametrize('cache_kind', ['matching', 'contradictory', 'stale', 'absent'])
def test_native_alias_cache_is_only_a_matching_version_consistency_check(saved, monkeypatch, cache_kind):
    source = monitor._slug(PROJECT)
    path = saved['base']/'.aliases.json'
    path.write_text('{"aliases":{}}')
    info = path.stat()
    key = (str(path),info.st_mtime_ns,info.st_size)
    if cache_kind == 'stale': key = ('old-path',0,0)
    monkeypatch.setattr(monitor,'_ALIAS_CACHE',{'key':key,'map':{source:source if cache_kind=='matching' else 'Wrong'}})
    if cache_kind == 'absent': path.unlink()
    before = copy.deepcopy(monitor._ALIAS_CACHE)
    result = private(request(saved))
    assert result.status_code == (409 if cache_kind == 'contradictory' else 200)
    assert monitor._ALIAS_CACHE == before


@pytest.mark.parametrize('payload', [b'[]', b'{"aliases":[]}', b'{"aliases":null}',
    b'{"aliases":{},"aliases":{}}', b'{"aliases":{"x":NaN}}', b'not-json'])
def test_ambiguous_or_malformed_alias_store_has_no_native_unbounded_fallback(saved,payload):
    (saved['base']/'.aliases.json').write_bytes(payload)
    assert private(request(saved)).status_code == 503


@pytest.mark.parametrize('target', ['', '.', '..', '../outside', '/absolute', 'other/child', 'other\\child', '\x00'])
def test_unsafe_selected_alias_is_refused(saved,target):
    (saved['base']/'.aliases.json').write_text(json.dumps({'aliases':{monitor._slug(PROJECT):target}}))
    assert private(request(saved)).status_code == 503


@pytest.mark.parametrize('name', ['.aliases.json','.snapshot-activity.json','.aliases.lock'])
@pytest.mark.parametrize('kind', ['symlink','hardlink','fifo'])
def test_coordination_and_activity_files_refuse_indirections(saved,name,kind):
    parent = saved['root'] if name == '.snapshot-activity.json' else saved['base']
    target = parent/name
    outside = saved['base'].parent/'outside-private'
    outside.write_bytes(b'{"aliases":{}}' if name=='.aliases.json' else b'{"schema":1,"events":[]}')
    if target.exists(): target.unlink()
    if kind == 'symlink': target.symlink_to(outside)
    elif kind == 'hardlink': os.link(outside,target)
    else: os.mkfifo(target)
    assert private(request(saved)).status_code == 503


def test_same_native_global_exclusive_lock_refuses_export_without_blocking(saved):
    import time
    with (saved['base']/'.aliases.lock').open('a+b') as held:
        fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
        started = time.monotonic()
        assert private(request(saved)).status_code == 409
        assert time.monotonic()-started < 1
    assert private(request(saved)).status_code == 200


def test_descriptor_activity_unavailable_has_no_mutable_path_fallback(saved,monkeypatch):
    call = Path.stat
    def unavailable(path,*args,**kwargs):
        if str(path).startswith('/proc/self/fd/'):
            raise FileNotFoundError('synthetic unavailable descriptor path')
        return call(path,*args,**kwargs)
    monkeypatch.setattr(Path,'stat',unavailable)
    assert private(request(saved)).status_code == 503


def test_normalized_native_base_and_closed_store_names(saved,monkeypatch):
    configured = saved['base'].parent/'unused'/'..'/saved['base'].name
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',configured)
    assert original.capture_original(PROJECT,saved['id']) == saved['raw']
    monkeypatch.setattr(monitor,'_ALIASES_FILE','.other-aliases')
    assert private(request(saved)).status_code == 503


def test_final_config_change_refuses_bytes(saved,monkeypatch):
    call = original._capture_zip
    def change(directory,snapshot_id):
        result = call(directory,snapshot_id)
        monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',saved['base'].parent/'different')
        return result
    monkeypatch.setattr(original,'_capture_zip',change)
    assert private(request(saved)).status_code == 409


def test_total_content_read_budget_one_zip_open_and_zero_manifest_reads(saved,monkeypatch):
    # Native activity really reads twice; all seven inclusive sentinel calls
    # (2 aliases + 4 activity + 1 ZIP) are counted, not just returned bytes.
    (saved['base']/'.aliases.json').write_text('{"aliases":{}}')
    (saved['root']/'.snapshot-activity.json').write_text('{"schema":1,"events":[]}')
    native_open,native_fdopen = os.open,os.fdopen
    opened,reads = [],[]
    def opened_fd(path,*args,**kwargs):
        fd = native_open(path,*args,**kwargs)
        opened.append(str(path))
        return fd
    class Meter:
        def __init__(self,source): self.source=source
        def __enter__(self): self.source.__enter__();return self
        def __exit__(self,*args): return self.source.__exit__(*args)
        def fileno(self): return self.source.fileno()
        def read(self,size=-1):
            reads.append(size)
            assert size > 0, 'unbounded content read'
            return self.source.read(size)
    def wrapped_fdopen(*args,**kwargs): return Meter(native_fdopen(*args,**kwargs))
    monkeypatch.setattr(os,'open',opened_fd)
    monkeypatch.setattr(os,'fdopen',wrapped_fdopen)
    assert original.capture_original(PROJECT,saved['id']) == saved['raw']
    assert sum(reads) == original.MAX_CONTENT_IO == 3276807
    assert sorted(reads) == sorted([65537]*2+[262145]*4+[2097153])
    assert sum(path.endswith(saved['id']+'.zip') for path in opened) == 1
    assert not any(path.endswith(saved['id']+'.json') for path in opened)


def test_oversize_zip_is_refused_before_any_original_content_read(saved,monkeypatch):
    target = saved['root']/(saved['id']+'.zip')
    with target.open('ab') as source:
        source.truncate(original.MAX_ORIGINAL_BYTES+1)
    native = os.fdopen
    reads=[]
    class Meter:
        def __init__(self,source): self.source=source
        def __enter__(self): self.source.__enter__();return self
        def __exit__(self,*args): return self.source.__exit__(*args)
        def fileno(self): return self.source.fileno()
        def read(self,size=-1): reads.append(size);return self.source.read(size)
    monkeypatch.setattr(os,'fdopen',lambda *a,**k:Meter(native(*a,**k)))
    with pytest.raises(original.OriginalArchiveProblem) as failure:
        original.capture_original(PROJECT,saved['id'])
    assert failure.value.status == 413
    assert original.MAX_ORIGINAL_BYTES+1 not in reads


@pytest.mark.parametrize('component', ['base','project','cumulative'])
@pytest.mark.parametrize('kind', ['symlink','fifo','file'])
def test_selected_directory_components_cannot_be_redirected_or_non_directories(saved,component,kind):
    path = {'base':saved['base'],'project':saved['root'].parent,'cumulative':saved['root']}[component]
    moved = path.with_name(path.name+'-retained')
    path.rename(moved)
    if kind == 'symlink': path.symlink_to(moved,target_is_directory=True)
    elif kind == 'fifo': os.mkfifo(path)
    else: path.write_bytes(b'not a directory')
    assert private(request(saved)).status_code == 503


def test_cross_project_snapshot_id_does_not_read_another_project(saved):
    data = archive([('Other.xlsx',book())])
    other = ledgers.store_archive('Other isolated project',data,'2036-08-20','Other.zip')
    assert private(request(saved,snapshot_id=other['snapshot_id'])).status_code == 404


@pytest.mark.parametrize('stage', ['alias','activity','zip'])
def test_injected_sentinel_overflow_cannot_return_bytes(saved,monkeypatch,stage):
    (saved['base']/'.aliases.json').write_text('{"aliases":{}}')
    (saved['root']/'.snapshot-activity.json').write_text('{"schema":1,"events":[]}')
    native = os.fdopen
    expected = {'alias':original.MAX_ALIAS_BYTES+1,
                'activity':original.MAX_ACTIVITY_BYTES+1,'zip':original.MAX_ORIGINAL_BYTES+1}[stage]
    class MutantRead:
        def __init__(self,source):self.source=source
        def __enter__(self):self.source.__enter__();return self
        def __exit__(self,*args):return self.source.__exit__(*args)
        def fileno(self):return self.source.fileno()
        def read(self,size=-1):
            value = self.source.read(size)
            return b'x'*(size+1) if size == expected else value
    monkeypatch.setattr(os,'fdopen',lambda *a,**k:MutantRead(native(*a,**k)))
    with pytest.raises(original.OriginalArchiveProblem) as failure:
        original.capture_original(PROJECT,saved['id'])
    assert failure.value.status == 413


@pytest.mark.parametrize('stage', ['zip','alias','activity'])
def test_equal_size_in_place_rewrite_during_capture_is_refused(saved,monkeypatch,stage):
    (saved['base']/'.aliases.json').write_bytes(b'{"aliases":{}} ')
    (saved['root']/'.snapshot-activity.json').write_bytes(b'{"schema":1,"events":[]} ')
    native = os.fdopen
    expected = {'alias':original.MAX_ALIAS_BYTES+1,
                'activity':original.MAX_ACTIVITY_BYTES+1,'zip':original.MAX_ORIGINAL_BYTES+1}[stage]
    target = {'alias':saved['base']/'.aliases.json',
              'activity':saved['root']/'.snapshot-activity.json',
              'zip':saved['root']/(saved['id']+'.zip')}[stage]
    class RacingRead:
        def __init__(self,source):self.source=source
        def __enter__(self):self.source.__enter__();return self
        def __exit__(self,*args):return self.source.__exit__(*args)
        def fileno(self):return self.source.fileno()
        def read(self,size=-1):
            value = self.source.read(size)
            if size == expected:
                current = target.read_bytes()
                target.write_bytes(current[:-1]+bytes([current[-1]^1]))
            return value
    monkeypatch.setattr(os,'fdopen',lambda *a,**k:RacingRead(native(*a,**k)))
    with pytest.raises(original.OriginalArchiveProblem) as failure:
        original.capture_original(PROJECT,saved['id'])
    assert failure.value.status == 409


@pytest.mark.parametrize('encoding',['utf-8','utf-16','utf-32','utf-8-sig'])
def test_bounded_alias_encoding_matches_native_utf8_root_or_fails_closed(saved,monkeypatch,encoding):
    source=monitor._slug(PROJECT)
    destination='Native-encoding-target'
    saved['root'].parent.rename(saved['base']/destination)
    raw=json.dumps({'aliases':{source:destination}}).encode(encoding)
    (saved['base']/'.aliases.json').write_bytes(raw)
    monkeypatch.setattr(monitor,'_ALIAS_CACHE',{'key':None,'map':{}})
    if encoding=='utf-8':
        assert original.capture_original(PROJECT,saved['id'])==saved['raw']
        assert monitor._resolved_slug(PROJECT)==destination
    else:
        # A fresh native cache must not allow byte-JSON auto-detection to
        # choose a root the native UTF-8 text reader would never select.
        before=copy.deepcopy(monitor._ALIAS_CACHE)
        with pytest.raises(original.OriginalArchiveProblem) as failure:
            original.capture_original(PROJECT,saved['id'])
        assert failure.value.status==503
        assert monitor._ALIAS_CACHE==before
        assert monitor._resolved_slug(PROJECT)==source
