"""Register work plan/fact uses one comparable canonical component, not money closure."""
import copy
import json

import pytest

import developaid_contract_register_display as display

CUT = '2026-11-28'


def source_row():
    return {'id': 'b'*64, 'amount': 10000, 'completed': 2160, 'completion_ratio': .216,
            'monetary_comparable': True, 'amount_basis': 'with_vat', 'completed_basis': 'with_vat',
            'schedule_control': {
                'state': None, 'note': 'Общая готовность не рассчитана: материалы не подтверждены.',
                'gpr_binding': {'source': {'sha256': 'a'*64}},
                'schedule_source': {'sha256': 'a'*64},
                'coverage': {'source_known': True, 'schedule_sha256': 'a'*64,
                             'calculated': 35, 'source_works': 46, 'unknown': 11, 'partial': True},
                'components': {'work': {'amount': 1000, 'planned': 600, 'counted': 400,
                                        'plan_share': .6, 'readiness': .4},
                               'material': {'amount': 9000, 'readiness': None}}}}


def test_work_plan_fact_is_same_scope_and_does_not_rebind_monetary_closure():
    row = source_row(); before = copy.deepcopy(row)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'known' and value['basis'] == 'cost_weighted_work'
    assert value['plan_ratio'] == .6 and value['fact_ratio'] == .4
    assert value['deviation_pp'] == pytest.approx(-20)
    assert value['partial'] is True and value['calculated'] == 35 and value['source_works'] == 46
    assert row == before and row['completion_ratio'] == .216
    display.attach({'rows': [row]}, CUT)
    assert row['register_display']['completion']['ratio'] == .216
    assert row['register_display']['gpr_plan_fact'] == value
    assert len(json.dumps(value, ensure_ascii=False).encode()) < 650
    assert {key:value for key,value in row.items() if key!='register_display'} == before


@pytest.mark.parametrize('path,replacement', [
    ('schedule_control', None),
    ('schedule_control.gpr_binding.source', None),
    ('schedule_control.gpr_binding.source.sha256', 'c'*64),
    ('schedule_control.gpr_binding.source.sha256', 'bad'),
    ('schedule_control.schedule_source.sha256', 'c'*64),
    ('schedule_control.gpr_reference', {'anchor_missing': True}),
    ('schedule_control.coverage.source_known', False),
    ('schedule_control.coverage.calculated', 0),
    ('schedule_control.coverage.calculated', True),
    ('schedule_control.coverage.source_works', 34),
    ('schedule_control.coverage.unknown', -1),
    ('schedule_control.coverage.partial', None),
    ('schedule_control.coverage.partial', False),
    ('schedule_control.components.work.amount', None),
    ('schedule_control.components.work.amount', 0),
    ('schedule_control.components.work.amount', True),
    ('schedule_control.components.work.planned', None),
    ('schedule_control.components.work.counted', None),
    ('schedule_control.components.work.counted', -1),
    ('schedule_control.components.work.plan_share', .61),
    ('schedule_control.components.work.readiness', .41),
    ('schedule_control.components.work.readiness', float('nan')),
    ('source_correction', {'warning': 'Выбор источников устарел'}),
    ('logical_ownership', {'resolution_kind': 'unknown'}),
])
def test_unsupported_or_stale_scope_stays_unknown_with_reason(path, replacement):
    row = source_row(); target = row; keys = path.split('.')
    for key in keys[:-1]:
        target = target.setdefault(key, {})
    target[keys[-1]] = replacement
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'unknown' and value['why']
    assert not {'plan_ratio', 'fact_ratio', 'deviation_pp'} & value.keys()
    assert row['completion_ratio'] == .216 and row['completed'] == 2160


def test_unknown_facts_are_not_zero_but_an_explicit_zero_gives_negative_deviation():
    row = source_row(); work = row['schedule_control']['components']['work']
    work.update(counted=None, readiness=None)
    assert display.gpr_plan_fact(row, CUT)['state'] == 'unknown'
    work.update(counted=0, readiness=0)
    value = display.gpr_plan_fact(row, CUT)
    assert value['fact_ratio'] == 0 and value['deviation_pp'] == -60
    assert row['completed'] == 2160


def test_native_partial_with_all_source_rows_and_unknown_fact_positions_is_preserved():
    row = source_row(); row['schedule_control']['coverage'].update(source_works=35, unknown=35)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'known' and value['partial'] is True
    row['schedule_control']['components']['work'].update(counted=1000, readiness=1)
    value = display.gpr_plan_fact(row, CUT)
    assert value['fact_ratio'] == 1 and value['partial'] is True


