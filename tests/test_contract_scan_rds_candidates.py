"""Generated WORD/cell graphs only. No original assets, rendering or native calls."""
import copy
import time

import pytest

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_rds_candidates as pending
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_roles as roles
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_words
from tests.test_contract_scan_compact_cache import complete_geometry
from tests.test_scan_table_role_proposals import owned as role_source
from tests.test_scan_document_continuation import document


def generated(change=None):
    """A fresh OWNED10-role producer operand, never an edited retained seal."""
    raw, geometry, _ = role_source(native=True)
    if change:
        change(raw, geometry)
    template, _ = owned()
    lines = ['level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext']
    for word in raw['words']:
        x0, y0, x1, y1 = word['box']
        lines.append('\t'.join(map(str, [5, *word['ocr_identity'], x0, y0,
                                        x1-x0, y1-y0, word['confidence'], word['text']])))
    quote = quotes.from_native_words({
        'tsv': ('\n'.join(lines)+'\n').encode(), 'profile': template['provenance']['profile'],
        'source_sha256': 'a'*64, 'frame_sha256': 'b'*64, 'local_page_zero_based': 0,
        'pixels': [1200, 250], 'dpi': 300, 'rotation': 0})
    complete_geometry(geometry)
    entry = candidate.construct(quote, geometry)
    return {'sha256': 'a'*64, 'pages': 1, 'scan': {},
            'scan_source_quotes': [quote], 'scan_table_observations': [entry],
            'estimates': [{'OWNED_active': True}], 'schedule': {'OWNED_choice': True},
            'signature_evidence': {'OWNED_unchanged': True}}


def body_word(source, text):
    return next(word for word in source['words']
                if word['box'][1] > 100 and word['text'] == text)


def position(result):
    assert len(result['positions']) == 1
    return result['positions'][0]


def test_complete_printed_row_is_structured_pending_with_all_ten_native_fields():
    record = generated()
    before = copy.deepcopy(record)
    result = pending.propose(record)
    row = position(result)
    assert row['row_type'] == 'candidate_work' and row['fields_complete']
    assert (row['number'], row['name'], row['unit'], row['quantity']) == ('1.1', 'Кладка', 'м2', '2')
    assert row['unit_price'] == {'material': '100', 'work': '50', 'total': '150'}
    assert row['amount'] == {'material': '200', 'work': '100', 'total': '300'}
    assert set(row['fields']) == set(roles.ROLES) and row['unknown_roles'] == []
    assert all(row[key] is False and result[key] is False for key in pending.FLAGS)
    assert result['source']['method'] == 'validated_native_scan_cells_and_words'
    assert result['source']['coverage'] == 'observed_scan_pages_only'
    assert result['excluded_from_active_calculation'] is True
    assert pending.validate(result, record) == result and record == before
    for role in roles.ROLES:
        assert row['fields'][role]['label_path']
        assert len(row['field_source_cell_indices'][role]) == 1
    assert result['pages'][0]['source_cells']


@pytest.mark.parametrize('label,expected', [
    ('Раздел 3. Конструкции', 'section'), ('Итого по разделу', 'subtotal'),
    ('Всего:', 'subtotal'), ('Примечание: исходная строка', 'unresolved')])
def test_sections_subtotals_and_notes_are_not_positions(label, expected):
    def changed(raw, geometry):
        body_word(raw, 'Кладка')['text'] = label
        if expected == 'section':
            raw['words'] = [w for w in raw['words']
                            if w['box'][1] <= 100 or w['text'] in {'1.1', label}]
    record = generated(changed)
    result = pending.propose(record)
    assert result['positions'] == []
    observed = [row for row in result['source_bands'] if row['fields']['name']['source_word_ids']]
    assert len(observed) == 1 and observed[0]['row_type'] == expected
    assert observed[0]['fields']['name']['raw_quote'] == label
    if expected == 'subtotal':
        assert observed[0]['fields']['amount.total']['printed_decimal'] == '300'
        assert observed[0]['reason'] == 'printed_subtotal_caption_no_calculation'


def test_section_with_printed_money_stays_unresolved_instead_of_becoming_a_work():
    record = generated(lambda raw, _: body_word(raw, 'Кладка').update(text='Раздел 3'))
    result = pending.propose(record)
    assert not result['positions']
    assert any(row['reason'] == 'section_with_measurements_unresolved' for row in result['source_bands'])


