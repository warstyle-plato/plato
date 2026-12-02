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
