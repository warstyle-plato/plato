"""Suggestion-only matching for unnumbered daily operations."""
import pytest

import developaid_contract_schedule_links as links


NAME = 'Погружение пробных свай С120.25-8 + С20.25-ВСв с существующей отметки грунта'
PRINTED = NAME.replace(' с существующей', ', с существующей') + ', в т.ч лидерное бурение скважин Ø200мм'


def proposal(*, name=NAME, unit='шт', repeat=False, **changes):
    position = dict(number='2.3', name=name, unit=unit, quantity=3, section='Корпус 2')
    operation = dict(name=PRINTED, code='ряд 3', unit='шт', quantity=3, section='Корпус 2',
                     start='2026-03-10', finish='2026-03-10', daily_plan={'2026-03-10': 3})
    operation.update(changes)
    lines = [operation] + ([dict(operation, code='ряд 4')] if repeat else [])
    result = links.propose({'positions': [position]}, {'lines': lines})['positions'][0]
    assert result['status'] == 'review' and result['lines'] == []
    return result['suggested']


def test_trial_pile_includes_preparation_but_keeps_both_marks():
    assert proposal() == ['ряд 3']


@pytest.mark.parametrize('change', [
    {'name': NAME.replace('С20', 'С30')},
    {'name': NAME.replace(' + С20.25-ВСв', '')},
    {'name': NAME.replace('пробных', 'удлиненных пробных')},
    {'section': 'Корпус 1'}, {'section': None}, {'quantity': 4},
    {'unit': 'м'}, {'repeat': True},
])
def test_other_location_mark_or_volume_never_inherits_a_date(change):
    assert proposal(**change) == []


def test_complex_abbreviation_is_limited_to_mobilization():
    item = {'number': '1', 'name': 'Мобилизация комплекса оборудования', 'unit': 'комплекс', 'quantity': 1}
    line = dict(item, code='ряд 1', unit='компл.', daily_plan={'2026-03-10': 1},
                start='2026-03-10', finish='2026-03-10')
    for title, expected in [(item['name'], ['ряд 1']), ('Монтаж оборудования', [])]:
        result = links.propose({'positions': [dict(item, name=title)]}, {'lines': [dict(line, name=title)]})
        assert result['positions'][0]['suggested'] == expected


def test_composite_pile_pressing_is_a_review_only_with_same_joint_and_daily_sum():
    mark = 'Вдавливание свай С120.25-Св.5 ГОСТ 19804-2021'
    tail = 'доставку, выгрузку и подачу свай в зону работы СВУ'
    name = (mark + ', включая э/э, ' + tail +
            ' ( без документов (протоколов) о контроле качества сварных соединений)')
    printed = (mark + ' в т.ч лидерное бурение скважин Ø200мм, без уборки и вывоза выбуренного грунта, '
               'включая э/э, додавливание голов свай ниже существующей отметки грунта, ' + tail)
    def suggest(title=printed, **changes):
        item = dict(name=name, number='2.1', unit='шт', quantity=3,
                    group={'name': 'Вдавливание свай. Корпус 2'})
        line = dict(code='ряд 3', name=title, unit='шт.', quantity=3, section='Корпус 2',
                    start='2026-03-10', finish='2026-03-10', daily_plan={'2026-03-10': 3})
        line.update(changes)
        row, = links.propose({'positions': [item]}, {'lines': [line]}, agreement=True)['positions']
        assert row['status'] == 'review' and not row['lines']
        return row['suggested']
    assert suggest() == ['ряд 3']
    assert not suggest(printed.replace('Св.5', 'Св.6'))
    assert not suggest(printed.replace('Св.5', 'Св.5 + С40.25-Св.5'))
    assert not suggest(printed.replace('Вдавливание', 'Поставка'))
    assert not suggest(quantity=4)
    assert not suggest(daily_plan={'2026-03-10': 2})
    assert not suggest(section='Корпус 3')
