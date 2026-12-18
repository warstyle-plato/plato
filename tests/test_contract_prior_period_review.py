"""Historical quantities may explain a blank, without changing accepted work."""
import copy
import datetime as dt

import pytest
from developaid_contract_rds import _prior_period_review


def sample():
    cut = '2026-09-01'
    start = dt.date(2026, 8, 1)
    estimate = dict(scope='remaining', edition=dict(date=start.isoformat()))
    row = dict(number='1', name='Монтаж', unit='шт', contract_quantity=7,
               physical_audit=dict(state='known_source_value_unaccepted'), fact_quantity=None)
    source = dict(sheet='Test', file_sha256='a'*64, snapshot_id='S', source_date=cut, row=5)
    periods = [dict(date_start=f'2026-0{i}-01', date_end=f'2026-0{i}-25', quantity=q,
                    source=dict(source, quantity_cell=cell))
               for i, (q, cell) in enumerate([(3, 'K5'), (7, 'M5'), (None, 'O5')], 6)]
    item = dict(name=row['name'], unit=row['unit'], position=row['number'], source=source,
                quantity_cut=cut, snapshot_date=cut, planned=10, plan_quantity=10, completed_quantity=10,
                periods=periods)
    fact = dict(source='ks6a', cut=cut, physical_source_rows=[item])
    return row, fact, estimate, start, cut, fact['physical_source_rows']


def test_matching_prior_cell_is_only_an_explanation():
    args = sample()
    old = copy.deepcopy(args)
    note = _prior_period_review(*args)
    assert 'M5' in note and 'K5' not in note and '25.07.2026' in note
    assert '01.08.2026' in note and 'не включён' in note
    assert old == args


@pytest.mark.parametrize('case', ['same_day', 'scope', 'duplicate', 'overlap', 'foreign', 'unknown',
                                  'row', 'repeated', 'total', 'zero', 'current', 'unit', 'duplicate_cell'])
def test_ambiguous_or_already_used_period_is_never_suggested(case):
    args = sample()
    row, fact, estimate, start, cut, _ = args
    item, = fact['physical_source_rows']
    first, match, last = item['periods']
    if case == 'same_day':
        match['date_end'] = last['date_start'] = start.isoformat()
    elif case == 'scope':
        estimate['scope'] = 'full'
    elif case == 'duplicate':
        fact['physical_source_rows'].append(item)
    elif case == 'overlap':
        first['date_end'] = match['date_start']
    elif case == 'foreign':
        match['source']['file_sha256'] = 'b'*64
    elif case == 'unknown':
        item['undated_periods'] = [last]
    elif case == 'row':
        match['source']['quantity_cell'] = 'M8'
    elif case == 'repeated':
        first['quantity'] = 7
        item['plan_quantity'] = item['completed_quantity'] = 14
    elif case == 'total':
        item['plan_quantity'] = item['completed_quantity'] = 11
    elif case == 'zero':
        row['fact_quantity'] = 0
    elif case == 'current':
        last['quantity'] = 7
    elif case == 'unit':
        item['unit'] = 'м'
    else:
        first['source']['quantity_cell'] = 'M5'
    assert _prior_period_review(*args) is None


def test_remaining_quantity_explains_prior_work_without_changing_the_current_fact():
    from developaid_contract_rds import _remaining_period_note

    args = sample()
    row, fact, estimate, start, cut, matches = args
    item, = matches
    estimate['edition']['date'] = '2026-08-20'
    item.update(completed_quantity=12, plan_quantity=17)
    item['periods'][2]['quantity'] = 2
    event = dict(work_quantity=2, end='2026-08-25', source=item['periods'][2]['source'])
    row.update(fact_quantity=2, physical_audit=dict(state='confirmed_quantity', accepted_events=[event]))
    original = copy.deepcopy(args)
    note = _remaining_period_note(*args)
    assert 'всего 12 шт' in note and '10 шт' in note and 'учтено 2 шт' in note
    assert 'K5, M5' in note and '01.08.2026' in note
    assert args == original
    for key, value in [('completed_quantity', 11), ('reported_completed_quantity', 15),
                       ('future_periods_excluded', True), ('undated_periods', [event])]:
        assert not _remaining_period_note(*args[:-1], [dict(item, **{key: value})])
    assert not _remaining_period_note(*args[:-1], matches * 2)
    assert not _remaining_period_note(dict(row, fact_quantity=0), *args[1:])
    event['source'] = dict(event['source'], quantity_cell='K5')
    assert not _remaining_period_note(*args)


def test_historical_periods_alone_never_create_a_current_zero():
    from developaid_contract_rds import _remaining_period_note

    args = sample()
    note = _remaining_period_note(*args)
    assert 'не подтверждено' in note and 'учтено 0' not in note
    assert args[0]['fact_quantity'] is None
