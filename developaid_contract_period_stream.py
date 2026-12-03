"""Native source ownership of KS periods; never an owner/source decision."""
from __future__ import annotations

import copy
import math
import re

SCHEMA = 'ks6-qualified-period-stream-v1'
REASON = ('Сохранены пересекающиеся ведомости с разным составом. Источник выполнения не выбран. '
          'Суммы каждой книги показаны отдельно и не складываются.')
ORIGIN_FIELDS = ('filename', 'sheet', 'row', 'file_sha256', 'snapshot_id', 'source_date')
FACTS = ('quantity', 'material_quantity', 'amount', 'work_amount', 'material_amount')


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def nonempty(period):
    return any(numeric(period.get(key)) and period[key] != 0 for key in FACTS)


def normalize(period, native_source):
    """Pin a genuine uncomposed book's origin before composing its views."""
    result = copy.deepcopy(period)
    source = dict(result.get('source') or {})
    conflict = any(source.get(key) and native_source.get(key) and source[key] != native_source[key]
                   for key in ('file_sha256', 'snapshot_id', 'source_date', 'filename', 'sheet', 'row'))
    for key in ORIGIN_FIELDS:
        if key in native_source:
            source.setdefault(key, native_source[key])
    result['source'] = source
    if conflict:
        result['source_origin_conflict'] = True
    return result


def source(item, period):
    """Own period/selection provenance wins; a composed latest row is no origin."""
    chosen = period.get('selected_source')
    own = dict(period.get('source') or {})
    composed = bool(item.get('history_sources') or item.get('detail_history_state'))
    base = {} if composed else {key: value for key, value in (item.get('source') or {}).items()
                               if key in ORIGIN_FIELDS}
    if not composed:
        base.setdefault('file_sha256', item.get('file_sha256'))
    if isinstance(chosen, dict):
        base.update({key: chosen[key] for key in ORIGIN_FIELDS if key in chosen})
    conflict = period.get('source_origin_conflict') or any(
        own.get(key) and base.get(key) and own[key] != base[key]
        for key in ('file_sha256', 'snapshot_id', 'source_date', 'filename', 'sheet', 'row'))
    base.update(own)
    if conflict:
        base['file_sha256'] = None
        base['origin_problem'] = 'Происхождение периода противоречит сохранённому исходнику.'
    return base


def blocked(value):
    return (value.get('period_source_selection') or {}).get('state') == 'unknown'


def _original_intervals(ledger):
    """Existing disjoint-increment policy, using the full original before cut."""
    from developaid_contract_detail_history import _day
    from developaid_monitor_contracts import _identity
    from developaid_monitor_statement_sources import _family_references, _qualified_source, _proof_items
    reference, = _family_references([(ledger, [])])
    year = ledger.get('period_year')
    if (_identity(ledger) is None or ledger.get('source_complete') is not True
            or not _qualified_source(reference, ledger) or _proof_items(ledger) is None
            or year is not None and (type(year) is not int or not 2000 <= year <= 2099)):
        return None
    intervals = []
    for item in ledger.get('items') or []:
        if item.get('is_group'):
            continue
        origin = dict(item.get('source') or ledger.get('source') or {}, file_sha256=ledger.get('file_sha256'),
                      snapshot_id=ledger.get('archive_snapshot_id'), source_date=ledger.get('source_date'))
        for period in item.get('periods') or []:
            if not nonempty(period):
                continue
            first,last = _day(period.get('date_start')),_day(period.get('date_end'))
            if (not first or not last or first > last
                    or year is not None and not first.year <= year <= last.year
                    or normalize(period, origin).get('source_origin_conflict')):
                return None
            intervals.append((first,last))
    return intervals or None



