"""Explicit, source-bound choice of one contract's native KS-6 book.

This journal does not confirm identities, prices, signatures or schedules.
Only the execution inputs are selected; every original import stays intact.
"""
from __future__ import annotations

from developaid_reports_cache_events import after_source_write

import contextlib
import contextvars
import copy
import datetime as dt
import hashlib
import re

import developaid_contract_identity_store as store

LOG = 'contract_execution_book_choices.jsonl'
SCHEMA = 'contract-execution-book-v1'
READ_SCHEMA = 'contract-execution-book-read-v2'
MAX_BOOKS = 128
MAX_BYTES = 1024 * 1024
MAX_EVENTS = 256
_READ = contextvars.ContextVar('execution_book_read', default=None)
BookProblem = store.IdentityProblem
STALE = 'Выбранная накопительная или состав источников изменились. Выполнение не пересчитано автоматически; проверьте выбор накопительной.'


def read_seal(context):
    if (not isinstance(context, dict) or set(context) != {'namespace', 'generation', 'execution_book_read'}
            or not isinstance(context['execution_book_read'], dict)
            or set(context['execution_book_read']) != {'journal_pin', 'roster', 'ownership_inputs'}):
        raise BookProblem('Расчёт не содержит допуска по источникам выполнения.', 409)
    return {'schema': READ_SCHEMA, 'context': copy.deepcopy(context)}


def require_read_seal(seal):
    import developaid_management_report_jobs as jobs
    import developaid_monitor_ledgers as ledgers
    if (not isinstance(seal, dict) or set(seal) != {'schema', 'context'} or seal['schema'] != READ_SCHEMA):
        raise jobs.JobProblem(409, jobs.CALCULATION_CHANGED_DETAIL, code='calculation_changed')
    try:
        read_seal(seal['context'])
        ledgers.validate_snapshot_job_context(seal['context'])
    except BookProblem:
        raise jobs.JobProblem(409, jobs.CALCULATION_CHANGED_DETAIL, code='calculation_changed') from None


def _hash(value):
    return isinstance(value, str) and bool(store.HASH.fullmatch(value))


def _today():
    return dt.datetime.now(dt.timezone.utc).date().isoformat()


