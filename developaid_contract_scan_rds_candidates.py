"""Pure pending scan-RDS rows. No I/O, source choice or financial adoption.

propose(record) validates the record's ordinary generation-3 WORD/table operands.
There is no second caller-selected page set that can differ from its BODY.
No formatter text, PDF/OCR/native producer or active estimate is consumed.
"""
from __future__ import annotations

import copy
import hashlib
import re
import time

from developaid_contract_documents import MAX_PAGES
import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_continuation as continuation
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_roles as roles

SCHEMA = 'pending-scan-rds-worklist-v1'
VERSION = 1
FLAGS = {'financial_adoption': False, 'calculation_eligible': False,
         'header_approval': False, 'text_accuracy_accepted': False,
         'work_identity_confirmed': False, 'role_adopted': False}
SECTION = re.compile(r'^(?:раздел|подраздел|глава)\b', re.I)
SUBTOTAL = re.compile(r'^(?:итого|всего)(?:\s|:|$)', re.I)
NOTE = re.compile(r'^(?:примечани[ея]|справочно)(?:\s|:|$)', re.I)
MEASURED = tuple(role for role in roles.ROLES if role not in ('number', 'name'))


class CandidateProblem(ValueError):
    pass


class CandidateLimit(CandidateProblem):
    pass


def _need(value, reason):
    if not value:
        raise CandidateProblem(reason)


def _bytes(value):
    # Existing1MiB/100k/depth32 bounds precede copying the source/output tree.
    try:
        return tables._canonical(value)
    except tables.TableLimit as exc:
        raise CandidateLimit(str(exc)) from None
    except tables.TableProblem as exc:
        raise CandidateProblem(str(exc)) from None


def _digest(value):
    return hashlib.sha256(_bytes(value)).hexdigest()


def _inputs(record, budget):
    progress = {}
    if cache.encoded(record):
        values = cache.page_views(record, _progress=progress)
    else:
        words = record.get('scan_source_quotes') or []
        entries = record.get('scan_table_observations') or []
        _need(type(words) is list and type(entries) is list
              and len(words) == len(entries) <= tables.MAX_PAGES, 'scan_rds_page_count')
        values = zip(words, entries)
    result, seen, total_words, reader_work = [], set(), 0, 0
    for pair in values:
        budget.add(0)
        _need(isinstance(pair, (list, tuple)) and len(pair) == 2, 'scan_rds_page_operands')
        word, entry = pair
        _need(entry is not None, 'scan_rds_table_unavailable')
        _bytes(word)
        _bytes(entry)
        budget.add(progress.get('reader_work', 0)-reader_work)
        reader_work = progress.get('reader_work', 0)
        _need(type(entry.get('reader_version')) is int and entry['reader_version'] == 3,
              'scan_rds_table_generation')
        context = {}
        checked = candidate.validate(entry, record, word, _evidence=context)
        # Source validation retains its existing2M/deadline guard. Its explicit
        # lineage charge joins Reader/derive/semantic charges here; neither
        # counter claims to measure all Python/serialization CPU work.
        budget.add(context.get('lineage_work', 0))
        page = checked['local_page_zero_based']
        _need(type(page) is int and page not in seen and 0 <= page < record['pages'],
              'scan_rds_page_identity')
        _need(not result or page > result[-1][0]['proposal']['local_page_zero_based'],
              'scan_rds_page_order')
        seen.add(page)
        total_words += len(word['words'])
        _need(total_words <= quotes.MAX_WORDS, 'scan_rds_word_count')
        item = {'source': {'sha256': record['sha256']}, 'proposal': checked['proposal'],
                'proposal_sha256': checked['proposal_sha256'],
                'geometry_sha256': checked['geometry_sha256'],
                'content_sha256': checked['content_sha256']}
        result.append((item, context, word))
    return result


def _kind(row, fields, ownership_reasons):
    if row['kind'] == 'header_annotation':
        return 'unresolved', 'header_annotation_not_work'
    if ownership_reasons:
        return 'unresolved', sorted(ownership_reasons)[0]
    name = fields['name']
    literal = name['value'] if name['state'] == 'proposed' else None
    measured = any(fields[role]['state'] == 'proposed' for role in MEASURED)
    if isinstance(literal, str) and SECTION.match(literal.strip()):
        return (('section', 'printed_section_caption') if not measured else
                ('unresolved', 'section_with_measurements_unresolved'))
    if isinstance(literal, str) and SUBTOTAL.match(literal.strip()):
        return 'subtotal', 'printed_subtotal_caption_no_calculation'
    if isinstance(literal, str) and NOTE.match(literal.strip()):
        return 'unresolved', 'printed_note_not_work'
    number = fields['number']
    if (number['state'] == 'proposed' and isinstance(number['value'], str)
            and name['state'] == 'proposed' and isinstance(literal, str) and measured):
        return 'candidate_work', 'printed_identity_and_measurement_fields'
    return 'unresolved', 'work_row_semantics_unresolved'