def _annual_observation(ledger, intervals):
    """Qualify declared annual observations, never physical file/stream aliases.

    Inspect each whole ORIGINAL source once, before any period cut or inferred
    dates. Only the existing name/unit identities may be canonicalized.
    """
    from developaid_contract_detail_history import _day, _norm, normalize_unit, _identity, _PLAN
    from developaid_monitor_contracts import _identity as contract_identity
    from developaid_monitor_statement_sources import _family_references, _family, _proof_items
    from developaid_monitor_statement_union import _digest
    year = ledger.get('period_year')
    if (not intervals or type(year) is not int or not 2000 <= year <= 2099
            or ledger.get('period_scope') not in (None, 'annual')
            or ledger.get('document_form') not in ('cumulative', 'ks6a')
            or ledger.get('source_complete') is not True
            or ledger.get('period_dates_known') is not True):
        return None
    indexed = _proof_items(ledger)
    if not indexed:
        return None
    axes, extra = {}, []
    for place, item in indexed:
        if any(field in item and type(item[field]) is not bool
               for field in ('is_group', 'is_duplicate')):
            return None
        extra.append((place, tuple(item.get(field) for field in _PLAN),
                      item.get('completed_amount_basis'), item.get('planned_cost_method')))
        if item.get('is_group'):
            continue
        identity, valid = _identity(ledger, item)
        if (not valid or identity in axes or item.get('is_duplicate') is True
                or any(not numeric(item.get(field)) or item[field] < 0
                       for field in ('plan_quantity', 'planned_amount'))
                or any(item.get(field) is not None and
                       (not numeric(item[field]) or item[field] < 0)
                       for field in ('planned_work_amount', 'planned_material_amount'))
                or 'planned_cost_split' in item and type(item['planned_cost_split']) is not bool):
            return None
        origin = dict(item.get('source') or ledger.get('source') or {},
                      file_sha256=ledger.get('file_sha256'),
                      snapshot_id=ledger.get('archive_snapshot_id'), source_date=ledger.get('source_date'))
        axis = []
        for period in item.get('periods') or []:
            first, last = _day(period.get('date_start')), _day(period.get('date_end'))
            label = period.get('label')
            if (not first or not last or first > last or first.year != year or last.year != year
                    or type(label) is not str or not label.strip()
                    or normalize(period, origin).get('source_origin_conflict')):
                return None
            movement = (first, last, label)
            if any(not (last < start or end < first) for start, end, _ in axis):
                return None
            axis.append(movement)
        if not axis:
            return None
        axes[identity] = tuple(axis)
    if not axes:
        return None
    canonical = copy.deepcopy(ledger)
    for item in canonical['items']:
        item['name'], item['unit'] = _norm(item.get('name')), normalize_unit(item.get('unit'))
    reference, = _family_references([(canonical, [])])
    family = _family(reference, canonical)
    if family is None:
        return None
    definition = _digest([contract_identity(ledger), family, extra,
        {field: ledger.get(field) for field in
         ('period_scope', 'document_form', 'source_profile', 'amount_scope')}])
    return definition, axes


def _same_annual_observations(left, right):
    """Exact named overlaps may revise; distinct intervals must be disjoint."""
    if not left or not right or left[0] != right[0] or left[1].keys() != right[1].keys():
        return False
    return all(last < other_first or other_last < first
               or (first, last, label) == (other_first, other_last, other_label)
               for identity, periods in left[1].items()
               for first, last, label in periods
               for other_first, other_last, other_label in right[1][identity])

def describe(selection, money):
    """Plain literal source evidence shared by both existing workbook surfaces."""
    if not selection:
        return []
    lines = [selection['reason']]
    for entry in selection.get('per_source') or []:
        origin = entry['source']
        amounts = ', '.join(str(p['label'])+': '+money(p['amount']) if numeric(p.get('amount'))
                            else str(p['label'])+': не подтверждено' for p in entry['period_amounts'])
        lines.append(str(origin.get('filename') or 'Книга')+', лист '+str(origin.get('sheet') or '')+
                     ', источник от '+str(origin.get('source_date') or '')+'. '+amounts+
                     '. Отдельный итог: '+(money(entry['total']) if numeric(entry.get('total')) else 'не подтверждён')+
                     '. SHA256 '+str(origin.get('file_sha256') or 'не подтверждён')+'.')
    for origin in selection.get('qualified_sources') or []:
        lines.append('Источник независимой области: '+str(origin.get('filename') or 'Книга')+
                     ', лист '+str(origin.get('sheet') or '')+', от '+str(origin.get('source_date') or '')+
                     '. SHA256 '+str(origin.get('file_sha256') or '')+'.')
    return lines


