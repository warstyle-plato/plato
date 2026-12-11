"""Derived, unadopted RDS continuation from validated native cell graphs.

No I/O, native processing, coordinate copying or persisted BODY changes.  The
private contexts are captured by the mandatory generation-3 source validator.
"""
from __future__ import annotations

import copy
import time

import developaid_contract_scan_table_roles as r

SCHEMA = 'contract-scan-continuation-v1'
APPLICABILITY_SCHEMA = 'native-band-column-path-applicability-v1'
APPLICABILITY_REASON = 'original_V_span_outside_native_band_corner_support'
FIELD_KEYS = ('state', 'value', 'printed_decimal', 'source_word_ids',
              'geometry_cell_index', 'source_V_stroke_pair', 'reason')
NOTICE = ('Предложение по продолжению таблицы: подписи граф взяты с предыдущей '
          'страницы того же PDF по совпавшим исходным границам граф. '
          'Точность и состав работ не подтверждены; в расчёт не включено.')


def _graph(context, budget):
    edges, graph = {}, {}
    cells = context['membership'].cells
    budget.add(2*len(cells)+1)
    for cell in cells.values():
        sides, corners = cell['sides'], cell['cell']['corner_source_pixel_witnesses']
        graph.setdefault(sides[2], set()).add(sides[3])
        for side, positions in ((sides[2], (0, 3)), (sides[3], (1, 2))):
            budget.add(6)
            # A native source pixel occupies its unit interval. The observed
            # extent includes drift along the actual line, not a fit tolerance.
            xs = [corners[i]['shared_source_pixel'][0] for i in positions]
            low, high = min(xs)-0.5, max(xs)+0.5
            old = edges.get(side, (low, high))
            edges[side] = min(old[0], low), max(old[1], high)
    return edges, graph


def _paths(graph, length, budget):
    incoming = set()
    for targets in graph.values():
        budget.add(len(targets)+1);incoming.update(targets)
    pending = [(node,) for node in graph if node not in incoming]
    result = []
    while pending:
        budget.add();path = pending.pop()
        if len(path) == length:
            if not graph.get(path[-1]):
                result.append(path)
            continue
        for target in graph.get(path[-1], ()):
            budget.add(len(path)+1)
            r._need(target not in path, 'continuation_column_cycle')
            pending.append((*path, target))
        if len(pending)+len(result) > r.MAX_RULES:
            raise r.RoleLimit('continuation_column_paths_limit')
    return result


def _header_cells(context, proposal, budget):
    membership = context['membership'];headers = {}
    for role, header in proposal['header_roles'].items():
        budget.add()
        if header['state'] != 'unique':
            continue
        anchor = header['anchor'];ids = anchor['source_word_ids']
        budget.add(5*len(ids)+1)
        owners = {membership.ownership[wid] for wid in ids}
        if len(owners) != 1 or None in owners:
            continue
        index = owners.pop();cell = membership.cells[index]
        if (index in membership.unsafe or cell['sides'][2:] != anchor['side_stroke_indices']
                or set(ids) != set(membership.inventory[index])):
            continue
        headers[role] = {'anchor': copy.deepcopy(anchor), 'geometry_cell_index': index,
            'side_stroke_indices': list(cell['sides']),
            'corner_source_pixel_witnesses': copy.deepcopy(cell['cell']['corner_source_pixel_witnesses'])}
    return headers


def _corner_y_bounds(h, v, page, budget):
    """Possible native 3x3 pixels, not observed pixels or a fitted WORD box.

    This is a necessary part of geometry._intersection's existing contract:
    keep its equation, rounding, 3x3 order, radius1 and original H interval,
    but omit the mask and V interval. Omitting conditions can only enlarge
    possible support. Empty/undefined support is not an exclusion proof.
    """
    budget.add()
    r._need(h['family'] == 'h' and v['family'] == 'v'
        and all(type(s[k]) is int for s in (h,v) for k in ('first','stop'))
        and all(r._finite(s[k]) for s in (h,v) for k in ('slope','intercept')),
        'continuation_native_support')
    denominator = 1-h['slope']*v['slope']
    if abs(denominator) < .5:
        return None
    x = (v['slope']*h['intercept']+v['intercept'])/denominator
    y = h['slope']*x+h['intercept']
    if not r._finite(x) or not r._finite(y):
        return None
    ys = []
    for dy in (0,1,-1):
        for dx in (0,1,-1):
            budget.add()
            xx,yy = round(x)+dx,round(y)+dy
            if (0 <= xx < page['width'] and 0 <= yy < page['height']
                    and h['first'] <= xx < h['stop']
                    and abs(yy-(h['slope']*xx+h['intercept'])) <= 1
                    and abs(xx-(v['slope']*yy+v['intercept'])) <= 1):
                ys.append(yy)
    return (min(ys),max(ys)) if ys else None


