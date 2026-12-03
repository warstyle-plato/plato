"""Synthetic source references resolve once against the complete raw project roster."""
import copy
import datetime as dt

import openpyxl
import pytest

import developaid_actuals as actuals
import developaid_monitor_contract_risk as risk
import developaid_monitor_contracts as contracts
from test_rss_payment_contract_allocation import native_book
from test_contract_pdf_intake import project  # noqa: F401 - isolated native data-root fixture

CUT = '2026-11-18'
CONTEXT = ('Synthetic project', 'synthetic-native-root', CUT)


def owner(identifier='a', party='Child', number='SUB-1', day='2026-02-01'):
    return {'id': identifier * 64, 'contractor': party, 'contract': number,
            'contract_date': day, 'completed': 20, 'completed_basis': 'with_vat'}


def payment(*, party='Child', number='SUB-1', day=None, amount=100,
            payment_day='2026-11-01', allocation=False, row=10):
    source = {'payment_source_key': 'f' * 64, 'sheet': 'Реестр платежей',
              'row': row, 'filename': 'explicit-synthetic.xlsx'}
    if allocation:
        source.update(kind='contract_allocation', cells={'contractor': f'L{row}',
            'contract': f'M{row}', 'purpose': f'N{row}', 'amount': f'J{row}'},
            header_roles={'contractor': 'observed', 'contract': 'observed', 'purpose': 'observed'})
    return {'contractor': party, 'contract': number, 'contract_date': day,
        'date': risk._day(payment_day), 'amount': amount, 'advance_label': not allocation,
        'purpose_evidence': risk._purpose_evidence('Выполнение' if allocation else 'Аванс',
            f'N{row}' if allocation else f'F{row}', allocation=allocation), 'source': source}


def resolve(owners, payments, context=CONTEXT):
    return risk.payment_attributions(owners, payments, project=context[0], namespace=context[1],
        cut=context[2], reference_key=contracts._reference_key)


def result(target, index, context=CONTEXT):
    return risk.advance(target, [], reference_key=contracts._reference_key,
        completed_basis=target.get('completed_basis', 'unspecified'),
        attributions=index, payment_context=context)


@pytest.mark.parametrize('source_day,target_day', [(None, '2026-02-01'), ('2026-02-01', None), (None, None)])
def test_unique_reference_needs_no_invented_contract_date(source_day, target_day):
    target, source = owner(day=target_day), payment(day=source_day)
    before = copy.deepcopy(source)
    index = resolve([target], [source])
    value = result(target, index)
    assert value['paid'] == value['confirmed_paid'] == 100 and value['unworked'] == 80
    assert value['payments_count'] == 1 and source == before and target['contract_date'] == target_day
    match = value['payment_breakdown']['confirmed']['entries'][0]['match']
    assert match['basis'] == 'unique_number_provided_constraints'
    assert match['owner_raw_id'] == target['id'] and match['source_contract_date'] == source_day


@pytest.mark.parametrize('changes', [{'party': 'Other'}, {'day': '2025-01-01'}])
def test_sole_number_conflict_keeps_amount_outside_total_instead_of_zero(changes):
    target = owner()
    value = result(target, resolve([target], [payment(**changes)]))
    assert value['paid'] is None and value['unworked'] is None and value['confirmed_paid'] is None
    assert value['unmatched_amount'] == 100 and value['unmatched_candidates'] == 1
    candidate, = value['payment_candidates']
    assert candidate['match']['state'] == 'conflict' and candidate['amount'] == 100
    assert candidate['match']['candidate_checks'][0][('party_check' if 'party' in changes else 'date_check')] == 'conflict'


def test_provided_party_can_distinguish_repeated_number_but_unknown_alternative_cannot():
    first, second = owner(), owner('b', party='Other')
    assert result(first, resolve([first, second], [payment()]))['paid'] == 100
    second['contractor'] = None
    value = result(first, resolve([first, second], [payment()]))
    assert value['paid'] is None and value['payment_candidates'][0]['match']['candidate_ids_count'] == 2
    assert value['payment_candidates'][0]['match']['state'] == 'ambiguous'


def test_provided_party_must_be_checkable_but_absent_source_party_is_not_filled():
    target = owner(party=None)
    assert result(target, resolve([target], [payment()]))['paid'] is None
    target = owner()
    source = payment(party=None)
    value = result(target, resolve([target], [source]))
    assert value['paid'] == 100 and source['contractor'] is None
    assert value['payment_breakdown']['confirmed']['entries'][0]['match']['party_check'] == 'not_provided'


