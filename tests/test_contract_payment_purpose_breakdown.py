"""Contract-only purpose labels partition existing cash scopes, never infer them."""
import datetime as dt
import json

import pytest

import developaid_actuals as actuals
import developaid_monitor_contract_risk as risk
import developaid_monitor_contracts as contracts
from test_rss_payment_contract_allocation import DAY, child, native_book, observe


def purpose_book(tmp_path, purposes=None, *, unresolved=False):
    purposes = purposes or [('Аванс по договору №SUB-1', 'Аванс', 100),
        ('Оплата выполненных работ', 'Выполнение', 200),
        ('Возврат гарантийных удержаний', 'ГУ', -30), ('Оплата по договору', 'Иное', 40)]

    def edit(pay, _):
        for offset, (primary, allocation, amount) in enumerate(purposes):
            row = 10 + offset
            for col, value in {2: 'Child', 3: 'SUB-1', 4: dt.date(2026, 2, 1),
                    6: primary, 9: DAY, 10: amount, 12: 'Child', 13: 'SUB-1', 14: allocation}.items():
                pay.cell(row, col).value = value
        if unresolved:
            row = 10 + len(purposes)
            for col, value in {2: 'Child', 3: 'SUB-1', 6: 'Аванс', 9: DAY, 10: 55}.items():
                pay.cell(row, col).value = value
    return native_book(tmp_path, edit)


@pytest.mark.parametrize('text,category', [
    ('Аванс', 'advance'), ('Аванс по договору №1', 'advance'),
    ('Авансовый платёж по договору №1', 'advance'),
    ('Оплата выполненных работ', 'execution'), ('Оплата выполнения по договору №2', 'execution'),
    ('Возврат гарантийного удержания', 'guarantee_return'),
    ('Возврат гарантийных удержаний по договору №3', 'guarantee_return'), ('Возврат ГУ', 'guarantee_return'),
    ('Оплата по договору', 'unclassified'), ('Возврат аванса', 'unclassified'),
    ('Зачёт аванса', 'unclassified'), ('Аванс по договору с зачётом', 'unclassified'),
    ('Не аванс', 'unclassified'), ('Аванс без подтверждения', 'unclassified'),
    ('Аванс по договору и оплата выполненных работ', 'unclassified'),
    ('Оплата выполненных работ с учетом аванса', 'unclassified'),
    ('Аванс по договору, возврат аванса', 'unclassified'),
    ('Выполнение', 'unclassified'), ('ГУ', 'unclassified'), ('', 'unclassified'),
    (None, 'unclassified'), ('Предаванс', 'unclassified'),
])
def test_primary_closed_positive_grammar(text, category):
    assert risk._payment_purpose(text)[0] == category


@pytest.mark.parametrize('text,category', [('Аванс', 'advance'), (' выполнение ', 'execution'),
    ('гУ', 'guarantee_return'), ('Аванс/Выполнение', 'unclassified'),
    ('Возврат ГУ', 'unclassified'), ('', 'unclassified')])
def test_allocation_uses_only_exact_native_role(text, category):
    assert risk._payment_purpose(text, allocation=True)[0] == category
    assert risk._payment_purpose(text, allocation=True, observed=False)[0] == 'unclassified'


