"""Synthetic chart marks and work prices only."""
import pytest
from developaid_contract_hvac_review import suggest
from developaid_contract_schedule_links import position_key


def sample():
    p = dict(number='8.2.1', name='Труба стальная DN 25', unit='пог. м', quantity=5,
             amount={'work': 15}, group=dict(number='8.2', name='Отопление квартир'),
             section='Раздел 8. Отопление и теплоснабжение. Корпус 7')
    item = dict(key=position_key(p), status='review', lines=[], suggested=[])
    estimate = dict(positions=[p], links={'positions': [item]})
    line = dict(code='5.3', parent='5', name='Прокладка трубопроводов стальных',
                start='2026-01-01', finish='2026-01-08', section=None, date_precision='chart_marks')
    active = dict(lines=[line])
    headers = [dict(line, section='5. Монтаж системы отопления в Корпусе 7:')]
    return estimate, active, headers, item


def test_suggest_only_matching_heating_work_not_a_plan_link():
    e, chart, headers, item = sample()
    suggest(e, chart, headers, {})
    assert item['suggested'] == ['5.3'] and '5.3' in item['reason']
    assert item['status'] == 'review' and not item['lines']
    assert chart['lines'][0]['section'] is None


@pytest.mark.parametrize('bad', [
    {'section': '5. Монтаж системы теплоснабжения в Корпусе 7:'},
    {'section': '5. Монтаж системы отопления в Корпусе 8:'},
    {'section': '9. Монтаж системы отопления в Корпусе 7:'},
    {'finish': '2026-01-09'}, {'name': 'Поставка труб'}, {'parent': '1'},
    {'code': '5.4'}, {'section': None}])
def test_changed_or_conflicting_heading_is_not_used(bad):
    e, chart, headers, item = sample()
    headers[0].update(bad)
    suggest(e, chart, headers, {})
    assert not item['suggested']


@pytest.mark.parametrize('bad', [
    {'quantity': 0}, {'amount': {'work': 0}}, {'unit': 'шт'},
    {'name': 'Труба стальная без монтажа'}, {'name': 'Крепление трубы'},
    {'group': {'name':'Отопление и теплоснабжение', 'number':'8.2'}},
    {'group': {'name':'Отопление К2', 'number':'8.2'}}])
def test_no_guess_for_unrelated_material_or_scope(bad):
    e, chart, headers, item = sample()
    e['positions'][0].update(bad)
    item['key'] = position_key(e['positions'][0])
    suggest(e, chart, headers, {})
    assert not item['suggested']


def test_do_not_override_choice_or_guess_between_lines():
    e, chart, headers, item = sample()
    suggest(e, chart, headers, {item['key']: None})
    assert not item['suggested']
    chart['lines'].append(dict(chart['lines'][0], code='5.4'))
    headers.append(dict(headers[0], code='5.4'))
    suggest(e, chart, headers, {})
    assert not item['suggested']


def test_fire_valve_is_not_a_control_valve():
    e, chart, headers, item = sample()
    p = e['positions'][0]
    p.update(section='Раздел 8. Монтаж системы вентиляции и противодымной защиты. Подземная часть',
             name='Клапан противопожарный EI60', unit='шт', group={'number':'8.2','name':'П-2'})
    item['key'] = position_key(p)
    headers[0]['section'] = '5. Монтаж систем вентиляции и противодымной защиты в подземной части:'
    for title in ['Установка клапанов регулирующих (ДК)', 'Установка клапанов противопожарных']:
        chart['lines'][0]['name'] = headers[0]['name'] = title
        suggest(e, chart, headers, {})
        assert bool(item['suggested']) == ('противопожарных' in title)


@pytest.mark.parametrize('suffix,allowed', [
    ('не в изоляции', False), ('без изоляции', False), ('DN 20', False), ('в изоляции', True),
    ('в изоляции и без изоляции', False)])
def test_insulated_pipe_requires_positive_evidence(suffix, allowed):
    e, chart, headers, item = sample()
    p = e['positions'][0]
    p.update(name='Труба из сшитого полиэтилена ' + suffix)
    item['key'] = position_key(p)
    chart['lines'][0]['name'] = headers[0]['name'] = 'Прокладка трубопроводов из сшитого полиэтилена в изоляции'
    suggest(e, chart, headers, {})
    assert bool(item['suggested']) == allowed


@pytest.mark.parametrize('description,allowed', [
    ('материал корпуса латунь', True),
    ('материал корпуса латунь, корпус 8', False),
    ('материал корпуса латунь, К1, К2', False),
    ('материал корпуса 2', False)])
def test_valve_body_material_does_not_override_building(description, allowed):
    e, chart, headers, item = sample()
    p = e['positions'][0]
    p.update(name='Кран шаровой, ' + description, unit='шт')
    item['key'] = position_key(p)
    chart['lines'][0]['name'] = headers[0]['name'] = 'Установка запорной и регулирующей арматуры'
    suggest(e, chart, headers, {})
    assert bool(item['suggested']) == allowed
    assert item['status'] == 'review' and not item['lines']


@pytest.mark.parametrize('unit,expected', [('комплекс', ['5.3']), ('шт', ['5.3']), ('м²', [])])
def test_wall_fire_damper_is_not_concrete_work(unit, expected):
    from developaid_contract_schedule_links import propose, kind
    e, chart, headers, _ = sample()
    p = e['positions'][0]
    p.update(section='Раздел 8. Монтаж системы вентиляции и противодымной защиты. Корпус 7',
             name='Клапан противопожарный нормально закрытый стеновой EI90',
             unit=unit, group={'number': '8.2', 'name': 'ДУ-7'})
    headers[0]['section'] = '5. Монтаж систем вентиляции и противодымной защиты в корпусе 7:'
    chart['lines'][0]['name'] = headers[0]['name'] = 'Установка клапанов противопожарных'
    assert kind('Устройство стен корпуса 7')[0] == 'vertical'
    e['links'] = propose(e, chart, agreement=True)
    item, = e['links']['positions']
    assert item['status'] == 'review' and item['kind'] is None
    suggest(e, chart, headers, {})
    assert item['suggested'] == expected
    assert item['unit'] == unit and item['quantity'] == p['quantity'] and not item['lines']
