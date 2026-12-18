"""OWNED metadata/bytes and stubbed native calls only; no real model/scan reads."""
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys

import pytest

import contracts_body_ocr_model as model
import pdf_ocr
import developaid_contract_scan as scan
from scripts import install_contracts_body_ocr_model as installer
from tests.test_contract_native_scan_producer import native_pages  # noqa: F401


def test_only_body_caller_gets_the_explicit_scope(native_pages, monkeypatch):
    scopes = []
    original = pdf_ocr._capture_profile
    def selected(capture):
        scopes.append((capture.get('model_scope'), capture['psm'], capture['require_header']))
        return original(capture)
    monkeypatch.setattr(pdf_ocr, '_capture_profile', selected)
    scan.read(b'%PDF-OWNED', 2)
    scan.read_body(b'%PDF-OWNED', 2)
    assert scopes == [(None, 11, True), ('contracts_body', 11, False)]


def test_body_selection_does_not_follow_global_prefix_or_leak_to_default(monkeypatch):
    calls = []
    monkeypatch.setenv('TESSDATA_PREFIX', '/OWNED/default')
    monkeypatch.setenv('DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR', '/OWNED/body')
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda **kw: calls.append(kw) or object())
    before = dict(os.environ)
    with pdf_ocr.capture_words(psm=11) as default:
        pdf_ocr._capture_profile(default)
        with pdf_ocr.capture_words(require_header=False, psm=11, model_scope='contracts_body') as body:
            pdf_ocr._capture_profile(body)
            assert pdf_ocr._WORD_CAPTURE.get() is body
        assert pdf_ocr._WORD_CAPTURE.get() is default
        pdf_ocr._capture_profile(default)
    assert pdf_ocr._WORD_CAPTURE.get() is None and dict(os.environ) == before
    pin = model.load_manifest()['model']
    assert calls == [{'psm': 11}, {'psm': 11, 'tessdata_dir': '/OWNED/body',
        'model_pin': {k: pin[k] for k in ('sha256', 'bytes')}}, {'psm': 11}]


def test_concurrent_capture_contexts_keep_separate_profiles(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    barrier = threading.Barrier(2)
    monkeypatch.setenv('DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR', '/OWNED/body')
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda **kw: dict(kw))
    def run(body):
        options = dict(require_header=False, psm=11, model_scope='contracts_body') if body else dict(psm=11)
        with pdf_ocr.capture_words(**options) as capture:
            barrier.wait(timeout=2)
            value = pdf_ocr._capture_profile(capture)
            assert pdf_ocr._WORD_CAPTURE.get() is capture
        assert pdf_ocr._WORD_CAPTURE.get() is None
        return value
    with ThreadPoolExecutor(max_workers=2) as pool:
        body, default = list(pool.map(run, (True, False)))
    assert body['tessdata_dir'] == '/OWNED/body' and default == {'psm': 11}


@pytest.mark.parametrize('options', [dict(model_scope='other'),
    dict(model_scope='contracts_body'), dict(psm=11, model_scope='contracts_body')])
def test_body_scope_cannot_be_guessed_from_psm_or_used_for_a_header(options):
    with pytest.raises(ValueError):
        with pdf_ocr.capture_words(**options):
            pytest.fail('invalid capture accepted')


def test_missing_body_selector_does_not_discover_or_fall_back(native_pages, monkeypatch):
    monkeypatch.delenv('DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR')
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda **kw: pytest.fail('No asset discovery/fallback'))
    monkeypatch.setattr(pdf_ocr, '_recognized_header_fallback', lambda *_: pytest.fail('No header retry'))
    result = scan.read_body(b'%PDF-OWNED', 2)
    assert result['scan_body']['observed_pages'] == []
    assert 'runtime_profile_unavailable' in result['scan_body']['errors']


def test_explicit_child_environment_uses_only_infrastructure_allowlist(monkeypatch):
    monkeypatch.setenv('TESSDATA_PREFIX', '/OWNED/global')
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'OWNED-DUMMY-NOT-REAL')
    monkeypatch.setenv('OPENAI_API_KEY', 'OWNED-DUMMY-NOT-REAL')
    monkeypatch.setenv('DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR', '/OWNED/body')
    before = dict(os.environ)
    default, body = pdf_ocr._native_environment(), pdf_ocr._native_environment('/OWNED/body')
    assert default['TESSDATA_PREFIX'] == '/OWNED/global' and body['TESSDATA_PREFIX'] == '/OWNED/body'
    assert set(body) == {'PATH', 'LANG', 'LC_ALL', 'OMP_THREAD_LIMIT', 'OMP_NUM_THREADS',
                         'OPENBLAS_NUM_THREADS', 'TESSDATA_PREFIX'}
    assert dict(os.environ) == before


