"""Closed source-size fit is stat-only, never capture/source/financial admission."""
from __future__ import annotations
import datetime as dt
import hashlib
import json
import os
from types import SimpleNamespace

import pytest
import developaid_monitor_native_bootstrap as b
import developaid_monitor_original_archive as original
from test_monitor_native_bootstrap import saved, capture, http, write_source, source_files, RUNTIME, PROJECT, api, KEY, core  # noqa:F401


def sparse(root, relative, size):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('wb') as stream:
        stream.truncate(size)
    return path


def fit():
    observed = capture('fit')
    assert len(b.encode(observed)) <= 16384
    return observed.frame


def test_complete_fit_includes_all19_roles_without_names_or_payloads(saved, monkeypatch):
    root = saved['root']
    marker = 'PRIVATE_SOURCE_NAME_MUST_NOT_LEAK'
    write_source(root, 'contractors.json', marker.encode())
    write_source(root, 'estimate/2037-01-01.json', b'NOT JSON BUT FIT MUST NOT PARSE BUSINESS CONTENT')
    write_source(root, 'estimate/2037-01-01.xlsx', b'NOT A WORKBOOK')
    raw = original._read_at
    def anchors_only(directory, name, *args, **kwargs):
        assert name in {'.aliases.json', '.snapshot-activity.json'}
        return raw(directory, name, *args, **kwargs)
    monkeypatch.setattr(original, '_read_at', anchors_only)
    monkeypatch.setattr(b, '_fragments', lambda *a, **k: pytest.fail('fit read file bytes'))
    monkeypatch.setattr(b, '_plan', lambda *a, **k: pytest.fail('fit built fragments'))
    import developaid_monitor_contracts as contracts
    import developaid_monitor_ledgers as ledgers
    monkeypatch.setattr(contracts, 'build', lambda *a, **k: pytest.fail('fit ran financial producer'))
    monkeypatch.setattr(ledgers, 'parse_archive', lambda *a, **k: pytest.fail('fit parsed archive'))
    answer = fit()
    assert answer['metadata_complete'] is True and answer['fits_current_export'] is True
    assert answer['schema'] == b.FIT_SCHEMA and answer['financial_acceptance'] is False
    assert [row['kind'] for row in answer['kinds']] == [kind for kind, _ in b._FIT_KINDS]
    encoded = json.dumps(answer, ensure_ascii=False)
    for secret in (PROJECT, root.name, saved['id'], marker, 'contractors.json'):
        assert secret not in encoded
    rows = {row['kind']: row for row in answer['kinds']}
    assert rows['estimate_json']['files'] == rows['estimate_xlsx']['files'] == 1
    assert rows['retention_xlsx']['files'] == 0


def test_all_simultaneous_byte_violations_and_manifest32_measured_not_truncated(saved, monkeypatch):
    root = saved['root']
    peer = 'b' * 64
    sparse(root, f'contract_documents/{peer}/' + '1' * 64 + '.pdf', 600 * 1024 * 1024)
    sparse(root, f'contract_documents/{peer}/' + '2' * 64 + '.pdf', 21 * 1024 * 1024)
    sparse(root, 'estimate/2037-01-01.json', 65537)
    for n in range(33):
        day = (dt.date(2037, 1, 1) + dt.timedelta(days=n)).isoformat()
        write_source(root, 'cumulative/' + day + '-' + f'{n:064x}' + '.json', b'')
    answer = fit()
    rows = {row['kind']: row for row in answer['kinds']}
    assert answer['metadata_complete'] is True and answer['fits_current_export'] is False
    assert rows['document_original']['files'] == rows['document_original']['over_file_cap_count'] == 2
    assert rows['document_original']['max_file_bytes'] == 600 * 1024 * 1024
    assert rows['estimate_json']['over_file_cap_count'] == 1
    assert {(v['metric'], v['kind']) for v in answer['violations']} == {
        ('file_bytes', 'document_original'), ('file_bytes', 'estimate_json'),
        ('total_bytes', None), ('manifest_stems', None), ('parts', None)}
    with pytest.raises(b.BootstrapProblem) as rejected:
        capture()
    assert rejected.value.code == 'resource_limit'