def test_missing_unit_and_quantity_are_null_with_the_original_unknown_reasons():
    def changed(raw, geometry):
        raw['words'] = [w for w in raw['words']
                        if not (w['box'][1] > 100 and w['text'] in {'м2', '2'})]
    row = position(pending.propose(generated(changed)))
    assert row['unit'] is None and row['quantity'] is None and not row['fields_complete']
    for role in ('unit', 'quantity'):
        assert row['fields'][role]['state'] == 'unknown'
        assert row['fields'][role]['reason'] == 'no_recognized_words'
        assert row['fields'][role]['value'] is None
    assert row['amount']['total'] == '300'


@pytest.mark.parametrize('literal,expected,reason', [
    ('0', '0', None), ('0,00', '0.00', None), ('—', None, 'printed_dash')])
def test_only_printed_zero_is_zero_and_no_total_is_recalculated(literal, expected, reason):
    record = generated(lambda raw, _: body_word(raw, '2').update(text=literal))
    row = position(pending.propose(record))
    assert row['quantity'] == expected and row['fields']['quantity']['reason'] == reason
    assert row['unit_price']['total'] == '150' and row['amount']['total'] == '300'
    native = next(source for source in record['scan_table_observations'][0]['proposal']['rows']
                  if source['source_word_ids'])
    assert row['source_diagnostics'] == native['diagnostics']
    if expected is not None:
        assert row['source_diagnostics']  # printed zero keeps the existing no-rewrite mismatch
    else:
        assert row['source_diagnostics'] == []  # unknown quantity is never multiplied


def test_shifted_source_labels_do_not_restore_values_by_column_ordinal():
    def changed(raw, geometry):
        labels = {'Ед. изм': 'Кол-во', 'Кол-во': 'Ед. изм'}
        for word in raw['words']:
            if word['box'][1] < 100 and word['text'] in labels:
                word['text'] = labels[word['text']]
    row = position(pending.propose(generated(changed)))
    assert row['unit'] is None and row['quantity'] is None
    assert row['fields']['unit']['reason'] == 'unit_grammar_unresolved'
    assert row['fields']['quantity']['reason'] == 'numeric_grammar_unresolved'


def test_shared_unit_quantity_cell_stays_unresolved_without_dropping_its_words():
    quote, geometry = owned(shared=True, guide=None)
    record = {'sha256': 'a'*64, 'pages': 1, 'scan': {},
              'scan_source_quotes': [quote],
              'scan_table_observations': [candidate.construct(quote, geometry)]}
    result = pending.propose(record)
    assert not result['positions']
    assert any(row['reason'] == 'shared_source_cell_roles_unresolved' for row in result['source_bands'])
    assert result['conservation']['input_words'] == len(quote['words'])


def test_overlapping_row_span_cell_does_not_get_one_work_owner_by_preference():
    def changed(raw, geometry):
        cell = copy.deepcopy(geometry['cells'][0])
        cell['side_stroke_indices'][1] = 2
        cell['native_pixel_quad'][2][1] = cell['native_pixel_quad'][3][1] = 230
        for corner in cell['corner_source_pixel_witnesses'][2:]:
            corner['native_intersection'][1] = corner['shared_source_pixel'][1] = 230
        geometry['cells'].append(cell)
    result = pending.propose(generated(changed))
    assert not result['positions']
    # The existing native role producer already refuses allocation to the two
    # overlapping H bands. Preserve that reason and every unassigned word.
    assert any(item.get('reason') == 'ambiguous_source_row_band'
               for item in result['pages'][0]['native_unresolved'])
    assert result['pages'][0]['words_outside_bands']
    assert all(row['row_type'] == 'unresolved' for row in result['source_bands'])


def test_continuation_uses_real_target_words_cells_and_original_header_reference():
    record = document()
    later = record['scan_source_quotes'][1]
    next(word for word in later['words'] if word['text'] == '1.1')['text'] = '2.1'
    reseal_words(later)
    import developaid_contract_scan_table_observations as tables
    geometry = tables.geometry_evidence(record['scan_table_observations'][1])
    geometry.pop('source_evidence_projection')
    record['scan_table_observations'][1] = candidate.construct(later, geometry)
    before = copy.deepcopy(record)
    result = pending.propose(record)
    continued = next(row for row in result['positions'] if row['source']['local_page_zero_based'] == 1)
    field = continued['fields']['quantity']
    assert continued['quantity'] == '0.00'
    assert field['continuation_header_source']['local_page_zero_based'] == 0
    assert field['local_page_zero_based'] == 1 and field['geometry_cell_index'] is not None
    assert field['local_field_before_continuation']['value'] is None
    assert continued['original_local_fields']['quantity']['state'] == 'unknown'
    assert record == before and pending.validate(result, record) == result


