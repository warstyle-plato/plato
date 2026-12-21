"""Actual Monitor UI; synthetic native response DTOs, never real source writes."""
import copy
from urllib.parse import urlparse

import pytest
from playwright.sync_api import expect

from tests.test_monitor_cumulative_controls import browser_page, register, CONTRACT, OTHER, MARKER

IDENTITY = 'c' * 64
EXECUTION = 'e' * 64
PRICE = '1' * 64
DECISION = 'd' * 64
PREFIX = '/monitor/contracts/identity/'


def source_fixture():
    data = register()
    raw = copy.deepcopy(data['rows'])
    old_price = {'amount': 750000, 'amount_basis': 'with_vat',
                 'amount_source': {'label': 'Договор от 01.01.2026', 'quote': MARKER}}
    roles = {'execution_raw_id': CONTRACT, 'execution_token': EXECUTION,
             'price_raw_id': OTHER, 'price_token': PRICE, 'documents_raw_id': OTHER}
    correction = {'resolution_kind': 'source_correction', 'decision_id': DECISION,
                  'logical_id': CONTRACT, 'member_ids': [CONTRACT, OTHER], 'roles': roles,
                  'warning': True, 'fresh': False,
                  'role_freshness': {'execution': True, 'price': False},
                  'selected_values': {'price': old_price, 'execution': {'completed': 250000}},
                  'canonical_identity': {k: raw[0].get(k) for k in
                                         ('contract', 'contract_date', 'customer', 'contractor')}}
    active = copy.deepcopy(raw[0])
    active.update(raw_member_ids=[CONTRACT, OTHER], source_correction=correction)
    data.update(rows=[active], raw_source_rows=raw, logical_ownership={
        'states': {CONTRACT: correction, OTHER: correction}})
    candidates = [{'raw_id': x['id'], 'identity': {k: x.get(k) for k in
                   ('contract', 'contract_date', 'customer', 'contractor')},
                   'execution_token': EXECUTION if i == 0 else 'f' * 64,
                   'price_token': None if i == 0 else PRICE,
                   'amount': None if i == 0 else 750000, 'amount_source': old_price['amount_source'],
                   'completed': 250000 if i == 0 else 0, 'physical_items': 1,
                   'source_date': '2026-10-21'} for i, x in enumerate(raw)]
    inventory = {'cut': data['cut'], 'raw_ids': [CONTRACT, OTHER], 'revision': 3,
                 'decision_head': '2' * 64, 'inventory_sha256': '3' * 64,
                 'bindings': {'cards': [], 'old_choice_files_modified': False},
                 'source_versions': [{'raw_id': x['raw_id'], 'source_token': IDENTITY if i == 0 else '4' * 64,
                                      'identity': x['identity'], 'source_date': x['source_date']}
                                     for i, x in enumerate(candidates)],
                 'candidates': candidates,
                 'active_source_correction': {**correction, 'raw_ids': [CONTRACT, OTHER], 'canonical_source_token': IDENTITY}}
    return data, inventory


