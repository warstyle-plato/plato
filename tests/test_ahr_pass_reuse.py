"""Generated XLSX differential checks against the frozen 7e02 source reader."""
import copy
import datetime as dt
import hashlib
import importlib.util
import io
from pathlib import Path
import sys
import types

import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def load(name, path, monkeypatch):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def modules(monkeypatch):
    # No app, source-capture, contract-reader or production-directory imports.
    for name in ('developaid_cached_source_audit', 'developaid_actuals', 'developaid_budget_funding_source',
                 'developaid_monthly_budget', 'developaid_monitor'):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    source = load('developaid_admin_expenses_source', ROOT / 'developaid_admin_expenses_source.py', monkeypatch)
    cash = load('developaid_admin_expenses_cash', ROOT / 'developaid_admin_expenses_cash.py', monkeypatch)
    old = load('ahr_pass_baseline', ROOT / 'tests/ahr_pass_baseline.py', monkeypatch)
    return source, cash, old


def book(change=None, *, header=6, columns=(9, 10, 11), unit='Все суммы в тыс. руб.'):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'cf_1_new'
    if unit is not None: ws['B1'] = unit
    for col, label in zip(columns, ('ИТОГО', 'ФАКТ', 'ПЛАН')): ws.cell(header, col, label)
    for row, code, values in [(7, '2.4', (50, 20, 30)), (8, '2.4.1', (20, 8, 12)),
                               (9, '2.4.2', (10, 2, 8)), (10, '2.4.5', (20, 10, 10)),
                               (11, '2.4.5.1', (15, 5, 10)), (12, '2.4.5.2', (5, 5, 0))]:
        ws.cell(row, 3, code)
        for col, value in zip(columns, values): ws.cell(row, col, value)
    if change: change(ws, columns)
    out = io.BytesIO(); wb.save(out); wb.close(); return out.getvalue()


def typed_equal(left, right):
    assert type(left) is type(right), (type(left), type(right))
    if isinstance(left, dict):
        assert left.keys() == right.keys()
        for key in left: typed_equal(left[key], right[key])
    elif isinstance(left, (list, tuple)):
        assert len(left) == len(right)
        for a, b in zip(left, right): typed_equal(a, b)
    elif isinstance(left, float):
        assert left.hex() == right.hex()
    else: assert left == right


def outcome(call):
    try: return ('result', call())
    except Exception as exc: return ('error', type(exc).__name__, getattr(exc, 'code', None), str(exc))


@pytest.mark.parametrize('columns', [(9, 10, 11), (12, 5, 8), (4, 8, 6)])
@pytest.mark.parametrize('header', [5, 6])
def test_full_budget_dto_matches_baseline_and_known_composition(modules, columns, header):
    source, cash, old = modules; raw = book(columns=columns, header=header)
    typed_equal(cash.fm_budget(raw), old.fm_budget(raw))
    result = cash.fm_budget(raw)
    assert result['budget'] == 30000 and result['taxes_separate']['total'] == 20000
    assert result['parent_2_4']['total'] == 50000 and result['parent_minus_all_children']['total'] == 0


@pytest.mark.parametrize('cell', ['I7', 'I8', 'I11'])
@pytest.mark.parametrize('value', [None, 0, -0.0, -12.25, True, '1 234,50', '#DIV/0!', '=1+2',
                                  dt.datetime(2026, 12, 1), 'x' * 129])
def test_cached_types_errors_and_missing_values_match_whole_dto(modules, cell, value):
    source, cash, old = modules
    raw = book(lambda ws, cols: setattr(ws[cell], 'value', value))
    digest = hashlib.sha256(raw).digest()
    typed_equal(outcome(lambda: cash.fm_budget(raw)), outcome(lambda: old.fm_budget(raw)))
    assert hashlib.sha256(raw).digest() == digest


def preheader(ws, columns):
    for target, original in ((2, 7), (3, 10), (4, 11)):
        ws.cell(target, 3, ws.cell(original, 3).value); ws.cell(original, 3).value = None
        for col in columns: ws.cell(target, col, ws.cell(original, col).value); ws.cell(original, col).value = None


@pytest.mark.parametrize('kind', ['preheader', 'header_parent', 'late_parent', 'duplicate_parent',
                                   'duplicate_tax', 'duplicate_preheader_tax', 'duplicate_leaf', 'no_leaves'])
