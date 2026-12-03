"""Unpriced source items remain visible; they never become plan/fact or price."""
import copy
import io

import pytest
from openpyxl import load_workbook
from playwright.sync_api import expect

import developaid_contract_comparison_export as export
import developaid_contract_gpr_export as gpr_export
import developaid_contract_rds as rds
from tests.contract_card_transport_fixture import partial_display_card
from tests.contract_rds_fixtures import native_card, PROJECT, CUT, CONTRACT
from tests.test_contract_comparison_export_ui import _full_card
from tests.test_monitor_cumulative_controls import browser_page

SHA = 'a' * 64
NOTICE = ('Количество из исходного документа. Само по себе оно не подтверждает выполнение '
          'и не задаёт план на дату')


def source_item(before, *, number='3.1', name='Исходная запись без цены', page=25):
    return {'before_position': before, 'number': number, 'name': name, 'unit': 'компл.',
            'quantity': 1, 'page': page, 'source_only_unknown': True,
            'source_cost_cells': ['-', '-', '-', '', '-', '-'],
            'unknown_reason': 'Цена и стоимость в источнике не указаны числом.'}


def card_with_items(*, composite=False):
    cached = native_card()
    estimate = cached['documents'][0]['estimates'][0]
    estimate['annex'] = '1'
    estimate['pages'] = [24, 25]
    estimate['structure'] = [
        {'before_position': 0, 'number': '3', 'name': 'Заголовок раздела'},
        source_item(0),
        {'before_position': 1, 'number': '3', 'name': 'Другой раздел с повторным номером'},
        source_item(2, name='Последняя исходная запись без цены', page=31),
    ]
    if composite:
        # Native source index2 becomes composition view index0. Citation must
        # retain the existing original source index, not substitute view0.
        cached['documents'][0]['estimates'] = [{'positions': []}, {'positions': []}, estimate]
        current = next(item for item in cached['plan']['editions'] if item['in_force'])
        current['estimate_composition'] = {'state': 'known',
            'declaration_sha256': SHA, 'sources': [{'sha256': SHA, 'estimate_index': 2,
                'filename': 'Точное приложение.pdf', 'annex': '1'}]}
    return cached


def prepared(*, composite=False):
    cached = card_with_items(composite=composite)
    cached['rds_comparison'] = rds.build(cached)
    cached['comparison_export'] = export.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {})
    return cached


@pytest.mark.parametrize('composite', [False, True])
def test_source_item_lineage_is_presentation_only_and_keeps_original_source_index(composite):
    cached = card_with_items(composite=composite)
    before = copy.deepcopy(cached)
    compared = rds.build(cached)
    assert cached == before
    baseline = copy.deepcopy(cached)
    for document in baseline['documents']:
        for estimate in document.get('estimates') or []:
            estimate['structure'] = []
    assert compared['rows'] == rds.build(baseline)['rows']
    unknown = [h for h in compared['headings'] if h.get('source_only_unknown') is True]
    assert len(unknown) == 2
    assert [h['before_position'] for h in unknown] == [0, 2]
    for heading in unknown:
        assert heading['source_sha256'] == SHA
        assert heading['source_document']['sha256'] == SHA
        assert heading['source_document']['estimate_index'] == (2 if composite else 0)
        assert heading['source_document']['page'] == heading['page']
        assert heading['source_cost_cells'] == ['-', '-', '-', '', '-', '-']
        assert 'amount' not in heading and 'unit_price' not in heading
    assert all('source_document' not in h for h in compared['headings']
               if h.get('source_only_unknown') is not True)


@pytest.mark.parametrize('filename', ['comparison.xlsx', 'gpr.xlsx'])
def test_both_books_preserve_order_source_quantity_unknown_money_and_exact_citation(filename):
    cached = prepared(composite=True)
    cached = _full_card(cached, CONTRACT)
    before = copy.deepcopy(cached)
    if filename == 'comparison.xlsx':
        raw = export.workbook(cached['comparison_export'], cached['rds_comparison'],
                              cached['rds_comparison']['rows'])
    else:
        raw = gpr_export.workbook(cached['gpr_export'], cached)
    book = load_workbook(io.BytesIO(raw), data_only=False)
    sheet = book.active if filename == 'comparison.xlsx' else book['Выполнение']
    assert sheet['W6'].value == 'Количество по РДС'
    assert sheet['W6'].comment.text == NOTICE
    assert sheet.auto_filter.ref.endswith('W12')
    assert sheet.print_area.endswith('$W$12')
    assert [sheet.cell(row, 2).value for row in range(7, 13)] == [
        'Заголовок раздела', 'Исходная запись без цены', 'Кладка стен',
        'Другой раздел с повторным номером', 'Работа с нулевым фактом',
        'Последняя исходная запись без цены']
    cached_book = load_workbook(io.BytesIO(raw), data_only=True)
    values = cached_book.active if filename == 'comparison.xlsx' else cached_book['Выполнение']
    for row, page in [(8, 25), (12, 31)]:
        assert sheet.cell(row, 3).value == 'компл.'
        assert sheet.cell(row, 23).value == values.cell(row, 23).value == 1
        assert sheet.cell(row, 23).comment.text == NOTICE
        assert all(sheet.cell(row, c).value is None and values.cell(row, c).value is None
                   for c in range(4, 23))
        text = sheet.cell(row, 2).comment.text
        assert 'Цена и стоимость в источнике не указаны числом.' in text
        assert '["-", "-", "-", "", "-", "-"]' in text
        assert 'Источник позиции РДС: Точное приложение.pdf; SHA256: '+SHA in text
        assert '; страница '+str(page) in text and '; индекс расчёта в PDF 2;' in text
    # A real accepted zero stays numeric; no W values are assigned to priced
    # rows, headers, plan/fact columns or parent quantities.
    assert sheet.cell(11, 8).value == 0 and sheet.cell(11, 8).data_type == 'n'
    assert all(sheet.cell(row, 23).value is None for row in (7, 9, 10, 11))
    assert cached == before
    book.close(); cached_book.close()