def test_complete_work_scope_is_separate_from_materials_and_invalid_cut_is_unknown():
    row = source_row(); row['schedule_control']['coverage'].update(calculated=46, unknown=0, partial=False)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'known' and value['partial'] is False
    assert display.gpr_plan_fact(row, 'not-a-date')['state'] == 'unknown'


def test_out_of_range_ratios_are_not_capped_into_a_plausible_value():
    row = source_row(); row['schedule_control']['components']['work'].update(counted=1100, readiness=1.1)
    assert display.gpr_plan_fact(row, CUT)['state'] == 'unknown'


def test_verbose_missing_control_reason_does_not_expand_the_light_register_metadata():
    row = source_row(); row['schedule_control'].update(components={}, note='Причина '*5000)
    before = copy.deepcopy(row)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'unknown' and 'карточке договора' in value['why']
    assert len(json.dumps(value, ensure_ascii=False).encode()) < 650 and row == before


@pytest.mark.parametrize('role,reason', [('price', 'источника цены'), ('execution', 'Источник выполнения')])
def test_source_warning_names_the_unconfirmed_role_in_the_cost_weighted_scope(role, reason):
    row = source_row(); row['source_correction'] = {'warning': 'Изменились источники', 'role_freshness': {role: False}}
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'unknown' and reason in value['why']
    assert 'fact_ratio' not in value and row['completed'] == 2160


def price_only_warning_row():
    row = source_row()
    row['source_correction'] = {'decision_id': 'd'*64, 'warning': 'Требует сверки полная цена договора',
        'role_freshness': {'execution': True, 'price': False}, 'source_policy': 'follow_selected_native_v1',
        'roles': {'execution_raw_id': 'e'*64, 'documents_raw_id': 'f'*64},
        'provenance': {'execution': {'raw_id': 'e'*64, 'token': '9'*64}}}
    row['logical_ownership'] = {'resolution_kind': 'source_correction', 'decision_id': 'd'*64,
                                'financial_acceptance_required': False}
    return row


def test_price_only_warning_does_not_block_independent_current_rds_work_weights():
    row = price_only_warning_row(); before = copy.deepcopy(row)
    completion = display.completion(row, CUT)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'known' and value['plan_ratio'] == .6 and value['fact_ratio'] == .4
    assert 'Полная цена договора требует сверки' in value['price_caveat']
    assert 'РДС' in value['price_caveat'] and value['partial'] is True
    assert len(json.dumps(value, ensure_ascii=False).encode()) < 650
    assert row == before and display.completion(row, CUT) == completion


@pytest.mark.parametrize('path,replacement', [
    ('source_correction.role_freshness.execution', False),
    ('source_correction.role_freshness.execution', None),
    ('source_correction.role_freshness.price', None),
    ('source_correction.source_policy', 'unverified'),
    ('source_correction.provenance.execution.token', None),
    ('source_correction.provenance.execution.raw_id', '8'*64),
    ('source_correction.roles.documents_raw_id', 'bad'),
    ('logical_ownership.decision_id', '8'*64),
    ('logical_ownership.financial_acceptance_required', True),
    ('schedule_control.gpr_binding.source', None),
])
def test_price_only_reference_needs_typed_current_execution_and_document_ownership(path, replacement):
    row = price_only_warning_row(); target = row; keys = path.split('.')
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = replacement
    assert display.gpr_plan_fact(row, CUT)['state'] == 'unknown'


def test_native_page_formats_the_server_projection_without_mixing_money_basis():
    import developaid_monitor_page as page
    from tests import page_blocks
    row = source_row()
    row['schedule_control']['components']['work'].update(counted=403.4, readiness=.4034)
    row['contract_date'] = '2026-01-01'
    display.attach({'rows': [row]}, '2026-11-07')
    script = 'console.log(JSON.stringify([contractMoneyBrief(row,row.completion_ratio),contractRegisterGprPlanFactHtml(row),contractRegisterGprPlanFactHtml({})]))'
    setup = ('const row='+json.dumps(row)+';const NativeDate=Date;globalThis.Date=class extends NativeDate{'
             'constructor(...args){super(...(args.length?args:["2031-02-03T12:00:00Z"]))}'
             'static now(){return new NativeDate("2031-02-03T12:00:00Z").valueOf()}};')
    out, _ = page_blocks.run(setup, script, page=page.MONITOR_PAGE)
    html = json.loads(out)
    assert '21,6%' in html[0] and 'contract-register-gpr-plan-fact' not in html[0]
    compact = ''.join(html[1].split())
    assert 'План60%·факт40,3%' in compact
    assert 'На 07.11.2026' in html[1]
    assert 'На 01.01.2026' not in html[1] and 'На 03.02.2031' not in html[1]
    assert '-19,7п.п.' in compact.replace('\u2212', '-') and '35из46' in compact
    assert 'без материалов' in html[1] and 'готовность всего договора не определена' in html[1]
    assert 'data-gpr-plan-fact-state="unknown"' in html[2]
    assert 'План и факт не определены' in html[2]