def test_repeated_printed_position_no_is_not_merged_or_counted_twice():
    result = pending.propose(document())
    assert not result['positions']
    assert sum(row['reason'] == 'printed_position_identity_not_unique'
               for row in result['source_bands']) == 2


def test_every_source_band_and_word_remains_reconstructible_and_cells_are_deduplicated():
    record = generated()
    result = pending.propose(record)
    rows = result['positions']+result['source_bands']
    assert len(rows) == result['conservation']['source_band_count']
    assert len(rows) == len(record['scan_table_observations'][0]['proposal']['rows'])
    page = result['pages'][0]
    in_bands = {wid for row in rows for wid in row['source']['source_word_ids']}
    assert in_bands | set(page['words_outside_bands']) == set(page['word_inventory'])
    assert len(page['word_inventory']) == len(record['scan_source_quotes'][0]['words'])
    assert len({cell['index'] for cell in page['source_cells']}) == len(page['source_cells'])


def test_encoded_and_legacy_body_keep_the_same_positions():
    record = generated()
    pairs = list(zip(record['scan_source_quotes'], record['scan_table_observations']))
    direct = pending.propose(record)
    encoded = copy.deepcopy(record)
    encoded.update(cache.component({
        'reader_version': 6, 'total_pages': 1, 'source_sha256': record['sha256'],
        'financial_adoption': False, 'header_approval': False}, cache.pack(pairs)))
    result = pending.propose(encoded)
    assert result['positions'] == direct['positions']
    assert pending.validate(result, encoded) == result


def test_page_identity_and_whole_source_coverage_are_explicit():
    record = generated()
    record['pages'] = 2
    result = pending.propose(record)
    assert result['source']['observed_pages'] == [0]
    assert result['source']['page_coverage_complete'] is False
    record['scan_source_quotes'] *= 2
    record['scan_table_observations'] *= 2
    with pytest.raises(pending.CandidateProblem, match='scan_rds_page_identity'):
        pending.propose(record)


def test_absent_validated_pages_are_typed_unavailable_not_an_empty_success():
    with pytest.raises(pending.CandidateProblem, match='scan_rds_source_pages_unavailable'):
        pending.propose({'sha256': 'a'*64, 'pages': 1, 'scan': {}})


def test_validated_words_with_unavailable_geometry_keep_their_unknown_page():
    record = generated()
    record['scan_table_observations'] = [candidate.construct(record['scan_source_quotes'][0], None)]
    result = pending.propose(record)
    assert result['positions'] == [] and result['source_bands'] == []
    page = result['pages'][0]
    assert page['geometry_sha256'] is None and page['source_reason']
    assert set(page['words_outside_bands']) == set(page['word_inventory'])


def test_matching_validator_uses_the_complete_source_component_and_preserved_bands():
    record = generated()
    value = pending.propose(record)
    changed = generated(lambda raw, _: body_word(raw, 'Кладка').update(text='Другая работа'))
    with pytest.raises(pending.CandidateProblem, match='scan_rds_source_proposal_differs'):
        pending.validate(value, changed)
    incomplete = copy.deepcopy(value)
    incomplete['source_bands'] = []
    with pytest.raises(pending.CandidateProblem, match='scan_rds_source_proposal_differs'):
        pending.validate(incomplete, record)


def test_existing_work_byte_node_depth_and_deadline_limits_refuse_without_partial_result():
    record = generated()
    with pytest.raises(pending.CandidateLimit):
        pending.propose(record, previous_work=roles.MAX_WORK-1)
    with pytest.raises(pending.CandidateLimit):
        pending.propose(record, deadline=time.monotonic()-1)
    with pytest.raises(pending.CandidateLimit):
        pending._bytes({'OWNED': 'x'*(1024**2)})
    with pytest.raises(pending.CandidateLimit, match='table_structure_limit'):
        pending._bytes([[None]*1000 for _ in range(100)])
    value = None
    for _ in range(34):
        value = [value]
    with pytest.raises(pending.CandidateLimit):
        pending._bytes(value)
