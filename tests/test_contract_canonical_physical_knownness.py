"""Canonical work control uses accepted KS evidence, never a cumulative zero."""
import copy

import pytest

import developaid_contract_comparison as comparison
import developaid_contract_control as control
import developaid_contract_fact as fact
import developaid_contract_physical_audit as audit
import developaid_contract_plan as plan
import developaid_contract_schedule_links as links

CUT = '2026-03-15'
SOURCE = {'sheet': 'Учебная КС-6а', 'row': 12}


def edition(*, positions=1, same_line=False):
    raw = [{'number': str(i), 'name': 'Учебный монтаж ' + str(i), 'unit': 'м2',
            'quantity': 10, 'unit_price': {'work': 100, 'material': 0, 'total': 100},
            'amount': {'work': 1000, 'material': 0, 'total': 1000}}
           for i in range(1, positions + 1)]
    binding = [{'key': links.position_key(p), 'status': 'confirmed', 'amount': 1000,
                'quantity': 10, 'unit': 'м2', 'lines': [{'code': '1' if same_line else p['number'], 'share': 1}]}
               for p in raw]
    schedule = {'lines': [{'code': str(i), 'name': 'Учебный монтаж ' + str(i), 'parent': None,
                          'start': '2026-03-01', 'finish': '2026-03-10'}
                         for i in range(1, 2 if same_line else positions + 1)]}
    return {'sha256': 'a' * 64, 'estimate_sha256': 'a' * 64, 'title': 'Учебная редакция',
            'date': '2026-02-01', 'start': None, 'schedule': schedule,
            'schedule_sha256': 'b' * 64,
            'estimates': [{'scope': 'full', 'positions': raw, 'links': {'positions': binding}}]}


def item(number='1', quantity=0, *, dated=False, **extra):
    period = {'label': 'Учебный период', 'date_start': '2026-03-01', 'date_end': '2026-03-05',
              'quantity': quantity, 'amount': quantity * 100, 'material_quantity': 0,
              'work_amount': quantity * 100, 'material_amount': 0, 'amount_split': True,
              'source': dict(SOURCE, row=11 + int(number))}
    return {'position': number, 'name': 'Учебный монтаж ' + number, 'unit': 'м2',
            'plan_quantity': 10, 'completed_quantity': quantity, 'reported_completed_quantity': quantity,
            'source': dict(SOURCE, row=11 + int(number)), 'periods': [period] if dated else [], **extra}


def calculate(*items, source=None, current=None):
    current = current or edition()
    raw = {'physical_items': list(items), **(source or {})}
    before = copy.deepcopy(raw)
    found = fact.acts(raw)
    planned = plan.build([current], CUT)
    measured = fact.build([current], planned['in_force'], found, CUT)
    observed = control.build(planned, measured, None, '', CUT)
    view = comparison.build({'control': observed, 'fact': measured, 'plan': planned, 'documents': []}, CUT)
    assert raw == before
    return measured, observed, view


@pytest.mark.parametrize('quantity', [0, 4])
@pytest.mark.parametrize('undated', [False, True])
def test_unaccepted_cumulative_number_cannot_supply_physical_zero_or_forecast(quantity, undated):
    raw = item(quantity=quantity)
    if undated:
        raw['undated_periods'] = [{'label': 'КС-2 № 1', 'quantity': quantity, 'amount': quantity * 100}]
    measured, observed, view = calculate(raw)
    row, = observed['lines']
    assert row['state'] == 'unknown'
    assert row['fact'] is row['work_fact'] is row['readiness'] is None
    assert row['volume']['fact'] is row['volume']['deviation'] is None
    assert row['forecast_finish'] is row['plan_done'] is row['overdue_days'] is None
    assert observed['total'] is observed['forecast'] is None
    projected, = view['lines']
    assert projected['fact'] is projected['readiness'] is projected['forecast_finish'] is None
    proof, = measured['work_qualification']['lines'][0]['positions']
    assert proof['state'] == 'known_source_value_unaccepted'
    assert measured['physical_source_rows'][0]['completed_quantity'] == quantity


