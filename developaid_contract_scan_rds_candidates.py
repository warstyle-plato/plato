"""Pure pending scan-RDS rows. No I/O, source choice or financial adoption.

propose(record) validates the record's ordinary generation-3 WORD/table operands.
There is no second caller-selected page set that can differ from its BODY.
No formatter text, PDF/OCR/native producer or active estimate is consumed.
"""
from __future__ import annotations

import copy
import hashlib
import json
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


def _project(record, pages, budget, *, _share=False):
    # V2 references the operation's private validated source views instead of
    # deep-copying the expanded witness tree for the entire document.
    copied = (lambda value: value) if _share else copy.deepcopy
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
                'fields': copied(fields), 'field_source_cell_indices': role_cells,
                'source_diagnostics': copied(row.get('diagnostics') or []),
                'header_annotation': copied(row.get('header_annotation')),
                'original_local_fields': copied(row['fields'])
                if item.get('continuation') else None,
                'unresolved_word_ids': sorted(remaining),
                'unknown_roles': [role for role in roles.ROLES
                                  if fields[role]['state'] != 'proposed'],
                'fields_complete': kind == 'candidate_work' and all(
                    fields[role]['state'] == 'proposed' for role in roles.ROLES),
                **FLAGS})
        page_views.append({**page_ref, 'header_roles': copied(proposal['header_roles']),
            'source_layout': proposal.get('layout'), 'source_state': proposal['state'],
            'source_reason': proposal.get('reason'),
            'word_inventory': list(words), 'words_outside_bands': sorted(set(words)-band_words),
            'original_word_conservation': copied(proposal.get('word_conservation')),
            'native_unresolved': copied(proposal.get('unresolved') or []),
            'source_cell_count': len(native_cells) if geometry else None,
            'unclosed_source_cell_indices': [
                index for index, cell in enumerate(native_cells)
                if cell['four_observed_borders'] is False],
            'source_cells': [{'index': i, 'cell': copied(value)}
                             for i, value in sorted(cells.items())],
            'continuation': copied(item.get('continuation'))})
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


def _prepare(record, budget, *, share=False):
    _need(isinstance(record, dict) and type(record.get('sha256')) is str
          and roles.SHA.fullmatch(record['sha256']) and type(record.get('pages')) is int
          and 0 < record['pages'] <= MAX_PAGES and isinstance(record.get('scan'), dict)
          and not record.get('removed_at'), 'scan_rds_source')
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
    result = _project(record, checked, budget, _share=share)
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
    return result


def propose(record, *, previous_work=0, deadline=None):
    """Return pending rows without changing the record or any active estimates.

    previous_work carries an existing Reader charge. Refusal returns no partial
    worklist; input references are validated before their bounded copies.
    """
    try:
        budget = roles._Budget(deadline if deadline is not None else time.monotonic()+roles.SECONDS,
                               previous_work, roles.MAX_WORK)
        result = _prepare(record, budget)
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


NORMALIZED_SCHEMA = 'pending-scan-rds-worklist-v2'
NORMALIZED_VERSION = 2
FIELD_SUMMARY_KEYS = ('state','value','printed_decimal','reason','quality','catalogue_ref')
CATALOGUE_KINDS = ('field','original_local_fields','source_diagnostics','header_annotation',
                   'row_source','header_roles','source_cell','word_inventory',
                   'original_word_conservation','native_unresolved','continuation')
PAGE_BINDING_KEYS = ('source_sha256','local_page_zero_based','frame_sha256',
                     'word_observation_sha256','table_content_sha256','proposal_sha256',
                     'geometry_sha256','continuation_sha256','profile_sha256','geometry_version')


