"""Native literal blanks are zero; genuine unknown source results stay unknown."""
import hashlib

import pytest

import developaid_actuals as actuals
import developaid_admin_expenses_cash as cash
import developaid_management_report as report
import developaid_monitor_contract_risk as risk
import developaid_monitor_dashboard as dashboard
from test_payment_issue_provenance import DAY, ESTIMATE, bounds, native_book, payment


@pytest.mark.parametrize('value', [None, '', '   ', 0, -0.0])
def test_known_zero_keeps_source_rows_without_dates_or_scope(tmp_path, value):
    path = native_book(tmp_path/'zero.xlsx', {10: {'B': 'Native row', 'J': value}})
    before = path.read_bytes()
    parsed = actuals.read_payments(path, include_incomplete=True, include_cell_metadata=True)
    row, = parsed['rows']
    assert row['source_row'] == 10 and row['amount'] == 0
    assert row['date'] is None and row['estimate_code'] == ''
    assert row['amount_cell']['coordinate'] == 'J10'
    assert parsed['total'] == parsed['undated'] == 0
    assert parsed['first'] is parsed['last'] is None
    if value is None or isinstance(value, str):
        assert row['amount_cell']['blank_amount_as_zero'] is True
        assert row['amount_cell']['formula_present'] is False
    sums = report._sums(parsed['rows'], bounds(), lambda _: None)
    assert sums['total'] == sums['period'] == sums['month'] == 0
    assert sums['state'] == 'observed' and sums['incomplete_rows'] == []
    assert sums['by_month'] == {} and not sums['unallocated_undated_rows']
    paid = dashboard._paid_in_chapters(path, ESTIMATE, ('2',), cut=DAY)
    assert paid['total'] == paid['borrowed'] == 0
    assert paid['observed_count'] == 0 and paid['incomplete_rows'] == []
    assert risk.payments(path, DAY) == ([], [])
    assert actuals.money_value(None) is None  # No global blank-to-zero fallback.
    assert path.read_bytes() == before


@pytest.mark.parametrize('value', ['=SUM(3,4)', 'not a number', True, 'NaN', 'inf'])
def test_unknown_amount_still_blocks_a_complete_total(tmp_path, value):
    path = native_book(tmp_path/'unknown.xlsx', {10: payment(value)})
    parsed = actuals.read_payments(path, include_incomplete=True, include_cell_metadata=True)
    row, = parsed['rows']
    assert row['amount'] is None and parsed['total'] is None
    if isinstance(value, str) and value.startswith('='):
        assert row['amount_cell']['state'] == 'missing_formula_result'
        assert row['amount_cell']['formula_present'] is True
        assert row['amount_cell']['blank_amount_as_zero'] is False
    sums = report._sums(parsed['rows'], bounds(), lambda _: True)
    assert sums['total'] is None and sums['state'] == 'incomplete'
    assert sums['incomplete_rows'][0]['fields'] == ['amount']
    paid = dashboard._paid_in_chapters(path, ESTIMATE, ('2',), cut=DAY)
    assert paid['total'] is None and paid['observed_count'] == 0
    assert paid['incomplete_rows'][0]['fields'] == ['amount']


def test_zero_rows_change_no_nonzero_cash_consumer_or_source_bytes(tmp_path):
    base = {10: payment(100), 11: payment(-25)}
    plain = native_book(tmp_path/'plain.xlsx', base)
    mixed = native_book(tmp_path/'mixed.xlsx', base | {
        12: {'B': 'Missing date and scope', 'J': None},
        13: payment(None, G='unreadable', I=None),
        14: payment(0, G='unreadable', I=None),
    })
    source_hash = hashlib.sha256(mixed.read_bytes()).hexdigest()
    parsed = [actuals.read_payments(path, include_incomplete=True, include_cell_metadata=True)
              for path in (plain, mixed)]
    assert [len(p['rows']) for p in parsed] == [2, 5]
    assert parsed[0]['total'] == parsed[1]['total'] == 75
    sums = [report._sums(p['rows'], bounds(), lambda _: True) for p in parsed]
    assert sums[0] == sums[1] and sums[0]['total'] == 75
    paid = [dashboard._paid_in_chapters(path, ESTIMATE, ('2',), cut=DAY)
            for path in (plain, mixed)]
    assert paid[0] == paid[1] and paid[0]['total'] == 75 and paid[0]['observed_count'] == 2
    crosswalk = {'articles_by_estimate_code': {'2.6': {'project_management'}}}
    cash_values = [cash.calculate({'budget': 500}, p, {'rows': []}, crosswalk, {}, DAY.isoformat())
                   for p in parsed]
    assert cash_values[0] == cash_values[1]
    assert cash_values[0]['paid_observed_net'] == 75
    risk_values = [risk.payments(path, DAY) for path in (plain, mixed)]
    assert not risk_values[0][1] and not risk_values[1][1]
    for field in ('contractor', 'contract', 'contract_date', 'date', 'amount'):
        assert [r[field] for r in risk_values[0][0]] == [r[field] for r in risk_values[1][0]]
    assert sum(r['amount'] for r in risk_values[1][0]) == 75
    assert hashlib.sha256(mixed.read_bytes()).hexdigest() == source_hash
