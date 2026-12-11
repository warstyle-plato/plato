"""OWNED retained-word observations; no real source/model/OCR or app calls."""
import copy
import io
import json

import pytest
from openpyxl import load_workbook

import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_quote_export as review
import developaid_contract_comparison_export as rds_export
import developaid_contract_gpr_export as gpr_export
import developaid_contract_scan_rds_review as scan_rds_review
from tests.contract_rds_fixtures import native_card, PROJECT, CUT, CONTRACT


def retained_fixture(count=8):
    provenance = {key: (str(index % 10)*64) for index, key in enumerate(
        ('source_sha256', 'frame_sha256', 'tsv_sha256', 'engine_sha256', 'model_sha256',
         'geometry_sha256', 'producer_receipt_sha256'), 1)}
    provenance.update(local_page_zero_based=0, global_original_page=None, tsv_page_one_based=1,
        diagnostic_only=True, model_status='unsigned_diagnostic_only', dpi=300,
        pixels=[3505, 2475], psm=11, geometry_version='owned-v1', ocr_geometry_tag='owned-psm11')
    words = [{'id': 'w:'+str(i+1), 'tsv_line': i+1, 'ocr_identity': [1, 1, 1, i//3+1, i%3+1],
        'box': [20+(i%3)*80, 10+(i//3)*30, 80+(i%3)*80, 30+(i//3)*30],
        'confidence': 90.0, 'text': 'слово'+str(i), 'input_issue': None} for i in range(count)]
    words[0]['text'], words[1]['text'] = '1', '150,00'
    assignments = [{'word_id': w['id'], 'cell_id': 'c:0' if i < 3 else None,
        'reason': None if i < 3 else 'outside_supported_cells'} for i, w in enumerate(words)]
    fragments = [{'cell_id': 'c:0', 'original_aggregate_text': '150,00 1 '+words[2]['text'],
        'original_word_ids': [w['id'] for w in words[:3]],
        'candidate_word_ids': [w['id'] for w in words[:3]],
        'candidate_text': ' '.join(w['text'] for w in words[:3]), 'order_reason': None}]
    return {'original_reader_output': {'header_schema': {}, 'relations': [], 'result': {
        'words': words, 'assignments': assignments, 'provenance': provenance,
        'calculation_eligible': False, 'quality_pass': False, 'table_or_financial_adoption': False}},
        'calculation_eligible': False, 'quality_pass': False, 'table_or_financial_adoption': False,
        'typed_fields_modified': False, 'numeric_fields_parsed': 0, 'header_dictionary_applied': False,
        'cell_order_evidence': fragments, 'input_reader_sha256': 'a'*64}


def quoted_record(retained=None):
    retained = retained or retained_fixture()
    raw = json.dumps(retained, ensure_ascii=False).encode()
    import hashlib
    quote = quotes.from_retained(raw, expected_sha256=hashlib.sha256(raw).hexdigest())
    return {'sha256': quote['provenance']['source_sha256'], 'filename': 'Часть 12 из 27 (стр. 24–25).pdf',
        'title': 'Документ', 'scan': {'confirmed_at': None}, 'pages': 2, 'scan_source_quotes': [quote]}


def test_numeric_fields_parsed_counter_accepts_only_json_integer_zero():
    retained = retained_fixture()
    assert type(retained['numeric_fields_parsed']) is int and retained['numeric_fields_parsed'] == 0
    assert quoted_record(retained)['scan_source_quotes'][0]['calculation_eligible'] is False


@pytest.mark.parametrize('field', ['confidence', 'box'])
def test_oversized_numeric_ocr_metadata_has_a_controlled_optional_quote_refusal(field):
    retained = retained_fixture()
    word = retained['original_reader_output']['result']['words'][0]
    if field == 'confidence':
        word['confidence'] = 10**400
    else:
        word['box'][0] = 10**400
    with pytest.raises(quotes.QuoteProblem):
        quoted_record(retained)

    cached = source_card()
    quote = cached['documents'][0]['scan_source_quotes'][0]
    if field == 'confidence':
        quote['words'][0]['confidence'] = 10**400
    else:
        quote['words'][0]['box'][0] = 10**400
    with pytest.raises(quotes.QuoteProblem):
        quotes.validate(quote, cached['documents'][0])
    assert review.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {}, 'gpr')['available'] is False
    assert cached['rds_comparison']['available'] is False
    assert cached['comparison_export']['available'] is False
    assert cached['gpr_export']['available'] is False


@pytest.mark.parametrize('count', [False, True, 1, -1, 0.0, '0', None, [], {}])
def test_numeric_fields_parsed_counter_rejects_bool_nonzero_and_malformed_values(count):
    retained = retained_fixture()
    retained['numeric_fields_parsed'] = count
    with pytest.raises(quotes.QuoteProblem, match='Назначение полей'):
        quoted_record(retained)


def test_numeric_fields_parsed_counter_requires_the_counter_field():
    retained = retained_fixture()
    retained.pop('numeric_fields_parsed')
    with pytest.raises(quotes.QuoteProblem, match='Назначение полей'):
        quoted_record(retained)


@pytest.mark.parametrize('field', ['typed_fields_modified', 'header_dictionary_applied'])
def test_numeric_fields_parsed_counter_does_not_weaken_boolean_evidence_fields(field):
    retained = retained_fixture()
    retained[field] = 0
    with pytest.raises(quotes.QuoteProblem, match='Назначение полей'):
        quoted_record(retained)


def test_tsv_page_one_based_requires_an_integer_and_rejects_boolean_true():
    retained = retained_fixture()
    retained['original_reader_output']['result']['provenance']['tsv_page_one_based'] = True
    with pytest.raises(quotes.QuoteProblem, match='Страница'):
        quoted_record(retained)


def test_scan_quote_banner_is_user_readable_and_launch_evidence_stays_in_audit():
    cached = source_card()
    raw = gpr_export.workbook(cached['source_review_export']['gpr'], cached)
    sheet = load_workbook(io.BytesIO(raw))[review.TITLE]
    assert 'Точность распознавания и порядок слов не подтверждены. Сверьте с исходным PDF.' in sheet['A2'].value
    assert 'Журнал запуска' not in sheet['A2'].value
    assert 'launch_evidence: not_verified_by_quote_projection' in sheet['A5'].comment.text


def test_fragment_prework_cap_rejects_before_any_six_field_projection(monkeypatch):
    retained = retained_fixture()
    reads = []
    class ObservedFragment(dict):
        def get(self, key, default=None):
            reads.append(key)
            return super().get(key, default)
    retained['cell_order_evidence'] = [ObservedFragment() for _ in range(10_001)]
    raw = json.dumps(retained, ensure_ascii=False).encode()
    import hashlib
    # Instrument the equivalent decoded OWNED mapping, preserving its JSON shape.
    monkeypatch.setattr(quotes.json, 'loads', lambda *args, **kwargs: retained)
    with pytest.raises(quotes.QuoteProblem, match='ограничения порядка'):
        quotes.from_retained(raw, expected_sha256=hashlib.sha256(raw).hexdigest())
    assert reads == []


@pytest.mark.parametrize('which', ['original', 'candidate'])
def test_fragment_prework_oversized_id_list_has_zero_element_traversals(which):
    retained = retained_fixture()
    reader = retained['original_reader_output']['result']
    fragment = copy.deepcopy(retained['cell_order_evidence'][0])
    traversed = []
    class ObservedIDs(list):
        def __iter__(self):
            for value in super().__iter__():
                traversed.append(value)
                yield value
    fragment['original_word_ids' if which == 'original' else 'candidate_word_ids'] = ObservedIDs(['w:1']*40_000)
    with pytest.raises(quotes.QuoteProblem):
        quotes._body(reader['words'], reader['assignments'], reader['provenance'], 'a'*64, 'b'*64, [fragment])
    assert traversed == []


@pytest.mark.parametrize('ids', [['w:1', 'w:1', 'w:1'], ['w:4', 'w:5', 'w:6']])
def test_fragment_prework_invalid_candidate_identity_does_no_candidate_text_reads(ids):
    retained = retained_fixture()
    reader = retained['original_reader_output']['result']
    fragment = copy.deepcopy(retained['cell_order_evidence'][0])
    fragment['candidate_word_ids'] = ids
    text_reads = []
    class ObservedWord(dict):
        def __getitem__(self, key):
            if key == 'text':
                text_reads.append(self.get('id'))
            return super().__getitem__(key)
    words = [ObservedWord(word) for word in reader['words']]
    with pytest.raises(quotes.QuoteProblem, match='неопределённость порядка'):
        quotes._body(words, reader['assignments'], reader['provenance'], 'a'*64, 'b'*64, [fragment])
    # Two bounded baseline accesses per source word; no expected-text work.
    assert len(text_reads) == 2*len(words)


def source_card(record=None):
    cached = {'ok': True, 'pending': False, 'contract_id': CONTRACT,
        'documents': [record or quoted_record()], 'rds_comparison': {'available': False, 'detail': 'Нет действующей РДС.'},
        'gpr': {'project': PROJECT, 'contract_id': CONTRACT, 'guard': 'c'*64,
                'source': None, 'schedule': None, 'preview': None}}
    cached[scan_rds_review.KEY] = scan_rds_review.prepare(cached['documents'])
    cached['scan_source_quotes'] = quotes.visible_previews(cached)
    cached['comparison_export'] = rds_export.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {})
    cached['gpr_export'] = gpr_export.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {})
    cached['source_review_export'] = review.bindings(PROJECT, CUT, CONTRACT, cached, {})
    return cached


