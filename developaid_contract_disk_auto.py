"""Admission of changes in a comparable, published weekly manifest."""
import datetime as dt
import math
import re
from contextvars import ContextVar

import developaid_contract_disk_source as disk
import developaid_contract_withdrawal as withdrawal

visible_from = ContextVar('disk_visible_from', default=None)
AUTO_ARCHIVE_MAX_BOOKS = 20


def approved(raw, cut):
    # The act reader exits before reading the footer. Check the original
    # text layer for every PDF. This is not certificate validation.
    import pymupdf
    dates = set()
    with pymupdf.open(stream=raw, filetype='pdf') as pdf:
        for page in pdf:
            lines = [line.strip() for line in page.get_text().upper().splitlines()]
            text = ' '.join(' '.join(lines).split())
            if re.search(r'\b(?:НЕ[\s:–—-]*(?:УТВЕРЖД|ОТПРАВЛ|ПОДПИС|СОГЛАСОВ)|'
                         r'ОТКЛОН[ЕЁН]|АННУЛИР|ОТОЗВАН|ОТКАЗАН|ОТМЕН[ЕЁ]Н|'
                         r'ОТКАЗ В ПОДПИСАНИИ|НЕДЕЙСТВИТЕЛ)', text):
                return False
            marker = 'ДОКУМЕНТ ПОДПИСАН ЭЛЕКТРОННОЙ ПОДПИСЬЮ'
            if marker not in text:
                continue
            # Operator states must be positive standalone lines, in order.
            # A mention in ordinary prose is insufficient for admission.
            footer = text[text.index(marker):]
            states = [line for line in lines if line in ('ОТПРАВЛЕНО', 'УТВЕРЖДЕНО')]
            if (states != ['ОТПРАВЛЕНО', 'УТВЕРЖДЕНО'] or text.count(marker) != 1
                    or footer.count('ОТПРАВЛЕНО') != 1 or footer.count('УТВЕРЖДЕНО') != 1):
                return False
            quote = footer[:3500]
            date = withdrawal._approved({'signature_evidence': {
                'method': 'visible_edo_text', 'observations': [{
                    'quote': quote, 'approved_mark': 'УТВЕРЖДЕНО' in quote,
                    'sent_mark': 'ОТПРАВЛЕНО' in quote}]}})
            if not date or date > cut:
                return False
            dates.add(date)
    return len(dates) == 1


def _deferred_book_binding(entry):
    # Bind to immutable book and native legal/ownership selection. The
    # mutable price token and read guards are refreshed by native preflight.
    context = entry.get('native_context') or {}
    roles = context.get('roles') or {}
    return disk.ns.digest({
        'kind': 'deferred-book-v1', 'book': entry.get('sha256'),
        'contract_id': entry.get('contract_id'), 'identity': entry.get('identity'),
        'source_family': sorted(entry.get('source_family') or []),
        'logical_owner': context.get('logical_contract_id'),
        'document_owner': context.get('contract_id'),
        'correction_id': context.get('correction_id'),
        'member_ids': sorted(context.get('member_ids') or []),
        'roles': {key: roles.get(key) for key in ('documents_raw_id','price_raw_id','execution_raw_id')},
    })


