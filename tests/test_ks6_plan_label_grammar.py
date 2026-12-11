"""Finite source labels select plan; a left completed block never supplies it."""
import calendar
import copy
import datetime as dt
import hashlib
import io
import zipfile

import openpyxl
import pytest

import developaid_monitor_ledger_lifetime as lifetime
import developaid_monitor_ledgers as ledgers


def lifetime_workbook(plan_label='Сметный объем', *, changes=None):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = 'Накопительная'
    for row in (["Генподрядчик", None, 'ООО «Заказчик»'],
                ["Подрядчик", None, 'ООО «Подрядчик»'],
                ["Договор", "Учебный-1"], ["Дата", dt.date(2025, 1, 1)]):
        sheet.append(row)
    for column, text in {3: 'Наименование работ', 4: 'Ед. изм.',
                         5: 'Выполнено работ', 8: plan_label,
                         51: 'Выполнено с начала строительства', 53: 'Осталось выполнить'}.items():
        if text is not None:
            sheet.cell(28, column, text)
    for column, text in {5: 'Количество', 6: 'Цена СМР', 7: 'Стоимость всего, руб. без НДС',
                         8: 'Количество', 9: 'Цена СМР', 10: 'Стоимость всего, руб. без НДС'}.items():
        sheet.cell(29, column, text)
    for index in range(20):
        year, month = 2025 + index // 12, index % 12 + 1
        first = dt.date(year, month, 1)
        last = dt.date(year, month, calendar.monthrange(year, month)[1])
        column = 11 + 2 * index
        sheet.cell(28, column, f'Выполнение №{index + 1} ({first:%d.%m.%Y} - {last:%d.%m.%Y})')
        sheet.cell(29, column, 'Количество')
        sheet.cell(29, column + 1, 'Стоимость всего, руб. без НДС')
        sheet.cell(30, column, 1)
        sheet.cell(30, column + 1, 10)
    for column in (51, 53):
        sheet.cell(29, column, 'Количество')
        sheet.cell(29, column + 1, 'Стоимость всего, руб. без НДС')
    for column, value in {1: 1, 2: '1.1', 3: 'Учебная работа', 4: 'м2',
                          5: 999, 6: 9999, 7: 999999,
                          8: 100, 9: 10, 10: 1000,
                          51: 20, 52: 200, 53: 80, 54: 800}.items():
        sheet.cell(30, column, value)
    sheet.cell(31, 1, 'Всего работ:')
    sheet.cell(31, 10, 1000)
    sheet.cell(31, 52, 200)
    for row in sheet:
        for cell in row:
            if isinstance(cell.value, (int, float)):
                cell.number_format = '#,##0.00'
    for address, value in (changes or {}).items():
        sheet[address] = value
    result = io.BytesIO()
    book.save(result)
    return result.getvalue()


def parse_workbook(payload):
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr('Учебный источник.xlsx', payload)
    result = ledgers.parse_archive(archive.getvalue(), 'Учебный архив.zip')
    ledger, = result['ledgers']
    return ledger


@pytest.mark.parametrize('label', ['Сметный объем', ' СМЕТНЫЙ\nОБЪЁМ ', 'Сметный расчет'])
def test_finite_plan_label_keeps_H_plan_and_twenty_periods_separate_from_left_completed(label):
    payload = lifetime_workbook(label)
    rows = ledgers._read_workbook('Учебный источник.xlsx', payload)[0][1]
    profile = lifetime.profile(rows)
    assert (profile['hi'], profile['plan_header'], profile['cumulative_header']) == (27, 7, 50)
    assert profile['name'] == 2 and profile['unit'] == 3
    assert profile['plan']['quantity'] == 7 and profile['plan']['total'] == 9
    assert len(profile['periods']) == 20
    ledger = parse_workbook(payload)
    item, = ledger['items']
    assert ledger['file_sha256'] == hashlib.sha256(payload).hexdigest()
    assert lifetime.valid_scope(ledger) and ledger['period_scope'] == lifetime.SCOPE
    assert ledger['scope_proof']['plan_header'] == {'cell': 'H28', 'label': label}
    assert (item['plan_quantity'], item['planned_amount']) == (100, 1000)
    assert (item['completed_quantity'], item['completed_amount']) == (20, 200)
    assert item['source']['plan_quantity_cell'] == 'H30'
    assert item['source']['planned_amount_cell'] == 'J30'
    assert item['source']['completed_quantity_cell'] == 'AY30'
    assert item['source']['completed_amount_cell'] == 'AZ30'
    assert len(item['periods']) == 20
    assert (item['periods'][0]['date_start'], item['periods'][-1]['date_end']) == ('2025-01-01', '2026-08-31')
    assert all((period['quantity'], period['amount']) == (1, 10) for period in item['periods'])


@pytest.mark.parametrize('label', [None, 'Объем', 'Выполнено работ', 'Сметный объем работ',
                                  'Сметный объем по договору', 'Сметный расчет работ'])
def test_other_labels_and_prefixes_cannot_choose_plan_or_fall_back_to_left_completed(label):
    with pytest.raises(ledgers.LedgerProblem, match='отдельные группы'):
        parse_workbook(lifetime_workbook(label))


@pytest.mark.parametrize('label', [None, 'Объем', 'Выполнено работ', 'Сметный объем работ',
                                  'Сметный объем по договору', 'Сметный расчет работ'])
def test_scope_proof_uses_the_same_finite_plan_label_grammar(label):
    ledger = parse_workbook(lifetime_workbook())
    assert lifetime.valid_scope(ledger)
    changed = copy.deepcopy(ledger)
    changed['scope_proof']['plan_header']['label'] = label
    assert not lifetime.valid_scope(changed)


@pytest.mark.parametrize('second', ['Сметный расчет', 'Сметный объем'])
def test_two_explicit_plan_labels_remain_ambiguous(second):
    with pytest.raises(ledgers.LedgerProblem, match='отдельные группы'):
        parse_workbook(lifetime_workbook(changes={'E28': second}))


@pytest.mark.parametrize('second', ['Наименование работ', 'Ед. изм.', 'Выполнено с начала строительства'])
def test_other_header_group_cardinality_is_still_required(second):
    with pytest.raises(ledgers.LedgerProblem, match='отдельные группы'):
        parse_workbook(lifetime_workbook(changes={'B28': second}))


def test_period_group_is_still_required():
    changes = {openpyxl.utils.get_column_letter(11 + 2 * i) + '28': None for i in range(20)}
    with pytest.raises(ledgers.LedgerProblem, match='отдельные группы'):
        parse_workbook(lifetime_workbook(changes=changes))


def test_plan_period_cumulative_order_guard_is_not_bypassed_by_new_label():
    changes = {'K28': None, 'E28': 'Выполнение №1 (01.01.2025 - 31.01.2025)'}
    with pytest.raises(ledgers.LedgerProblem, match='расположены неоднозначно'):
        parse_workbook(lifetime_workbook(changes=changes))
