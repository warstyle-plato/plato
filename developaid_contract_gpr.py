"""Source-bound contract GPR calendar, decisions and current graph identity.

PDF parses remain immutable inputs. Manual dates are append-only events in
the native card namespace, serialized by the same cross-worker card locks as
document uploads. Every reader uses this projection before plan/fact linking.
"""
from __future__ import annotations

from developaid_reports_cache_events import after_source_write

import contextlib
import copy
import datetime as dt
import hashlib
import json
import math
import re
import stat

SCHEMA = 'contract-gpr-calendar-v1'
EVENTS = 'gpr-events.json'
READ_OBSERVATION = 'gpr_read_observation'
READ_SCHEMA = 'contract-gpr-read-observation-v1'
READ_VERSION = 1
READ_MAX_BYTES = 4 * 1024 * 1024
READ_MAX_NODES = 100_000
READ_MAX_LINES = 10_000
READ_MAX_TEXT = 2 * 1024 * 1024
_READ_SOURCE_FIELDS = ('reader', 'sha256', 'pages', 'contract', 'agreement', 'act', 'price', 'terms',
    'scan', 'removed_at', 'signature_evidence', 'gpr_pending', 'gpr_discovery', 'price_reader_provenance')


class ReadObservationProblem(ValueError):
    pass


def _read_bytes(value):
    """Bound untrusted cached proposals before copying/encoding or publication."""
    pending, nodes, characters = [(value, 0)], 0, 0
    while pending:
        item, depth = pending.pop()
        nodes += 1
        if nodes > READ_MAX_NODES or depth > 32:
            raise ReadObservationProblem('Новый разбор ГПР превышает предел структуры.')
        if type(item) is dict:
            if len(item) > READ_MAX_NODES or any(type(k) is not str for k in item):
                raise ReadObservationProblem('Структура нового разбора ГПР не подтверждена.')
            characters += sum(len(k) for k in item)
            pending.extend((v, depth+1) for v in item.values())
        elif type(item) is list:
            if len(item) > READ_MAX_NODES:
                raise ReadObservationProblem('Новый разбор ГПР превышает предел структуры.')
            pending.extend((v, depth+1) for v in item)
        elif type(item) is str:
            characters += len(item)
        elif item is not None and type(item) not in (int, float, bool):
            raise ReadObservationProblem('Значения нового разбора ГПР не подтверждены.')
        elif type(item) is int and item.bit_length() > 4096 or type(item) is float and not math.isfinite(item):
            raise ReadObservationProblem('Число в новом разборе ГПР не подтверждено.')
        if characters > READ_MAX_TEXT:
            raise ReadObservationProblem('Текст нового разбора ГПР превышает предел.')
    try:
        raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError) as exc:
        raise ReadObservationProblem('Значения нового разбора ГПР не сериализуются без потери символов.') from exc
    if len(raw) > READ_MAX_BYTES:
        raise ReadObservationProblem('Метаданные нового разбора ГПР превышают 4 МиБ.')
    return raw


def _read_hash(value):
    return hashlib.sha256(_read_bytes(value)).hexdigest()


def retained_source(record):
    """Presence is part of the operand: missing is not null, false or zero."""
    return {k: {'present': k in record, 'value': record.get(k)} for k in _READ_SOURCE_FIELDS}


def retained_schedule(record):
    return {'present': 'schedule' in record, 'value': record.get('schedule')}


def read_source_preimage(record):
    """Withdrawal changes eligibility, never the PDF's parser-read content."""
    return {k: v for k, v in retained_source(record).items() if k != 'removed_at'}


def _read_schedule_versions(record):
    from developaid_contract_documents import READER_VERSION, GPR_READER_VERSION, RELATIVE_GPR_READER_VERSION
    if type(record.get('reader')) is not int or record['reader'] != READER_VERSION:
        return  # Global-reader migration remains a separate policy.
    schedule = record.get('schedule')
    if schedule is not None and type(schedule) is not dict:
        raise ReadObservationProblem('Сохранённый ГПР повреждён; источник не изменён.')
    for key, installed in (('reader_version', GPR_READER_VERSION),
                           ('relative_interval_reader_version', RELATIVE_GPR_READER_VERSION)):
        value = (schedule or {}).get(key)
        if value is not None and (type(value) is not int or value < 0 or value > installed):
            raise ReadObservationProblem('Версия сохранённого компонента ГПР не поддерживается.')


def _preflight_read_payload(candidate, coverage, record):
    """Validate source shape/limits before any candidate copy or digest."""
    from developaid_contract_documents import GPR_READER_VERSION, RELATIVE_GPR_READER_VERSION, MAX_PAGES
    count = record.get('pages')
    if (type(count) is not int or not 0 < count <= MAX_PAGES
            or type(coverage) is not dict
            or set(coverage) != {'source_pdf_sha256', 'page_count', 'pages_inspected', 'coverage', 'method'}
            or coverage['source_pdf_sha256'] != record.get('sha256')
            or type(coverage['page_count']) is not int or coverage['page_count'] != count
            or type(coverage['pages_inspected']) is not list or len(coverage['pages_inspected']) != count
            or any(type(n) is not int or n != i for i, n in enumerate(coverage['pages_inspected'], 1))
            or coverage['coverage'] != 'full_native_document' or coverage['method'] != 'native_text_and_rules'):
        raise ReadObservationProblem('Полнота нового нативного разбора ГПР не подтверждена.')
    if (type(candidate) is not dict or set(candidate) != {'schedule', 'contract', 'agreement', 'signature_evidence'}
            or any(candidate[k] is not None and type(candidate[k]) is not dict
                   for k in ('contract', 'agreement', 'signature_evidence'))):
        raise ReadObservationProblem('Структура предложения ГПР не подтверждена.')
    schedule = candidate['schedule']
    if schedule is not None:
        if (type(schedule) is not dict or type(schedule.get('lines')) is not list
                or len(schedule['lines']) > READ_MAX_LINES):
            raise ReadObservationProblem('Структура или число строк нового ГПР не подтверждены.')
        for line in schedule['lines']:
            if type(line) is not dict:
                raise ReadObservationProblem('Строки найденного ГПР не подтверждены.')
            page = line.get('page')
            if page is not None and (type(page) is not int or not 1 <= page <= count):
                raise ReadObservationProblem('Страница строки нового ГПР не подтверждена.')
            if (any(line.get(k) is not None and type(line[k]) is not str for k in ('code', 'name', 'unit', 'section'))
                    or line.get('quantity') is not None and type(line['quantity']) not in (int, float)
                    or any(line.get(k) is not None and (type(line[k]) is not str or day(line[k]) is None)
                           for k in ('start', 'finish'))):
                raise ReadObservationProblem('Значения строки найденного ГПР не подтверждены.')
            if line.get('quantity') is not None:
                try:
                    finite_quantity = math.isfinite(line['quantity'])
                except OverflowError as exc:
                    raise ReadObservationProblem('Количество в новом ГПР не подтверждено.') from exc
                if not finite_quantity:
                    raise ReadObservationProblem('Количество в новом ГПР не подтверждено.')
        for key, installed in (('reader_version', GPR_READER_VERSION),
                               ('relative_interval_reader_version', RELATIVE_GPR_READER_VERSION)):
            if key in schedule and (type(schedule[key]) is not int or not 0 < schedule[key] <= installed):
                raise ReadObservationProblem('Версия найденного ГПР не поддерживается.')
    _read_bytes(candidate)
    _read_bytes(coverage)