@pytest.fixture
def owned_profile(monkeypatch, tmp_path):
    engine, renderer = tmp_path/'engine.py', tmp_path/'renderer.py'
    engine.write_text('# OWNED not executed\n'); renderer.write_text('# OWNED not imported\n')
    directory = tmp_path/'body'; directory.mkdir()
    pin = model.load_manifest()['model']
    calls, assets = [], []
    state = {'sha256': pin['sha256'], 'bytes': pin['bytes'], 'reported_dir': directory, 'missing': False}
    monkeypatch.setattr(pdf_ocr.shutil, 'which', lambda *_: str(engine))
    monkeypatch.setitem(sys.modules, 'pymupdf', SimpleNamespace(__file__=str(renderer), VersionBind='OWNED'))
    def asset(path, maximum, pins):
        assets.append(str(path))
        if Path(path).name == 'rus.traineddata':
            if state['missing']: raise FileNotFoundError('OWNED missing')
            pins[str(path)] = (1, 2, 0o100444, 1, state['bytes'], 3, 4)
            return state['sha256']
        return 'a'*64
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        kwargs['stdout_path'].write_text('List of available languages in "'+str(state['reported_dir'])+'" (1):\nrus\n'
            if '--list-langs' in argv else 'tesseract OWNED\n')
    monkeypatch.setattr(pdf_ocr, '_asset_digest', asset)
    monkeypatch.setattr(pdf_ocr, '_limited_run', run)
    monkeypatch.setenv('TESSDATA_PREFIX', '/OWNED/CONFLICTING_GLOBAL')
    return directory, pin, state, calls, assets


def test_profile_discovery_is_explicit_pinned_and_public_schema_unchanged(owned_profile):
    directory, pin, state, calls, assets = owned_profile
    result = pdf_ocr._word_profile(psm=11, tessdata_dir=str(directory), model_pin=pin)
    assert all(kw['tessdata_dir'] == str(directory) for _, kw in calls)
    assert calls[0][0][1:] == ['--tessdata-dir', str(directory), '--list-langs']
    assert result['tessdata_dir'] == str(directory) and result['public']['model_sha256'] == pin['sha256']
    assert set(result['public']) == {'engine','engine_version','engine_sha256','model_sha256','renderer',
        'renderer_version','renderer_module_sha256','configuration','accuracy_accepted','profile_sha256'}
    assert result['public']['configuration']['psm'] == 11 and result['public']['accuracy_accepted'] is False


@pytest.mark.parametrize('failure', ['sha', 'size', 'missing', 'directory'])
def test_explicit_profile_refuses_wrong_or_missing_model_without_default(owned_profile, failure, tmp_path):
    directory, pin, state, calls, assets = owned_profile
    if failure == 'sha': state['sha256'] = '0'*64
    if failure == 'size': state['bytes'] -= 1
    if failure == 'missing': state['missing'] = True
    if failure == 'directory':
        other = tmp_path/'other'; other.mkdir(); state['reported_dir'] = other
    with pytest.raises((pdf_ocr.Unavailable, OSError)):
        pdf_ocr._word_profile(psm=11, tessdata_dir=str(directory), model_pin=pin)
    assert all(kw['tessdata_dir'] == str(directory) for _, kw in calls)


def test_actual_command_and_child_prefix_use_the_same_body_directory(monkeypatch):
    calls = []
    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        base = Path(argv[2]); base.with_suffix('.txt').write_bytes(b'OWNED')
        base.with_suffix('.tsv').write_bytes(b'OWNED-TSV')
    monkeypatch.setattr(pdf_ocr, '_limited_run', run)
    p = {'public': {'configuration': {'psm': 11}}, 'engine_path':'OWNED_NOT_EXECUTED',
         'tessdata_dir':'/OWNED/body', 'asset_stamps':{}}
    value = pdf_ocr._recognized_words(b'OWNED-NOT-IMAGE', {'profile':p,'psm':11,'model_scope':'contracts_body'})
    assert len(calls) == 1 and calls[0][0][3:5] == ['--tessdata-dir','/OWNED/body']
    assert calls[0][1]['tessdata_dir'] == '/OWNED/body' and value['text'] == 'OWNED'


def test_changed_asset_stamp_is_not_published(monkeypatch, tmp_path):
    asset = tmp_path/'owned.json'; asset.write_bytes(b'{}')
    p = {'public':{'configuration':{'psm':11}}, 'engine_path':'OWNED', 'tessdata_dir':'/OWNED/body',
         'asset_stamps':{str(asset):pdf_ocr._stamp(asset.lstat())}}
    def run(argv, **kwargs):
        base = Path(argv[2]); base.with_suffix('.txt').write_bytes(b'OWNED')
        base.with_suffix('.tsv').write_bytes(b'OWNED-TSV'); asset.write_bytes(b'{"changed":true}')
    monkeypatch.setattr(pdf_ocr, '_limited_run', run)
    with pytest.raises(pdf_ocr.Unavailable, match='изменилось'):
        pdf_ocr._recognized_words(b'OWNED-NOT-IMAGE', {'profile':p,'psm':11,'model_scope':'contracts_body'})


