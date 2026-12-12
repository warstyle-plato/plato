"""Same-frame scan table observations and their bounded stored projection.

The background producer measures geometry once. Consumers verify source/digests
and project its unaccepted proposal; they never run geometry or infer roles.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re

import developaid_contract_scan_quotes as quotes
from developaid_contract_scan_table_roles import ROLES, SCHEMA as ROLE_SCHEMA

VERSION = 2
SCHEMA = 'native-scan-table-observation-v1'
GEOMETRY_ENCODING = 'compact-v1'
MAX_BYTES = 1024 * 1024
MAX_PAGES = 3
MAX_NODES = 100_000
_FLAGS = {'financial_adoption', 'calculation_eligible', 'header_approval',
          'text_accuracy_accepted', 'work_identity_confirmed', 'role_adopted',
          'quality_pass', 'table_or_financial_adoption'}
_SHA = re.compile(r'[a-f0-9]{64}')


class TableProblem(ValueError):
    pass


class TableLimit(TableProblem):
    pass


def _need(value, reason):
    if not value:
        raise TableProblem(reason)


def _canonical(value):
    # Pre-work structural bounds precede serialization/copy of optional metadata.
    pending, nodes, text = [(value, 0)], 0, 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if nodes > MAX_NODES or depth > 32:
            raise TableLimit('table_structure_limit')
        if isinstance(item, dict):
            _need(len(item) <= 80 and all(type(k) is str and len(k) <= 200 for k in item), 'table_object')
            if nodes+len(pending)+len(item)>MAX_NODES:
                raise TableLimit('table_structure_limit')
            text += sum(len(k) for k in item)
            pending.extend((v, depth+1) for v in item.values())
        elif isinstance(item, (list, tuple)):
            if len(item) > 20_000:
                raise TableLimit('table_list_limit')
            if nodes+len(pending)+len(item)>MAX_NODES:
                raise TableLimit('table_structure_limit')
            pending.extend((v, depth+1) for v in item)
        elif type(item) is str:
            text += len(item)
            if text > MAX_BYTES:
                raise TableLimit('table_text_limit')
        elif item is not None and type(item) not in (int, float, bool):
            raise TableProblem('table_value_type')
        if type(item) in (int, float):
            try:
                _need(math.isfinite(item), 'table_number')
            except OverflowError:
                raise TableProblem('table_number') from None
    try:
        chunks, size = [], 0
        for part in json.JSONEncoder(ensure_ascii=False, sort_keys=True,
                separators=(',', ':'), allow_nan=False).iterencode(value):
            raw = part.encode()
            size += len(raw)
            if size > MAX_BYTES:
                raise TableLimit('table_bytes_limit')
            chunks.append(raw)
        return b''.join(chunks)
    except TableLimit:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise TableProblem('table_json') from None


def encoded_size(value):
    return len(_canonical(value))


def digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _geometry_input_shape(measured, *, projected=False):
    """Known producer fields only: future evidence must never vanish silently."""
    _need(isinstance(measured,dict), 'table_geometry_object')
    common = {'schema', 'state', 'page', 'raster_encoding', 'raster_source_binding',
        'proposal', 'strokes', 'regions', 'cells', 'calculation_eligible', 'quality_pass',
        'table_or_financial_adoption'}
    observed = {'rejected_hypotheses', 'anchor_fit_evidence', 'two_family_candidate_model',
        'single_rigid_rotation_asserted', 'pixel_coordinate_affine', 'color_source_mode',
        'full_resolution_source_mask', 'PNG_resolution_metadata_DPI', 'caller_supplied_DPI',
        'full_resolution_validation', 'every_stroke_has_contiguous_original_pixel_support',
        'every_stroke_has_8_connected_selected_source_pixels', 'gaps_interpolated',
        'full_resolution_source_support_checked', 'original_PDF_affine_reconstructed',
        'OCR_or_color_semantics_inferred'}
    current_geometry = measured.get('schema') in ('native-source-geometry-v2','native-source-geometry-v3')
    if current_geometry:observed |= {'source_enclosures'}
    expected = common if measured.get('state') == 'REFUSED_AMBIGUOUS_GEOMETRY' else common | observed
    if measured.get('state') != 'REFUSED_AMBIGUOUS_GEOMETRY' and measured.get('raster_encoding') == 'png':
        expected |= {'source_frame_unchanged'}
    if projected:
        expected |= {'source_evidence_projection'}
    _need(set(measured) == expected, 'table_geometry_fields')
    _need(isinstance(measured['page'], dict) and set(measured['page']) == {
        'dpi','geometry_version','global_original_page','height','page','raster_sha256',
        'rotation','source_sha256','width'}, 'table_geometry_page_fields')
    stroke_fields = {'anchor_samples','endpoints','family','first','fit_anchor_max','fit_anchor_rms',
        'hypothesis','intercept','line_angle_degrees','observed_samples','rejected_anchor_samples',
        'slope','stop','support_distance_max','support_distance_rms'}
    cell_fields = {'calculation_eligible','column_slot','content','corner_source_pixel_witnesses',
        'four_observed_borders','merged_cell_meaning','native_pixel_quad','region_index',
        'row_slot','side_stroke_indices'}
    region_fields = {'body_grid_source_certificate','closed_body_core_at_least_2x2_cells',
        'closure_origin','horizontal_indices','native_pixel_outline','outline_shared_source_pixels',
        'stroke_indices','supported_intersections','vertical_indices'}
    for key, fields, maximum in [('strokes',stroke_fields,512),('cells',cell_fields,10_000),
                                 ('regions',region_fields,10_000)]:
        values = measured[key]
        _need(isinstance(values,list) and len(values) <= maximum, 'table_geometry_list')
        _need(all(isinstance(v,dict) and set(v) == fields for v in values), 'table_geometry_fields')
    anchor_fields = {'excluded_anchor_indices','excluded_anchors_are_unknown','exclusion_stages',
        'family','fit_iteration_bound','fits','hypothesis','original_anchor_count','refusal_reason',
        'required_original_consensus','retained_anchor_count','source_anchors_primary_secondary'}
    anchor_evidence = measured.get('anchor_fit_evidence', [])
    _need(isinstance(anchor_evidence,list) and len(anchor_evidence) <= 512, 'table_anchor_list')
    by_hypothesis = {}
    if current_geometry:
        for stroke in measured['strokes']:
            hypothesis = stroke.get('hypothesis')
            _need(type(hypothesis) is int and 0 <= hypothesis < 512, 'table_anchor_hypothesis')
            by_hypothesis.setdefault(hypothesis, []).append(stroke)
    for item in anchor_evidence:
        success = isinstance(item,dict) and item.get('refusal_reason') is None
        expected_anchor = (anchor_fields-{'source_anchors_primary_secondary'} | {
            'excluded_source_anchors_primary_secondary'}) if projected and success else set(anchor_fields)
        if current_geometry and isinstance(item,dict) and 'source_span_proposal' in item:
            expected_anchor |= {'source_span_proposal'}
            span = item['source_span_proposal']
            _need(isinstance(span,dict) and set(span) == {'primary_interval','sparse_support_interval',
                'rejected_global_support_density'}, 'table_anchor_span')
            intervals = [span['primary_interval'],span['sparse_support_interval']]
            length = measured['page']['width' if item.get('family') == 'h' else 'height']
            _need(all(isinstance(pair,list) and len(pair) == 2 and all(type(n) is int for n in pair)
                and 0 <= pair[0] < pair[1] <= length for pair in intervals)
                and intervals[0][0] <= intervals[1][0] < intervals[1][1] <= intervals[0][1]
                and type(span['rejected_global_support_density']) is float
                and 0 <= span['rejected_global_support_density'] < .8, 'table_anchor_span')
            _need(item.get('family') in ('h','v') and type(item.get('hypothesis')) is int
                and 0 <= item['hypothesis'] < 512, 'table_anchor_hypothesis')
            # The window is exactly the neighboring native coarse samples,
            # not a free annotation which can be moved after fitting.
            count = min(64,length)
            primary = [0] if count == 1 else [i*(length-1)//(count-1) for i in range(count)]
            first,last = intervals[1][0],intervals[1][1]-1
            _need(first in primary and last in primary, 'table_anchor_sparse_span')
            a,b = primary.index(first),primary.index(last)
            _need(b-a+1 >= 3 and last-first >= max(24,length//12)
                and intervals[0] == [primary[max(0,a-1)],primary[min(count-1,b+1)]+1],
                'table_anchor_sparse_span')
            related = by_hypothesis.get(item['hypothesis'], [])
            _need((bool(related) if success else not related) and all(
                stroke['family'] == item['family'] and type(stroke.get('first')) is int
                and type(stroke.get('stop')) is int
                and intervals[0][0] <= stroke['first'] < stroke['stop'] <= intervals[0][1]
                for stroke in related), 'table_anchor_stroke_span')
            samples = (item.get('excluded_source_anchors_primary_secondary', []) if projected and success
                       else item.get('source_anchors_primary_secondary', []))
            _need(isinstance(samples,list), 'table_anchor_source_span')
            anchors = []
            for sample in samples:
                if projected and success:
                    _need(isinstance(sample,list) and len(sample) == 2, 'table_anchor_source_span')
                    sample = sample[1]
                _need(isinstance(sample,list) and len(sample) == 2
                    and all(type(v) in (int,float) and math.isfinite(v) for v in sample)
                    and float(sample[0]).is_integer()
                    and intervals[0][0] <= sample[0] < intervals[0][1], 'table_anchor_source_span')
                anchors.append(sample[0])
            if not (projected and success):
                _need(all(a < b for a,b in zip(anchors,anchors[1:])), 'table_anchor_source_span')
        _need(isinstance(item,dict) and {'hypothesis','family','refusal_reason'} <= set(item) <= expected_anchor
            and (not success or set(item) == expected_anchor), 'table_anchor_fields')
        if success and projected:
            excluded, samples = item['excluded_anchor_indices'], item['excluded_source_anchors_primary_secondary']
            count = item['original_anchor_count']
            _need(type(count) is int and 0 <= count <= MAX_NODES
                and isinstance(excluded,list) and len(excluded) <= count
                and all(type(i) is int and 0 <= i < count for i in excluded)
                and len(excluded) == len(set(excluded)) and isinstance(samples,list)
                and len(samples) == len(excluded), 'table_anchor_indices')
            for index,sample in zip(excluded,samples):
                _need(isinstance(sample,list) and len(sample) == 2 and type(sample[0]) is int
                    and sample[0] == index and isinstance(sample[1],list) and len(sample[1]) == 2
                    and all(type(v) in (int,float) for v in sample[1]), 'table_anchor_unknown')
    if current_geometry and 'source_enclosures' in measured:
        enclosures = measured['source_enclosures']
        _need(isinstance(enclosures,list) and len(enclosures) <= 10_000
            and all(isinstance(e,dict) and set(e) == {'side_stroke_indices','native_pixel_quad',
                'corner_source_pixel_witnesses','attached_cell_indices'} for e in enclosures),
            'table_source_enclosures')


def _compact_geometry(measured, full_sha256, *, check=None):
    """Cache source evidence, not the discarded computational fit history.

    Exact JSON subobjects are interned; source indices and scalar values are
    never changed. The full-result commitment and the compact cache digest are
    deliberately separate. This function has no source/renderer/role access.
    """
    _canonical(measured)
    _geometry_input_shape(measured)
    evidence = dict(measured)
    if 'anchor_fit_evidence' in evidence:
        summaries = []
        for item in evidence['anchor_fit_evidence']:
            _need(isinstance(item, dict), 'table_anchor_evidence')
            summary = dict(item)
            # Refused hypotheses retain every unknown anchor. Only successful
            # sampling arrays are computational diagnostics, not cell witnesses.
            if item.get('refusal_reason') is None and 'source_anchors_primary_secondary' in item:
                anchors, excluded = item['source_anchors_primary_secondary'], item.get('excluded_anchor_indices')
                _need(isinstance(anchors, list) and isinstance(excluded, list)
                    and all(type(i) is int and 0 <= i < len(anchors) for i in excluded)
                    and len(excluded) == len(set(excluded)), 'table_anchor_indices')
                summary.pop('source_anchors_primary_secondary')
                summary['excluded_source_anchors_primary_secondary'] = [[i, anchors[i]] for i in excluded]
            summaries.append(summary)
        evidence['anchor_fit_evidence'] = summaries
    evidence['source_evidence_projection'] = {
        'encoding': GEOMETRY_ENCODING, 'full_geometry_sha256': full_sha256,
        'full_computational_result_reconstructed': False,
        'successful_anchor_arrays_retained': False}
    _canonical(evidence)
    keys, key_ids, nodes, node_ids = [], {}, [], {}

    def encode(value):
        if check is not None:
            check()
        if not isinstance(value, (dict, list, tuple)):
            return value
        identity = _canonical(value)
        if identity in node_ids:
            return [node_ids[identity]]
        if isinstance(value, dict):
            names = tuple(sorted(value))
            key = key_ids.get(names)
            if key is None:
                key = len(keys)
                key_ids[names] = key
                keys.append(list(names))
            children = [encode(value[name]) for name in names]
        else:
            key, children = None, [encode(v) for v in value]
        index = len(nodes)
        nodes.append([key, children])
        node_ids[identity] = index
        return [index]

    root = encode(evidence)[0]
    result = {'key_sets': keys, 'nodes': nodes, 'root': root}
    _canonical(result)
    return result


def _expand_geometry(value, full_sha256):
    """Validate the entire bounded DAG before materializing its evidence tree."""
    _canonical(value)
    _need(isinstance(value, dict) and set(value) == {'key_sets', 'nodes', 'root'}, 'table_cache_shape')
    keys, nodes, root = value['key_sets'], value['nodes'], value['root']
    _need(isinstance(keys, list) and len(keys) <= MAX_NODES
        and isinstance(nodes, list) and 0 < len(nodes) <= MAX_NODES
        and type(root) is int and root == len(nodes)-1, 'table_cache_root')
    key_sizes, key_identities = [], set()
    for names in keys:
        _need(isinstance(names, list) and len(names) <= 80
            and all(type(k) is str and len(k) <= 200 for k in names)
            and names == sorted(set(names)), 'table_cache_keys')
        identity = tuple(names)
        _need(identity not in key_identities, 'table_cache_duplicate_keys')
        key_identities.add(identity)
        key_sizes.append(sum(len(_canonical(k))+1 for k in names))
    # counts/depth/bytes refer to the EXPANDED tree, including repeated refs.
    # A tiny DAG must not authorize exponential allocation or a larger cap.
    costs, children, used_keys = [], [], set()
    for index, node in enumerate(nodes):
        _need(isinstance(node, list) and len(node) == 2, 'table_cache_node')
        key, values = node
        _need(isinstance(values, list) and len(values) <= 20_000
            and (key is None or type(key) is int and 0 <= key < len(keys)), 'table_cache_key_ref')
        if key is not None:
            _need(len(values) == len(keys[key]), 'table_cache_fields')
            used_keys.add(key)
        count, depth = 1, 1
        size = 2+max(0, len(values)-1)+(0 if key is None else key_sizes[key])
        refs = []
        for token in values:
            if isinstance(token, list):
                _need(len(token) == 1 and type(token[0]) is int and 0 <= token[0] < index,
                      'table_cache_reference')
                ref = token[0]
                refs.append(ref)
                n, d, b = costs[ref]
            else:
                _need(token is None or type(token) in (str, int, float, bool), 'table_cache_scalar')
                n, d, b = 1, 0, len(_canonical(token))
            count, depth, size = count+n, max(depth, d+1), size+b
            if count > MAX_NODES or depth > 32 or size > MAX_BYTES:
                raise TableLimit('table_cache_expansion_limit')
        costs.append((count, depth, size))
        children.append(refs)
    reachable, pending = set(), [root]
    while pending:
        index = pending.pop()
        if index not in reachable:
            reachable.add(index)
            pending.extend(children[index])
    _need(len(reachable) == len(nodes) and len(used_keys) == len(keys)
        and nodes[root][0] is not None, 'table_cache_unreferenced')

    def expand(index):
        key, values = nodes[index]
        values = [expand(v[0]) if isinstance(v, list) else v for v in values]
        return values if key is None else dict(zip(keys[key], values))

    result = expand(root)
    projection = result.get('source_evidence_projection')
    _need(isinstance(projection,dict) and set(projection) == {'encoding','full_geometry_sha256',
        'full_computational_result_reconstructed','successful_anchor_arrays_retained'}
        and projection['encoding'] == GEOMETRY_ENCODING
        and projection['full_geometry_sha256'] == full_sha256
        and projection['full_computational_result_reconstructed'] is False
        and projection['successful_anchor_arrays_retained'] is False, 'table_cache_full_commitment')
    _geometry_input_shape(result, projected=True)
    return result


def geometry_evidence(value):
    candidate = isinstance(value, dict) and type(value.get('reader_version')) is int and value['reader_version'] == 3
    return _geometry_evidence(value, _candidate=candidate)


def _geometry_evidence(value, *, _candidate=False):
    """Resolve a stored representation only; source validation is in validate()."""
    _need(isinstance(value, dict) and type(value.get('reader_version')) is int
        and value['reader_version'] in ((3,) if _candidate else (1, VERSION)), 'table_version')
    _canonical(value)
    if value.get('reader_version') == 1:
        return copy.deepcopy(value['geometry'])
    if value['geometry'] is None:
        return None
    _need(value.get('geometry_evidence_encoding') == GEOMETRY_ENCODING
        and value.get('geometry_cache_sha256') == digest(value['geometry']), 'table_cache_digest')
    return _expand_geometry(value['geometry'], value['geometry_sha256'])


def _seal(observation, geometry, proposal, *, check=None, _generation=VERSION):
    p = observation['provenance']
    full_sha256 = digest(geometry) if geometry is not None else None
    cached = _compact_geometry(geometry, full_sha256, check=check) if geometry is not None else None
    _need(type(_generation) is int and _generation in (VERSION,3), 'table_generation')
    value = {'schema': SCHEMA, 'reader_version': _generation,
        'source_sha256': p['source_sha256'], 'local_page_zero_based': p['local_page_zero_based'],
        'global_original_page': None, 'frame_sha256': p['frame_sha256'],
        'word_observation_sha256': observation['content_sha256'],
        'geometry_sha256': full_sha256,
        'geometry_evidence_encoding': GEOMETRY_ENCODING,
        'geometry_cache_sha256': digest(cached) if cached is not None else None,
        'proposal_sha256': digest(proposal), 'geometry': cached, 'proposal': proposal,
        'financial_adoption': False, 'calculation_eligible': False, 'header_approval': False,
        'text_accuracy_accepted': False}
    return {**value, 'content_sha256': digest(value)}


def produce(observation, frame_png, *, deadline, check, generation=VERSION):
    """One existing rendered PNG and word stream; no renderer/OCR/source loader."""
    import developaid_contract_scan_geometry as geometry
    import developaid_contract_scan_table_roles as roles
    _need(type(generation) is int and generation in (VERSION, 3), 'table_generation')
    check()
    p = observation['provenance']
    measured = None
    reason = None
    if frame_png is None:
        reason = 'same_frame_unavailable'
    elif type(frame_png) is not bytes:
        reason = 'same_frame_invalid'
    elif len(frame_png) > geometry.MAX_PNG_BYTES:
        raise TableLimit('table_frame_bytes_limit')
    elif hashlib.sha256(frame_png).hexdigest() != p['frame_sha256']:
        reason = 'same_frame_digest_mismatch'
    else:
        try:
            page = geometry.Page(p['source_sha256'], p['local_page_zero_based']+1,
                p['frame_sha256'], *p['pixels'], p['dpi'], p['rotation'])
            measured = geometry.observe_png(frame_png, page, operation_deadline=deadline, check=check)
            # Persisted/native DTOs use JSON lists, including source endpoints.
            measured = json.loads(_canonical(measured))
        except geometry.GeometryProblem as exc:
            code = str(exc)
            if code != 'png_input_bound' and ('bound' in code or 'deadline' in code or 'limit' in code):
                raise TableLimit('table_geometry_limit') from None
            reason = 'geometry_unavailable'
    check()
    if generation == 3:
        from developaid_contract_scan_table_candidate import construct
        try:
            value = construct(observation, measured, deadline=deadline)
        except roles.RoleLimit as exc:
            raise TableLimit('table_role_limit') from exc
        except roles.RoleProblem:
            measured = None
            reason = 'source_roles_unavailable'
            try:
                value = construct(observation, None, deadline=deadline)
            except roles.RoleLimit as exc:
                raise TableLimit('table_role_limit') from exc
        check()
        if reason:
            return _seal(observation, measured, {**value['proposal'], 'reason': reason},
                         check=check, _generation=3)
        return value
    try:
        proposal = roles.build_pending(observation, measured, deadline=deadline)
    except roles.RoleLimit:
        raise TableLimit('table_role_limit') from None
    except roles.RoleProblem:
        measured = None
        reason = 'source_roles_unavailable'
        try:
            proposal = roles.build_pending(observation, None, deadline=deadline)
        except roles.RoleLimit:
            raise TableLimit('table_role_limit') from None
    if reason:
        # Keep the literal quote independently; missing geometry never means zero.
        proposal = {**proposal, 'reason': reason}
    check()
    return _seal(observation, measured, proposal, check=check)


def _stored_lineage(proposal, measured, *, _candidate=False):
    """Linear reference validation, not a second geometry/role algorithm.

    Every source boundary is an index into the stored same-frame stroke list.
    H/V pairs must be distinct, ordered and supported over their cited ranges;
    a field uses its row's H pair and its declared header's V corridor.
    """
    strokes, cells, page = measured['strokes'], measured['cells'], measured['page']
    width, height = page['width'], page['height']

    def finite(value):
        try:
            return type(value) in (int, float) and math.isfinite(value)
        except OverflowError:
            return False

    def at(stroke, coordinate):
        value = stroke['slope']*coordinate+stroke['intercept']
        _need(finite(value), 'table_lineage_equation')
        return value

    def pair(indices, family):
        _need(isinstance(indices, list) and len(indices) == 2
            and all(type(i) is int and 0 <= i < len(strokes) for i in indices)
            and indices[0] != indices[1]
            and all(strokes[i]['family'] == family for i in indices), 'table_lineage_pair')
        first, second = (strokes[i] for i in indices)
        start, stop = max(first['first'], second['first']), min(first['stop'], second['stop'])
        _need(start < stop and all(at(first, x) < at(second, x) for x in (start, stop-1)),
              'table_lineage_crossing')
        return first, second

    def box(value):
        _need(isinstance(value, list) and len(value) == 4 and all(finite(n) for n in value)
            and 0 <= value[0] < value[2] <= width and 0 <= value[1] < value[3] <= height,
            'table_lineage_bbox')
        return value

    def corridor(indices, bbox):
        left, right = pair(indices, 'v')
        _need(all(s['first'] <= bbox[1] and s['stop'] >= bbox[3] for s in (left, right))
            and max(at(left, y) for y in (bbox[1], bbox[3])) < bbox[0]
            and min(at(right, y) for y in (bbox[1], bbox[3])) > bbox[2], 'table_lineage_corridor')

    def band(indices, bbox):
        top, bottom = pair(indices, 'h')
        _need(all(s['first'] <= bbox[0] and s['stop'] >= bbox[2] for s in (top, bottom))
            and max(at(top, x) for x in (bbox[0], bbox[2])) < bbox[1]
            and min(at(bottom, x) for x in (bbox[0], bbox[2])) > bbox[3], 'table_lineage_band')

    for stroke in strokes:
        _need(isinstance(stroke, dict) and stroke.get('family') in ('h', 'v')
            and all(finite(stroke.get(k)) for k in ('slope', 'intercept'))
            and all(type(stroke.get(k)) is int for k in ('first', 'stop', 'observed_samples')),
            'table_lineage_stroke')
        span = width if stroke['family'] == 'h' else height
        _need(0 <= stroke['first'] < stroke['stop'] <= span
            and 0 < stroke['observed_samples'] <= stroke['stop']-stroke['first'], 'table_lineage_range')
        endpoints = stroke.get('endpoints')
        _need(isinstance(endpoints, list) and len(endpoints) == 2 and all(
            isinstance(p, list) and len(p) == 2 and all(finite(n) for n in p)
            and 0 <= p[0] <= width and 0 <= p[1] <= height for p in endpoints), 'table_lineage_endpoints')

    closed_bands = set()
    for cell in cells:
        _need(isinstance(cell, dict) and isinstance(cell.get('side_stroke_indices'), list)
            and len(cell['side_stroke_indices']) == 4
            and type(cell.get('four_observed_borders')) is bool, 'table_lineage_cell')
        sides = cell['side_stroke_indices']
        for index, family in zip(sides, ('h', 'h', 'v', 'v')):
            _need(index is None and not cell['four_observed_borders'] or
                type(index) is int and 0 <= index < len(strokes) and strokes[index]['family'] == family,
                'table_lineage_cell_index')
        available = [i for i in sides if i is not None]
        _need(len(available) == len(set(available)), 'table_lineage_cell_duplicate')
        if all(i is not None for i in sides[:2]):
            pair(sides[:2], 'h')
        if all(i is not None for i in sides[2:]):
            pair(sides[2:], 'v')
        if cell['four_observed_borders']:
            _need(all(i is not None for i in sides), 'table_lineage_cell_closed')
            corners = cell.get('corner_source_pixel_witnesses')
            _need(isinstance(corners, list) and len(corners) == 4, 'table_lineage_corners')
            for corner in corners:
                _need(isinstance(corner, dict), 'table_lineage_corner')
                pixel, hit = corner.get('shared_source_pixel'), corner.get('native_intersection')
                _need(isinstance(pixel, list) and len(pixel) == 2 and all(type(n) is int for n in pixel)
                    and 0 <= pixel[0] < width and 0 <= pixel[1] < height
                    and isinstance(hit, list) and len(hit) == 2 and all(finite(n) for n in hit)
                    and 0 <= hit[0] < width and 0 <= hit[1] < height, 'table_lineage_corner')
            closed_bands.add(tuple(sides[:2]))

    unresolved=proposal.get('unresolved',[])
    _need(isinstance(unresolved,list),'table_unresolved_observations')
    diagnostic_cells=set()
    for item in unresolved:
        if isinstance(item,dict) and item.get('reason')=='source_cell_not_closed':
            index=item.get('geometry_cell_index')
            _need(set(item)=={'geometry_cell_index','reason'} and type(index) is int
                and 0<=index<len(cells) and cells[index]['four_observed_borders'] is False
                and index not in diagnostic_cells,'table_unclosed_cell_reference')
            diagnostic_cells.add(index)
    if _candidate and measured.get('schema')=='native-source-geometry-v3':
        _need(diagnostic_cells=={i for i,c in enumerate(cells) if c['four_observed_borders'] is False},
            'table_unclosed_cell_coverage')

    # These are source topology certificates, NOT flat cells or WORD owners.
    enclosure_identities = set()
    for enclosure in measured.get('source_enclosures', []):
        sides, corners, quad, children = (enclosure[k] for k in ('side_stroke_indices',
            'corner_source_pixel_witnesses','native_pixel_quad','attached_cell_indices'))
        _need(isinstance(sides,list) and len(sides) == 4
            and all(type(i) is int and 0 <= i < len(strokes) and strokes[i]['family'] == family
                for i,family in zip(sides,('h','h','v','v'))) and len(set(sides)) == 4, 'table_enclosure_sides')
        identity = tuple(sides)
        _need(identity not in enclosure_identities, 'table_enclosure_duplicate')
        enclosure_identities.add(identity)
        pair(sides[:2], 'h');pair(sides[2:], 'v')
        _need(isinstance(corners,list) and len(corners) == 4
            and isinstance(quad,list) and len(quad) == 4, 'table_enclosure_corners')
        for corner,point,(h,v) in zip(corners,quad,((sides[0],sides[2]),(sides[0],sides[3]),
                                                  (sides[1],sides[3]),(sides[1],sides[2]))):
            _need(isinstance(corner,dict) and set(corner) == {'native_intersection','shared_source_pixel'},
                'table_enclosure_corner')
            pixel,hit = corner['shared_source_pixel'],corner['native_intersection']
            horizontal,vertical = strokes[h],strokes[v]
            denominator = 1-horizontal['slope']*vertical['slope']
            _need(finite(denominator) and abs(denominator) >= .5, 'table_enclosure_equation')
            x = (vertical['slope']*horizontal['intercept']+vertical['intercept'])/denominator
            y = horizontal['slope']*x+horizontal['intercept']
            _need(isinstance(pixel,list) and len(pixel) == 2 and all(type(n) is int for n in pixel)
                and 0 <= pixel[0] < width and 0 <= pixel[1] < height
                and isinstance(hit,list) and len(hit) == 2 and all(finite(n) for n in hit)
                and finite(x) and finite(y) and point == hit == [x,y]
                and 0 <= hit[0] < width and 0 <= hit[1] < height
                and abs(pixel[0]-round(x)) <= 1 and abs(pixel[1]-round(y)) <= 1
                and strokes[h]['first'] <= pixel[0] < strokes[h]['stop']
                and strokes[v]['first'] <= pixel[1] < strokes[v]['stop']
                and abs(pixel[1]-at(strokes[h],pixel[0])) <= 1
                and abs(pixel[0]-at(strokes[v],pixel[1])) <= 1, 'table_enclosure_corner')
        pixels=[p['shared_source_pixel'] for p in corners]
        _need(len({tuple(p) for p in pixels}) == 4, 'table_enclosure_corner_duplicate')
        for i,(a,b) in zip(sides,((pixels[0][0],pixels[1][0]),(pixels[3][0],pixels[2][0]),
                                  (pixels[0][1],pixels[3][1]),(pixels[1][1],pixels[2][1]))):
            _need(strokes[i]['first'] <= a < strokes[i]['stop']
                and strokes[i]['first'] <= b < strokes[i]['stop'], 'table_enclosure_border')
        _need(isinstance(children,list) and len(children) >= 2 and all(type(i) is int
            and 0 <= i < len(cells) for i in children) and len(children) == len(set(children)),
            'table_enclosure_children')
        for index in children:
            child = cells[index]
            _need(child['four_observed_borders'] is True and child['side_stroke_indices'][0] == sides[1]
                and quad[3][0] <= child['native_pixel_quad'][0][0]
                < child['native_pixel_quad'][1][0] <= quad[2][0], 'table_enclosure_child')

    def anchor(value):
        required = {'role', 'side_stroke_indices', 'source_sha256', 'local_page_zero_based',
            'global_original_page', 'source_word_ids', 'raw_quote', 'bbox', 'order_reason',
            'confidence_min', 'label_path'}
        _need(isinstance(value, dict) and required <= set(value) <= required | ({'parent','composite_caption'} if _candidate else {'parent'})
            and type(value['role']) is str and isinstance(value['source_word_ids'], list)
            and bool(value['source_word_ids']) and type(value['raw_quote']) is str
            and bool(value['raw_quote']) and value['order_reason'] is None
            and finite(value['confidence_min']) and -1 <= value['confidence_min'] <= 100
            and value['label_path'] == [], 'table_lineage_header')
        bbox = box(value.get('bbox'))
        corridor(value.get('side_stroke_indices'), bbox)
        parent = value.get('parent')
        if parent is not None:
            _need(isinstance(parent, dict) and parent.get('parent') is None, 'table_lineage_parent')
            anchor(parent)
            parentbox = parent['bbox']
            corridor(parent.get('side_stroke_indices'), bbox)
            _need(parentbox[3] < bbox[1], 'table_lineage_parent_order')

    headers = proposal['header_roles']
    _need(set(headers) == set(ROLES), 'table_lineage_header_roles')
    for role, header in headers.items():
        _need(isinstance(header, dict) and set(header) == {'state', 'reason', 'anchor', 'observations'}
            and header.get('state') in ('unique', 'unknown')
            and isinstance(header.get('observations'), list), 'table_lineage_headers')
        for item in header['observations']:
            anchor(item)
            _need(item.get('role') == role, 'table_lineage_header_role')
            if '.' in role:
                _need(isinstance(item.get('parent'), dict) and item['parent'].get('role') == role.split('.')[0],
                      'table_lineage_parent_role')
            else:
                _need(item.get('parent') is None, 'table_lineage_parent_role')
        if header['state'] == 'unique':
            _need(len(header['observations']) == 1 and header['reason'] is None
                and header.get('anchor') == header['observations'][0],
                  'table_lineage_header_unique')
        else:
            _need(header.get('anchor') is None and len(header['observations']) != 1
                and type(header['reason']) is str and bool(header['reason']) and len(header['reason']) <= 200,
                  'table_lineage_header_unknown')

    for row in proposal['rows']:
        row_keys = {'source_H_stroke_pair', 'kind', 'source_word_ids', 'fields',
            'unresolved_word_ids', 'diagnostics', 'financial_adoption', 'calculation_eligible'}
        annotation = _candidate and row.get('kind') == 'header_annotation' if isinstance(row,dict) else False
        _need(isinstance(row, dict) and set(row) == (row_keys | {'header_annotation'} if annotation else row_keys)
            and row.get('kind') in (('source_band_not_confirmed_work','header_annotation') if _candidate else ('source_band_not_confirmed_work',))
            and row.get('financial_adoption') is False and row.get('calculation_eligible') is False
            and isinstance(row.get('source_word_ids'), list) and isinstance(row.get('unresolved_word_ids'), list)
            and isinstance(row.get('diagnostics'), list) and len(row['diagnostics']) <= 3
            and all(isinstance(d, dict) for d in row['diagnostics'])
            and isinstance(row.get('fields'), dict) and set(row['fields']) == set(ROLES), 'table_lineage_row')
        indices = row.get('source_H_stroke_pair')
        pair(indices, 'h')
        _need(tuple(indices) in closed_bands, 'table_lineage_row_band')
        for role, field in row['fields'].items():
            field_keys = {'source_sha256', 'local_page_zero_based', 'global_original_page',
                'source_word_ids', 'raw_quote', 'bbox', 'order_reason', 'confidence_min', 'label_path',
                'state', 'value', 'printed_decimal', 'reason', 'quality', 'role_adopted',
                'financial_adoption', 'source_H_stroke_pair', 'source_V_stroke_pair'}
            _need(isinstance(field, dict) and field_keys <= set(field) <= field_keys | {'unresolved_source'}
                and field.get('state') in ('proposed', 'unknown')
                and field.get('role_adopted') is False and field.get('financial_adoption') is False
                and field.get('quality') in ('needs_review', 'source_grammar_proposed_accuracy_unaccepted')
                and (field['raw_quote'] is None or type(field['raw_quote']) is str)
                and (field['order_reason'] is None or type(field['order_reason']) is str
                     and len(field['order_reason']) <= 200)
                and (field['confidence_min'] is None or finite(field['confidence_min'])
                     and -1 <= field['confidence_min'] <= 100), 'table_lineage_field_shape')
            if field['state'] == 'unknown':
                _need(field['value'] is None and field['printed_decimal'] is None
                    and type(field['reason']) is str and 0 < len(field['reason']) <= 200,
                    'table_lineage_unknown_value')
            else:
                _need(field['reason'] is None and type(field['raw_quote']) is str and bool(field['raw_quote'])
                    and isinstance(field['source_word_ids'], list) and bool(field['source_word_ids']),
                    'table_lineage_proposed_value')
                if role in ('number', 'name', 'unit'):
                    _need(type(field['value']) is str and bool(field['value'])
                        and len(field['value']) <= MAX_BYTES and field['printed_decimal'] is None,
                        'table_lineage_text_value')
                else:
                    _need(finite(field['value']) and abs(field['value']) <= 10**15
                        and type(field['printed_decimal']) is str
                        and 0 < len(field['printed_decimal']) <= MAX_BYTES
                        and re.fullmatch(r'[+-]?[0-9]+(?:\.[0-9]+)?', field['printed_decimal']) is not None,
                        'table_lineage_numeric_value')
            _need(field.get('source_H_stroke_pair') == indices,
                  'table_lineage_field_H')
            # Validate the field H pair independently too: bool is not an index.
            pair(field.get('source_H_stroke_pair'), 'h')
            declared = headers[role]['anchor']
            path = field.get('label_path')
            _need(isinstance(path, list) and len(path) <= 2, 'table_lineage_label_path')
            expected = [] if declared is None else ([declared['parent']] if declared.get('parent') else []) + [
                {k:v for k,v in declared.items() if k != 'parent'}]
            _need(path == expected, 'table_lineage_field_header')
            for label in path:
                anchor(label)
            vertical = field.get('source_V_stroke_pair')
            if declared is None:
                _need(vertical is None and field.get('state') != 'proposed', 'table_lineage_missing_header')
            else:
                pair(vertical, 'v')
                _need(vertical == declared['side_stroke_indices'], 'table_lineage_field_V')
            if field.get('state') == 'proposed':
                bbox = box(field.get('bbox'))
                band(indices, bbox)
                corridor(vertical, bbox)
                top = strokes[indices[0]]
                _need(path and all(min(at(top, x) for x in (box(label['bbox'])[0], label['bbox'][2]))
                    > label['bbox'][3] for label in path), 'table_lineage_header_before_band')


def validate(value, record, observation):
    return _validate(value,record,observation)


def _validate(value, record, observation, *, _candidate=False, _evidence=None):
    """Linear stored binding checks only; no geometry/OCR/role computation."""
    _need(isinstance(value, dict) and isinstance(record, dict), 'table_record')
    _canonical(value)
    expected_keys = {'schema', 'reader_version', 'source_sha256', 'local_page_zero_based',
        'global_original_page', 'frame_sha256', 'word_observation_sha256', 'geometry_sha256',
        'proposal_sha256', 'geometry', 'proposal', 'financial_adoption', 'calculation_eligible',
        'header_approval', 'text_accuracy_accepted', 'content_sha256'}
    version = value.get('reader_version')
    _need(type(version) is int and version in ((3,) if _candidate else (1, VERSION)), 'table_version')
    if version in (VERSION,3):
        expected_keys |= {'geometry_evidence_encoding', 'geometry_cache_sha256'}
        _need(value.get('geometry_evidence_encoding') == GEOMETRY_ENCODING, 'table_cache_encoding')
    _need(set(value) == expected_keys and value['schema'] == SCHEMA, 'table_version')
    try:
        q = quotes.validate(observation, record)
    except quotes.QuoteLimit:
        raise TableLimit('table_word_limit') from None
    except quotes.QuoteProblem:
        raise TableProblem('table_word_observation') from None
    p, proposal = q['provenance'], value['proposal']
    measured = _geometry_evidence(value,_candidate=_candidate)
    validated_evidence = {} if _evidence is not None else None
    _need(p.get('method') == 'native_tesseract_words_v1'
        and type(value['local_page_zero_based']) is int
        and value['source_sha256'] == p['source_sha256'] == record.get('sha256')
        and value['local_page_zero_based'] == p['local_page_zero_based']
        and value['global_original_page'] is None
        and value['frame_sha256'] == p['frame_sha256']
        and value['word_observation_sha256'] == q['content_sha256']
        and value['content_sha256'] == digest({k:v for k,v in value.items() if k != 'content_sha256'})
        and all(value[k] is False for k in ('financial_adoption', 'calculation_eligible',
                                           'header_approval', 'text_accuracy_accepted')), 'table_source_binding')
    schema = ROLE_SCHEMA
    if _candidate:
        from developaid_contract_scan_table_candidate import SCHEMA as schema
    _need(isinstance(proposal, dict) and proposal.get('schema') == schema
        and proposal.get('state') == 'pending_source_review'
        and proposal.get('source_sha256') == p['source_sha256']
        and type(proposal.get('local_page_zero_based')) is int
        and proposal['local_page_zero_based'] == p['local_page_zero_based']
        and proposal.get('global_original_page') is None
        and proposal.get('frame_sha256') == p['frame_sha256']
        and proposal.get('word_observation_sha256') == q['content_sha256']
        and value['proposal_sha256'] == digest(proposal)
        and all(proposal.get(k) is False for k in ('financial_adoption', 'calculation_eligible',
            'header_approval', 'text_accuracy_accepted', 'work_identity_confirmed'))
        and isinstance(proposal.get('rows'), list) and len(proposal['rows']) <= 10_000
        and isinstance(proposal.get('header_roles'), dict)
        and set(proposal['header_roles']) <= set(ROLES), 'table_proposal_binding')
    if measured is None:
        _need(value['geometry_sha256'] is None
              and proposal.get('geometry_observation_sha256') is None
              and (version == 1 or value['geometry_cache_sha256'] is None)
              and not proposal['rows'], 'table_missing_geometry')
    else:
        # A compact cache verifies its actual stored payload, not the omitted
        # computational diagnostics. The proposal still commits to the full
        # producer result, explicitly linked by source_evidence_projection.
        _need(isinstance(measured, dict)
            and isinstance(value['geometry_sha256'], str) and _SHA.fullmatch(value['geometry_sha256'])
            and (version != 1 or value['geometry_sha256'] == digest(measured))
            and proposal.get('geometry_observation_sha256') == value['geometry_sha256'], 'table_geometry_digest')
        page, binding = measured.get('page'), measured.get('raster_source_binding')
        _need(isinstance(page, dict) and page.get('source_sha256') == p['source_sha256']
            and type(page.get('page')) is int and page['page'] == p['local_page_zero_based']+1
            and page.get('raster_sha256') == p['frame_sha256'] and page.get('global_original_page') is None
            and [page.get('width'), page.get('height')] == p['pixels']
            and all(type(page.get(k)) is int for k in ('width', 'height', 'dpi', 'rotation'))
            and page['dpi'] == p['dpi'] and page['rotation'] == p['rotation']
            and isinstance(binding, dict) and binding.get('kind') == 'immutable_png_bytes'
            and binding.get('raster_sha256') == p['frame_sha256']
            and binding.get('snapshot_immutable_during_observation') is True
            and binding.get('caller_mutable_array_immutability_asserted') is False
            and measured.get('calculation_eligible') is False
            and measured.get('quality_pass') is False
            and measured.get('table_or_financial_adoption') is False
            and isinstance(measured.get('strokes'), list) and len(measured['strokes']) <= 512
            and isinstance(measured.get('cells'), list) and len(measured['cells']) <= 10_000,
            'table_geometry_binding')
        _stored_lineage(proposal, measured,_candidate=_candidate)
        if _candidate:
            from developaid_contract_scan_table_candidate import _validate_lineage
            if validated_evidence is None:
                _validate_lineage(proposal,measured,q)
            else:
                _validate_lineage(proposal,measured,q,_evidence=validated_evidence)
    words = {w['id'] for w in q['words']}
    pending = [proposal]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            _need(all(v is False for k,v in node.items() if k in _FLAGS), 'table_adoption_flag')
            if 'source_sha256' in node:
                _need(node['source_sha256'] == p['source_sha256'], 'table_quote_source')
            if 'local_page_zero_based' in node:
                _need(type(node['local_page_zero_based']) is int and node['local_page_zero_based'] == p['local_page_zero_based'], 'table_quote_page')
            for key in ('source_word_ids', 'unresolved_word_ids', 'header_source_ids', 'unresolved_body_ids'):
                if key in node:
                    ids = node[key]
                    _need(isinstance(ids, list) and len(ids) <= len(words)
                        and all(type(w) is str and w in words for w in ids)
                        and len(ids) == len(set(ids)), 'table_quote_words')
            if 'word_id' in node:
                _need(type(node['word_id']) is str and node['word_id'] in words, 'table_quote_word')
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    if _evidence is not None:
        _evidence.update(validated_evidence)
    return copy.deepcopy(value)


def _preview_entry(value, record, observation, *, _evidence=None):
    _need(isinstance(value, dict), 'table_page')
    if type(value.get('reader_version')) is int and value['reader_version'] == 3:
        from developaid_contract_scan_table_candidate import validate as validate_candidate
        entry = validate_candidate(value, record, observation, _evidence=_evidence)
    else:
        entry = validate(value, record, observation)
    filename = str(record.get('filename') or '').replace('\\', '/').rsplit('/', 1)[-1]
    result = {'source': {'sha256': record['sha256'], 'filename': filename,
                'title': record.get('title') or ''},
            'proposal': entry['proposal'],
            'geometry_evidence_encoding': entry.get('geometry_evidence_encoding', 'full-v1'),
            'geometry_sha256': entry['geometry_sha256'],
            'geometry_cache_sha256': entry.get('geometry_cache_sha256', entry['geometry_sha256']),
            'content_sha256': entry['content_sha256']}
    if entry['reader_version'] == 3 and entry['geometry'] is not None:
        # Native validation above still checks every retained geometry witness.
        # UI/writers use the complete proposal and its source commitments, not
        # a duplicate of the raw geometry graph in each public snapshot.
        result['projection_schema'] = 'contract-scan-table-source-reference-v1'
    else:
        result['geometry'] = entry['geometry']
    return result


def _append_preview(result, entry, budget):
    """Keep the existing whole-list bound before allocating the next DTO."""
    size = len(_canonical(entry))
    pending, nodes, text = [(entry, 1)], 0, 0
    while pending:
        value, depth = pending.pop()
        nodes += 1
        if depth > 32 or budget['nodes'] + nodes > MAX_NODES:
            raise TableLimit('table_structure_limit')
        if isinstance(value, dict):
            text += sum(len(key) for key in value)
            pending.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, (list, tuple)):
            pending.extend((child, depth + 1) for child in value)
        elif type(value) is str:
            text += len(value)
        if budget['text'] + text > MAX_BYTES:
            raise TableLimit('table_text_limit')
    total = budget['bytes'] + size + bool(result)
    if total > MAX_BYTES:
        raise TableLimit('table_bytes_limit')
    if len(result) >= 20_000:
        raise TableLimit('table_list_limit')
    budget.update(bytes=total, nodes=budget['nodes'] + nodes, text=budget['text'] + text)
    result.append(entry)


def previews(records):
    _need(isinstance(records, list) and len(records) <= 1000
        and all(isinstance(r, dict) for r in records), 'table_records')
    sources = [r.get('sha256') for r in records]
    _need(all(type(s) is str and _SHA.fullmatch(s) for s in sources)
          and len(sources) == len(set(sources)), 'table_duplicate_source')
    result, budget = [], {'bytes': 2, 'nodes': 1, 'text': 0}
    for record in records:
        if record.get('removed_at'):
            continue
        import developaid_contract_scan_body_cache as cache
        pending, evidence, progress = [], [], {}
        def append(value, observation):
            context = {}
            pending.append(_preview_entry(value, record, observation, _evidence=context))
            evidence.append(context)
        def finish():
            import developaid_contract_scan_continuation as continuation
            previous_work = progress.get('reader_work', 0)
            for index in range(1, len(pending)):
                if evidence[index-1] and evidence[index] and pending[index]['proposal'].get('layout') == 'unlabelled_source_bands':
                    try:
                        relation, previous_work = continuation.derive(evidence[index-1], evidence[index],
                            pending[index-1], pending[index], previous_work=previous_work)
                    except continuation.r.RoleLimit as exc:
                        raise TableLimit(str(exc)) from None
                    except continuation.r.RoleProblem as exc:
                        raise TableProblem(str(exc)) from None
                    pending[index]['continuation'] = relation
            for item in pending:
                _append_preview(result, item, budget)
        if cache.encoded(record):
            try:
                for observation, value in cache.page_views(record, _progress=progress):
                    if value is not None:
                        append(value, observation)
            except cache.CacheProblem as exc:
                raise TableProblem(str(exc)) from None
            finish()
            continue
        values, observations = record.get('scan_table_observations') or [], record.get('scan_source_quotes') or []
        _need(isinstance(values, list) and len(values) <= MAX_PAGES
              and isinstance(observations, list) and len(observations) <= MAX_PAGES, 'table_pages')
        by_page = {}
        for observation in observations:
            _need(isinstance(observation, dict) and isinstance(observation.get('provenance'), dict), 'table_word_observation')
            page = observation['provenance'].get('local_page_zero_based')
            _need(type(page) is int and page not in by_page, 'table_duplicate_word_page')
            by_page[page] = observation
        seen = set()
        for value in values:
            _need(isinstance(value, dict), 'table_page')
            page = value.get('local_page_zero_based')
            _need(type(page) is int and page not in seen and page in by_page, 'table_duplicate_page')
            seen.add(page)
            append(value, by_page[page])
        # Actual source page numbers, never record/filename ordinals.
        order = sorted(range(len(pending)), key=lambda i: pending[i]['proposal']['local_page_zero_based'])
        pending, evidence = [pending[i] for i in order], [evidence[i] for i in order]
        finish()
    _canonical(result)
    return result


def visible_previews(listed):
    _need(isinstance(listed, dict), 'table_listing')
    return previews(listed.get('documents') or [])
