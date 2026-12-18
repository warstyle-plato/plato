"""Synthetic repeated model names with a PDF line break after a hyphen."""
from developaid_contract_fact import match


def test_wrapped_model_needs_unique_number_and_exact_measure_and_model():
    act = dict(name='Клапан Model-A 234', unit='шт', number='1.2')
    repeated = dict(act, number='2.1')
    target = dict(act, name='Клапан Model- A 234')

    def check(*positions):
        return match(act, [dict(positions=[repeated, *positions])])

    assert check(target) == (0, 1, 'number')
    for change in (dict(name='Клапан Model- B 234'), dict(unit='кг'),
                   dict(name='Клапан Model- A 235'), dict(name='Клапан Model A 234')):
        assert isinstance(check(dict(target, **change)), str)
    assert isinstance(check(target, target), str)
    assert isinstance(check(target, dict(target, unit='кг')), str)


def test_three_part_article_code_does_not_merge_ranges_or_change_digits():
    def check(code, printed):
        act = dict(name='Прибор, '+code+', тип Б', unit='шт', number='3')
        return match(act, [dict(positions=[
            dict(act, number='2'), dict(act, name='Прибор, '+printed+', тип Б')])])

    assert check('34-56-781', '34- 56-781') == (0, 1, 'number')
    assert isinstance(check('34-56-781', '34- 56-782'), str)
    assert isinstance(check('34-56', '34- 56'), str)
    assert isinstance(check('34-56-781', '34 56-781'), str)