def test_cache_currentness_never_resolves_the_model_selector(native_pages, monkeypatch):
    from tests.test_contract_native_scan_producer import record
    value = record()
    monkeypatch.setenv('DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR', '/OWNED/NOT_DISCOVERED')
    monkeypatch.setattr(model, 'load_manifest', lambda: pytest.fail('Pure currentness cannot read model metadata'))
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda **kw: pytest.fail('Pure currentness cannot discover assets'))
    assert scan.body_current(value)


@pytest.mark.parametrize('bad', [[], {}, {'model':None}])
def test_broken_model_manifest_is_a_truthful_unavailable_input(tmp_path, bad):
    path = tmp_path/'manifest.json'; path.write_text(json.dumps(bad))
    with pytest.raises(ValueError): model.load_manifest(path)


def owned_install(tmp_path):
    metadata = model.load_manifest()
    payload, license_bytes = b'OWNED SYNTHETIC METADATA, NOT A TRAINED MODEL', b'OWNED LICENSE TEXT'
    metadata['model'].update(sha256=hashlib.sha256(payload).hexdigest(), bytes=len(payload))
    metadata['directory'] = '/opt/developaid/ocr/contracts-body/'+metadata['model']['sha256']
    metadata['license']['sha256'] = hashlib.sha256(license_bytes).hexdigest()
    manifest_path, license_path, source = tmp_path/'manifest.json', tmp_path/'license.txt', tmp_path/'source.bin'
    manifest_path.write_text(json.dumps(metadata)); license_path.write_bytes(license_bytes); source.write_bytes(payload)
    return metadata, payload, manifest_path, license_path, source


def test_build_installer_checks_own_bytes_before_atomic_readonly_publication(tmp_path, monkeypatch):
    metadata, payload, manifest_path, license_path, source = owned_install(tmp_path)
    monkeypatch.setattr(installer.urllib.request, 'build_opener', lambda *_: pytest.fail('Retained input needs no network'))
    destination = tmp_path/'installed'
    result = installer.install(manifest_path, license_path, source=source, destination=destination)
    assert result['sha256'] == metadata['model']['sha256']
    assert [p.name for p in destination.iterdir()] == ['rus.traineddata']
    assert (destination/'rus.traineddata').read_bytes() == payload
    assert (destination/'rus.traineddata').stat().st_mode & 0o777 == 0o444
    assert destination.stat().st_mode & 0o777 == 0o555


@pytest.mark.parametrize('failure', ['sha', 'size', 'license'])
def test_build_installer_refuses_a_present_but_unpinned_artifact(tmp_path, failure):
    metadata, payload, manifest_path, license_path, source = owned_install(tmp_path)
    if failure == 'sha': metadata['model']['sha256'] = '0'*64; metadata['directory'] = '/opt/developaid/ocr/contracts-body/'+'0'*64
    if failure == 'size': metadata['model']['bytes'] += 1
    if failure == 'license': metadata['license']['sha256'] = '0'*64
    manifest_path.write_text(json.dumps(metadata)); destination = tmp_path/'installed'
    with pytest.raises(ValueError): installer.install(manifest_path, license_path, source=source, destination=destination)
    assert not (destination/'rus.traineddata').exists()


def test_fixed_official_transport_is_stubbed_and_not_reconstructed(tmp_path, monkeypatch):
    metadata, payload, manifest_path, license_path, source = owned_install(tmp_path)
    calls = []
    timeouts = []
    import io
    class Response(io.BytesIO):
        status = 200
        headers = {'Content-Length':str(len(payload))}
        fp = SimpleNamespace(raw=SimpleNamespace(_sock=SimpleNamespace(settimeout=timeouts.append)))
        def isclosed(self):
            return self.tell() == len(payload)
        def read1(self, size):
            assert not self.isclosed()
            return super().read1(size)
    def open(request, timeout):
        calls.append((request.full_url, timeout)); return Response(payload)
    monkeypatch.setattr(installer.urllib.request, 'build_opener',
        lambda handler: SimpleNamespace(open=open))
    installer.install(manifest_path, license_path, destination=tmp_path/'installed')
    assert len(calls) == 1 and calls[0][0] == metadata['model']['url'] and 0 < calls[0][1] <= 60
    assert timeouts and all(0 < timeout <= calls[0][1] for timeout in timeouts)
    assert installer.NoRedirect().redirect_request(None,None,None,None,None,None) is None


def test_manifest_license_and_docker_selector_agree_without_model_probe():
    metadata = model.load_manifest()
    root = Path(__file__).parents[1]
    assert metadata['model']['sha256'] == '681be2c2bead1bc7bd235df88c44e8e60ae73ae866840c0ad4e3b4c247bd37c2'
    assert metadata['model']['bytes'] == 19920885
    license_bytes = (root/'third_party/licenses/tesseract-tessdata-Apache-2.0.txt').read_bytes()
    assert hashlib.sha256(license_bytes).hexdigest() == metadata['license']['sha256']
    docker = (root/'Dockerfile').read_text()
    assert 'ENV '+metadata['environment_selector']+'='+metadata['directory'] in docker
    assert 'ENV TESSDATA_PREFIX=' not in docker and 'tesseract-ocr-rus tesseract-ocr-eng' in docker