class SourceReplies:
    def __init__(self, base):
        self.base = base
        self.base.data, self.inventory = source_fixture()
        self.calls = []
        self.hold_path = ''
        self.held = []
        self.failure = None
        self.wrong_preview = False
        self.wrong_success = False
        self.wrong_readback = False
        self.changed_after_save = ''
        self.saved = False
        self.lose_save_reply = False

    def response(self, path, body):
        value = copy.deepcopy(self.inventory)
        if self.saved and path.endswith('correction-inventory'):
            if self.wrong_readback:
                value['active_source_correction']['decision_id'] = '9' * 64
            if self.changed_after_save == 'price':
                value['candidates'][1]['price_token'] = '9' * 64
            if self.changed_after_save == 'bindings':
                value['bindings']['cards'] = [{'changed_document': True}]
        if path.endswith('correction-preview'):
            canonical = next(x for x in value['source_versions'] if x['source_token'] == body['canonical_source_token'])
            execution = next(x for x in value['candidates'] if x['execution_token'] == body['execution_token'])
            price = next((x for x in value['candidates'] if x['price_token'] == body['price_token']), {})
            value.update(preview_sha256='5' * 64, preview={
                'logical_id': canonical['raw_id'], 'canonical_identity': canonical['identity'],
                'supersedes_decision_id': '6' * 64 if self.wrong_preview else body['supersedes_decision_id'],
                'roles': {'execution_raw_id': execution['raw_id'], 'execution_token': body['execution_token'],
                          'price_raw_id': price.get('raw_id'), 'price_token': body['price_token'],
                          'documents_raw_id': body['documents_raw_id']},
                'selected_summary': {'price': price, 'execution': execution,
                                     'documents': {'raw_id': body['documents_raw_id']}}})
        elif path.endswith('correct-sources'):
            value = {'action': 'correct_sources', 'revision': 5, 'event_id': '7' * 64,
                     'superseded_decision_id': '8' * 64 if self.wrong_success else body['supersedes_decision_id']}
            if not self.wrong_success:
                self.base.data['rows'][0]['source_correction']['warning'] = False
                self.base.data['rows'][0]['source_correction']['decision_id'] = '7' * 64
                self.base.data['rows'][0]['source_correction']['role_freshness'] = {'execution': True, 'price': True}
                self.saved = True
                self.inventory['revision'] = 5
                self.inventory['active_source_correction']['decision_id'] = '7' * 64
                self.inventory['active_source_correction']['canonical_source_token'] = body['canonical_source_token']
                self.inventory['active_source_correction']['canonical_identity'] = next(
                    x['identity'] for x in self.inventory['source_versions']
                    if x['source_token'] == body['canonical_source_token'])
                self.inventory['active_source_correction']['roles'].update(
                    execution_raw_id=next(x['raw_id'] for x in self.inventory['candidates']
                                          if x['execution_token'] == body['execution_token']),
                    price_raw_id=next((x['raw_id'] for x in self.inventory['candidates']
                                      if x['price_token'] == body['price_token']), None)
                                      if body['price_token'] is not None else None,
                    execution_token=body['execution_token'], price_token=body['price_token'],
                    documents_raw_id=body['documents_raw_id'])
        return {'ok': True, 'pending': False, 'ticket': body['ticket'], 'source_correction': value}

    def __call__(self, route):
        path = urlparse(route.request.url).path
        body = route.request.post_data_json
        self.calls.append((path, copy.deepcopy(body)))
        if self.failure:
            status, text = self.failure
            return route.fulfill(status=status, json={'detail': text})
        if self.lose_save_reply and path.endswith('correct-sources'):
            self.lose_save_reply = False
            self.response(path, body)  # Server committed, but its response was lost.
            return route.abort('connectionfailed')
        if path.endswith(self.hold_path) and self.hold_path:
            self.held.append((route, path, body))
            return
        route.fulfill(json=self.response(path, body))

    def count(self, operation):
        return sum(path.endswith(operation) for path, _ in self.calls)

    def release(self):
        for route, path, body in self.held:
            route.fulfill(json=self.response(path, body))
        self.held.clear()


def prepare(page, responses):
    source = SourceReplies(responses)
    page.route('**/monitor/contracts/identity/**', source)
    page.locator('#cut').fill(source.inventory['cut'])
    page.locator('#contractsTab').click()
    page.locator('[data-contract-source-review]').first.click()
    expect(page.locator('[data-source-choice="identity"]')).to_be_visible()
    return source