def _read_observation(record, *, active=True):
    from developaid_contract_documents import READER_VERSION, GPR_READER_VERSION, RELATIVE_GPR_READER_VERSION, MAX_PAGES
    value = record.get(READ_OBSERVATION)
    if READ_OBSERVATION not in record:
        return None
    keys = {'schema', 'reader_version', 'source_pdf_sha256', 'read_source_preimage_sha256', 'active_schedule_sha256',
        'parser_reader', 'gpr_reader', 'relative_gpr_reader', 'coverage', 'candidate_state', 'candidate',
        'candidate_sha256', 'state', 'financial_adoption', 'excluded_from_active_calculation'}
    if type(value) is not dict or set(value) != keys:
        raise ReadObservationProblem('Сохранённое наблюдение ГПР повреждено; источник не изменён.')
    if type(record.get('reader')) is not int or record['reader'] != READER_VERSION:
        raise ReadObservationProblem('Наблюдение не подтверждает общую миграцию версии документа.')
    _read_schedule_versions(record)
    if record.get('scan') is not None or record.get('act') is not None:
        raise ReadObservationProblem('Наблюдение ГПР не относится к нативному документу без акта.')
    versions = (('reader_version', READ_VERSION), ('parser_reader', READER_VERSION),
                ('gpr_reader', GPR_READER_VERSION), ('relative_gpr_reader', RELATIVE_GPR_READER_VERSION))
    for key, installed in versions:
        if type(value[key]) is not int or value[key] <= 0 or value[key] > installed:
            raise ReadObservationProblem('Версия наблюдения ГПР не поддерживается; источник не изменён.')
    hashes = ('source_pdf_sha256', 'read_source_preimage_sha256', 'active_schedule_sha256', 'candidate_sha256')
    if any(type(value[k]) is not str or re.fullmatch('[a-f0-9]{64}', value[k]) is None for k in hashes):
        raise ReadObservationProblem('Исходник наблюдения ГПР не подтверждён.')
    candidate, coverage = value['candidate'], value['coverage']
    _preflight_read_payload(candidate, coverage, record)
    _read_bytes(value)
    if (value['schema'] != READ_SCHEMA or value['state'] != 'pending_source_review'
            or value['financial_adoption'] is not False or value['excluded_from_active_calculation'] is not True
            or value['candidate_sha256'] != _read_hash(candidate)
            or value['candidate_state'] != ('recognized' if (candidate['schedule'] or {}).get('lines') else 'not_recognized')
            or value['source_pdf_sha256'] != record.get('sha256')
            or value['read_source_preimage_sha256'] != _read_hash(read_source_preimage(record))
            or active and value['active_schedule_sha256'] != _read_hash(retained_schedule(record))):
        raise ReadObservationProblem('Наблюдение ГПР относится к другому действующему источнику.')
    return value


def read_observation_current(record):
    _read_schedule_versions(record)
    value = _read_observation(record)
    if value is None:
        return False
    from developaid_contract_documents import READER_VERSION, GPR_READER_VERSION, RELATIVE_GPR_READER_VERSION
    return all(value[k] == version for k, version in (('reader_version', READ_VERSION),
        ('parser_reader', READER_VERSION), ('gpr_reader', GPR_READER_VERSION),
        ('relative_gpr_reader', RELATIVE_GPR_READER_VERSION)))


def observe_read(old, parsed):
    import developaid_contract_documents as documents
    if (type(old.get('reader')) is not int or old['reader'] != documents.READER_VERSION
            or type(parsed.get('reader')) is not int or parsed['reader'] != documents.READER_VERSION
            or old.get('sha256') != parsed.get('sha256') or old.get('pages') != parsed.get('pages')
            or type(old.get('pages')) is not int or type(parsed.get('pages')) is not int
            or old.get('scan') is not None or parsed.get('scan') is not None
            or old.get('act') is not None or parsed.get('act') is not None):
        raise ReadObservationProblem('Нативный компонент ГПР не подтверждён; прежний график сохранён.')
    layout = parsed.get('estimate_layout')
    if type(layout) is not dict:
        raise ReadObservationProblem('Полнота нативного разбора ГПР не подтверждена.')
    coverage = {k: layout.get(k) for k in
                ('source_pdf_sha256', 'page_count', 'pages_inspected', 'coverage', 'method')}
    candidate = {k: parsed.get(k) for k in ('schedule', 'contract', 'agreement', 'signature_evidence')}
    _preflight_read_payload(candidate, coverage, old)
    coverage, candidate = copy.deepcopy(coverage), copy.deepcopy(candidate)
    value = {'schema': READ_SCHEMA, 'reader_version': READ_VERSION, 'source_pdf_sha256': old['sha256'],
        'read_source_preimage_sha256': _read_hash(read_source_preimage(old)),
        'active_schedule_sha256': _read_hash(retained_schedule(old)),
        'parser_reader': documents.READER_VERSION, 'gpr_reader': documents.GPR_READER_VERSION,
        'relative_gpr_reader': documents.RELATIVE_GPR_READER_VERSION, 'coverage': coverage,
        'candidate_state': 'recognized' if (candidate['schedule'] or {}).get('lines') else 'not_recognized',
        'candidate': candidate, 'candidate_sha256': _read_hash(candidate), 'state': 'pending_source_review',
        'financial_adoption': False, 'excluded_from_active_calculation': True}
    _read_observation({**old, READ_OBSERVATION: value})
    prior = _read_observation(old)
    if prior is not None:
        if _read_bytes(prior) != _read_bytes(value):
            raise ReadObservationProblem('Найденный ГПР отличается от сохранённого предложения; оно не заменено.')
        return copy.deepcopy(prior)
    return value


def read_observation_previews(records, *, active=True):
    result = []
    for record in records:
        if record.get('removed_at'):
            continue
        value = _read_observation(record, active=active)
        if value is not None:
            result.append({'source': {'sha256': record['sha256'], 'filename': record.get('filename') or '',
                'pages': value['coverage']['pages_inspected']}, **copy.deepcopy(value)})
    _read_bytes(result)
    return result


def visible_read_observations(result):
    # Listing alone verifies raw active hashes before calendar/anchor display overlays.
    # Export receives those overlays and rebinds the exact stored sibling/source.
    values = read_observation_previews(result.get('documents') or [], active=False)
    shown = (result.get('gpr') or {}).get('read_observations', [])
    if type(shown) is not list or _read_bytes(values) != _read_bytes(shown):
        raise ReadObservationProblem('Показанное предложение ГПР изменилось; откройте карточку заново.')
    return values


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


def day(value):
    if not value:
        return None
    try:
        result = dt.date.fromisoformat(value)
        return result if result.isoformat() == value else None
    except (TypeError, ValueError):
        return None


def events(folder):
    from developaid_contract_files import ContractFilesProblem
    import developaid_contract_identity_store as namespace
    path = folder / EVENTS
    raw = namespace.read_bytes(path, 4*1024*1024)
    if raw is None:
        return []
    try:
        stored = json.loads(raw)
        if not isinstance(stored, list) or len(stored) > 10000:
            raise ValueError
        previous = ''
        for index, event in enumerate(stored, 1):
            body = {key: value for key, value in event.items() if key != 'event_id'}
            if event.get('sequence') != index or event.get('previous') != previous or digest(body) != event.get('event_id'):
                raise ValueError
            previous = event['event_id']
        return stored
    except (ValueError, TypeError, OSError):
        raise ContractFilesProblem('История дат и редакций ГПР повреждена. Проверьте хранилище проекта.') from None


def source_key(record):
    identity = record.get('agreement') or record.get('contract') or {}
    return {'sha256': record['sha256'], 'contract': record.get('contract'),
            'edition': {'kind': 'agreement' if record.get('agreement') else 'contract', **identity}}