def _normalise_projection(projection, budget):
    """Reference exact source slots; never walk/copy the whole expanded tree.

    The returned values are private producer/codec context, not persisted
    claims. Public Reader obtains them only by the ordinary whole-source
    validation path. Descriptor indices are explicit protocol identifiers.
    """
    entries=[];values=[];ids={};continuations=[];bands=set()
    kinds={name:i for i,name in enumerate(CATALOGUE_KINDS)}
    role_ids={name:i for i,name in enumerate(roles.ROLES)}
    pages={page['local_page_zero_based']:i for i,page in enumerate(projection['pages'])}
    authorities=[{key:page[key] for key in PAGE_BINDING_KEYS} for page in projection['pages']]
    def ref(kind,page,index,role,value):
        descriptor=(kinds[kind],page,index,None if role is None else role_ids[role])
        budget.add()
        if descriptor not in ids:
            _need(len(entries)<tables.MAX_NODES,'scan_rds_catalogue_count')
            ids[descriptor]=len(entries);entries.append(list(descriptor));values.append(value)
        else:
            _need(_bytes(values[ids[descriptor]])==_bytes(value),'scan_rds_catalogue_source_differs')
        return {'catalogue_ref':ids[descriptor]}
    result={**projection,'schema':NORMALIZED_SCHEMA,'reader_version':NORMALIZED_VERSION,
            'projection_format':{'schema':projection['schema'],'reader_version':projection['reader_version']},
            'field_summary_keys':list(FIELD_SUMMARY_KEYS)}
    for group in ('positions','source_bands'):
        output=[]
        for row in projection[group]:
            budget.add(1+len(roles.ROLES)*len(FIELD_SUMMARY_KEYS))
            source=row['source'];page=pages[source['local_page_zero_based']];band=source['band_index']
            _need((page,band) not in bands,'scan_rds_duplicate_source_band');bands.add((page,band))
            fields={}
            for role in roles.ROLES:
                value=row['fields'][role]
                fields[role]=[value.get(key) for key in FIELD_SUMMARY_KEYS[:-1]]+[
                    ref('field',page,band,role,value)['catalogue_ref']]
            item={**row,'fields':fields,'source':ref('row_source',page,band,None,source),
                  'source_diagnostics':ref('source_diagnostics',page,band,None,row['source_diagnostics']),
                  'original_local_fields':ref('original_local_fields',page,band,None,row['original_local_fields'])
                  if row['original_local_fields'] is not None else None,
                  'header_annotation':ref('header_annotation',page,band,None,row['header_annotation'])
                  if row['header_annotation'] is not None else None}
            output.append(item)
        result[group]=output
    _need(len(bands)==projection['conservation']['source_band_count'],'scan_rds_band_conservation')
    output=[]
    for page_index,page in enumerate(projection['pages']):
        budget.add(1+len(page['source_cells']))
        item={**page}
        for key in ('header_roles','word_inventory','original_word_conservation','native_unresolved'):
            item[key]=ref(key,page_index,None,None,page[key])
        item['source_cells']=[{'index':cell['index'],
            'cell':ref('source_cell',page_index,cell['index'],None,cell['cell'])}
            for cell in page['source_cells']]
        if page['continuation'] is not None:
            item['continuation']=ref('continuation',page_index,None,None,page['continuation'])
            continuations.append({'page_ref':page_index,'value':page['continuation']})
        output.append(item)
    result['pages']=output
    result['source_catalogue']={'entry_keys':['kind','page_ref','source_index','role'],
        'kinds':list(CATALOGUE_KINDS),'roles':list(roles.ROLES),'entries':entries,
        'authorities':authorities,'continuations':continuations}
    return result,values


def _build_normalized(record, *, previous_work=0, deadline=None):
    _need(cache.encoded(record),'scan_rds_v2_requires_encoded_body')
    budget=roles._Budget(deadline if deadline is not None else time.monotonic()+roles.SECONDS,
                         previous_work,roles.MAX_WORK)
    projection=_prepare(record,budget,share=True)
    result,values=_normalise_projection(projection,budget)
    raw=_bytes(result);budget.add(len(raw))
    result['charged_work']=budget.used-previous_work
    result['content_sha256']=_digest(result);_bytes(result)
    return result,values


