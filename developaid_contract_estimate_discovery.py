"""Parser coverage and pending source evidence are separate from active RDS."""
from __future__ import annotations

import copy
import hashlib
import math
import re
from decimal import Decimal, localcontext

READER_VERSION = 1
SCHEMA = 'estimate-discovery-v1'
ACTIVE_FIELDS = ('estimates', 'estimate_composition')


class DiscoveryProblem(ValueError):
    """A pending observation cannot silently change or borrow an active scope."""


def _digest(value):
    from developaid_contract_identity_store import digest
    return digest(value)


def native_coverage(data, page_count, mentioned_pages, estimate_pages, estimate_reader, composition_reader):
    return {'reader_version': READER_VERSION, 'source_pdf_sha256': hashlib.sha256(data).hexdigest() if data else None,
        'coverage': 'full_native_document', 'method': 'native_text_and_rules',
        'pages_inspected': list(range(1, page_count+1)), 'page_count': page_count,
        'mentioned_pages': sorted(set(mentioned_pages)), 'estimate_pages': sorted(set(estimate_pages)),
        'state': 'recognized' if estimate_pages else 'mentioned_unread' if mentioned_pages else 'not_mentioned',
        'estimate_reader_version': estimate_reader, 'composition_reader_version': composition_reader,
        'financial_coverage_complete': False, 'full_six_reader_version': 1,
        'accepted_six_reader_version': 1, 'equipment_header_version': 1, 'subtotal_header_version': 1}


def _version(marker, label):
    if marker is None:
        return None
    if not isinstance(marker, dict) or type(marker.get('reader_version')) is not int:
        raise DiscoveryProblem(f'Версия компонента {label} не подтверждена.')
    version = marker['reader_version']
    if version > READER_VERSION:
        raise DiscoveryProblem(f'Версия компонента {label} новее установленной; источник не изменён.')
    return version


def current(record, *, max_pages, estimate_reader, composition_reader):
    """Only a genuine complete native pass can make this component current."""
    if record.get('scan') is not None or record.get('act'):
        return True
    layout = record.get('estimate_layout')
    version = _version(layout, 'разбора РДС')
    _validate_pending(record)
    if version != READER_VERSION:
        return False
    for key, installed in (('estimate_reader_version', estimate_reader), ('composition_reader_version', composition_reader)):
        seen = layout.get(key)
        if type(seen) is not int or seen > installed:
            raise DiscoveryProblem('Версия исходного разбора РДС не поддерживается; источник не изменён.')
        if seen != installed:
            return False
    count = record.get('pages')
    mentioned, estimated = layout.get('mentioned_pages'), layout.get('estimate_pages')
    valid_pages = lambda values: (isinstance(values, list) and all(type(p) is int and 1 <= p <= count for p in values)
                                 and values == sorted(set(values)))
    if (type(count) is not int or not 0 < count <= max_pages or layout.get('page_count') != count
            or layout.get('coverage') != 'full_native_document' or layout.get('method') != 'native_text_and_rules'
            or layout.get('pages_inspected') != list(range(1, count+1))
            or not re.fullmatch(r'[0-9a-f]{64}', str(record.get('sha256') or ''))
            or layout.get('source_pdf_sha256') != record.get('sha256')
            or not valid_pages(mentioned) or not valid_pages(estimated)
            or layout.get('state') != ('recognized' if estimated else 'mentioned_unread' if mentioned else 'not_mentioned')
            or layout.get('financial_coverage_complete') is not False):
        raise DiscoveryProblem('Полнота или исходник компонента РДС не подтверждены; источник не изменён.')
    for field, label in (('accepted_six_reader_version', 'РДС на принятые работы'),
                         ('full_six_reader_version', 'шестиколоночной РДС'),
                         ('subtotal_header_version', 'РДС с промежуточными итогами'),
                         ('equipment_header_version', 'граф оборудования и СМР')):
        if field in layout and (type(layout[field]) is not int or layout[field] != 1):
            raise DiscoveryProblem(f'Версия чтения {label} не поддерживается.')
    if layout['state'] == 'mentioned_unread' and not record.get('estimates'):
        if 'subtotal_header_version' not in layout and layout['page_count'] == 1:
            return False
        if 'equipment_header_version' not in layout:
            return False
        if record.get('agreement') and not {'accepted_six_reader_version', 'full_six_reader_version'} <= layout.keys():
            return False
    return layout.get('active_scope_sha256') == _digest(active_scope(record))


