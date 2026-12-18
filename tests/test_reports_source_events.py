"""Generated Source event tests; no application, native reader or real files."""
from __future__ import annotations

import ast
import contextlib
import datetime
import fcntl
import hashlib
import importlib.util
import io
import json
import multiprocessing
from pathlib import Path
import sys
import types
import re

import pytest

import developaid_reports_cache_events as events

ROOT = Path(__file__).resolve().parents[1]
INVENTORY = json.loads((ROOT / 'docs/reports_pwa_source_hooks.json').read_text())


@pytest.fixture(autouse=True)
def reset_notifier():
    events.install(None)
    yield
    events.install(None)


def _forked_fresh_native_writer(output, inherited_seen):
    events.notify_source_changed('inherited')
    before_install = list(inherited_seen)
    fresh = []
    events.install(fresh.append)
    @events.after_source_write(project_position=0, project_keyword='project')
    def write(project):
        return 'accepted'
    assert write('child') == 'accepted'
    output.send({'inherited': before_install, 'fresh': fresh})
    output.close()


def test_fork_drops_parent_callback_and_pending_scope_but_accepts_fresh_child_install():
    ctx = multiprocessing.get_context('fork')
    receive, output = ctx.Pipe(duplex=False)
    parent_seen = []
    events.install(parent_seen.append)
    worker = ctx.Process(target=_forked_fresh_native_writer, args=(output, parent_seen))
    try:
        with events._scope() as pending:
            pending.add('parent-accepted')
            worker.start()
            output.close()
            worker.join(3)
            assert worker.exitcode == 0
            assert receive.poll(1)
            assert receive.recv() == {'inherited': [], 'fresh': ['child']}
            assert parent_seen == []
        assert parent_seen == ['parent-accepted']
    finally:
        if worker.pid is not None and worker.is_alive():
            worker.terminate()
            worker.join(3)
        receive.close()
        output.close()
def load_source(name, path, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def engine_text(tmp_path, monkeypatch):
    # Engine parts are expanded through the repository's supported text helper;
    # they are never imported or executed as standalone engine modules.
    helper = load_source('generated_engine_source', ROOT / 'tests/engine_source.py', monkeypatch)
    expansion = tmp_path / 'engine-text'
    (expansion / 'engine').mkdir(parents=True)
    (expansion / 'main_legacy.py').write_text('_engine_part("monitor_cumulative")\n')
    (expansion / 'engine/monitor_cumulative.py').write_text(
        (ROOT / 'engine/monitor_cumulative.py').read_text())
    monkeypatch.setattr(helper, 'ROOT', expansion)
    return helper.engine_source()


def event_decorator(node):
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'after_source_write'


def canonical_ast(node):
    """Keep every AST field, including empties, independent of dump defaults."""
    if isinstance(node, ast.AST):
        fields = list(ast.iter_fields(node))
        # Python 3.12 introduced this final field. A 3.11 AST has no field at
        # all; its equivalent meaning is the same empty type-parameter list.
        # Preserve explicitly present values, including nonempty and None.
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and not any(name == 'type_params' for name, _ in fields)):
            fields.append(('type_params', getattr(node, 'type_params', [])))
        return [type(node).__name__, [[name, canonical_ast(value)]
                                     for name, value in fields]]
    if isinstance(node, list):
        return ['list', [canonical_ast(value) for value in node]]
    return [type(node).__name__, repr(node)]