def _project(record, pages, budget):
    row_views, page_views, uses, word_uses = [], [], {}, {}
    for item, context, word in pages:
        proposal = item['proposal']
        local = proposal['local_page_zero_based']
        membership = context.get('membership')
        words = {value['id']: value for value in word['words']}
        geometry = context.get('geometry')
        page_ref = {'source_sha256': record['sha256'], 'local_page_zero_based': local,
                    'frame_sha256': proposal['frame_sha256'],
                    'profile_sha256': word['provenance']['profile']['profile_sha256'],
                    'geometry_version': geometry.get('schema') if geometry else None,
                    'word_observation_sha256': word['content_sha256'],
                    'table_content_sha256': item['content_sha256'],
                    'proposal_sha256': item['proposal_sha256'],
                    'geometry_sha256': item['geometry_sha256'],
                    'continuation_sha256': _digest(item['continuation'])
                    if item.get('continuation') else None}
        cells, band_words = {}, set()
        native_cells = geometry['cells'] if geometry else []
        budget.add(len(native_cells))
        for index, row in enumerate(proposal['rows']):
            budget.add(1+len(row['source_word_ids'])+len(roles.ROLES))
            fields = {role: continuation.field(item, index, role, row['fields'][role])
                      for role in roles.ROLES}
            reasons, used_words, role_cells = set(), set(), {}
            for role, value in fields.items():
                ids = value['source_word_ids']
                budget.add(len(ids)+1)
                used_words.update(ids)
                owned = set()
                for wid in ids:
                    owner = membership.ownership.get(wid) if membership else None
                    if owner is None or owner in membership.unsafe:
                        reasons.add('source_cell_ownership_unresolved')
                    else:
                        owned.add(owner)
                        cells[owner] = geometry['cells'][owner]
                if len(owned) > 1:
                    reasons.add('field_spans_source_cells')
                role_cells[role] = sorted(owned)
            owners = {}
            for role, indices in role_cells.items():
                for cell in indices:
                    owners.setdefault(cell, []).append(role)
            if any(len(value) > 1 for value in owners.values()):
                reasons.add('shared_source_cell_roles_unresolved')
            remaining = set(row['source_word_ids'])-used_words
            if remaining:
                reasons.add('unassigned_source_words')
            for wid in row['source_word_ids']:
                word_uses.setdefault((local, wid), []).append(len(row_views))
            for cell in owners:
                uses.setdefault((local, cell), []).append(len(row_views))
            band_words.update(row['source_word_ids'])
            kind, reason = _kind(row, fields, reasons)
            row_views.append({'row_type': kind, 'reason': reason,
                'row_issues': sorted(reasons),
                'source': {**page_ref, 'band_index': index,
                           'source_row_kind': row['kind'],
                           'source_H_stroke_pair': list(row['source_H_stroke_pair']),
                           'source_word_ids': list(row['source_word_ids'])},
                'fields': copy.deepcopy(fields), 'field_source_cell_indices': role_cells,
                'source_diagnostics': copy.deepcopy(row.get('diagnostics') or []),
                'header_annotation': copy.deepcopy(row.get('header_annotation')),
                'original_local_fields': copy.deepcopy(row['fields'])
                if item.get('continuation') else None,
                'unresolved_word_ids': sorted(remaining),
                'unknown_roles': [role for role in roles.ROLES
                                  if fields[role]['state'] != 'proposed'],
                'fields_complete': kind == 'candidate_work' and all(
                    fields[role]['state'] == 'proposed' for role in roles.ROLES),
                **FLAGS})
        page_views.append({**page_ref, 'header_roles': copy.deepcopy(proposal['header_roles']),
            'source_layout': proposal.get('layout'), 'source_state': proposal['state'],
            'source_reason': proposal.get('reason'),
            'word_inventory': list(words), 'words_outside_bands': sorted(set(words)-band_words),
            'original_word_conservation': copy.deepcopy(proposal.get('word_conservation')),
            'native_unresolved': copy.deepcopy(proposal.get('unresolved') or []),
            'source_cell_count': len(native_cells) if geometry else None,
            'unclosed_source_cell_indices': [
                index for index, cell in enumerate(native_cells)
                if cell['four_observed_borders'] is False],
            'source_cells': [{'index': i, 'cell': copy.deepcopy(value)}
                             for i, value in sorted(cells.items())],
            'continuation': copy.deepcopy(item.get('continuation'))})
    for groups, reason in ((uses, 'source_cell_shared_across_bands'),
                           (word_uses, 'source_words_shared_across_bands')):
        for group in groups.values():
            if len(group) > 1:
                for index in group:
                    row_views[index].update(row_type='unresolved', reason=reason, fields_complete=False)
                    row_views[index]['row_issues'] = sorted(
                        set(row_views[index]['row_issues']) | {reason})
    numbers = {}
    for row in row_views:
        if row['row_type'] == 'candidate_work':
            numbers.setdefault(row['fields']['number']['value'], []).append(row)
    for group in numbers.values():
        if len(group) > 1:
            # No section path or cross-page work identity is invented. Keep
            # all source instances instead of choosing/merging one by text.
            for row in group:
                row.update(row_type='unresolved', reason='printed_position_identity_not_unique',
                           fields_complete=False)
                row['row_issues'].append('printed_position_identity_not_unique')
    positions = [row for row in row_views if row['row_type'] == 'candidate_work']
    other = [row for row in row_views if row['row_type'] != 'candidate_work']
    for row in positions:
        fields = row['fields']
        for role in ('number', 'name', 'unit'):
            row[role] = fields[role]['value'] if fields[role]['state'] == 'proposed' else None
        row['quantity'] = (fields['quantity']['printed_decimal']
                           if fields['quantity']['state'] == 'proposed' else None)
        for family in ('unit_price', 'amount'):
            row[family] = {
                component: fields[family+'.'+component]['printed_decimal']
                if fields[family+'.'+component]['state'] == 'proposed' else None
                for component in ('material', 'work', 'total')}
    return {'positions': positions, 'source_bands': other, 'pages': page_views,
            'conservation': {'source_band_count': len(row_views), 'position_count': len(positions),
                'preserved_other_bands': len(other),
                'input_words': sum(len(page['word_inventory']) for page in page_views)}}