def test_all_812_words_including_unassigned_are_preserved_without_active_data_or_global_folio():
    retained = retained_fixture(812)
    before = copy.deepcopy(retained)
    record = quoted_record(retained)
    quote = record['scan_source_quotes'][0]
    assert quote['words'] == retained['original_reader_output']['result']['words']
    ids = [wid for line in quote['lines'] for wid in line['source_word_ids']]
    assert len(ids) == len(set(ids)) == 812
    assert quote['word_conservation'] == {'words': 812, 'listed_once': 812, 'assigned': 3, 'unassigned': 809}
    assert quote['provenance']['global_original_page'] is None
    assert quote['header_approval'] is quote['financial_adoption'] is quote['text_accuracy_accepted'] is False
    assert quote['cell_fragments'][0]['original_aggregate_text'].startswith('150,00 1')
    assert quote['cell_fragments'][0]['candidate_text'].startswith('1 150,00')
    assert retained == before


def test_conflicting_native_order_and_fragment_overlap_keep_original_words_and_unknown_order():
    retained = retained_fixture()
    words = retained['original_reader_output']['result']['words']
    words[1]['ocr_identity'][4] = words[0]['ocr_identity'][4]
    fragment = retained['cell_order_evidence'][0]
    fragment.update(candidate_text=None, candidate_word_ids=None, order_reason='overlapping_source_line_groups')
    quote = quoted_record(retained)['scan_source_quotes'][0]
    assert quote['lines'][0]['ordered_word_ids'] is None
    assert quote['lines'][0]['recognized_text'] is None
    assert quote['lines'][0]['order_reason'] == 'duplicate_native_word_ordinal'
    assert quote['cell_fragments'][0]['order_reason'] == 'overlapping_source_line_groups'
    assert quote['words'] == words