def _outside_band(pair, verticals, geometry, budget, cache):
    """Return a V reference only for support wholly outside the native band.

    Partial/inside support remains possible even if no closed cell exists.
    The two corner candidate sets include all pixels allowed by the native
    contract; their intervening Y range deliberately keeps partial fragments.
    No stroke is extended, merged or replaced by its fitted centre.
    """
    strokes,page = geometry['strokes'],geometry['page']
    for vi in verticals:
        bounds = []
        for hi in pair:
            budget.add()
            key = (hi,vi)
            if key not in cache:
                value = _corner_y_bounds(strokes[hi],strokes[vi],page,budget)
                budget.add();cache[key] = value
            bounds.append(cache[key])
        if any(value is None for value in bounds):
            continue
        low,high = min(value[0] for value in bounds),max(value[1] for value in bounds)
        v = strokes[vi]
        if v['stop'] <= low or v['first'] > high:
            return vi
    return None


def _applicability_refs(relation, target, budget):
    """Check compact references; native proof authority remains rebind()."""
    value = relation.get('path_applicability')
    if value is None:
        return {}
    r._need(isinstance(value,dict) and set(value) == {'schema','reason','geometry_sha256','rows'}
        and value['schema'] == APPLICABILITY_SCHEMA and value['reason'] == APPLICABILITY_REASON
        and value['geometry_sha256'] == target['geometry_observation_sha256']
        and type(value['rows']) is list and len(value['rows']) == len(target['rows']),
        'continuation_applicability_binding')
    paths,chain = relation['paths'],relation['source_V_strokes']
    r._need(type(paths) is list and 0 < len(paths) <= r.MAX_RULES
        and type(chain) is list and 0 < len(chain) <= r.MAX_RULES,
        'continuation_applicability_paths')
    budget.add(2*len(chain)+len(paths)+1)
    r._need(all(type(n) is int and 0 <= n < r.MAX_RULES for n in chain)
        and len(chain) == len(set(chain)), 'continuation_applicability_paths')
    for path in paths:
        budget.add(len(chain)+1)
        r._need(type(path) is dict and type(path.get('target_V_strokes')) is list
            and len(path['target_V_strokes']) == len(chain)
            and all(type(n) is int and 0 <= n < r.MAX_RULES for n in path['target_V_strokes']),
            'continuation_applicability_paths')
    positions = {node:i for i,node in enumerate(chain)}
    excluded = {}
    for index,roles in enumerate(value['rows']):
        budget.add()
        r._need(type(roles) is dict and set(roles) <= set(relation['headers']),
                'continuation_applicability_roles')
        for role,proofs in roles.items():
            r._need(type(proofs) is list and 0 < len(proofs) <= len(paths),
                    'continuation_applicability_count')
            left,right = relation['headers'][role]['anchor']['side_stroke_indices']
            seen = set()
            for proof in proofs:
                budget.add(3)
                r._need(type(proof) is list and len(proof) == 2
                    and all(type(n) is int for n in proof) and 0 <= proof[0] < len(paths)
                    and proof[0] not in seen, 'continuation_applicability_ref')
                pi,vi = proof; mapped = paths[pi]['target_V_strokes']
                r._need(vi in (mapped[positions[left]],mapped[positions[right]]),
                        'continuation_applicability_column')
                seen.add(pi)
            budget.add();excluded[index,role] = seen
    return excluded