def test_huge_sparse_size_plan_saturates_at129_without_proportional_work(saved):
    sparse(saved['root'], 'contract_documents/' + 'b'*64 + '/' + 'c'*64 + '.pdf', 1 << 40)
    answer = fit()
    assert answer['totals']['plan_parts'] == 129 and answer['totals']['plan_parts_lower_bound'] is True
    assert {'metric': 'parts', 'kind': None, 'cap': 128, 'observed': 129, 'lower_bound': True} in answer['violations']
    assert answer['fits_current_export'] is False


@pytest.mark.parametrize('sizes', [[], [0], [0]*65, [1,4194303,0,1], [4194304,1], [20971520,0,3], [1]*129])
def test_bounded_fit_plan_matches_existing_greedy_export(sizes):
    members = [SimpleNamespace(size=size) for size in sizes]
    assert b._fit_plan(members) == (len(b._plan(members)), False)


@pytest.mark.parametrize('dimension', ['files', 'scanned_names', 'peer_dirs', 'directories'])
def test_exact_and_over_hard_metadata_ceiling_has_no_prefix_summary(saved, monkeypatch, dimension):
    root = saved['root']
    # Smaller test constants exercise exact and next-entry predicates without
    # changing any production admission value or reading fixture content.
    if dimension == 'files':
        monkeypatch.setattr(b, 'MAX_FILES', 4)
        write_source(root, 'daily/2037-01-01.json', b'')
        write_source(root, 'daily/2037-01-02.json', b'')
        extra = lambda: write_source(root, 'daily/2037-01-03.json', b'')
    elif dimension == 'peer_dirs':
        monkeypatch.setattr(b, 'MAX_PEERS', 2)
        (root/'contract_documents'/('a'*64)).mkdir(parents=True)
        (root/'contract_documents'/('b'*64)).mkdir()
        extra = lambda: (root/'contract_documents'/('c'*64)).mkdir()
    elif dimension == 'directories':
        monkeypatch.setattr(b, 'MAX_DIRECTORIES', 5)
        (root/'daily').mkdir()
        extra = lambda: (root/'estimate').mkdir()
    else:
        initial = fit()['totals']['scanned_names']
        monkeypatch.setattr(b, 'MAX_ENTRIES', initial + 2)
        write_source(root, 'one.ignored', b'')
        write_source(root, 'two.ignored', b'')
        extra = lambda: write_source(root, 'three.ignored', b'')
    before = http(saved, 'fit')
    assert before.status_code == 200, before.text
    assert before.json()['metadata_complete'] is True
    extra()
    answer = http(saved, 'fit')
    assert answer.status_code == 413, answer.text
    payload = answer.json()
    assert set(payload) == {'schema', 'operation', 'metadata_complete', 'code', 'first_violation'}
    assert payload['metadata_complete'] is False
    assert payload['first_violation']['metric'] == dimension
    assert payload['first_violation']['lower_bound'] is True
    assert payload['first_violation']['observed'] == payload['first_violation']['cap'] + 1


@pytest.mark.parametrize('change', ['symlink', 'hardlink'])
def test_unsafe_files_fail_closed_without_names(saved, change):
    path = write_source(saved['root'], 'daily/2037-01-01.json', b'PRIVATE VALUE')
    if change == 'symlink':
        path.unlink();path.symlink_to(saved['root']/'contractors.json')
    else:
        os.link(path, saved['root']/'private-other-link.ignored')
    answer = http(saved, 'fit')
    assert answer.status_code == 503
    assert answer.json()['metadata_complete'] is False
    assert answer.json()['first_violation'] is None
    assert 'PRIVATE' not in answer.text and str(path) not in answer.text


def test_fit_domain_is_not_export_generation_and_stat_change_rejected(saved, monkeypatch):
    observed = fit()
    assert observed['stat_generation'] != capture().frame['generation']
    raw = original._read_at;calls=[]
    def late(directory, name, *args, **kwargs):
        value = raw(directory, name, *args, **kwargs)
        if name == '.aliases.json':
            calls.append(name)
            if len(calls) == 2:
                write_source(saved['root'], 'daily/2037-01-01.json', b'late')
        return value
    monkeypatch.setattr(original, '_read_at', late)
    answer = http(saved, 'fit')
    assert answer.status_code == 409 and answer.json()['metadata_complete'] is False


def test_auth_before_fit_io_and_final_recheck_for_incomplete_diagnostic(saved, monkeypatch):
    monkeypatch.setattr(b, 'MAX_FILES', 1)
    real = b.capture
    def rotate(*args, **kwargs):
        try:return real(*args, **kwargs)
        finally:monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'new-synthetic-admin')
    monkeypatch.setattr(b, 'capture', rotate)
    answer = http(saved, 'fit')
    assert answer.status_code == 403
    assert 'first_violation' not in answer.text


