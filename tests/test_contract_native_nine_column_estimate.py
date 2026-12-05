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


def test_nine_column_tax_note_is_preserved_as_a_quote_without_typed_tax_or_total():
    doc = pm.open(stream=native_pdf(footer=False), filetype='pdf')
    page = doc[0]
    page.draw_line((COLS[0], 184), (COLS[-1], 184))
    for column in (0, 1, 6, 7, 8, 9):
        page.draw_line((COLS[column], 164), (COLS[column], 184))
    _text(page, COLS[1]+3, 178, 'В том числе НДС 20%')
    for column, value in ((6, '25'), (7, '15'), (8, '40')):
        _text(page, COLS[column]+3, 178, value)
    raw = doc.tobytes(); doc.close()
    estimate, = documents.read(raw)['estimates']
    assert len(estimate['positions']) == 1 and estimate['totals'] == []
    note, = estimate['source_notes']
    assert note['page'] == 1 and note['state'] == 'untyped_source_note'
    assert all(value in note['quote'] for value in ('НДС', '25', '15', '40'))
    assert 'amount' not in note and 'tax' not in note


def _table(page, *, top=100, colour=(0, 0, 0), bad=None, material='0', work='15', row_number='1.1',
           quantity='2', amount='30'):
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
    for x, value in zip(COLS, (row_number, 'Учебный монтаж', 'м2', quantity, material, work, '0', amount, amount)):
        _text(page, x+3, top+56, value)


def native_pdf(*, footer=True, colour=(0, 0, 0), bad=None, material='0', work='15', second_table=False,
               quantity='2', amount='30'):
    doc = pm.open()
    page = doc.new_page(width=800, height=800)
    page.insert_font(fontname='cyr', fontfile=_font())
    _text(page, 40, 40, 'Договор подряда № 17-Т от 01.02.2026')
    _text(page, 40, 60, 'Приложение № 1. Расчёт договорной стоимости')
    _table(page, colour=colour, bad=bad, material=material, work=work, quantity=quantity, amount=amount)
    if footer:
        _frame(page, 20, 650, 760, 740)
        _text(page, 30, 690, 'Отдельная рамка. Посторонние данные 99 999')
    if second_table:
        _table(page, top=300, row_number='8.1')
    raw = doc.tobytes(); doc.close()
    return raw


def merged_pdf(*, boundary='absent', work='15', no_numeric_border=False, no_metadata_border=False,
               no_name_unit_border=False, quantity='2', unknown_costs=False):
    doc = pm.open(); page = doc.new_page(width=800, height=800)
    page.insert_font(fontname='cyr', fontfile=_font())
    _text(page, 40, 60, 'Приложение № 1. Расчёт договорной стоимости')
    top = 100
    for y in (100, 140, 160, 184, 204):
        page.draw_line((COLS[0], y), (COLS[-1], y))
    page.draw_line((COLS[4], 120), (COLS[-1], 120))
    for i, x in enumerate(COLS):
        if i in (0, 9):
            page.draw_line((x, 100), (x, 204))
        else:
            page.draw_line((x, 120 if i in (5, 7, 8) else 100), (x, 140))
            if not (no_numeric_border and i == 4 or no_metadata_border and i == 1 or
                    no_name_unit_border and i == 2):
                page.draw_line((x, 160), (x, 184))
            if i == 1:
                page.draw_line((x, 140), (x, 160))
            if i in (6, 7, 8):
                page.draw_line((x, 184), (x, 204))
            if boundary == 'separate':
                page.draw_line((x, 140), (x, 160))
            elif boundary == 'partial' and i == 4:
                page.draw_line((x, 140), (x, 150))
    for x, label in zip(COLS[:4], ('№ п/п', 'Наименование работ', 'Ед. изм.', 'Кол-во')):
        _text(page, x+3, 120, label)
    _text(page, COLS[4]+5, 114, 'Цена за ед.')
    _text(page, COLS[6]+5, 114, 'Стоимость')
    for x, label in zip(COLS[4:], ('Материал', 'Работа', 'Материал', 'Работа', 'ВСЕГО')):
        _text(page, x+3, 134, label)
    _text(page, COLS[0]+3, 154, '1')
    _text(page, 430, 154, 'Учебная группа 325')
    amount = '0' if work in ('0', '') else '30'
    values = ('1.1', 'Учебный монтаж', 'м2', quantity, '0', work, '0', amount, amount)
    if unknown_costs:
        values = values[:4]+('—',)*5
    for x, value in zip(COLS, values):
        _text(page, x+3, 178, value)
    _text(page, 430, 198, 'ИТОГО')
    for x, value in zip(COLS[6:], ('0', amount, amount)):
        _text(page, x+3, 198, value)
    _frame(page, 20, 650, 760, 740)
    raw = doc.tobytes(); doc.close(); return raw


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


