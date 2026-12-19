"""OWNED literal field presentation; no PDF, model, OCR or browser execution."""
import copy
import io
import json

import pytest
from openpyxl import Workbook, load_workbook

import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_review as review
from developaid_contract_scan_table_roles import ROLES


def proposal_item():
    fields = {role: {'state': 'unknown', 'value': None, 'printed_decimal': None,
                    'raw_quote': None, 'source_word_ids': [], 'label_path': [],
                    'quality': 'needs_review', 'financial_adoption': False,
                    'source_H_stroke_pair': [0, 1], 'source_V_stroke_pair': None}
              for role in ROLES}
    fields['name'].update(state='proposed', value='=1+1', raw_quote='=1+1', source_word_ids=['p:0:w:2'])
    fields['quantity'].update(state='proposed', value=0, printed_decimal='0.00', raw_quote='0,00', source_word_ids=['p:0:w:3'])
    fields['amount.total'].update(raw_quote='—')
    proposal = {'schema': 'contract-scan-table-role-proposals-v1', 'state': 'pending_source_review',
                'source_sha256': 'a'*64, 'frame_sha256': 'b'*64, 'local_page_zero_based': 0,
                'global_original_page': None, 'word_observation_sha256': 'c'*64,
                'geometry_observation_sha256': 'd'*64, 'financial_adoption': False,
                'calculation_eligible': False, 'header_approval': False, 'text_accuracy_accepted': False,
                'work_identity_confirmed': False, 'header_roles': {},
                'rows': [{'source_H_stroke_pair': [0, 1], 'fields': fields, 'diagnostics': []}]}
    return {'source': {'sha256': 'a'*64, 'filename': 'OWNED.pdf', 'title': 'OWNED'},
            'proposal': proposal, 'geometry': {}}


def test_literal_sheet_preserves_zero_unknown_and_formula_string():
    from developaid_contract_comparison_export import _text, ExportProblem
    item = proposal_item()
    before = copy.deepcopy(item)
    book = Workbook(); book.remove(book.active)
    sheet = review.append_review_sheet(book, [item], text=_text, problem=ExportProblem)
    assert sheet['E4'].value == '=1+1' and sheet['E4'].data_type == 's'
    assert sheet['G4'].value == '0.00' and sheet['M4'].value == '—'
    assert json.loads(sheet['G4'].comment.text)['evidence']['raw_quote'] == '0,00'
    assert 'не подтверждена как работа' in sheet['C4'].value
    assert item == before
    out = io.BytesIO(); book.save(out)
    reread = load_workbook(io.BytesIO(out.getvalue()))
    assert reread.sheetnames == [review.TITLE]
    assert all(c.data_type != 'f' for row in reread.active for c in row)


def test_scan_review_budget_is_shared_and_refuses_before_cell_allocation():
    from developaid_contract_comparison_export import _text, ExportProblem
    book = Workbook(); book.remove(book.active)
    book._developaid_scan_review_text_chars = quotes.MAX_TEXT-1
    with pytest.raises(ExportProblem):
        review.append_review_sheet(book, [proposal_item()], text=_text, problem=ExportProblem)
    assert not book.active._cells


def test_table_comment_xml_invalid_text_is_refused_and_never_silently_removed():
    from developaid_contract_comparison_export import _text, ExportProblem
    item = proposal_item(); item['proposal']['rows'][0]['fields']['name'].update(value='a\x01b', raw_quote='a\x01b')
    with pytest.raises(ExportProblem):
        review.append_review_sheet(Workbook(), [item], text=_text, problem=ExportProblem)


def test_audit_json_escapes_control_characters_and_keeps_the_raw_quote_exact():
    from developaid_contract_comparison_export import _text, ExportProblem
    item = proposal_item(); item['proposal']['rows'][0]['fields']['name']['raw_quote'] = 'a\x01b'
    sheet = review.append_review_sheet(Workbook(), [item], text=_text, problem=ExportProblem)
    assert '\\u0001' in sheet['E4'].comment.text
    assert json.loads(sheet['E4'].comment.text)['evidence']['raw_quote'] == 'a\x01b'


@pytest.mark.parametrize('ending', ['\n', '\r\n', '\r', '\u2028'])
def test_bounded_tsv_lines_keeps_splitlines_semantics_and_physical_ordinals(ending):
    raw = ('header'+ending+'row'+ending).encode()
    assert list(quotes._bounded_tsv_lines(raw)) == raw.decode().splitlines()


def test_bounded_tsv_rows_refuse_before_million_entry_materialization(monkeypatch):
    monkeypatch.setattr(quotes.re, 'split', lambda *a, **kw: pytest.fail('No row-list allocation'))
    with pytest.raises(quotes.QuoteLimit):
        quotes._bounded_tsv_lines(b'\n'*1_000_000)
    assert list(quotes._bounded_tsv_lines(b'')) == []


