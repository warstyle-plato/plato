"""Generated-only parity and reuse checks; no app or stored project is loaded."""
from __future__ import annotations

import copy
import importlib.util
from pathlib import Path
import sys
import types

import pytest


CUT = '2026-11-06'


@pytest.fixture
def physical(monkeypatch):
    # Load the real pure quantity/period/duplicate implementations. Only their
    # application boundaries are replaced; no main/app, disk source or job runs.
    def stub(name, **values):
        module = types.ModuleType(name)
        module.__dict__.update(values)
        monkeypatch.setitem(sys.modules, name, module)
        return module

    stub('developaid_monitor', approved_schedule_read=lambda fn: fn)
    stub('developaid_actuals')
    stub('developaid_monitor_archive_cache', fingerprint=lambda _: 'generated-source')
    stub('developaid_contract_stage_profile', stage=lambda _: lambda fn: fn)
    stub('developaid_contract_match_cache', scalar=lambda _: lambda fn: fn,
         scoped=lambda fn: fn, strings=lambda values: all(type(v) is str for v in values),
         remember=lambda name, values, factory: factory())
    stub('developaid_contract_comparison', _building_section=lambda _: '')
    stub('developaid_monitor_contract_risk')
    stub('developaid_monitor_schedule_graph')
    stub('developaid_schedule_gpr_forecast', history=lambda *_: {},
         qualify_quantities=lambda value, *_: value, quantity_readings=lambda *_: [])
    stub('developaid_gpr_cumulative_matching', covered_subtrees=lambda *_: [])
    stub('developaid_schedule_completed_facts', build=lambda *args, **kwargs: {}, render=lambda _: '')
    root = Path(__file__).resolve().parents[1]

    def load(name):
        spec = importlib.util.spec_from_file_location(name, root / (name + '.py'))
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    for name in ('developaid_monitor_ledgers', 'developaid_monitor_ledger_lifetime',
                 'developaid_contract_period_stream', 'developaid_monitor_contracts',
                 'developaid_cumulative_progress', 'developaid_schedule_physical'):
        load(name)
    module = load('developaid_schedule_gpr_physical')
    monkeypatch.setattr(module.cumulative_progress, 'observation_index', lambda *_: ())
    monkeypatch.setattr(module, '_history', lambda *_: [])
    return module


def snapshot(**changes):
    item = {'position': '1', 'name': 'Учебная работа', 'scope': 'Корпус 1',
            'unit': 'м³', 'plan_quantity': 100, 'completed_quantity': 40,
            'planned_amount': 1000, 'completed_amount': 400,
            'planned_work_amount': 700, 'planned_material_amount': 300,
            'planned_cost_split': True, 'planned_work_amount_basis': 'with_vat',
            'periods': [{'date_start': '2026-10-01', 'date_end': '2026-10-31',
                         'quantity': 40, 'amount': 400}],
            'source': {'filename': 'generated.xlsx', 'sheet': 'КС', 'row': 1}}
    ledger = {'customer': 'Учебный заказчик', 'contractor': 'Учебный подрядчик',
              'contract': 'ТЕСТ-1', 'contract_date': '2025-01-01', 'period_year': 2026,
              'items': [item]}
    result = {'snapshot_id': CUT + '-' + 'b' * 64, 'taken_at': CUT,
              'sha256': 'b' * 64, 'ledgers': [ledger]}
    for key, value in changes.items():
        if key == 'ledger':
            ledger.update(value)
        elif key == 'item':
            item.update(value)
        else:
            result[key] = value
    return result


def inputs():
    source = {'tasks': {'one': {'task_id': 'one', 'name': 'Учебная работа'}},
              'state': 'approved_gpr', 'reason': ''}
    config = {'tasks': [{'task_id': 'one', 'mode': 'quantities',
                         'scope_confirmed': True, 'actual_finish': ''}],
              'components': [{'task_id': 'one', 'component_id': 'component', 'item_ids': ['0:0']}],
              'note': ''}
    return source, config


@pytest.mark.parametrize('variant', ['ordinary', 'future_cut', 'future_year',
                                     'invalid_lifetime', 'unverified_duplicate', 'missing_quantity'])
def test_prepared_and_recomputed_dtos_keep_all_quantity_qualifications(physical, variant):
    source, config = inputs()
    snap = snapshot()
    cut = CUT
    if variant == 'future_cut':
        cut = '2026-10-15'
    elif variant == 'future_year':
        snap['ledgers'][0]['period_year'] = 2027
    elif variant == 'invalid_lifetime':
        snap['ledgers'][0].update(period_scope='construction_lifetime',
                                   source_profile='ks6-construction-lifetime-v1')
    elif variant == 'unverified_duplicate':
        snap['ledgers'][0]['items'][0]['is_duplicate'] = True
    elif variant == 'missing_quantity':
        snap['ledgers'][0]['items'][0]['plan_quantity'] = None
    before = copy.deepcopy((source, config, snap))
    views = physical.cumulative_progress.quantity_views(snap, cut)
    views_before = copy.deepcopy(views)
    recomputed = physical.evaluate(source, snap, config, cut)
    prepared = physical.evaluate(source, snap, config, cut, _prepared_views=views)
    assert prepared == recomputed
    # Invalid lifetime metadata cannot qualify a lifetime total; the ordinary
    # explicitly dated period remains a separate, unchanged quantity witness.
    assert prepared['tasks'][0]['progress'] == (.4 if variant in {'ordinary', 'invalid_lifetime'} else None)
    state = {'configuration': config, 'recorded_at': None, 'binding_automatic': False}
    assert physical.evidence_status('Generated', cut, source, snap, state, prepared,
                                    _prepared_views=views) == physical.evidence_status(
                                        'Generated', cut, source, snap, state, recomputed)
    assert (source, config, snap) == before
    assert views == views_before
    prepared['tasks'][0]['name'] = 'Changed output'
    prepared['tasks'][0]['components'][0]['quantity_member']['source_rows'][0]['source']['filename'] = 'Changed nested output'
    assert views == views_before
    assert (source, config, snap) == before
    assert physical.evaluate(source, snap, config, cut, _prepared_views=views) == recomputed