def test_fit_forbids_extra_selectors_and_bounds_encoded_diagnostic(saved):
    for extra in ({'expected_generation':'a'*64},{'part_index':0},{'limit':4096}):
        assert http(saved, 'fit', **extra).status_code == 422
    answer = http(saved, 'fit')
    assert answer.status_code == 200 and len(answer.content) <= 16384
    assert answer.headers['cache-control'] == 'private, no-store'
    assert answer.headers['x-content-type-options'] == 'nosniff'


def test_literal2048_file_limit_and2049th_refusal(saved):
    root = saved['root'];peer = root/'contract_documents'/('b'*64);peer.mkdir(parents=True)
    baseline = fit()['totals']['files']
    for n in range(b.MAX_FILES-baseline):
        (peer/(f'{n:064x}'+'.pdf')).touch()
    exact = fit()
    assert exact['totals']['files'] == 2048
    (peer/('f'*64+'.pdf')).touch()
    response = http(saved, 'fit')
    assert response.status_code == 413
    assert response.json()['first_violation'] == {'metric':'files','kind':None,'cap':2048,'observed':2049,'lower_bound':True}


def test_literal4096_scanned_names_and4097th_refusal(saved):
    root = saved['root'];initial = fit()['totals']['scanned_names']
    for n in range(b.MAX_ENTRIES-initial):
        (root/(f'{n:04d}'+'.ignored')).touch()
    assert fit()['totals']['scanned_names'] == 4096
    (root/'over.ignored').touch()
    response = http(saved, 'fit')
    assert response.status_code == 413
    assert response.json()['first_violation'] == {'metric':'scanned_names','kind':None,'cap':4096,'observed':4097,'lower_bound':True}


def test_literal256_peers_and257th_refusal(saved):
    root = saved['root'];folder = root/'contract_documents';folder.mkdir()
    for n in range(256):(folder/f'{n:064x}').mkdir()
    assert fit()['totals']['peer_dirs'] == 256
    (folder/('f'*64)).mkdir()
    response = http(saved, 'fit')
    assert response.status_code == 413
    assert response.json()['first_violation'] == {'metric':'peer_dirs','kind':None,'cap':256,'observed':257,'lower_bound':True}


def test_anchor_cap_is_incomplete_not_a_truncated_complete_inventory(saved):
    write_source(saved['root'], 'cumulative/.snapshot-activity.json', b'x'*262145)
    response = http(saved,'fit')
    assert response.status_code == 413
    assert response.json()['metadata_complete'] is False and 'totals' not in response.json()
    assert response.json()['first_violation'] == {'metric':'anchor_bytes','kind':'activity','cap':262144,'observed':262145,'lower_bound':True}


def test_fit_inherits_immediate_worker_lease_and_private_incomplete_error(saved):
    lease = b.admit()
    try:
        response = http(saved,'fit')
        assert response.status_code == 409
        assert response.json() == {'schema':b.FIT_SCHEMA,'operation':'fit','metadata_complete':False,'code':'source_busy','first_violation':None}
    finally:lease.close()
    assert http(saved,'fit').status_code == 200


def test_fit_refuses_any_credential_echo_even_in_fixed_kind_names(saved,monkeypatch):
    credential='document_original'
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY',credential)
    response=http(saved,'fit',key=credential)
    assert response.status_code==503 and response.json()['code']=='credential_reflection'
    assert credential not in response.text and 'kinds' not in response.json()


def test_fit_preflight_does_not_serialize_names_extra_fields_or_false_fit(saved):
    import copy
    complete=capture('fit')
    for changed in ('project','violations','fits_current_export','stat_generation'):
        frame=copy.deepcopy(complete.frame)
        if changed=='project':frame['project']='PRIVATE INPUT'
        elif changed=='violations':frame['violations']=[{'metric':'PRIVATE INPUT','kind':None,'cap':1,'observed':2,'lower_bound':False}]
        elif changed=='fits_current_export':frame['fits_current_export']=False
        else:frame['stat_generation']='not-a-generation'
        with pytest.raises(b.BootstrapProblem):b.encode(b.Capture(frame,(),b.MAX_FIT_RESPONSE,0))
