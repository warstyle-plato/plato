"""Generated failure branches only; no Source producer, engine or real inputs."""
import ast
import copy
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

import developaid_reports_build_state as state

ROOT = Path(__file__).resolve().parents[1]


def fail(*args, **kwargs):
    raise OSError('generated transient source read')


def function(path, name, **scope):
    tree = ast.parse((ROOT / path).read_text())
    node = next(item for item in tree.body if isinstance(item, ast.FunctionDef) and item.name == name)
    node.decorator_list = []
    namespace = {'Path': Path, 'datetime': dt, 'dt': dt, 'Any': object, 'json': json, **scope}
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<generated-source-error-branch>', 'exec'), namespace)
    return namespace[name]


class EligibilityTests(unittest.TestCase):
    def compare(self, call, label):
        ordinary = copy.deepcopy(call())
        with state.capture() as failures:
            captured = call()
        self.assertEqual(captured, ordinary)
        self.assertIn(label, failures)
        return captured

    def test_lower_qualified_fallbacks_preserve_dtos_and_deny_ready_adoption(self):
        cases = [
            ('developaid_schedule_confirmation.py', 'qualify', {'view': fail},
             ('Generated', {'validation_issues': []}, '2026-12-15'), 'schedule_confirmation_history'),
            ('developaid_schedule_physical.py', 'build', {'_sources': fail},
             ('Generated', '2026-12-15', {}), 'schedule_physical_sources'),
            ('developaid_schedule_gpr_physical.py', 'build', {'_source': fail},
             ('Generated', '2026-12-15'), 'gpr_physical_sources'),
            ('developaid_finance_allocations.py', 'qualify', {'active': fail},
             ('Generated', {'budget_composition': {'source_sha256': 'a' * 64}}, '2026-12-15'), 'finance_allocation_history'),
            ('developaid_finance_management.py', 'qualify', {'active': fail, '_digest': lambda value: True},
             ('Generated', {'budget_composition': {'source_sha256': 'a' * 64}}, '2026-12-15'), 'finance_management_history'),
            ('developaid_admin_expenses_cash.py', 'for_project', {'_namespace': fail},
             ('Generated', '2026-12-15'), 'admin_cash_source'),
        ]
        for path, name, scope, arguments, label in cases:
            with self.subTest(path=path):
                call = function(path, name, **scope)
                self.compare(lambda: call(*copy.deepcopy(arguments)), label)

    def test_ahr_transient_source_error_is_distinct_from_immutable_missing_columns(self):
        class SourceProblem(ValueError):
            def __init__(self, code):
                self.code = code
        stub = types.SimpleNamespace(SourceProblem=SourceProblem)
        call = function('developaid_admin_expenses.py', 'for_project',
                        unavailable=lambda reason: {'state': 'missing', 'reason': reason},
                        _source_reason=lambda code: 'generated ' + code)
        with patch.dict(sys.modules, {'developaid_admin_expenses_source': stub}):
            for code in ('source_unavailable', 'source_pair_mismatch', 'source_changed'):
                stub.capture_saved_snapshot = lambda *args, code=code, **kwargs: (_ for _ in ()).throw(SourceProblem(code))
                self.compare(lambda: call('Generated', '2026-12-15'), 'ahr_source')
            for code in ('source_missing', 'sheet_missing', 'columns_missing', 'columns_ambiguous', 'rows_missing'):
                stub.capture_saved_snapshot = lambda *args, code=code, **kwargs: (_ for _ in ()).throw(SourceProblem(code))
                with state.capture() as failures:
                    result = call('Generated', '2026-12-15')
                self.assertEqual(result['state'], 'missing')
                self.assertFalse(failures)

    def test_metadata_read_error_and_invalid_shape_are_not_qualified_absence(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'baseline').mkdir()
            metadata = root / 'baseline' / 'finance_meta.json'
            monitor = function('developaid_monitor.py', 'finance_baseline_meta',
                               _project_dir=lambda project: root, FINANCE_META='finance_meta.json')
            units = function('developaid_finance_units.py', 'metadata')
            for write in ('invalid json', '[]'):
                metadata.write_text(write)
                self.assertEqual(self.compare(lambda: monitor('Generated'), 'finance_metadata'), {})
                self.assertEqual(self.compare(lambda: units(metadata.with_name('finance.xlsx')), 'finance_unit_metadata'), {})
            metadata.unlink()
            with state.capture() as failures:
                self.assertEqual(monitor('Generated'), {})
                self.assertEqual(units(metadata.with_name('finance.xlsx')), {})
            self.assertFalse(failures)

    def test_brief_error_dto_is_identical_and_capture_is_request_local(self):
        stub = types.SimpleNamespace(build=fail, FAILED='generated failure')
        call = function('developaid_monitor_pace.py', '_with_brief', _log=types.SimpleNamespace(exception=lambda *a: None))
        with patch.dict(sys.modules, {'developaid_gpr_brief': stub}):
            self.compare(lambda: call({'schedule': {}}), 'gpr_brief')
        with state.capture() as outer:
            state.technical_failure('outer')
            with state.capture() as inner:
                state.technical_failure('inner')
            self.assertEqual(outer, ['outer'])
            self.assertEqual(inner, ['inner'])


if __name__ == '__main__':
    unittest.main()
