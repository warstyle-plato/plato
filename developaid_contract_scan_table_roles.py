"""Source-bound scan field proposals, never active estimates or accepted facts.

The caller supplies ordinary word and measured-geometry observations.  This
module performs no I/O and does not load retained diagnostic artifacts.
"""
from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re
import time

SCHEMA = 'contract-scan-table-role-proposals-v1'
MAX_WORDS = 20_000
MAX_TEXT = 2 * 1024**2
MAX_BYTES = 16 * 1024**2
MAX_RULES = 512
MAX_CELLS = 10_000
MAX_WORK = 2_000_000
SECONDS = 30
QUALITY = 85
ROLES = ('number', 'name', 'unit', 'quantity', 'unit_price.material',
         'unit_price.work', 'unit_price.total', 'amount.material', 'amount.work', 'amount.total')
SHA = re.compile(r'[a-f0-9]{64}')
NUMBER = re.compile(r'[+-]?(?:[0-9]+|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+)(?:[.,][0-9]+)?')
UNIT = re.compile(r'(?:м\s*[23²³]?|м\.?\s*п\.?|п\.?\s*м\.?|пог\.?\s*м\.?|'
                  r'шт\.?|штук[аи]?|компл\.?|комплект(?:а|ов)?|кг\.?|т\.?|'
                  r'тонн[аы]?|л\.?|литр(?:а|ов)?|маш\.?\s*час\.?|чел\.?\s*час\.?|'
                  r'м[23²³]?\s*/\s*(?:час|ч|сут)\.?)', re.I)


class RoleProblem(ValueError):
    pass


class RoleLimit(RoleProblem):
    pass


def _need(condition, reason):
    if not condition:
        raise RoleProblem(reason)


