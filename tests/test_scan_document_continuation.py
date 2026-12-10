"""Owned WORD/cell graphs: continuation proposals remain source-only evidence."""
import copy
import io
import json

import pytest
from openpyxl import load_workbook

import developaid_contract_scan_continuation as continuation
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_review as review
import developaid_contract_scan_quote_export as exports
import developaid_contract_comparison_export as rds
import developaid_contract_gpr_export as gpr
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_words
from tests.test_contract_scan_source_quotes import source_card


def document(*, page=1, shift=0, duplicate=False):
    first, geometry = owned(guide=None)
    if duplicate:
        geometry['page']['width'] = 1000
        for stroke in geometry['strokes'][:5]:
            stroke['stop'] = 1000;stroke['endpoints'][1][0] = 999
        first['provenance']['pixels'][0] = 1000;reseal_words(first)
    second, later = copy.deepcopy(first), copy.deepcopy(geometry)
    second['words'] = [word for word in second['words'] if word['box'][1] > 140]
    second['provenance'].update(local_page_zero_based=page, frame_sha256='f'*64)
    for word in second['words']:
        word['box'][0] += shift;word['box'][2] += shift
    reseal_words(second)
    later['page'].update(page=page+1, raster_sha256='f'*64)
    later['raster_source_binding']['raster_sha256'] = 'f'*64
    for stroke in later['strokes'][5:]:
        stroke['intercept'] += shift
        for point in stroke['endpoints']:point[0] += shift
    for cell in later['cells']:
        for point in cell['native_pixel_quad']:point[0] += shift
        for corner in cell['corner_source_pixel_witnesses']:
            corner['shared_source_pixel'][0] += shift
    if duplicate:
        count = len(later['strokes'])
        extra = copy.deepcopy(later['strokes'][5:])
        for stroke in extra:
            stroke['intercept'] += 500
            for point in stroke['endpoints']:point[0] += 500
        later['strokes'].extend(extra)
        extra = copy.deepcopy(later['cells'])
        for cell in extra:
            cell['side_stroke_indices'][2:] = [i-5+count for i in cell['side_stroke_indices'][2:]]
            for point in cell['native_pixel_quad']:point[0] += 500
            for corner in cell['corner_source_pixel_witnesses']:
                corner['shared_source_pixel'][0] += 500
        later['cells'].extend(extra)
    entries = [candidate.construct(first,geometry), candidate.construct(second,later)]
    record = {'sha256':'a'*64, 'filename':'OWNED.pdf', 'pages':page+1, 'scan':{},
        'scan_source_quotes':[first,second], 'scan_table_observations':entries}
    return record


def test_closed_columns_derive_values_without_changing_original_proposals_or_words():
    record = document(shift=2);before = copy.deepcopy(record)
    visible = tables.previews([record]);relation = visible[1]['continuation']
    assert relation['state'] == 'proposed' and len(relation['paths']) == 1
    row_index = next(i for i,row in enumerate(visible[1]['proposal']['rows']) if row['source_word_ids'])
    fields = {role:continuation.field(visible[1],row_index,role,original)
              for role,original in visible[1]['proposal']['rows'][row_index]['fields'].items()}
    assert fields['quantity']['value'] == 0 and fields['quantity']['printed_decimal'] == '0.00'
    assert fields['unit']['value'] == 'комплекс' and fields['number']['value'] == '1.1'
    assert fields['name']['value'] == '=1+1'
    assert fields['quantity']['label_path'][0]['local_page_zero_based'] == 0
    assert fields['quantity']['local_page_zero_based'] == 1
    assert fields['quantity']['local_field_before_continuation']['value'] is None
    assert all(relation[k] is False for k in ('financial_adoption','calculation_eligible',
        'header_approval','text_accuracy_accepted','work_identity_confirmed'))
    assert record == before and visible[1]['proposal'] == before['scan_table_observations'][1]['proposal']


def test_actual_page_gap_keeps_unknown_relation():
    relation = tables.previews([document(page=2)])[1]['continuation']
    assert relation['state'] == 'unknown'
    assert relation['reason'] == 'same_pdf_consecutive_pages_unavailable'
    assert relation['rows'] == []


def test_two_compatible_closed_tables_do_not_select_nearest_or_first_column():
    relation = tables.previews([document(duplicate=True)])[1]['continuation']
    assert relation['state'] == 'proposed' and len(relation['paths']) == 2
    assert all(all(field[0] == 'unknown' and field[-1] == 'target_closed_cell_not_unique'
                   for field in fields.values()) for fields in relation['rows'])


def test_missing_row_cells_in_one_compatible_path_do_not_make_other_path_unique():
    record = document(duplicate=True)
    geometry = tables.geometry_evidence(record['scan_table_observations'][1])
    geometry.pop('source_evidence_projection')
    geometry['cells'] = [cell for cell in geometry['cells'] if not
        (cell['side_stroke_indices'][:2] == [2,3] and cell['side_stroke_indices'][2] >= 10)]
    record['scan_table_observations'][1] = candidate.construct(record['scan_source_quotes'][1],geometry)
    before = copy.deepcopy(record);items = tables.previews([record])
    relation = items[1]['continuation']
    row_index = next(i for i,row in enumerate(items[1]['proposal']['rows'])
                     if row['source_H_stroke_pair'] == [2,3])
    assert len(relation['paths']) == 2 and record == before
    assert set(relation['rows'][row_index]) == {'number','name','unit','quantity'}
    assert all(field == ['unknown',None,None,[],None,None,'target_closed_cell_not_unique']
               for field in relation['rows'][row_index].values())


