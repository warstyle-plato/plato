"""Synthetic KS-6a periods with reused estimate codes."""
import pytest

import developaid_contract_fact as fact


def source(unit='м', name='Кабель А', scope='construction_lifetime'):
    item = dict(position='2.1', name=name, unit=unit, period_scope=scope,
                plan_quantity=10, planned_amount=100, completed_quantity=3,
                source=dict(file_sha256='a'*64, sheet='Ведомость', row=8),
                periods=[dict(label='№1', date_end='2026-02-01', quantity=3, amount=30)])
    return fact.acts(dict(physical_items=[item]))['acts'][0]


def leaf(name, unit):
    return dict(number='2.1', name=name, unit=unit, quantity=10, amount=dict(total=100))


@pytest.mark.parametrize('printed,actual', [('м.', 'м'), ('т.', 'т'), ('комп.', 'компл.')])
def test_other_section_cannot_receive_quantity_by_unit_alone(printed, actual):
    act = source(actual)
    sibling = leaf('Кабель Б', actual)
    target = leaf('Кабель А', printed)
    estimate = dict(scope='full', positions=[sibling, target])
    assert fact.match(act, [estimate]) == (0, 1, 'number')
    for change in (dict(quantity=9), dict(amount=dict(total=101)), dict(unit='кг')):
        assert isinstance(fact.match(act, [dict(estimate, positions=[sibling, dict(target, **change)])]), str)
    estimate['positions'].append(target)
    assert isinstance(fact.match(act, [estimate]), str)


def test_unpriced_source_does_not_add_to_priced_sibling():
    act = source('шт')
    estimate = dict(scope='full', positions=[leaf('Кабель Б', 'шт')],
                    structure=[dict(number='2.1', name='Кабель А', source_only_unknown=True)])
    assert 'отдельной цены' in fact.match(act, [estimate])


def test_model_wrapping_requires_exact_digits_and_plan():
    act = source('шт', 'Прибор АБ-123')
    estimate = dict(scope='full', positions=[leaf('Прибор АБ-124', 'шт'), leaf('Прибор АБ- 123', 'шт')])
    assert fact.match(act, [estimate]) == (0, 1, 'number')
    assert isinstance(fact.match(dict(act, name='Прибор АБ-125'), [estimate]), str)
    assert 'lifetime_plan' not in source(scope='annual')


@pytest.mark.parametrize('top_level', [True, False])
def test_same_statement_identity_in_audit_fact_and_export(top_level):
    import developaid_contract_physical_audit as audit
    import developaid_contract_rds as rds
    item = dict(position='2.1', name='Кабель А', unit='м', period_scope='construction_lifetime',
                plan_quantity=10, planned_amount=100, completed_quantity=3,
                source=dict(file_sha256='a'*64, sheet='Ведомость', row=8),
                periods=[dict(label='№1', date_end='2026-02-01', quantity=3, amount=30)])
    estimates = [dict(scope='full', positions=[leaf('Кабель Б', 'м'), leaf('Кабель А', 'м.')])]
    if top_level:
        item['file_sha256'] = item['source'].pop('file_sha256')
    for name in ('Кабель А', 'Кабель Д', '', '  '):
        view = dict(fact.acts(dict(physical_items=[dict(item, name=name)])), source='ks6a')
        at = fact.match(view['acts'][0], estimates)
        assert next(audit._matched_sources(dict(estimates=estimates), view))[2] == at
        assert fact.match(view['source_period_catalog'][0], estimates) == at
        by_source = rds._ks6_reporting_sources(view, estimates)
        if name == 'Кабель А':
            assert at == (0, 1, 'number') and list(by_source) == [(0, 1)]
        else:
            assert isinstance(at, str) and not by_source


@pytest.mark.parametrize('basis', ['work', 'material'])
@pytest.mark.parametrize('quantity', [0, 1])
def test_unpriced_child_is_not_a_fraction_of_another_product(basis, quantity):
    act = dict(source('шт', 'Ёмкость А'), number='2.1.7', quantity=quantity, basis=basis)
    estimate = dict(scope='full', positions=[leaf('Ёмкость Б', 'шт')],
                    structure=[dict(number='2.1.7', name='Ёмкость А', source_only_unknown=True)])
    assert 'отдельной цены' in fact.match(act, [estimate])
    # The existing subposition fallback still applies without an explicit unpriced row.
    assert fact.match(act, [dict(estimate, structure=[])]) == (0, 0, 'nested')


def test_shifted_statement_number_is_only_a_hint_for_an_unmatched_unique_model():
    from developaid_contract_rds import _number_shift_notes
    day = '2026-04-01'
    item = dict(position='2.1', name='Клапан АБ-ВГ', unit='шт', period_scope='construction_lifetime',
                plan_quantity=10, planned_amount=100, quantity_cut=day, future_periods_excluded=False,
                source=dict(file_sha256='a'*64, sheet='Акт', row=9))
    pos = dict(leaf('Клапан АБ- ВГ', 'шт'), number='2.2')
    estimate = dict(scope='full', positions=[leaf('Провод', 'м'), leaf('Лоток', 'шт'), pos])
    view = dict(source='ks6a', cut=day, physical_source_rows=[item])
    def notes(data=view, doc=estimate, linked=None):
        return _number_shift_notes(data, [doc], day, linked or {})
    before = fact.match(fact.statement_identity(item), [estimate])
    assert isinstance(before, str)
    assert 'строка 9' in notes()[0, 2]
    assert fact.match(fact.statement_identity(item), [estimate]) == before
    assert not notes(linked={(0, 2): [item]})
    assert not notes(dict(view, preliminary=True))
    assert not notes(dict(view, physical_source_rows=[item, item]))
    assert not notes(doc=dict(estimate, positions=estimate['positions']+[pos]))
    for edit in [dict(unit='м'), dict(plan_quantity=5), dict(planned_amount=101),
                 dict(position='3.1'), dict(name='Клапан АБ-ВД'), dict(period_scope='annual')]:
        assert not notes(dict(view, physical_source_rows=[dict(item, **edit)]))
