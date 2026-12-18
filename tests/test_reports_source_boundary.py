"""Ordinary identity/finance Source with generated files, never business inputs."""
import ast
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

from openpyxl import Workbook

import developaid_reports_cache_events as events
from developaid_reports_inputs import Ineligible, Manifest
from developaid_reports_saved import Cache, SavedProblem
from developaid_reports_source import Sources

ROOT = Path(__file__).resolve().parents[1]


def source_functions(path, names, namespace):
    tree = ast.parse((ROOT / path).read_text())
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {node.name for node in nodes} == set(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT / path), 'exec'), namespace)
    return namespace


class SourceBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.monitor_root = self.base / 'monitor'
        self.project = self.monitor_root / 'generated-project'
        (self.project / 'baseline').mkdir(parents=True)
        self.sales_root = self.base / 'sales'
        self.sales_root.mkdir()
        self.mapping = {'Generated Project': self.project.name, self.project.name: self.project.name}
        self.monitor = types.SimpleNamespace(_SNAPSHOT_DIR=self.monitor_root,
            _ALIASES_FILE='.aliases.json', _resolved_slug=lambda name: self.mapping[name])
        with patch.dict(sys.modules, {'developaid_monitor': self.monitor}):
            spec = importlib.util.spec_from_file_location('generated_reports_identity', ROOT / 'developaid_contract_identity_store.py')
            self.identity = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.identity)
        self.monitor._project_dir = self.identity.project_root
        self.native_calls = []
        def context(name):
            self.native_calls.append(name)
            with self.identity.namespace(name):
                root = self.identity.project_root(name)
                (root / 'cumulative').mkdir(parents=True, exist_ok=True)
                return {'namespace': root.name, 'generation': 'b' * 64}
        def validate(value):
            if context(value['namespace']) != value:
                raise ValueError('generated context changed')
        metadata = source_functions('developaid_monitor.py', {'finance_baseline_meta'},
            {'json': json, 'Any': object, '_project_dir': self.identity.project_root,
             'FINANCE_META': 'finance_meta.json'})
        self.monitor.finance_baseline_meta = metadata['finance_baseline_meta']
        locked = source_functions('developaid_finance_allocations.py',
            {'_folder', '_sync_directory', 'source_lock'},
            {'os': os, 'stat': stat, 'contextmanager': contextlib.contextmanager,
             'monitor': self.monitor, 'AllocationProblem': ValueError})
        finance_file = source_functions('developaid_monitor_dashboard.py', {'_finance_file'},
            {'monitor': self.monitor, 'Path': Path})['_finance_file']
        financial = source_functions('developaid_reports_finance.py', {'_metadata_digest', 'source_pin'},
            {'hashlib': hashlib, 'json': json, 'MAX_SOURCE_BYTES': 32 * 1024 * 1024,
             'allocations': types.SimpleNamespace(source_lock=locked['source_lock']),
             'dashboard': types.SimpleNamespace(_finance_file=finance_file), 'monitor': self.monitor})
        self.pin = financial['source_pin']
        book = Workbook()
        book.active['A1'] = 'Generated Source'
        self.finance = self.project / 'baseline/finance.xlsx'
        book.save(self.finance)
        book.close()
        self.provider = Sources.__new__(Sources)
        self.provider.core = types.SimpleNamespace(COMMIT='a' * 40, VERSION='generated')
        self.provider.dependencies = 'generated'
        self.provider.monitor, self.provider.identity = self.monitor, self.identity
        self.provider.ledgers = types.SimpleNamespace(snapshot_job_context=context, validate_snapshot_job_context=validate)
        self.provider.finance = types.SimpleNamespace(source_pin=self.pin)
        self.provider.management = types.SimpleNamespace(sales_link=lambda name: None)
        self.provider.sales_store = types.SimpleNamespace(default_dir=lambda: self.sales_root)
        self.provider.legal = types.SimpleNamespace(_seed_file=lambda: self.base / 'absent-seed.json', ensure_seed=lambda name: None)
        self.provider.manifest = Manifest()
        self.params = self.provider.params({'project': 'Generated Project', 'date': '2026-12-15', 'period': 'week'})

    def tearDown(self):
        events.install(None)
        self.temporary.cleanup()

    def test_real_finance_lock_and_pin_support_cold_hit_and_stat_replacement(self):
        builds = []
        def build(params):
            builds.append(params)
            return {'finance_pin': self.pin('Generated Project')}
        cache = Cache(self.base / 'saved', capture=self.provider.capture,
                      normalize=self.provider.normalize, build=build,
                      max_artifact=4096, max_bytes=16384)
        first = cache.wait(self.params)
        old = cache.read(first['_saved_core'], params=self.params)
        second = cache.wait(self.params)
        self.assertEqual(len(builds), 1)
        self.assertEqual(cache.read(second['_saved_core'], params=self.params), old)
        self.assertTrue(self.native_calls)
        self.assertEqual(set(self.native_calls), {'generated-project'})
        info, raw = self.finance.stat(), self.finance.read_bytes()
        replacement = self.finance.with_name('replacement.xlsx')
        replacement.write_bytes(raw)
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, self.finance)
        with self.assertRaises(SavedProblem) as failure:
            cache.read(first['_saved_core'], params=self.params)
        self.assertEqual(failure.exception.code, 'source_changed')
        third = cache.wait(self.params)
        self.assertEqual(len(builds), 2)
        self.assertNotEqual(first['_saved_core']['generation'], third['_saved_core']['generation'])
        self.assertEqual(cache.read(third['_saved_core'], params=self.params), old)

    def test_removed_and_retargeted_contexts_fail_before_any_seed_or_native_creation(self):
        seeded = []
        self.provider.legal.ensure_seed = seeded.append
        shutil.rmtree(self.project)
        for operation in (self.provider.normalize, self.provider.capture):
            with self.assertRaises(Ineligible):
                operation(self.params)
            self.assertFalse(self.project.exists())
        target = self.monitor_root / 'retargeted'
        target.mkdir()
        self.mapping.update({'Generated Project': target.name, target.name: target.name})
        for operation in (self.provider.normalize, self.provider.capture):
            with self.assertRaises(Ineligible):
                operation(self.params)
        self.assertEqual(seeded, [])
        self.assertEqual(self.native_calls, [])
        self.assertEqual(list(target.iterdir()), [])

    def test_normalization_defers_successful_inner_seed_events_until_namespace_unlocks(self):
        notified = []
        @events.after_source_write(project_position=0, project_keyword='project')
        def seed(project):
            self.identity.project_root(project).joinpath('generated-seed-marker').write_text('generated')
        self.provider.legal.ensure_seed = seed
        def notify(project):
            with (self.monitor_root / '.aliases.lock').open('a+b') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle, fcntl.LOCK_UN)
            notified.append(project)
        events.install(notify)
        self.provider.normalize(self.params)
        self.assertEqual(notified, ['Generated Project'])
        self.assertTrue((self.project / 'generated-seed-marker').is_file())


if __name__ == '__main__':
    unittest.main()
