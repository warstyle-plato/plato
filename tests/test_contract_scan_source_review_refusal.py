"""Dedicated source-review books must not hide a rejected saved table."""
import copy
import io

import pytest
from openpyxl import load_workbook

import developaid_contract_comparison_export as rds_export
import developaid_contract_gpr_export as gpr_export
import developaid_contract_scan as scan
import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_quote_export as review
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_review as table_review
from tests.test_contract_native_scan_producer import native_pages, record
from tests.test_contract_scan_source_quotes import quoted_record, source_card
from tests.contract_rds_fixtures import PROJECT, CUT, CONTRACT, native_card


def changed_table(saved):
    result = copy.deepcopy(saved)
    pairs = list(cache.page_views(result))
    pairs[0][1]['frame_sha256'] = 'a'*64
    result['scan_body']['body_cache'] = cache.pack(pairs)
    return result, pairs


def test_invalid_saved_table_refuses_both_capabilities_and_keeps_source_words(native_pages):
    saved = record()
    assert scan.body_current(saved)
    changed, pairs = changed_table(saved)
    assert not scan.body_current(changed)
    with pytest.raises(tables.TableProblem):
        candidate.validate(pairs[0][1], changed, pairs[0][0])
    before = copy.deepcopy(changed)
    result = source_card(changed)
    assert len(result['scan_source_quotes']) == 2
    for meta in result['source_review_export'].values():
        assert meta['available'] is False
        assert meta['reason'] == 'scan_table_validation_unavailable'
        assert 'не прошли проверку источника' in meta['detail']
        assert 'Исходные данные сохранены' in meta['detail']
    assert changed == before


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_old_source_review_revision_cannot_download_after_saved_table_rejection(native_pages, variant):
    saved = record()
    result = source_card(saved)
    revision = result['source_review_export'][variant]['revision']
    result['documents'] = [changed_table(saved)[0]]
    with pytest.raises(rds_export.ExportProblem, match='исходник изменился'):
        if variant == 'rds':
            rds_export.select_snapshot(result, PROJECT, CUT, CONTRACT, revision, [])
        else:
            gpr_export.select_snapshot(result, PROJECT, CUT, CONTRACT, revision)


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
@pytest.mark.parametrize('has_tables', [False, True])
def test_valid_table_and_genuine_word_only_sources_keep_both_native_books(native_pages, variant, has_tables):
    result = source_card(record() if has_tables else quoted_record())
    meta = result['source_review_export'][variant]
    assert meta['available'] is True and meta['mode'] == 'source_review'
    assert meta['financial_available'] is False
    meta = review.select_snapshot(result, PROJECT, CUT, CONTRACT, meta['revision'],
                                 variant, rds_export.ExportProblem)
    raw = (gpr_export.workbook(meta, result) if variant == 'gpr'
        else rds_export.workbook(meta, result['rds_comparison'], []))
    book = load_workbook(io.BytesIO(raw))
    assert review.TITLE in book.sheetnames
    assert (table_review.TITLE in book.sheetnames) is has_tables
    if has_tables:
        assert len(meta['scan_table_observations']) == 2
    else:
        assert 'scan_table_observations' not in meta
    assert all(cell.data_type != 'f' for sheet in book for row in sheet for cell in row)


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_optional_scan_refusal_does_not_block_active_financial_capability(monkeypatch, variant):
    result = native_card()
    result['gpr'] = {'project': PROJECT, 'contract_id': CONTRACT, 'guard': 'c'*64,
        'source': {'sha256': 'b'*64}, 'schedule': result['documents'][1]['schedule']}
    before = copy.deepcopy(result)
    def rejected(*args, **kwargs):
        raise tables.TableProblem('table_source_binding')
    monkeypatch.setattr(tables, 'visible_previews', rejected)
    bind = gpr_export.bind_snapshot if variant == 'gpr' else rds_export.bind_snapshot
    meta = bind(PROJECT, CUT, CONTRACT, result, {})
    assert meta['available'] is True and meta.get('mode') != 'source_review'
    assert 'scan_table_observations' not in meta
    assert result == before