def guard(folders, *, _presentation=None):
    """Current native metadata and source inventory, including anchor history.

    Relative paths and metadata bytes bind the card; absolute private paths
    never leave this process. The actual selected PDF is hash-verified at
    download, rather than trusting a timestamp as document identity.
    Only the presentation call may reuse this operation's pinned resolver
    bytes. Edit/download checks and the final seal always read afresh.
    """
    from developaid_contract_files import ContractFilesProblem, MAX_BYTES
    import developaid_contract_identity_store as namespace
    inventory, entries = [], 0
    for folder in folders:
        if folder.is_symlink() or folder.parent.is_symlink():
            raise ContractFilesProblem('Происхождение источников ГПР не подтверждено.')
        for path in sorted(folder.glob('*.json')):
            if re.fullmatch(r'[0-9a-f]{64}\.json', path.name) or path.name in {EVENTS, 'links.json'}:
                raw = None
                if _presentation is not None and re.fullmatch(r'[0-9a-f]{64}\.json', path.name):
                    import developaid_contract_ownership as ownership
                    raw = ownership.presentation_metadata(*_presentation, path, 4*1024*1024)
                if raw is None:
                    raw = namespace.read_bytes(path, 4*1024*1024)
                if raw is None:
                    raise ContractFilesProblem('Состав источников ГПР изменился во время чтения.')
                inventory.append([folder.name, path.name, hashlib.sha256(raw).hexdigest()])
                entries += 1
        for path in sorted(path for path in folder.glob('*')
                           if path.suffix in {'.pdf', '.xls', '.xlsx'}):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES:
                raise ContractFilesProblem('Источник ГПР не подходит для ограниченной проверки.')
            inventory.append([folder.name, path.name, info.st_size, info.st_mtime_ns])
            entries += 1
        if entries > 256:
            raise ContractFilesProblem('Число источников ГПР превышает предел одной карточки.')
    return digest(inventory)


SOURCE_CHOICE_SCHEMA = 'contract-gpr-source-choice-v1'
MAX_CHOICE_SOURCES = 64
MAX_CHOICE_HISTORY = 2048


def _activation_ok(event):
    return (event.get('action') == 'activate' and event.get('schema') == SCHEMA
        and event.get('counterparty_signed') is True and event.get('origin') == 'manual_document_reference'
        and isinstance(event.get('actor'), str) and bool(event['actor'])
        and isinstance(event.get('note'), str) and 5 <= len(event['note']) <= 1000)


def accepted(record, history):
    if (record.get('schedule') or {}).get('calendar_basis') == 'month_review':
        return False
    if not record.get('gpr_pending'):
        return True  # Existing recognised legacy graphs retain unknown signing status.
    return any(_activation_ok(event) and event.get('source') == source_key(record) for event in history)


def _usable(record):
    # Preserve the existing saved legacy projection, including a graph whose
    # header identity was not parsed. New activations have a stricter boundary.
    from developaid_contract_files import awaits_confirmation
    return bool(isinstance(record.get('sha256'), str) and re.fullmatch(r'[0-9a-f]{64}', record['sha256'])
        and not record.get('removed_at') and not record.get('act')
        and (record.get('schedule') or {}).get('lines') and not awaits_confirmation(record))


def _admissible(record, *, preview=False):
    if not _usable(record) or (not preview and record['schedule'].get('calendar_basis') == 'month_review'):
        return False
    contract, agreement, scan = record.get('contract'), record.get('agreement'), record.get('scan')
    confirmed = scan is None
    if isinstance(scan, dict):
        import developaid_contract_identity_store as namespace
        try:
            namespace._timestamp(scan.get('confirmed_at'))
            confirmed = True
        except (ValueError, TypeError):
            confirmed = False
    return bool(isinstance(contract, dict) and isinstance(contract.get('number'), str) and contract['number']
        and day(contract.get('date'))
        and (agreement is None or isinstance(agreement, dict) and isinstance(agreement.get('number'), str)
             and agreement['number'] and day(agreement.get('date')))
        and confirmed)


def _legal_group(source):
    # Ordering alone is not legal identity: e.g. two nonnumeric DS numbers
    # on the same date must never be conflated by _edition's numeric fallback.
    return digest({'contract': source.get('contract'), 'edition': source.get('edition')})


JOINT_ASSUMPTION = ('ГПР отсчитывается от более поздней из двух дат — оплаты аванса и подписания '
                    'акта передачи площадки. Для расчёта нужны обе даты. Сроки по полосам ориентировочные.')


def _source_schedule(record):
    value = copy.deepcopy(record.get('schedule') or {})
    for key in ('source_identity', 'anchor', 'calendar_state', 'unfit', 'reader_version', 'relative_interval_reader_version'):
        value.pop(key, None)
    if value.get('calendar_basis') == 'relative':
        # Invert only the derived calendar annotation, preserving every source warning in order.
        if 'joint_start' in value and _joint_start(record):
            from developaid_contract_documents import RELATIVE_ASSUMPTION
            value.pop('joint_start')
            if value.get('assumption') == JOINT_ASSUMPTION:
                value['assumption'] = RELATIVE_ASSUMPTION
                if value.get('warnings'):
                    value['warnings'] = [RELATIVE_ASSUMPTION if w == JOINT_ASSUMPTION else w
                                         for w in value['warnings']]
        for line in value.get('lines') or []:
            for key in ('segments', 'start', 'finish', 'bar', 'date_precision', 'dates_from'):
                line.pop(key, None)
        for column in value.get('columns') or []:
            column.pop('start', None); column.pop('finish', None)
        for resource in value.get('resources') or []:
            for cell in resource.get('values') or []:
                cell.pop('start', None); cell.pop('finish', None)
    return value


def _candidate(record):
    return {'source': source_key(record), 'schedule_sha256': digest(_source_schedule(record)),
            'scan_sha256': digest(record.get('scan')), 'signature_evidence_sha256': digest(record.get('signature_evidence')),
            'pending': bool(record.get('gpr_pending'))}


def _latest_candidates(records, cut):
    from developaid_contract_files import _edition, _date
    eligible = [record for record in records if _admissible(record, preview=True) and _date(record) <= cut]
    if not eligible:
        return []
    latest = max(map(_edition, eligible))
    if any(r.get('withdrawal_observed', '~') <= cut and _edition(r) == latest for r in eligible):
        return []
    latest_records = [record for record in eligible if _edition(record) == latest]
    # A month-only source can be previewed. Never activate it, fall back to
    # an older edition or omit it from a conflicting same-edition choice.
    if not all(_admissible(record) for record in latest_records):
        return []
    return sorted(latest_records, key=lambda record: record['sha256'])


def _history_witness(history):
    from developaid_contract_files import ContractFilesProblem
    identifiers = [event['event_id'] for event in history]
    if len(identifiers) > MAX_CHOICE_HISTORY or len(set(identifiers)) != len(identifiers):
        raise ContractFilesProblem('История выбора ГПР неоднозначна или превышает предел проверки.')
    return sorted(identifiers), digest(sorted(history, key=lambda event: event['event_id']))