def test_native_four_categories_keep_signed_cash_and_original_reader_shape(tmp_path):
    path = purpose_book(tmp_path)
    plain = actuals.read_payments(path, include_incomplete=True)
    result = observe(path, child())
    assert plain['total'] == result['paid'] == result['confirmed_paid'] == 310
    assert result['payments_count'] == 4 and result['paid_advance_labelled'] == 100
    assert result['unworked'] == 290 and result['allocation_recorded_total'] == 310
    assert all('purpose_evidence' not in row for row in plain['rows'])
    assert [row['purpose'] for row in plain['rows']] == [
        'Аванс по договору №SUB-1', 'Оплата выполненных работ', 'Возврат гарантийных удержаний', 'Оплата по договору']
    b = result['payment_breakdown']
    assert b['schema'] == 'rss-purpose-observations-v1'
    for level in ('confirmed', 'allocation_recorded'):
        scope = b[level]
        assert scope['total'] == 310 and len(scope['entries']) == 4
        assert {key: value['amount'] for key, value in scope['categories'].items()} == {
            'advance': 100, 'execution': 200, 'guarantee_return': -30, 'unclassified': 40}
        assert sum(x['amount'] for x in scope['categories'].values()) == scope['total']
    assert b['confirmed']['state'] == 'complete'
    assert b['allocation_recorded']['state'] == 'recorded_without_contract_date'
    entry = b['confirmed']['entries'][0]
    assert entry['source']['cells'] == {'purpose': 'F10', 'amount': 'J10'}
    assert entry['date'] == DAY.isoformat() and entry['purpose'] == 'Аванс по договору №SUB-1'
    assert b['allocation_recorded']['entries'][0]['source']['cells'] == {
        'contractor': 'L10', 'contract': 'M10', 'purpose': 'N10', 'amount': 'J10'}
    assert 'contract_date' not in b['allocation_recorded']['entries'][0]


@pytest.mark.parametrize('text', [
    'Аванс по договору №1 и возврат займа',
    'Оплата выполненных работ по договору №1 и выплата компенсации',
    'Возврат гарантийного удержания по договору №1 и оплата материалов',
    'Аванс по договору №1 плюс погашение кредита',
    'Оплата выполнения по договору №1; перечисление премии',
    'Возврат ГУ по договору №1, возмещение расходов',
    'Аванс по договору №1 с зачётом аванса',
    'Аванс по договору №1 не является оплатой работ',
    'Аванс по договору №1 и возврат аванса',
    'Аванс по договору №1 прочие расходы',
    'Аванс по договору №1 выплата',
    'Аванс по договору', 'Аванс за договор №1',
    'Аванс по договору №1 от 31.02.2026',
    'Аванс по договору №1 от 2026-13-01',
])
def test_free_text_mixed_tail_never_gets_a_single_payment_role(text):
    assert risk._payment_purpose(text)[0] == 'unclassified'


@pytest.mark.parametrize('text,category', [
    ('Аванс по договору подряда №412-ГРД-КК от 17.11.2026', 'advance'),
    ('Авансовый платёж по договору №Т - 412 / ГРД от2026-11-17', 'advance'),
    ('Оплата выполненных работ по договору №Д-01/2.3', 'execution'),
    ('Оплата выполнения по договору подряда №409-ГРД-СМР от 21.07.2026', 'execution'),
    ('Возврат гарантийных удержаний по договору №AB/1.2 от 2024-02-29', 'guarantee_return'),
    ('Возврат ГУ по договору№Д-2', 'guarantee_return'),
])
def test_closed_contract_reference_allows_only_identifier_and_calendar_date(text, category):
    assert risk._payment_purpose(text)[0] == category


def test_native_mixed_purposes_keep_legacy_cash_and_move_only_new_labels(tmp_path):
    result = observe(purpose_book(tmp_path, [
        ('Аванс по договору №1 и возврат займа', None, 100),
        ('Оплата выполненных работ по договору №1 и выплата компенсации', None, 200),
        ('Возврат гарантийного удержания по договору №1 и оплата материалов', None, -30),
    ]), child())
    assert result['paid'] == result['confirmed_paid'] == 270
    assert result['paid_advance_labelled'] == result['confirmed_paid_advance_labelled'] == 100
    assert result['unworked'] == 250 and result['payments_count'] == 3
    scope = result['payment_breakdown']['confirmed']
    assert scope['state'] == 'complete' and scope['total'] == 270
    assert scope['categories']['unclassified'] == {'amount': 270, 'count': 3}
    assert all(scope['categories'][key]['amount'] == 0 for key in ('advance', 'execution', 'guarantee_return'))