def _validated_normalized(record, *, previous_work=0, deadline=None):
    try:
        return _build_normalized(record,previous_work=previous_work,deadline=deadline)
    except (roles.RoleLimit,tables.TableLimit,quotes.QuoteLimit,cache.CacheProblem) as exc:
        raise CandidateLimit(str(exc)) from None
    except (roles.RoleProblem,tables.TableProblem,quotes.QuoteProblem,KeyError,TypeError,
            AttributeError,IndexError,OverflowError,RecursionError) as exc:
        raise CandidateProblem(str(exc)) from None


def propose_normalized(record, *, previous_work=0, deadline=None):
    """Explicit v2, with complete source references and no active adoption."""
    result,_=_validated_normalized(record,previous_work=previous_work,deadline=deadline)
    return result


class _Views:
    """Bounded codec views; this private base alone grants no source authority."""
    def __init__(self,value,values):
        # Copy the <=1MiB normalized bytes, not the expanded whole projection.
        self._value=json.loads(_bytes(value));self._values=tuple(values)
        _need(len(values)==len(value['source_catalogue']['entries']),'scan_rds_catalogue_count')

    def _reference(self,ref,kind):
        _need(type(ref)is dict and set(ref)=={'catalogue_ref'} and type(ref['catalogue_ref'])is int,
              'scan_rds_catalogue_ref')
        index=ref['catalogue_ref'];entries=self._value['source_catalogue']['entries']
        _need(0<=index<len(entries) and entries[index][0]==CATALOGUE_KINDS.index(kind),
              'scan_rds_catalogue_kind')
        return self._values[index]

    def _row(self,group,index):
        _need(group in ('positions','source_bands') and type(index)is int
              and 0<=index<len(self._value[group]),'scan_rds_selected_row')
        return self._value[group][index]

    def _field(self,row,role):
        _need(role in roles.ROLES,'scan_rds_selected_role')
        summary=row['fields'][role]
        _need(type(summary)is list and len(summary)==len(FIELD_SUMMARY_KEYS),'scan_rds_field_summary')
        value=self._reference({'catalogue_ref':summary[-1]},'field')
        _need(_bytes(summary[:-1])==_bytes([value.get(key) for key in FIELD_SUMMARY_KEYS[:-1]]),
              'scan_rds_field_summary_differs')
        return value

    def field(self,group,index,role):
        value=self._field(self._row(group,index),role);_bytes(value)
        return copy.deepcopy(value)

    def row(self,group,index):
        value={**self._row(group,index)}
        value['fields']={role:self._field(value,role) for role in roles.ROLES}
        for key,kind in (('source','row_source'),('source_diagnostics','source_diagnostics'),
                         ('original_local_fields','original_local_fields'),
                         ('header_annotation','header_annotation')):
            if value[key] is not None:value[key]=self._reference(value[key],kind)
        _bytes(value);return copy.deepcopy(value)

    def page(self,index):
        _need(type(index)is int and 0<=index<len(self._value['pages']),'scan_rds_selected_page')
        value={**self._value['pages'][index]}
        for key in ('header_roles','word_inventory','original_word_conservation','native_unresolved','continuation'):
            if value[key] is not None:value[key]=self._reference(value[key],key)
        value['source_cells']=[{'index':cell['index'],
            'cell':self._reference(cell['cell'],'source_cell')} for cell in value['source_cells']]
        _bytes(value);return copy.deepcopy(value)

    def metadata(self):
        excluded={'positions','source_bands','pages','source_catalogue','field_summary_keys',
                  'projection_format','charged_work','content_sha256','schema','reader_version'}
        value={k:v for k,v in self._value.items() if k not in excluded}
        value.update(self._value['projection_format']);_bytes(value)
        return copy.deepcopy(value)


class Reader(_Views):
    """Validate one complete catalogue against wholefresh, then bounded views.

    No whole-expanded decoder is provided. Existing v1 records are historical
    and are not silently converted or treated as a current v2 component.
    """
    def __init__(self,value,record, *, previous_work=0,deadline=None):
        actual=_bytes(value)
        expected,values=_validated_normalized(record,previous_work=previous_work,deadline=deadline)
        _need(actual==_bytes(expected),'scan_rds_source_proposal_differs')
        super().__init__(expected,values)
