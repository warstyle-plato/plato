import hashlib
import json
import pytest
from playwright.sync_api import expect

from tests.test_contract_document_delivery_page import Delivery, card, opened, ready, browser_page
from developaid_contract_weekly_download import download, WeeklyProblem
import developaid_contract_weekly_scan_audit as grid
import developaid_contract_files as files
import developaid_monitor as monitor

SCAN = hashlib.sha256(b'chart').hexdigest()
EST = hashlib.sha256(b'estimate').hexdigest()


def example():
    dto = card()
    contract = dict(number='Example', date='2026-01-01')
    dto['documents'] = [
        dict(contract=contract, sha256=SCAN, filename='Chart.pdf', pages=1,
             scan=dict(card_number_found=True)),
        dict(contract=contract, sha256=EST, filename='Estimate.pdf', agreement=dict(date='2026-02-01'))]
    dto['scan_table_limitation'] = dict(code='TABLES_NOT_READ', count=1,
        sources=[dict(sha256=SCAN, filename='Chart.pdf')])
    dto['rds_comparison'].update(available=True, estimate_sha256=EST)
    dto['comparison_export'].update(scope='all_active_rds',available=True,
        source_documents=[dict(sha256=d['sha256']) for d in dto['documents']])
    return dto


def test_picker_posts_bound_row_tokens_and_selected_scan_only():
    delivery = Delivery(example())
    with browser_page(390) as (page, _, errors):
        page.locator('#cut').fill(delivery.value['comparison_export']['cut'])
        opened(page, delivery)
        ready(page)
        picker = page.locator('[data-weekly-picker]')
        picker.locator('summary').click()
        expect(picker.locator('button')).to_be_disabled()
        picker.locator('select').select_option(SCAN)
        picker.locator('button').click()
        expect(picker.locator('[role=status]')).to_contain_text('Synthetic export source check')
        (name, body), = delivery.exports
        assert name == 'comparison.xlsx' and body['weekly_scan'] == SCAN
        assert body['selected_tokens'] == delivery.value['comparison_export']['row_tokens']
        assert not errors


def test_download_checks_both_originals_again_after_generation(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path)
    dto = example()
    meta = dto['comparison_export']
    folder = files._directory(meta['project'],meta['contract_id'])
    folder.mkdir(parents=True)
    for digest, content in [(SCAN,b'chart'),(EST,b'estimate')]:
        (folder/(digest+'.json')).write_text(json.dumps(dict(sha256=digest)))
        (folder/(digest+'.pdf')).write_bytes(content)
    with pytest.raises(WeeklyProblem):
        download(meta,dto,'0'*64)
    with pytest.raises(WeeklyProblem):
        download(meta,dict(dto, source_correction={'id':'other'}),SCAN)

    def replace(*args, **kwargs):
        (folder/(EST+'.pdf')).write_bytes(b'changed')
        return grid.Workbook()
    monkeypatch.setattr(grid, 'audit', replace)
    with pytest.raises(WeeklyProblem, match='Оригиналы'):
        download(meta,dto,SCAN)
    assert (folder/(EST+'.pdf')).read_bytes()==b'changed'


def test_expired_scan_budget_stops_before_ocr():
    with pytest.raises(TimeoutError):
        grid._timeout(30, 0)