def test_known_subset_never_calls_paid_minus_advance_execution(tmp_path):
    result = observe(purpose_book(tmp_path, [('Аванс', None, 400),
        ('Оплата по договору', None, 100)], unresolved=True), child())
    assert result['paid'] is None and result['unworked'] is None
    assert result['confirmed_paid'] == 500 and result['confirmed_paid_advance_labelled'] == 400
    assert result['unmatched_candidates'] == 1 and result['unmatched_amount'] == 55
    scope = result['payment_breakdown']['confirmed']
    assert scope['state'] == 'known_subset' and scope['total'] == 500
    assert scope['categories']['advance']['amount'] == 400
    assert scope['categories']['execution']['amount'] == 0
    assert scope['categories']['unclassified']['amount'] == 100


def test_cut_and_wrong_date_never_enter_new_partition(tmp_path):
    def edit(pay, _):
        pay['B10'], pay['C10'], pay['D10'], pay['F10'] = 'Child', 'SUB-1', dt.date(2026, 2, 1), 'Аванс'
        for row, day, contract_day in [(11, DAY + dt.timedelta(days=1), dt.date(2026, 2, 1)),
                                       (12, DAY, dt.date(2025, 1, 1))]:
            for col, value in {2: 'Child', 3: 'SUB-1', 4: contract_day,
                    6: 'Оплата выполненных работ', 9: day, 10: 999}.items():
                pay.cell(row, col, value)
    result = observe(native_book(tmp_path, edit), child())
    assert result['paid'] == 100 and result['unworked'] == 80
    assert result['payment_breakdown']['confirmed']['categories']['execution']['amount'] == 0
    assert len(result['payment_breakdown']['confirmed']['entries']) == 1


def test_allocation_role_is_visible_without_inheriting_primary_identity_or_role(tmp_path):
    result = observe(native_book(tmp_path), child())  # Parent is an advance; child N says execution.
    assert result['paid'] is None and result['confirmed_paid'] == 0
    assert result['unworked'] is None and result['allocation_recorded_total'] == 100
    assert result['payment_breakdown']['confirmed']['state'] == 'known_subset'
    allocation = result['payment_breakdown']['allocation_recorded']
    assert allocation['categories']['execution']['amount'] == 100
    assert allocation['categories']['advance']['amount'] == 0
    rows, _ = risk.payments(native_book(tmp_path), DAY)
    parent = {'contractor': 'Parent', 'contract': 'GP-1', 'contract_date': dt.date(2025, 1, 1), 'completed': 20}
    p = risk.advance(parent, rows, reference_key=contracts._reference_key, completed_basis='with_vat')
    assert p['paid'] == 100 and p['paid_advance_labelled'] == 100
    assert p['payment_breakdown']['confirmed']['categories']['advance']['amount'] == 100
    assert p['payment_breakdown']['allocation_recorded']['state'] == 'absent'


def test_same_owner_role_conflict_does_not_rewrite_legacy_cash(tmp_path):
    result = observe(purpose_book(tmp_path, [('Аванс', 'Выполнение', 100)]), child())
    assert result['paid'] == 100 and result['paid_advance_labelled'] == 100 and result['unworked'] == 80
    for level in ('confirmed', 'allocation_recorded'):
        scope = result['payment_breakdown'][level]
        assert scope['categories']['unclassified']['amount'] == 100
        assert scope['categories']['advance']['amount'] == scope['categories']['execution']['amount'] == 0
        assert 'противоречат' in scope['entries'][0]['reason']


def test_unknown_header_and_conflicting_cash_never_create_classified_total(tmp_path):
    path = purpose_book(tmp_path, [('Аванс', 'Аванс', 100)])
    rows, _ = risk.payments(path, DAY)
    allocation = next(row for row in rows if row['source'].get('kind') == 'contract_allocation')
    allocation['amount'] = 200
    result = risk.advance(child(), rows, reference_key=contracts._reference_key, completed_basis='with_vat')
    assert result['paid'] is None and result['unworked'] is None
    assert result['allocation_recorded_total'] is None
    assert result['payment_breakdown']['allocation_recorded']['state'] == 'incomplete'
    assert all(x['amount'] is None for x in result['payment_breakdown']['allocation_recorded']['categories'].values())
    path = native_book(tmp_path, lambda pay, _: setattr(pay['N7'], 'value', 'Примечание'))
    result = observe(path, child())
    assert result['allocation_recorded_total'] == 100
    assert result['payment_breakdown']['allocation_recorded']['categories']['unclassified']['amount'] == 100