def active_scope(record):
    result = {}
    for key in ACTIVE_FIELDS:
        result[key+'_present'] = key in record
        result[key] = record.get(key)
    return result


def bound_layout(record, layout):
    """The observation is current for this exact retained active preimage only."""
    return {**copy.deepcopy(layout), 'active_scope_sha256': _digest(active_scope(record))}


def _payload(record):
    return {'estimates': copy.deepcopy(record.get('estimates')),
            'estimate_composition_present': 'estimate_composition' in record,
            'estimate_composition': copy.deepcopy(record.get('estimate_composition'))}


def _pending_pages(record, found):
    count, layout = record.get('pages'), record.get('estimate_layout') or {}
    if not isinstance(layout, dict):
        return False
    inspected = layout.get('pages_inspected')
    pages = found.get('pages')
    valid = lambda values: (isinstance(values, list) and all(
        type(p) is int and 1 <= p <= count for p in values) and values == sorted(set(values)))
    if (type(count) is not int or count < 1 or _version(layout, 'разбора РДС') != READER_VERSION
            or layout.get('source_pdf_sha256') != record.get('sha256')
            or layout.get('coverage') != 'full_native_document'
            or layout.get('method') != 'native_text_and_rules' or layout.get('page_count') != count
            or not isinstance(inspected, list) or len(inspected) != count
            or any(type(p) is not int or p != i for i, p in enumerate(inspected, 1))
            or not valid(pages) or not valid(layout.get('estimate_pages'))
            or pages != layout['estimate_pages']):
        return False
    estimates = found['payload']['estimates']
    observed_pages = set()
    for estimate in estimates:
        if not isinstance(estimate, dict):
            return False
        row_pages = []
        for key in ('positions', 'structure', 'totals', 'source_notes'):
            rows = estimate.get(key) or []
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                return False
            for row in rows:
                page = row.get('page')
                if page is not None:
                    if type(page) is not int:
                        return False
                    row_pages.append(page)
        declared = estimate.get('pages')
        if declared is None:
            declared = sorted(set(row_pages))  # Existing rows may carry the source page individually.
        if not valid(declared) or any(p not in declared for p in row_pages):
            return False
        observed_pages.update(declared)
    return not estimates or pages == sorted(observed_pages)


def _validate_pending(record):
    found = record.get('estimate_discovery')
    if found is None:
        return None
    if (_version(found, 'найденной РДС') != READER_VERSION or found.get('schema') != SCHEMA
            or found.get('state') != 'pending' or found.get('financial_adoption') is not False
            or found.get('source_pdf_sha256') != record.get('sha256')
            or found.get('active_scope_sha256') != _digest(active_scope(record))
            or not isinstance(found.get('payload'), dict)
            or not isinstance(found['payload'].get('estimates'), list)
            or type(found['payload'].get('estimate_composition_present')) is not bool
            or (not found['payload']['estimate_composition_present'] and found['payload'].get('estimate_composition') is not None)
            or found.get('candidate_sha256') != _digest(found['payload'])
            or not _pending_pages(record, found)):
        raise DiscoveryProblem('Найденная РДС не соответствует сохранённому исходнику или действующему расчёту.')
    return found