def _valid_choice(event, records, history):
    """Persistent choice of exact source components, never graph equivalence."""
    from developaid_contract_files import _edition
    try:
        proof = event.get('source_choice')
        if not _activation_ok(event) or not isinstance(proof, dict) or set(proof) != {
                'schema', 'candidates', 'candidates_sha256', 'guard_before',
                'history_event_ids_before', 'history_sha256_before'} or proof['schema'] != SOURCE_CHOICE_SCHEMA:
            return None
        candidates = proof['candidates']
        if not isinstance(candidates, list) or not 1 <= len(candidates) <= MAX_CHOICE_SOURCES:
            return None
        if digest(candidates) != proof['candidates_sha256'] or not re.fullmatch(r'[0-9a-f]{64}', proof['guard_before']):
            return None
        source = event['source']; group = _legal_group(source)
        wanted = [candidate['source']['sha256'] for candidate in candidates]
        if len(set(wanted)) != len(wanted) or wanted != sorted(wanted) or source['sha256'] not in wanted:
            return None
        current = {record['sha256']: record for record in records if _admissible(record)}
        if any(sha not in current or _candidate(current[sha]) != candidate
               or _legal_group(candidate['source']) != group for sha, candidate in zip(wanted, candidates)):
            return None
        if _candidate(current[source['sha256']])['source'] != source:
            return None
        before = proof['history_event_ids_before']
        by_id = {item['event_id']: item for item in history}
        if (not isinstance(before, list) or len(before) > MAX_CHOICE_HISTORY or before != sorted(set(before))
                or len(by_id) != len(history) or event['event_id'] in before or any(key not in by_id for key in before)
                or event.get('previous') and event['previous'] not in before
                or digest([by_id[key] for key in before]) != proof['history_sha256_before']):
            return None
        order = _edition(current[source['sha256']])
        extras = [record for record in records if _admissible(record) and _edition(record) == order
                  and record['sha256'] not in wanted]
        # Passive discovery of a new unaccepted graph never displaces the
        # selected source. The next explicit choice still guards the COMPLETE
        # new candidate set. Recognised/activated extras require a new choice.
        if any(not record.get('gpr_pending') or accepted(record, history) for record in extras):
            return None
        return {'event': event, 'source_sha256': source['sha256'], 'group': group,
                'before': set(before), 'candidate_set_sha256': proof['candidates_sha256']}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def _choices(records, history):
    ever, valid, bound_sources = set(), {}, set()
    for event in history:
        if (event.get('action') == 'activate' and isinstance(event.get('source_choice'), dict)
                and event['source_choice'].get('schema') == SOURCE_CHOICE_SCHEMA):
            ever.add(_legal_group(event.get('source') or {}))
            for candidate in event['source_choice'].get('candidates') or []:
                if isinstance(candidate, dict) and isinstance(candidate.get('source'), dict):
                    sha = candidate['source'].get('sha256')
                    if isinstance(sha, str) and re.fullmatch(r'[0-9a-f]{64}', sha):
                        bound_sources.add(sha)
        choice = _valid_choice(event, records, history)
        if choice:
            valid.setdefault(choice['group'], []).append(choice)
    selected = {}
    for group, choices in valid.items():
        maximal = [choice for choice in choices if not any(choice['event']['event_id'] in other['before']
                   for other in choices if other is not choice)]
        if len(maximal) == 1:
            selected[group] = maximal[0]
    return ever, selected, bound_sources


def _verify_candidate_pdfs(folders, candidates):
    from developaid_contract_files import ContractFilesProblem, MAX_BYTES
    import developaid_contract_identity_store as namespace
    total = 0
    if len(candidates) > MAX_CHOICE_SOURCES:
        raise ContractFilesProblem('Слишком много источников одной редакции ГПР для ограниченной проверки.')
    for record in candidates:
        sha = record['sha256']
        found = [folder/(sha+'.pdf') for folder in folders if (folder/(sha+'.pdf')).exists()]
        if len(found) != 1:
            raise ContractFilesProblem('Точное происхождение PDF источника ГПР неоднозначно или файл отсутствует.')
        raw = namespace.read_bytes(found[0], MAX_BYTES)
        if raw is None or not raw.startswith(b'%PDF') or hashlib.sha256(raw).hexdigest() != sha:
            raise ContractFilesProblem('PDF источника ГПР не соответствует сохранённому SHA256.')
        total += len(raw)
        if total > 64*1024*1024:
            raise ContractFilesProblem('Объём источников одной редакции ГПР превышает предел проверки.')


def _joint_start(record):
    from developaid_contract_relative_start import _condition
    terms = (record.get('terms') or {}).get('candidates') or []
    if len(terms) != 1:
        return False
    term = terms[0]
    kinds = ['paid_advance', 'signed_site_handover']
    return bool(term.get('conditional') and term.get('duration_days')
                and term.get('start_conditions') == kinds
                and _condition(term.get('start_quote') or '')['expression'] ==
                {'op': 'all', 'operands': [{'op': 'event', 'kind': kind} for kind in kinds]})


def calendar_origin(schedule):
    if 'joint_start' in schedule:
        return schedule['joint_start']
    return (schedule.get('anchor') or {}).get('handover_date')


def _separate_day_starts(schedule):
    return (schedule.get('relative_origin_required') is True
            and schedule.get('calendar_basis') == 'relative' and schedule.get('relative_unit') == 'day'
            and {c.get('kind') for c in schedule.get('start_conditions') or []}
                == {'signed_site_handover', 'paid_advance'})


def _with_read_schedule(record):
    projected = {**record, 'schedule': copy.deepcopy(record[READ_OBSERVATION]['candidate']['schedule']),
                 'gpr_pending': True}
    del projected[READ_OBSERVATION]
    return projected


def read_offer(records, folders, cut):
    """One empty slot on a base contract. Do not arbitrate amendments or competing sources."""
    from developaid_contract_files import _date, _now, awaits_confirmation
    if len(folders) != 1 or cut != _now()[:10] or events(folders[0]):
        return None
    reads = [r for r in records if READ_OBSERVATION in r]
    if len(reads) != 1:
        return None
    record, = reads
    if any(r.get('schedule') or r.get('agreement') or r.get('schedule_withdrawal')
           or r.get('removed_at') or r.get('disk_visible_from', '') > cut
           or awaits_confirmation(r) or r.get('contract') != record.get('contract') for r in records):
        return None
    estimates = [e for r in records for e in r.get('estimates') or []]
    if len(estimates) != 1 or estimates[0].get('scope') != 'full' or not estimates[0].get('positions'):
        return None
    if not read_observation_current(record):
        return None
    candidate = record[READ_OBSERVATION]['candidate']
    if (any(candidate[k] != record.get(k) for k in ('contract', 'agreement', 'signature_evidence'))
            or (candidate['signature_evidence'] or {}).get('state') != 'observed'):
        return None
    schedule = candidate['schedule'] or {}
    lines = schedule.get('lines') or []
    if (not lines or any(schedule.get(k) for k in ('calendar_basis', 'warnings', 'repeats', 'corrections', 'unfit'))
            or any(not isinstance(line.get('code'), str) or not line['code'].strip() or not day(line.get('start')) or not day(line.get('finish'))
                   or line['start'] > line['finish'] or line.get('corrected') for line in lines)
            or len({line['code'] for line in lines}) != len(lines)):
        return None
    offer = _with_read_schedule(record)
    if _admissible(offer) and _date(offer) and _date(offer) <= cut:
        return offer


def _verify_read(record, folder):
    import developaid_contract_documents as documents
    import developaid_contract_identity_store as namespace
    from developaid_contract_files import ContractFilesProblem, MAX_BYTES
    raw = namespace.read_bytes(folder / (record['sha256'] + '.pdf'), MAX_BYTES)
    if not raw or hashlib.sha256(raw).hexdigest() != record['sha256']:
        raise ContractFilesProblem('Исходный PDF ГПР изменился.')
    try:
        parsed = documents.read(raw, native_only=True)
        observe_read(record, {**parsed, 'sha256': record['sha256'], 'reader': documents.READER_VERSION})
    except (ValueError, ReadObservationProblem) as exc:
        raise ContractFilesProblem('Повторный разбор ГПР не совпал с предложением. Проверьте источник.') from exc


def visible_history(folders, cut):
    return [event for folder in folders for event in events(folder)
            if 'read_adoption' not in event or event['recorded_at'][:10] <= cut]


def adopted_records(records, history, project, folders):
    from developaid_contract_files import _directory
    for event in history:
        if ('read_adoption' not in event or not event.get('project')
                or (project is not None and event['project'] != project)
                or _directory(event['project'], folders[0].name) != folders[0]
                or event.get('contract_id') != folders[0].name):
            continue
        for record in records:
            if (record.get('schedule') or READ_OBSERVATION not in record
                    or record['sha256'] != event['source']['sha256']
                    or event['read_adoption'] != _read_hash(_read_observation(record))):
                continue
            trial = [_with_read_schedule(r) if r is record else r for r in records]
            if _valid_choice(event, trial, history):
                for r in trial:
                    if r['sha256'] == record['sha256']:
                        r['warnings'] = [w for w in r.get('warnings') or []
                            if w != 'График производства работ упомянут, но его таблица не найдена.']
                return trial
    return records


