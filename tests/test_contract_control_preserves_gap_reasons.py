"""Native diagnostic messages retain their scope and measured counts."""
import copy

import developaid_contract_control as control


def test_aggregated_historical_gaps_are_not_relabelled_as_one_material_position():
    reason = ('Историческая стоимость частей КС-6а не подтверждена: 40. '
              'Их исходные суммы и текущие физические связи показаны отдельно.')
    fact = {'component_gaps': [reason]}
    before = copy.deepcopy(fact)

    assert control._data_gaps(fact) == [reason]
    assert fact == before


def test_distinct_component_causes_survive_alongside_other_native_gaps():
    valuation = 'Историческая стоимость частей КС-6а не подтверждена: 7.'
    period = 'Дата и объём материала исходного периода не подтверждены.'
    fact = {'component_gaps': [valuation, period, valuation],
            'source_incomplete': True, 'act_evidence': {'unread_count': 2}}

    assert control._data_gaps(fact) == [
        valuation, period,
        'Выполнение рассчитано по загруженным КС-2; полнота комплекта актов не подтверждена.',
        'Актов КС-2 без прочитанных позиций: 2; их объёмы в расчёт не вошли.',
    ]


def test_no_statement_row_count_inferred_from_periods_or_act_entries():
    outside = {'review': {'count': 2}, 'missing': {'count': 1}}
    for source, count in [('ks2', 1), ('ks6a', None), ('ks6a', True), ('ks6a', 4)]:
        data = dict(source=source, outside=outside, outside_ks6_items=count)
        assert control._data_gaps(data) == ['Записей выполнения без привязки к ГПР: 3.']