def derive(previous, current, previous_item, current_item, *, previous_work=0):
    """Private validated contexts -> compact additional proposals and work.

    Original local proposals stay unchanged. Missing/ambiguous relation evidence
    produces an explicit unknown relation, never copied semantic fields.
    """
    budget = r._Budget(time.monotonic()+r.SECONDS, previous_work, r.MAX_WORK)
    source, target = previous_item['proposal'], current_item['proposal']
    result = {'schema': SCHEMA, 'state': 'unknown', 'reason': None,
        'financial_adoption': False, 'calculation_eligible': False,
        'header_approval': False, 'text_accuracy_accepted': False,
        'work_identity_confirmed': False, 'field_keys': list(FIELD_KEYS),
        'header_source': {key: source[key] for key in ('source_sha256', 'local_page_zero_based',
            'frame_sha256', 'word_observation_sha256', 'geometry_observation_sha256', 'content_sha256')},
        'target_proposal_sha256': target['content_sha256'], 'headers': {}, 'paths': [], 'rows': []}

    def finish(reason=None):
        result['reason'] = reason
        # Charge emitted JSON bytes too; there is no unmetered semantic payload.
        budget.add(len(r._canonical(result)))
        return result, budget.used

    budget.add(20)
    if (source['source_sha256'] != target['source_sha256']
            or type(source['local_page_zero_based']) is not int
            or type(target['local_page_zero_based']) is not int
            or target['local_page_zero_based'] != source['local_page_zero_based']+1):
        return finish('same_pdf_consecutive_pages_unavailable')
    if target.get('layout') != 'unlabelled_source_bands':
        return finish('local_header_or_layout_not_a_continuation')
    if not previous or not current:
        return finish('validated_native_cells_unavailable')
    pp, cp = previous['geometry']['page'], current['geometry']['page']
    if any(pp[k] != cp[k] for k in ('width', 'height', 'dpi', 'rotation')):
        return finish('native_frame_configuration_differs')
    headers = source['header_roles']
    if any((headers.get(role) or {}).get('state') != 'unique'
           for role in ('number','name','unit','quantity')):
        return finish('unique_primary_source_header_columns_unavailable')
    source_edges, source_graph = _graph(previous, budget)
    source_paths = _paths(source_graph, len(source_edges), budget)
    if len(source_paths) != 1:
        return finish('source_header_column_chain_not_unique')
    target_edges, target_graph = _graph(current, budget)
    chain = source_paths[0];paths = []
    for path in _paths(target_graph, len(chain), budget):
        low, high = float('-inf'), float('inf')
        for old, new in zip(chain, path):
            budget.add(6)
            a, b = source_edges[old], target_edges[new]
            low, high = max(low, b[0]-a[1]), min(high, b[1]-a[0])
        if low < high:
            paths.append({'target_V_strokes': list(path), 'translation_interval': [low, high]})
    if not paths:
        return finish('closed_column_translation_not_supported')
    result['headers'] = _header_cells(previous, source, budget)
    if not result['headers']:
        return finish('complete_header_cell_words_unavailable')
    result['source_V_strokes'] = list(chain);result['paths'] = paths
    result['header_unknown_reasons'] = {role: 'source_header_cell_words_unresolved'
        for role in r.ROLES if role not in result['headers']}
    positions = {node: i for i, node in enumerate(chain)}
    by_band = {}
    membership = current['membership']
    for index, cell in membership.cells.items():
        budget.add(3)
        by_band.setdefault(tuple(cell['sides'][:2]), {}).setdefault(tuple(cell['sides'][2:]), []).append(index)
    from developaid_contract_scan_table_candidate import UNIT
    support_cache,applicability = {},[]
    for row in target['rows']:
        budget.add(len(row['source_word_ids'])+4);fields,excluded = {},{}
        row_ids = set(row['source_word_ids'])
        cells = by_band.get(tuple(row['source_H_stroke_pair']), {})
        for role, header in result['headers'].items():
            candidates = set();every_path = True
            left, right = header['anchor']['side_stroke_indices']
            for pi,path in enumerate(paths):
                budget.add(3)
                mapped = path['target_V_strokes']
                verticals = (mapped[positions[left]], mapped[positions[right]])
                matched = cells.get(verticals, ())
                if not matched:
                    outside = _outside_band(row['source_H_stroke_pair'],verticals,
                                            current['geometry'],budget,support_cache)
                    if outside is not None:
                        budget.add(3);excluded.setdefault(role,[]).append([pi,outside])
                        continue
                if len(matched) != 1:
                    every_path = False
                else:
                    candidates.add(matched[0])
            if not every_path or len(candidates) != 1:
                fields[role] = ['unknown',None,None,[],None,None,'target_closed_cell_not_unique']
                continue
            index = candidates.pop();ids = membership.inventory[index]
            budget.add(4*len(ids)+2)
            if index in membership.unsafe or not set(ids) <= row_ids:
                fields[role] = ['unknown',None,None,[],index,
                    list(membership.cells[index]['sides'][2:]),'target_cell_words_unresolved']
                continue
            words = [membership.words[wid] for wid in ids]
            budget.add(sum(len(w['text']) for w in words)+len(words)*(max(2,len(words)).bit_length()+8))
            field = r._value(words, role, None, target['source_sha256'], target['local_page_zero_based'],
                             unit_pattern=UNIT)
            fields[role] = [field['state'], field['value'], field['printed_decimal'], list(ids),
                index, list(membership.cells[index]['sides'][2:]), field['reason']]
        result['rows'].append(fields)
        applicability.append(excluded)
    if any(applicability):
        result['path_applicability'] = {'schema':APPLICABILITY_SCHEMA,
            'reason':APPLICABILITY_REASON,'geometry_sha256':target['geometry_observation_sha256'],
            'rows':applicability}
    result['state'] = 'proposed'
    return finish()


