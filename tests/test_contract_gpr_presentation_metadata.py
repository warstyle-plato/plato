"""A display guard can reuse only this read's exact pinned native bytes."""
import copy
import hashlib
import os
from types import SimpleNamespace

import pytest

import developaid_contract_files as files
import developaid_contract_gpr as gpr
import developaid_contract_identity_store as store
import developaid_contract_ownership as ownership

PROJECT, CUT = 'Synthetic guard snapshot', '2026-11-25'


@pytest.fixture
def pinned(monkeypatch, tmp_path):
    root = tmp_path/'project'; raw_id, sha = 'a'*64, 'c'*64
    folder = root/'contract_documents'/raw_id; folder.mkdir(parents=True)
    path = folder/(sha+'.json')
    raw = b'{ "sha256": "OWNED whitespace matters", "reader": 18 }\n'
    path.write_bytes(raw)
    pair = (raw_id, 'b'*64)
    bindings = {'cards': [{'raw_id': raw_id, 'documents': [{'document_sha256': sha,
        'metadata': {'present': True, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}}]}]}
    context = SimpleNamespace(project=PROJECT, cut=CUT, root=root, pairs={raw_id: pair},
        binding_pins={pair: store.digest(bindings)}, source_cache={('bindings', pair): bindings},
        resolver_metadata=SimpleNamespace(metadata={path: raw}))
    monkeypatch.setattr(store, 'project_root', lambda project: root)
    token = ownership._CONTEXT.set(context)
    try:
        yield context, folder, path, raw, pair
    finally:
        ownership._CONTEXT.reset(token)


def test_presentation_guard_reuses_exact_bytes_but_choices_and_events_stay_fresh(pinned, monkeypatch):
    context, folder, path, raw, _ = pinned
    (folder/'links.json').write_bytes(b'{"choices":{}}')
    (folder/gpr.EVENTS).write_bytes(b'[]')
    assert ownership.presentation_metadata(PROJECT, CUT, path, 4*1024*1024) is raw
    expected = gpr.guard([folder]); native, reads = store.read_bytes, []
    def observe(path, *args):
        reads.append(path)
        return native(path, *args)
    monkeypatch.setattr(store, 'read_bytes', observe)
    value = gpr.view(PROJECT, folder.name, [], [folder], CUT)
    assert value['guard'] == expected and path not in reads
    assert folder/'links.json' in reads and folder/gpr.EVENTS in reads
    assert context.resolver_metadata.metadata == {path: raw}


@pytest.mark.parametrize('missing', ['context','project','cut','root','pin','phase','path','bindings','card','document','outside'])
def test_missing_or_different_context_never_creates_a_cached_proof(pinned, missing):
    context, folder, path, raw, pair = pinned
    project, cut, requested = PROJECT, CUT, path
    if missing == 'context':
        token = ownership._CONTEXT.set(None)
    elif missing == 'project':
        project += ' other'
    elif missing == 'cut':
        cut = '2026-11-24'
    elif missing == 'root':
        context.root = context.root/'other'
    elif missing == 'pin':
        context.binding_pins.clear()
    elif missing == 'phase':
        context.resolver_metadata = None
    elif missing == 'path':
        context.resolver_metadata.metadata.clear()
    elif missing == 'bindings':
        context.source_cache.clear()
    elif missing in ('card','document'):
        bindings = copy.deepcopy(context.source_cache[('bindings', pair)])
        if missing == 'card': bindings['cards'] = []
        else: bindings['cards'][0]['documents'] = []
        context.source_cache[('bindings', pair)] = bindings
        context.binding_pins[pair] = store.digest(bindings)
    else:
        requested = path.parent.parent/path.name
    try:
        before = copy.deepcopy(context.source_cache)
        assert ownership.presentation_metadata(project, cut, requested, 4*1024*1024) is None
        assert context.source_cache == before
    finally:
        if missing == 'context': ownership._CONTEXT.reset(token)