def project_records(records, history):
    """A copy only: original cells, financial facts and saved parses are untouched."""
    from developaid_contract_files import _edition
    result = copy.deepcopy(records)
    anchors = {event['source']['sha256']: event for event in history if event['action'] == 'anchor'}
    ever, selected, bound_sources = _choices(result, history)
    editions = {}
    for record in result:
        if _usable(record) and accepted(record, history):
            editions.setdefault(_edition(record), []).append(record['sha256'])
    for record in result:
        schedule = record.get('schedule')
        if not schedule:
            continue
        record['_gpr_candidate_witness'] = _candidate(record)
        group = _legal_group(source_key(record))
        choice = selected.get(group)
        record['gpr_status'] = 'accepted' if _usable(record) and accepted(record, history) else 'pending_signed_confirmation'
        if group in ever or record['sha256'] in bound_sources:
            if choice and choice['source_sha256'] == record['sha256']:
                record['gpr_status'] = 'accepted'
                record['gpr_choice_event_id'] = choice['event']['event_id']
            elif record['gpr_status'] == 'accepted' or not choice:
                record['gpr_status'] = 'conflicting_edition'
        elif len(editions.get(_edition(record), [])) > 1 and record['gpr_status'] == 'accepted':
            record['gpr_status'] = 'conflicting_edition'
        schedule['source_identity'] = source_key(record)
        schedule['anchor'] = anchors.get(record['sha256'])
        if schedule.get('calendar_basis') != 'relative':
            continue
        anchor = schedule['anchor']
        begin = day((anchor or {}).get('handover_date'))
        explicit = schedule.get('start_conditions') is not None
        origin_unknown = bool(schedule.get('relative_origin_required'))
        if _separate_day_starts(schedule):
            schedule['can_confirm_handover_origin'] = True
            if begin and anchor.get('handover_is_day_one') is True:
                origin_unknown = False
                schedule['relative_origin_required'] = False
                schedule['handover_is_day_one'] = True
                schedule['relative_origin_note'] = (
                    'День 1 для СМР и шкалы ГПР — дата передачи площадки. '
                    'Закупка отсчитывается отдельно от даты оплаты аванса.')
        starts = {'signed_site_handover':begin,'paid_advance':day((anchor or {}).get('advance_date'))}
        needed = {line.get('relative_anchor_kind') for line in schedule.get('lines') or []
                  if line.get('relative_segments')} if explicit else {'signed_site_handover'}
        joint = not explicit and not origin_unknown and _joint_start(record)
        if joint:
            needed = set(starts)
            begin = max(starts.values()) if all(starts.values()) else None
            schedule['joint_start'] = begin.isoformat() if begin else None
            from developaid_contract_documents import RELATIVE_ASSUMPTION
            if schedule.get('assumption') == RELATIVE_ASSUMPTION:
                schedule['assumption'] = JOINT_ASSUMPTION
                if schedule.get('warnings'):
                    schedule['warnings'] = [JOINT_ASSUMPTION if w == RELATIVE_ASSUMPTION else w
                                            for w in schedule['warnings']]
        known = [starts.get(kind) for kind in needed]
        schedule['calendar_state'] = ('origin_unknown' if origin_unknown else
            'anchored' if known and all(known) else 'partial' if any(known) else 'relative')
        if origin_unknown:
            begin = None
        for column in schedule.get('columns') or []:
            column['start'] = (begin+dt.timedelta(days=column['start_day']-1)).isoformat() if begin else None
            column['finish'] = (begin+dt.timedelta(days=column['finish_day']-1)).isoformat() if begin else None
        for line in schedule.get('lines') or []:
            line_begin = starts.get(line.get('relative_anchor_kind')) if explicit else begin
            if origin_unknown:
                line_begin = None
            projected = []
            for segment in line.get('relative_segments') or []:
                projected.append({**segment,
                    'start': (line_begin+dt.timedelta(days=segment['start_day']-1)).isoformat() if line_begin else None,
                    'finish': (line_begin+dt.timedelta(days=segment['finish_day']-1)).isoformat() if line_begin else None})
            line['segments'] = projected
            line['start'] = min((part['start'] for part in projected), default=None) if line_begin else None
            line['finish'] = max((part['finish'] for part in projected), default=None) if line_begin else None
            line['bar'] = {'start': line['start'], 'finish': line['finish']} if line['start'] else None
            line['date_precision'] = 'relative_bar_estimate'
            basis = 'manual_advance_relative_bar' if explicit and line.get('relative_anchor_kind') == 'paid_advance' else 'manual_handover_relative_bar'
            if joint:
                basis = 'manual_joint_relative_bar'
            if (explicit or joint) and not line_begin:
                basis = 'relative_bar_until_documented_start'
            line['dates_from'] = {'start':basis,'finish':basis}
        for resource in schedule.get('resources') or []:
            columns = {column['period']: column for column in schedule.get('columns') or []}
            for value in resource.get('values') or []:
                column = columns.get(value['period']) or {}
                value.update(start=column.get('start'), finish=column.get('finish'))
    return result


def counted(records):
    """Pending or conflicting new graphs cannot replace the accepted graph."""
    return [{**record, 'schedule': None} if record.get('gpr_status') in
            {'pending_signed_confirmation', 'conflicting_edition'} else record for record in records]


def view(project, contract_id, records, folders, cut):
    from developaid_contract_files import _schedule_identity, _edition, _date, awaits_confirmation
    eligible = counted(records)
    active = _schedule_identity(eligible, cut)
    selected = source_key(active) if active else None
    candidates = _latest_candidates(records, cut)
    legal = len({_legal_group(source_key(record)) for record in candidates}) == 1
    activatable = {record['sha256'] for record in candidates if _admissible(record)} if legal else set()
    schedule = (active or {}).get('schedule')
    pending = [record for record in records if record.get('gpr_status') in
               {'pending_signed_confirmation', 'conflicting_edition'}]
    previews = [record for record in pending if not record.get('removed_at') and not awaits_confirmation(record)
                and _date(record) and _date(record) <= cut]
    preview = max(previews, key=_edition) if previews and active is None else None
    if preview:
        import developaid_contract_gpr_export as exporter
        preview = {'source': source_key(preview), 'schedule': preview['schedule'],
                   'presentation': exporter.presentation(preview['schedule'], {}, cut),
                   'note': 'Предварительный просмотр обнаруженного ГПР. Редакция ещё не принята; '
                           'в расчёт, прогноз и выгрузку действующего графика не включена.'}
    anchor = (schedule or {}).get('anchor') or {}
    conditions = []
    for candidate in ((active or {}).get('terms') or {}).get('candidates') or []:
        if not candidate.get('duration_days'):
            continue
        starts = {'signed_site_handover': day(anchor.get('handover_date')),
                  'paid_advance': day(anchor.get('advance_date'))}
        required = candidate.get('start_conditions') or []
        missing = [name for name in required if not starts.get(name)]
        begin = max((starts[name] for name in required), default=None) if not missing else None
        finish = (begin+dt.timedelta(days=candidate['duration_days'])).isoformat() if begin and candidate.get('days_kind') != 'working' else None
        conditions.append({**candidate, 'missing_triggers': missing, 'reference_finish': finish,
                           'reference_only': True, 'start': begin.isoformat() if begin else None,
                           'note': 'Расчёт по вручную указанным основаниям. Это отдельное условие договора; '
                                   'полосы ГПР не подтверждают оплату аванса или подписание акта. '
                                   'Правила исчисления срока требуют проверки по документу.'})
    return {'schema': SCHEMA, 'project': project, 'contract_id': contract_id, 'cut': cut,
            'guard': guard(folders, _presentation=(project, cut)), 'source': selected, 'schedule': schedule,
            'preview': preview,
            'activation_candidate_set': [record.get('_gpr_candidate_witness') or _candidate(record) for record in candidates],
            'conditions': conditions,
            'signature_evidence': (active or {}).get('signature_evidence') or
                {'state': 'unknown', 'cryptographically_validated': False},
            'pending': [{'source': source_key(record), 'title': record.get('title'), 'filename': record.get('filename'),
                         'signature_evidence': record.get('signature_evidence'), 'state': record['gpr_status'],
                         'can_activate': record['sha256'] in activatable,
                         'choice_required': len(candidates) > 1 or record['gpr_status'] == 'conflicting_edition',
                         'discovery': record.get('gpr_discovery')}
                        for record in pending],
            'history': visible_history(folders, cut)}