def test_header_confirmation_never_approves_the_quoted_text_and_missing_source_guard_disables_review():
    cached = source_card()
    before = copy.deepcopy(quotes.visible_previews(cached))
    cached['documents'][0]['scan']['confirmed_at'] = CUT
    assert quotes.visible_previews(cached) == before
    assert before[0]['quote']['header_approval'] is False
    cached['gpr'].pop('guard')
    assert review.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {}, 'gpr')['available'] is False


def test_malformed_optional_quote_has_a_typed_error_without_a_path_or_header_mutation():
    record = quoted_record()
    record['scan_source_quotes'][0]['assignments'][0]['word_id'] = []
    before = copy.deepcopy(record['scan'])
    with pytest.raises(quotes.QuoteProblem, match='Структура'):
        quotes.previews([record])
    assert record['scan'] == before


@pytest.mark.parametrize('defect', ['source', 'page', 'removed', 'duplicate', 'text', 'word_id', 'frame', 'private_path'])
def test_only_exact_unique_retained_source_and_word_payload_are_visible(defect):
    cached = source_card()
    record = cached['documents'][0]
    q = record['scan_source_quotes'][0]
    if defect == 'source': record['sha256'] = 'f'*64
    elif defect == 'page': q['provenance']['local_page_zero_based'] = 2
    elif defect == 'removed': record['removed_at'] = CUT
    elif defect == 'duplicate': cached['documents'].append(copy.deepcopy(record))
    elif defect == 'text': q['words'][0]['text'] = 'изменено'
    elif defect == 'word_id': q['words'][0]['id'] = 'w:9999'
    elif defect == 'frame': q['provenance']['frame_sha256'] = 'f'*64
    else: q['provenance']['path'] = '/workspace/private.png'
    if defect == 'removed':
        assert quotes.visible_previews(cached) == []
    else:
        with pytest.raises(quotes.QuoteProblem):
            quotes.visible_previews(cached)


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_source_review_is_an_explicit_separate_capability_and_has_only_literal_text_sheet(variant):
    retained = retained_fixture()
    retained['original_reader_output']['result']['words'][3]['text'] = '=1+1'
    cached = source_card(quoted_record(retained))
    before = copy.deepcopy(cached)
    assert cached['rds_comparison']['available'] is cached['comparison_export']['available'] is cached['gpr_export']['available'] is False
    assert cached['gpr']['source'] is cached['gpr']['schedule'] is cached['gpr']['preview'] is None
    meta = cached['source_review_export'][variant]
    assert meta['available'] is True and meta['financial_available'] is False and meta['mode'] == 'source_review'
    assert 'source-review' in gpr_export.disposition(meta) and 'gpr-performance' not in gpr_export.disposition(meta)
    selected = review.select_snapshot(cached, PROJECT, CUT, CONTRACT, meta['revision'], variant, rds_export.ExportProblem)
    raw = (rds_export.workbook(selected, cached['rds_comparison'], []) if variant == 'rds'
           else gpr_export.workbook(selected, cached))
    book = load_workbook(io.BytesIO(raw), data_only=False)
    assert book.sheetnames == [review.TITLE]
    sheet = book.active
    audit_rows = [row for row in sheet if row[2].comment]
    audit_words = [word for row in audit_rows for word in json.loads(row[2].comment.text)['words']]
    assert len(audit_words) == 8
    assert all(row[2].data_type == 's' for row in audit_rows)
    assert audit_words == cached['documents'][0]['scan_source_quotes'][0]['words']
    assert any('outside_supported_cells' in row[2].comment.text for row in audit_rows)
    assert sheet['B5'].value == '1' and 'общего исходного документа не установлен' in sheet['A5'].comment.text
    assert not any(c.data_type == 'f' for row in sheet for c in row)
    assert cached == before