@pytest.mark.parametrize('bad', ['pin','raw','size','sha','cap','absent','duplicate_source'])
def test_contradictory_cached_bytes_never_become_a_display_guard(pinned, bad):
    context, _, path, raw, pair = pinned
    cap = 4*1024*1024
    if bad == 'pin':
        context.binding_pins[pair] = 'f'*64
    elif bad == 'raw':
        context.resolver_metadata.metadata[path] = raw.replace(b'18', b'19')
    elif bad == 'cap':
        cap = len(raw)-1
    else:
        bindings = context.source_cache[('bindings', pair)]
        proof = bindings['cards'][0]['documents'][0]['metadata']
        if bad == 'size': proof['bytes'] += 1
        elif bad == 'sha': proof['sha256'] = 'f'*64
        elif bad == 'absent': proof['present'] = False
        else:
            # A present cached proof cannot identify two conflicting native
            # metadata entries as one source. No cache hit is available.
            bindings['cards'][0]['documents'].append(copy.deepcopy(bindings['cards'][0]['documents'][0]))
        context.binding_pins[pair] = store.digest(bindings)
    if bad == 'duplicate_source':
        assert ownership.presentation_metadata(PROJECT, CUT, path, cap) is None
    else:
        with pytest.raises(ownership.OwnershipProblem):
            ownership.presentation_metadata(PROJECT, CUT, path, cap)


@pytest.mark.parametrize('change', ['metadata','links','events','pdf','new_metadata','removed_metadata'])
def test_edit_download_and_source_checks_keep_a_fresh_guard(pinned, monkeypatch, change):
    _, folder, path, raw, _ = pinned
    (folder/'links.json').write_bytes(b'{"choices":{}}')
    (folder/gpr.EVENTS).write_bytes(b'[]')
    pdf = folder/(path.stem+'.pdf'); pdf.write_bytes(b'OWNED PDF identity sentinel, not decoded')
    before = gpr.view(PROJECT, folder.name, [], [folder], CUT)['guard']
    if change == 'metadata': path.write_bytes(raw+b' ')
    elif change == 'links': (folder/'links.json').write_bytes(b'{"choices":{},"changed":true}')
    elif change == 'events': (folder/gpr.EVENTS).write_bytes(b'[ ]')
    elif change == 'pdf': pdf.write_bytes(b'Changed OWNED PDF identity sentinel')
    elif change == 'new_metadata': (folder/('f'*64+'.json')).write_bytes(b'{}')
    else: path.unlink()
    monkeypatch.setattr(files, '_folders', lambda *args: [folder])
    def never(*args): pytest.fail('A current-source check used the presentation cache.')
    monkeypatch.setattr(ownership, 'presentation_metadata', never)
    binding = {'project': PROJECT, 'contract_id': folder.name, 'guard': before, 'source': None}
    with pytest.raises(files.ContractFilesProblem, match='изменились'):
        gpr.require_current(binding)


def test_native_fallback_is_used_without_a_pin(pinned, monkeypatch):
    context, folder, path, _, _ = pinned
    context.binding_pins.clear()
    native, reads = store.read_bytes, []
    def observed(path, *args):
        reads.append(path)
        return native(path, *args)
    monkeypatch.setattr(store, 'read_bytes', observed)
    gpr.view(PROJECT, folder.name, [], [folder], CUT)
    assert reads.count(path) == 1


@pytest.mark.parametrize('kind', ['symlink','hardlink'])
def test_presentation_hit_does_not_bypass_native_no_follow_source_type_checks(pinned, kind):
    _, folder, path, raw, _ = pinned
    target = folder/'owned-other'; target.write_bytes(raw)
    path.unlink()
    if kind == 'symlink': path.symlink_to(target)
    else: os.link(target, path)
    with pytest.raises(ownership.OwnershipProblem, match='Происхождение'):
        ownership.presentation_metadata(PROJECT, CUT, path, 4*1024*1024)