def require_current(binding, *, verify_pdf=False):
    from developaid_contract_files import _folders, ContractFilesProblem
    try:
        folders = _folders(binding['project'], binding.get('documents_raw_id') or binding['contract_id'],
                           {'document_source_ids': binding.get('document_source_ids') or []})
        if guard(folders) != binding['guard']:
            raise ContractFilesProblem('ГПР или дата его начала изменились. Откройте карточку заново.')
        source = binding.get('source')
        if verify_pdf and binding.get('withdrawal_sources'):
            import developaid_contract_identity_store as namespace
            from developaid_contract_files import MAX_BYTES
            for sha in binding['withdrawal_sources']:
                if not re.fullmatch('[a-f0-9]{64}', sha):
                    raise ContractFilesProblem('Обновите карточку для проверки источников ДС.')
                paths = [folder / (sha+'.pdf') for folder in folders if (folder / (sha+'.pdf')).is_file()]
                try:
                    raw = namespace.read_bytes(paths[0], MAX_BYTES) if len(paths) == 1 else None
                except namespace.IdentityProblem:
                    raw = None
                if not raw or hashlib.sha256(raw).hexdigest() != sha:
                    raise ContractFilesProblem('Исходник ДС или РДС изменился. Откройте карточку заново.')
        if verify_pdf and source:
            found = [folder / (source['sha256']+'.pdf') for folder in folders
                     if (folder / (source['sha256']+'.pdf')).is_file()]
            import developaid_contract_identity_store as namespace
            from developaid_contract_files import MAX_BYTES
            raw = namespace.read_bytes(found[0], MAX_BYTES) if len(found) == 1 else None
            if raw is None or hashlib.sha256(raw).hexdigest() != source['sha256']:
                raise ContractFilesProblem('Исходный PDF ГПР не соответствует сохранённой версии. Обновите карточку.')
    except (KeyError, OSError):
        raise ContractFilesProblem('Источники ГПР недоступны. Откройте карточку заново.') from None


@after_source_write(project_position=0, project_keyword='project')
def confirm_read(project, row, cut, source_sha256, expected_guard, note, actor, counterparty_signed, acts=None):
    """Accept only the first calendar for an empty slot, never an existing edition."""
    from developaid_contract_files import (_folders, _all_records, _locked, _json, _now, _same_contract,
                                          listing, ContractFilesProblem)
    if (not isinstance(actor, str) or not actor or counterparty_signed is not True
            or not isinstance(note, str) or not 5 <= len(note.strip()) <= 1000):
        raise ContractFilesProblem('Проверьте подпись контрагента и укажите основание выбора ГПР.')
    folders = _folders(project, row['id'], acts)
    if len(folders) != 1:
        raise ContractFilesProblem('Сначала проверьте принадлежность документов договору.')
    folder = folders[0]
    with _locked(folder):
        if guard(folders) != expected_guard:
            raise ContractFilesProblem('Источники ГПР изменились. Обновите карточку.')
        records = _all_records(folders)
        offer = read_offer(records, folders, cut)
        if not offer or offer['sha256'] != source_sha256 or _same_contract(offer['contract'], row):
            raise ContractFilesProblem('Этот ГПР недоступен для подтверждения на выбранную дату.')
        record = next(r for r in records if r['sha256'] == source_sha256)
        _verify_candidate_pdfs(folders, [offer])
        _verify_read(record, folder)
        candidates = [_candidate(offer)]
        ids, witness = _history_witness([])
        event = {'sequence': 1, 'previous': '', 'schema': SCHEMA, 'project': project,
                 'contract_id': row['id'], 'source': source_key(offer), 'action': 'activate',
                 'recorded_at': _now(), 'actor': actor, 'origin': 'manual_document_reference',
                 'note': note.strip(), 'handover_date': '', 'advance_date': '',
                 'counterparty_signed': True, 'counterparty': row.get('contractor') or '',
                 'cryptographically_validated': False, 'signature_evidence': record['signature_evidence'],
                 'read_adoption': _read_hash(record[READ_OBSERVATION]),
                 'source_choice': {'schema': SOURCE_CHOICE_SCHEMA, 'candidates': candidates,
                     'candidates_sha256': digest(candidates), 'guard_before': expected_guard,
                     'history_event_ids_before': ids, 'history_sha256_before': witness}}
        event['event_id'] = digest(event)
        if (event['recorded_at'][:10] != cut or not _valid_choice(event, [offer], [event])
                or events(folder) or guard(folders) != expected_guard):
            raise ContractFilesProblem('Обновите карточку. Дата или источники ГПР изменились.')
        _json(folder / EVENTS, [event])
        return listing(project, row['id'], cut, acts)


@after_source_write(project_position=0, project_keyword='project')
def save(project, row, cut, source_sha256, expected_guard, action, note, actor,
         handover_date='', advance_date='', counterparty_signed=False, acts=None):
    from developaid_contract_files import (_folders, _all_records, _locked, _json, _now, _same_contract,
                                          _edition, _date, awaits_confirmation, listing, ContractFilesProblem)
    if action not in {'anchor', 'activate'} or not isinstance(actor, str) or not actor:
        raise ContractFilesProblem('Не удалось установить автора изменения ГПР.')
    if not isinstance(note, str) or not 5 <= len(note.strip()) <= 1000:
        raise ContractFilesProblem('Укажите основание изменения ГПР: документ или проверенный источник.')
    for value in (handover_date, advance_date):
        if value and not day(value):
            raise ContractFilesProblem('Укажите корректную дату в формате ГГГГ-ММ-ДД.')
    folders = _folders(project, row['id'], acts)
    with contextlib.ExitStack() as locks:
        for folder in sorted(folders):
            locks.enter_context(_locked(folder))
        records = _all_records(folders)
        if guard(folders) != expected_guard:
            raise ContractFilesProblem('Источники или дата начала ГПР изменились. Обновите карточку перед сохранением.')
        record = next((record for record in records if record['sha256'] == source_sha256), None)
        if (record is None or record.get('removed_at') or awaits_confirmation(record)
                or not (record.get('schedule') or {}).get('lines') or not _date(record) or _date(record) > cut):
            raise ContractFilesProblem('Эта редакция ГПР недоступна на выбранную дату.')
        if _same_contract(record.get('contract'), row) or not record.get('contract'):
            raise ContractFilesProblem('Принадлежность ГПР этому договору не подтверждена по исходному документу.')
        history = [event for folder in folders for event in events(folder)]
        projected = project_records(records, history)
        if action == 'anchor':
            current = view(project, row['id'], projected, folders, cut)
            if current.get('source') != source_key(record):
                raise ContractFilesProblem('Выбрана прежняя редакция ГПР. Обновите карточку перед изменением даты.')
            if record['schedule'].get('calendar_basis') != 'relative':
                raise ContractFilesProblem('Этот ГПР содержит календарные даты; дата передачи площадки его не сдвигает.')
        else:
            candidates = _latest_candidates(records, cut)
            if record not in candidates:
                raise ContractFilesProblem('Выберите источник последней допустимой редакции ГПР на дату среза.')
            if len({_legal_group(source_key(candidate)) for candidate in candidates}) != 1:
                raise ContractFilesProblem('Последние источники имеют разные реквизиты договора или редакции. Сначала проверьте их принадлежность.')
            if counterparty_signed is not True:
                raise ContractFilesProblem('Подтвердите подпись контрагента по документу и укажите её основание.')
            _verify_candidate_pdfs(folders, candidates)
        stored = events(folders[0])
        event = {'sequence': len(stored)+1, 'previous': stored[-1]['event_id'] if stored else '',
                 'schema': SCHEMA, 'project': project, 'contract_id': row['id'], 'source': source_key(record),
                 'action': action, 'recorded_at': _now(), 'actor': actor,
                 'origin': 'manual_document_reference', 'note': note.strip(),
                 'handover_date': handover_date if action == 'anchor' else '',
                 'advance_date': advance_date if action == 'anchor' else '',
                 'counterparty_signed': counterparty_signed if action == 'activate' else None,
                 'counterparty': row.get('contractor') or '', 'cryptographically_validated': False,
                 'signature_evidence': record.get('signature_evidence') if action == 'activate' else None}
        if action == 'activate':
            before_ids, before_hash = _history_witness(history)
            candidate_set = [_candidate(candidate) for candidate in candidates]
            event['source_choice'] = {'schema': SOURCE_CHOICE_SCHEMA, 'candidates': candidate_set,
                'candidates_sha256': digest(candidate_set), 'guard_before': expected_guard,
                'history_event_ids_before': before_ids, 'history_sha256_before': before_hash}
        if guard(folders) != expected_guard:
            raise ContractFilesProblem('Источники или история ГПР изменились во время проверки. Обновите карточку.')
        event['event_id'] = digest(event)
        _json(folders[0]/EVENTS, [*stored, event])
        return listing(project, row['id'], cut, acts)


def validate_anchor_dates(handover_date, advance_date):
    """Leave calendar headroom for relative intervals and forecast dates."""
    from developaid_contract_files import ContractFilesProblem
    for value in (handover_date, advance_date):
        if value:
            parsed = day(value)
            if not parsed or not 1900 <= parsed.year <= 2200:
                raise ContractFilesProblem('Укажите дату передачи или аванса с 1900 по 2200 год в формате ГГГГ-ММ-ДД.')


@after_source_write(project_position=0, project_keyword='project')
def confirm_day_one(project, row, cut, source_sha256, expected_guard, note, actor,
                    handover_date, advance_date='', acts=None):
    """Append a confirmed day origin only for the current dual-trigger daily schedule."""
    from developaid_contract_files import (_folders, _all_records, _locked, _json, _now, _same_contract,
                                          _date, awaits_confirmation, listing, ContractFilesProblem)
    if not isinstance(actor, str) or not actor:
        raise ContractFilesProblem('Не удалось установить автора изменения ГПР.')
    if not isinstance(note, str) or not 5 <= len(note.strip()) <= 1000:
        raise ContractFilesProblem('Укажите основание изменения ГПР: документ или проверенный источник.')
    validate_anchor_dates(handover_date, advance_date)
    folders = _folders(project, row['id'], acts)
    with contextlib.ExitStack() as locks:
        for folder in sorted(folders):
            locks.enter_context(_locked(folder))
        records = _all_records(folders)
        if guard(folders) != expected_guard:
            raise ContractFilesProblem('Источники или дата начала ГПР изменились. Обновите карточку перед сохранением.')
        record = next((record for record in records if record['sha256'] == source_sha256), None)
        if (record is None or record.get('removed_at') or awaits_confirmation(record)
                or not (record.get('schedule') or {}).get('lines') or not _date(record) or _date(record) > cut):
            raise ContractFilesProblem('Эта редакция ГПР недоступна на выбранную дату.')
        if _same_contract(record.get('contract'), row) or not record.get('contract'):
            raise ContractFilesProblem('Принадлежность ГПР этому договору не подтверждена по исходному документу.')
        history = [event for folder in folders for event in events(folder)]
        if not handover_date or not _separate_day_starts(record['schedule']):
            raise ContractFilesProblem('Для отсчёта СМР нужен дневной ГПР с разными основаниями и дата передачи площадки.')
        projected = project_records(records, history)
        current = view(project, row['id'], projected, folders, cut)
        if current.get('source') != source_key(record):
            raise ContractFilesProblem('Выбрана прежняя редакция ГПР. Обновите карточку перед изменением даты.')
        stored = events(folders[0])
        event = {'sequence': len(stored)+1, 'previous': stored[-1]['event_id'] if stored else '',
                 'schema': SCHEMA, 'project': project, 'contract_id': row['id'], 'source': source_key(record),
                 'action': 'anchor', 'recorded_at': _now(), 'actor': actor,
                 'origin': 'manual_document_reference', 'note': note.strip(),
                 'handover_date': handover_date, 'advance_date': advance_date, 'handover_is_day_one': True,
                 'counterparty_signed': None, 'counterparty': row.get('contractor') or '',
                 'cryptographically_validated': False, 'signature_evidence': None}
        if guard(folders) != expected_guard:
            raise ContractFilesProblem('Источники или история ГПР изменились во время проверки. Обновите карточку.')
        event['event_id'] = digest(event)
        _json(folders[0]/EVENTS, [*stored, event])
        return listing(project, row['id'], cut, acts)


def staffing(schedule, actual=(), date=''):
    """Preserve source categories and missingness; never allocate a company crew.

    Only exact contract/scope/category matching decided upstream may supply
    actual rows. No people are summed across work bars or repeated ITR rows.
    """
    resources = (schedule or {}).get('resources') or []
    result = {'date': date, 'state': 'needs_scope_mapping', 'rows': [],
              'note': 'План и ежедневный отчёт сравниваются только за одну дату, категорию и объём работ. '
                      'Общая бригада и общие ИТР не распределяются между работами без подтверждённого основания.'}
    for resource in resources:
        for value in resource.get('values') or []:
            if value.get('start') and value['start'] <= date <= value['finish']:
                result['rows'].append({'category': resource['category'], 'source_label': resource['name'],
                                       'plan': value['value'], 'fact': None, 'fact_present': False,
                                       'source': resource.get('source'), 'scope': resource.get('scope')})
    return result


def workforce_sources(project, row, register, date, schedule):
    """Dated raw report evidence beside, rather than allocated to, plan rows.

    Legacy parsed zeroes are re-read from the raw message with presence flags.
    Repeated company names/scopes and combined plan categories stay unresolved.
    """
    import developaid_monitor_daily as daily
    import developaid_monitor_crew as crew
    result = staffing(schedule, date=date)
    reports = [report for report in daily._load_reports(project) if report.get('date') == date]
    result.update(report_present=bool(reports), actual_candidates=[], matched=False)
    target = crew.name_key(row.get('contractor'))
    if not target:
        return result
    peers = [other for other in register.get('rows') or [] if crew.name_key(other.get('contractor')) == target]
    for report in reports:
        raw = str(report.get('text') or '')
        # Re-read source labels: old saved parsers used 0 for an absent label.
        for original in raw.splitlines():
            itr, workers = daily._ITR.search(original), daily._WORKERS.search(original)
            if not itr and not workers:
                continue
            end = min(match.start() for match in (itr, workers) if match)
            name = daily._LEAD_NUM.sub('', original[:end]).strip(' \t:—–-.,;')
            if crew.name_key(name) != target:
                continue
            result['actual_candidates'].append({'date': date, 'party': name, 'raw': original,
                'workers': int(workers[1]) if workers else None, 'workers_present': bool(workers),
                'itr': int(itr[1]) if itr else None, 'itr_present': bool(itr),
                'source': {'kind': 'daily_report', 'date': date, 'text_sha256': hashlib.sha256(raw.encode()).hexdigest()},
                'status': 'needs_contract_scope' if len(peers) != 1 else 'needs_resource_scope',
                'reason': 'Численность сообщения не распределена между договорами и строками ГПР. '
                          'Нужно совпадение состава работ и отдельной категории персонала.'})
    return result


