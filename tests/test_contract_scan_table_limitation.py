"""Synthetic saved reads: scan-table limitations explain the card, never its money."""
import copy
import json

import pytest
from playwright.sync_api import expect

import developaid_contract_files as files
import developaid_contract_scan as scan
from tests.contract_card_transport_fixture import partial_display_card
from tests.test_contract_fact_dates_ks6_periods_by_acts import card, CONTRACT as FILE_CONTRACT, ROW  # noqa:F401
from tests.test_contract_scan_header_is_confirmed import ocr, scan_pdf, AGREEMENT  # noqa:F401
from tests.test_contract_scan_parts_are_a_view_group import synthetic_documents
from tests.test_monitor_cumulative_controls import browser_page, CONTRACT


def record(**extra):
    return {'sha256': 'a' * 64, 'filename': 'Synthetic scan.pdf', 'scan': {}, **extra}


@pytest.mark.parametrize('extra', [{}, {'scan': {'confirmed_at': '2026-01-01'}},
                                 {'scan': None}, {'schedule': None, 'estimates': []}])
def test_only_an_explicit_saved_warning_establishes_the_table_limitation(extra):
    source = record(**extra)
    assert files._scan_table_limitation([source]) is None
    source['warnings'] = [scan.TABLES_NOT_READ]
    before = copy.deepcopy(source)
    assert files._scan_table_limitation([source]) == {
        'code': 'TABLES_NOT_READ', 'count': 1, 'reason': scan.TABLES_UNAPPLIED,
        'sources': [{'sha256': source['sha256'], 'filename': source['filename']}]}
    assert source == before


def test_removed_records_and_similar_warning_text_are_not_current_evidence():
    assert files._scan_table_limitation([
        record(warnings=[scan.TABLES_NOT_READ], removed_at='2026-01-01'),
        record(warnings=['Таблицы могут отсутствовать.'], sha256='b' * 64),
    ]) is None


@pytest.mark.parametrize('warnings', [None, scan.TABLES_NOT_READ,
    'prefix ' + scan.TABLES_NOT_READ + ' suffix', {scan.TABLES_NOT_READ: False},
    (scan.TABLES_NOT_READ,), ['prefix ' + scan.TABLES_NOT_READ + ' suffix']])
def test_warning_container_and_item_must_be_an_actual_list_and_exact_warning(warnings):
    assert files._scan_table_limitation([record(warnings=warnings)]) is None


@pytest.mark.parametrize('sha,expected', [(int('1' * 64), False), ('1' * 64, True)])
def test_diagnostic_source_sha_must_be_a_canonical_string_not_a_numeric_lookalike(sha, expected):
    found = files._scan_table_limitation([record(warnings=[scan.TABLES_NOT_READ], sha256=sha)])
    if expected:
        assert found['sources'] == [{'sha256': sha, 'filename': 'Synthetic scan.pdf'}]
        assert isinstance(found['sources'][0]['sha256'], str)
    else:
        assert found is None


@pytest.mark.parametrize('warnings,expected', [
    (None, False), (scan.TABLES_NOT_READ, False),
    ('prefix ' + scan.TABLES_NOT_READ + ' suffix', False),
    ({scan.TABLES_NOT_READ: False}, False), ([scan.TABLES_NOT_READ], True),
    (['prefix ' + scan.TABLES_NOT_READ + ' suffix'], False),
])
def test_native_saved_json_is_diagnosed_before_warning_display_augmentation(card, warnings, expected):
    path = files._directory('Учебный', FILE_CONTRACT) / (card + '.json')
    before = files.listing('Учебный', FILE_CONTRACT, '2026-02-04')
    stored = json.loads(path.read_text())
    stored['warnings'] = warnings
    path.write_text(json.dumps(stored, ensure_ascii=False))
    # Real retained JSON -> _current/_all_records -> listing, not a helper,
    # reader or financial-result substitute. The display's old normalization
    # remains unchanged even when a mapping contains the exact warning key.
    listed = files.listing('Учебный', FILE_CONTRACT, '2026-02-04')
    assert json.loads(path.read_text())['warnings'] == warnings
    if expected:
        assert listed['scan_table_limitation']['sources'] == [{'sha256': card, 'filename': 'ДС4.pdf'}]
    else:
        assert listed['scan_table_limitation'] is None
    if isinstance(warnings, dict):
        shown = next(row for row in listed['documents'] if row['sha256'] == card)
        assert scan.TABLES_NOT_READ in shown['warnings']
    assert listed['plan'] == before['plan'] and listed['fact'] == before['fact']