def test_ordinary_priced_book_keeps_its_existing_22_columns():
    cached = native_card()
    raw = export.workbook(cached['comparison_export'], cached['rds_comparison'], cached['rds_comparison']['rows'])
    book = load_workbook(io.BytesIO(raw))
    assert book.active.max_column == 22
    assert book.active.auto_filter.ref == 'A6:V8'
    book.close()


@pytest.mark.parametrize('defect', ['missing', 'wrong_sha', 'duplicate', 'page_unknown'])
def test_unknown_lineage_is_explained_instead_of_substituted(defect):
    heading = prepared()['rds_comparison']['headings'][1]
    meta = {'source_documents': [{'sha256': SHA, 'title': 'Source.pdf'}]}
    if defect == 'missing': heading.pop('source_document')
    elif defect == 'wrong_sha': heading['source_document']['sha256'] = 'f' * 64
    elif defect == 'duplicate': meta['source_documents'] *= 2
    else: heading['source_document']['page'] = None
    before = copy.deepcopy((heading, meta))
    text = export._source_only_position_comment(meta, heading)
    if defect == 'page_unknown':
        assert '; страница не прочитана;' in text and '; страница 25;' not in text
    else:
        assert 'Источник позиции РДС:' not in text
        assert 'ссылка не подставлена' in text
    assert (heading, meta) == before


@pytest.mark.parametrize('width', [390, 1440])
def test_native_page_source_items_are_distinct_from_headers_and_priced_positions(width, tmp_path):
    cached = prepared()
    cached['documents'][0]['estimates'][0]['structure'][1]['name'] += ' <img src=x onerror="window.sourceItemXss=true">'
    dto = partial_display_card(_full_card(cached, CONTRACT), expected_contract_id=CONTRACT)
    before = copy.deepcopy(dto)
    with browser_page(width) as (page, responses, errors):
        responses.data['rows'][0]['id'] = CONTRACT
        page.route('**/monitor/contracts/documents', lambda route: route.fulfill(json=dto))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractDialogDocuments').click()
        source = page.locator(f'#contractDocuments [data-document-sha="{SHA}"]')
        source.locator(':scope > summary').click()
        part = source.locator('details.contract-document-level').filter(has=page.locator('summary', has_text='Расчёт договорной стоимости'))
        part.locator(':scope > summary').click()
        part.locator('details.contract-sources > summary', has_text='Позиции расчёта').click()
        table = part.locator('table.contract-table').first
        expect(table.locator('tbody tr')).to_have_count(6)
        assert table.locator('tbody tr').evaluate_all('(rs)=>rs.map(r=>r.dataset.rdsKind)') == [
            'heading', 'source-only-unknown', 'priced', 'heading', 'priced', 'source-only-unknown']
        unknown = table.locator('tr[data-rds-kind="source-only-unknown"]')
        expect(unknown).to_have_count(2)
        for row, source_page in [(unknown.nth(0), '25'), (unknown.nth(1), '31')]:
            expect(row).to_be_visible()
            expect(row.locator('td').nth(2)).to_have_text('компл.')
            expect(row.locator('td').nth(3)).to_have_text('1')
            expect(row.locator('td').nth(4)).to_contain_text('Не указана')
            expect(row).to_contain_text('Источник SHA-256: '+SHA+'; страница '+source_page)
            expect(row).to_contain_text('не подтверждает выполнение и не задаёт план на дату')
            assert row.get_attribute('data-rds-source-sha') == SHA
        assert unknown.locator('img').count() == 0
        assert page.evaluate('window.sourceItemXss||false') is False
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors, errors
        page.screenshot(path=str(tmp_path / f'unknown-source-items-{width}.png'))
    assert dto == before
