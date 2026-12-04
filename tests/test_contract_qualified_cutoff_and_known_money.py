"""Dated cutoff evidence and priced money do not make missing physical work zero."""
import copy

import pytest

import developaid_contract_comparison as comparison
import developaid_contract_control as control
import developaid_contract_fact as fact
import developaid_contract_physical_audit as audit
import developaid_contract_plan as plan
import developaid_contract_schedule_links as links
from tests.test_contract_ks6a_primary_fact import EDITION, POSITION, CUT


def period(quantity=5, start='2026-12-01', end='2026-12-05', **extra):
    return {'quantity': quantity, 'amount': quantity*100, 'work_amount': quantity*100,
            'material_amount': 0, 'date_start': start, 'date_end': end,
            'source': {'filename': 'КС-6а.xlsx', 'row': 11}, **extra}


def item(*periods, **extra):
    return {'position': '1', 'name': 'Монтаж', 'unit': 'м2',
            'completed_quantity': sum(p['quantity'] for p in periods),
            'periods': list(periods), 'source': {'filename': 'КС-6а.xlsx', 'row': 10}, **extra}


def built(*items, edition=None):
    edition = copy.deepcopy(edition or EDITION)
    found = fact.acts({'physical_items': list(items)})
    before = copy.deepcopy(found)
    got = fact.build([edition], edition['sha256'], found, CUT)
    planned = plan.build([edition], CUT)
    state = control.build(planned, got, None, '', CUT)
    assert found == before
    return edition, got, state, planned


def test_future_selected_period_proves_cutoff_zero_without_a_fictional_zero_event():
    edition, got, state, _ = built(item(period()))
    assert got['rds_positions'] == [] and got['positions'] == []
    assert got['after_cut'] == 1 and got['total'] == 0
    row, = state['lines']
    assert row['volume']['fact'] == row['readiness'] == row['fact'] == 0
    proof = audit.prepare(edition, got, CUT)(POSITION, (0, 0), None, None)
    assert proof['state'] == 'before_first_dated_period'
    assert proof['accepted_work_quantity'] == 0 and proof['accepted_events'] == []
    witness, = proof['cutoff_source_periods']
    assert witness['end'] == '2026-12-05' and witness['source_work_quantity'] == 5
    assert state['money']['fact'] == 0


@pytest.mark.parametrize('bad', [
    item(),
    item(period(start='2026-12-10', end='2026-12-05')),
    item(period(0, quantity_basis='Объём работ подтверждён нулевой суммой компонента')),
])
def test_raw_empty_zero_or_invalid_future_evidence_stays_unknown(bad):
    _, got, state, _ = built(bad)
    row, = state['lines']
    assert row['readiness'] is None and row['forecast_finish'] is None
    assert row['volume']['fact'] is None and state['money']['fact'] is None


@pytest.mark.parametrize('extra', [
    item(),
    item(period(start=None, end=None), completed_quantity=None),
])
def test_future_period_cannot_hide_an_unqualified_competing_source(extra):
    _, _, state, _ = built(item(period()), extra)
    assert state['lines'][0]['readiness'] is None
    assert state['lines'][0]['forecast_finish'] is None


def test_cutoff_proof_is_bound_to_the_same_position_key():
    edition, got, _, _ = built(item(period()))
    got['cutoff_source_periods'][0]['key'] = '0'*64
    proof = audit.prepare(edition, got, CUT)(POSITION, (0, 0), None, None)
    assert proof['accepted_work_quantity'] is None


def test_known_priced_money_remains_visible_without_claiming_whole_physical_readiness():
    edition = copy.deepcopy(EDITION)
    second = {**copy.deepcopy(POSITION), 'number': '2', 'name': 'Другой монтаж'}
    edition['estimates'][0]['positions'].append(second)
    edition['estimates'][0]['links']['positions'].append({
        'key': links.position_key(second), 'status': 'confirmed', 'amount': 10000,
        'unit': 'м2', 'quantity': 100, 'lines': [{'code': '2', 'share': 1}]})
    edition['schedule']['lines'].append({**edition['schedule']['lines'][0], 'code': '2', 'name': second['name']})
    _, got, state, planned = built(item(period(start='2026-11-01', end='2026-11-05')), edition=edition)
    assert got['total'] == 500 and state['total'] is None and state['forecast'] is None
    assert state['lines'][1]['state'] == 'unknown'
    assert state['money']['fact'] == 500 and state['money']['partial'] is True
    shown = comparison.build({'plan': planned, 'fact': got, 'control': state, 'documents': []}, CUT)
    assert shown['money'] == state['money'] and shown['total'] is None