def test_dates_resolve_known_duplicates_but_unknown_date_owner_remains_possible():
    first, second = owner(), owner('b', day='2025-02-01')
    assert result(first, resolve([first, second], [payment()]))['paid'] is None
    assert result(first, resolve([first, second], [payment(day='2026-02-01')]))['paid'] == 100
    second['contract_date'] = None
    assert result(first, resolve([first, second], [payment(day='2026-02-01')]))['paid'] is None


def test_distinct_raw_alias_ids_remain_ambiguous_and_money_gaps_do_not_block_identity():
    first = owner(party='ООО Строй')
    alias = owner('b', party='Общество с ограниченной ответственностью Строй')
    assert result(first, resolve([first, alias], [payment(party='ООО Строй')]))['paid'] is None
    first.update(completed=None, amount=None, source_complete=False, contract_date=None)
    value = result(first, resolve([first, owner('c', party=None, number=None)], [payment(party='ООО Строй')]))
    assert value['paid'] == 100 and value['unworked'] is None


@pytest.mark.parametrize('number', ['б/н', 'без номера', '—', ''])
def test_placeholder_is_not_a_new_unique_number_shortcut(number):
    target = owner(number=number)
    assert result(target, resolve([target], [payment(number=number)]))['paid'] is None
    if number:
        value = result(target, resolve([target], [payment(number=number, day='2026-02-01')]))
        assert value['paid'] == 100
        assert value['payment_breakdown']['confirmed']['entries'][0]['match']['basis'] == 'strict_full_identity'


def test_foreign_context_changed_owner_and_missing_roster_cannot_enable_relaxation():
    target = owner()
    index = resolve([target], [payment()])
    for context in [('Other', CONTEXT[1], CUT), (CONTEXT[0], 'other-root', CUT), (*CONTEXT[:2], '2026-11-17')]:
        with pytest.raises(ValueError):
            result(target, index, context)
    with pytest.raises(ValueError):
        result(dict(target, contract='OTHER'), index)
    strict = risk.advance(target, [payment()], reference_key=contracts._reference_key, completed_basis='with_vat')
    assert strict['paid'] is None  # No fabricated singleton project roster in the low-level fallback.


def test_missing_number_is_relevant_uncertainty_not_party_only_assignment():
    first, second = owner(), owner('b', party='Other', number='OTHER-1')
    missing_number = payment(number=None, amount=55, row=11)
    index = resolve([first, second], [payment(amount=500), missing_number])
    value = result(first, index)
    assert value['paid'] is None and value['confirmed_paid'] == 500
    assert value['unmatched_amount'] == 55 and value['unmatched_candidates'] == 1
    assert value['payment_candidates'][0]['match']['owner_raw_id'] is None
    assert value['payment_candidates'][0]['match']['relevance_ids'] == [first['id']]
    assert result(second, index)['paid'] == 0  # Known other party is not a global no-data gate.


@pytest.mark.parametrize('party', ['Child', None])
def test_one_origin_same_owner_is_once_but_two_equal_physical_rows_are_two(party):
    target = owner()
    source = payment(party=party)
    before = copy.deepcopy(source)
    value = result(target, resolve([target], [source, copy.deepcopy(source), payment(allocation=True, party=party)]))
    assert value['paid'] == 100 and value['payments_count'] == 1
    assert value['allocation_recorded_total'] == 100
    assert value['payment_breakdown']['confirmed']['categories']['unclassified']['amount'] == 100
    assert value['payment_breakdown']['allocation_recorded']['categories']['unclassified']['amount'] == 100
    assert source == before
    value = result(target, resolve([target], [payment(), payment(row=11)]))
    assert value['paid'] == 200 and value['payments_count'] == 2


