"""Generated base-interest contract; no source files, application or network."""
import ast
import builtins
import copy
import datetime
import html
import importlib.util
from pathlib import Path
import sys
import types

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_ahr_pass_reuse import load, typed_equal, outcome


@pytest.fixture
def modules(monkeypatch):
    credit = load('developaid_credit_repayment', ROOT / 'developaid_credit_repayment.py', monkeypatch)
    fixture = load('generated_credit_fixture', ROOT / 'tests/credit_repayment_fixture.py', monkeypatch)
    old = load('credit_plan_baseline', ROOT / 'tests/credit_plan_baseline.py', monkeypatch)
    source = ast.parse((ROOT / 'developaid_management_report.py').read_text())
    definitions = {node.name: node for node in source.body if isinstance(node, ast.FunctionDef)}
    selected, pending = {}, ['credit_due']
    while pending:
        name = pending.pop()
        if name in selected: continue
        node = definitions[name]
        assert not node.decorator_list
        selected[name] = node
        pending.extend(call.func.id for call in ast.walk(node)
                       if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                       and call.func.id in definitions and call.func.id not in selected)
    namespace = {'__builtins__': builtins, 'credit_repayment': credit,
                 'datetime': datetime, 'html': html, 'Any': object}
    for node in source.body:
        if isinstance(node, ast.Assign):
            try: value = ast.literal_eval(node.value)
            except (ValueError, TypeError): continue
            for target in node.targets:
                if isinstance(target, ast.Name): namespace[target.id] = value
    unit = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0), *selected.values()], type_ignores=[])
    exec(compile(ast.fix_missing_locations(unit), '<generated management pure functions>', 'exec'), namespace)
    return credit, fixture, old, namespace['credit_due']


def generated(fixture, drop=()):
    data = fixture.inputs(drop=drop)
    data.update(missing=['generated missing input'], notes=['generated assumption'])
    return data


@pytest.mark.parametrize('drop', [(), ('key_rate',), ('escrow',), ('letters_of_credit',), ('deferred.nkl2025',)])
def test_full_credit_due_dto_and_base_match_old_full_projection(modules, monkeypatch, drop):
    credit, fixture, old, due = modules; inputs = generated(fixture, drop); original = copy.deepcopy(inputs)
    monkeypatch.setattr(credit, 'inputs_for', lambda *args: inputs)
    monkeypatch.setattr(old, 'inputs_for', lambda *args: inputs)
    full = old.for_project('generated')
    ordinary = credit.for_project('generated')
    projection = credit._plan_interest_for_project('generated', end='2026-12-15', escrow_plan={'series': {'2027-01': 1.0}})
    typed_equal(full, ordinary)
    for key in ('base', 'opening_deferred', 'preset_id', 'state'): typed_equal(projection[key], full[key])
    typed_equal(due(ordinary, {'state': 'missing'}, full), due(ordinary, {'state': 'missing'}, projection))
    typed_equal(inputs, original)
    assert set(projection) == {'base', 'opening_deferred', 'preset_id', 'state'}


def test_call_count_one_future_forecast_and_result_mutation_independence(modules, monkeypatch):
    credit, fixture, old, due = modules; inputs = generated(fixture); before = copy.deepcopy(inputs)
    monkeypatch.setattr(credit, 'inputs_for', lambda *args: inputs)
    monkeypatch.setattr(old, 'inputs_for', lambda *args: inputs)
    actual_forecast = credit.forecast; calls = []
    def forecast(*args, **kwargs):
        calls.append(copy.deepcopy(args[1] if len(args) > 1 else kwargs.get('scenario')))
        return actual_forecast(*args, **kwargs)
    monkeypatch.setattr(credit, 'forecast', forecast)
    full = old.for_project('generated'); assert len(calls) == 4
    snapshot = copy.deepcopy(full); calls.clear()
    projection = credit._plan_interest_for_project('generated'); assert calls == [None]
    typed_equal(full['base'], projection['base']); typed_equal(inputs, before)
    projection['base']['rows'][0]['interest'] = 99999
    projection['base']['assumptions'].append('changed result only')
    projection['opening_deferred']['nkl2025'] = 99999
    typed_equal(inputs, before); typed_equal(full, snapshot)


