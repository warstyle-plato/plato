import copy

import pytest

import developaid_contract_pile_review as review


def data():
    heading = 'Вдавливание свай Корпус 8'
    name = 'Вдавливание свай С110.25-10 ГОСТ 123'
    base = dict(unit='шт', name=name, status='review', buildings=['корпус 8'], reason='проверить')
    items = [dict(base, number='1.2', quantity=7), dict(base, number='1.3', quantity=3)]
    day = '2026-05-09'
    line = dict(unit='шт.', code='ряд 7', name=name, section=heading, quantity=9,
                start=day, finish=day, daily_plan={day: 9}, segments=[dict(start=day, finish=day)])
    return items, [dict(group=dict(name=heading)) for _ in items], dict(lines=[line])


def test_difference_is_explained_without_allocating_or_changing_dates():
    items, sources, chart = data()
    old = copy.deepcopy(items)
    review.annotate(items, sources, chart)
    for item, before in zip(items, old):
        assert 'поз. 1.2, 1.3' in item['reason']
        assert '10 шт., по ГПР (ряд 7) 9 шт.' in item['reason']
        assert dict(item, reason='проверить') == before


@pytest.mark.parametrize('case', ['other', 'same', 'duplicate', 'unbalanced', 'manual', 'delivery', 'ambiguous'])
def test_no_false_difference(case):
    items, sources, chart = data()
    line, = chart['lines']
    if case == 'other':
        line['section'] = 'Вдавливание свай Корпус 9'
    if case == 'same':
        items[0]['quantity'] = 6
    if case == 'duplicate':
        chart['lines'].append(dict(line, code='другая'))
    if case == 'unbalanced':
        line['quantity'] = 8
    if case == 'manual':
        items[0]['status'] = 'confirmed'
    if case == 'delivery':
        line['name'] = 'Поставка свай С110.25-10 ГОСТ 123'
    if case == 'ambiguous':
        items[0]['number'] = items[1]['number']
    review.annotate(items, sources, chart)
    assert all(i['reason'] == 'проверить' for i in items)


@pytest.mark.parametrize('printed', ['С150.35-12 ГОСТ 123', 'С110.25-10 ГОСТ 456',
                                     'С110.25-10…С150.25-10 ГОСТ 123',
                                     'С110.25-10, С150.25-10 ГОСТ 123'])
def test_different_marks_or_standard_do_not_imply_a_quantity_gap(printed):
    items, sources, chart = data()
    chart['lines'][0]['name'] = 'Вдавливание свай ' + printed
    review.annotate(items, sources, chart)
    assert all(item['reason'] == 'проверить' for item in items)


def test_printed_range_requires_matching_cross_section_and_endpoints():
    def row(mark):
        return {'name': 'Вдавливание свай ' + mark + ' ГОСТ 123'}

    chart = row('С110.25-10…С130.25-10')
    pair = [row('С110.25-10'), row('С130.25-10')]
    assert review._same_marks(pair + [row('С120.25-10')], chart)
    for other in ('С120.35-10', 'С120.25-11', 'С140.25-10'):
        assert not review._same_marks(pair + [row(other)], chart)