def process(project, manifest, pending, client, intake, cut, guard):
    from pdf_ocr import Unavailable
    rows, commit = intake[:2]
    book_commit = intake[2] if len(intake) == 3 else None
    candidates = rows(project, cut)
    bindings = {}
    for row in candidates:
        roles = (row.get('source_correction') or {}).get('roles') or {}
        # A renewed price token is expected. A different owner is not.
        bindings[row['id']] = disk.ns.digest([row['id'], roles.get('documents_raw_id'),
                                              roles.get('price_raw_id'), roles.get('execution_raw_id')])
    waiting = {row['id'] for row in candidates if row.get('_disk_review_reason')}
    retry = {}
    view = disk.classify(project, manifest['source'], cut, candidates,
                         manifest['files'], manifest['coverage'])
    outcomes = {}
    unread = set()
    prepared = []
    numbers = {}
    for item in view['issues']:
        if item['path'] in pending:
            outcomes[item['path']] = item['reason']
    books = []
    for entry in view['entries']:
        paths = {loc['path'] for loc in entry['locations']} & pending.keys()
        if not paths:
            continue
        expected = {pending[path] for path in paths if pending[path]}
        current_binding = (_deferred_book_binding(entry) if entry['family'] == 'ks6'
                           else bindings.get(entry.get('contract_id')))
        if expected and expected != {current_binding}:
            reason = 'Изменился договор. Сверьте принадлежность файла вручную.'
        elif entry.get('contract_id') in waiting and entry['family'] == 'pdf':
            reason = entry.get('reason') or 'Проверьте выбор источников в карточке.'
            retry.update(dict.fromkeys(paths, bindings[entry['contract_id']]))
        elif entry['status'] not in ('new', 'changed'):
            reason = entry.get('reason') or 'Уже в карточке'
        elif entry['family'] == 'ks6':
            if not book_commit or not entry.get('contract_id') or disk.COMMON in entry['kinds']:
                reason = 'Укажите дату снимка при ручной проверке ведомости.'
            else:
                books.append((entry, paths))
                continue
        elif entry['family'] != 'pdf':
            reason = 'Нужна сверка подписи и редакции книги.'
        else:
            try:
                with guard():
                    pass
                staged = disk.stage(project, view['revision'], [entry['id']],
                                    client=client, row_provider=rows)
                checked = staged['entries'][0]
                reason = checked.get('reason') or 'Требуется сверка документа.'
                if checked['status'] == 'ready':
                    raw = disk.ns.read_bytes(disk.folder(project)/'bytes'/(entry['sha256']+'.bin'), disk.MAX_FILE)
                    reason = 'Не подтверждены отметки отправки и утверждения ЭДО. Проверьте подписи.'
                    if approved(raw, cut):
                        number = checked['proof'].get('number')
                        key = (tuple(entry['source_family']), str(number).strip().lstrip('0')) if number else None
                        if key:
                            numbers[key] = numbers.get(key, 0) + 1
                        prepared.append((paths, entry, key))
                        continue
            except Unavailable:
                # An unread PDF might be a competing revision for this owner.
                # Leave this PDF and its siblings due, but keep other owners moving.
                unread.add(entry['contract_id'])
                continue
            except (ValueError, OSError):
                continue  # retain durable queue for retry
        outcomes.update(dict.fromkeys(paths, reason))
    groups = {}
    for paths, entry, key in prepared:
        if entry['contract_id'] in unread:
            continue
        if key and numbers[key] > 1:
            outcomes.update(dict.fromkeys(paths, 'Несколько редакций акта. Сверьте номер и содержание.'))
        else:
            groups.setdefault(entry['contract_id'], []).append((paths, entry))
    for group in groups.values():
        while group:
            batch = {}
            size = 0
            limit = 1 if group[0][1].get('native_context') else 20
            while group and len(batch) < limit and size + group[0][1]['bytes'] <= disk.MAX_BATCH:
                paths, entry = group.pop(0)
                size += entry['bytes']
                batch[entry['id']] = paths
            if not batch:
                raise ValueError('batch')
            revision = view['revision']
            if limit == 1:
                # Operational selection seals include the current roster. A
                # preceding commit invalidates them even for a sibling annex.
                fresh = disk.classify(project, manifest['source'], cut, rows(project, cut),
                                      manifest['files'], manifest['coverage'])
                updated = next((x for x in fresh['entries'] if x['id'] == entry['id']), None)
                if (not updated or updated['status'] not in ('new', 'changed')
                        or not updated.get('native_context')
                        or updated['source_family'] != entry['source_family']
                        or updated['native_context']['roles'] != entry['native_context']['roles']):
                    reason = (updated or {}).get('reason') or 'Изменился выбор источников. Сверьте карточку.'
                    outcomes.update(dict.fromkeys(paths, reason))
                    continue
                revision = fresh['revision']
            # Recheck native ownership and source guards together. Only the
            # normal batch writer may carry a guard across its own writes.
            try:
                staged = disk.stage(project, revision, list(batch), client=client, row_provider=rows)
            except Unavailable:
                break
            result = {'review': staged['entries'], 'entries': []}
            if staged['counts']['ready']:
                with guard():
                    current = visible_from.set(cut)
                    try:
                        result = disk.apply(project, staged['stage_token'], row_provider=rows, document_commit=commit)
                    except Unavailable:
                        break
                    finally:
                        visible_from.reset(current)
            for item in result['entries'] + result['review']:
                reason = {'imported': 'Загружен', 'already': 'Уже в карточке'}.get(
                    item['status'], item.get('reason') or 'Требуется сверка документа.')
                outcomes.update(dict.fromkeys(batch[item['id']], reason))
    deferred = {}
    books = [(entry, paths) for entry, paths in books if entry['contract_id'] not in unread]
    if books:
        # Legal PDFs may have changed the already confirmed row metadata.
        # Restage against the current catalog, but never silently retarget
        # a book to another owner, role selection, identity or source family.
        with guard():
            pass
        fresh = disk.classify(project, manifest['source'], cut, rows(project, cut),
                              manifest['files'], manifest['coverage'])
        by_id = {entry['id']: entry for entry in fresh['entries']}
        preserved = []
        for prior, paths in books:
            entry = by_id.get(prior['id'])
            if not entry or _deferred_book_binding(entry) != _deferred_book_binding(prior):
                outcomes.update(dict.fromkeys(paths, 'Изменился договор. Сверьте принадлежность ведомости.'))
            elif entry['status'] == 'already':
                outcomes.update(dict.fromkeys(paths, 'Уже в карточке'))
            elif entry['status'] not in ('new','changed'):
                outcomes.update(dict.fromkeys(paths, entry.get('reason') or 'Сверьте КС-6а.'))
            else:
                preserved.append((entry, paths))
        accepted, delayed = _receive_statements(project, cut, rows, book_commit, guard, client,
                                                fresh, preserved)
        outcomes.update(accepted)
        deferred.update(delayed)
    return outcomes, retry, deferred


