"""Clean, entirely generated workbook for the report-layout demonstration."""
import io
import copy

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont


def report_book(name='ОТЧЁТ', mutate=None):
    book = openpyxl.Workbook(); sheet = book.active; sheet.title = name
    sheet['B2'] = 'Учебный проект · пример оформления финмодели'
    sheet.merge_cells('B2:H2'); sheet['B2'].font = Font(name='Calibri', size=14, bold=True)
    for column, width in {'B': 17, 'C': 10, 'D': 10, 'E': 10, 'F': 18, 'G': 21, 'H': 21}.items():
        sheet.column_dimensions[column].width = width
    grey = PatternFill('solid', fgColor='FFD9D9D9')
    thin = Side(style='thin', color='FFAAAAAA')
    for row, title in ((4, 'ФЭП'), (20, 'Расшифровка статей')):
        sheet.cell(row, 2, title); sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=8)
        sheet.cell(row, 2).font = Font(name='Calibri', size=11, bold=True)
        sheet.cell(row, 2).fill = grey; sheet.row_dimensions[row].height = 23
    for row in (6, 22):
        sheet.cell(row, 2, 'Показатель'); sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        for col, label in ((6, 'ИТОГО млн.р'), (7, 'Тыс. руб/кв.м NSA'), (8, 'Тыс. руб/кв.м GBA')):
            sheet.cell(row, col, label)
        for cell in sheet[row][1:8]:
            cell.font = Font(name='Calibri', size=10, bold=True); cell.fill = grey
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            cell.border = Border(bottom=thin)
        sheet.row_dimensions[row].height = 33
    rows = [('Доходы', 1250.4, 125.04, 100.03), ('Расходы', 900, 90, 72),
            ('EBITDA', 350.4, 35.04, 28.03), ('Проценты', 50.4, 5.04, 4.03),
            ('Налоги', 50, 5, 4), ('Чистая прибыль', 250, 25, 20),
            ('Кредиты', 600, 60, 48), ('Маржинальность', .2, None, None),
            ('NPV', 123.4, 12.34, 9.87), ('IRR', .1725, None, None), ('LLCR', 1.45, None, None)]
    for row, values in enumerate(rows, 7):
        sheet.cell(row, 2, values[0]); sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        for col, value in enumerate(values[1:], 6):
            if value is not None: sheet.cell(row, col, value)
            sheet.cell(row, col).number_format = '#,##0.0;(#,##0.0);"-"'
        if values[0] in {'Маржинальность', 'IRR'}: sheet.cell(row, 6).number_format = '0.0%'
        if values[0] == 'LLCR': sheet.cell(row, 6).number_format = '0.00"x"'
        if values[0] in {'EBITDA', 'Чистая прибыль'}:
            for cell in sheet[row][1:8]: cell.font = Font(name='Calibri', size=11, bold=True)
    for row, (label, amount) in enumerate([('Земельный участок', 120.5), ('Строительные работы', 650.25), ('Прочие расходы', 129.25)], 23):
        sheet.cell(row, 2, label); sheet.merge_cells(start_row=row, start_column=2, end_row=row, end_column=5)
        sheet.cell(row, 2).alignment = Alignment(indent=1)
        sheet.cell(row, 2).font = Font(name='Calibri', size=11, italic=True)
        for col, value in ((6, amount), (7, amount / 10), (8, amount / 12.5)):
            sheet.cell(row, col, value); sheet.cell(row, col).number_format = '#,##0.0'
    sheet.print_area = 'B2:H25'
    cashflow = book.create_sheet('cf_1_new'); cashflow['B2'] = 'Все суммы в тыс. руб.'
    for col, value in ((9, 'ИТОГО'), (10, 'ФАКТ'), (11, 'ПЛАН')): cashflow.cell(6, col, value)
    cashflow['D7'] = 'ЧИСТАЯ ПРИБЫЛЬ'; cashflow['I7'] = 250000
    cashflow['D20'] = 'CASHFLOW_ONLY_MARKER'; cashflow.cell(6, 146, 'Далёкий период'); cashflow.cell(20, 146, 777)
    if mutate: mutate(book, sheet)
    output = io.BytesIO(); book.save(output); book.close(); return output.getvalue()