def _decode(project, raw):
    if raw is None:
        return {'revision': 0, 'head': '0'*64, 'events': []}
    if not raw or len(raw) > MAX_BYTES or not raw.endswith(b'\n'):
        raise BookProblem('История выбора накопительных записана не полностью.', 503)
    lines, events, head, last_time, effective = raw.splitlines(), [], '0'*64, None, {}
    if len(lines) > MAX_EVENTS:
        raise BookProblem('История выбора накопительных превышает предел.', 413)
    for sequence, line in enumerate(lines, 1):
        event = store.strict_json(line)
        if (len(line) > 64*1024 or not isinstance(event, dict) or set(event) !=
                {'schema', 'sequence', 'previous', 'event_id', 'project_scope', 'actor', 'recorded_at', 'payload'}):
            raise BookProblem('Формат истории выбора накопительных не подтверждён.', 503)
        p = event['payload']
        when = store._timestamp(event['recorded_at'])
        if (event['schema'] != SCHEMA or type(event['sequence']) is not int or event['sequence'] != sequence
                or event['previous'] != head or event['event_id'] != store.digest({k: v for k, v in event.items() if k != 'event_id'})
                or event['project_scope'] != store.project_scope(project) or not _hash(event['actor'])
                or last_time is not None and when < last_time
                or not isinstance(p, dict) or set(p) != {'raw_id', 'family_ids', 'identity', 'applies_from',
                    'book', 'content_tokens', 'inventory_sha256', 'preview_sha256', 'note'}):
            raise BookProblem('Целостность истории выбора накопительных не подтверждена.', 503)
        ids = p['family_ids']
        identity = p['identity']
        if (not _hash(p['raw_id']) or not isinstance(ids, list) or not 1 <= len(ids) <= 8
                or any(not _hash(x) for x in ids) or ids != sorted(set(ids)) or p['raw_id'] not in ids
                or not isinstance(identity, dict) or set(identity) != {'customer', 'contractor', 'contract', 'contract_date'}
                or any(not isinstance(identity[k], str) or not identity[k].strip() or len(identity[k]) > 2000
                       for k in ('customer', 'contractor', 'contract'))
                or not store.day(identity['contract_date']) or not store.day(p['applies_from'])
                or p['applies_from'] < max(identity['contract_date'], when.date().isoformat(), effective.get(p['raw_id'], '0001-01-01'))
                or not _hash(p['inventory_sha256']) or not _hash(p['preview_sha256'])
                or not isinstance(p['note'], str) or not p['note'].strip() or len(p['note']) > 500
                or not isinstance(p['content_tokens'], list) or not 1 <= len(p['content_tokens']) <= MAX_BOOKS
                or any(not _hash(x) for x in p['content_tokens'])
                or p['content_tokens'] != sorted(set(p['content_tokens']))):
            raise BookProblem('Привязка выбора накопительной не подтверждена.', 503)
        book = p['book']
        if book is not None:
            if (not isinstance(book, dict) or set(book) != {'token', 'native_token', 'content_token', 'source', 'period_scope', 'period_year'}
                    or not _hash(book['token']) or not _hash(book['native_token']) or book['content_token'] not in p['content_tokens']
                    or not isinstance(book['source'], dict) or set(book['source']) !=
                        {'filename', 'sheet', 'snapshot_id', 'file_sha256', 'source_date'}
                    or any(not isinstance(book['source'][k], str) or not book['source'][k]
                           or len(book['source'][k]) > 1000 for k in ('filename', 'sheet'))
                    or not _hash(book['source']['file_sha256'])
                    or not re.fullmatch(r'\d{4}-\d{2}-\d{2}-[0-9a-f]{64}', book['source']['snapshot_id'])
                    or book['source']['snapshot_id'][:10] != book['source']['source_date']
                    or not store.day(book['source']['source_date']) or book['source']['source_date'] > p['applies_from']
                    or not ((book['period_scope'] == 'construction_lifetime' and book['period_year'] is None)
                            or book['period_scope'] == 'annual' and type(book['period_year']) is int
                            and 1900 <= book['period_year'] <= 2200)):
                raise BookProblem('Выбранная исходная книга не подтверждена.', 503)
        events.append(event)
        effective[p['raw_id']] = p['applies_from']
        head, last_time = event['event_id'], when
    return {'revision': len(events), 'head': head, 'events': events}


def load(project, raw=None):
    return _decode(project, store.read_bytes(store.project_root(project)/LOG, MAX_BYTES) if raw is None else raw)