@pytest.mark.parametrize('defect', ['mode', 'revision', 'text', 'removed', 'duplicate', 'owner', 'page'])
def test_forged_or_stale_source_review_snapshot_is_not_selected(defect):
    cached = source_card()
    meta = cached['source_review_export']['gpr']
    revision = meta['revision']
    project = PROJECT
    if defect == 'mode': meta['mode'] = 'active'
    elif defect == 'revision': revision = 'f'*64
    elif defect == 'text': cached['documents'][0]['scan_source_quotes'][0]['words'][0]['text'] = 'changed'
    elif defect == 'removed': cached['documents'][0]['removed_at'] = CUT
    elif defect == 'duplicate': cached['documents'].append(copy.deepcopy(cached['documents'][0]))
    elif defect == 'owner': project = 'Other project'
    else: cached['documents'][0]['scan_source_quotes'][0]['provenance']['local_page_zero_based'] = 1
    if defect == 'revision':
        assert review.select_snapshot(cached, project, CUT, CONTRACT, revision, 'gpr', rds_export.ExportProblem) is None
    else:
        with pytest.raises(rds_export.ExportProblem):
            review.select_snapshot(cached, project, CUT, CONTRACT, revision, 'gpr', rds_export.ExportProblem)


def test_xml_illegal_ocr_text_is_rejected_without_silent_rewriting():
    retained = retained_fixture()
    retained['original_reader_output']['result']['words'][3]['text'] = 'a\x01b'
    cached = source_card(quoted_record(retained))
    with pytest.raises(rds_export.ExportProblem, match='безопасно записать'):
        gpr_export.workbook(cached['source_review_export']['gpr'], cached)