def prepare(sources, families):
    """Keep whole-source proof and qualified declared-calendar observations."""
    from developaid_monitor_contracts import _identity
    from developaid_monitor_statement_union import _source, _digest
    from developaid_monitor_statement_sources import _CONTENT, _content, _proof_items
    from developaid_contract_detail_history import _view_values, _identity as work_identity
    domains, records, by_sha, rejected, conflicting_books = [], [], {}, set(), set()
    unverified = False
    for ordinal, (ledger, views) in enumerate(sources):
        origin = dict(ledger.get('source') or {}, file_sha256=ledger.get('file_sha256'),
                      snapshot_id=ledger.get('archive_snapshot_id'), source_date=ledger.get('source_date'))
        key = _source(origin)
        # A SHA is provenance, not permission to hide contradictory native
        # parses. Only the existing complete family proof supplies aliases.
        family = families.get(key) or ('unproved_native_binding', key, ordinal)
        sha = origin.get('file_sha256')
        valid_sha = isinstance(sha, str) and re.fullmatch('[0-9a-f]{64}', sha)
        if not valid_sha:
            rejected.add(key)
            unverified = True
        else:
            content = {k: ledger.get(k) for k in _CONTENT}
            indexed = _proof_items(ledger)
            if indexed is not None:
                content['items'] = [item for _,item in indexed]
            ordered_views = sorted(views, key=lambda view: _digest([
                (view.get('source') or {}).get('sheet'), (view.get('source') or {}).get('row')]))
            signature = _digest([_content(content),
                [(work_identity(ledger, view), _view_values(view)) for view in ordered_views]])
            previous = by_sha.setdefault((sha,origin.get('sheet')), [])
            if any(value != signature for _,value in previous):
                conflicting_books.add((sha,origin.get('sheet')))
                rejected.add(key)
                rejected.update(other for other,_ in previous)
            previous.append((key,signature))
        domain = (_identity(ledger), ledger.get('period_year'), ledger.get('period_scope'),
                  *(str(ledger.get(k) or '') for k in ('object_scope', 'system_scope', 'site_scope')))
        intervals = _original_intervals(ledger)
        domains.append((domain, family, key, intervals, _annual_observation(ledger, intervals)))
        records.append((ledger, views, origin, key))
    for index, (left, family, key, intervals, annual) in enumerate(domains):
        for right, other_family, other_key, other_intervals, other_annual in domains[index+1:]:
            same_contract = left[0] == right[0]
            separate_years = type(left[1]) is int and type(right[1]) is int and left[1] != right[1]
            compatible_scope = all(not a or not b or a == b for a,b in zip(left[3:],right[3:]))
            printed_disjoint = (left[1:] == right[1:] and intervals and other_intervals
                and all(last < other_first or other_last < first
                        for first,last in intervals for other_first,other_last in other_intervals))
            if (same_contract and not separate_years and compatible_scope and family != other_family
                    and not printed_disjoint and not _same_annual_observations(annual, other_annual)):
                rejected.update((key,other_key))
    if not rejected:
        return set(), None
    books = {}
    for ordinal, (ledger, views, origin, key) in enumerate(records):
        if key not in rejected:
            continue
        sha = origin.get('file_sha256')
        book_key = (sha, origin.get('sheet')) if isinstance(sha,str) and re.fullmatch('[0-9a-f]{64}',sha) else ('unverified', key)
        if (sha,origin.get('sheet')) in conflicting_books:
            book_key = ('contradictory_parse',key,ordinal)
        values = [period for item in views if not item.get('is_group') and not item.get('is_duplicate')
                  for period in [*(item.get('periods') or []), *(item.get('undated_periods') or [])]
                  if nonempty(period)]
        leaves = [item for item in views if not item.get('is_group') and not item.get('is_duplicate')]
        explicit_zero = bool(leaves) and all(not item.get('future_periods_excluded') and
            (item.get('reported_completed_amount') if item.get('completed_amount') is None else item.get('completed_amount')) == 0
            for item in leaves)
        labels = list(dict.fromkeys(str(p.get('label') or '') for p in values))
        amounts = [{'label': label,
                    'amount': math.fsum(p['amount'] for p in values if str(p.get('label') or '') == label)
                              if all(numeric(p.get('amount')) for p in values if str(p.get('label') or '') == label) else None,
                    'nonzero_observations': sum(str(p.get('label') or '') == label for p in values)}
                   for label in labels]
        entry = {'source': copy.deepcopy(origin), 'period_amounts': amounts,
                 'total': math.fsum(p['amount'] for p in values) if values and all(numeric(p.get('amount')) for p in values) else 0.0 if explicit_zero else None,
                 'state': 'unqualified_overlap', 'aliases': []}
        previous = books.get(book_key)
        if previous is None:
            books[book_key] = entry
        elif str(origin.get('source_date') or '') > str(previous['source'].get('source_date') or ''):
            entry['aliases'] = [previous['source'], *previous['aliases']]
            books[book_key] = entry
        else:
            previous['aliases'].append(copy.deepcopy(origin))
    per_source = list(books.values())
    reason = ('Не подтверждён неизменный отпечаток исходной книги. Её значения сохранены отдельно.' if unverified else
              'Сохранённые разборы одного исходника противоречат друг другу. Их значения не выбраны автоматически.' if conflicting_books else REASON)
    code = 'unverified_source_origin' if unverified else 'contradictory_native_parse' if conflicting_books else 'unqualified_statement_overlap'
    return rejected, {'schema': SCHEMA, 'state': 'unknown', 'reason_code': code,
                      'reason': reason, 'observed_source_hashes': sorted({x['source']['file_sha256'] for x in per_source
                          if isinstance(x['source'].get('file_sha256'), str) and re.fullmatch('[0-9a-f]{64}', x['source']['file_sha256'])}),
                      'unresolved_nonzero_observations': sum(p['nonzero_observations'] for x in per_source for p in x['period_amounts']),
                      'per_source': per_source}