def test_native_primary_and_child_distribution_are_known_nonadditive_source_levels(tmp_path):
    path = native_book(tmp_path)  # Explicit Parent GP-1 bank100, L/M Child SUB-1 execution100.
    sources, _ = risk.payments(path, risk._day(CUT))
    before = copy.deepcopy(sources)
    parent, child = owner('a', party='Parent', number='GP-1', day='2025-01-01'), owner('b')
    index = resolve([parent, child], sources)
    primary, allocated = result(parent, index), result(child, index)
    assert primary['paid'] == primary['confirmed_paid'] == 100 and primary['unworked'] == 80
    assert allocated['paid'] is None and allocated['unworked'] is None and allocated['allocation_only']
    assert allocated['allocation_linked'] and allocated['allocation_recorded_total'] == 100
    assert allocated['payment_breakdown']['allocation_recorded']['categories']['execution']['amount'] == 100
    assert sources == before and actuals.read_payments(path, include_incomplete=True)['total'] == 100
    assert sum(x['paid'] for x in (primary, allocated) if x['paid'] is not None) == 100
    match = allocated['payment_breakdown']['allocation_recorded']['entries'][0]['match']
    assert match['owner_raw_id'] == child['id'] and match['source_contract_date'] is None
    assert allocated['payment_breakdown']['allocation_recorded']['entries'][0]['source']['cells']['purpose'] == 'N10'
    summary = risk.summary([dict(parent, advance=primary), dict(child, advance=allocated)])
    assert summary['unworked_total'] is None and summary['unworked_confirmed_total'] == 80


@pytest.mark.parametrize('field,value', [('amount', None), ('amount', float('nan')), ('amount', False),
                                        ('date', None), ('date', 'не дата')])
def test_missing_cash_input_is_not_a_contract_date_exception(field, value):
    target, source = owner(), payment()
    source[field] = value
    result_value = result(target, resolve([target], [source]))
    assert result_value['paid'] is None and result_value['unworked'] is None


def test_signed_cash_future_cut_and_conflicting_source_origin():
    target = owner()
    value = result(target, resolve([target], [payment(amount=-30), payment(row=11, amount=100),
        payment(row=12, amount=999, payment_day='2026-11-19')]))
    assert value['paid'] == 70 and value['payments_count'] == 2 and value['unworked'] == 50
    value = result(target, resolve([target], [payment(), payment(amount=200, allocation=True)]))
    assert value['paid'] is None and value['unworked'] is None and not value.get('allocation_linked')
    assert value['unmatched_amount'] is None
    assert {p['amount'] for p in value['payment_candidates']} == {100, 200}


@pytest.mark.parametrize('party', [None, 'Child'])
@pytest.mark.parametrize('day', [None, '2026-02-01'])
def test_empty_source_does_not_certify_a_target_without_number(party, day):
    target = owner(party=party, number=None, day=day)
    value = result(target, resolve([target], []))
    assert value['paid'] is value['confirmed_paid'] is value['unworked'] is None
    assert value['payment_breakdown']['confirmed']['state'] == 'unavailable'
    assert all(x['amount'] is None for x in value['payment_breakdown']['confirmed']['categories'].values())


@pytest.mark.parametrize('number', ['б/н', 'без номера', '—'])
def test_empty_source_generic_number_still_requires_old_full_strict_identity(number):
    target = owner(number=number, day=None)
    value = result(target, resolve([target], []))
    assert value['paid'] is value['confirmed_paid'] is value['unworked'] is None
    target['contract_date'] = '2026-02-01'
    assert result(target, resolve([target], []))['paid'] == 0
    known = result(target, resolve([target], [payment(number=number, day='2026-02-01')]))
    assert known['paid'] == 100
    assert known['payment_breakdown']['confirmed']['entries'][0]['match']['basis'] == 'strict_full_identity'


def test_empty_source_real_number_requires_full_roster_uniqueness_or_proved_strict_identity():
    first, second = owner(day=None), owner('b')
    assert result(first, resolve([first], []))['paid'] == 0
    assert result(first, resolve([first, second], []))['paid'] is None
    first['contract_date'] = '2025-02-01'
    assert result(first, resolve([first, second], []))['paid'] == 0
    second['contract_date'] = None
    assert result(first, resolve([first, second], []))['paid'] is None
    second['contract_date'] = first['contract_date']
    assert result(first, resolve([first, second], []))['paid'] is None
    assert result(first, resolve([first], None))['paid'] is None


