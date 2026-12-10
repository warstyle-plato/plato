"""Derived, unadopted RDS continuation from validated native cell graphs.

No I/O, native processing, coordinate copying or persisted BODY changes.  The
private contexts are captured by the mandatory generation-3 source validator.
"""
from __future__ import annotations

import copy
import time

import developaid_contract_scan_table_roles as r

SCHEMA = 'contract-scan-continuation-v1'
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
    for row in target['rows']:
        budget.add(len(row['source_word_ids'])+4);fields = {}
        row_ids = set(row['source_word_ids'])
        cells = by_band.get(tuple(row['source_H_stroke_pair']), {})
        for role, header in result['headers'].items():
            candidates = set();every_path = True
            left, right = header['anchor']['side_stroke_indices']
            for path in paths:
                budget.add(3)
                mapped = path['target_V_strokes']
                matched = cells.get((mapped[positions[left]], mapped[positions[right]]), ())
                if len(matched) != 1:
                    every_path = False
                    break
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
        return {**decoded, 'schema':'contract-scan-continuation-field-reference-v1',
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
            r._need(relation['rows'] == [] and relation['headers'] == {} and relation['paths'] == [],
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
        for row, fields in zip(target['rows'], relation['rows']):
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
                r._need(type(pair) is list and len(pair) == 2 and all(type(i) is int for i in pair)
                    and any(pair == [path['target_V_strokes'][positions[left]],
                    path['target_V_strokes'][positions[right]]] for path in relation['paths']),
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