def field(item, row_index, role, original):
    """Decode the explicit compact representation; no semantic inference here."""
    relation = item.get('continuation')
    if not relation or relation.get('state') != 'proposed':
        return original
    try:
        value = relation['rows'][row_index].get(role)
        if value is None:
            return original
        r._need(relation.get('schema') == SCHEMA and relation.get('field_keys') == list(FIELD_KEYS)
            and len(value) == len(FIELD_KEYS) and role in relation['headers'], 'continuation_field_shape')
        decoded = dict(zip(FIELD_KEYS, value))
        proposal = item['proposal']
        result = {**decoded, 'schema':'contract-scan-continuation-field-reference-v1',
            'source_sha256':proposal['source_sha256'],
            'local_page_zero_based':proposal['local_page_zero_based'], 'global_original_page':None,
            'source_H_stroke_pair':original['source_H_stroke_pair'],
            'word_observation_sha256':proposal['word_observation_sha256'],
            'geometry_observation_sha256':proposal['geometry_observation_sha256'],
            'label_path': [relation['headers'][role]['anchor']],
            'continuation_header_source': relation['header_source'],
            'continuation_header_cell': relation['headers'][role],
            'local_field_before_continuation': original,
            'quality': 'needs_review', 'role_adopted': False, 'financial_adoption': False,
            'calculation_eligible':False, 'text_accuracy_accepted':False,
            'header_approval':False, 'work_identity_confirmed':False}
        applicability = relation.get('path_applicability')
        if applicability is not None and applicability['rows'][row_index].get(role):
            result['continuation_path_applicability_ref'] = [row_index,role]
        return result
    except (IndexError, KeyError, TypeError, ValueError):
        raise r.RoleProblem('continuation_field_shape') from None


