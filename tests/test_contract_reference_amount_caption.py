"""Synthetic source/reference captions on the actual Monitor PAGE/card renderer."""
import copy

import pytest
from playwright.sync_api import expect

from tests.contract_card_transport_fixture import partial_display_card
from tests.test_monitor_cumulative_controls import CONTRACT, browser_page


CASES = {
    'reference_unknown': ('unspecified', None, None, 'closing_summary', None,
                          'Справочная сумма по сводной', '1 000 000 ₽', 'НДС не указан'),
    'reference_with_vat': ('with_vat', None, None, 'closing_summary', None,
                           'Справочная сумма по сводной', '1 000 000 ₽', 'с НДС'),
    'reference_without_vat': ('without_vat', None, None, 'closing_summary', None,
                              'Справочная сумма по сводной', '1 000 000 ₽', 'без НДС'),
    'reference_conflicting_vat': ('conflicting', None, None, 'closing_summary', None,
                                  'Справочная сумма по сводной', '1 000 000 ₽', 'Основание НДС противоречиво'),
    'reference_by_progress_origin': ('unspecified', None, None, 'cumulative', 'dated_closing_summary',
                                     'Справочная сумма по сводной', '1 000 000 ₽', 'НДС не указан'),
    'row_document_history': ('with_vat', {'state':'known','history':[{'amount':1_000_000}]}, None,
                             'closing_summary', None, 'Полная цена договора', '1 000 000 ₽', None),
    'document_price_override': ('unspecified', None,
                                {'state':'known','amount':2_000_000,'history':[{'amount':2_000_000}]},
                                'closing_summary', None, 'Полная цена договора', '2 000 000 ₽', None),
    'document_price_conflict': ('unspecified', None,
                                {'state':'conflicting','amount':None,'history':[{'amount':2_000_000},{'amount':3_000_000}]},
                                'closing_summary', None, 'Полная цена договора', 'Не подтверждена', None),
}


@pytest.mark.parametrize('width,case', [(390,name) for name in CASES]+
                         [(1440,'reference_unknown'),(1440,'document_price_override')])
def test_reference_caption_respects_document_price_priority_and_vat(width,case):
    basis,row_price,document_price,kind,origin,label,value,caption = CASES[case]
    with browser_page(width) as (page,responses,errors):
        row = responses.data['rows'][0]
        row.update(source_kind=kind,amount=1_000_000,amount_basis=basis,
                   completed=250_000,remaining=750_000,completion_ratio=.25,physical_items=[])
        row.pop('amount_documents',None)
        row.pop('progress',None)
        if row_price is not None:
            row['amount_documents'] = copy.deepcopy(row_price)
        if origin is not None:
            row['progress'] = {'origin':origin}
        responses.data['rows'] = [row]
        original_register = copy.deepcopy(responses.data)
        card = partial_display_card({'ok':True,**({'price':copy.deepcopy(document_price)} if document_price is not None else {})},
                                    expected_contract_id=CONTRACT)
        original_card = copy.deepcopy(card)
        page.route('**/monitor/contracts/documents',lambda route:route.fulfill(json=card))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        # Await the real native card transport/body and the renderer update;
        # the initial register-only rendering must not mask document priority.
        page.wait_for_function("id=>contractDocumentsState.id===id&&contractDocumentsState.deliveryMode===CONTRACT_CARD_DELIVERY.mode",arg=CONTRACT)
        pill = page.locator('#contractCardSummary [data-label="Сумма договора"]')
        expect(pill).to_be_visible()
        shown_label = pill.locator(':scope > .contract-card-pill-label').inner_text()
        shown_value = pill.locator(':scope > .contract-card-pill-value').inner_text().replace('\xa0',' ')
        captions = pill.locator(':scope > .contract-sub').all_text_contents()
        snapshot = {'case':case,'label':shown_label,'value':shown_value,'captions':captions}
        assert shown_label == label, snapshot
        assert shown_value == value, snapshot
        assert captions == ([] if caption is None else [caption]), snapshot
        assert page.evaluate("id=>{const r=contractById(id);return {amount:r.amount,amount_basis:r.amount_basis,completed:r.completed,remaining:r.remaining}}",CONTRACT) == {
            'amount':1_000_000,'amount_basis':basis,'completed':250_000,'remaining':750_000}
        assert responses.data == original_register and card == original_card
        assert not errors and page.evaluate('document.documentElement.scrollWidth<=innerWidth')
