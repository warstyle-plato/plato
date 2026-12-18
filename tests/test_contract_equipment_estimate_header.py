"""Synthetic nine-column estimate with a footer frame crossing the last row."""
import pymupdf as pm
import pytest

import developaid_contract_documents as reader
from tests.test_contract_native_nine_column_estimate import COLS, _font, _frame, _text


def equipment_pdf(bad=None):
    doc = pm.open()
    page = doc.new_page(width=800, height=800)
    page.insert_font(fontname='cyr', fontfile=_font())
    _text(page, 40, 60, 'Приложение № 1. Расчёт договорной стоимости')
    for y in (100, 150, 180):
        page.draw_line((COLS[0], y), (COLS[-1], y))
    page.draw_line((COLS[4], 125), (COLS[-1], 125))
    for i, x in enumerate(COLS):
        page.draw_line((x, 125 if i in (5, 7, 8) else 100), (x, 180))
    _frame(page, 160, 155, 765, 210)
    for x, label in zip(COLS, ['№ п/п', 'Наименование работ и затрат', 'Ед. изм.', 'Кол-во']):
        _text(page, x+2, 120, label)
    _text(page, COLS[4]+2, 110, 'Цена за ед. изм., руб., с НДС (20%)')
    _text(page, COLS[6]+2, 110, 'Стоимость всего, руб., с НДС (10%)' if bad == 'tax'
          else 'Стоимость всего, руб., с НДС (20%)')
    roles = ['Материалы/ оборудование', 'СМР, ПНР'] * 2 + ['Всего']
    if bad == 'swapped':
        roles[2], roles[3] = roles[3], roles[2]
    if bad == 'missing':
        roles[0] = 'Материалы/'
    for x, role in zip(COLS[4:], roles):
        for line, text in enumerate(role.split(' ') if role.startswith('Материалы') else [role]):
            _text(page, x+2, 135+line*10, text)
    for x, value in zip(COLS, ('1', 'Учебная установка с креплением на опоре', 'шт', '2', '0', '15', '0', '30', '30')):
        _text(page, x+2, 170, value)
    raw = doc.tobytes()
    doc.close()
    return raw


def test_stamp_does_not_split_work_description_or_shift_prices():
    estimate, = reader.read(equipment_pdf())['estimates']
    row, = estimate['positions']
    assert row['name'] == 'Учебная установка с креплением на опоре'
    assert row['unit'] == 'шт' and row['quantity'] == 2
    assert row['unit_price'] == dict(material=0, work=15, total=None)
    assert row['amount'] == dict(material=0, work=30, total=30)


@pytest.mark.parametrize('bad', ['tax', 'swapped', 'missing'])
def test_unconfirmed_equipment_headers_stay_unread(bad):
    assert not reader.read(equipment_pdf(bad))['estimates']
