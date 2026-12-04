"""Invented native tables: an omitted total price and a disjoint stamp are not data."""
import pytest
import pymupdf as pm

import developaid_contract_documents as documents
from tests.test_contract_documents_are_read_from_their_tables import _font, estimate_pdf

COLS = (40, 70, 260, 300, 340, 410, 480, 550, 620, 700)


def _text(page, x, y, text):
    page.insert_text((x, y), text, fontsize=7, fontname='cyr')


def _frame(page, left, top, right, bottom):
    for a, b in (((left, top), (right, top)), ((right, top), (right, bottom)),
                 ((right, bottom), (left, bottom)), ((left, bottom), (left, top))):
        page.draw_line(a, b, color=(0, 0, 1))


def _table(page, *, top=100, colour=(0, 0, 0), bad=None, material='0', work='15', row_number='1.1'):
    bottom = top + 64
    for y in (top, top+40, bottom):
        page.draw_line((COLS[0], y), (COLS[-1], y), color=colour)
    page.draw_line((COLS[4], top+20), (COLS[-1], top+20), color=colour)
    for i, x in enumerate(COLS):
        start = top+20 if i in (5, 7, 8) else top
        page.draw_line((x, start), (x, bottom), color=colour)
    for x, label in zip(COLS[:4], ('№ п/п', 'Наименование работ', 'Ед. изм.', 'Кол-во')):
        _text(page, x+3, top+20, label)
    _text(page, COLS[4]+5, top+14, '' if bad == 'missing_parent' else 'Цена Цена' if bad == 'duplicate_parent' else 'Цена за ед.')
    _text(page, COLS[6]+5, top+14, 'Стоимость')
    leaves = ['Материал', 'Работа', 'Материал', 'Работа', 'ВСЕГО']
    if bad == 'swapped':
        leaves[:2] = ['Работа', 'Материал']
    if bad == 'duplicate_leaf':
        leaves[0] = 'Материал Материал'
    if bad == 'missing_leaf':
        leaves[3] = ''
    for x, label in zip(COLS[4:], leaves):
        _text(page, x+3, top+34, label)
    for x, value in zip(COLS, (row_number, 'Учебный монтаж', 'м2', '2', material, work, '0', '30', '30')):
        _text(page, x+3, top+56, value)


def native_pdf(*, footer=True, colour=(0, 0, 0), bad=None, material='0', work='15', second_table=False):
    doc = pm.open()
    page = doc.new_page(width=800, height=800)
    page.insert_font(fontname='cyr', fontfile=_font())
    _text(page, 40, 40, 'Договор подряда № 17-Т от 01.02.2026')
    _text(page, 40, 60, 'Приложение № 1. Расчёт договорной стоимости')
    _table(page, colour=colour, bad=bad, material=material, work=work)
    if footer:
        _frame(page, 20, 650, 760, 740)
        _text(page, 30, 690, 'Отдельная рамка. Посторонние данные 99 999')
    if second_table:
        _table(page, top=300, row_number='8.1')
    raw = doc.tobytes(); doc.close()
    return raw


@pytest.mark.parametrize('colour', [(0, 0, 0), (0, 0, 1), (0.7, 0, 0)])
def test_nine_columns_with_disjoint_footer_keep_printed_roles_and_no_total_unit_price(colour):
    plain = documents.read(native_pdf(footer=False, colour=colour))
    framed = documents.read(native_pdf(colour=colour))
    assert len(plain['estimates']) == len(framed['estimates']) == 1
    assert plain['estimates'] == framed['estimates']
    row, = framed['estimates'][0]['positions']
    assert row['number'] == '1.1' and row['name'] == 'Учебный монтаж'
    assert row['unit'] == 'м2' and row['quantity'] == 2
    assert row['unit_price'] == {'material': 0, 'work': 15, 'total': None}
    assert row['amount'] == {'material': 0, 'work': 30, 'total': 30}
    assert row['page'] == 1
    assert '99 999' not in str(framed['estimates'])


@pytest.mark.parametrize('bad', ['missing_parent', 'duplicate_parent', 'missing_leaf', 'duplicate_leaf', 'swapped'])
def test_nine_column_role_headers_must_be_explicit_and_unambiguous(bad):
    result = documents.read(native_pdf(footer=False, bad=bad))
    assert result['estimates'] == []
    assert result['warnings']


@pytest.mark.parametrize('value,expected', [('0', 0), ('', None)])
def test_printed_zero_and_blank_component_price_stay_distinct(value, expected):
    result = documents.read(native_pdf(material=value))
    row, = result['estimates'][0]['positions']
    assert row['unit_price']['material'] == expected
    assert row['unit_price']['total'] is None
    assert row['amount'] == {'material': 0, 'work': 30, 'total': 30}


def test_two_independent_labelled_tables_are_not_silently_combined():
    result = documents.read(native_pdf(footer=False, second_table=True))
    assert result['estimates'] == [] and result['warnings']


def test_existing_ten_column_native_reader_keeps_original_values_with_disjoint_footer():
    raw = estimate_pdf(stamp=False)
    plain = documents.read(raw)
    doc = pm.open(stream=raw, filetype='pdf')
    for page in doc:
        _frame(page, 10, 500, 820, 570)
    framed = documents.read(doc.tobytes()); doc.close()
    assert plain['estimates'] == framed['estimates']
    assert plain['warnings'] == framed['warnings']