def ast_digest(node):
    serialized = json.dumps(canonical_ast(node), ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(serialized.encode()).hexdigest()


def function(path, name):
    return next(node for node in ast.parse((ROOT / path).read_text()).body
                if isinstance(node, ast.FunctionDef) and node.name == name)


def assert_available(*paths):
    for path in paths:
        with path.open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(handle, fcntl.LOCK_UN)


def test_complete_inventory_explicit_bindings_and_outer_decorator_order():
    expected = {(row['path'], row['function']): row for row in INVENTORY['hooks']}
    actual = set()
    for path in INVENTORY['source_paths']:
        for node in ast.parse((ROOT / path).read_text()).body:
            if not isinstance(node, ast.FunctionDef):
                continue
            decorators = [d for d in node.decorator_list if event_decorator(d)]
            if not decorators:
                continue
            assert len(decorators) == 1 and node.decorator_list[0] is decorators[0]
            row = expected[(path, node.name)]
            args = {kw.arg: kw.value for kw in decorators[0].keywords}
            assert ast.literal_eval(args['project_position']) == row['project_position']
            assert ast.literal_eval(args['project_keyword']) == row['project_keyword']
            assert row['post_lock_proof']
            actual.add((path, node.name))
    assert actual == set(expected)


@pytest.mark.parametrize(('path', 'name', 'expected'), [
    (path, name, digest)
    for path, functions in INVENTORY['baseline_function_ast_sha256'].items()
    for name, digest in functions.items()
])
def test_domain_semantics_locks_permissions_and_errors_stay_unchanged(path, name, expected):
    # Pin only affected writers, so the separately owned report collector can
    # evolve without changing this Source-write semantics contract.
    current_name = '_monitor_cumulative_execute_scoped' if path == 'engine/monitor_cumulative.py' else name
    node = function(path, current_name)
    node.name = name
    node.decorator_list = [d for d in node.decorator_list if not event_decorator(d)]
    class RestoreCommit(ast.NodeTransformer):
        def visit_Call(self, call):
            self.generic_visit(call)
            if isinstance(call.func, ast.Name) and call.func.id in {'_commit_unit_declaration', '_commit_header_confirmation', '_commit_document_metadata'}:
                helper = call.func.id
                if helper == '_commit_document_metadata':
                    call.func = ast.Name(id='_write', ctx=ast.Load())
                else:
                    call.func = ast.Attribute(value=ast.Name(id='versions' if helper == '_commit_unit_declaration' else 'os', ctx=ast.Load()), attr='_atomic' if helper == '_commit_unit_declaration' else 'replace', ctx=ast.Load())
                call.args = call.args[1:]
            return call
    node = RestoreCommit().visit(node)
    assert ast_digest(node) == expected


@pytest.mark.parametrize('definition', [
    'def generated():\n    pass\n',
    'async def generated():\n    pass\n',
    'class Generated:\n    pass\n',
])
def test_canonical_ast_preserves_legacy_absence_and_explicit_type_parameters(definition):
    node = ast.parse(definition).body[0]
    present = canonical_ast(node)
    if hasattr(node, 'type_params'):
        del node.type_params
    assert canonical_ast(node) == present
    assert dict(present[1])['type_params'] == ['list', []]
    node.type_params = [ast.Name(id='GeneratedType', ctx=ast.Load())]
    assert canonical_ast(node) != present
    assert dict(canonical_ast(node)[1])['type_params'] == canonical_ast(node.type_params)
    node.type_params = None
    assert dict(canonical_ast(node)[1])['type_params'] == ['NoneType', 'None']
    assert canonical_ast(node) != present


def test_canonical_ast_keeps_empty_fields_types_and_semantic_changes():
    original = ast.parse('def generated(value=None):\n    return value\n').body[0]
    fields = dict(canonical_ast(original)[1])
    assert fields['decorator_list'] == ['list', []]
    assert fields['returns'] == ['NoneType', 'None']
    assert canonical_ast(False) != canonical_ast(0)
    assert canonical_ast(b'generated') != canonical_ast('generated')
    changed = ast.parse('def generated(value=False):\n    return value\n').body[0]
    assert ast_digest(original) != ast_digest(changed)


@pytest.mark.parametrize(('path', 'name', 'result', 'expected'), [
    ('developaid_monitor.py', 'approve_schedule_version', {'unchanged': True}, False),
    ('developaid_monitor.py', 'approve_schedule_version', {'unchanged': False}, True),
    ('developaid_monitor_ledgers.py', 'store_archive', {'duplicate': True}, False),
    ('developaid_monitor_ledgers.py', 'store_archive', {'duplicate': False}, True),
    ('developaid_site_photos.py', 'store', {'duplicate': True}, False),
    ('developaid_site_photos.py', 'store', {}, True),
    ('developaid_contract_files.py', 'store', {'already': True, 'restored': False}, False),
    ('developaid_contract_files.py', 'store', {'already': True, 'restored': True}, True),
    ('developaid_contract_files.py', 'store', {'already': False}, True),
    ('developaid_contract_pdf_intake.py', 'commit', {'already': True}, False),
    ('developaid_contract_pdf_intake.py', 'commit', {'already': False}, True),
    ('developaid_monitor_merge.py', 'merge', {'applied': False}, False),
    ('developaid_monitor_merge.py', 'merge', {'applied': True}, True),
])
def test_exact_source_success_predicates_suppress_noop_and_keep_result(path, name, result, expected):
    decorator = next(d for d in function(path, name).decorator_list if event_decorator(d))
    wrap = eval(compile(ast.Expression(decorator), '<Source event decorator>', 'eval'), {'after_source_write': events.after_source_write})
    got = []
    events.install(got.append)
    wrapped = wrap(lambda project: result)
    assert wrapped('generated-project') is result
    assert got == ([None if path.endswith('merge.py') else 'generated-project'] if expected else [])
    got.clear()
    def rejected(project):
        raise ValueError('generated rejection')
    with pytest.raises(ValueError, match='generated rejection'):
        wrap(rejected)('generated-project')
    assert got == []


@pytest.fixture
def notes(tmp_path, monkeypatch):
    monitor = types.ModuleType('developaid_monitor')
    def folder(project):
        root = tmp_path / project
        root.mkdir(exist_ok=True)
        return root
    monitor._project_dir = folder
    monitor._inside = lambda root, name: root / name
    monkeypatch.setitem(sys.modules, monitor.__name__, monitor)
    return load_source('developaid_project_notes', ROOT / 'developaid_project_notes.py', monkeypatch)


def test_real_note_journal_commit_read_noop_failure_and_notifier_failure(notes, tmp_path):
    got = []
    journal = tmp_path / 'generated' / 'notes/log.jsonl'
    def notify(project):
        assert_available(journal)
        got.append(project)
    events.install(notify)
    row = notes.add('generated', 'Generated topic', 'Generated text', 'fixture')
    assert got == ['generated']
    got.clear()
    assert notes.notes('generated')[0]['id'] == row['id']
    with pytest.raises(ValueError, match='ничего не изменилось'):
        notes.update('generated', row['id'], 'fixture')
    with pytest.raises(ValueError):
        notes.add('generated', '', '', 'fixture')
    assert got == []
    events.install(lambda project: (_ for _ in ()).throw(RuntimeError('generated notifier failure')))
    updated = notes.update('generated', row['id'], 'fixture', text='Changed generated text')
    assert updated['version'] == 2 and notes.notes('generated')[0]['text'] == 'Changed generated text'


def test_real_photo_duplicate_and_reads_do_not_refresh(notes, tmp_path, monkeypatch):
    photos = load_source('generated_site_photos', ROOT / 'developaid_site_photos.py', monkeypatch)
    got = []
    events.install(got.append)
    original = b'\x89PNG\r\n\x1a\nGenerated fixture bytes'
    row = photos.store('generated', original, 'generated_photo', '2026-01-02')
    assert got == ['generated'] and row['id'] == 'generated_photo'
    got.clear()
    assert photos.store('generated', original, 'generated_photo', '2026-01-02')['duplicate']
    assert photos.photos('generated') and photos.read('generated', 'generated_photo') == original
    assert got == []
    photos.select('generated', 'generated_photo', False, 'fixture')
    assert got == ['generated']


def test_real_sales_save_global_event_after_lock_and_failed_replace_does_not_notify(tmp_path, monkeypatch):
    sales = load_source('generated_sales_store', ROOT / 'market_search/sales_store.py', monkeypatch)
    got = []
    lock = sales._path(tmp_path, 'Generated sales').with_suffix('.sources.lock')
    def notify(project):
        assert_available(lock)
        got.append(project)
    events.install(notify)
    result = sales.save(tmp_path, 'Generated sales', {'plan': {'generated': 1}}, 'generated.json')
    assert got == [None] and result['sources']['plan']['data'] == {'generated': 1}
    got.clear()
    assert sales.load(tmp_path, 'Generated sales') == result and got == []
    def fail(*args):
        raise OSError('generated replace failure')
    monkeypatch.setattr(sales, '_replace', fail)
    with pytest.raises(OSError, match='generated replace failure'):
        sales.save(tmp_path, 'Generated sales', {'plan': {'generated': 2}}, 'generated.json')
    assert got == [] and sales.load(tmp_path, 'Generated sales') == result


def test_legal_document_actual_commit_duplicate_noop_and_postlock_notification(notes, tmp_path, monkeypatch):
    legal = load_source('generated_legal_cases', ROOT / 'developaid_legal_cases.py', monkeypatch)
    lock_path = tmp_path / 'generated-source.lock'
    got = []
    def notify(project):
        assert_available(lock_path)
        metadata = list((tmp_path / 'generated/legal/docs').glob('*.json'))
        assert len(metadata) == 1 and json.loads(metadata[0].read_text())['sha256']
        got.append(project)
    events.install(notify)
    @events.after_source_write(project_position=0, project_keyword='project', success=lambda result: False)
    def source_scope(project, data, filename):
        with lock_path.open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            result = legal.store_document(project, data, filename, 'fixture')
            assert got == []
            return result
    original = b'Generated legal document bytes; no parser is called'
    first = source_scope('generated', original, 'generated.docx')
    assert got == ['generated']
    got.clear()
    folder = tmp_path / 'generated/legal/docs'
    before = {path.name: path.read_bytes() for path in folder.iterdir()}
    duplicate = source_scope('generated', original, 'renamed.docx')
    assert duplicate == first and got == []
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before
    with pytest.raises(ValueError):
        legal.store_document('generated', original, 'generated.txt', 'fixture')
    assert got == []
    def fail(*args):
        raise OSError('generated metadata commit failure')
    monkeypatch.setattr(legal, '_write', fail)
    with pytest.raises(OSError, match='generated metadata commit failure'):
        legal.store_document('generated', b'Different generated document bytes', 'second.docx', 'fixture')
    assert got == []


def test_installed_dashboard_upload_writers_refresh_sales_and_proposal_sources(notes, tmp_path):
    from openpyxl import Workbook
    monitor = sys.modules['developaid_monitor']
    monitor._iso = lambda value: str(value)
    def selected(path, names, namespace):
        tree = ast.parse((ROOT / path).read_text())
        defs = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        unit = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *defs], type_ignores=[])
        namespace['after_source_write'] = events.after_source_write
        exec(compile(ast.fix_missing_locations(unit), str(ROOT / path), 'exec'), namespace)
        return namespace
    graph = selected('developaid_monitor_schedule_graph.py', {'store_reference'},
                     {'monitor': monitor, 're': re, 'json': json})
    def sales_dir(project):
        folder = monitor._project_dir(project) / 'sales'
        folder.mkdir(exist_ok=True)
        return folder
    legacy = lambda *args: (_ for _ in ()).throw(AssertionError('installed path must replace legacy writer'))
    monitor.store_sales_file = monitor.store_proposal = monitor.build = legacy
    dashboard = selected('developaid_monitor_dashboard.py', {'_store_sales_file', '_store_proposal', 'install'},
                         {'monitor': monitor, 'io': io, '_sales_dir': sales_dir,
                          'schedule_graph': types.SimpleNamespace(**graph), '_INSTALLED': False, '_build': legacy})
    dashboard['install']()
    assert monitor.store_sales_file is dashboard['_store_sales_file']
    assert monitor.store_proposal is dashboard['_store_proposal']
    assert dashboard['_ORIGINAL_STORE_SALES_FILE'] is legacy
    wb = Workbook()
    wb.active.title = 'Продажи'
    wb.active['A1'] = 'Generated sales fixture'
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    raw = stream.getvalue()
    got = []
    expected_files = []
    def notify(project):
        assert all(path.is_file() for path in expected_files)
        got.append(project)
    events.install(notify)
    expected_files[:] = [tmp_path / 'generated/sales/2026-01-02.xlsx']
    result = monitor.store_sales_file('generated', raw, '2026-01-02')
    assert result['stored'] is True and got == ['generated']
    assert expected_files[0].read_bytes() == raw
    got.clear()
    with pytest.raises(FileExistsError):
        monitor.store_sales_file('generated', raw, '2026-01-02')
    bad = Workbook()
    stream = io.BytesIO()
    bad.save(stream)
    bad.close()
    with pytest.raises(ValueError, match='не найден лист продаж'):
        monitor.store_sales_file('generated', stream.getvalue(), '2026-01-03')
    assert got == []
    expected_files[:] = [tmp_path / 'generated/baseline/pm.xlsx']
    assert monitor.store_proposal('generated', raw, 'Generated', '2026-01-01', '__PM__', '2026-01-02')['stored'] == 'pm'
    assert got == ['generated'] and expected_files[0].read_bytes() == raw
    got.clear()
    expected_files[:] = [tmp_path / 'generated/baseline/rebaseline/2026-01-02.Generated.xlsx',
                         tmp_path / 'generated/baseline/rebaseline/2026-01-02.Generated.json']
    assert monitor.store_proposal('generated', raw, 'Generated', '2026-01-01', 'Generated', '2026-01-02')['stored'] == 'rebaseline'
    assert got == ['generated'] and json.loads(expected_files[1].read_text())['sheet'] == 'Generated'