def _hierarchy_repair(old, fresh, installed):
    """Repair the existing leaf's proved parent, never admit a new priced scope."""
    from developaid_contract_documents import estimate_hierarchy_needs_read
    previous, observed = old.get('estimates'), fresh.get('estimates')
    if not previous or not observed or len(previous) != len(observed):
        return False
    changed = False
    for before, after in zip(previous, observed):
        if _digest(before) == _digest(after):
            continue
        version = before.get('reader_version')
        if ((version is not None and (type(version) is not int or not 0 < version < installed))
                or type(after.get('reader_version')) is not int or after['reader_version'] != installed
                or not estimate_hierarchy_needs_read(before)):
            return False
        excluded = {'reader_version', 'positions', 'structure', 'warnings'}
        if _digest({k:v for k,v in before.items() if k not in excluded}) != _digest(
                {k:v for k,v in after.items() if k not in excluded}):
            return False  # Includes every printed subtotal and its checked/unknown eligibility.
        # A newly decoded caption/building/floor or unknown-cost physical row
        # is new scope, even when it did not enter the priced positions list.
        # Only the proof of an already retained caption may be enriched here.
        stable_structure = lambda estimate: [{k:v for k,v in s.items() if k != 'zero_heading_evidence'}
                                            for s in estimate.get('structure') or []]
        if _digest(stable_structure(before)) != _digest(stable_structure(after)):
            return False
        left, right = before.get('positions') or [], after.get('positions') or []
        if not left or len(left) != len(right):
            return False
        for index, (prior, candidate) in enumerate(zip(left, right)):
            if _digest({k:v for k,v in prior.items() if k != 'group'}) != _digest(
                    {k:v for k,v in candidate.items() if k != 'group'}):
                return False
            if _digest(prior.get('group')) == _digest(candidate.get('group')):
                continue
            parent = candidate.get('group') or {}
            number = str(parent.get('number') or '')
            if (set(parent) != {'number', 'name'} or not re.fullmatch(r'\d+(?:\.\d+)*', number)
                    or not str(candidate.get('number') or '').startswith(number+'.')
                    or not any(s.get('number') == number and s.get('name') == parent['name']
                        and s.get('unit') is None and s.get('quantity') is None
                        and type(s.get('before_position')) is int and s['before_position'] <= index
                        and isinstance(s.get('zero_heading_evidence'), dict)
                        for s in after.get('structure') or [])):
                return False
            changed = True
    return changed


def _composition_repair(old, fresh, installed):
    """Restore an already retained legal clause, not a fresh-body-only declaration."""
    previous = old.get('estimate_composition')
    if previous is not None:
        version = previous.get('reader_version')
        if type(version) is not int or not 0 < version < installed:
            return False
    observed = fresh.get('estimate_composition') or {}
    declarations = observed.get('declarations') or []
    if observed.get('reader_version') != installed or not declarations:
        return False
    retained = (old.get('price') or {}).get('candidates') or []
    native = (fresh.get('price') or {}).get('candidates') or []
    for declaration in declarations:
        if declaration.get('state') != 'known':
            return False
        matches = [c for c in retained if c in native and c.get('page') == declaration.get('page')
            and c.get('value') == declaration.get('total') and c.get('amount_basis') == declaration.get('amount_basis')
            and re.search(r'складывается\s+из\s*:', c.get('quote') or '', re.I)
            and c['quote'] in (declaration.get('quote') or '')]
        if len(matches) != 1:
            return False
    return True


def _missing_headings(before, after):
    """Restore only captions already spelled out on retained source leaves."""
    if before.get('structure') or not isinstance(after.get('structure'), list) or not after['structure']:
        return False
    positions = before.get('positions') or []
    first = {}
    for index, position in enumerate(positions):
        if type(position.get('page')) is not int:
            return False
        section = position.get('section')
        if isinstance(section, str) and section:
            first.setdefault(('', section), index)
        group = position.get('group')
        if (isinstance(group, dict) and isinstance(group.get('number'), str) and group['number']
                and isinstance(group.get('name'), str) and group['name']):
            first.setdefault((group['number'], group['name']), index)
    seen = set()
    for item in after['structure']:
        if (not isinstance(item, dict) or set(item) - {'number', 'name', 'page', 'unit', 'quantity', 'before_position'}
                or item.get('unit') is not None or item.get('quantity') is not None
                or not isinstance(item.get('name'), str) or not item['name']
                or type(item.get('before_position')) is not int
                or type(item.get('page')) is not int):
            return False
        number, name, index = item.get('number'), item['name'], item['before_position']
        if not isinstance(number, str) or not 0 <= index < len(positions):
            return False
        if first.get((number, name)) != index or positions[index].get('page') != item['page']:
            return False
        identity = (number, name, index, item['page'])
        if identity in seen:
            return False
        seen.add(identity)
    return True