def test_auxiliary_scope_order_duplicates_and_preheader_match(modules, kind):
    source, cash, old = modules
    def change(ws, cols):
        if kind == 'preheader': preheader(ws, cols)
        if kind == 'header_parent': ws['C7'] = None; ws['C6'] = '2.4'
        if kind == 'late_parent':
            ws['C7'] = None; ws['C50'] = '2.4'
            for col in cols: ws.cell(50, col, 100)
        if kind == 'duplicate_parent': ws['C2'] = '2.4'
        if kind == 'duplicate_tax': ws['C12'] = '2.4.5.1'
        if kind == 'duplicate_preheader_tax': ws['C2'] = ws['C3'] = '2.4.5.1'
        if kind == 'duplicate_leaf': ws['C9'] = '2.4.1'
        if kind == 'no_leaves': ws['C7'] = ws['C8'] = ws['C9'] = None
    raw = book(change)
    typed_equal(outcome(lambda: cash.fm_budget(raw)), outcome(lambda: old.fm_budget(raw)))
    if kind == 'preheader':
        result = cash.fm_budget(raw)
        assert result['parent_2_4']['row'] == 2 and result['taxes_separate']['total'] == 20000


@pytest.mark.parametrize('unit', [None, 'Все суммы в руб.', 'Все суммы в тыс. руб.', 'Все суммы в млн руб.'])
@pytest.mark.parametrize('declared', [None, 'руб.', 'тыс. руб.', 'млн руб.'])
def test_declared_units_and_conflicts_match_before_parent_validation(modules, unit, declared):
    source, cash, old = modules; raw = book(unit=unit)
    meta = {} if declared is None else {'money_unit': {'basis': 'owner_declaration', 'unit': declared,
                                                      'source_sha256': hashlib.sha256(raw).hexdigest()}}
    typed_equal(outcome(lambda: cash.fm_budget(raw, meta)), outcome(lambda: old.fm_budget(raw, meta)))


@pytest.mark.parametrize('observe', [False, True])
def test_default_three_tuple_and_observe_units_are_unchanged_and_not_shared(modules, observe):
    source, cash, old = modules; raw = book()
    expected = old._cells(raw, observe_units=observe)
    actual = source._cells(raw, observe_units=observe)
    expanded = source._cells(raw, observe_units=observe, include_parent_tax=True)
    assert len(actual) == 3 and len(expanded) == 4
    typed_equal(actual, expected); typed_equal(expanded[:3], expected)
    expanded[3][0]['cells']['total']['cached_value'] = 99999
    typed_equal(source._cells(raw, observe_units=observe), expected)


def test_cash_reduces_workbook_loads_from_three_to_two(modules, monkeypatch):
    source, cash, old = modules; original = openpyxl.load_workbook; calls = []
    def count(*args, **kwargs):
        calls.append(kwargs.get('data_only')); return original(*args, **kwargs)
    monkeypatch.setattr(openpyxl, 'load_workbook', count); raw = book()
    expected = old.fm_budget(raw); assert calls == [True, False, True]
    calls.clear(); actual = cash.fm_budget(raw); assert calls == [True, False]
    typed_equal(actual, expected)


def test_formula_witness_failure_still_precedes_duplicate_parent(modules, monkeypatch):
    source, cash, old = modules; original = openpyxl.load_workbook
    class WitnessFailure(RuntimeError): pass
    def fail(*args, **kwargs):
        if kwargs.get('data_only') is False: raise WitnessFailure('generated witness failure')
        return original(*args, **kwargs)
    monkeypatch.setattr(openpyxl, 'load_workbook', fail)
    raw = book(lambda ws, cols: setattr(ws['C2'], 'value', '2.4'))
    typed_equal(outcome(lambda: cash.fm_budget(raw)), outcome(lambda: old.fm_budget(raw)))
    assert outcome(lambda: cash.fm_budget(raw))[1] == 'WitnessFailure'


def test_small_missing_header_error_is_not_replaced_by_auxiliary_index_error(modules):
    source, cash, old = modules
    wb = openpyxl.Workbook(); wb.active.title = 'cf_1_new'; wb.active['A1'] = 'ИТОГО'
    out = io.BytesIO(); wb.save(out); wb.close(); raw = out.getvalue()
    typed_equal(outcome(lambda: cash.fm_budget(raw)), outcome(lambda: old.fm_budget(raw)))
    assert outcome(lambda: cash.fm_budget(raw))[2] == 'columns_missing'