@pytest.mark.parametrize('outcome', ['ok', 'presentation-false', 'after-commit-error'])
def test_exact_engine_adapter_defers_inner_commits_until_identity_binding_and_read_seal_close(notes, tmp_path, monkeypatch, outcome):
    text = engine_text(tmp_path, monkeypatch)
    tree = ast.parse(text)
    selected = [node for node in tree.body if (isinstance(node, ast.FunctionDef) and node.name in {'_monitor_cumulative_execute', '_monitor_cumulative_source_write'}) or (isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == '_CUMULATIVE_SOURCE_WRITES' for t in node.targets))]
    lock_paths = [tmp_path / name for name in ['identity.lock', 'binding.lock', 'read-seal.lock']]
    got = []
    def notify(project):
        assert_available(*lock_paths)
        got.append(project)
    events.install(notify)
    def scoped(operation, payload, archive):
        with contextlib.ExitStack() as stack:
            for path in lock_paths:
                handle = stack.enter_context(path.open('a+b'))
                fcntl.flock(handle, fcntl.LOCK_EX)
            if operation == 'documents':
                return {'ok': True, 'read_only': True}
            if operation == 'document-upload':
                notes.add(payload['project'], 'Generated commit', 'Generated Source', 'fixture')
                assert got == []
                if outcome == 'after-commit-error':
                    raise ValueError('generated presentation failure')
                return {'ok': outcome != 'presentation-false'}
            return {'ok': False}
    namespace = {'after_source_write': events.after_source_write, '_monitor_cumulative_execute_scoped': scoped}
    exec(compile(ast.fix_missing_locations(ast.Module(body=selected, type_ignores=[])), '<expanded engine adapter>', 'exec'), namespace)
    execute = namespace['_monitor_cumulative_execute']
    assert execute('documents', {'project': 'generated'})['read_only'] and got == []
    if outcome == 'after-commit-error':
        with pytest.raises(ValueError, match='generated presentation failure'):
            execute('document-upload', {'project': 'generated'})
    else:
        assert execute('document-upload', {'project': 'generated'}) == {'ok': outcome == 'ok'}
    assert got == ['generated'] and notes.notes('generated')