def propose(record, *, previous_work=0, deadline=None):
    """Return pending rows without changing the record or any active estimates.

    previous_work carries an existing Reader charge. Refusal returns no partial
    worklist; input references are validated before their bounded copies.
    """
    try:
        _need(isinstance(record, dict) and type(record.get('sha256')) is str
              and roles.SHA.fullmatch(record['sha256']) and type(record.get('pages')) is int
              and 0 < record['pages'] <= MAX_PAGES and isinstance(record.get('scan'), dict)
              and not record.get('removed_at'), 'scan_rds_source')
        budget = roles._Budget(deadline if deadline is not None else time.monotonic()+roles.SECONDS,
                               previous_work, roles.MAX_WORK)
        budget.add(0)
        checked = _inputs(record, budget)
        _need(bool(checked), 'scan_rds_source_pages_unavailable')
        for previous, current in zip(checked, checked[1:]):
            if (not previous[1] or not current[1]
                    or current[0]['proposal'].get('layout') != 'unlabelled_source_bands'):
                continue  # The same continuation eligibility as tables.previews.
            before = budget.used
            relation, used = continuation.derive(previous[1], current[1], previous[0], current[0],
                                                 previous_work=before)
            budget.add(used-before)
            current[0]['continuation'] = relation
        result = _project(record, checked, budget)
        result.update(schema=SCHEMA, reader_version=VERSION, state='pending_source_review',
            source={'sha256': record['sha256'], 'page_count': record['pages'],
                    'observed_pages': [item[0]['proposal']['local_page_zero_based']
                                       for item in checked],
                    'coverage': 'observed_scan_pages_only',
                    'page_coverage_complete': len(checked) == record['pages']
                    and [item[0]['proposal']['local_page_zero_based'] for item in checked]
                    == list(range(record['pages'])),
                    'method': 'validated_native_scan_cells_and_words'},
            excluded_from_active_calculation=True, **FLAGS)
        # Preserve the complete output or refuse. This is an explicit byte/work
        # charge, not a claim to count all decoder/serializer CPU operations.
        raw = _bytes(result)
        budget.add(len(raw))
        result['charged_work'] = budget.used-previous_work
        result['content_sha256'] = _digest(result)
        _bytes(result)
        return result
    except (roles.RoleLimit, tables.TableLimit, quotes.QuoteLimit, cache.CacheProblem) as exc:
        raise CandidateLimit(str(exc)) from None
    except (roles.RoleProblem, tables.TableProblem, quotes.QuoteProblem,
            KeyError, TypeError, AttributeError, IndexError, OverflowError, RecursionError) as exc:
        raise CandidateProblem(str(exc)) from None


def validate(value, record, *, previous_work=0, deadline=None):
    """Verify against the complete deterministic source-bound projection."""
    actual = _bytes(value)
    expected = propose(record, previous_work=previous_work, deadline=deadline)
    _need(actual == _bytes(expected), 'scan_rds_source_proposal_differs')
    return copy.deepcopy(expected)