def _prepare_statement(project, cut, rows, guard, client, view, entry):
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from developaid_monitor_statement_sources import _covers, _family, _family_references
    need = disk.need
    need(entry['filename'].lower().endswith('.xlsx'), 'Для автоприёма нужна книга XLSX.')
    peers = [e for e in view['entries'] if e['family'] == 'ks6' and e['status'] != 'already'
             and (e.get('contract_id') == entry['contract_id']
                  or (entry.get('identity') and entry['identity'] == e.get('identity'))
                  or set(entry.get('source_family') or []) & set(e.get('source_family') or []))]
    need(len(peers) == 1, 'Найдено несколько редакций КС-6а. Сверьте книги.')
    with guard():
        pass
    staged = disk.stage(project, view['revision'], [entry['id']], client=client, row_provider=rows)
    checked, = staged['entries']
    need(checked['status'] == 'ready', checked.get('reason') or 'Сверьте реквизиты КС-6а.')
    raw = disk.ns.read_bytes(disk.folder(project)/'bytes'/(entry['sha256']+'.bin'), disk.MAX_FILE)
    parsed = ledgers.parse_archive(disk.archive_bytes([(entry['filename'], raw)]), 'Проверка.zip')
    need(len(parsed['ledgers']) == 1 and not parsed.get('unread_files'), 'Сверьте состав листов КС-6а.')
    book, = parsed['ledgers']
    sheets = ledgers._read_workbook(entry['filename'], raw)
    need(len(sheets) == 1, 'Сверьте состав книги КС-6а.')
    _, cells = sheets[0]
    # The archive is visible from its admission day; the document explicitly
    # establishes a separate factual cutoff. Never backdate archive visibility.
    dates = []
    for line in cells:
        need(not any(re.search(r'(?i)\b(?:черновик|аннулирован\w*|отозван\w*|не подписан\w*|не утвержд\w*)\b',
                               str(v)) for v in line if isinstance(v, str)),
             'Есть отметка о неподтверждённой редакции КС-6а.')
    for i, line in enumerate(cells[:book['source']['row']-1], 1):
        for j, value in enumerate(line):
            if ledgers._norm(value) in ('дата среза', 'дата снимка', 'дата среза кс-6а'):
                day = line[j+1] if j+1 < len(line) else None
                need((i, j) not in cells.formulas and (i, j+1) not in cells.formulas
                     and (isinstance(day, disk.dt.date) or re.fullmatch(
                         r'(?:20\d\d-\d\d-\d\d|\d\d[.]\d\d[.]20\d\d)', str(day))),
                     'Сверьте дату среза КС-6а в шапке.')
                dates.append(ledgers._day(day))
    # A valid future fact is not a malformed header. Continue all the
    # ordinary source/ownership/history validation, then defer it without
    # admitting it before its explicit UTC day.
    need(len(dates) == 1 and dates[0],
         'Нужна одна явная дата среза КС-6а.')
    fact_date = dates[0]
    need(book.get('document_form') == 'cumulative' and book.get('source_complete') is True
         and not book.get('identity_warnings') and not book.get('unread_rows_count')
         and not book.get('duplicate_rows_count') and book.get('period_dates_known') is True,
         'Нужна сверка состава, реквизитов или дат периодов КС-6а.')
    need(book['contract_date'] <= fact_date and book.get('period_year') == int(fact_date[:4]),
         'Сверьте год ведомости и дату договора.')
    observed = False
    for item in book['items']:
        if item.get('is_group'):
            continue
        periods = item.get('periods') or []
        previous_end = None
        for period in periods:
            need(period.get('date_start') and period.get('date_end')
                 and (not previous_end or previous_end < period['date_start'])
                 and period['date_start'] <= period['date_end'] <= fact_date,
                 'Период КС-6а не закрыт на дату среза.')
            previous_end = period['date_end']
        for field, column in (('completed_quantity', 'quantity'), ('completed_amount', 'amount'),
                              ('material_quantity', 'material_quantity')):
            total = item.get(field)
            values = [p.get(column) for p in periods]
            if column == 'material_quantity' and total is None and all(v is None for v in values):
                continue
            need(total is not None and values and all(v is not None and v >= 0 for v in values)
                 and math.isclose(math.fsum(values), total, rel_tol=1e-12, abs_tol=1e-7),
                 'Итог КС-6а не подтверждён полностью заполненными периодами.')
            observed |= total > 0
    need(observed, 'Сверьте ведомость без положительных объёмов и сумм.')
    inventory = ledgers.snapshot_inventory(project)
    need(checked['source_policy'] == {'archive_revision': inventory['revision']},
         'Изменился состав накопительных. Повторите проверку.')
    book.update(archive_snapshot_id=cut+'-pending', source_date=fact_date)
    def family(ledger):
        ref, = _family_references([(ledger, [])])
        return _family(ref, ledger)
    key = family(book)
    need(key and contracts._identity(book), 'Не подтверждены реквизиты КС-6а.')
    for snap in inventory['snapshots']:
        if snap['removed']:
            continue
        saved = ledgers.read_snapshot(project, snap['snapshot_id'])
        need(saved.get('source_parse_state') != 'original_unavailable',
             'Исходник предыдущей ведомости недоступен. Сверьте редакцию.')
        for old in saved['ledgers']:
            if contracts._identity(old) != contracts._identity(book):
                continue
            old_fact = ledgers.statement_fact_date(saved, old)
            old = dict(old, archive_snapshot_id=snap['snapshot_id'], source_date=old_fact)
            need(snap['taken_at'] <= cut and old_fact < fact_date and old.get('file_sha256') != entry['sha256']
                 and family(old) == key and _covers(book, old),
                 'Редакция КС-6а расходится с сохранённой ведомостью. Сверьте периоды и объёмы.')
    return dict(entry=entry, raw=raw, fact_date=fact_date, identity=contracts._identity(book),
                source_policy=checked['source_policy'])