def validate_public(items, source_quotes):
    """Check literal joins again; native geometry authority remains rebind().

    Both download selectors rederive this exact object from validated private
    tables before comparing the capability/revision. This public check never
    treats these compact cell references as a substitute for that validation.
    """
    pages = {(item['source']['sha256'], item['quote']['provenance']['local_page_zero_based']):
             item['quote'] for item in source_quotes}
    from developaid_contract_scan_table_candidate import UNIT
    budget = r._Budget(time.monotonic()+r.SECONDS, 0, r.MAX_WORK)
    for item in items:
        relation = item.get('continuation')
        if relation is None:
            continue
        budget.add(len(r._canonical(relation)))
        target = item['proposal'];origin = relation.get('header_source') or {}
        r._need(relation.get('schema') == SCHEMA and relation.get('field_keys') == list(FIELD_KEYS)
            and set(origin) == {'source_sha256','local_page_zero_based','frame_sha256',
                'word_observation_sha256','geometry_observation_sha256','content_sha256'}
            and all(relation.get(k) is False for k in ('financial_adoption','calculation_eligible',
                'header_approval','text_accuracy_accepted','work_identity_confirmed'))
            and relation.get('target_proposal_sha256') == target['content_sha256']
            and origin.get('source_sha256') == target['source_sha256']
            and type(origin.get('local_page_zero_based')) is int,
            'continuation_source_binding')
        matches = [old for old in items if old['proposal'].get('content_sha256') == origin.get('content_sha256')]
        r._need(len(matches) == 1, 'continuation_header_source')
        source = matches[0]['proposal']
        r._need(all(origin.get(key) == source.get(key) for key in origin), 'continuation_header_source')
        if relation['state'] == 'unknown':
            r._need(relation['rows'] == [] and relation['headers'] == {} and relation['paths'] == []
                    and 'path_applicability' not in relation,
                    'continuation_unknown_shape')
            continue
        r._need(relation['state'] == 'proposed' and relation['reason'] is None
            and len(relation['rows']) == len(target['rows'])
            and target['local_page_zero_based'] == origin['local_page_zero_based']+1
            and target.get('layout') == 'unlabelled_source_bands', 'continuation_rows')
        for role, header in relation['headers'].items():
            original = source['header_roles'].get(role) or {}
            r._need(original.get('state') == 'unique'
                and r._canonical(header['anchor']) == r._canonical(original['anchor']),
                    'continuation_header_literal')
        quote = pages[(target['source_sha256'], target['local_page_zero_based'])]
        words = {word['id']: word for word in quote['words']}
        positions = {node: i for i, node in enumerate(relation['source_V_strokes'])}
        excluded = _applicability_refs(relation,target,budget)
        for row_index,(row, fields) in enumerate(zip(target['rows'], relation['rows'])):
            row_ids = set(row['source_word_ids']);used = set()
            budget.add(len(row_ids)+1)
            for role, value in fields.items():
                r._need(role in relation['headers'] and type(value) is list and len(value) == len(FIELD_KEYS),
                        'continuation_field_shape')
                state, literal, printed, ids, cell, pair, reason = value
                budget.add(4*len(ids)+1)
                if reason == 'target_closed_cell_not_unique':
                    r._need(value == ['unknown',None,None,[],None,None,reason], 'continuation_unknown_cell')
                    continue
                r._need(type(cell) is int and 0 <= cell < r.MAX_CELLS and type(ids) is list
                    and all(type(wid) is str and wid in words for wid in ids)
                    and len(ids) == len(set(ids)) and set(ids) <= row_ids and not set(ids) & used,
                    'continuation_word_binding')
                used.update(ids)
                anchor = relation['headers'][role]['anchor']
                left, right = anchor['side_stroke_indices']
                budget.add(len(relation['paths'])+1)
                possible = [path for pi,path in enumerate(relation['paths'])
                            if pi not in excluded.get((row_index,role),())]
                r._need(type(pair) is list and len(pair) == 2 and all(type(i) is int for i in pair)
                    and possible and all(pair == [path['target_V_strokes'][positions[left]],
                    path['target_V_strokes'][positions[right]]] for path in possible),
                    'continuation_column_binding')
                if reason == 'target_cell_words_unresolved':
                    r._need([state,literal,printed,ids] == ['unknown',None,None,[]],
                            'continuation_unknown_cell_words')
                    continue
                native = [words[wid] for wid in ids]
                budget.add(sum(len(w['text']) for w in native)+len(native)*(max(2,len(native)).bit_length()+8))
                expected = r._value(native,role,None,target['source_sha256'],target['local_page_zero_based'],unit_pattern=UNIT)
                r._need(r._canonical([state,literal,printed,reason]) == r._canonical([expected[k] for k in
                    ('state','value','printed_decimal','reason')]), 'continuation_literal_value')
    return budget.used