@pytest.mark.parametrize('quantity', [0, 4])
def test_accepted_dated_zero_and_positive_keep_existing_readiness_and_conditional_forecast(quantity):
    measured, observed, _ = calculate(item(quantity=quantity, dated=True))
    row, = observed['lines']
    assert row['readiness'] == quantity / 10
    assert row['volume']['fact'] == quantity
    assert row['state'] == 'behind' and row['forecast_finish'] is not None
    assert measured['work_qualification']['lines'][0]['known'] is True
    legacy = copy.deepcopy(measured)
    legacy.pop('work_qualification')
    planned = plan.build([edition()], CUT)
    assert observed == control.build(planned, legacy, None, '', CUT)


def test_one_missing_position_never_borrows_a_known_neighbours_physical_progress():
    measured, observed, _ = calculate(item(quantity=4, dated=True), item('2'),
                                     current=edition(positions=2, same_line=True))
    row, = observed['lines']
    assert row['fact'] == 400  # Preserve separately accounted accepted money.
    assert row['readiness'] is row['volume']['fact'] is row['forecast_finish'] is None
    proofs = measured['work_qualification']['lines'][0]['positions']
    assert [p['known'] for p in proofs] == [True, False]


@pytest.mark.parametrize('second_accepted', [False, True])
def test_mixed_unit_money_fallback_requires_every_contributing_position(second_accepted):
    current = edition(positions=2, same_line=True)
    current['estimates'][0]['positions'][1]['unit'] = 'шт'
    current['estimates'][0]['links']['positions'][1]['unit'] = 'шт'
    current['estimates'][0]['links']['positions'][1]['key'] = links.position_key(current['estimates'][0]['positions'][1])
    first = item(quantity=4, dated=True)
    second = item('2', quantity=2, dated=second_accepted, unit='шт')
    measured, observed, _ = calculate(first, second, current=current)
    row, = observed['lines']
    assert row['volume'] is None and row['basis'] == 'money'
    assert row['work_fact'] == (600 if second_accepted else 400)
    assert row['readiness'] == (.3 if second_accepted else None)
    assert measured['work_qualification']['lines'][0]['money_known'] is second_accepted


def test_same_position_key_keeps_every_rds_identity_in_qualification():
    current = edition()
    current['estimates'][0]['positions'].append(copy.deepcopy(current['estimates'][0]['positions'][0]))
    measured, observed, _ = calculate(item(dated=True), current=current)
    proofs = measured['work_qualification']['lines'][0]['positions']
    assert [(p['estimate'], p['index']) for p in proofs] == [(0, 0), (0, 1)]
    assert observed['lines'][0]['readiness'] is None


@pytest.mark.parametrize('known_neighbor', [False, True])
def test_accepted_historical_position_without_current_line_allocation_is_not_zero(known_neighbor):
    current = edition(positions=2 if known_neighbor else 1, same_line=known_neighbor)
    current['date'] = '2026-03-01'
    previous = copy.deepcopy(current)
    previous.update(sha256='c' * 64, estimate_sha256='c' * 64, date='2026-01-01')
    index = 1 if known_neighbor else 0
    old_position = previous['estimates'][0]['positions'][index]
    old_position['name'] = 'Предыдущий состав работ'
    previous['estimates'][0]['links']['positions'][index]['key'] = links.position_key(old_position)
    raw = item(old_position['number'], quantity=4, dated=True, name=old_position['name'])
    raw['periods'][0].update(date_start='2026-02-01', date_end='2026-02-05')
    found = fact.acts({'physical_items': [*([item(quantity=2, dated=True)] if known_neighbor else []), raw]})
    planned = plan.build([previous, current], CUT)
    measured = fact.build([previous, current], planned['in_force'], found, CUT)
    assert measured['rds_positions'][index]['work_quantity'] == 4
    assert measured['work_qualification']['lines'][0]['known'] is True
    assert len(measured['lines']) == int(known_neighbor)
    assert measured['outside']['missing']['amount'] == 400
    observed = control.build(planned, measured, None, '', CUT)
    row, = observed['lines']
    assert row['fact'] == row['work_fact'] == (200 if known_neighbor else None)
    assert row['volume']['fact'] is None
    assert row['readiness'] is row['forecast_finish'] is None


def test_unit_conflict_does_not_invent_zero_for_the_unmatched_work():
    measured, observed, _ = calculate(item(dated=True, unit='т'))
    assert measured['review'] or measured['work_qualification']['lines'][0]['positions'][0]['state'] == 'unit_conflict'
    assert observed['lines'][0]['volume']['fact'] is None
    assert observed['lines'][0]['readiness'] is observed['lines'][0]['forecast_finish'] is None


