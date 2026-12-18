from io import BytesIO

from openpyxl import Workbook, load_workbook
import pytest

import developaid_contract_gpr_export as export


def test_native_plan_keeps_dates_zero_gap_decimal_and_literal_name():
    book = Workbook()
    line = dict(code='ряд 3', section='=2+2', name='=1+1', unit='м', quantity=1.5,
                daily_plan={'2026-03-31': 0, '2026-04-02': 1.5})
    export._write_daily_plan(book, {'lines': [line]})
    out = BytesIO()
    book.save(out)
    page = load_workbook(out)['План по дням']
    assert [cell.value.date().isoformat() for cell in page[2][5:]] == ['2026-03-31', '2026-04-01', '2026-04-02']
    assert [cell.value for cell in page[3][5:]] == [0, None, 1.5]
    assert page['B3'].data_type == page['C3'].data_type == 's'
    assert page['C3'].value == '=1+1'


def test_calendar_without_daily_values_adds_no_sheet():
    book = Workbook()
    export._write_daily_plan(book, {'lines': [{'name': 'Поставка'}]})
    assert len(book.worksheets) == 1


@pytest.mark.parametrize('day, value', [('bad', 1), ('2026-03-01', '=2+2')])
def test_bad_daily_entry_blocks_the_workbook(day, value):
    with pytest.raises(export.rds_export.ExportProblem):
        export._write_daily_plan(Workbook(), {'lines': [{'name': 'Работа', 'daily_plan': {day: value}}]})