@pytest.mark.parametrize('width', [390, 1440])
def test_actual_review_has_no_save_until_explicit_checked_confirmation_and_refreshes_once(width):
    with browser_page(width) as (page, responses, errors):
        source = prepare(page, responses)
        before = page.evaluate('JSON.stringify(contractRegister)')
        expect(page.locator('#contractSourceReview')).to_contain_text('Основание прежнего подтверждения цены проверить не удалось')
        expect(page.locator('#contractSourceReview')).to_contain_text('750\u00a0000 ₽')
        expect(page.locator('#contractSourceReview')).to_contain_text('Заказчик: Заказчик')
        expect(page.locator('#contractSourceReview')).to_contain_text('Подрядчик: Подрядчик Учебный проект')
        assert source.count('correct-sources') == 0
        page.locator('#contractSourceReviewPreview').click()
        expect(page.locator('#contractSourceReviewSave')).to_be_disabled()
        assert source.count('correction-preview') == 1 and source.count('correct-sources') == 0
        assert page.evaluate('JSON.stringify(contractRegister)') == before
        page.locator('#contractSourceReviewNote').fill('Сверены условия договора и ведомость.')
        expect(page.locator('#contractSourceReviewSave')).to_be_disabled()
        page.locator('#contractSourceReviewChecked').check()
        expect(page.locator('#contractSourceReviewSave')).to_be_enabled()
        source.hold_path = 'correct-sources'
        page.evaluate("const b=document.getElementById('contractSourceReviewSave');b.click();b.click()")
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text('Сохраняю')
        assert source.count('correct-sources') == 1
        assert page.evaluate('JSON.stringify(contractRegister)') == before
        source.release()
        expect(page.locator('#contractDialog')).not_to_be_visible()
        expect(page.locator('#contractsMsg')).to_be_visible()
        expect(page.locator('#contractsMsg')).to_contain_text('Подтверждение источников сохранено')
        body = next(body for path, body in source.calls if path.endswith('correct-sources'))
        assert body['supersedes_decision_id'] == DECISION and body['expected_revision'] == 3
        assert body['preview_sha256'] == '5' * 64
        assert set(body['source_tokens']) == {IDENTITY, '4' * 64}
        assert source.count('correction-inventory') == 2  # Fresh readback after the write.
        assert not {'actor', 'amount', 'selected_values', 'source_policy'} & body.keys()
        assert page.locator('#contractsRows img').count() == 0 and not errors


def test_partial_choices_survive_and_explicit_unknown_price_is_not_zero_or_automatic():
    with browser_page() as (page, responses, errors):
        source = prepare(page, responses)
        page.locator('[data-source-choice="identity"]').select_option('')
        page.locator('[data-source-choice="price"]').select_option('__none__')
        assert page.locator('[data-source-choice="execution"]').input_value() == EXECUTION
        assert page.locator('[data-source-choice="documents"]').input_value() == OTHER
        page.locator('#contractSourceReviewPreview').click()
        assert source.count('correction-preview') == 0
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text('Выберите источники')
        page.locator('[data-source-choice="identity"]').select_option(IDENTITY)
        page.locator('#contractSourceReviewPreview').click()
        expect(page.locator('#contractSourceReviewSave')).to_be_disabled()
        body = next(body for path, body in source.calls if path.endswith('correction-preview'))
        assert body['price_token'] is None
        expect(page.locator('#contractSourceReview')).to_contain_text('Общая цена не выбирается')
        assert source.count('correct-sources') == 0 and not errors


def test_changing_choice_invalidates_review_and_missing_old_canonical_is_not_guessed():
    with browser_page() as (page, responses, errors):
        source = prepare(page, responses)
        page.locator('#contractSourceReviewPreview').click()
        expect(page.locator('#contractSourceReviewSave')).to_be_visible()
        page.locator('#contractSourceReviewNote').fill('Сверено.')
        page.locator('#contractSourceReviewChecked').check()
        page.locator('[data-source-choice="documents"]').select_option(CONTRACT)
        expect(page.locator('#contractSourceReviewSave')).to_have_count(0)
        source.inventory['active_source_correction']['canonical_source_token'] = '9' * 64
        page.locator('[data-source-review-reload]').click()
        expect(page.locator('[data-source-choice="identity"]')).to_have_value('')
        assert source.count('correct-sources') == 0 and not errors


