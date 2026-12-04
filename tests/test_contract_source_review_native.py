"""The real Monitor uses the real private API and temporary native journals."""
import base64
import hashlib
import time
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

import main
import developaid_contract_document_delivery as delivery
import developaid_contract_identity_store as journal
import developaid_monitor_contracts as contracts
from test_contract_source_correction import pair, confirm, PROJECT, CUT
from test_monitor_cumulative_controls import browser_page, KEY
from test_contract_deadline_follows_its_agreements import _pdf
from test_contract_documents_are_read_from_their_tables import estimate_pdf
from test_contract_price_reader_provenance import approved_price


def native_result(client, path, body):
    response = client.post(path, json=body)
    assert response.status_code in {200, 202}, response.text
    result = response.json()
    for _ in range(1000):
        if response.status_code != 202:
            return result
        response = client.post('/monitor/contracts/result', json={
            'key': KEY, 'session': '', 'ticket': result['ticket']})
        assert response.status_code in {200, 202}, response.text
        result = response.json()
        if response.status_code == 202:
            time.sleep(.005)
    raise AssertionError('The temporary native document job did not finish')


def legacy_price(pair, monkeypatch):
    import developaid_contract_files as files
    import developaid_contract_documents as documents
    folder, sha, _, _, _, state = approved_price(pair, monkeypatch, 13)
    record = files._stored(folder/(sha+'.json'))
    record['reader'] = documents.READER_VERSION
    files._json(folder/(sha+'.json'), record)
    return state


def uploaded_pdf_pair():
    agreement = _pdf('Дополнительное соглашение № 1 от 10.11.2026',
                     'к Договору подряда № SOURCE-B от 01.01.2026',
                     '3.1. Цена Договора составляет 1 800 рублей, в том числе НДС 22%.')
    estimate = estimate_pdf(
        first=[('1', 'Монтаж', 'м2', '1,00', '600,00', '1 200,00', '1 800,00',
                '600,00', '1 200,00', '1 800,00')],
        second=[('', 'ВСЕГО с учетом НДС, руб.:', '', '', '', '', '',
                 '600,00', '1 200,00', '1 800,00')], stamp=False,
        title=('Приложение № 1 к Дополнительному соглашению № 1 от 10.11.2026',
               'к Договору подряда № SOURCE-B от 01.01.2026', 'Расчёт договорной стоимости'))
    return agreement, estimate


