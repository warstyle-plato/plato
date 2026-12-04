"""Formatter-only single-source citations never invent lineage or change values."""
import copy
import io

import pytest
from openpyxl import load_workbook
import developaid_contract_comparison_export as export
from tests.contract_rds_fixtures import native_card

SHA = 'a' * 64
TITLE = 'Synthetic original contract.pdf'
SOURCE = {'source_sha256': SHA, 'estimate': 0, 'index': 3, 'number': '1.2'}
META = {'source_documents': [{'sha256': SHA, 'title': TITLE}]}


def test_exact_single_source_formatter_cites_only_existing_metadata_and_locator():
    source, meta = copy.deepcopy(SOURCE), copy.deepcopy(META)
    text = export._single_source_position_comment(meta, {}, source, 'Existing basis.')
    assert text == ('Existing basis. Источник позиции РДС: '+TITLE+'; SHA256: '+SHA+
                    '; индекс расчёта в PDF 0; индекс позиции 3; исходный номер позиции 1.2. '
                    'Номер страницы не передан в данные выгрузки.')
    assert source == SOURCE and meta == META


@pytest.mark.parametrize('bad', ['composition_known', 'composition_unknown', 'composition_malformed',
    'lineage_empty', 'lineage_malformed', 'sha_missing', 'sha_upper', 'sha_wrong', 'sha_invalid',
    'source_missing', 'source_duplicate', 'title_missing', 'title_empty', 'title_mismatch',
    'estimate_missing', 'estimate_bool', 'estimate_float', 'estimate_negative',
    'index_missing', 'index_bool', 'index_float', 'index_negative', 'number_missing'])
def test_ambiguous_malformed_or_composite_lineage_never_receives_single_source_citation(bad):
    source, meta, comparison = copy.deepcopy(SOURCE), copy.deepcopy(META), {}
    if bad.startswith('composition_'):
        comparison['estimate_composition'] = {'state': bad.split('_', 1)[1]}
    elif bad.startswith('lineage_'):
        source['source_document'] = {} if bad.endswith('empty') else []
    elif bad == 'sha_missing': source.pop('source_sha256')
    elif bad == 'sha_upper': source['source_sha256'] = 'A' * 64
    elif bad == 'sha_wrong': source['source_sha256'] = 'b' * 64
    elif bad == 'sha_invalid': source['source_sha256'] = 'x' * 64
    elif bad == 'source_missing': meta['source_documents'] = []
    elif bad == 'source_duplicate': meta['source_documents'] *= 2
    elif bad == 'title_missing': meta['source_documents'][0].pop('title')
    elif bad == 'title_empty': meta['source_documents'][0]['title'] = '  '
    elif bad == 'title_mismatch': source['source_title'] = 'Another source.pdf'
    elif bad == 'number_missing': source.pop('number')
    else:
        key, kind = bad.split('_')
        if kind == 'missing': source.pop(key)
        else: source[key] = {'bool': True, 'float': 1.0, 'negative': -1}[kind]
    before = copy.deepcopy((source, meta, comparison))
    assert export._single_source_position_comment(meta, comparison, source, 'Existing basis.') == 'Existing basis.'
    assert (source, meta, comparison) == before


def test_existing_known_composition_name_comment_bytes_and_other_cells_stay_unchanged():
    card = native_card(); comparison = card['rds_comparison']; source = comparison['rows'][0]
    comparison['estimate_composition'] = {'state': 'known'}
    lineage = source['source_document'] = {'sha256': source['source_sha256'], 'filename': TITLE,
        'annex': '1', 'page': 24, 'estimate_index': 0, 'position_number': source['number']}
    old = (source.get('comments') or {}).get('name') or ''
    expected = (old+' Источник позиции РДС: '+TITLE+'; SHA256: '+lineage['sha256']+
        '; приложение № 1; страница 24; индекс расчёта в PDF 0; исходный номер позиции '+source['number']+'.').strip()
    sheet = load_workbook(io.BytesIO(export.workbook(card['comparison_export'], comparison, comparison['rows']))).active
    found = [c for row in sheet for c in row if c.column == 2 and c.value == source['name']]
    assert len(found) == 1 and found[0].comment.text == expected


@pytest.mark.parametrize('bad', [None, 'project', 'cut', 'contract_id', 'schema', 'unavailable', 'missing',
                              'projection_title', 'projection_sha', 'projection_extra', 'documents_malformed'])
def test_unified_formatter_passes_only_native_same_context_comparison_citations(bad):
    from tests.test_contract_comparison_export_ui import _full_card
    import developaid_contract_gpr_export as gpr_export
    cached = native_card()
    cached = _full_card(cached, cached['contract_id'])
    meta = cached['comparison_export']
    assert all(meta[key] == cached['gpr_export'][key] for key in ('project', 'cut', 'contract_id'))
    if bad == 'missing': cached.pop('comparison_export')
    elif bad == 'unavailable': meta['available'] = False
    elif bad == 'schema': meta['schema'] = 'future'
    elif bad == 'projection_title': meta['source_documents'][0]['title'] = 'Unbound title.pdf'
    elif bad == 'projection_sha': meta['source_documents'][0]['sha256'] = 'f' * 64
    elif bad == 'projection_extra': meta['source_documents'][0]['unbound'] = 'extra field'
    elif bad == 'documents_malformed': cached['documents'] = None
    elif bad is not None: meta[bad] = 'foreign-context'
    before = copy.deepcopy(cached)
    book = load_workbook(io.BytesIO(gpr_export.workbook(cached['gpr_export'], cached)))
    names = [cell for row in book['Выполнение'] for cell in row if cell.column == 2
             and cell.value in {r['name'] for r in cached['rds_comparison']['rows']}]
    assert len(names) == len(cached['rds_comparison']['rows'])
    assert all(bool(c.comment and 'Номер страницы не передан в данные выгрузки.' in c.comment.text)
               is (bad is None) for c in names)
    assert cached == before