def test_unit_read_is_noop_and_declaration_notifies_only_after_source_lock(tmp_path, monkeypatch):
    baseline = tmp_path / 'baseline'
    baseline.mkdir()
    raw = b'Generated source bytes, not a financial workbook'
    (baseline / 'finance.xlsx').write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    meta = baseline / 'finance_meta.json'
    meta.write_text(json.dumps({'source_sha256': digest}))
    monitor = types.ModuleType('developaid_monitor')
    monitor._project_dir = lambda project: tmp_path
    monitor.FINANCE_META = 'finance_meta.json'
    monitor.finance_baseline_meta = lambda project: json.loads(meta.read_text())
    allocations = types.ModuleType('developaid_finance_allocations')
    lock_path = tmp_path / 'finance.lock'
    @contextlib.contextmanager
    def locked(project):
        with lock_path.open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield
    allocations.source_lock = locked
    versions = types.ModuleType('developaid_schedule_versions')
    versions._atomic = lambda path, data: path.write_bytes(data)
    for module in [monitor, allocations, versions]:
        monkeypatch.setitem(sys.modules, module.__name__, module)
    units = load_source('generated_finance_units', ROOT / 'developaid_finance_units.py', monkeypatch)
    got = []
    def notify(project):
        assert_available(lock_path)
        got.append(project)
    events.install(notify)
    assert units.configure('generated')['money_unit'] is None and got == []
    result = units.configure('generated', 'руб.', expected_source_sha256=digest)
    assert result['money_unit']['unit'] == 'руб.' and got == ['generated']
    got.clear()
    assert units.configure('generated')['money_unit']['unit'] == 'руб.' and got == []
    with pytest.raises(ValueError):
        units.configure('generated', 'руб.', expected_source_sha256='0' * 64)
    assert got == []


def test_identical_header_confirmation_does_not_notify_and_changed_commit_unlocks(notes, tmp_path, monkeypatch):
    header = load_source('generated_header_confirmation', ROOT / 'developaid_monitor_header_confirmations.py', monkeypatch)
    snapshot = {'snapshot_id': '2026-01-01-' + 'a' * 64, 'ledgers': [
        {'file_sha256': 'b' * 64, 'source': {'filename': 'generated.xlsx', 'sheet': 'Generated'},
         'contract_date_evidence': [{'source': {'cell': 'B2'}, 'raw': 'Generated date text'}]}]}
    fields = {'filename': 'generated.xlsx', 'file_sha256': 'b' * 64, 'sheet': 'Generated', 'cell': 'B2', 'raw': 'Generated date text', 'contract_date': datetime.date.today().isoformat()}
    lock = tmp_path / 'generated' / 'cumulative_header_dates.lock'
    got = []
    def notify(project):
        assert_available(lock)
        got.append(project)
    events.install(notify)
    first = header.confirm('generated', snapshot, **fields)
    assert got == ['generated']
    got.clear()
    assert header.confirm('generated', snapshot, **fields) == first and got == []
    with pytest.raises(header.ConfirmationProblem):
        header.confirm('generated', snapshot, **dict(fields, cell='C9'))
    assert got == []