def _receive_statements(project, cut, rows, commit, guard, client, view, books):
    """Admit one immutable project archive, not one archive per contract.

    All candidates retain their authorized catalog binding until the final
    native batch stage. A same-day archive or bounded overflow is deferred;
    neither is a reason to rewrite history or permanently close intake.
    """
    import developaid_monitor_ledgers as ledgers
    outcomes, deferred = {}, {}
    prepared = []
    for entry, paths in books:
        try:
            item = _prepare_statement(project, cut, rows, guard, client, view, entry)
            prepared.append(dict(item, paths=paths))
        except disk.DiskSourceProblem as exc:
            outcomes.update(dict.fromkeys(paths, str(exc)))
        except (OSError, ValueError):
            continue  # transient failures remain due without a new SHA
    # Legal identities and selected native source families must be distinct.
    # This additional check also catches two different catalog cards claiming
    # the same parsed book identity; never choose the first by sorting.
    conflicts = set()
    for i, first in enumerate(prepared):
        for other in prepared[i+1:]:
            a, b = first['entry'], other['entry']
            if (first['identity'] == other['identity']
                    or set(a.get('source_family') or []) & set(b.get('source_family') or [])):
                conflicts.update((a['id'], b['id']))
    def delay(item):
        paths = item['paths']
        day = max(dt.date.fromisoformat(cut)+dt.timedelta(days=1),
                  dt.date.fromisoformat(item['fact_date']))
        not_before = int(dt.datetime.combine(day, dt.time(), tzinfo=dt.timezone.utc).timestamp())
        outcomes.update(dict.fromkeys(paths, 'Отложено до следующей допустимой даты загрузки КС-6а.'))
        deferred.update(dict.fromkeys(paths, {'binding': _deferred_book_binding(item['entry']),
                                              'not_before': not_before}))
    eligible = []
    for item in prepared:
        if item['entry']['id'] in conflicts:
            outcomes.update(dict.fromkeys(item['paths'], 'Несколько редакций КС-6а. Сверьте книги.'))
        elif item['fact_date'] > cut:
            delay(item)
        else:
            eligible.append(item)
    if not eligible:
        return outcomes, deferred
    inventory = ledgers.snapshot_inventory(project)
    if any(not snap['removed'] and snap['taken_at'] == cut for snap in inventory['snapshots']):
        for item in eligible:
            delay(item)
        return outcomes, deferred
    policy = {'archive_revision': inventory['revision']}
    batch = []
    for item in sorted(eligible, key=lambda x: x['entry']['id']):
        if item['source_policy'] != policy:
            # The preparation itself was based on a different native archive
            # revision; never rebase that proof on new history.
            continue
        if len(batch) >= AUTO_ARCHIVE_MAX_BOOKS:
            delay(item)
            continue
        trial = batch+[item]
        try:
            archive = disk.archive_bytes([(r['entry']['filename'], r['raw']) for r in trial])
            ledgers.parse_archive(archive)  # all aggregate parser bounds before commit
        except (disk.DiskSourceProblem, ledgers.LedgerProblem):
            if batch:
                delay(item)
            else:
                outcomes.update(dict.fromkeys(item['paths'], 'Ведомость превышает ограничения штатного приёма. Сверьте книгу.'))
            continue
        batch = trial
    if not batch:
        return outcomes, deferred
    selected = [r['entry']['id'] for r in batch]
    with guard():
        pass
    staged = disk.stage(project, view['revision'], selected, client=client, row_provider=rows)
    checked = {r['id']: r for r in staged['entries']}
    if any(checked.get(r['entry']['id'], {}).get('status') != 'ready'
           or checked[r['entry']['id']].get('source_policy') != policy for r in batch):
        # Stage changed after preparation. Keep the queue due; no partial
        # write and never pass a stale proof to the native writer.
        return outcomes, deferred
    dates = {r['entry']['sha256']:r['fact_date'] for r in batch}
    def dated_commit(*args):
        admitted = args[2]
        hashes = [entry['sha256'] for entry, _ in admitted]
        disk.need(len(hashes) == len(set(hashes)) and set(hashes) <= set(dates),
                  'Состав дат факта не совпадает с проверенными КС-6а.')
        actual = {sha: dates[sha] for sha in hashes}
        if len(actual) == 1:
            return commit(*args, fact_date=next(iter(actual.values())))
        return commit(*args, fact_dates=actual)
    with guard():
        result = disk.apply_checked(project, staged['stage_token'], taken_at=cut,
                                    row_provider=rows, book_commit=dated_commit)
    by_id = {r['id']: r for r in result['entries'] + result['review']}
    today = any(not snap['removed'] and snap['taken_at'] == cut
                for snap in ledgers.snapshot_inventory(project)['snapshots'])
    for item in batch:
        outcome = by_id.get(item['entry']['id'])
        if outcome is None:
            continue
        reason = outcome.get('reason') or ''
        # A concurrent accepted archive can consume the date between stage
        # and commit. Retry only this particular capacity/CAS conflict under
        # full preflight the next day; other reviews stay explicit.
        if (today and outcome['status'] == 'review'
                and ('На эту дату уже есть' in reason or 'Состав снимков изменился' in reason)):
            delay(item)
        else:
            outcomes.update(dict.fromkeys(item['paths'], {'imported':'Загружен', 'already':'Уже в карточке'}.get(
                outcome['status'], reason or 'Сверьте КС-6а.')))
    return outcomes, deferred
