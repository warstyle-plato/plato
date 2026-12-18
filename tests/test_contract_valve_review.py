"""Synthetic neighbouring choices are context only."""
import pytest
import developaid_contract_link_choices as choices
import developaid_contract_schedule_links as links


def review(*, other='5', number='7.3', section=None, label='Автоматический воздухоотводчик', own=False):
    stage = dict(code='5', name='Установка запорной и регулирующей арматуры',
                 start='2026-03-03', finish='2026-03-05')
    schedule = dict(lines=[stage, dict(stage, code='6', name='Испытания')])
    row = dict(name='Кран шаровой', section='Отопление. Подземная часть', unit='шт')
    result = links.propose(dict(positions=[dict(row, number='7.1'), dict(row, number='7.2', name=label),
                           dict(row, number=number, section=section or row['section'])]), schedule)
    selected = {}
    for item, code in zip(result['positions'], ['5', '6' if own else None, other]):
        if code:
            selected[item['key']] = choices.decide(item, schedule, [code], None, '2026-03-01')
    return choices.apply(result, selected, schedule)['positions'][1]


def test_neighbours_explain_but_do_not_assign_stage():
    result = review()
    assert result['status'] == 'review' and result['lines'] == result['suggested'] == []
    assert '7.1 и 7.3' in result['reason'] and 'этапу 5' in result['reason']
    assert review(own=True)['lines'][0]['code'] == '6'


@pytest.mark.parametrize('change', [dict(other=None), dict(other='6'), dict(number='7.4'),
    dict(section='Надземная часть'), dict(label='Крепления трубопроводов')])
def test_no_guess_when_evidence_differs(change):
    assert 'Соседние позиции' not in review(**change)['reason']


def test_unlinked_quantity_require_same_confirmed_quantity_and_edition():
    from developaid_contract_rds import _unlinked_quantity
    cut = '2026-03-15'
    audit = dict(state='confirmed_quantity', cut=cut, conversion='1:1', rds_quantity=14, rds_unit='шт',
                 accepted_work_quantity=3, accounted_work_quantity=3, rds_position=[0, 1], rds_number='7.2',
                 estimate_sha256='a'*64, gpr_binding=review())
    row = dict(contract_quantity=14, fact_quantity=3, estimate=0, index=1, number='7.2', unit='шт',
               source_sha256='a'*64, physical_audit=audit)
    assert _unlinked_quantity(row, cut) == 11
    for unit in ('м', 'пог. м', 'м2', 'м²', 'м3', 'м³', 'т', 'смен'):
        for total, credited, expected in ((110, 103.8, 6.2), (400, 221.2, 178.8), (3, 2.999, .001),
                                         (3, 2.9999, None), (3, 3, None), (3, 4, None)):
            evidence = dict(audit, rds_unit=unit, rds_quantity=total, accepted_work_quantity=credited,
                            accounted_work_quantity=credited)
            linear = dict(row, unit=unit, contract_quantity=total, fact_quantity=credited, physical_audit=evidence)
            assert _unlinked_quantity(linear, cut) == expected
            assert _unlinked_quantity(dict(linear, unit='кг'), cut) is None
            if unit == 'м2':
                assert _unlinked_quantity(dict(linear, unit='м3'), cut) is None
    for unit in ('комплекс', 'комплект', 'руб.'):
        assert _unlinked_quantity(dict(row, unit=unit, physical_audit=dict(audit, rds_unit=unit)), cut) is None
    for change in (dict(finish=cut), dict(index=2), dict(unit='м'), dict(fact_quantity=None),
                   dict(fact_quantity=0), dict(source_sha256='b'*64)):
        assert _unlinked_quantity(dict(row, **change), cut) is None
    for change in (dict(cut='2026-03-14'), dict(accepted_work_quantity=4), dict(conversion='converted'),
                   dict(gpr_binding=review(own=True)), dict(state='unknown'), dict(rds_quantity=15)):
        assert _unlinked_quantity(dict(row, physical_audit=dict(audit, **change)), cut) is None


def test_unlinked_quantity_reachable_above_schedule_and_cleared_on_change():
    from tests.test_monitor_cumulative_controls import browser_page
    from developaid_contract_rds import LAYOUT
    row = dict(number='7.2', unlinked_quantity=11, unit='шт', name='Клапан <пример>', comments=dict(start='Срок неизвестен'))
    data = dict(layout=LAYOUT, available=True, cut='2026-03-15', source='ks6a', rows=[row])
    with browser_page(390) as (page, _, errors):
        page.evaluate("()=>{document.body.innerHTML=contractComparisonShell()}")
        render = "d=>renderContractComparison({cut:'2026-03-15',lines:[{planned:2,code:'5',name:'Монтаж'}]}, {}, {}, d)"
        page.evaluate(render, data)
        box = page.locator('.contract-balance-review')
        assert '7.2' in box.text_content() and '11 шт.' in box.text_content()
        assert '<пример>' in box.text_content() and not box.locator('пример').count()
        for change in (dict(cut='2026-03-14'), dict(schedule_withdrawn=True), dict(source='ks2')):
            page.evaluate(render, dict(data, **change))
            assert not box.count()
        assert not errors


def test_balance_label_preserves_source_units_and_inflects_shifts():
    from developaid_contract_rds import _balance_unit
    assert [_balance_unit(q, 'смен') for q in (1, 2, 11, 13, 21, 22, 25, 1.5)] == [
        'смена', 'смены', 'смен', 'смен', 'смена', 'смены', 'смен', 'смены']
    assert _balance_unit(2, 'шт') == 'шт.'
    assert _balance_unit(3, 'м³') == 'м³'