def journal_pin(project, read=None):
    raw = (read or store.read_bytes)(store.project_root(project)/LOG, MAX_BYTES)
    _decode(project, raw)
    return None if raw is None else {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


@contextlib.contextmanager
def read_scope(project):
    current = _READ.get()
    if current is not None:
        if current['project'] != project:
            raise BookProblem('Выбор накопительных относится к другому проекту.', 409)
        yield
        return
    path = store.project_root(project)/LOG
    raw = store.read_bytes(path, MAX_BYTES)
    token = _READ.set({'project': project, 'state': _decode(project, raw), 'verified': {}})
    try:
        yield
        if store.read_bytes(path, MAX_BYTES) != raw:
            raise BookProblem('Выбор накопительных изменился во время чтения. Обновите договоры.', 409)
    finally:
        _READ.reset(token)


def _state(project):
    current = _READ.get()
    return current['state'] if current is not None and current['project'] == project else load(project)


def _verified_composition(project, cut, raw_id):
    """Use the already accepted bounded original-ZIP/native-reader seam.

    A current manifest is a locator, never proof that its parsed body or the
    original bytes are still available. No persisted manifest is rewritten.
    """
    import developaid_contract_identity as identity
    import developaid_monitor_contracts as contracts
    scope = _READ.get()
    cached = scope['verified'].get(cut) if scope is not None and scope['project'] == project else None
    if cached is not None:
        return cached
    cache = {}
    versions, archives = identity._source_inventory(project, cut, [raw_id], cache=cache)
    if not any(member['raw_id'] == raw_id for member in versions):
        raise BookProblem('Договор не подтверждён в исходных байтах накопительных.', 409)
    verified = []
    for sid in sorted(archives, reverse=True):
        snapshot = contracts._archive(project, sid[:10])
        if not snapshot or snapshot.get('snapshot_id') != sid or sid not in cache:
            raise BookProblem('Исходные версии накопительных изменились.', 409)
        verified.append({**snapshot, **cache[sid]})
    result = contracts._composition(project, cut, _verified_archives=verified)
    if scope is not None and scope['project'] == project:
        scope['verified'][cut] = result
    return result


def _event(state, raw_id, cut):
    return next((e for e in reversed(state['events'])
                 if e['payload']['raw_id'] == raw_id and e['payload']['applies_from'] <= cut), None)


def _family(project, raw_id):
    state = store.load(project)
    event = next((e for e in state['active'] if raw_id in {m['raw_id'] for m in e['payload']['members']}), None)
    ids = sorted({m['raw_id'] for m in event['payload']['members']}) if event else [raw_id]
    return ids, event


def _target(project, contract_id):
    if not _hash(contract_id):
        raise BookProblem('Выберите договор из текущего реестра.', 400)
    ids, event = _family(project, contract_id)
    if event and event['action'] == 'correct_sources':
        p = event['payload']
        canonical = next(m['raw_id'] for m in p['members'] if m['source_token'] == p['canonical_source_token'])
        if contract_id != canonical:
            raise BookProblem('Выберите действующую карточку договора в реестре.', 409)
        return p['roles']['execution_raw_id'], ids, event
    return contract_id, ids, event


def _content(value):
    if isinstance(value, dict):
        return {k: _content(v) for k, v in value.items() if k not in
                {'filename', 'source_date', 'archive_snapshot_id', 'snapshot_id'}}
    if isinstance(value, list):
        return [_content(v) for v in value]
    return value


def _material_tokens(ledger_items, raw_id):
    # Unsupported/malformed native ledgers are not selectable, but cannot
    # disappear from the contract's freshness proof merely for that reason.
    return sorted({store.digest({'raw_id': raw_id, 'native': _content(ledger)})
                   for ledger in ledger_items if ledger.get('kind') == 'ledger'})


def _native(ledger, raw_id):
    """The native parse, never a filename/year guess, owns all operands."""
    import developaid_monitor_contracts as contracts
    from developaid_monitor_ledger_lifetime import valid_scope
    source = ledger.get('source') or {}
    day, sid, sha = ledger.get('source_date'), ledger.get('archive_snapshot_id'), ledger.get('file_sha256')
    identity = {k: ledger.get(k) for k in ('customer', 'contractor', 'contract', 'contract_date')}
    year = ledger.get('period_year')
    lifetime = ledger.get('period_scope') == 'construction_lifetime' and valid_scope(ledger)
    annual = type(year) is int and 1900 <= year <= 2200 and not ledger.get('period_scope')
    if (ledger.get('kind') != 'ledger' or not (lifetime or annual) or contracts._identity(ledger) is None
            or any(not isinstance(identity[k], str) or not identity[k].strip() for k in ('customer', 'contractor', 'contract'))
            or not store.day(day) or not isinstance(sid, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}-[0-9a-f]{64}', sid)
            or sid[:10] != day or not _hash(sha) or not source.get('filename') or not source.get('sheet')):
        return None
    # Exact repeated workbook bytes/sheet have one material identity. Full
    # native content (including scope/footer/cache evidence) still binds it.
    content_token = store.digest({'raw_id': raw_id, 'native': _content(ledger)})
    bound = {'raw_id': raw_id, 'source': {k: v for k, v in dict(source,
        snapshot_id=sid, file_sha256=sha, source_date=day).items()
        if k in ('filename', 'sheet', 'snapshot_id', 'file_sha256', 'source_date')},
        'identity': identity, 'content_token': content_token,
        'period_scope': 'construction_lifetime' if lifetime else 'annual', 'period_year': year}
    return {**bound, 'token': store.digest(bound)}


def catalog(ledger_items, raw_id, cut):
    result = []
    for ledger in ledger_items:
        item = _native(ledger, raw_id)
        if item and item['source']['source_date'] <= cut:
            result.append((item, ledger))
    if len(result) > MAX_BOOKS or len({x['token'] for x, _ in result}) != len(result):
        raise BookProblem('Состав накопительных неоднозначен или превышает предел проверки.', 413)
    return sorted(result, key=lambda x: x[0]['token'])


def _summary(ledger, cut):
    import developaid_monitor_contracts as contracts
    import developaid_monitor_ledgers as ledgers
    duplicates = ledgers.verified_duplicate_sources(ledger.get('items') or [])
    views = [contracts._physical(item, ledger, cut, _duplicates=duplicates) for item in ledger.get('items') or []]
    completed, basis = contracts._cumulative_money(views, [])
    if ledger.get('period_scope') == 'construction_lifetime' and ledger.get('financial_source_complete') is not True:
        completed, basis = None, 'unspecified'
    result = {'completed': completed, 'completed_basis': basis, 'cut': cut}
    if ledger.get('period_scope') != 'construction_lifetime' and ledger.get('source_complete') is False:
        # Printed annual quantities are evidence about the book, not progress at cut.
        rows = ledgers.aggregation_members(ledger.get('items') or [])
        quantities = [ledgers._number(row.get('completed_quantity')) for row in rows]
        result['book_quantities'] = {
            'rows': len(rows), 'positive': sum(q is not None and q > 0 for q in quantities),
            'zero': quantities.count(0), 'unknown': quantities.count(None),
            'negative': sum(q is not None and q < 0 for q in quantities)}
    return result


def select_sources(project, raw_id, cut, ledger_items):
    """Pure projection from a pinned journal and the complete unfiltered roster."""
    event = _event(_state(project), raw_id, cut)
    if event is None or event['payload']['book'] is None:
        return ledger_items, None
    p = event['payload']
    import developaid_monitor_contracts as contracts
    native_problem = None
    try:
        verified = _verified_composition(project, cut, raw_id)
        ledger_items = next((items for identifier, items in contracts._groups(verified['primary'], project)
                             if identifier == raw_id), [])
    except BookProblem as exc:
        ledger_items, native_problem = [], str(exc)
    candidates = catalog(ledger_items, raw_id, cut)
    family, active = _family(project, raw_id)
    book = p['book']
    selected = next(((item, ledger) for item, ledger in candidates if item['token'] == book['native_token']), None)
    fresh = (family == p['family_ids'] and selected is not None
        and _material_tokens(ledger_items, raw_id) == p['content_tokens']
        and (not active or active['action'] != 'correct_sources' or active['payload']['roles']['execution_raw_id'] == raw_id))
    status = {'schema': SCHEMA, 'decision_id': event['event_id'], 'state': 'selected' if fresh else 'stale',
              'applies_from': p['applies_from'], 'raw_id': raw_id, 'family_ids': family,
              'book': copy.deepcopy(book), 'reason': '' if fresh else STALE+((' '+native_problem) if native_problem else ''),
              'available_books': [{**copy.deepcopy(item), 'rows': len(ledger.get('items') or [])}
                                  for item, ledger in candidates]}
    return ([selected[1]] if fresh else []), status


@store.in_namespace
def inventory(project, contract_id, cut):
    with read_scope(project):
        return _inventory(project, contract_id, cut)


def _inventory(project, contract_id, cut):
    import developaid_monitor_contracts as contracts
    import developaid_monitor_ledgers as ledgers
    cut = contracts._cut(cut)
    raw_id, family, decision = _target(project, contract_id)
    composition = _verified_composition(project, cut, raw_id)
    items = next((items for identifier, items in contracts._groups(composition['primary'], project)
                  if identifier == raw_id), None)
    if items is None:
        raise BookProblem('Исходные накопительные этого договора не найдены на выбранную дату.', 404)
    native = catalog(items, raw_id, cut)
    if not native:
        raise BookProblem('Нет нативно подтверждённой накопительной для выбора.', 409)
    state = load(project)
    if len(_material_tokens(items, raw_id)) > MAX_BOOKS:
        raise BookProblem('Число исходных книг превышает предел проверки.', 413)
    _, selected = select_sources(project, raw_id, cut, items)
    source_activity = store.digest({'archives': sorted(composition['by_snapshot']),
        'activity': ledgers._activity(ledgers._root(project)), 'scope': store.project_scope(project)})
    identity_head = store.load(project)['head']
    token_context = {'project_scope': store.project_scope(project), 'contract_id': contract_id,
        'raw_id': raw_id, 'family_ids': family, 'identity_head': identity_head,
        'identity_decision_id': decision['event_id'] if decision else None,
        'execution_raw_id': raw_id, 'source_activity': source_activity, 'cut': cut}
    result = {'schema': SCHEMA, 'project_scope': store.project_scope(project), 'cut': cut,
        'server_day': _today(), 'contract_id': contract_id, 'raw_id': raw_id, 'family_ids': family,
        'identity_head': identity_head,
        'identity_decision_id': decision['event_id'] if decision else None,
        'revision': state['revision'], 'head': state['head'],
        'source_activity': source_activity,
        'content_tokens': _material_tokens(items, raw_id),
        'unqualified_sources': [{'source': copy.deepcopy(ledger.get('source') or {}),
            'source_date': ledger.get('source_date'), 'rows': len(ledger.get('items') or []),
            'reason': 'Нативная область или привязка этой книги не подтверждена; она недоступна для выбора.'}
            for ledger in items if ledger.get('kind') == 'ledger' and _native(ledger, raw_id) is None],
        'candidates': [{**copy.deepcopy(item), 'native_token': item['token'],
            'token': store.digest({'binding': token_context, 'native_book': item}),
            'rows': len(ledger.get('items') or []),
            'summary': _summary(ledger, cut),
            'financial_source_complete': ledger.get('financial_source_complete') if item['period_scope'] == 'construction_lifetime' else ledger.get('source_complete')}
                       for item, ledger in native],
        'current': selected, 'latest_applies_from': max((e['payload']['applies_from'] for e in state['events']
            if e['payload']['raw_id'] == raw_id), default=None), 'financial_acceptance': False}
    result['inventory_sha256'] = store.digest(result)
    if len(store.canonical(result)) > 128*1024:
        raise BookProblem('Проверка накопительных превышает ограниченный размер.', 413)
    return result


@store.in_namespace
def preview(project, contract_id, cut, *, book_token):
    checked = inventory(project, contract_id, cut)
    if checked['cut'] < max(checked['server_day'], checked['latest_applies_from'] or checked['server_day']):
        raise BookProblem('Новый выбор нельзя сохранить задним числом. Выберите сегодняшний или более поздний срез.', 409)
    chosen = next((x for x in checked['candidates'] if x['token'] == book_token), None)
    if book_token is not None and (not _hash(book_token) or chosen is None):
        raise BookProblem('Выбранная накопительная изменилась. Обновите список.', 409)
    if book_token is None and checked['current'] is None:
        raise BookProblem('На эту дату нет ручного выбора для отмены.', 409)
    if chosen and chosen['financial_source_complete'] is not True:
        raise BookProblem('Общий итог выбранной накопительной не подтверждён. Сначала проверьте исходные данные.', 409)
    checked['preview'] = {'book_token': book_token, 'book': chosen, 'applies_from': checked['cut'],
        'action': 'choose' if chosen else 'clear',
        'consequences': ['Выбор относится только к выполнению этого договора с указанной даты.',
            'Прежние книги сохраняются в источниках и истории. Их итоги не прибавляются.',
            'Цена договора, документы, подписи и график работ этим действием не подтверждаются.',
            'Будущие, неполные и неподтверждённые периоды остаются неизвестными.']}
    checked['preview_sha256'] = store.digest(checked)
    return checked


def _append(project, current, event):
    """Use the same hardened closed writer as source-group reconfirmation."""
    store._replace_journal_locked(project, journal_name=LOG, current=current,
        combined=(current or b'')+store.canonical(event)+b'\n', validate=lambda raw: _decode(project, raw),
        uncertain='Выбор мог сохраниться. Обновите список перед повтором.',
        failed='Выбор накопительной не сохранён. Обновите проверку.')


@after_source_write(project_position=0, project_keyword='project')
@store.in_namespace
def confirm(project, contract_id, cut, *, book_token, expected_revision, expected_head,
            inventory_sha256, preview_sha256, note, actor):
    import developaid_contract_identity as identity
    if not _hash(actor):
        raise BookProblem('Автор подтверждения не установлен.', 403)
    if not isinstance(note, str) or not note.strip() or len(note) > 500:
        raise BookProblem('Укажите основание выбора накопительной.', 400)
    with store.locked(project):
        raw_id, family, _ = _target(project, contract_id)
        # Native lock ordering is identical to identity/source confirmations;
        # the single-card case uses the same complete path family directly.
        parts = [('cumulative', '.lock'), ('cumulative_header_dates.lock',),
                 ('cumulative_terms.lock',), ('.contract_links.lock',)]
        parts += [('contract_documents', identifier, '.lock') for identifier in family]
        paths = [identity._safe_path(project, *part) for part in parts]
        with identity._binding_path_locks(list(dict.fromkeys(paths))):
            checked = preview(project, contract_id, cut, book_token=book_token)
            if (type(expected_revision) is not int or checked['revision'] != expected_revision
                    or checked['head'] != expected_head or checked['inventory_sha256'] != inventory_sha256
                    or checked['preview_sha256'] != preview_sha256):
                raise BookProblem('Источники или выбор изменились. Обновите проверку.', 409)
            original = store.read_bytes(store.project_root(project)/LOG, MAX_BYTES)
            state = _decode(project, original)
            chosen = checked['preview']['book']
            p = {'raw_id': raw_id, 'family_ids': family, 'identity': (chosen or checked['candidates'][0])['identity'],
                 'applies_from': checked['cut'], 'book': {k: copy.deepcopy(chosen[k]) for k in
                    ('token', 'native_token', 'content_token', 'source', 'period_scope', 'period_year')} if chosen else None,
                 'content_tokens': checked['content_tokens'],
                 'inventory_sha256': inventory_sha256, 'preview_sha256': preview_sha256, 'note': note.strip()}
            event = {'schema': SCHEMA, 'sequence': state['revision']+1, 'previous': state['head'],
                     'project_scope': store.project_scope(project), 'actor': actor, 'recorded_at': store._now(), 'payload': p}
            event['event_id'] = store.digest(event)
            if preview(project, contract_id, cut, book_token=book_token)['preview_sha256'] != preview_sha256:
                raise BookProblem('Источники изменились перед сохранением.', 409)
            try:
                _append(project, original, event)
            except BookProblem as exc:
                if exc.status == 503 and 'мог сохраниться' in str(exc):
                    expected = (original or b'')+store.canonical(event)+b'\n'
                    exc.execution_book_after_pin = {'sha256': hashlib.sha256(expected).hexdigest(), 'bytes': len(expected)}
                raise
            committed = store.read_bytes(store.project_root(project)/LOG, MAX_BYTES)
            return {'schema': SCHEMA, 'event_id': event['event_id'], 'revision': event['sequence'],
                    'raw_id': raw_id, 'applies_from': checked['cut'], 'book_token': book_token,
                    'journal_pin': {'sha256': hashlib.sha256(committed).hexdigest(), 'bytes': len(committed)},
                    'financial_acceptance': False}
