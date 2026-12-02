"""Missing source values, unparseable values and missing budgets are distinct."""
import copy
import datetime as dt

import pytest

import developaid_actuals as actuals
import developaid_funding_reconciliation as reconciliation
import developaid_management_report as report
from test_payment_issue_provenance import DAY, native_book, payment


def test_legacy_missing_amount_metadata_and_unknown_dates_are_explicit():
    rows = [dict(source_row=n, fields=['amount'],
                 amount_cell={'state': 'missing_saved_value', 'raw_value': None})
            for n in range(10, 17)]
    for row in rows[-3:]:
        row['fields'].append('date')
    before = copy.deepcopy(rows)
    expected = ('В сохранённом РСС отсутствуют суммы 7 платежей. '
                'Даты 3 из них не определены.')
    assert reconciliation.payment_gap_note(rows) == expected
    observed = dict(state='incomplete', total=None, period=None, month=None,
                    known_part={'total': 123}, incomplete_rows=rows)
    note = report._payment_observation_note(observed)
    assert expected in note and 'Известная часть учтённых оплат — 123 ₽.' in note
    assert 'Это не полный итог выбранных расходов.' in note
    assert rows == before and observed['total'] is None
    assert all(word not in note for word in ('ячейк', 'Реестр платежей', 'J10', 'schema'))


def test_uncached_formula_is_missing_saved_amount_not_a_claim_of_blank_cell(tmp_path):
    path = native_book(tmp_path/'formula.xlsx', {10: payment('=SUM(3,4)')})
    parsed = actuals.read_payments(path, include_incomplete=True, include_cell_metadata=True)
    sums = report._sums(parsed['rows'], {'start': DAY, 'end': DAY}, lambda _: True)
    assert sums['total'] is None and sums['known_part']['total'] == 0
    note = reconciliation.payment_gap_note(sums['incomplete_rows'])
    assert note == 'Сумма 1 платежа не определена.'
    assert sums['incomplete_rows'][0]['amount_cell']['state'] == 'missing_formula_result'
    assert 'пуст' not in note and 'не заполнен' not in note
    import openpyxl
    book = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        assert book[actuals._PAYMENTS_SHEET]['J10'].data_type == 'f'
    finally:
        book.close()


@pytest.mark.parametrize('bad', ['не проведено', True, 'not a number'])
def test_invalid_saved_amount_is_not_called_absent_or_zero(tmp_path, bad):
    path = native_book(tmp_path/'invalid.xlsx', {10: payment(bad)})
    parsed = actuals.read_payments(path, include_incomplete=True, include_cell_metadata=True)
    sums = report._sums(parsed['rows'], {'start': DAY, 'end': DAY}, lambda _: True)
    assert sums['total'] is None
    note = reconciliation.payment_gap_note(sums['incomplete_rows'])
    assert note == 'Сумма 1 платежа не распознана.'
    assert 'отсутств' not in note


def test_saved_zero_and_refund_remain_known_without_gap(tmp_path):
    path = native_book(tmp_path/'zero.xlsx', {10: payment(0), 11: payment(-10)})
    parsed = actuals.read_payments(path, include_incomplete=True, include_cell_metadata=True)
    sums = report._sums(parsed['rows'], {'start': DAY, 'end': DAY}, lambda _: True)
    assert sums['total'] == -10 and sums['state'] == 'observed'
    assert report._payment_observation_note(sums) == ''
    assert reconciliation.payment_gap_note(sums['incomplete_rows']) == ''


def test_legacy_issue_without_raw_metadata_remains_unknown():
    rows = [dict(source_row=10, fields=['amount', 'date', 'estimate_code'])]
    before = copy.deepcopy(rows)
    note = reconciliation.payment_gap_note(rows)
    assert note == ('Сумма 1 платежа не определена. Дата 1 из них не определена. '
                    'Для 1 платежа не определён вид расходов.')
    assert 'отсутств' not in note and rows == before


def test_missing_month_is_named_without_claiming_rss_failure():
    block = dict(state='partial', month='2026-12-01', budget_file=None,
                 reason='Не загружен бюджет (план-факт БДДС), в котором есть 12.2026 — плана на месяц нет.')
    assert report._budget_missing_plan_note(block, {'plan': None}) == (
        'В загруженных бюджетах нет плана на декабрь 2026.')


def test_missing_line_does_not_claim_entire_month_absent():
    block = dict(state='ok', month='2026-12-01', budget_file='2026-11-30')
    assert report._budget_missing_plan_note(block, {'plan': None}) == (
        'В загруженном бюджете нет плановой суммы для этого раздела.')


def test_unknown_units_or_missing_rss_keep_their_actual_reason():
    for reason in ('Единицы денежных сумм не подтверждены.',
                   'Отчёт РСС на выбранную дату не загружен.'):
        block = dict(state='partial', month='2026-12-01', budget_file=None, reason=reason)
        assert report._budget_missing_plan_note(block, {'plan': None}) == reason


def test_known_zero_plan_is_distinct_from_absent_plan():
    block = dict(state='ok', month='2026-12-01', budget_file='2026-11-30')
    line = dict(plan=0, fact=0, remaining=0)
    before = copy.deepcopy(line)
    assert report._budget_missing_plan_note(block, line) == (
        'План за декабрь 2026 равен нулю. Процент выполнения не определяется.')
    assert line == before


@pytest.mark.parametrize('block', [{}, {'state': 'missing'}, {'month': 'not-a-date'}])
def test_missing_or_unreadable_month_metadata_does_not_invent_a_missing_file(block):
    assert report._budget_missing_plan_note(block, {}) == 'План на выбранный месяц не получен.'