def test_an_empty_prepared_projection_does_not_trigger_a_second_calculation(physical, monkeypatch):
    def forbidden(*_):
        raise AssertionError('Prepared empty views must be retained')

    monkeypatch.setattr(physical.cumulative_progress, 'quantity_views', forbidden)
    result = physical.evaluate({'tasks': {}, 'reason': ''}, snapshot(),
                               {'tasks': [], 'components': []}, CUT, _prepared_views={})
    assert result['tasks'] == []


def test_view_model_reuses_one_projection_for_base_cohort_and_covered_groups(physical, monkeypatch):
    source, config = inputs()
    snap = snapshot()
    progress = physical.cumulative_progress
    original = progress.quantity_views
    calls = []

    def count(value, cut):
        calls.append((value, cut))
        return original(value, cut)

    monkeypatch.setattr(progress, 'quantity_views', count)
    cohort_component = dict(config['components'][0], task_id='cohort', component_id='cohort-component')
    covered_component = dict(config['components'][0], task_id='covered', component_id='covered-component')
    automatic = {'cohorts': [{'cohort_id': 'cohort', 'source_name': 'Общий объём',
                              'task_ids': ['one'], 'source_components': [cohort_component]}]}
    covered = [{'group_id': 'covered', 'source_name': 'Полный раздел', 'item_ids': ['0:0'],
                'components': [covered_component], 'source_complete': True,
                'candidate_task_ids': ['one']}]
    monkeypatch.setattr(physical.cumulative_matching, 'covered_subtrees', lambda *_: copy.deepcopy(covered))
    model = physical._view_model('Generated', CUT, source, snap, config, automatic=automatic)
    assert len(calls) == 1
    assert calls[0][0] is snap and calls[0][1] == CUT
    assert model['tasks'][0]['progress'] == .4
    assert model['source_cohorts'][0]['model']['progress'] == .4

    # Reconstruct the prior repeated-evaluation route, using the same real
    # evaluator but freshly recomputing its views for each independent model.
    evaluate = physical.evaluate

    def recompute(*args, **kwargs):
        kwargs.pop('_prepared_views', None)
        return evaluate(*args, **kwargs)

    monkeypatch.setattr(physical, 'evaluate', recompute)
    calls.clear()
    baseline = physical._view_model('Generated', CUT, source, snap, config, automatic=automatic)
    assert len(calls) == 4
    assert baseline == model


def test_build_prepares_fresh_views_once_and_preserves_cut_and_snapshot_boundaries(physical, monkeypatch):
    source, config = inputs()
    snap = snapshot()
    state = {'configuration': config, 'automatic_mapping': None, 'binding_scope_revoked': [],
             'binding_projection_issues': [], 'binding_prior_only_evidence': [],
             **{key: None for key in ('source_sha256', 'snapshot_id', 'recorded_at', 'source_changed',
                'binding_projected', 'binding_source_snapshot_id', 'binding_carried_from_source_sha256',
                'binding_not_carried', 'binding_projection_unresolved_tasks', 'binding_automatic')}}
    monkeypatch.setattr(physical, '_source', lambda *_: source)
    monkeypatch.setattr(physical, '_snapshot', lambda *_: snap)
    monkeypatch.setattr(physical, '_state', lambda *_: state)
    progress = physical.cumulative_progress
    original = progress.quantity_views
    calls, passed = [], []

    def count(value, cut):
        result = original(value, cut)
        calls.append((value, cut, result))
        return result

    def revoke(*args, views):
        passed.append(views)
        return state

    def model(*args, _prepared_views, **kwargs):
        passed.append(_prepared_views)
        return {'tasks': [], 'projection': copy.deepcopy(_prepared_views)}

    def evidence(*args, _prepared_views):
        passed.append(_prepared_views)
        return {'state': 'generated'}

    monkeypatch.setattr(progress, 'quantity_views', count)
    monkeypatch.setattr(physical, '_revoke_scope', revoke)
    monkeypatch.setattr(physical, '_view_model', model)
    monkeypatch.setattr(physical, 'evidence_status', evidence)
    first = physical.build('Generated', CUT)
    assert len(calls) == 1 and len(passed) == 3
    assert all(value is calls[0][2] for value in passed)
    first['projection']['0:0']['plan_quantity'] = -1
    snap['ledgers'][0]['items'][0]['plan_quantity'] = 200
    passed.clear()
    second = physical.build('Generated', '2026-11-07')
    assert len(calls) == 2 and calls[1][1] == '2026-11-07'
    assert all(value is calls[1][2] for value in passed)
    assert calls[0][2] is not calls[1][2]
    assert second['projection']['0:0']['plan_quantity'] == 200