def _missing_checked_footer(before, after, old, fresh):
    """An absent footer may repeat the exact unchanged full-table leaf sum."""
    if (before.get('totals') or before.get('scope') != 'full' or before.get('annex') is not None
            or old.get('estimate_composition') or fresh.get('estimate_composition')):
        return False
    totals = after.get('totals')
    if not isinstance(totals, list) or len(totals) != 1 or not isinstance(totals[0], dict):
        return False
    total = totals[0]
    pages = before.get('pages')
    if (total.get('kind') != 'overall' or total.get('checked') is not True
            or not isinstance(pages, list) or type(total.get('page')) is not int or total['page'] not in pages):
        return False
    def finite(value):
        try:
            return type(value) in (int, float) and math.isfinite(value)
        except OverflowError:
            return False
    positions = before.get('positions') or []
    for field, key in (('amount', 'total'), ('material', 'material'), ('work', 'work')):
        value = total.get(field)
        if field != 'amount' and value is None:
            continue
        if any(not isinstance(position.get('amount'), dict) for position in positions):
            return False
        amounts = [position['amount'].get(key) for position in positions]
        if not finite(value) or not amounts or not all(finite(v) for v in amounts):
            return False
        # Preserve small printed terms even beside any finite IEEE-sized term.
        with localcontext() as context:
            context.prec = 1024
            if sum((Decimal(str(v)) for v in amounts), Decimal(0)) != Decimal(str(value)):
                return False
    return True


def _redundant_metadata_repair(old, fresh, installed):
    """Keep identical economic scope while restoring source-proved metadata."""
    previous, observed = old.get('estimates'), fresh.get('estimates')
    if (not isinstance(previous, list) or not isinstance(observed, list) or not previous
            or len(previous) != len(observed)):
        return False
    changed = False
    for before, after in zip(previous, observed):
        if _digest(before) == _digest(after):
            continue
        if (not isinstance(before, dict) or not isinstance(after, dict)
                or not isinstance(before.get('positions'), list) or not before['positions']
                or not all(isinstance(p, dict) for p in before['positions'])):
            return False
        version = before.get('reader_version')
        if (version is not None and (type(version) is not int or not 0 < version <= installed)
                or type(after.get('reader_version')) is not int or after['reader_version'] != installed):
            return False
        excluded = {'reader_version', 'structure', 'totals'}
        if _digest({k:v for k,v in before.items() if k not in excluded}) != _digest(
                {k:v for k,v in after.items() if k not in excluded}):
            return False  # Every leaf, price, quantity, page, edition and scope stays exact.
        if _digest(before.get('structure')) != _digest(after.get('structure')) and not _missing_headings(before, after):
            return False
        if _digest(before.get('totals')) != _digest(after.get('totals')) and not _missing_checked_footer(before, after, old, fresh):
            return False
        changed = True
    return changed


def _sanctioned_repairs(old, fresh, estimate_reader, composition_reader):
    identity = lambda record: [{key: value.get(key) for key in ('number', 'date')}
        if isinstance(value, dict) else value for value in (record.get('contract'), record.get('agreement'))]
    if old.get('estimate_discovery') is not None or identity(old) != identity(fresh):
        return {}
    same = _digest(old.get('estimates')) == _digest(fresh.get('estimates'))
    hierarchy = not same and _hierarchy_repair(old, fresh, estimate_reader)
    metadata = not same and _redundant_metadata_repair(old, fresh, estimate_reader)
    result = {'estimates': copy.deepcopy(fresh['estimates'])} if hierarchy or metadata else {}
    if (same or hierarchy or metadata) and _composition_repair(old, fresh, composition_reader):
        result['estimate_composition'] = copy.deepcopy(fresh['estimate_composition'])
    return result