def test_zero_derived_from_missing_quantity_and_zero_money_remains_cash_not_physical_progress():
    raw = item(dated=True)
    raw['periods'][0]['quantity_basis'] = 'Нулевой объём подтверждён нулевой суммой при положительной цене компонента.'
    measured, observed, _ = calculate(raw)
    assert measured['rds_positions'][0]['work_amount'] == 0
    assert measured['rds_positions'][0]['work_quantity'] == 0
    assert measured['work_qualification']['lines'][0]['positions'][0]['state'] == 'accounted_zero_physical_unknown'
    assert observed['lines'][0]['readiness'] is observed['lines'][0]['volume']['fact'] is None


def test_accepted_material_delivery_is_not_installed_work():
    raw = item(quantity=3, dated=True, quantity_basis='material')
    current = edition()
    current['estimates'][0]['positions'][0]['unit_price'].update(material=100, total=200)
    current['estimates'][0]['positions'][0]['amount'].update(material=1000, total=2000)
    current['estimates'][0]['links']['positions'][0]['amount'] = 2000
    measured, observed, _ = calculate(raw, current=current)
    assert measured['rds_positions'][0]['material_quantity'] == 3
    assert observed['materials'][0]['readiness'] == .3
    assert observed['lines'][0]['readiness'] is observed['lines'][0]['volume']['fact'] is None


def test_accepted_money_fallback_has_money_basis_without_inventing_physical_quantity():
    current = edition()
    current['estimates'][0]['positions'][0]['quantity'] = None
    current['estimates'][0]['links']['positions'][0]['quantity'] = None
    measured = {'source': 'ks6a', 'total': 500, 'note': '', 'physical_source_rows': [],
        'rds_positions': [{'estimate': 0, 'index': 0, 'work_observed': True, 'work_quantity': None,
                          'work_amount': 500, 'periods': 1}],
        'lines': [{'code': '1', 'fact': 500, 'work_fact': 500, 'material_fact': 0,
                   'volumes': [], 'last': '2026-03-05', 'complete': False}]}
    measured['work_qualification'] = audit.qualify_schedule(current, measured, CUT)
    planned = plan.build([current], CUT)
    observed = control.build(planned, measured, None, '', CUT)
    row, = observed['lines']
    assert row['basis'] == 'money' and row['volume'] is None
    assert row['work_fact'] == 500 and row['readiness'] == .5


def test_ks2_absence_policy_does_not_use_ks6a_physical_qualification():
    current = edition()
    measured = {'source': 'ks2', 'total': 0, 'lines': [], 'note': '',
                'work_qualification': {'lines': [{'code': '1', 'known': False, 'money_known': False, 'positions': []}]}}
    observed = control.build(plan.build([current], CUT), measured, None, '', CUT)
    assert observed['lines'][0]['readiness'] == 0


def test_native_independent_cash_zero_survives_unknown_canonical_physical_progress():
    from tests.test_contract_ks6_reporting_zero import statement_card
    cached, _ = statement_card(cash_zero=True)
    source_cash = copy.deepcopy(cached['fact']['statement_components']['cash'])
    row = next(r for r in cached['control']['lines'] if r['code'] == '3.1')
    assert row['readiness'] is row['volume']['fact'] is row['forecast_finish'] is None
    import developaid_contract_rds as rds
    physical = cached['rds_comparison']['rows'][0]
    assert physical['fact_quantity'] is None
    assert rds.reporting_row(physical)['fact'] == 0
    assert cached['fact']['statement_components']['cash'] == source_cash


def test_indexed_operation_with_unaccepted_total_does_not_borrow_its_neighbours_zero():
    from tests.test_contract_indexed_operations import source_case
    current, found = source_case()
    found['acts'].pop(1)
    measured = fact.build([current], current['sha256'], found, CUT)
    observed = control.build(plan.build([current], CUT), measured, None, '', CUT)
    parts = {p['display_code']: p for p in observed['lines'][0]['operations']['lines']}
    assert parts['4.1.1']['readiness'] == .25
    assert parts['4.1.2']['readiness'] is parts['4.1.2']['volume']['fact'] is None
    assert parts['4.1.3']['readiness'] == 0
