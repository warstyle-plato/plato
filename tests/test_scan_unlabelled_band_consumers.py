"""Owned continuation WORDs: physical bands remain separate from work fields."""
import copy
import io
import json

import pytest
from openpyxl import load_workbook

import developaid_contract_comparison_export as rds
import developaid_contract_gpr_export as gpr
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_quote_export as exports
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_review as review
from tests.test_scan_unlabelled_source_bands import continuation
from tests.test_contract_scan_source_quotes import source_card
from tests.contract_rds_fixtures import PROJECT, CUT, CONTRACT, native_card


def owned_card():
    observation, geometry = continuation()
    entry = candidate.construct(observation, geometry)
    record = {'sha256': 'a'*64, 'pages': 1, 'filename': 'OWNED.pdf', 'scan': {},
        'scan_source_quotes': [observation], 'scan_table_observations': [entry]}
    card = source_card(record)
    card['scan_table_observations'] = tables.visible_previews(card)
    return card, observation, entry


def test_public_reference_projection_retains_complete_proposal_and_checks_raw_geometry():
    card, word, entry = owned_card()
    before = copy.deepcopy(card['documents'])
    visible = tables.visible_previews(card)
    assert visible[0]['projection_schema'] == 'contract-scan-table-source-reference-v1'
    assert 'geometry' not in visible[0]
    assert visible[0]['proposal'] == entry['proposal']
    assert visible[0]['geometry_sha256'] == entry['geometry_sha256']
    assert visible[0]['geometry_cache_sha256'] == entry['geometry_cache_sha256']
    assert card['documents'] == before and entry['geometry']
    card['documents'][0]['scan_table_observations'][0]['geometry_cache_sha256'] = 'f'*64
    with pytest.raises(tables.TableProblem):
        tables.visible_previews(card)


def test_missing_geometry_is_still_absent_instead_of_a_stored_geometry_reference():
    observation, _ = continuation()
    entry = candidate.construct(observation, None)
    record = {'sha256': 'a'*64, 'pages': 1, 'scan': {},
        'scan_source_quotes': [observation], 'scan_table_observations': [entry]}
    visible = tables.previews([record])[0]
    assert visible['geometry'] is None and visible['geometry_sha256'] is None
    assert 'projection_schema' not in visible


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_both_books_keep_all_source_bands_words_and_typed_unknowns(variant):
    card, observation, entry = owned_card()
    meta = card['source_review_export'][variant]
    assert meta['available'] is True
    assert meta['scan_table_observations'][0]['proposal'] == entry['proposal']
    assert 'geometry' not in meta['scan_table_observations'][0]
    raw = (gpr.workbook(meta, card) if variant == 'gpr'
        else rds.workbook(meta, card['rds_comparison'], []))
    book = load_workbook(io.BytesIO(raw))
    sheet = book[review.TITLE]
    expected = {word['id']: word for word in observation['words']}
    assert sheet.max_row == 3+len(entry['proposal']['rows'])
    for row_index, band in enumerate(entry['proposal']['rows'], 4):
        audit = json.loads(sheet.cell(row_index, 3).comment.text)
        assert audit['source_word_ids'] == audit['unresolved_word_ids'] == band['source_word_ids']
        assert audit['words'] == [expected[wid] for wid in band['source_word_ids']]
        assert audit['source_H_stroke_pair'] == band['source_H_stroke_pair']
        assert audit['word_observation_sha256'] == observation['content_sha256']
        if not band['source_word_ids']:
            assert sheet.cell(row_index, 3).value == review.NO_ATTACHED_WORDS
        assert all(sheet.cell(row_index, column).value == '—' for column in range(4, 14))
        assert review.UNLABELLED_NOTICE in sheet.cell(row_index, 14).value
        assert 'арифметические' not in sheet.cell(row_index, 14).value
        for column, field in enumerate(band['fields'].values(), 4):
            assert json.loads(sheet.cell(row_index, column).comment.text)['evidence']['value'] is None
    source_words = [word for row in book[exports.TITLE] for cell in row if cell.column == 3 and cell.comment
        for word in json.loads(cell.comment.text)['words']]
    assert source_words == observation['words']
    assert any('=1+1' in str(cell.value) for row in sheet for cell in row)
    assert all(cell.data_type != 'f' for tab in book for row in tab for cell in row)


@pytest.mark.parametrize('bad', ['missing_inventory', 'foreign_page', 'foreign_digest', 'word_changed',
                              'duplicate_inventory', 'row_reference', 'duplicate_row_reference'])
def test_missing_or_changed_word_binding_refuses_both_writers(bad):
    card, observation, entry = owned_card()
    for variant in ('rds', 'gpr'):
        meta = copy.deepcopy(card['source_review_export'][variant])
        if bad == 'missing_inventory': meta['observations'] = []
        elif bad == 'duplicate_inventory': meta['observations'] *= 2
        elif bad == 'foreign_page': meta['observations'][0]['quote']['provenance']['local_page_zero_based'] = 1
        elif bad == 'foreign_digest': meta['scan_table_observations'][0]['proposal']['word_observation_sha256'] = 'f'*64
        elif bad == 'word_changed': meta['observations'][0]['quote']['words'][0]['text'] += 'changed'
        else:
            band = next(row for row in meta['scan_table_observations'][0]['proposal']['rows'] if row['source_word_ids'])
            if bad == 'row_reference': band['source_word_ids'][0] = 'foreign'
            else: band['source_word_ids'].append(band['source_word_ids'][0])
        with pytest.raises(rds.ExportProblem):
            if variant == 'rds': rds.workbook(meta, card['rds_comparison'], [])
            else: gpr.workbook(meta, card)