def observation_patch(old, fresh, sha, *, max_pages, estimate_reader, composition_reader):
    """Keep new source scope pending; preserve narrowly proved legacy component repairs."""
    if old.get('scan') is not None or old.get('act'):
        raise DiscoveryProblem('Подтверждённый скан или акт не обновляется как нативная РДС.')
    if fresh.get('scan') is not None or fresh.get('act'):
        raise DiscoveryProblem('Вместо нативной РДС распознан другой вид документа; прежний источник сохранён.')
    if old.get('sha256') != sha or fresh.get('sha256') != sha or not current(
            fresh, max_pages=max_pages, estimate_reader=estimate_reader, composition_reader=composition_reader):
        raise DiscoveryProblem('Исходник полного разбора РДС не подтверждён.')
    prior = _validate_pending(old)
    repairs = _sanctioned_repairs(old, fresh, estimate_reader, composition_reader)
    retained = {**old, **repairs}
    payload = _payload(fresh)
    if not isinstance(payload['estimates'], list):
        raise DiscoveryProblem('Позиции исходной РДС не прочитаны.')
    result = {**repairs, 'estimate_layout': bound_layout(retained, fresh['estimate_layout'])}
    if payload == _payload(retained):
        return result  # Preserve an existing pending observation verbatim.
    if not payload['estimates'] and not old.get('estimates') and not payload['estimate_composition_present'] and 'estimate_composition' not in old:
        return result  # No financial source is added by an actually inspected empty component.
    if prior and prior['payload'] == payload:
        return result
    if prior:
        raise DiscoveryProblem('Сохранённая найденная РДС отличается от нового разбора; прежнее наблюдение не заменено.')
    result['estimate_discovery'] = {'schema': SCHEMA, 'reader_version': READER_VERSION,
        'state': 'pending', 'source_pdf_sha256': sha, 'prior_record_sha256': _digest(old),
        'active_scope_sha256': _digest(active_scope(retained)), 'candidate_sha256': _digest(payload),
        'payload': payload, 'pages': copy.deepcopy(fresh['estimate_layout']['estimate_pages']),
        'warnings': ['Новый разбор отличается от сохранённой РДС. Действующий расчёт использует прежние данные; '
                     'найденная РДС ожидает проверки источника.'] +
                    [note for estimate in payload['estimates'] for note in estimate.get('warnings') or []],
        'financial_adoption': False}
    return result


def preserve_active(old, target):
    """Keep active values and any held observation, including missing keys."""
    for key in ACTIVE_FIELDS+('estimate_discovery',):
        if key in old:
            target[key] = copy.deepcopy(old[key])
        else:
            target.pop(key, None)


def previews(records):
    """Readonly source evidence; consumers must never merge it into active estimates."""
    result = []
    for record in records:
        if record.get('removed_at') or record.get('scan') is not None or record.get('act'):
            continue
        found = _validate_pending(record)
        if found is None:
            continue
        estimates = copy.deepcopy(found['payload']['estimates'])
        if found.get('additional_work') is True and len(estimates) == 1:
            estimates[0]['scope'] = 'additional'
        groups = {(index, _digest(p['group'])) for index, estimate in enumerate(estimates) for p in estimate.get('positions') or []
                  if isinstance(p.get('group'), dict)}
        totals = [{'estimate_index': i, 'label': t.get('label'), 'page': t.get('page'),
                   'material': t.get('material'), 'work': t.get('work'), 'total': t.get('amount'),
                   'checked': t.get('checked'), 'reason': t.get('reason')}
                  for i, estimate in enumerate(estimates) for t in estimate.get('totals') or []]
        result.append({'state': 'pending', 'reader_version': READER_VERSION,
            'source': {'sha256': record['sha256'], 'filename': record.get('filename') or '',
                       'title': record.get('title') or '', 'pages': found.get('pages') or []},
            'active_scope_sha256': found['active_scope_sha256'], 'candidate_sha256': found['candidate_sha256'],
            'position_count': sum(len(e.get('positions') or []) for e in estimates), 'group_count': len(groups),
            'printed_totals': totals, 'estimates': estimates, 'warnings': found.get('warnings') or [],
            'financial_adoption': False, 'excluded_from_active_calculation': True})
    return result


def visible_previews(listed):
    """Use only the pending source already present in this immutable card."""
    documents = {}
    for record in listed.get('documents') or []:
        documents.setdefault(record.get('sha256'), []).append(record)
    result = []
    for item in listed.get('estimate_discoveries') or []:
        source = item.get('source') or {}
        matches = documents.get(source.get('sha256')) or []
        if (item.get('state') != 'pending' or type(item.get('reader_version')) is not int
                or item.get('reader_version') != READER_VERSION
                or item.get('financial_adoption') is not False
                or item.get('excluded_from_active_calculation') is not True
                or not re.fullmatch(r'[0-9a-f]{64}', str(source.get('sha256') or ''))
                or len(matches) != 1 or matches[0].get('removed_at')
                or matches[0].get('scan') is not None or matches[0].get('act')):
            continue
        result.append(item)
    return result
