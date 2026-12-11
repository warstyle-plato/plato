"""No-scan financial books need no pending source catalogue; scans stay strict."""
import copy
import io

import pytest
from openpyxl import load_workbook

import developaid_contract_comparison_export as rds
import developaid_contract_gpr_export as gpr
import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_rds_review as review
from tests.contract_rds_fixtures import native_card, PROJECT, CUT, CONTRACT


def ordinary_card(bundle):
    result = native_card()
    result['gpr'] = {'project': PROJECT, 'contract_id': CONTRACT, 'guard': 'c'*64,
        'source': {'sha256': 'b'*64, 'edition': 1},
        'schedule': result['documents'][1]['schedule'], 'overlays': {}}
    if bundle == 'empty':
        result[review.KEY] = review.prepare(result['documents'])
    elif bundle == 'none':
        result[review.KEY] = None
    return result


@pytest.mark.parametrize('bundle', ['missing', 'none', 'empty'])
@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_no_scan_financial_formatter_needs_no_resolved_catalogue(bundle, variant):
    result = ordinary_card(bundle); before = copy.deepcopy(result)
    comparison = result['rds_comparison']; rows = comparison['rows']
    binder = rds.bind_snapshot if variant == 'rds' else gpr.bind_snapshot
    meta = binder(PROJECT, CUT, CONTRACT, result, {})
    assert meta['available'] is True
    assert '_scan_rds_pending_context' not in meta
    raw = (rds.workbook(meta, comparison, rows) if variant == 'rds'
           else gpr.workbook(meta, result))
    assert meta[review.KEY] is None
    book = load_workbook(io.BytesIO(raw))
    assert not {'Скан — каталог РДС', 'Скан — предложения РДС'} & set(book.sheetnames)
    assert comparison['rows'] == rows and result == before


@pytest.mark.parametrize('defect', ['state', 'adoption', 'extra', 'foreign_source'])
def test_invalid_empty_or_foreign_bundle_is_not_absent(defect):
    result = ordinary_card('empty'); value = result[review.KEY]
    if defect == 'state': value['state'] = 'unavailable'
    elif defect == 'adoption': value['financial_adoption'] = True
    elif defect == 'extra': value['unexpected'] = True
    else:
        value['sources'] = [{'source_document_index': 0, 'source_sha256': 'f'*64,
                            'component': None, 'unavailable_reason': 'OWNED'}]
    for binder in (rds.bind_snapshot, gpr.bind_snapshot):
        with pytest.raises(rds.ExportProblem):
            binder(PROJECT, CUT, CONTRACT, result, {})


@pytest.mark.parametrize('bundle', ['missing', 'empty'])
def test_encoded_scan_cannot_use_absent_bundle_exception(bundle):
    result = ordinary_card(bundle)
    result['documents'].append({'sha256': 'f'*64, 'pages': 1, 'scan': {},
        'scan_body': {'reader_version': cache.VERSION, 'body_cache': {}}})
    for binder in (rds.bind_snapshot, gpr.bind_snapshot):
        with pytest.raises(rds.ExportProblem):
            binder(PROJECT, CUT, CONTRACT, result, {})


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_financial_formatter_with_scan_still_requires_resolved_catalogue(variant):
    from tests.test_contract_scan_rds_review import card
    result = card()
    meta = result['comparison_export' if variant == 'rds' else 'gpr_export']
    with pytest.raises(rds.ExportProblem, match='binding_unresolved'):
        if variant == 'rds':
            rds.workbook(meta, result['rds_comparison'], result['rds_comparison']['rows'])
        else:
            gpr.workbook(meta, result)
