"""A stale book cannot turn a surviving closing summary into execution."""
import datetime as dt

import developaid_contract_execution_books as books
import developaid_contract_register_display as display
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from test_closing_summary_contracts import closing_book
from test_contract_logical_ownership import changed_book
from test_contract_execution_books import mixed, prepare, PROJECT, CUT
from test_monitor_cumulative_ledgers import archive


def test_stale_choice_with_only_surviving_summary_has_no_known_percentage(mixed):
    _, arguments = prepare(mixed)
    books.confirm(PROJECT, mixed['id'], CUT, **arguments)
    old = ledgers.list_snapshots(PROJECT)[0]['snapshot_id']
    summary = changed_book(closing_book(reference='Дог. № А-1 от 01.01.25'),
        {'A1':'ООО «Заказчик»','A3':'ООО «Подрядчик»','D7':3,
         'E7':dt.date(2026,6,1),'F7':80}, {'C8':1500,'F8':380})
    cut = '2026-11-14'
    ledgers.store_archive(PROJECT, archive([('closing.xlsx', summary)]), cut)
    current = ledgers.snapshot_inventory(PROJECT)
    ledgers.change_snapshot_activity(PROJECT, old, current['revision'])
    row, = contracts.build(PROJECT, cut, include_history=False)['rows']
    assert row['id'] == mixed['id'] and row['source_kind'] == 'closing_summary'
    assert row['summary_progress']['state'] == 'known'  # The independently readable audit survives.
    assert row['execution_book_choice']['state'] == 'stale'
    shown = display.completion(row, cut)
    assert shown['state'] == 'unknown' and shown['ratio'] is None
    assert row['completed'] is None