def _finite(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except (OverflowError, ValueError):
        return False


class _Budget:
    def __init__(self, deadline, previous, limit):
        _need(type(limit) is int and 0 < limit <= MAX_WORK
              and type(previous) is int and 0 <= previous <= limit, 'work_budget')
        self.deadline = min(deadline, time.monotonic() + SECONDS)
        self.used, self.limit = previous, limit

    def add(self, count=1):
        self.used += count
        if self.used > self.limit or time.monotonic() >= self.deadline:
            raise RoleLimit('scan_role_work_limit')


def _canonical(value):
    try:
        result = json.dumps(value, ensure_ascii=False, sort_keys=True,
                            separators=(',', ':'), allow_nan=False).encode()
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise RoleProblem('invalid_observation') from None
    if len(result) > MAX_BYTES:
        raise RoleLimit('scan_role_bytes_limit')
    return result


def _bbox(words):
    return [min(w['box'][0] for w in words), min(w['box'][1] for w in words),
            max(w['box'][2] for w in words), max(w['box'][3] for w in words)]


def _ordered(words):
    """Native line/word order, with spatial contradictions left unresolved."""
    groups = {}
    for word in words:
        key = word.get('ocr_identity')
        if (not isinstance(key, list) or len(key) != 5
                or not all(type(n) is int and n > 0 for n in key)):
            return None, 'invalid_native_line_identity'
        groups.setdefault(tuple(key[:4]), []).append(word)
    lines = []
    for line in groups.values():
        line = sorted(line, key=lambda w: w['ocr_identity'][4])
        if len({w['ocr_identity'][4] for w in line}) != len(line):
            return None, 'duplicate_native_word_ordinal'
        if any(a['box'][2] > b['box'][0] for a, b in zip(line, line[1:])):
            return None, 'native_order_spatial_conflict'
        lines.append(line)
    lines.sort(key=lambda line: (_bbox(line)[1], _bbox(line)[0]))
    for a, b in zip(lines, lines[1:]):
        aa, bb = _bbox(a), _bbox(b)
        if aa[3] > bb[1] and max(aa[0], bb[0]) < min(aa[2], bb[2]):
            return None, 'native_line_order_overlap'
    return [w for line in lines for w in line], None


def _label(text):
    if text.strip() == '№':
        return 'number'
    text = re.sub(r'[^\w]', '', text.casefold().replace('ё', 'е'))
    if text in ('едизм', 'единицаизмерения', 'едизмерения'):
        return 'unit'
    if text in ('колво', 'количество'):
        return 'quantity'
    if text in ('пп', 'номер', 'номерпозиции'):
        return 'number'
    if text in ('наименование', 'наименованиеработ', 'наименованиеработизатрат'):
        return 'name'
    if re.fullmatch(r'(?:стоимость|цена)(?:за|на)(?:ед|единицу|единицуизмерения)'
                    r'(?:сучетомндс|сндс)?(?:руб|рублей)?', text):
        return 'unit_price'
    if re.fullmatch(r'(?:общаястоимость|стоимостьвсего|общаясумма|сумма)'
                    r'(?:сучетомндс|сндс)?(?:руб|рублей)?', text):
        return 'amount'
    if text in ('материал', 'материалы', 'материалов'):
        return 'material'
    if text in ('работа', 'работы', 'работ'):
        return 'work'
    if text in ('всего', 'итого'):
        return 'total'
    return None


def _at(stroke, independent):
    value = stroke['slope'] * independent + stroke['intercept']
    _need(_finite(value), 'source_stroke_equation')
    return value


def _corridor(box, strokes, budget):
    """A unique pair of observed sides covering the entire label box."""
    supported = []
    for index, stroke in enumerate(strokes):
        budget.add()
        if stroke['family'] != 'v' or stroke['first'] > box[1] or stroke['stop'] < box[3]:
            continue
        a, b = _at(stroke, box[1]), _at(stroke, box[3])
        if max(a, b) >= box[0] and min(a, b) <= box[2]:
            return None
        supported.append((index, a, b))
    left = [s for s in supported if max(s[1:]) < box[0]]
    right = [s for s in supported if min(s[1:]) > box[2]]
    if not left or not right:
        return None
    # The two immediately bounding source sides must themselves be unique at
    # both ends. This never assigns a word to a nearest semantic label.
    left0 = max(s[1] for s in left)
    right0 = min(s[1] for s in right)
    ls = [s for s in left if s[1] == left0]
    rs = [s for s in right if s[1] == right0]
    if len(ls) != 1 or len(rs) != 1:
        return None
    if any(s[2] >= ls[0][2] for s in left if s[0] != ls[0][0]) or any(
            s[2] <= rs[0][2] for s in right if s[0] != rs[0][0]):
        return None
    return [ls[0][0], rs[0][0]]


def _quote(words, source, page, label_path=()):
    ordered, reason = _ordered(words)
    return {'source_sha256': source, 'local_page_zero_based': page,
            'global_original_page': None, 'source_word_ids': [w['id'] for w in words],
            'raw_quote': ' '.join(w['text'] for w in ordered) if ordered is not None else None,
            'bbox': _bbox(words) if words else None, 'order_reason': reason,
            'confidence_min': min((w['confidence'] for w in words), default=None),
            'label_path': copy.deepcopy(list(label_path))}


def _anchors(words, strokes, budget, source, page):
    lines = {}
    for word in words:
        identity = word.get('ocr_identity')
        if (isinstance(identity, list) and len(identity) == 5
                and all(type(n) is int and n > 0 for n in identity)):
            lines.setdefault(tuple(identity[:4]), []).append(word)
    anchors = []
    for line in lines.values():
        ordered, reason = _ordered(line)
        if reason:
            continue
        for begin in range(len(ordered)):
            for end in range(begin + 1, min(len(ordered), begin + 12) + 1):
                selected = ordered[begin:end]
                text = ' '.join(w['text'] for w in selected)
                budget.add(len(text) + 1)
                role = _label(text)
                if role is None:
                    continue
                box = _bbox(selected)
                sides = _corridor(box, strokes, budget)
                if sides is not None:
                    anchors.append({'role': role, 'side_stroke_indices': sides,
                                    **_quote(selected, source, page)})
    # Optional currency/tax suffixes belong to the same source label. Keep the
    # maximal literal quote; independent duplicate labels remain ambiguous.
    budget.add(len(anchors) ** 2)
    return [a for a in anchors if not any(a['role'] == b['role']
        and a['side_stroke_indices'] == b['side_stroke_indices']
        and set(a['source_word_ids']) < set(b['source_word_ids']) for b in anchors)]


def _inside(box, sides, strokes):
    left, right = [strokes[i] for i in sides]
    return (left['first'] <= box[1] and left['stop'] >= box[3]
            and right['first'] <= box[1] and right['stop'] >= box[3]
            and max(_at(left, box[1]), _at(left, box[3])) < box[0]
            and min(_at(right, box[1]), _at(right, box[3])) > box[2])


def _headers(anchors, strokes, budget):
    candidates = {role: [] for role in ROLES}
    for anchor in anchors:
        role = anchor['role']
        if role in candidates:
            candidates[role].append(anchor)
        elif role in ('material', 'work', 'total'):
            parents = []
            for parent in anchors:
                budget.add()
                if (parent['role'] in ('unit_price', 'amount')
                        and parent['bbox'][3] < anchor['bbox'][1]
                        and _inside(anchor['bbox'], parent['side_stroke_indices'], strokes)):
                    parents.append(parent)
            if len(parents) == 1:
                parent = parents[0]
                role = parent['role'] + '.' + role
                candidates[role].append({**anchor, 'role': role, 'parent': parent})
    result = {}
    for role, items in candidates.items():
        result[role] = {'state': 'unique' if len(items) == 1 else 'unknown',
                        'reason': None if len(items) == 1 else
                            'missing_source_label' if not items else 'ambiguous_source_labels',
                        'anchor': items[0] if len(items) == 1 else None,
                        'observations': items}
    return result


def _header_above_band(anchor, pair, strokes):
    """The observed header must precede this physical source band."""
    if anchor is None:
        return False
    top = strokes[pair[0]]
    box = anchor['bbox']
    if top['first'] > box[0] or top['stop'] < box[2]:
        return False
    header_bottom = max(part['bbox'][3] for part in
                        (anchor, anchor.get('parent', anchor)))
    return min(_at(top, box[0]), _at(top, box[2])) > header_bottom


def _numeric(text):
    if not isinstance(text, str) or NUMBER.fullmatch(text.strip()) is None:
        return None
    try:
        number = Decimal(re.sub(r'[ \u00a0\u202f]', '', text).replace(',', '.'))
    except InvalidOperation:
        return None
    if not number.is_finite() or len(number.as_tuple().digits) > 18 or abs(number) > 10**15:
        return None
    value = int(number) if number == number.to_integral() else float(number)
    if number != 0 and value == 0:
        return None
    return {'value': value,
            'printed_decimal': format(number, 'f')}


def _value(words, role, anchor, source, page, reason=None, *, unit_pattern=UNIT):
    path = []
    if anchor:
        if anchor.get('parent'):
            path.append(anchor['parent'])
        path.append({k: v for k, v in anchor.items() if k != 'parent'})
    quote = _quote(words, source, page, path)
    quality = [quote['confidence_min']] + [p['confidence_min'] for p in path]
    result = {**quote, 'state': 'unknown', 'value': None, 'printed_decimal': None,
              'reason': reason or quote['order_reason'], 'quality': 'needs_review',
              'role_adopted': False, 'financial_adoption': False}
    text = quote['raw_quote']
    if result['reason']:
        return result
    if not words:
        result['reason'] = 'no_recognized_words'
    elif text in ('-', '—', '–'):
        result['reason'] = 'printed_dash'
    elif role == 'unit':
        if unit_pattern.fullmatch(text):
            result.update(state='proposed', value=text)
        else:
            result['reason'] = 'unit_grammar_unresolved'
    elif role == 'number':
        if re.fullmatch(r'[0-9]+(?:[.][0-9]+)*', text):
            result.update(state='proposed', value=text)
        else:
            result['reason'] = 'number_grammar_unresolved'
    elif role == 'name':
        result.update(state='proposed', value=text)
    else:
        native_lines = {tuple(w['ocr_identity'][:4]) for w in words}
        value = _numeric(text) if len(native_lines) == 1 else None
        if value is not None:
            result.update(state='proposed', **value)
        else:
            result['reason'] = ('numeric_native_line_split_ambiguous' if len(native_lines) > 1
                                else 'numeric_grammar_unresolved')
    if result['state'] == 'proposed' and all(n is not None and n >= QUALITY for n in quality):
        result['quality'] = 'source_grammar_proposed_accuracy_unaccepted'
    return result


def _shared_unit_quantity(words, unit, quantity, source, page, budget, *, unit_pattern=UNIT):
    ordered, reason = _ordered(words)
    if reason:
        return {r: _value([], r, a, source, page, reason) |
                {'unresolved_source': _quote(words, source, page)} for r, a in
                (('unit', unit), ('quantity', quantity))}
    candidates = []
    for split in range(len(ordered) + 1):
        budget.add()
        left, right = ordered[:split], ordered[split:]
        left_text = ' '.join(w['text'] for w in left)
        right_text = ' '.join(w['text'] for w in right)
        if (left and unit_pattern.fullmatch(left_text) is None or right and (_numeric(right_text) is None
                or len({tuple(w['ocr_identity'][:4]) for w in right}) > 1)):
            continue
        if not left and not right:
            continue
        candidates.append((left, right))
    if len(candidates) != 1:
        why = 'no_recognized_words' if not words else 'ambiguous_grammar' if candidates else 'no_complete_grammar_parse'
        return {r: _value([], r, a, source, page, why) | {'unresolved_source': _quote(words, source, page)}
                for r, a in (('unit', unit), ('quantity', quantity))}
    left, right = candidates[0]
    # A unique full lexical parse also needs positive source-X alignment. No
    # midpoint or a rejected separator is used to divide a physical cell.
    def aligned(group, own, other):
        if not group:
            return True
        a, b, box = own['bbox'], other['bbox'], _bbox(group)
        return max(a[0], box[0]) < min(a[2], box[2]) and not (
            max(b[0], box[0]) <= min(b[2], box[2]))
    if not aligned(left, unit, quantity) or not aligned(right, quantity, unit):
        return {r: _value([], r, a, source, page, 'source_X_anchor_ambiguous') |
                {'unresolved_source': _quote(words, source, page)} for r, a in
                (('unit', unit), ('quantity', quantity))}
    return {'unit': _value(left, 'unit', unit, source, page, unit_pattern=unit_pattern),
            'quantity': _value(right, 'quantity', quantity, source, page)}


def _validate(observation, geometry, budget):
    _need(isinstance(observation, dict) and isinstance(geometry, dict), 'observation_shape')
    budget.add(len(_canonical(observation)) // 128 + len(_canonical(geometry)) // 128)
    p, page = observation.get('provenance'), geometry.get('page')
    _need(isinstance(p, dict) and isinstance(page, dict), 'source_binding_missing')
    raster = geometry.get('raster_source_binding')
    _need(isinstance(raster, dict) and raster.get('kind') in
          ('private_c_order_uint8_snapshot', 'immutable_png_bytes')
          and raster.get('raster_sha256') == p.get('frame_sha256')
          and raster.get('snapshot_immutable_during_observation') is True
          and raster.get('caller_mutable_array_immutability_asserted') is False,
          'immutable_raster_binding_missing')
    _need(isinstance(p.get('source_sha256'), str) and SHA.fullmatch(p['source_sha256'])
        and isinstance(p.get('frame_sha256'), str) and SHA.fullmatch(p['frame_sha256'])
        and page.get('source_sha256') == p['source_sha256']
        and page.get('raster_sha256') == p['frame_sha256']
        and type(p.get('local_page_zero_based')) is int and p['local_page_zero_based'] >= 0
        and type(page.get('page')) is int and page['page'] == p['local_page_zero_based'] + 1
        and p.get('global_original_page') is None and page.get('global_original_page') is None,
        'source_page_frame_mismatch')
    _need(isinstance(p.get('pixels'), list) and len(p['pixels']) == 2
        and all(type(n) is int and n > 0 for n in p['pixels'])
        and p['pixels'] == [page.get('width'), page.get('height')]
        and all(type(page.get(k)) is int for k in ('width', 'height', 'dpi'))
        and type(p.get('dpi')) is int and p['dpi'] == page['dpi']
        and math.prod(p['pixels']) <= 25_000_000
        and type(p.get('tsv_page_one_based')) is int and p['tsv_page_one_based'] == 1
        and type(p.get('rotation', 0)) is int and type(page.get('rotation', 0)) is int
        and p.get('rotation', 0) == page.get('rotation', 0)
        and page.get('rotation', 0) in (0, 90, 180, 270),
        'coordinate_frame_mismatch')
    words = observation.get('words')
    _need(isinstance(words, list) and len(words) <= MAX_WORDS, 'word_count')
    ids, valid, rejected, total = set(), [], [], 0
    for word in words:
        budget.add()
        _need(isinstance(word, dict), 'word_shape')
        wid = word.get('id')
        _need(isinstance(wid, str) and re.fullmatch(r'(?:p:[0-9]{1,5}:)?w:[0-9]{1,9}', wid)
              and wid not in ids, 'word_identity')
        if wid.startswith('p:'):
            _need(int(wid.split(':')[1]) == p['local_page_zero_based'], 'word_page_mismatch')
        _need(type(word.get('tsv_line')) is int and word['tsv_line'] > 0
              and int(wid.split(':')[-1]) == word['tsv_line'], 'word_line_mismatch')
        ids.add(wid)
        _need(isinstance(word.get('text'), str) and len(word['text']) <= 500
              and _finite(word.get('confidence')), 'word_text_or_quality')
        total += len(word['text'])
        box = word.get('box')
        _need(not isinstance(box, list) or len(box) != 4 or all(_finite(n) for n in box),
              'word_box_numeric_type')
        identity = word.get('ocr_identity')
        _need(not isinstance(identity, list) or not identity or identity[0] == 1, 'word_OCR_page_mismatch')
        if (isinstance(box, list) and len(box) == 4 and all(_finite(n) for n in box)
                and 0 <= box[0] < box[2] <= page['width']
                and 0 <= box[1] < box[3] <= page['height'] and not word.get('input_issue')):
            valid.append(word)
        else:
            rejected.append({'word_id': wid, 'reason': 'invalid_word_box_or_input_issue'})
    if total > MAX_TEXT:
        raise RoleLimit('scan_role_text_limit')
    strokes, cells = geometry.get('strokes', []), geometry.get('cells', [])
    _need(isinstance(strokes, list) and len(strokes) <= MAX_RULES
          and isinstance(cells, list) and len(cells) <= MAX_CELLS, 'geometry_count')
    for s in strokes:
        budget.add()
        _need(isinstance(s, dict) and s.get('family') in ('h', 'v')
              and all(_finite(s.get(k)) for k in ('slope', 'intercept', 'first', 'stop'))
              and s['first'] < s['stop'] and type(s.get('observed_samples')) is int
              and 0 < s['observed_samples'] <= 25_000_000, 'source_stroke_missing')
        endpoints = s.get('endpoints')
        _need(isinstance(endpoints, list) and len(endpoints) == 2 and all(
            isinstance(point, list) and len(point) == 2 and all(_finite(n) for n in point)
            and 0 <= point[0] <= page['width'] and 0 <= point[1] <= page['height']
            for point in endpoints), 'source_stroke_endpoints')
    return p, valid, rejected, strokes, cells


def build_pending(observation, geometry, *, deadline=None, max_work=MAX_WORK):
    return _build_pending(observation, geometry, deadline=deadline, max_work=max_work)


def _build_pending(observation, geometry, *, deadline=None, max_work=MAX_WORK, _candidate=False):
    """Propose cited source roles from WORD+measured geometry, without adoption.

    Limits can only shrink. Caller deadline and charged geometry work are part
    of the same bounded operation; failures never return partial fresh results.
    """
    if _candidate:
        from developaid_contract_scan_table_candidate import SCHEMA as schema, UNIT as unit_pattern
        from developaid_contract_scan_table_candidate import _coalesce, _guide_annotations, _annotation_row
        from developaid_contract_scan_table_candidate import _CellMembership, _closed_cells
    else:
        schema, unit_pattern = SCHEMA, UNIT
    _need(deadline is None or _finite(deadline), 'deadline')
    _need(isinstance(observation, dict), 'observation_shape')
    _need(observation.get('content_sha256') == hashlib.sha256(_canonical(
        {key: value for key, value in observation.items() if key != 'content_sha256'})).hexdigest(),
        'word_observation_digest_mismatch')
    validation = geometry.get('full_resolution_validation') if isinstance(geometry, dict) else None
    _need(validation is None or isinstance(validation, dict), 'geometry_work_record')
    previous = (validation or {}).get('charged_geometry_work', 0)
    budget = _Budget(deadline if deadline is not None else time.monotonic() + SECONDS, previous, max_work)
    if geometry is None:
        _need(isinstance(observation, dict) and isinstance(observation.get('provenance'), dict),
              'source_binding_missing')
        p = observation['provenance']
        _need(isinstance(p.get('source_sha256'), str) and SHA.fullmatch(p['source_sha256'])
              and isinstance(p.get('frame_sha256'), str) and SHA.fullmatch(p['frame_sha256'])
              and type(p.get('local_page_zero_based')) is int and p['local_page_zero_based'] >= 0
              and p.get('global_original_page') is None, 'source_binding_missing')
        budget.add(len(_canonical(observation)))
        return {'schema': schema, 'state': 'pending_source_review',
                'source_sha256': p['source_sha256'], 'frame_sha256': p['frame_sha256'],
                'local_page_zero_based': p['local_page_zero_based'], 'global_original_page': None,
                'word_observation_sha256': observation['content_sha256'],
                'geometry_observation_sha256': None,
                'rows': [], 'header_roles': {}, 'reason': 'geometry_unavailable',
                'financial_adoption': False, 'calculation_eligible': False,
                'header_approval': False, 'text_accuracy_accepted': False,
                'work_identity_confirmed': False, 'charged_work': budget.used}
    p, words, rejected, strokes, cells = _validate(observation, geometry, budget)
    source, page = p['source_sha256'], p['local_page_zero_based']
    anchors = _anchors(words, strokes, budget, source, page)
    if _candidate:
        membership = _CellMembership(_closed_cells(geometry,budget), observation['words'],
                                     strokes,geometry['page'],budget)
        anchors = _coalesce(anchors, words, geometry, budget, membership)
    headers = _headers(anchors, strokes, budget)
    bound = {r: v['anchor'] for r, v in headers.items() if v['state'] == 'unique'}
    result = {'schema': schema, 'state': 'pending_source_review',
              'source_sha256': source, 'local_page_zero_based': page, 'global_original_page': None,
              'frame_sha256': p['frame_sha256'], 'model_status': p.get('model_status'),
              'word_observation_sha256': observation['content_sha256'],
              'geometry_observation_sha256': hashlib.sha256(_canonical(geometry)).hexdigest(),
              'raster_source_binding': copy.deepcopy(geometry['raster_source_binding']),
              'financial_adoption': False, 'calculation_eligible': False, 'header_approval': False,
              'text_accuracy_accepted': False, 'header_roles': headers, 'rows': [],
              'unresolved': rejected, 'work_identity_confirmed': False}
    if not cells or (not bound and not _candidate):
        result['reason'] = 'no_supported_table_headers' if not bound else 'no_measured_row_bands'
        result['charged_work'] = budget.used
        _canonical(result)
        return result
    if not bound:
        # A continuation can have closed source bands without a repeated
        # local caption. Retain the physical bands for source review, with
        # every semantic role unknown; never copy a prior page's header.
        result['reason']='no_supported_table_headers'
    # A band is a source H-pair, never a position/work number. The diagnostic
    # row_slot/column_slot labels are deliberately not read.
    bands = {}
    for cell_index,cell in enumerate(cells):
        budget.add()
        _need(isinstance(cell, dict), 'source_cell_shape')
        sides = cell.get('side_stroke_indices') if isinstance(cell, dict) else None
        if cell.get('four_observed_borders') is not True:
            result['unresolved'].append({'geometry_cell_index': cell_index,
                                         'reason': 'source_cell_not_closed'})
            continue
        corners = cell.get('corner_source_pixel_witnesses')
        _need(isinstance(sides, list) and len(sides) == 4
            and all(type(i) is int and 0 <= i < len(strokes) for i in sides)
            and len(set(sides)) == 4
            and [strokes[i]['family'] for i in sides] == ['h', 'h', 'v', 'v']
            and isinstance(corners, list) and len(corners) == 4
            and all(isinstance(c, dict) and isinstance(c.get('native_intersection'), list)
                and len(c['native_intersection']) == 2 and all(_finite(n) for n in c['native_intersection'])
                and 0 <= c['native_intersection'][0] < geometry['page']['width']
                and 0 <= c['native_intersection'][1] < geometry['page']['height']
                and isinstance(c.get('shared_source_pixel'), list) and len(c['shared_source_pixel']) == 2
                and all(type(n) is int for n in c['shared_source_pixel'])
                and 0 <= c['shared_source_pixel'][0] < geometry['page']['width']
                and 0 <= c['shared_source_pixel'][1] < geometry['page']['height'] for c in corners),
            'source_cell_borders_missing')
        bands.setdefault(tuple(sides[:2]), []).append(sides[2:])
    if not bands:
        result['reason'] = 'no_measured_row_bands'
    anchor_ids = {wid for header in headers.values() for a in header['observations']
                  for part in (a, a.get('parent', {})) for wid in part.get('source_word_ids', [])}
    body = [w for w in words if w['id'] not in anchor_ids]
    allocations = {pair: [] for pair in bands}
    for word in body:
        matching = []
        for pair, corridors in bands.items():
            budget.add(1 if _candidate else len(corridors) + 1)
            top, bottom = [strokes[i] for i in pair]
            b = word['box']
            if (top['first'] <= b[0] and top['stop'] >= b[2]
                    and bottom['first'] <= b[0] and bottom['stop'] >= b[2]
                    and max(_at(top, b[0]), _at(top, b[2])) < b[1]
                    and min(_at(bottom, b[0]), _at(bottom, b[2])) > b[3]):
                if _candidate:
                    budget.add(len(corridors))
                if any(_inside(b, sides, strokes) for sides in corridors):
                    matching.append(pair)
        if len(matching) == 1:
            allocations[matching[0]].append(word)
        else:
            result['unresolved'].append({'word_id': word['id'], 'reason':
                'ambiguous_source_row_band' if matching else 'no_unique_source_row_band'})
    annotations = _guide_annotations(words, geometry, headers, budget, membership) if _candidate else {}
    annotation_ids = set()
    assigned = set()
    for pair, rowwords in allocations.items():
        if pair in annotations:
            annotation = annotations[pair]
            _need(set(annotation['source_word_ids']) == {w['id'] for w in rowwords}, 'annotation_word_coverage')
            result['rows'].append(_annotation_row(annotation, rowwords, headers, source, page))
            annotation_ids.update(annotation['source_word_ids'])
            continue
        fields = {}
        for role in ROLES:
            anchor = bound.get(role)
            candidates = [w for w in rowwords if anchor and _inside(w['box'], anchor['side_stroke_indices'], strokes)]
            budget.add(len(rowwords))
            below = _header_above_band(anchor, pair, strokes)
            fields[role] = _value(candidates if below else [], role, anchor, source, page,
                headers[role]['reason'] if anchor is None else
                    'header_not_above_source_band' if not below else None, unit_pattern=unit_pattern)
            if anchor is not None and not below:
                fields[role]['unresolved_source'] = _quote(candidates, source, page)
        unit, quantity = bound.get('unit'), bound.get('quantity')
        if unit and quantity and unit['side_stroke_indices'] == quantity['side_stroke_indices']:
            shared = [w for w in rowwords if _inside(w['box'], unit['side_stroke_indices'], strokes)]
            if _header_above_band(unit, pair, strokes) and _header_above_band(quantity, pair, strokes):
                fields.update(_shared_unit_quantity(shared, unit, quantity, source, page, budget, unit_pattern=unit_pattern))
            else:
                for role, anchor in (('unit', unit), ('quantity', quantity)):
                    reason = ('shared_header_relation_unresolved' if _header_above_band(anchor, pair, strokes)
                              else 'header_not_above_source_band')
                    fields[role] = _value([], role, anchor, source, page, reason) | {
                        'unresolved_source': _quote(shared, source, page)}
        usage = {}
        for role, field in fields.items():
            for wid in field['source_word_ids']:
                usage.setdefault(wid, []).append(role)
        conflicts = {wid for wid, roles in usage.items() if len(roles) != 1}
        if conflicts:
            for role, field in fields.items():
                if conflicts.intersection(field['source_word_ids']):
                    fields[role] = _value([], role, bound.get(role), source, page,
                        'ambiguous_field_corridors') | {'unresolved_source': field}
        for role, field in fields.items():
            field['source_H_stroke_pair'] = list(pair)
            field['source_V_stroke_pair'] = (copy.deepcopy(bound[role]['side_stroke_indices'])
                                             if role in bound else None)
        kept = [wid for field in fields.values() for wid in field['source_word_ids']]
        _need(not assigned.intersection(kept) and len(kept) == len(set(kept)), 'word_assigned_twice')
        assigned.update(kept)
        diagnostics = []
        q = fields['quantity']['printed_decimal']
        for component in ('material', 'work', 'total'):
            price, amount = fields['unit_price.' + component], fields['amount.' + component]
            if q is not None and price['printed_decimal'] is not None and amount['printed_decimal'] is not None:
                if Decimal(q) * Decimal(price['printed_decimal']) != Decimal(amount['printed_decimal']):
                    diagnostics.append({'reason': 'printed_product_differs_no_rewrite',
                        'component': component, 'source_fields_unchanged': True})
        result['rows'].append({'source_H_stroke_pair': list(pair), 'kind': 'source_band_not_confirmed_work',
            'source_word_ids': [w['id'] for w in rowwords], 'fields': fields,
            'unresolved_word_ids': [w['id'] for w in rowwords if w['id'] not in kept],
            'diagnostics': diagnostics, 'financial_adoption': False, 'calculation_eligible': False})
    result['word_conservation'] = {'input': len(observation['words']), 'proposed_once': len(assigned),
        'header_source_ids': sorted(anchor_ids), 'unresolved_body_ids': sorted({w['id'] for w in body} - assigned)}
    if _candidate:
        result['word_conservation']['annotation_source_ids'] = sorted(annotation_ids)
        result['word_conservation']['unresolved_body_ids'] = sorted(
            {w['id'] for w in body} - assigned - annotation_ids)
    result['layout'] = 'unlabelled_source_bands' if not bound else 'ten_labelled_roles' if len(bound) == 10 else 'nine_labelled_roles' if (
        len(bound) == 9 and 'unit_price.total' not in bound) else 'partial_labelled_roles'
    result['charged_work'] = budget.used
    result['content_sha256'] = hashlib.sha256(_canonical(result)).hexdigest()
    return result