def test_dedicated_capabilities_refuse_lost_word_inventory_before_download(monkeypatch):
    card, _, _ = owned_card()
    public = quotes.visible_previews(card)
    public[0]['quote']['content_sha256'] = 'f'*64
    monkeypatch.setattr(quotes, 'visible_previews', lambda *_: public)
    for meta in exports.bindings(PROJECT, CUT, CONTRACT, card, {}).values():
        assert meta['available'] is False
        assert meta['reason'] == 'scan_table_source_words_unavailable'


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_optional_financial_appendix_does_not_block_when_unlabelled_words_are_missing(monkeypatch, variant):
    source, _, _ = owned_card()
    saved = native_card()
    saved['gpr'] = {'project': PROJECT, 'contract_id': CONTRACT, 'guard': 'c'*64,
        'source': {'sha256': 'b'*64}, 'schedule': saved['documents'][1]['schedule']}
    before = copy.deepcopy(saved)
    monkeypatch.setattr(tables, 'visible_previews', lambda *_: source['scan_table_observations'])
    monkeypatch.setattr(quotes, 'visible_previews', lambda *_: [])
    bind = gpr.bind_snapshot if variant == 'gpr' else rds.bind_snapshot
    meta = bind(PROJECT, CUT, CONTRACT, saved, {})
    assert meta['available'] is True and meta.get('mode') != 'source_review'
    assert 'scan_table_observations' not in meta and saved == before


def test_page_word_join_keeps_literal_unknown_rows_and_rejects_foreign_inventory():
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    card, observation, entry = owned_card()
    item = tables.visible_previews(card)[0]
    inventory = quotes.visible_previews(card)
    script = 'const item='+json.dumps(item)+';const inventory='+json.dumps(inventory)+';'
    output = page_blocks.run_json(script,
        'console.log(JSON.stringify({html:contractScanTableProposalHtml(item,inventory),item,inventory}));', page=MONITOR_PAGE)
    assert output['item'] == item and output['inventory'] == inventory
    html = output['html']
    assert review.UNLABELLED_NOTICE in html
    assert review.NO_ATTACHED_WORDS in html
    assert 'На этой странице нет подписей граф' not in html
    assert 'В этой строке распознанных слов нет' not in html
    assert html.count('data-scan-unlabelled-band=') == len(entry['proposal']['rows'])
    assert '=1+1' in html and '0,00' in html
    assert html.count('data-scan-unknown-role=') == 10*len(entry['proposal']['rows'])
    assert 'Группа слов:' in html and 'Оценка распознавания:' in html
    refused = page_blocks.run_json(script,
        'console.log(JSON.stringify(contractScanTableProposalHtml(item,[])));', page=MONITOR_PAGE)
    assert review.SOURCE_WORDS_UNAVAILABLE in refused and 'data-scan-unlabelled-band=' not in refused


@pytest.mark.parametrize('width', [390, 1440])
def test_normal_page_passes_existing_quote_inventory_to_source_bands(width, tmp_path):
    from playwright.sync_api import expect
    from tests.test_contract_native_scan_producer import offline_browser_page
    from tests.test_monitor_cumulative_controls import CONTRACT as UI_CONTRACT
    from tests.contract_card_transport_fixture import partial_display_card
    from tests.test_contract_scan_ci_artifacts import _readable_line
    card, observation, entry = owned_card()
    card['contract_id'] = UI_CONTRACT
    card['gpr']['contract_id'] = UI_CONTRACT
    card['source_review_export'] = exports.bindings(PROJECT, CUT, UI_CONTRACT, card, {})
    with offline_browser_page(width) as (page, responses, errors):
        page.route('**/monitor/contracts/documents', lambda route: route.fulfill(
            json=partial_display_card(card, expected_contract_id=UI_CONTRACT)))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{UI_CONTRACT}"] .contract-open').click()
        page.locator('#contractDocumentList > summary').click()
        doc = page.locator('[data-document-sha]')
        doc.locator(':scope > summary').click()
        panel = doc.locator('[data-scan-table-proposal]')
        expect(panel).to_have_count(1)
        panel.locator('xpath=..').locator(':scope > summary').click()
        expect(panel.locator('[data-scan-unlabelled-notice]')).to_have_text(review.UNLABELLED_NOTICE)
        expect(panel.locator('[data-scan-unlabelled-band]')).to_have_count(len(entry['proposal']['rows']))
        expect(panel.locator('[data-scan-source-refusal]')).to_have_count(0)
        words = panel.locator('[data-scan-band-word-id]').evaluate_all('xs=>xs.map(x=>x.dataset.scanBandWordId)')
        assert words == [wid for row in entry['proposal']['rows'] for wid in row['source_word_ids']]
        band = panel.locator('[data-scan-unlabelled-band]').filter(has_text='=1+1').first
        _readable_line(band.locator('[data-scan-band-literal]'))
        band.locator('td > details > summary').click()
        audit = band.locator('td > details li')
        _readable_line(audit.first)
        _readable_line(audit.last)
        page.locator('#contractDialog').screenshot(path=str(tmp_path/f'source-bands-{width}.png'))
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors
