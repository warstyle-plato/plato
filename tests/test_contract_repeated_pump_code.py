import pytest

from developaid_contract_fact import match


def sample():
    name = ('Модульная насосная установка (пожаротушение) CO 2 MVL 1234/SKFFS-J7-MB-X10-R-CS '
            'Q=40 м3/ч, H=20 м. (1 раб, 1 рез), CO 2 MVL 1234/SK-FFS-J7-MB-X10-R-CS, Вило')
    common = dict(number='1.2', unit='компл', unit_price=dict(total=100))
    act = dict(common, name=name, act_section='Раздел 1. Насосы', quantity=0, act_amount=0,
               source=dict(sheet='Акт', current_act_group='E10', file_sha256='a'*64))
    row = dict(common, name=name.split('CS, Вило')[0], section=act['act_section'], quantity=1)
    return act, row


def test_identical_complete_model_and_output_with_clipped_repeated_code():
    act, row = sample()
    assert match(act, [dict(positions=[row])]) == (0, 0, 'number')
    for other in [row, dict(row, unit_price=dict(total=200)), dict(row, section=row['section']+' - - -')]:
        assert isinstance(match(act, [dict(positions=[row, other])]), str)


@pytest.mark.parametrize('change', [dict(quantity=None), dict(quantity=1), dict(quantity=False),
                                    dict(act_amount=None), dict(act_amount=1), dict(unit_price=dict(total=99)),
                                    dict(act_section='Другая секция'), dict(unit='шт')])
def test_unconfirmed_or_different_evidence_is_not_a_zero(change):
    act, row = sample()
    assert isinstance(match(dict(act, **change), [dict(positions=[row])]), str)


def test_incompatible_tail_and_different_specifications_stay_unmatched():
    act, row = sample()
    for before, after in [('X10-R-CS,', 'X10-R-XS,'), ('Вило', 'Иное'), ('Q=40', 'Q=50'),
                          ('H=20', 'H=30'), ('J7-', 'J8-'), ('1234/SK-', '1235/SK-')]:
        assert isinstance(match(dict(act, name=act['name'].replace(before, after)), [dict(positions=[row])]), str)


@pytest.mark.parametrize('extra', [
    dict(quantity_material=1), dict(quantity_material=-1), dict(quantity_material=False),
    dict(basis='material'), dict(amount_components={'work': 1, 'material': -1}),
    dict(amount_components={'total': 70}),
    dict(amount_components={'material': 70}, unit_price=dict(material=70, work=30, total=100)),
])
def test_material_or_work_movement_precludes_the_zero_exception(extra):
    act, row = sample()
    row['unit_price'] = dict(material=70, work=30, total=100)
    assert isinstance(match(dict(act, **extra), [dict(positions=[row])]), str)