@pytest.mark.parametrize('inline', [False, True])
def test_old_and_inline_profiles_validate_without_rewriting_genuine_cache(inline):
    from tests.test_contract_native_scan_producer import profile, word_tsv
    p = profile()
    if inline:
        p['configuration'] = {'language': 'rus', 'psm': 6, 'outputs': ['txt', 'tsv'],
                              'parameter_source': 'inline',
                              'parameters': {'tessedit_create_txt': '1', 'tessedit_create_tsv': '1'}}
        p['profile_sha256'] = quotes.digest({k: v for k, v in p.items() if k != 'profile_sha256'})
    before = copy.deepcopy(p)
    page = {'profile': p, 'tsv': word_tsv('0,00'), 'source_sha256': 'a'*64, 'frame_sha256': 'b'*64,
            'local_page_zero_based': 0, 'pixels': [1000, 1000], 'rotation': 0, 'dpi': 300}
    found = quotes.from_native_words(page)
    assert found['words'][0]['text'] == '0,00' and p == before
    assert found['provenance']['profile'] == before


@pytest.mark.parametrize('mutation', ['wrong_value', 'mixed_file_hashes', 'extra_parameter', 'bool_psm'])
def test_inline_profile_requires_exact_literal_parameters_and_hash(mutation):
    from tests.test_contract_native_scan_producer import profile
    p = profile()
    p['configuration'] = {'language': 'rus', 'psm': 6, 'outputs': ['txt', 'tsv'],
        'parameter_source': 'inline', 'parameters': {'tessedit_create_txt': '1', 'tessedit_create_tsv': '1'}}
    c = p['configuration']
    if mutation == 'wrong_value': c['parameters']['tessedit_create_tsv'] = '0'
    if mutation == 'mixed_file_hashes': c['config_hashes'] = {'txt': 'd'*64, 'tsv': 'e'*64}
    if mutation == 'extra_parameter': c['parameters']['other'] = '1'
    if mutation == 'bool_psm': c['psm'] = True
    p['profile_sha256'] = quotes.digest({k: v for k, v in p.items() if k != 'profile_sha256'})
    provenance = {'method': 'native_tesseract_words_v1', 'source_sha256': 'a'*64, 'frame_sha256': 'b'*64,
        'tsv_sha256': 'c'*64, 'engine_sha256': p['engine_sha256'], 'model_sha256': p['model_sha256'],
        'profile': p, 'local_page_zero_based': 0, 'global_original_page': None, 'tsv_page_one_based': 1,
        'diagnostic_only': True, 'model_status': 'recorded_runtime_unverified_accuracy', 'dpi': 300,
        'pixels': [1000, 1000], 'psm': 6, 'rotation': 0}
    with pytest.raises(quotes.QuoteProblem):
        quotes._native_provenance(provenance)


def test_real_page_helper_keeps_decimal_literals_unknowns_and_xss_as_text():
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    item = proposal_item(); item['proposal']['rows'][0]['fields']['name']['value'] = '<img onerror=evil()>'
    before = copy.deepcopy(item)
    result = page_blocks.run_json('const item='+json.dumps(item)+';',
        "console.log(JSON.stringify({html:contractScanTableProposalHtml(item),item}));", page=MONITOR_PAGE)
    assert '&lt;img onerror=evil()&gt;' in result['html'] and '<img' not in result['html']
    assert '>0.00<' in result['html'] and '>—<' in result['html']
    assert 'В расчёт не включено' in result['html'] and result['item'] == before


@pytest.mark.parametrize('key', ['financial_adoption', 'calculation_eligible', 'header_approval', 'work_identity_confirmed'])
def test_real_page_helper_never_presents_forged_accepted_flags(key):
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    item = proposal_item(); item['proposal'][key] = True
    assert page_blocks.run_json('const item='+json.dumps(item)+';',
        'console.log(JSON.stringify(contractScanTableProposalHtml(item)));', page=MONITOR_PAGE) == ''


@pytest.mark.parametrize('same_source', [True, False])
def test_legacy_header_only_warning_is_qualified_only_for_valid_matching_source_quote(same_source):
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    from developaid_contract_scan import TABLES_NOT_READ
    record = {'sha256': 'a'*64, 'warnings': [TABLES_NOT_READ, 'Срок: 79 дней.']}
    source = 'a'*64 if same_source else 'b'*64
    item = {'source': {'sha256': source}, 'quote': {'schema': quotes.SCHEMA,
        'state': 'unreviewed', 'financial_adoption': False, 'calculation_eligible': False,
        'text_accuracy_accepted': False, 'provenance': {'source_sha256': source}}}
    html = page_blocks.run_json('const record='+json.dumps(record)+';const item='+json.dumps(item)+';',
        'console.log(JSON.stringify(contractDocumentSourceWarningsHtml(record,null,[],[item])));',page=MONITOR_PAGE)
    assert ('data-scan-previous-reading' in html) is same_source
    assert '79 дней' in html.split('data-scan-previous-reading')[0]
    assert 'распознана только шапка' in html
