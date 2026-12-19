"""Actual PAGE intake controls for fictional spreadsheet acts."""
import base64
from urllib.parse import urlparse

import pytest

from test_monitor_cumulative_controls import browser_page
from test_contract_card_shows_its_documents import listing, _serve, _open  # noqa: F401


@pytest.mark.parametrize('width', [390, 1440])
def test_ks2_spreadsheet_catalog_entry_can_be_selected_staged_and_explicitly_applied(width):
    from playwright.sync_api import expect
    entry = dict(id='b'*64, sha256='c'*64, filename='Учебный КС-2.xlsx', family='ks2',
                 status='new', locations=[dict(role='Экономист', party='Учебный подрядчик',
                     contract='A-12', path='/Учебный подрядчик/A-12/КС-2/Акт.xlsx')])
    with browser_page(width) as (page, _, errors):
        calls = []
        def handle(route):
            body = route.request.post_data_json
            path = urlparse(route.request.url).path
            calls.append((path, body))
            if path.endswith('/scan'):
                value = dict(revision='a'*64, entries=[entry], issues=[],
                    missing_previous_files=[], notice='Каталог проверен')
            elif path.endswith('/stage'):
                assert body['item_ids'] == ['b'*64]
                value = dict(stage_token='d'*64, entries=[{**entry, 'status':'ready'}],
                             notice='КС-2 проверен')
            else:
                assert body['stage_token'] == 'd'*64
                assert body['taken_at'] == ''  # KS2 carries its own reporting period.
                value = dict(entries=[{**entry, 'status':'imported'}], review=[],
                             notice='КС-2 передан в карточку')
            route.fulfill(json=dict(pending=False, ok=True, disk_source=value))
        page.route('**/monitor/contracts/disk/**', handle)
        page.locator('#dataTab').click()
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/ks2-fixture')
        page.locator('#contractDiskScan').click()
        expect(page.locator('.contract-disk-choice')).to_have_count(1)
        page.locator('#contractDiskFamily').select_option('ks2')
        expect(page.locator('.contract-disk-row')).to_have_count(1)
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskApply')).to_be_enabled()
        assert len(calls) == 2  # Nothing is applied without the explicit click.
        page.locator('#contractDiskDate').fill('')
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskMsg')).to_have_text('КС-2 передан в карточку')
        assert len(calls) == 3 and errors == []
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')


@pytest.mark.parametrize('width', [390, 1440])
def test_spreadsheet_upload_uses_only_the_ks2_control_and_preserves_file_bytes(listing, width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        calls = []
        _serve(page, listing, calls)
        _open(page)
        assert '.xlsx' in page.locator('#contractKs2File').get_attribute('accept')
        assert '.xlsx' not in page.locator('#contractDocumentFile').get_attribute('accept')
        for extension in ('xls', 'xlsx'):
            raw = b'synthetic-spreadsheet-transport-'+extension.encode()
            before = len(calls)
            page.locator('#contractKs2File').set_input_files(
                {'name':'Учебный акт.'+extension, 'mimeType':'application/octet-stream', 'buffer':raw})
            expect(page.locator('#contractDocumentsMsg')).to_have_text('Документ прочитан и сохранён.')
            assert len(calls) == before+1
            operation, body = calls[-1]
            assert operation == 'document-upload'
            assert body['filename'] == 'Учебный акт.'+extension
            assert base64.b64decode(body['content_base64']) == raw
        before = len(calls)
        page.locator('#contractDocumentFile').set_input_files(
            {'name':'РДС.xlsx', 'mimeType':'application/octet-stream', 'buffer':b'fictional'})
        page.locator('#contractDocumentUpload').click()
        expect(page.locator('#contractDocumentsMsg')).to_have_text('Выберите PDF договора или дополнительного соглашения.')
        assert len(calls) == before and errors == []