@pytest.mark.parametrize('phase', ['correction-inventory', 'correction-preview', 'correct-sources'])
def test_late_response_cannot_enter_another_project_or_write_without_current_click(phase):
    with browser_page() as (page, responses, errors):
        source = SourceReplies(responses)
        page.route('**/monitor/contracts/identity/**', source)
        page.locator('#cut').fill(source.inventory['cut'])
        source.hold_path = phase
        page.locator('#contractsTab').click()
        page.locator('[data-contract-source-review]').first.click()
        if phase != 'correction-inventory':
            expect(page.locator('[data-source-choice="identity"]')).to_be_visible()
            page.locator('#contractSourceReviewPreview').click()
        if phase == 'correct-sources':
            expect(page.locator('#contractSourceReviewSave')).to_be_visible()
            page.locator('#contractSourceReviewNote').fill('Проверено.')
            page.locator('#contractSourceReviewChecked').check()
            page.locator('#contractSourceReviewSave').click()
        expect(page.locator('#contractSourceReviewMsg')).to_be_visible()
        # A modal makes the background project field inert. Simulate an
        # external context update through its actual input event handler.
        page.locator('#project').evaluate("e=>{e.value='Другой проект';e.dispatchEvent(new Event('input',{bubbles:true}))}")
        source.release()
        expect(page.locator('#contractSourceReview')).to_have_count(0)
        expect(page.locator('#contractDialog')).not_to_be_visible()
        assert page.locator('#contractsRows').inner_text() == ''
        assert source.count('correct-sources') == (1 if phase == 'correct-sources' else 0)
        assert not errors


def test_mismatched_preview_and_rejected_auth_cannot_offer_a_save():
    with browser_page() as (page, responses, errors):
        source = prepare(page, responses)
        source.wrong_preview = True
        page.locator('#contractSourceReviewPreview').click()
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text('другим данным')
        expect(page.locator('#contractSourceReviewSave')).to_have_count(0)
        source.failure = (403, 'Нужен ключ администратора')
        page.locator('[data-source-review-reload]').click()
        expect(page.locator('#privateArea')).not_to_be_visible()
        expect(page.locator('#contractSourceReview')).to_have_count(0)
        assert source.count('correct-sources') == 0 and not errors


def test_visible_unknown_save_outcome_requires_a_new_review_not_a_second_write():
    with browser_page() as (page, responses, errors):
        source = prepare(page, responses)
        page.locator('#contractSourceReviewPreview').click()
        page.locator('#contractSourceReviewNote').fill('Проверено.')
        page.locator('#contractSourceReviewChecked').check()
        source.wrong_success = True
        page.locator('#contractSourceReviewSave').click()
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text('Не получено подтверждение сохранения')
        expect(page.locator('#contractSourceReviewSave')).to_have_count(0)
        assert source.count('correct-sources') == 1 and not errors


@pytest.mark.parametrize('change', ['event', 'price', 'bindings'])
def test_readback_must_confirm_current_native_sources_before_success(change):
    with browser_page() as (page, responses, errors):
        source = prepare(page, responses)
        source.wrong_readback = change == 'event'
        source.changed_after_save = change if change != 'event' else ''
        page.locator('#contractSourceReviewPreview').click()
        page.locator('#contractSourceReviewNote').fill('Документы и условия проверены.')
        page.locator('#contractSourceReviewChecked').check()
        page.locator('#contractSourceReviewSave').click()
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text(
            'пока не найдено' if change == 'event' else 'источники уже изменились')
        expect(page.locator('#contractSourceReviewSave')).to_have_count(0)
        assert source.count('correct-sources') == 1
        assert source.count('correction-inventory') == 2
        assert page.locator('#contractsMsg').get_attribute('data-source-review-saved') is None
        assert not errors


def test_inventory_from_another_cut_never_offers_confirmation():
    with browser_page() as (page, responses, errors):
        source = SourceReplies(responses)
        page.route('**/monitor/contracts/identity/**', source)
        page.locator('#cut').fill('2026-11-07')
        page.locator('#contractsTab').click()
        page.locator('[data-contract-source-review]').first.click()
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text('другие источники')
        expect(page.locator('#contractSourceReviewSave')).to_have_count(0)
        assert source.count('correct-sources') == 0 and not errors