def test_merged_source_name_caption_and_separate_total_amounts_keep_their_own_cells():
    result = documents.read(merged_pdf())
    estimate, = result['estimates']; row, = estimate['positions']
    assert row['group'] == {'number': '1', 'name': 'Учебная группа 325'}
    assert row['quantity'] == 2 and row['amount']['total'] == 30
    assert row['unit_price']['total'] is None
    total, = estimate['totals']
    assert total['label'] == 'ИТОГО' and total['material'] == 0
    assert total['work'] == total['amount'] == 30
    assert estimate['structure'][0]['name'] == 'Учебная группа 325'
    assert estimate['structure'][0]['quantity'] is None


@pytest.mark.parametrize('boundary', ['partial', 'separate'])
def test_caption_never_crosses_an_ambiguous_or_separate_physical_border(boundary):
    result = documents.read(merged_pdf(boundary=boundary))
    estimate, = result['estimates']; row, = estimate['positions']
    assert row['group'] is None
    assert estimate['warnings']
    assert row['quantity'] == 2 and row['amount']['total'] == 30


@pytest.mark.parametrize('work,expected', [('0', 0), ('', None)])
def test_merged_captions_do_not_turn_blank_or_printed_component_zero_into_each_other(work, expected):
    estimate, = documents.read(merged_pdf(work=work))['estimates']
    row, = estimate['positions']
    assert row['group']['name'] == 'Учебная группа 325'
    assert row['unit_price']['work'] == expected
    assert row['unit_price']['total'] is None
    assert row['amount'] == {'material': 0, 'work': 0, 'total': 0}


def test_missing_numeric_divider_does_not_concatenate_quantity_and_price():
    estimate, = documents.read(merged_pdf(no_numeric_border=True))['estimates']
    row, = estimate['positions']
    assert row['quantity'] == 2 and row['unit_price']['material'] == 0
    assert row['unit_price']['work'] == 15 and row['amount']['total'] == 30


def test_merged_number_and_name_in_a_priced_row_preserve_legacy_metadata_fields():
    estimate, = documents.read(merged_pdf(no_metadata_border=True))['estimates']
    row, = estimate['positions']
    assert row['number'] == '1.1' and row['name'] == 'Учебный монтаж'
    assert row['group'] == {'number': '1', 'name': 'Учебная группа 325'}
    assert row['unit'] == 'м2' and row['quantity'] == 2
    assert row['amount'] == {'material': 0, 'work': 30, 'total': 30}


@pytest.mark.parametrize('quantity,work,expected_amount', [('2', '15', 30), ('0', '0', 0), ('2', '', 0)])
def test_missing_name_unit_divider_preserves_typed_work_fields_including_zero(quantity, work, expected_amount):
    estimate, = documents.read(merged_pdf(no_name_unit_border=True, quantity=quantity, work=work))['estimates']
    row, = estimate['positions']
    assert row['number'] == '1.1' and row['name'] == 'Учебный монтаж'
    assert row['unit'] == 'м2' and row['quantity'] == float(quantity)
    assert row['unit_price']['work'] == (None if work == '' else float(work))
    assert row['unit_price']['total'] is None
    assert row['amount'] == {'material': 0, 'work': expected_amount, 'total': expected_amount}


def test_missing_name_unit_divider_preserves_known_scope_with_unread_costs():
    estimate, = documents.read(merged_pdf(no_name_unit_border=True, unknown_costs=True))['estimates']
    assert estimate['positions'] == []
    source, = [r for r in estimate['structure'] if r.get('source_only_unknown')]
    assert source['number'] == '1.1' and source['name'] == 'Учебный монтаж'
    assert source['unit'] == 'м2' and source['quantity'] == 2
    assert source['source_cost_cells'] == ['—', '—', '', '—', '—', '—']
    assert 'declared_parent_evidence' not in source


def test_printed_amounts_are_not_recomputed_from_rounded_quantity_and_component_price():
    estimate, = documents.read(native_pdf(quantity='3,33', work='20', amount='66,59'))['estimates']
    row, = estimate['positions']
    assert row['quantity'] == 3.33 and row['unit_price']['work'] == 20
    assert row['amount']['work'] == row['amount']['total'] == 66.59
    assert row['unit_price']['total'] is None


def test_existing_ten_column_native_reader_keeps_original_values_with_disjoint_footer():
    raw = estimate_pdf(stamp=False)
    plain = documents.read(raw)
    doc = pm.open(stream=raw, filetype='pdf')
    for page in doc:
        _frame(page, 10, 500, 820, 570)
    framed = documents.read(doc.tobytes()); doc.close()
    assert plain['estimates'] == framed['estimates']
    assert plain['warnings'] == framed['warnings']
