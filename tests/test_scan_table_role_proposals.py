"""Owned observations only: no PDF, pixels, OCR, model or retained source calls."""
import copy
import hashlib
import json
import time

import pytest

import developaid_contract_scan_table_roles as roles


def seal(obs):
    body = {k: v for k, v in obs.items() if k != 'content_sha256'}
    obs['content_sha256'] = hashlib.sha256(json.dumps(body, ensure_ascii=False,
        sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return obs


def owned(*, nine=False, shared=False, native=False):
    source, frame = 'a' * 64, 'b' * 64
    obs = {'provenance': {'source_sha256': source, 'frame_sha256': frame,
        'local_page_zero_based': 0, 'global_original_page': None,
        'tsv_page_one_based': 1, 'pixels': [1200, 250], 'rotation': 0, 'dpi': 300,
        'model_status': 'owned_accuracy_unaccepted'}, 'words': []}
    geo = {'page': {'source_sha256': source, 'raster_sha256': frame,
        'page': 1, 'global_original_page': None, 'width': 1200, 'height': 250,
        'rotation': 0, 'dpi': 300}, 'strokes': [], 'cells': [],
        'raster_source_binding': {'kind': 'immutable_png_bytes', 'raster_sha256': frame,
            'snapshot_immutable_during_observation': True,
            'caller_mutable_array_immutability_asserted': False},
        'full_resolution_validation': {'charged_geometry_work': 10}}

    def stroke(family, position, start=0):
        index = len(geo['strokes'])
        geo['strokes'].append({'family': family, 'slope': 0, 'intercept': position,
            'first': start, 'stop': 1200 if family == 'h' else 250,
            'observed_samples': 100, 'hypothesis': index,
            'endpoints': [[0, position], [1200, position]] if family == 'h'
                else [[position, start], [position, 250]]})
        return index

    hs = [stroke('h', y) for y in (110, 170, 230)]
    columns = ['number', 'name', 'unit', 'quantity', 'unit_price.material', 'unit_price.work']
    if not nine:
        columns += ['unit_price.total']
    columns += ['amount.material', 'amount.work', 'amount.total']
    xs = [0, 100, 300] + list(range(400, 400 + (len(columns) - 2) * 100, 100))
    spans = {role: (xs[i], xs[i + 1]) for i, role in enumerate(columns)}
    vs = {}
    parents = [spans['unit_price.material'][0], spans['amount.material'][0], xs[-1]]
    for x in xs:
        if shared and x == 400:
            continue
        first = 50 if x > 500 and x not in parents else 0
        vs[x] = stroke('v', x, first)
    body_xs = [x for x in xs if not shared or x != 400]
    for top, bottom in zip(hs, hs[1:]):
        for left, right in zip(body_xs, body_xs[1:]):
            quad = [[left, geo['strokes'][top]['intercept']],
                    [right, geo['strokes'][top]['intercept']],
                    [right, geo['strokes'][bottom]['intercept']],
                    [left, geo['strokes'][bottom]['intercept']]]
            geo['cells'].append({'side_stroke_indices': [top, bottom, vs[left], vs[right]],
                'corner_source_pixel_witnesses': [{'native_intersection': p,
                    'shared_source_pixel': list(p)} for p in quad],
                'four_observed_borders': True, 'native_pixel_quad': quad,
                'row_slot': 999, 'column_slot': -77})

    def word(text, box, line, ordinal=1, confidence=95):
        number = len(obs['words']) + 2
        value = {'id': ('p:0:' if native else '') + 'w:' + str(number),
            'tsv_line': number, 'ocr_identity': [1, 1, 1, line, ordinal],
            'text': text, 'box': list(box), 'confidence': confidence}
        obs['words'].append(value)
        return value

    labels = {'number': '№', 'name': 'Наименование работ', 'unit': 'Ед. изм',
              'quantity': 'Кол-во', 'material': 'Материал', 'work': 'Работа', 'total': 'ВСЕГО'}
    line = 1
    for role in columns:
        a, b = spans[role]
        word(labels.get(role, labels.get(role.split('.')[-1])), [a + 12, 70, b - 12, 88], line)
        line += 1
    for parent, label in [('unit_price', 'Стоимость за ед., с учетом НДС (руб.)'),
                          ('amount', 'Общая стоимость, с учетом НДС (руб.)')]:
        first = spans[parent + '.material'][0]
        last = spans[parent + ('.work' if nine and parent == 'unit_price' else '.total')][1]
        word(label, [first + 10, 20, last - 10, 40], line)
        line += 1
    values = {'number': '1.1', 'name': 'Кладка', 'unit': 'м2', 'quantity': '2',
        'unit_price.material': '100', 'unit_price.work': '50', 'unit_price.total': '150',
        'amount.material': '200', 'amount.work': '100', 'amount.total': '300'}
    body = {}
    for role in columns:
        a, b = spans[role]
        body[role] = word(values[role], [a + 25, 130, b - 25, 145], 100, len(body) + 1)
    seal(obs)
    return obs, geo, body


def first(obs, geo):
    seal(obs)
    result = roles.build_pending(obs, geo)
    assert result['financial_adoption'] is result['calculation_eligible'] is False
    assert result['work_identity_confirmed'] is False
    return result, result['rows'][0]['fields']


def test_ten_source_roles_full_lineage_and_no_adoption():
    obs, geo, _ = owned(native=True)
    before = copy.deepcopy((obs, geo))
    result, fields = first(obs, geo)
    assert result['layout'] == 'ten_labelled_roles'
    assert fields['quantity']['value'] == 2
    assert fields['amount.total']['value'] == 300
    assert fields['unit_price.total']['value'] == 150
    assert fields['amount.work']['label_path'][0]['role'] == 'amount'
    assert fields['amount.work']['label_path'][1]['role'] == 'amount.work'
    assert fields['amount.work']['source_word_ids'] and fields['amount.work']['bbox']
    assert result['word_observation_sha256'] == obs['content_sha256']
    assert result['geometry_observation_sha256'] == hashlib.sha256(json.dumps(geo,
        ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    assert result['rows'][1]['fields']['quantity']['value'] is None
    assert before == (obs, geo)


def test_nine_labels_missing_unit_total_is_unknown_not_zero_or_sum():
    obs, geo, _ = owned(nine=True)
    result, fields = first(obs, geo)
    assert result['layout'] == 'nine_labelled_roles'
    assert fields['unit_price.total']['value'] is None
    assert fields['unit_price.total']['reason'] == 'missing_source_label'
    assert fields['amount.total']['value'] == 300


@pytest.mark.parametrize('native', [False, True])
def test_shared_unit_quantity_unique_grammar_source_anchor(native):
    obs, geo, body = owned(shared=True, native=native)
    _, fields = first(obs, geo)
    assert fields['unit']['value'] == 'м2' and fields['quantity']['value'] == 2
    assert fields['unit']['source_word_ids'] == [body['unit']['id']]
    assert fields['quantity']['source_word_ids'] == [body['quantity']['id']]


@pytest.mark.parametrize('text', ['п. м.', 'маш. час.', 'комплект'])
def test_shared_full_multiword_unit_grammar(text):
    obs, geo, body = owned(shared=True)
    body['unit']['text'] = text
    _, fields = first(obs, geo)
    assert fields['unit']['value'] == text and fields['quantity']['value'] == 2


@pytest.mark.parametrize('removed,other', [('quantity', 'unit'), ('unit', 'quantity')])
def test_shared_unit_only_or_quantity_only_never_invents_other(removed, other):
    obs, geo, body = owned(shared=True)
    obs['words'].remove(body[removed])
    _, fields = first(obs, geo)
    assert fields[removed]['value'] is None
    assert fields[other]['value'] is not None


@pytest.mark.parametrize('text', ['0', '0,00', '1 234,50', '-2.5'])
def test_printed_numeric_values_preserved(text):
    obs, geo, body = owned(shared=True)
    body['quantity']['text'] = text
    _, fields = first(obs, geo)
    assert fields['quantity']['state'] == 'proposed'
    assert fields['quantity']['raw_quote'] == text
    assert fields['quantity']['printed_decimal'] is not None


@pytest.mark.parametrize('unit,quantity,why', [('3', '4', 'no_complete_grammar_parse'),
    ('м', '2', 'ambiguous_grammar'), ('м2', '12O', 'no_complete_grammar_parse'),
    ('м2', '—', 'no_complete_grammar_parse')])
def test_full_grammar_ambiguity_guide_bad_OCR_preserved(unit, quantity, why):
    obs, geo, body = owned(shared=True)
    body['unit']['text'], body['quantity']['text'] = unit, quantity
    _, fields = first(obs, geo)
    assert fields['unit']['value'] is fields['quantity']['value'] is None
    assert fields['quantity']['reason'] == why
    assert set(fields['quantity']['unresolved_source']['source_word_ids']) == {
        body['unit']['id'], body['quantity']['id']}


def test_shared_unit_quantity_bridge_cannot_choose_nearest_anchor():
    obs, geo, body = owned(shared=True)
    body['unit']['box'][2] = 450  # Crosses both observed label X anchors.
    _, fields = first(obs, geo)
    assert fields['unit']['value'] is fields['quantity']['value'] is None


@pytest.mark.parametrize('text,expected', [('0', 0), ('—', None), ('-', None)])
def test_money_zero_dash_are_distinct(text, expected):
    obs, geo, body = owned()
    body['amount.material']['text'] = text
    _, fields = first(obs, geo)
    assert fields['amount.material']['value'] == expected
    assert fields['amount.material']['raw_quote'] == text


def test_low_quality_proposal_never_raises_confidence_or_accepts():
    obs, geo, body = owned()
    body['quantity']['confidence'] = 84.99
    _, fields = first(obs, geo)
    assert fields['quantity']['value'] == 2
    assert fields['quantity']['quality'] == 'needs_review'
    assert fields['quantity']['confidence_min'] == 84.99
    assert fields['quantity']['financial_adoption'] is False


def test_low_quality_parent_label_remains_needs_review():
    obs, geo, _ = owned()
    next(w for w in obs['words'] if w['text'].startswith('Стоимость за'))['confidence'] = 84
    _, fields = first(obs, geo)
    assert fields['unit_price.work']['value'] == 50
    assert fields['unit_price.work']['quality'] == 'needs_review'
    assert fields['unit_price.work']['label_path'][0]['confidence_min'] == 84


def test_duplicate_header_and_missing_parent_stay_unknown():
    obs, geo, _ = owned()
    header = next(w for w in obs['words'] if w['text'] == 'Кол-во')
    duplicate = copy.deepcopy(header)
    duplicate.update(id='w:999', tsv_line=999, ocr_identity=[1, 1, 1, 99, 1])
    duplicate['box'][1:4:2] = [95, 105]
    obs['words'].append(duplicate)
    obs['words'] = [w for w in obs['words'] if not w['text'].startswith('Стоимость за')]
    result, fields = first(obs, geo)
    assert result['header_roles']['quantity']['reason'] == 'ambiguous_source_labels'
    assert fields['quantity']['value'] is None
    assert fields['unit_price.work']['value'] is None
    assert fields['amount.work']['value'] == 100


def test_no_table_labels_is_controlled_unresolved_component():
    obs, geo, _ = owned()
    obs['words'] = [w for w in obs['words'] if w['ocr_identity'][3] == 100]
    seal(obs)
    result = roles.build_pending(obs, geo)
    assert result['rows'] == [] and result['reason'] == 'no_supported_table_headers'


def test_no_geometry_is_controlled_source_bound_unresolved():
    obs, _, _ = owned()
    result = roles.build_pending(obs, None)
    assert result['rows'] == [] and result['reason'] == 'geometry_unavailable'
    assert result['source_sha256'] == obs['provenance']['source_sha256']
    assert result['financial_adoption'] is False


@pytest.mark.parametrize('change', ['source', 'page', 'frame', 'wordpage', 'OCRpage', 'rotation'])
def test_source_page_frame_and_native_word_binding(change):
    obs, geo, body = owned(native=True)
    if change == 'source': geo['page']['source_sha256'] = 'c' * 64
    if change == 'page': geo['page']['page'] = 2
    if change == 'frame': geo['page']['raster_sha256'] = 'c' * 64
    if change == 'wordpage': body['unit']['id'] = 'p:1:w:999'
    if change == 'OCRpage': body['unit']['ocr_identity'][0] = 2
    if change == 'rotation': geo['page']['rotation'] = 90
    with pytest.raises(roles.RoleProblem): roles.build_pending(obs, geo)


def test_same_rotated_frame_binding_uses_measured_coordinates():
    obs, geo, _ = owned(native=True)
    obs['provenance']['rotation'] = geo['page']['rotation'] = 90
    _, fields = first(obs, geo)
    assert fields['quantity']['value'] == 2


def test_side_native_support_required_for_open_header_corridor():
    obs, geo, _ = owned()
    for stroke in geo['strokes']:
        if stroke['family'] == 'v': stroke['first'] = 100
    result = roles.build_pending(obs, geo)
    assert result['rows'] == [] and result['reason'] == 'no_supported_table_headers'


def test_missing_cell_corner_witness_cannot_be_declared_observed():
    obs, geo, _ = owned()
    geo['cells'][0]['corner_source_pixel_witnesses'] = []
    with pytest.raises(roles.RoleProblem, match='source_cell_borders_missing'):
        roles.build_pending(obs, geo)


def test_unclosed_cell_is_unknown_instead_of_fabricated_border():
    obs, geo, _ = owned()
    geo['cells'][0]['four_observed_borders'] = False
    result, _ = first(obs, geo)
    assert any(x['reason'] == 'source_cell_not_closed' for x in result['unresolved'])


def test_word_touching_H_boundary_not_assigned_to_either_row():
    obs, geo, body = owned()
    body['quantity']['box'][1] = 110
    result, fields = first(obs, geo)
    assert fields['quantity']['value'] is None
    assert body['quantity']['id'] in result['word_conservation']['unresolved_body_ids']


def test_native_ordinal_X_conflict_not_corrected_by_sorting():
    obs, geo, body = owned(shared=True)
    body['unit']['ocr_identity'][4], body['quantity']['ocr_identity'][4] = 4, 3
    _, fields = first(obs, geo)
    assert fields['unit']['value'] is fields['quantity']['value'] is None
    assert fields['quantity']['reason'] == 'native_order_spatial_conflict'


def test_duplicate_word_identity_refused():
    obs, geo, _ = owned()
    obs['words'].append(copy.deepcopy(obs['words'][0]))
    seal(obs)  # Reach identity validation after a producer digest has been checked.
    with pytest.raises(roles.RoleProblem, match='word_identity'):
        roles.build_pending(obs, geo)


def test_role_uses_parent_label_not_money_column_ordinal():
    obs, geo, _ = owned()
    a = next(w for w in obs['words'] if w['text'].startswith('Стоимость за'))
    b = next(w for w in obs['words'] if w['text'].startswith('Общая стоимость'))
    a['text'], b['text'] = b['text'], a['text']
    _, fields = first(obs, geo)
    assert fields['amount.material']['value'] == 100
    assert fields['unit_price.material']['value'] == 200


def test_diagnostic_slot_numbers_do_not_change_role_mapping():
    obs, geo, _ = owned()
    before = roles.build_pending(obs, geo)
    for cell in geo['cells']: cell.update(row_slot=1, column_slot=1)
    assert roles.build_pending(obs, geo)['rows'] == before['rows']


def test_source_printed_product_difference_is_not_rewritten():
    obs, geo, body = owned()
    body['quantity']['text'] = '2,333'
    body['amount.material']['text'] = '234'
    result, fields = first(obs, geo)
    assert fields['amount.material']['value'] == 234
    assert fields['quantity']['printed_decimal'] == '2.333'
    assert result['rows'][0]['diagnostics'][0]['reason'] == 'printed_product_differs_no_rewrite'


def test_remaining_work_and_deadline_cannot_be_extended():
    obs, geo, _ = owned()
    with pytest.raises(roles.RoleLimit): roles.build_pending(obs, geo, max_work=11)
    with pytest.raises(roles.RoleLimit): roles.build_pending(obs, geo, deadline=time.monotonic() - 1)
    with pytest.raises(roles.RoleProblem): roles.build_pending(obs, geo, max_work=roles.MAX_WORK + 1)
    geo['full_resolution_validation']['charged_geometry_work'] = roles.MAX_WORK
    with pytest.raises(roles.RoleLimit): roles.build_pending(obs, geo)


def test_nonfinite_quality_refused():
    obs, geo, body = owned()
    body['quantity']['confidence'] = float('nan')
    with pytest.raises(roles.RoleProblem): roles.build_pending(obs, geo)


def test_old_mutable_frame_assertion_does_not_replace_immutable_binding():
    obs, geo, _ = owned()
    geo.pop('raster_source_binding')
    geo['source_frame_unchanged'] = True
    with pytest.raises(roles.RoleProblem, match='immutable_raster_binding_missing'):
        roles.build_pending(obs, geo)


def test_tiny_nonzero_source_number_does_not_underflow_to_zero():
    obs, geo, body = owned()
    body['quantity']['text'] = '0.' + '0' * 330 + '1'
    _, fields = first(obs, geo)
    assert fields['quantity']['value'] is None
    assert fields['quantity']['reason'] == 'numeric_grammar_unresolved'


def test_bad_native_line_identity_preserved_unknown_not_sorted():
    obs, geo, body = owned()
    body['quantity']['ocr_identity'] = [1, [], 1, 100, 4]
    _, fields = first(obs, geo)
    assert fields['quantity']['value'] is None
    assert fields['quantity']['reason'] == 'invalid_native_line_identity'


def test_every_field_retains_source_H_V_and_label_token_lineage():
    obs, geo, _ = owned(shared=True)
    result, fields = first(obs, geo)
    for role, field in fields.items():
        assert field['source_H_stroke_pair'] == result['rows'][0]['source_H_stroke_pair']
        assert field['source_V_stroke_pair'] == result['header_roles'][role]['anchor']['side_stroke_indices']
        assert field['label_path'] and field['source_word_ids']


@pytest.mark.parametrize('text', ['100 м²', 'м2', '1 23', '1,234.56'])
def test_unit_or_incomplete_ambiguous_number_not_quantity(text):
    obs, geo, body = owned()
    body['quantity']['text'] = text
    _, fields = first(obs, geo)
    assert fields['quantity']['value'] is None


def test_separate_native_numeric_lines_not_concatenated_to_thousands():
    obs, geo, body = owned()
    value = body['quantity']
    value['text'] = '1'
    value['box'] = [425, 120, 440, 132]
    other = copy.deepcopy(value)
    other.update(id='w:999', tsv_line=999, text='234', box=[425, 140, 465, 152],
                 ocr_identity=[1, 1, 1, 101, 1])
    obs['words'].append(other)
    _, fields = first(obs, geo)
    assert fields['quantity']['value'] is None
    assert fields['quantity']['reason'] == 'numeric_native_line_split_ambiguous'


def test_duplicate_source_corridor_not_resolved_by_proximity():
    obs, geo, _ = owned()
    side = next(s for s in geo['strokes'] if s['family'] == 'v' and s['intercept'] == 300)
    geo['strokes'].append(copy.deepcopy(side))
    result, fields = first(obs, geo)
    assert result['header_roles']['unit']['state'] == 'unknown'
    assert fields['unit']['value'] is None


def test_crossed_label_corridor_does_not_guess_header():
    obs, geo, _ = owned()
    side = next(s for s in geo['strokes'] if s['family'] == 'v' and s['intercept'] == 400)
    side.update(slope=-1, intercept=450)
    result, fields = first(obs, geo)
    assert result['header_roles']['unit']['state'] == 'unknown'
    assert fields['unit']['value'] is None


def test_word_digest_changed_without_producer_update_is_refused():
    obs, geo, body = owned()
    body['quantity']['text'] = '999'
    with pytest.raises(roles.RoleProblem, match='word_observation_digest_mismatch'):
        roles.build_pending(obs, geo)


@pytest.mark.parametrize('bad', [True, float('inf'), 10 ** 400])
@pytest.mark.parametrize('where', ['confidence', 'box', 'stroke_endpoint'])
def test_bool_nonfinite_huge_numeric_boundaries(bad, where):
    obs, geo, body = owned()
    if where == 'confidence': body['quantity']['confidence'] = bad
    if where == 'box': body['quantity']['box'][0] = bad
    if where == 'stroke_endpoint': geo['strokes'][0]['endpoints'][0][0] = bad
    if bad != float('inf'): seal(obs)
    with pytest.raises(roles.RoleProblem): roles.build_pending(obs, geo)


@pytest.mark.parametrize('shared', [False, True])
def test_field_above_its_source_header_is_unknown_with_original_quote(shared):
    obs, geo, body = owned(shared=shared)
    header = next(w for w in obs['words'] if w['text'] == 'Кол-во')
    header['box'][1], header['box'][3] = 200, 218
    result, fields = first(obs, geo)
    field = fields['quantity']
    assert field['value'] is None and field['reason'] == 'header_not_above_source_band'
    assert body['quantity']['id'] in field['unresolved_source']['source_word_ids']
    assert body['quantity']['id'] in result['rows'][0]['unresolved_word_ids']
    assert field['label_path'][0]['bbox'][1:] == header['box'][1:]


def test_source_band_overlapping_header_is_unknown_even_when_number_below_text():
    obs, geo, body = owned()
    geo['strokes'][0]['intercept'] = 60
    geo['strokes'][0]['endpoints'] = [[0, 60], [1200, 60]]
    for cell in geo['cells']:
        if cell['side_stroke_indices'][0] == 0:
            for index in (0, 1):
                cell['native_pixel_quad'][index][1] = 60
                cell['corner_source_pixel_witnesses'][index]['native_intersection'][1] = 60
                cell['corner_source_pixel_witnesses'][index]['shared_source_pixel'][1] = 60
    _, fields = first(obs, geo)
    assert body['quantity']['box'][1] > 88  # Token itself follows the label.
    assert fields['quantity']['value'] is None  # Physical band does not.
    assert fields['quantity']['reason'] == 'header_not_above_source_band'


def test_money_field_above_corresponding_leaf_parent_path_not_proposed():
    obs, geo, body = owned()
    leaf = next(w for w in obs['words'] if w['text'] == 'Материал' and w['box'][0] > 800)
    leaf['box'][1], leaf['box'][3] = 200, 218
    _, fields = first(obs, geo)
    assert fields['amount.material']['value'] is None
    assert fields['amount.material']['reason'] == 'header_not_above_source_band'
    assert body['amount.material']['id'] in fields['amount.material']['unresolved_source']['source_word_ids']