def test_source_collection_and_historical_forecast_are_retained(modules, monkeypatch):
    credit, fixture, old, due = modules; inputs = generated(fixture)
    found = {'preset': inputs['preset'], 'datasets': inputs['datasets'], 'missing': inputs['missing'],
             'notes': inputs['notes'], 'history': {'datasets': inputs['datasets'], 'as_of': '2026-10-01', 'future': [], 'split': {}}}
    original = copy.deepcopy(found); collected = []; loaded = []
    sources = types.ModuleType('developaid_credit_sources')
    def collect(*args): collected.append(args); return found
    sources.collect = collect; monkeypatch.setitem(sys.modules, sources.__name__, sources)
    monkeypatch.setattr(credit, 'load', lambda project: loaded.append(project) or {})
    actual_forecast = credit.forecast; calls = []
    # This boundary fixture represents a completed historical reconstruction;
    # the future base/stress forecasts below still use the real pure engine.
    # Reusing snapshot facts as historical inputs would omit deferred marks.
    history_run = {'gaps': [], 'loans': [
        {'id': loan['id'], 'deferral_end': '2027-01-01', 'gaps': [],
         'marks': {'2026-10-01': {'principal': 120.0, 'drawn': 130.0,
                   'deferred': 2.0, 'iod': 0.25, 'accrued_interest': 1.5,
                   'accrued_fee': 0.5, 'deferred_fee': 0.75}}}
        for loan in credit.PRESETS[inputs['preset']]['loans']]}
    def forecast(*args, **kwargs):
        calls.append(copy.deepcopy(args[0]))
        if 'mark_days' in args[0]:
            assert args[0]['mark_days'] == ['2026-10-01']
            return copy.deepcopy(history_run)
        return actual_forecast(*args, **kwargs)
    monkeypatch.setattr(credit, 'forecast', forecast)
    full = old.for_project('generated', 'sales', None, end='2026-12-15', commissioning={'one': '2028-01-01'}, escrow_plan={'series': {}})
    assert len(calls) == 5
    calls.clear()
    projection = credit._plan_interest_for_project('generated', 'sales', None, end='2026-12-15', commissioning={'one': '2028-01-01'}, escrow_plan={'series': {}})
    assert len(calls) == 2 and 'mark_days' in calls[0] and 'mark_days' not in calls[1]
    assert len(collected) == len(loaded) == 2 and collected[0] == collected[1]
    typed_equal(projection['base'], full['base']); typed_equal(found, original)


@pytest.mark.parametrize('where', ['inputs', 'base'])
def test_shared_source_and_base_failures_propagate_without_swallowing(modules, monkeypatch, where):
    credit, fixture, old, due = modules
    class SharedFailure(RuntimeError): pass
    def fail(*args): raise SharedFailure('generated shared qualification')
    monkeypatch.setattr(credit, 'inputs_for', fail if where == 'inputs' else lambda *args: generated(fixture))
    monkeypatch.setattr(old, 'inputs_for', credit.inputs_for)
    if where == 'base': monkeypatch.setattr(credit, 'forecast', fail)
    typed_equal(outcome(lambda: old.for_project('generated')), outcome(lambda: credit._plan_interest_for_project('generated')))
    assert outcome(lambda: credit._plan_interest_for_project('generated'))[1] == 'SharedFailure'


@pytest.mark.parametrize('change', ['missing_preset', 'invalid_preset', 'missing_notes', 'missing_gaps'])
def test_missing_preset_and_shared_qualification_errors_match(modules, monkeypatch, change):
    credit, fixture, old, due = modules; inputs = generated(fixture)
    if change == 'missing_preset': inputs['preset'] = None
    if change == 'invalid_preset': inputs['preset'] = 'not-a-preset'
    if change == 'missing_notes': inputs['notes'] = None
    if change == 'missing_gaps': inputs['missing'] = None
    monkeypatch.setattr(credit, 'inputs_for', lambda *args: inputs); monkeypatch.setattr(old, 'inputs_for', credit.inputs_for)
    a = outcome(lambda: old.for_project('generated')); b = outcome(lambda: credit._plan_interest_for_project('generated'))
    if change == 'missing_preset': typed_equal(a, b)
    else: assert a[0] == b[0] == 'error' and a[1:3] == b[1:3]


def test_unused_stress_failure_is_explicit_narrow_contract_not_a_full_verdict(modules, monkeypatch):
    credit, fixture, old, due = modules
    monkeypatch.setattr(credit, 'inputs_for', lambda *args: generated(fixture)); monkeypatch.setattr(old, 'inputs_for', credit.inputs_for)
    original = credit.forecast; calls = []
    class UnusedStressFailure(RuntimeError): pass
    def forecast(inputs, scenario=None):
        calls.append(copy.deepcopy(scenario))
        if scenario and any(key != 'confirmed_only' for key in scenario): raise UnusedStressFailure('generated unused stress algorithm failure')
        return original(inputs, scenario)
    monkeypatch.setattr(credit, 'forecast', forecast)
    with pytest.raises(UnusedStressFailure): credit.for_project('generated')
    assert len(calls) == 3
    calls.clear()
    projection = credit._plan_interest_for_project('generated')
    assert calls == [None] and projection['state'] == 'ok'
    assert not {'stress', 'status', 'stress_status', 'digest'}.intersection(projection)