def physical_overlays(listed, rds):
    """Use the reviewed RDS attribution gate, never a money readiness ratio."""
    current = next((edition for edition in listed.get('plan', {}).get('editions') or [] if edition.get('in_force')), {})
    from collections import Counter
    binding_counts = Counter((item['estimate'], item['index']) for item in current.get('position_links') or [])
    links = {(item['estimate'], item['index']): item for item in current.get('position_links') or []}
    collected = {}
    for row in rds.get('rows') or []:
        if binding_counts[(row.get('estimate'), row.get('index'))] != 1:
            continue
        binding = links.get((row.get('estimate'), row.get('index'))) or {}
        targets = binding.get('lines') or []
        if len(targets) != 1 or targets[0].get('share') != 1:
            continue
        code = targets[0]['code']
        collected.setdefault(code, []).append(row)
    source_shas={(row.get('estimate'),row.get('index')):row.get('source_sha256') for row in rds.get('rows') or []}
    observations={(item.get('estimate'),item.get('index')):item for item in (listed.get('fact') or {}).get('rds_positions') or []
                  if item.get('estimate_sha256')==source_shas.get((item.get('estimate'),item.get('index')))}
    result = {}
    for code, rows in collected.items():
        row = rows[0]
        # day_deviation is set only by the shared full-share, unit/quantity,
        # unique source/control/position evidence predicate in contract_rds.
        if len(rows) != 1 or row.get('day_deviation') is None or row.get('fact_quantity_ratio') is None:
            continue
        ready = row['fact_quantity_ratio']
        planned = row.get('plan_quantity_ratio')
        if not isinstance(ready, (int, float)) or not math.isfinite(ready):
            continue
        result[code] = {'fact_fraction': min(max(ready, 0), 1),
                        'planned_fraction': min(max(planned, 0), 1) if isinstance(planned, (int, float)) else None,
                        'fact_quantity': row['fact_quantity'], 'contract_quantity': row['contract_quantity'],
                        'unit': row['unit'], 'lag_days': max(row['day_deviation'], 0),
                        'reporting_events':copy.deepcopy((observations.get((row.get('estimate'),row.get('index'))) or {}).get('reporting_events') or []),
                        'reporting_plan_start':current.get('start'),
                        'source_dates':sorted({value for entry in (observations.get((row.get('estimate'),row.get('index'))) or {}).get('sources') or []
                            for value in [((entry.get('source') or {}).get('source_date') if rds.get('source')=='ks6a' else entry.get('end'))]
                            if value and value<=rds['cut']}),
                        'source': rds.get('source'), 'basis': 'cumulative_quantity_at_cut',
                        'note': 'Накопленный физический объём на дату среза. '
                                'Он не подтверждает даты или непрерывность производства работ.'}
    return result


def position_projections(listed, rds, schedule):
    """Expose RDS operations without summing them into a construction percent.

    The RDS reader already decides whether a physical observation is attributable.
    Its day predicate is retained; the exact accepted link supplies the source
    GPR segments, including gaps. Dates or similar position numbers are not links.
    """
    if not rds.get('available'):
        return []
    from collections import Counter
    current = next((e for e in listed.get('plan', {}).get('editions') or [] if e.get('in_force')), {})
    binding_counts = Counter((b['estimate'], b['index']) for b in current.get('position_links') or [])
    bindings = {(b['estimate'], b['index']): b for b in current.get('position_links') or []}
    source_lines = schedule.get('lines') or []
    counts = Counter(line['code'] for line in source_lines)
    source = {line['code']: line for line in source_lines}
    identities = Counter((r.get('estimate'), r.get('index')) for r in rds.get('rows') or [])
    headings = {}
    for heading in rds.get('headings') or []:
        if not heading.get('number') or re.fullmatch(r'\d+',str(heading.get('number'))):
            headings.setdefault(heading['before_position'],[]).append(heading['name'])
    result, section, previous_estimate = [], '', None
    source_shas={(row.get('estimate'),row.get('index')):row.get('source_sha256') for row in rds.get('rows') or []}
    observations = {(item.get('estimate'), item.get('index')): item
                    for item in (listed.get('fact') or {}).get('rds_positions') or []
                    if item.get('estimate_sha256') == source_shas.get((item.get('estimate'),item.get('index')))}
    for index, row in enumerate(rds.get('rows') or []):
        if row.get('estimate') != previous_estimate:
            section = ''
        previous_estimate = row.get('estimate')
        for heading in headings.get(index,[]):
            section = heading
        identity = (row.get('estimate'), row.get('index'))
        binding = (bindings.get(identity) or {}) if binding_counts[identity] == 1 else {}
        targets = binding.get('lines') or [] if binding.get('status') in ('confirmed', 'proposed') else []
        target = targets[0] if len(targets) == 1 and targets[0].get('share') == 1 else {}
        parent = source.get(target.get('code')) if counts[target.get('code')] == 1 else None
        line = copy.deepcopy(parent) if parent else {}
        key = 'rds:'+str(identity[0])+':'+str(identity[1])
        line.update(code=key, name=row.get('name') or '', number=row.get('number') or '',
                    section=section, gpr_code=(parent or {}).get('code'), position_key=list(identity))
        quantity, total, ready = row.get('fact_quantity'), row.get('contract_quantity'), row.get('fact_quantity_ratio')
        numeric = lambda value: type(value) in (int, float) and math.isfinite(value)
        known = (numeric(quantity) and quantity >= 0 and numeric(total) and total > 0 and
                 numeric(ready) and ready >= 0 and math.isclose(ready, quantity/total, abs_tol=1e-9))
        line['quantity'] = {'fact_quantity': quantity, 'contract_quantity': total,
                            'unit': row.get('unit') or '', 'fraction': ready} if known else None
        line['physical'] = None
        observation = observations.get(identity) or {}
        line['reporting_events'] = copy.deepcopy(observation.get('reporting_events') or [])
        line['reporting_plan_start'] = current.get('start')
        dates = [(item.get('source') or {}).get('source_date') if rds.get('source') == 'ks6a' else item.get('end')
                 for item in observation.get('sources') or []]
        line['source_dates'] = sorted({value for value in dates if value and value <= rds['cut']})
        line['physical_audit'] = copy.deepcopy(row.get('physical_audit'))
        if (known and parent and row.get('unit') and numeric(row.get('day_deviation')) and identities[identity] == 1 and
                day(row.get('start')) and day(row.get('finish')) and
                (row['start'], row['finish']) == (parent.get('start'), parent.get('finish'))):
            planned = row.get('plan_quantity_ratio')
            line['physical'] = {**line['quantity'], 'fact_fraction': min(ready, 1),
                'planned_fraction': min(max(planned, 0), 1) if numeric(planned) else None,
                'lag_days': max(row['day_deviation'], 0), 'source': rds.get('source'),
                'basis': 'cumulative_quantity_at_cut', 'note': 'Накопленный объём отдельной операции по РДС. '
                    'Он не задаёт календарных интервалов. Операции не складываются в общий физический процент конструкции.'}
        line['note'] = ((row.get('comments') or {}).get('fact_quantity') or
                        'Известный объём отдельной операции; это не общий процент строки ГПР.')
        result.append(line)
    return result