@pytest.mark.parametrize('width', [390, 1440])
def test_register_keeps_gpr_values_visible_compact_and_separate_from_money_closure(width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT

    row = source_row()
    row.update(id=CONTRACT, contractor='Учебный подрядчик', contract='Д-01',
               contract_date='2026-01-01', subject='Монтаж фасада', deadline='2027-04-30')
    register = {'rows': [row], 'cut': CUT}
    display.attach(register, CUT)
    with browser_page(width) as (page, responses, errors):
        responses.data.update(register)
        page.locator('#cut').fill(CUT)
        page.locator('#contractsTab').click()
        line = page.locator(f'tr[data-contract-id="{CONTRACT}"]')
        graph = line.locator('.contract-schedule .contract-register-gpr-plan-fact')
        expect(graph.locator('.contract-gpr-plan-date')).to_have_text(
            'На 28.11.2026 · работы без материалов')
        expect(graph.locator('.contract-gpr-plan-values')).to_have_text('План 60 % · факт 40 % · −20 п.п.')
        details = graph.locator('details')
        expect(details.locator(':scope > summary')).to_have_text('35 из 46 работ · частично')
        assert details.get_attribute('open') is None
        expect(details.locator('.contract-sub')).to_be_hidden()
        expect(line.locator('.contract-money')).not_to_contain_text('План')
        expect(line.locator('.contract-money')).not_to_contain_text('факт 40')
        assert line.evaluate('(r)=>r.getBoundingClientRect().height') <= (420 if width == 390 else 80)
        # The card's act refresh updates only its monetary evidence; it cannot
        # erase the separate canonical work-plan projection in the register.
        before = graph.inner_html()
        page.evaluate('id=>updateContractActEvidence(id,{control:{act_evidence:{count:0,total:null}}})', CONTRACT)
        assert graph.inner_html() == before
        details.locator(':scope > summary').click()
        expect(details).to_contain_text('готовность всего договора не определена')
        # A price-only warning keeps the independently validated GPR values.
        # Existing source warnings may make this exceptional row taller; the
        # new GPR projection keeps the same compact block and folded caveat.
        warning = price_only_warning_row()
        warning.update({key: row[key] for key in ('id', 'contractor', 'contract', 'contract_date', 'subject', 'deadline')})
        responses.data['rows'] = [warning]
        display.attach(responses.data, CUT)
        page.locator('#contractsRefresh').click()
        expect(graph.locator('.contract-gpr-plan-values')).to_have_text('План 60 % · факт 40 % · −20 п.п.')
        expect(graph.locator('.contract-gpr-price-caveat')).to_be_hidden()
        assert graph.evaluate('(g)=>g.getBoundingClientRect().height') <= 55
        details.locator(':scope > summary').click()
        expect(graph.locator('.contract-gpr-price-caveat')).to_have_text(
            warning['register_display']['gpr_plan_fact']['price_caveat'])
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
        assert not errors


def test_register_uses_verified_withdrawal_without_assuming_closure(monkeypatch):
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT
    import developaid_contract_files as files
    row = dict(id=CONTRACT, contractor='Учебный подрядчик', contract='Д-01',
               contract_date='2026-01-01', subject='Монтаж фасада', deadline='2027-04-30')
    register = {'rows': [row], 'cut': CUT}
    note = 'ДС исключило прежний график.'
    state = dict(withdrawal_sources=['a'*64, 'b'*64], cut=CUT, project='Учебный', contract_id=CONTRACT)
    card = dict(documents=[{'sha256': 'b'*64, 'schedule_withdrawal': dict(source='a'*64, note=note)}],
                gpr=state, control=dict(total={}, forecast={}, note='Нет привязки', left_out={}, data_gaps=[]))
    monkeypatch.setattr(files, 'listing', lambda *args: card)
    monkeypatch.setattr(files.fact, 'acts', lambda row: {})
    files._register_control_raw('Учебный', register, CUT)
    display.attach(register, CUT)
    assert row['register_display']['gpr_plan_fact']['why'] == note
    with browser_page(390) as (page, responses, errors):
        responses.data.update(register)
        page.locator('#cut').fill(CUT)
        page.locator('#contractsTab').click()
        line = page.locator(f'tr[data-contract-id="{CONTRACT}"]')
        assert 'ГПР исключён по ДС' in line.inner_text()
        assert 'Закрыт' not in line.inner_text()
        assert 'План и факт не определены' not in line.inner_text()
        assert not errors
    for changes in [dict(source={'sha256': 'c'*64}), dict(preview={'schedule': {}}),
                    dict(withdrawal_sources=['a'*64, 'd'*64]), dict(cut='2025-01-01')]:
        card['gpr'] = {**state, **changes}
        files._register_control_raw('Учебный', register, CUT)
        assert display.gpr_plan_fact(row, CUT)['why'] == 'Нет привязки'


def test_performed_requires_exact_active_work_quantities():
    from developaid_contract_physical_audit import performed_positions
    sha = 'a'*64
    card = dict(plan=dict(cut=CUT, editions=[dict(in_force=True, estimate_sha256=sha)]),
                documents=[dict(sha256=sha, estimates=[dict(scope="full", positions=[
                    dict(quantity=q, unit='м') for q in (10, 20)])])],
                fact=dict(cut=CUT, source='ks6a', confirmation=dict(state='confirmed'),
                          rds_positions=[dict(estimate=0, index=i, estimate_sha256=sha,
                                              work_quantity=q, work_observed=True)
                                         for i, q in enumerate((10, 20))]))
    assert performed_positions(card, CUT) == 2
    assert not performed_positions(card, '2026-11-29')
    for change in (dict(index=1), dict(work_quantity=9.9999), dict(work_quantity=11),
                   dict(work_quantity=None, material_quantity=10), dict(estimate_sha256='b'*64),
                   dict(work_observed=False)):
        changed = copy.deepcopy(card)
        changed['fact']['rds_positions'][0].update(change)
        assert not performed_positions(changed, CUT)
    for change in (dict(estimate_discoveries=[{}]), dict(gpr=dict(withdrawal_review={'note': 'ДС'}))):
        assert not performed_positions({**card, **change}, CUT)
    conflict = copy.deepcopy(card)
    conflict['documents'].append(dict(card['documents'][0], sha256='b'*64))
    assert not performed_positions(conflict, CUT)
    partial = copy.deepcopy(card)
    partial['documents'][0]['estimates'][0]['additional_only'] = True
    assert not performed_positions(partial, CUT)
    partial = copy.deepcopy(card)
    partial['documents'][0]['estimates'][0]['scope'] = 'remaining'
    assert not performed_positions(partial, CUT)
    card['fact']['rds_positions'].pop()
    assert not performed_positions(card, CUT)


def test_performed_badge_is_distinct_from_payment_and_termination():
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT
    row = source_row()
    row.update(id=CONTRACT, contractor='Учебный подрядчик', contract='Д-01',
               contract_date='2026-01-01', subject='Монтаж фасада')
    row.update(deadline='2026-01-02', deadline_passed=True)
    row['schedule_control'].update(documents=2, performed_positions=2)
    with browser_page(390) as (page, responses, errors):
        responses.data.update(rows=[row], cut=CUT)
        page.locator('#cut').fill(CUT)
        page.locator('#contractsTab').click()
        line = page.locator(f'tr[data-contract-id="{CONTRACT}"]')
        assert 'Выполнен · 100%' in line.inner_text()
        assert 'Срок прошёл' not in line.inner_text()
        summary = page.evaluate('(r) => contractCardSummary(r)', row)
        assert 'Выполнен · 100%' in summary and 'Срок прошёл' not in summary
        assert 'Закрыт' not in line.inner_text()
        assert not errors


def test_missing_dated_quantities_explain_unknown_fact_without_discarding_work_cost():
    row = source_row()
    note = 'Готовность сопоставленных работ не рассчитана: для части работ КС-6а не подтверждены даты или объёмы.'
    row['schedule_control'].update(note=note, data_gaps=[note])
    work = row['schedule_control']['components']['work']
    work.update(counted=None, readiness=None)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'unknown' and value['why'] == note
    assert 'fact_ratio' not in value
    work.update(counted=0, readiness=0)
    assert display.gpr_plan_fact(row, CUT)['fact_ratio'] == 0


@pytest.mark.parametrize('reason', [
    'Идентификатор или повтор исходного периода КС-6а не подтверждён либо содержит разные сведения; факт требует проверки.',
    'Выбранная накопительная или состав источников изменились. Выполнение не пересчитано автоматически; проверьте выбор накопительной.',
    'Сохранены пересекающиеся ведомости с разным составом. Источник выполнения не выбран. Суммы каждой книги показаны отдельно и не складываются.',
])
def test_register_shows_specific_reason_when_standard_missing_fact_prefix_exceeds_limit(reason):
    row = source_row()
    note = 'Отклонение от плана не рассчитано, потому что нет факта. ' + reason
    row['schedule_control'].update(components={}, note=note)
    value = display.gpr_plan_fact(row, CUT)
    assert value['state'] == 'unknown' and value['why'] == reason
    assert row['schedule_control']['note'] == note
    assert 'fact_ratio' not in value
