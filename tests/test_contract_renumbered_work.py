"""Synthetic KS periods. The group distinguishes otherwise identical operations."""
import copy

import pytest

import developaid_contract_fact as fact


def example():
    source = {'file_sha256': 'c'*64, 'sheet': 'Test', 'row': 8, 'quantity_cell': 'E8'}
    act = dict(number='2.3', unit='м', name='Монтаж трубы', quantity=5, act_amount=50,
               end='2026-03-31', source=source, basis='work')
    row = dict(position='2.3', unit='м', name=act['name'], plan_quantity=9, completed_quantity=9,
               completed_amount=90, source=source, periods=[
                   dict(quantity=5, amount=50, date_end=act['end'], source=source),
                   dict(quantity=4, amount=40, date_end='2026-04-30', source=dict(source, quantity_cell='G8'))])

    def leaf(number, qty):
        return dict(number=number, name=act['name'], unit='м', quantity=qty,
                    group={'number': number[0], 'name': 'Корпус '+number[0]},
                    amount=dict(work=10*qty, total=10*qty, material=0),
                    unit_price=dict(work=10, material=0, total=None))

    def version(position):
        return {'estimates': [{'scope': 'full', 'positions': [leaf('1.1', 9), position]}]}

    return act, version(leaf('2.2', 7)), version(leaf('2.3', 9)), [row]


def test_unique_group_and_reconciled_source_allow_only_the_prior_work():
    act, old, current, rows = example()
    assert isinstance(fact.match(act, old['estimates']), str)
    assert fact._renumbered_work(act, old, current, rows) == (0, 1, 'renumbered_work')


@pytest.mark.parametrize('change', ['reused', 'duplicate', 'scope', 'unit', 'price', 'material',
                                    'amount', 'missing', 'wrong_cell', 'partial', 'extra_period'])
def test_unproven_move_stays_unmatched(change):
    act, old, current, rows = example()
    leaves = old['estimates'][0]['positions']
    pos = leaves[1]
    if change == 'reused':
        leaves.append(dict(pos, number='2.3', name='Другая работа'))
    elif change == 'duplicate':
        leaves.append(dict(pos, number='2.4'))
    elif change == 'scope':
        pos['group']['name'] = 'Другой корпус'
    elif change == 'unit':
        pos['unit'] = 'т'
    elif change == 'price':
        pos['unit_price']['work'] = 11
    elif change == 'material':
        act['quantity_material'] = 5
    elif change == 'amount':
        act['act_amount'] = 55
    elif change == 'missing':
        rows.clear()
    elif change == 'wrong_cell':
        act['source'] = dict(act['source'], quantity_cell='J8')
    elif change == 'partial':
        rows[0].update(completed_quantity=5, completed_amount=50)
    elif change == 'extra_period':
        rows[0]['periods'].append(copy.deepcopy(rows[0]['periods'][0]))
    assert fact._renumbered_work(act, old, current, rows) is None


def test_periods_are_counted_once_on_the_current_leaf():
    act, old, current, rows = example()
    for month, version in enumerate((old, current), 3):
        version.update(title='Редакция ' + str(month), date=f'2026-0{month}-01', sha256=str(month)*64)
    for month, period in enumerate(rows[0]['periods'], 3):
        period.update(label=str(month), date_start=f'2026-0{month}-01')
    observed = fact.acts({'physical_items': rows})
    result = fact.build([old, current], current['sha256'], observed, '2026-04-30')
    assert result['review'] == []
    position, = result['rds_positions']
    assert (position['index'], position['periods'], position['work_quantity'], position['amount']) == (1, 2, 9, 90)
    assert sorted(e['work_quantity'] for e in position['reporting_events']) == [4, 5]


def shifted():
    act, old, current, rows = example()
    prior = old['estimates'][0]['positions']
    revised = current['estimates'][0]['positions']
    left = dict(prior[1], number='2.1', name='Подготовка')
    right = dict(prior[1], number='2.3', name='Изоляция')
    prior[:] = [left, prior[1], right]
    revised[:] = [dict(left, number='2.2'), revised[1], dict(right, number='2.4')]
    return act, old, current, rows


def test_reused_number_needs_reconciled_shift_of_both_neighbours():
    assert fact._renumbered_work(*shifted()) == (0, 1, 'renumbered_work')


@pytest.mark.parametrize('bad', ['name', 'duplicate', 'price', 'group', 'gap', 'duplicate_code', 'period'])
def test_reused_number_not_resolved_by_partial_shift(bad):
    act, old, current, rows = shifted()
    positions = current['estimates'][0]['positions']
    if bad == 'name':
        positions[0]['name'] = 'Другой материал'
    elif bad == 'duplicate':
        positions.append(dict(positions[2], number='2.5'))
    elif bad == 'price':
        positions[2]['unit_price'] = dict(work=25)
    elif bad == 'group':
        positions[0]['group'] = dict(number='2', name='Другой корпус')
    elif bad == 'gap':
        positions.pop()
    elif bad == 'duplicate_code':
        positions.append(dict(positions[2], name='Иное'))
    elif bad == 'period':
        rows[0]['periods'][0]['amount'] += 10
    assert fact._renumbered_work(act, old, current, rows) is None


@pytest.mark.parametrize('scope', ['remaining', 'accepted', None])
def test_shift_requires_full_estimate_on_both_sides(scope):
    for index in (1, 2):
        args = shifted()
        args[index]['estimates'][0]['scope'] = scope
        assert fact._renumbered_work(*args) is None