@pytest.mark.parametrize('variant',['rds','gpr'])
def test_both_source_books_keep_original_unknowns_and_add_cited_literal_proposals(variant):
    record = document();before = copy.deepcopy(record);card = source_card(record)
    meta = card['source_review_export'][variant]
    assert meta['available'] is True and meta['financial_available'] is False
    raw = gpr.workbook(meta,card) if variant == 'gpr' else rds.workbook(meta,card['rds_comparison'],[])
    book = load_workbook(io.BytesIO(raw));sheet = book[review.TITLE]
    notes = [json.loads(cell.comment.text) for row in sheet for cell in row if cell.comment
             and '"relation_sha256"' in cell.comment.text]
    assert notes and any(n['continuation']['field'][1] == 'комплекс' for n in notes)
    assert all(n['evidence']['value'] is None for n in notes)
    basis = [json.loads(cell.comment.text) for row in sheet for cell in row if cell.comment
             and '"continuation_sha256"' in cell.comment.text]
    assert len(basis) == 1 and basis[0]['continuation']['header_source']['local_page_zero_based'] == 0
    assert {n['continuation']['relation_sha256'] for n in notes} == {basis[0]['continuation_sha256']}
    assert all(cell.data_type != 'f' for tab in book for row in tab for cell in row)
    words = [word for row in book[exports.TITLE] for cell in row if cell.column == 3 and cell.comment
             for word in json.loads(cell.comment.text)['words']]
    assert words == [word for obs in record['scan_source_quotes'] for word in obs['words']]
    assert record == before


@pytest.mark.parametrize('bad_value',[77,False,0.0])
def test_changed_derived_literal_refuses_both_source_writers(bad_value):
    card = source_card(document())
    for variant in ('rds','gpr'):
        meta = copy.deepcopy(card['source_review_export'][variant])
        rows = meta['scan_table_observations'][1]['continuation']['rows']
        next(row for row in rows if row.get('quantity',[None])[0] == 'proposed')['quantity'][1] = bad_value
        with pytest.raises(rds.ExportProblem):
            if variant == 'gpr':gpr.workbook(meta,card)
            else:rds.workbook(meta,card['rds_comparison'],[])


def test_derived_work_limit_makes_both_dedicated_capabilities_typed_unavailable(monkeypatch):
    from tests.contract_rds_fixtures import PROJECT,CUT,CONTRACT
    card = source_card(document())
    def limited(*args,**kwargs):
        raise continuation.r.RoleLimit('scan_role_work_limit')
    monkeypatch.setattr(continuation,'derive',limited)
    for meta in exports.bindings(PROJECT,CUT,CONTRACT,card,{}).values():
        assert meta['available'] is False and meta['reason'] == 'scan_table_limit'


def test_page_decodes_shared_literal_proposals_without_dropping_source_band_audit():
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    import developaid_contract_scan_quotes as quotes
    card = source_card(document());items = tables.visible_previews(card)
    html = page_blocks.run_json('const item='+json.dumps(items[1])+';const inventory='+json.dumps(quotes.visible_previews(card))+';',
        'console.log(JSON.stringify(contractScanTableProposalHtml(item,inventory)));',page=MONITOR_PAGE)
    assert html.count('data-scan-unlabelled-band=') == 4
    assert html.count('data-scan-continuation-role=') == 4
    assert continuation.NOTICE in html and '=1+1' in html and '0.00' in html
    assert html.count('data-scan-band-word-id=') == 4


@pytest.mark.parametrize('width',[390,1440])
def test_normal_page_shows_continuation_proposals_with_original_band_audit(width,tmp_path):
    from playwright.sync_api import expect
    from tests.test_contract_native_scan_producer import offline_browser_page
    from tests.test_monitor_cumulative_controls import CONTRACT as UI_CONTRACT
    from tests.contract_card_transport_fixture import partial_display_card
    from tests.contract_rds_fixtures import PROJECT,CUT
    from tests.test_contract_scan_ci_artifacts import _readable_line
    card = source_card(document())
    card['contract_id'] = UI_CONTRACT;card['gpr']['contract_id'] = UI_CONTRACT
    card['scan_table_observations'] = tables.visible_previews(card)
    card['source_review_export'] = exports.bindings(PROJECT,CUT,UI_CONTRACT,card,{})
    with offline_browser_page(width) as (page,responses,errors):
        page.route('**/monitor/contracts/documents',lambda route:route.fulfill(
            json=partial_display_card(card,expected_contract_id=UI_CONTRACT)))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{UI_CONTRACT}"] .contract-open').click()
        page.locator('#contractDocumentList > summary').click()
        doc = page.locator('[data-document-sha]');doc.locator(':scope > summary').click()
        panel = doc.locator('[data-scan-table-proposal]').nth(1)
        panel.locator('xpath=..').locator(':scope > summary').click()
        expect(panel.locator('[data-scan-continuation-role]')).to_have_count(4)
        expect(panel.locator('[data-scan-unlabelled-band]')).to_have_count(4)
        expect(panel.locator('[data-scan-band-word-id]')).to_have_count(4)
        expect(panel.locator('[data-scan-continuation-role="quantity"]')).to_have_text('Количество: 0.00')
        expect(panel.locator('[data-scan-continuation-role="unit"]')).to_have_text('Ед. изм.: комплекс')
        expect(panel.locator('[data-scan-source-refusal]')).to_have_count(0)
        unit = panel.locator('[data-scan-continuation-role="unit"]')
        quantity = panel.locator('[data-scan-continuation-role="quantity"]')
        _readable_line(unit);_readable_line(quantity)
        basis = quantity.locator('xpath=following-sibling::details[1]')
        basis.locator(':scope > summary').click()
        _readable_line(basis.locator('p'))
        page.locator('#contractDialog').screenshot(path=str(tmp_path/f'continuation-{width}.png'))
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors
