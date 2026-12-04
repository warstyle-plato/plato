"""An identical source scope can regain metadata without admitting new facts."""
import copy

import pytest

import developaid_contract_estimate_discovery as discovery
from tests.test_contract_new_estimate_stays_pending import owned_record, held, hierarchy_pair


def rebound(record):
    record['estimate_layout'] = discovery.bound_layout(record, record['estimate_layout'])


def footer_pair():
    fresh = owned_record(active=True, positions=2)
    estimate = fresh['estimates'][0]
    estimate['annex'] = None
    estimate['totals'] = [{'kind': 'overall', 'label': 'Итого', 'page': 1,
                           'material': 0, 'work': 21, 'amount': 21, 'checked': True}]
    rebound(fresh)
    old = copy.deepcopy(fresh)
    old['estimates'][0].pop('reader_version')
    old['estimates'][0]['totals'] = []
    old.pop('estimate_layout')
    return old, fresh


def headings_pair():
    fresh = owned_record(active=True, positions=2)
    estimate = fresh['estimates'][0]
    for position in estimate['positions']:
        position['section'] = 'Учебный раздел'
    estimate['structure'] = [
        {'number': '', 'name': 'Учебный раздел', 'page': 1, 'before_position': 0,
         'unit': None, 'quantity': None},
        {'number': '1', 'name': 'Учебная группа', 'page': 1, 'before_position': 0,
         'unit': None, 'quantity': None}]
    rebound(fresh)
    old = copy.deepcopy(fresh)
    old['estimates'][0].pop('structure')
    old.pop('estimate_layout')
    return old, fresh


@pytest.mark.parametrize('pair', [footer_pair, headings_pair])
def test_redundant_source_metadata_preserves_every_other_active_component(pair):
    old, fresh = pair()
    result = held(old, fresh)
    assert result['estimates'] == fresh['estimates']
    assert 'estimate_discovery' not in result
    assert {k:v for k,v in result.items() if k not in ('estimates', 'estimate_layout')} == {
        k:v for k,v in old.items() if k not in ('estimates', 'estimate_layout')}


@pytest.mark.parametrize('change', ['quantity', 'price', 'amount', 'typed_quantity', 'scope', 'annex',
                                   'existing_total', 'unchecked', 'different_total', 'composition', 'reader_type'])
def test_footer_repair_cannot_replace_conflicting_or_new_economic_facts(change):
    old, fresh = footer_pair()
    estimate = fresh['estimates'][0]
    position = estimate['positions'][0]
    if change == 'quantity':
        position['quantity'] += 1
    elif change == 'price':
        position['unit_price']['work'] += 1
    elif change == 'amount':
        position['amount']['total'] += 1
    elif change == 'typed_quantity':
        position['quantity'] = True  # True == 1 must not establish typed source identity.
    elif change in ('scope', 'annex'):
        estimate[change] = 'иная редакция'
    elif change == 'existing_total':
        old['estimates'][0]['totals'] = [dict(estimate['totals'][0], amount=300)]
    elif change == 'unchecked':
        estimate['totals'][0]['checked'] = False
    elif change == 'different_total':
        estimate['totals'][0]['amount'] = 22
    elif change == 'reader_type':
        estimate['reader_version'] = float(estimate['reader_version'])
    else:
        fresh['estimate_composition'] = {'reader_version': 1, 'declarations': []}
    rebound(fresh)
    result = held(old, fresh)
    assert result['estimates'] == old['estimates']
    assert result['estimate_discovery']['financial_adoption'] is False


@pytest.mark.parametrize('repair', ['footer', 'proved_parent'])
def test_a_repaired_table_cannot_borrow_python_equal_changed_types_from_another_table(repair):
    old, fresh = footer_pair() if repair == 'footer' else hierarchy_pair()
    other = owned_record(active=True, positions=1)['estimates'][0]
    old['estimates'].insert(0, copy.deepcopy(other))
    fresh['estimates'].insert(0, copy.deepcopy(other))
    fresh['estimates'][0]['positions'][0]['quantity'] = True
    rebound(fresh)
    result = held(old, fresh)
    assert result['estimates'] == old['estimates']
    assert type(result['estimates'][0]['positions'][0]['quantity']) is int
    assert result['estimate_discovery']['financial_adoption'] is False


def test_heading_restoration_does_not_promote_a_python_equal_unchecked_footer():
    old, fresh = headings_pair()
    old['estimates'][0]['totals'][0]['checked'] = 1
    fresh['estimates'][0]['totals'][0]['checked'] = True
    rebound(fresh)
    result = held(old, fresh)
    assert type(result['estimates'][0]['totals'][0]['checked']) is int
    assert result['estimate_discovery']['financial_adoption'] is False


def test_footer_restoration_does_not_replace_a_typed_heading_index_with_false():
    old, fresh = footer_pair()
    heading = {'number': '1', 'name': 'Учебная группа', 'page': 1,
               'before_position': 0, 'unit': None, 'quantity': None}
    old['estimates'][0]['structure'] = [copy.deepcopy(heading)]
    fresh['estimates'][0]['structure'] = [dict(heading, before_position=False)]
    rebound(fresh)
    result = held(old, fresh)
    assert type(result['estimates'][0]['structure'][0]['before_position']) is int
    assert result['estimate_discovery']['financial_adoption'] is False


@pytest.mark.parametrize('size', [32, 64])
def test_restoring_many_existing_captions_spends_linear_parent_lookups(size):
    class Position(dict):
        parent_lookups = 0

        def get(self, key, default=None):
            if key == 'group':
                Position.parent_lookups += 1
            return super().get(key, default)

    fresh = owned_record(active=True, positions=size)
    estimate = fresh['estimates'][0]
    structure = []
    for index, position in enumerate(estimate['positions']):
        number, name = str(index + 1), f'Учебная группа {index + 1}'
        position.update(number=number + '.1', group={'number': number, 'name': name})
        estimate['positions'][index] = Position(position)
        structure.append({'number': number, 'name': name, 'page': 1, 'before_position': index,
                          'unit': None, 'quantity': None})
    estimate['structure'] = structure
    rebound(fresh)
    old = copy.deepcopy(fresh)
    old['estimates'][0].pop('structure')
    old.pop('estimate_layout')
    Position.parent_lookups = 0
    result = held(old, fresh)
    assert result['estimates'] == fresh['estimates']
    assert Position.parent_lookups <= 8 * size


def test_footer_sum_does_not_round_away_a_smaller_retained_printed_amount():
    old, fresh = footer_pair()
    for record in (old, fresh):
        positions = record['estimates'][0]['positions']
        positions[0]['amount']['total'] = 10**300
        positions[1]['amount']['total'] = 1
    fresh['estimates'][0]['totals'][0].update(amount=10**300, material=None, work=None)
    rebound(fresh)
    result = held(old, fresh)
    assert result['estimates'] == old['estimates']
    assert result['estimate_discovery']['financial_adoption'] is False


@pytest.mark.parametrize('change', ['caption', 'new_parent', 'position', 'duplicate', 'physical_scope',
                                   'source_unknown', 'old_caption', 'checked_total', 'typed_quantity'])
def test_heading_repair_cannot_introduce_a_parent_or_change_financial_eligibility(change):
    old, fresh = headings_pair()
    estimate = fresh['estimates'][0]
    heading = estimate['structure'][1]
    if change in ('caption', 'new_parent'):
        heading['name'] = 'Корпус 8, этажи 12–16' if change == 'new_parent' else 'Новый исходный заголовок'
    elif change == 'position':
        heading['before_position'] = 1
    elif change == 'duplicate':
        estimate['structure'].append(copy.deepcopy(heading))
    elif change == 'physical_scope':
        heading.update(unit='м2', quantity=8)
    elif change == 'source_unknown':
        heading['source_only_unknown'] = True
    elif change == 'old_caption':
        old['estimates'][0]['structure'] = [dict(heading, name='Прежний подтверждённый заголовок')]
    elif change == 'checked_total':
        estimate['totals'][0]['checked'] = True
    else:
        estimate['positions'][0]['quantity'] = True
    rebound(fresh)
    result = held(old, fresh)
    assert result['estimates'] == old['estimates']
    assert result['estimate_discovery']['financial_adoption'] is False