def test_readable_sheet_conserves_all_812_original_word_ids_texts_and_reasons_in_comments():
    cached = source_card(quoted_record(retained_fixture(812)))
    raw = gpr_export.workbook(cached['source_review_export']['gpr'], cached)
    book = load_workbook(io.BytesIO(raw))
    sheet = book[review.TITLE]
    audits = [json.loads(row[2].comment.text) for row in sheet if row[2].comment]
    words = [word for audit in audits for word in audit['words']]
    assert words == cached['documents'][0]['scan_source_quotes'][0]['words']
    assert len({word['id'] for word in words}) == 812
    assert sum(a['cell_id'] is None for audit in audits for a in audit['assignments']) == 809
    assert len(audits) < 812
    assert all(row[2].data_type == 's' for row in sheet if row[2].comment)


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_both_active_native_books_share_the_same_unapplied_literal_review_sheet(variant):
    cached = native_card()
    cached['documents'].append(quoted_record())
    cached['comparison_export'] = rds_export.bind_snapshot(PROJECT, CUT, CONTRACT, cached, {})
    from tests.test_contract_comparison_export_ui import _full_card
    cached = _full_card(cached, CONTRACT)
    before = copy.deepcopy(cached)
    raw = (rds_export.workbook(cached['comparison_export'], cached['rds_comparison'], cached['rds_comparison']['rows'])
        if variant == 'rds' else gpr_export.workbook(cached['gpr_export'], cached))
    book = load_workbook(io.BytesIO(raw), data_only=False)
    assert review.TITLE in book.sheetnames
    assert json.loads(book[review.TITLE]['C5'].comment.text)['words'][0]['id'] == 'w:1'
    assert cached == before


@pytest.mark.parametrize('width', [390, 1440])
def test_native_card_shows_all_words_unknowns_literal_tokens_and_explicit_review_download(width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT as UI_CONTRACT
    from tests.contract_card_transport_fixture import partial_display_card
    retained = retained_fixture()
    retained['original_reader_output']['result']['words'][3]['text'] = '<img src=x onerror="window.quoteXss=true">'
    cached = source_card(quoted_record(retained))
    cached['contract_id'] = UI_CONTRACT
    cached['gpr']['contract_id'] = UI_CONTRACT
    cached['source_review_export'] = review.bindings(PROJECT, CUT, UI_CONTRACT, cached, {})
    dto = partial_display_card(cached, expected_contract_id=UI_CONTRACT)
    with browser_page(width) as (page, responses, errors):
        page.route('**/monitor/contracts/documents', lambda route: route.fulfill(json=dto))
        calls = []
        def download(route):
            calls.append(route.request.post_data_json)
            route.fulfill(body=gpr_export.workbook(cached['source_review_export']['gpr'], cached),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        page.route('**/monitor/contracts/gpr.xlsx', download)
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{UI_CONTRACT}"] .contract-open').click()
        button = page.locator('#contractGprDownload')
        expect(button).to_be_enabled()
        expect(button).to_have_text('Скачать распознанный текст скана (Excel)')
        assert page.evaluate('contractGprExport.available') is False
        assert page.evaluate('contractGprState.source') is None
        with page.expect_download():
            button.click()
        assert len(calls) == 1 and calls[0]['revision'] == cached['source_review_export']['gpr']['revision']
        assert not {'mode', 'words', 'rows', 'source_review', 'selected_tokens'} & calls[0].keys()
        page.locator('#contractDocumentList > summary').click()
        document = page.locator('[data-document-sha]')
        document.locator(':scope > summary').click()
        document.locator('summary').filter(has_text='Распознанный текст скана · не проверен').click()
        block = page.locator('[data-scan-source-quotes]')
        expect(block).to_be_visible()
        expect(block).to_contain_text(quotes.NOTICE)
        expect(block).to_contain_text('Точность распознавания и порядок слов не подтверждены. Сверьте с исходным PDF.')
        assert 'Журнал запуска' not in block.text_content()
        expect(block).to_contain_text('Номер страницы общего исходного документа не установлен')
        expect(block.locator('[data-scan-word-id]')).to_have_count(8)
        assert block.locator('[data-scan-word-id]').evaluate_all('(xs)=>new Set(xs.map(x=>x.dataset.scanWordId)).size') == 8
        assert 'outside_supported_cells' in block.text_content()
        assert block.locator('img').count() == 0 and page.evaluate('window.quoteXss||false') is False
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors, errors