@pytest.mark.parametrize('mode', ['missing_rss', 'missing_identity', 'ambiguous_identity'])
def test_unavailable_legal_matching_is_not_full_zero(mode):
    target = child()
    rows = []
    kwargs = {}
    if mode == 'missing_rss':
        rows = None
    elif mode == 'missing_identity':
        target['contract_date'] = None
    else:
        identity = risk.payment_identity(target, reference_key=contracts._reference_key)
        kwargs['identity_counts'] = {identity: 2}
    result = risk.advance(target, rows, reference_key=contracts._reference_key,
                          completed_basis='with_vat', **kwargs)
    assert result['paid'] is None and result['unworked'] is None
    scope = result['payment_breakdown']['confirmed']
    assert scope['state'] == 'unavailable' and scope['total'] is None
    assert all(value['amount'] is None for value in scope['categories'].values())


def test_distinct_cash_rows_and_bounded_evidence_still_partition_all_money(tmp_path):
    path = purpose_book(tmp_path, [('Аванс', None, 1)] * 103)
    result = observe(path, child())
    scope = result['payment_breakdown']['confirmed']
    assert result['paid'] == scope['total'] == scope['categories']['advance']['amount'] == 103
    assert scope['categories']['advance']['count'] == 103
    assert len(scope['entries']) == 100 and scope['omitted_entries'] == 3
    assert len({x['source']['row'] for x in scope['entries']}) == 100


def test_classification_uses_full_text_before_evidence_limit(tmp_path):
    purpose = 'Аванс по договору ' + 'А' * 600 + ' и оплата выполненных работ'
    result = observe(purpose_book(tmp_path, [(purpose, None, 100)]), child())
    scope = result['payment_breakdown']['confirmed']
    assert scope['categories']['unclassified']['amount'] == 100
    assert scope['entries'][0]['purpose_truncated'] is True
    assert len(scope['entries'][0]['purpose']) == 512
    assert json.loads(json.dumps(result))['paid'] == 100


@pytest.mark.parametrize('width', [390, 1440])
def test_real_page_shows_separate_scopes_sources_and_escaped_purposes(tmp_path, width):
    from playwright.sync_api import expect
    from test_monitor_cumulative_controls import browser_page
    result = observe(purpose_book(tmp_path, [('Аванс', 'Аванс', 400),
        ('Оплата по договору <img src=x onerror="window.purposeRan=true">', 'ГУ', 100)], unresolved=True), child())
    with browser_page(width) as (page, _, errors):
        page.evaluate("a => {const box=document.createElement('div');box.id='payment-proof';box.innerHTML=contractAdvanceHtml({advance:a})+'<details id=purpose-sources><summary>Источники оплаты</summary>'+contractPaymentSourcesHtml({advance:a})+'</details>';document.body.appendChild(box)}", result)
        box = page.locator('#payment-proof')
        expect(box).to_contain_text('Оплачено: — · итог не подтверждён')
        expect(box).to_contain_text('В подтверждённой части платежей')
        expect(box).to_contain_text('Распределено в РСС по подрядчику и номеру договора')
        expect(box).to_contain_text('Дата договора в распределении РСС не указана')
        expect(box).to_contain_text('с подтверждённой оплатой не складывается')
        confirmed = box.locator('[data-payment-level="confirmed"]')
        for text in ('Авансы: 400', 'Оплата выполнения: 0', 'По гарантийным удержаниям (ГУ): 0',
                     'Неустановленное назначение: 100'):
            expect(confirmed).to_contain_text(text)
        confirmed.scroll_into_view_if_needed()
        expect(confirmed).to_be_visible()
        page.locator('#purpose-sources > summary').click()
        expect(box).to_contain_text('F10, J10')
        expect(box).to_contain_text('L10, M10, N10, J10')
        expect(box).to_contain_text('<img src=x')
        assert box.locator('img').count() == 0 and page.evaluate('window.purposeRan!==true')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        box.screenshot(path=str(tmp_path / f'payment-purpose-{width}.png'))
        assert not errors