def test_current_inventory_drift_does_not_repeat_old_execution_confirmation():
    with browser_page() as (page, responses, errors):
        source = SourceReplies(responses)
        source.inventory['candidates'][0]['execution_token'] = '9' * 64
        page.route('**/monitor/contracts/identity/**', source)
        page.locator('#cut').fill(source.inventory['cut'])
        page.locator('#contractsTab').click()
        page.locator('[data-contract-source-review]').first.click()
        expect(page.locator('[data-source-choice="execution"]')).to_have_value('9' * 64)
        expect(page.locator('#contractSourceReview')).not_to_contain_text('Выполнение остаётся подтверждённым')
        assert source.count('correct-sources') == 0 and not errors


def test_committed_lost_reply_recovers_through_fresh_register_without_a_second_write():
    with browser_page() as (page, responses, errors):
        source = prepare(page, responses)
        page.locator('#contractSourceReviewPreview').click()
        page.locator('#contractSourceReviewNote').fill('Документы проверены.')
        page.locator('#contractSourceReviewChecked').check()
        source.lose_save_reply = True
        page.locator('#contractSourceReviewSave').click()
        expect(page.locator('#contractSourceReviewMsg')).to_contain_text('могло сохраниться')
        expect(page.locator('#contractSourceReviewSave')).to_have_count(0)
        assert source.count('correct-sources') == 1
        page.locator('[data-source-review-reload]').click()
        expect(page.locator('[data-source-review-register]')).to_be_visible()
        expect(page.locator('#contractSourceReviewPreview')).to_have_count(0)
        page.locator('[data-source-review-register]').click()
        expect(page.locator('#contractDialog')).not_to_be_visible()
        page.locator('.contract-open').click()
        page.locator('[data-contract-source-review]').first.click()
        expect(page.locator('[data-source-choice="identity"]')).to_be_visible()
        page.locator('#contractSourceReviewPreview').click()
        expect(page.locator('#contractSourceReviewSave')).to_be_disabled()
        body = next(body for path, body in reversed(source.calls) if path.endswith('correction-preview'))
        assert body['supersedes_decision_id'] == '7' * 64
        assert source.count('correct-sources') == 1 and not errors


def test_review_action_names_only_the_stale_role_and_price_is_not_final():
    with browser_page(390) as (page, responses, errors):
        source = SourceReplies(responses)
        page.route('**/monitor/contracts/identity/**', source)
        page.locator('#cut').fill(source.inventory['cut'])
        page.locator('#contractsTab').click()
        action = page.locator('[data-contract-source-review]').first
        expect(action).to_have_text('Сверить цену')
        labels = page.evaluate("""() => {
          const host=document.createElement('div');
          function label(price,execution){
            const r={id:'a',source_correction:{role_freshness:{price,execution}}};
            host.innerHTML=contractSourceReviewButton(r);
            return host.textContent;
          }
          const r={id:'a',amount:500,source_correction:{role_freshness:{price:false,execution:true}}};
          const d={price:{amount:600,history:[{}],source:{label:'ДС №2 <test>'}}};
          host.innerHTML=contractCardSummary(r,d);
          const pill=host.querySelector('[data-label="Сумма договора"]');
          return [pill.textContent,!!pill.querySelector('test'),label(true,false),label(false,false),label(true,true)];
        }""")
        assert 'Цена требует сверки' in labels[0] and 'ДС №2 <test>' in labels[0]
        assert '600' in labels[0] and '500' not in labels[0]
        assert labels[1:] == [False, 'Сверить выполнение', 'Сверить цену и выполнение', 'Проверить подтверждение']
        action.click()
        expect(page.locator('[data-source-choice="price"]')).to_be_visible()
        assert source.count('correct-sources') == 0
        assert not errors