@pytest.mark.parametrize('width', [390, 1440])
def test_actual_page_confirms_once_and_reads_new_decision_from_native_api(pair, monkeypatch, width):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '')
    initial = legacy_price(pair, monkeypatch)
    prior = initial['active'][0]
    original = (pair['root']/journal.LOG).read_bytes()
    api = TestClient(main.core.app)
    calls = []
    native_card_replies = []

    def native(route):
        path = urlparse(route.request.url).path
        body = route.request.post_data_json
        calls.append((path, body))
        response = api.post(path, json=body)
        if path.startswith('/monitor/contracts/card-v1/'):
            # These are genuine ASGI admission/part bytes, not DISPLAY fixture JSON.
            native_card_replies.append((path, body, response.status_code, response.json()))
        route.fulfill(status=response.status_code, body=response.content,
                      headers={'content-type': 'application/json', 'cache-control': 'private, no-store'})

    with browser_page(width) as (page, responses, errors):
        page.route('**/monitor/contracts/identity/**', native)
        for path in ['build', 'result-part', 'result', 'documents', 'document-upload']:
            page.route('**/monitor/contracts/'+path, native)
        # Register last, directly: the synthetic legacy DISPLAY adapter must not
        # wrap or manufacture replies for this test's real native API transport.
        page.card_protocol_fixture.original_route('**/monitor/contracts/card-v1/**', native)
        page.locator('#project').fill(PROJECT)
        page.locator('#cut').fill(CUT)
        page.locator('#contractsTab').click()
        expect(page.locator('#contractsRows tr[data-contract-id]')).to_have_count(1)
        page.locator('.contract-open').click()
        for filename, pdf in zip(['Agreement.pdf', 'Estimate.pdf'], uploaded_pdf_pair()):
            page.locator('#contractDocumentFile').set_input_files({
                'name': filename, 'mimeType': 'application/pdf', 'buffer': pdf})
            page.locator('#contractDocumentUpload').click()
            page.wait_for_function('sha=>contractDocumentsState.list.some(x=>x.sha256===sha)',
                                   arg=hashlib.sha256(pdf).hexdigest())
            expect(page.locator('#contractDocumentsMsg')).to_contain_text('сохранён')
            expect(page.locator('#contractDocumentsMsg')).to_contain_text('Источник цены требует проверки')
        assert journal.load(PROJECT) == initial
        page.locator('#contractDialog [data-contract-source-review]').click()
        expect(page.locator('[data-source-choice="identity"]')).to_be_visible()
        price = page.locator('.source-review-comparison').filter(has_text='Цена договора')
        expect(price).to_contain_text('2\u00a0000 ₽')
        expect(price).to_contain_text('1\u00a0800 ₽')
        assert (pair['root']/journal.LOG).read_bytes() == original
        page.locator('#contractSourceReviewPreview').click()
        expect(page.locator('#contractSourceReviewSave')).to_be_disabled()
        assert (pair['root']/journal.LOG).read_bytes() == original
        page.locator('#contractSourceReviewNote').fill('Документы и накопительная проверены повторно.')
        page.locator('#contractSourceReviewChecked').check()
        page.locator('#contractSourceReviewSave').click()
        expect(page.locator('#contractDialog')).not_to_be_visible(timeout=15000)
        expect(page.locator('#contractsMsg')).to_have_attribute('data-source-review-saved', 'true', timeout=15000)
        expect(page.locator('#contractsMsg')).to_be_visible()
        expect(page.locator('#contractsMsg')).to_contain_text('Подтверждение источников сохранено')
        saved = journal.load(PROJECT)
        assert saved['revision'] == 3 and len(saved['active']) == 1
        assert saved['active'][0]['event_id'] != prior['event_id']
        assert (pair['root']/journal.LOG).read_bytes().startswith(original)
        shown = page.evaluate('contractRegister.rows[0].source_correction.decision_id')
        assert shown == saved['active'][0]['event_id']
        row, = contracts.build(PROJECT, CUT, include_history=False)['rows']
        assert row['source_correction']['fresh'] is True and row['amount'] == 1800
        assert row['completed'] == 400
        assert sum(path.endswith('/correct-sources') for path, _ in calls) == 1
        assert sum(path.endswith('/correction-inventory') for path, _ in calls) == 2
        admissions = [(path, body, status, reply) for path, body, status, reply in native_card_replies
                      if not path.endswith('/result-part')]
        assert [path.rsplit('/', 1)[-1] for path, _, _, _ in admissions] == [
            'documents', 'document-upload', 'document-upload']
        assert all(status in {200, 202} and reply['ticket'] == body['ticket']
                   for _, body, status, reply in admissions)
        admission_tickets = {body['ticket'] for _, body, _, _ in admissions}
        assert len(admission_tickets) == 3
        parts = [(body, status, reply) for path, body, status, reply in native_card_replies
                 if path.endswith('/result-part')]
        assert {body['ticket'] for body, _, _ in parts} == admission_tickets
        complete_parts = [(body, reply['result_part']) for body, status, reply in parts if status == 200]
        assert {body['ticket'] for body, _ in complete_parts if body['offset'] == 0} == admission_tickets
        assert all(part['offset'] == body['offset'] and part['purpose'] == delivery.PURPOSE
                   for body, part in complete_parts)
        assert not page.card_protocol_fixture.results  # no synthetic card/result repair
        assert not any(path in {'/monitor/contracts/documents', '/monitor/contracts/document-upload'}
                       for path, _ in calls)
        assert not errors
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_two_manual_pdf_uploads_chain_new_guard_even_when_price_is_stale(pair, monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '')
    # Reproduce an already-overwritten legacy parse without manufacturing the
    # historical witness that the real price-continuity gate requires.
    state = legacy_price(pair, monkeypatch)
    view = contracts.build(PROJECT, CUT, include_history=False)
    row, = view['rows']
    selected = row['source_correction']
    assert selected['role_freshness']['price'] is False
    base = dict(key=KEY, session='', project=PROJECT, cut=CUT, view='operational',
                logical_contract_id=row['id'], contract_id=selected['roles']['documents_raw_id'],
                correction_id=selected['decision_id'])
    first_pdf, second_pdf = uploaded_pdf_pair()
    api = TestClient(main.core.app)
    first = native_result(api, '/monitor/contracts/document-upload', {
        **base, 'correction_guard': selected['read_guard'], 'filename': 'Agreement.pdf',
        'content_base64': base64.b64encode(first_pdf).decode()})
    assert first['ok'] and first['document']['sha256'] == hashlib.sha256(first_pdf).hexdigest()
    next_guard = first['source_correction']['read_guard']
    assert next_guard != selected['read_guard']
    assert first['source_correction']['role_freshness']['price'] is False
    second_body = dict(base, filename='Estimate.pdf',
                       content_base64=base64.b64encode(second_pdf).decode())
    stale = native_result(api, '/monitor/contracts/document-upload', {
        **second_body, 'correction_guard': selected['read_guard']})
    assert stale['ok'] is False and 'отличаются' in stale['detail']
    second = native_result(api, '/monitor/contracts/document-upload', {
        **second_body, 'correction_guard': next_guard})
    assert second['ok'] and second['document']['sha256'] == hashlib.sha256(second_pdf).hexdigest()
    assert second['source_correction']['read_guard'] != next_guard
    assert {hashlib.sha256(first_pdf).hexdigest(), hashlib.sha256(second_pdf).hexdigest()} <= {
        item['sha256'] for item in second['documents']}
    assert journal.load(PROJECT)['revision'] == 1  # Upload never re-confirms the price.
    assert journal.load(PROJECT) == state