def test_native_listing_keeps_text_plan_when_scan_header_is_confirmed_or_removed(card, ocr, monkeypatch):
    """All PDFs/headers here are generated synthetic fixtures, not owner data."""
    before = files.listing('Учебный', FILE_CONTRACT, '2026-02-04')
    ocr['pages'] = [AGREEMENT]
    sha = files.store('Учебный', ROW, 'Synthetic scanned agreement.pdf', scan_pdf())['sha256']
    # Listing consumes retained reads: neither a new parse nor OCR is needed.
    monkeypatch.setattr(files.documents, 'read', lambda *a, **k: pytest.fail('listing reparsed a source'))
    listed = files.listing('Учебный', FILE_CONTRACT, '2026-02-04')
    assert listed['scan_table_limitation']['sources'] == [{'sha256': sha, 'filename': 'Synthetic scanned agreement.pdf'}]
    assert listed['plan'] == before['plan'] and listed['fact'] == before['fact']
    confirmed = files.confirm_scan('Учебный', ROW, sha, 'agreement', {
        'contract_number': '12-ТСТ', 'contract_date': '2025-09-01',
        'agreement_number': 'б/н', 'agreement_date': '2026-02-01'}, '2026-02-04')
    assert confirmed['scan_table_limitation'] == listed['scan_table_limitation']
    assert confirmed['plan'] == before['plan'] and confirmed['fact'] == before['fact']
    removed = files.remove('Учебный', FILE_CONTRACT, sha, cut='2026-02-04')
    assert removed['scan_table_limitation'] is None
    assert removed['plan'] == before['plan'] and removed['fact'] == before['fact']


@pytest.mark.parametrize('width', [390, 1440])
def test_default_native_card_explains_scan_tables_and_keeps_money_and_grouping(width, tmp_path):
    documents = synthetic_documents()
    for document in documents:
        document['warnings'] = [scan.TABLES_NOT_READ]
    # Untrusted source labels and diagnostic text are escaped on both surfaces.
    documents[0]['filename'] = '<img src=x onerror="window.scanExplanationXss=true">.pdf'
    diagnostic = files._scan_table_limitation(documents)
    diagnostic['reason'] += ' <img src=x onerror="window.scanExplanationXss=true">'
    dto = partial_display_card({'ok': True, 'pending': False, 'documents': documents,
                               'scan_table_limitation': diagnostic}, expected_contract_id=CONTRACT)
    before = copy.deepcopy(dto)
    with browser_page(width) as (page, responses, errors):
        page.route('**/monitor/contracts/documents', lambda route: route.fulfill(json=dto))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        notice = page.locator('[data-scan-table-limitation]')
        expect(notice).to_be_visible()
        expect(notice.locator('p.contract-note')).to_be_in_viewport()
        expect(notice).to_contain_text('Таблицы сканов не включены в действующий расчёт: 27.')
        expect(notice).to_contain_text('Подтверждение номера и даты документа не принимает таблицы автоматически.')
        expect(notice).to_contain_text('Доступные текст и предложения полей показаны в документах отдельно для проверки источника.')
        expect(notice).to_contain_text('Прочитанные данные из других файлов продолжают использоваться.')
        assert not page.locator('#contractDocumentList').evaluate('(e)=>e.open')
        assert not notice.locator('details').evaluate('(e)=>e.open')
        expect(page.locator('[data-label="Сумма договора"] .contract-card-pill-value')).to_contain_text('1 000 000')
        expect(page.locator('.contract-card-execution')).to_contain_text('1 977 700')
        page.screenshot(path=str(tmp_path / f'scan-table-default-{width}.png'))
        notice.locator('summary').click()
        expect(notice).to_contain_text('SHA-256: ' + documents[0]['sha256'])
        expect(notice).to_contain_text(documents[0]['filename'])
        assert notice.locator('img').count() == 0
        assert page.evaluate('window.scanExplanationXss||false') is False
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.screenshot(path=str(tmp_path / f'scan-table-source-cites-{width}.png'))
        page.locator('[data-contract-scan-documents]').click()
        assert page.locator('#contractDocumentList').evaluate('(e)=>e.open')
        expect(page.locator('[data-scan-series]')).to_have_count(1)
        assert not page.locator('[data-scan-series]').evaluate('(e)=>e.open')
        page.locator('[data-scan-series] > summary').click()
        expect(page.locator('#contractDocuments [data-document-sha]')).to_have_count(27)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        page.screenshot(path=str(tmp_path / f'scan-table-documents-{width}.png'))
        assert not errors, errors
    assert dto == before


@pytest.mark.parametrize('width', [390, 1440])
def test_scan_presence_without_retained_warning_does_not_invent_default_diagnosis(width):
    documents = synthetic_documents()
    for document in documents:
        document['warnings'] = []
    dto = partial_display_card({'ok': True, 'pending': False, 'documents': documents,
                               'scan_table_limitation': files._scan_table_limitation(documents)},
                              expected_contract_id=CONTRACT)
    with browser_page(width) as (page, responses, errors):
        page.route('**/monitor/contracts/documents', lambda route: route.fulfill(json=dto))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractComparison[aria-busy="false"]').wait_for(state='attached')
        expect(page.locator('[data-scan-table-limitation]')).to_have_count(0)
        assert not errors, errors