def representative_report_book():
    """Clean 26-column demo: left report, right source blocks and blank spacers.

    Geometry uses the sanitized worksheet layout; all content/numbers are
    generated examples, independent of the owner's workbook and screenshot.
    """
    book = openpyxl.load_workbook(io.BytesIO(report_book()))
    sheet = book['ОТЧЁТ']
    for merged in list(sheet.merged_cells.ranges): sheet.unmerge_cells(str(merged))
    for row in range(1, 26):
        for col in (6, 7, 8):
            source, target = sheet.cell(row, col), sheet.cell(row, col - 1)
            target.value = source.value; target._style = copy.copy(source._style)
        sheet.cell(row, 8).value = None
    title = sheet['B2'].value; sheet['B1'] = title; sheet['B1'].font = Font(name='Calibri', size=14, bold=True)
    sheet['B1'] = CellRichText(TextBlock(InlineFont(color='FFC00000'), 'Учебный проект'),
                              TextBlock(InlineFont(), ' · пример оформления финмодели'))
    sheet['B2'] = 'ФЭП'; sheet['B2'].fill = PatternFill('solid', fgColor='FFD9D9D9')
    sheet['B2'].font = Font(name='Calibri', size=11, bold=True)
    sheet['B4'] = None; sheet.move_range('B6:H17', rows=-3)
    sheet.column_dimensions['B'].width = 49.140625
    for col, width in {'C': 8.7109375, 'D': 8.7109375, 'E': 11.7109375, 'F': 11.7109375,
                       'G': 6.5703125, 'H': 6.5703125, 'I': 2.42578125, 'J': 23.42578125,
                       'K': 9.140625, 'L': 10.42578125, 'M': 10.5703125, 'N': 12.140625,
                       'O': 13.140625, 'P': 12.28515625, 'Q': 7.28515625, 'R': 7.5703125,
                       'S': 2.7109375, 'T': 18.85546875, 'U': 7.85546875, 'V': 8.42578125,
                       'W': 9.7109375, 'X': 20.5703125, 'Y': 10, 'Z': 10, 'AA': 10}.items():
        sheet.column_dimensions[col].width = width
    sheet['J2'] = 'Дополнительные показатели'; sheet['J3'] = 'Показатель'; sheet['J4'] = 'ИТОГО'
    sheet['T2'] = 'Проверочные показатели'; sheet['X2'] = 'Справочная сводка'
    for ref, label in [('T3:T4', 'Показатель'), ('U3:U4', 'Итог'), ('V3:V4', 'Единица'),
                       ('W3:W4', 'Основание'), ('X3:X4', 'Показатель'), ('Y3:AA3', 'Учебный срез')]:
        sheet.merge_cells(ref); anchor = sheet[ref.split(':')[0]]; anchor.value = label
        anchor.font = Font(name='Calibri', size=10, bold=True); anchor.fill = PatternFill('solid', fgColor='FFD9D9D9')
        anchor.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    for col, label in ((25, 'ИТОГО'), (26, 'NSA'), (27, 'GBA')): sheet.cell(4, col, label)
    for row in range(5, 11):
        sheet.cell(row, 10, 'Учебный показатель ' + str(row - 4))
        sheet.cell(row, 20, 'Проверка ' + str(row - 4)); sheet.cell(row, 24, 'Справочно ' + str(row - 4))
        for col in list(range(11, 19)) + [21, 25, 26, 27]:
            sheet.cell(row, col, 100 + 10 * (row - 5) + col); sheet.cell(row, col).number_format = '#,##0.0'
    sheet.row_dimensions[3].height = 60; sheet.print_area = 'B1:AA25'
    output = io.BytesIO(); book.save(output); book.close(); return output.getvalue()