def test_native_pdf_only_competitor_participates_after_attach_and_history_cut(project):
    import hashlib
    import pymupdf
    from test_contract_pdf_intake import PROJECT, CUSTOMER, CONTRACTOR, admit
    from tests.test_contract_documents_are_read_from_their_tables import _page, _text

    def add_pdf(day):
        document = pymupdf.open()
        page = _page(document)
        customer = f'{CUSTOMER}, именуемое в дальнейшем «Заказчик»'
        contractor = f'{CONTRACTOR}, именуемое в дальнейшем «Подрядчик»'
        printed = dt.date.fromisoformat(day).strftime('%d.%m.%Y')
        for i, text in enumerate([f'Договор подряда № 88-ТСТ от {printed}', customer, contractor]):
            _text(page, 40, 45 + i * 24, text)
        raw = document.tobytes()
        document.close()
        admit(raw, {'source_sha256': hashlib.sha256(raw).hexdigest(), 'contract_number': '88-ТСТ',
            'contract_date': day, 'customer': {'name': CUSTOMER, 'designation': 'Заказчик', 'page': 1, 'quote': customer},
            'contractor': {'name': CONTRACTOR, 'designation': 'Подрядчик', 'page': 1, 'quote': contractor}})

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = 'Реестр платежей'
    for col, value in {2: CONTRACTOR, 3: '88-ТСТ', 6: 'Аванс', 9: dt.date(2026, 11, 1), 10: 100}.items():
        sheet.cell(10, col, value)
    workbook.save(project / 'estimate' / '2026-11-01.xlsx')
    workbook.close()
    add_pdf('2026-02-01')
    first = contracts.build(PROJECT, CUT, include_history=False)
    assert len(first['rows']) == 1 and first['rows'][0]['advance']['paid'] == 100
    assert first['rows'][0]['advance']['unworked'] is None  # No fake KS/price/completion.
    add_pdf('2026-03-01')
    repeated = contracts.build(PROJECT, CUT, include_history=False)
    assert len(repeated['rows']) == 2
    assert repeated['payment_attribution']['context']['raw_owner_count'] == 2
    assert all(row['advance']['paid'] is None and row['advance']['unmatched_amount'] == 100 for row in repeated['rows'])
    assert {row['contract_date'] for row in repeated['rows']} == {'2026-02-01', '2026-03-01'}
    historical = contracts.build(PROJECT, '2026-02-15', include_history=False)
    assert historical['payment_attribution']['context']['cut'] == '2026-02-15'
    assert historical['payment_attribution']['context']['raw_owner_count'] == 1
    assert historical['rows'][0]['advance']['paid'] is None  # The November RSS is not a February source.


@pytest.mark.parametrize('width', [390, 1440])
@pytest.mark.parametrize('mode', ['allocation_only', 'unique_primary', 'conflicting_primary'])
def test_real_page_prominently_shows_linked_allocation_not_missing_date(tmp_path, width, mode):
    from playwright.sync_api import expect
    from test_monitor_cumulative_controls import browser_page
    parent, child = owner('a', party='Parent', number='GP-1', day='2025-01-01'), owner('b')
    if mode == 'allocation_only':
        rows, _ = risk.payments(native_book(tmp_path), risk._day(CUT))
        value = result(child, resolve([parent, child], rows))
    else:
        value = result(child, resolve([child], [payment(party='Other' if mode == 'conflicting_primary' else 'Child')]))
    with browser_page(width) as (page, _, errors):
        page.evaluate("a=>{const box=document.createElement('div');box.id='linked-payment-proof';box.innerHTML=contractAdvanceHtml({advance:a})+'<details id=linked-sources><summary>Источники оплаты</summary>'+contractPaymentSourcesHtml({advance:a})+'</details>';document.body.appendChild(box)}", value)
        host = page.locator('#linked-payment-proof')
        if mode == 'allocation_only':
            expect(host).to_contain_text('По распределению РСС: 100')
            expect(host).to_contain_text('Оплата выполнения: 100')
            expect(host).not_to_contain_text('Оплачено: — · итог не подтверждён')
            expect(host).to_contain_text('с банковской оплатой не складывается')
        elif mode == 'unique_primary':
            expect(host).to_contain_text('Оплачено: 100')
            expect(host).to_contain_text('Авансы: 100')
        else:
            expect(host).to_contain_text('Оплачено: — · итог не подтверждён')
            expect(host).to_contain_text('противоречат договору')
        expect(host).not_to_contain_text('Дата этого договора в строках распределения не указана')
        expect(host).not_to_contain_text('Оплачено: 0')
        host.scroll_into_view_if_needed()
        expect(host).to_be_visible()
        page.locator('#linked-sources > summary').click()
        expect(host).to_contain_text('L10, M10, N10, J10' if mode == 'allocation_only' else 'F10, J10')
        if mode != 'conflicting_primary':
            expect(host).to_contain_text('Привязано по однозначному номеру')
            expect(host).to_contain_text('дата договора в исходной строке не указана')
        else:
            expect(host).to_contain_text('Исходные суммы вне подтверждённого итога')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth') and not errors
        host.screenshot(path=str(tmp_path / f'linked-payment-{mode}-{width}.png'))
