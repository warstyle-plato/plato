"""Unknown period coordinates/facts have stable signatures without becoming zero."""
import copy
import itertools

import pytest

import developaid_contract_detail_history as history
import developaid_contract_period_stream as stream
from tests.test_contract_detail_history import CUT, period, source, view


def signature(periods=(), undated=()):
    return history._view_values({'periods': list(periods), 'undated_periods': list(undated)})


@pytest.mark.parametrize('missing_date', ['date_start', 'date_end'])
def test_missing_date_and_known_date_have_order_independent_unmodified_signatures(missing_date):
    values = [dict(period(1), **{missing_date: None}), period(1), period(2)]
    before = copy.deepcopy(values)
    signatures = [signature(order) for order in itertools.permutations(values)]
    assert all(value == signatures[0] for value in signatures)
    assert len(signatures[0][2]) == 3
    assert any(None in key[:2] for key, _ in signatures[0][2])
    assert values == before  # A comparison key must not invent dates in the source.


@pytest.mark.parametrize('fact', history._FACTS)
def test_equal_period_keys_keep_unknown_zero_and_numeric_facts_distinct(fact):
    values = [dict(period(1), **{fact: value}) for value in (None, 0, 2, 10)]
    results = [signature(order) for order in itertools.permutations(values)]
    assert all(value == results[0] for value in results)
    index = history._FACTS.index(fact)
    assert [facts[index] for _, facts in results[0][2]] == [None, 0.0, 2.0, 10.0]
    assert signature([values[0]]) != signature([values[1]])


def test_equal_undated_labels_preserve_unknown_numeric_facts_and_multiplicity():
    values = [{'label': 'КС-2 № 1', 'amount': amount} for amount in (None, 0, 2, 10)]
    before = copy.deepcopy(values)
    signatures = [signature(undated=order) for order in itertools.permutations(values)]
    assert all(value == signatures[0] for value in signatures)
    assert [facts[2] for _, facts in signatures[0][3]] == [None, 0.0, 2.0, 10.0]
    assert signature(undated=values) != signature(undated=[*values, values[0]])
    assert all('date_start' not in value and 'date_end' not in value for value in values)
    assert values == before


def test_previously_comparable_numeric_and_date_order_keeps_its_signature():
    values = [period(2, 100), period(1, 10), period(1, -2), period(1, 2), period(1, 0)]
    ordered = signature(values)[2]
    assert [(key[0], facts[2]) for key, facts in ordered] == [
        ('2026-01-01', -2.0), ('2026-01-01', 0.0), ('2026-01-01', 2.0),
        ('2026-01-01', 10.0), ('2026-02-01', 100.0)]
    expected = [(history._period_key(values[i]), history._period_value(values[i])) for i in (2, 4, 3, 1, 0)]
    assert history._digest(ordered) == history._digest(expected)


def duplicate_views(*, changed=False):
    original = view(dict(period(1), amount=None), period(1, 0), completed_amount=None)
    duplicate = copy.deepcopy(original)
    duplicate['source']['row'] = 10
    duplicate.update(is_duplicate=True, duplicate_of={
        'filename': 'KS.xlsx', 'sheet': 'Работы', 'row': 9, 'period_year': 2026})
    duplicate['periods'].reverse()
    if changed:
        duplicate['periods'][1]['amount'] = 0
    return source('2026-03-01', original, duplicate)


def test_verified_duplicate_alias_accepts_only_equal_optional_values():
    ledger, views = duplicate_views()
    before = copy.deepcopy((ledger, views))
    records = history._records(ledger, views)
    assert len(records) == 1 and len(records[0]['aliases']) == 1
    assert records[0]['view']['completed_amount'] is None
    assert (ledger, views) == before
    ledger, views = duplicate_views(changed=True)
    records = history._records(ledger, views)
    assert len(records) == 2 and 'duplicate' in records[1]['problems']


def test_same_sha_period_stream_signature_ignores_only_view_order_not_optional_changes():
    first = source('2026-03-01', view(dict(period(1), amount=None), period(1, 0)))
    second = copy.deepcopy(first)
    second[0].update(source_date='2026-04-01', archive_snapshot_id='later-source')
    second[1][0]['periods'].reverse()
    before = copy.deepcopy((first, second))
    _, selection = stream.prepare([first, second], {})
    assert selection is None or selection['reason_code'] != 'contradictory_native_parse'
    assert (first, second) == before
    second[1][0]['periods'][1]['amount'] = 0  # None and confirmed zero are different parses.
    rejected, selection = stream.prepare([first, second], {})
    assert len(rejected) == 2
    assert selection['state'] == 'unknown'
    assert selection['reason_code'] == 'contradictory_native_parse'


def test_missing_date_remains_unknown_after_pure_composition():
    raw = view(dict(period(1), date_start=None), period(1),
               completed_amount=None, completed_quantity=None)
    original = source('2026-03-01', raw)
    before = copy.deepcopy(original)
    item, = history.compose([original], CUT)['items']
    assert item['detail_history_state'] == 'unknown'
    assert 'period' in item['detail_history_problems']
    assert item['completed_amount'] is None and item['completed_quantity'] is None
    assert item['history_sources'][0]['view']['periods'][0]['date_start'] is None
    assert original == before
