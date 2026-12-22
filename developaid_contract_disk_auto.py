"""Admission of changes in a comparable, published weekly manifest."""
import math
import re
from contextvars import ContextVar

import developaid_contract_disk_source as disk
import developaid_contract_withdrawal as withdrawal

visible_from = ContextVar('disk_visible_from', default=None)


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


def process(project, manifest, pending, client, intake, cut, guard):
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
        if expected and expected != {bindings.get(entry.get('contract_id'))}:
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
            except (ValueError, OSError):
                continue  # retain durable queue for retry
        outcomes.update(dict.fromkeys(paths, reason))
    groups = {}
    for paths, entry, key in prepared:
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
            staged = disk.stage(project, revision, list(batch), client=client, row_provider=rows)
            result = {'review': staged['entries'], 'entries': []}
            if staged['counts']['ready']:
                with guard():
                    current = visible_from.set(cut)
                    try:
                        result = disk.apply(project, staged['stage_token'], row_provider=rows, document_commit=commit)
                    finally:
                        visible_from.reset(current)
            for item in result['entries'] + result['review']:
                reason = {'imported': 'Загружен', 'already': 'Уже в карточке'}.get(
                    item['status'], item.get('reason') or 'Требуется сверка документа.')
                outcomes.update(dict.fromkeys(batch[item['id']], reason))
    for entry, paths in books:
        try:
            reason = _accept_statement(project, cut, rows, book_commit, guard, client, view, entry)
        except disk.DiskSourceProblem as exc:
            reason = str(exc)
        except (OSError, ValueError):
            continue
        outcomes.update(dict.fromkeys(paths, reason))
    return outcomes, retry


def _accept_statement(project, cut, rows, commit, guard, client, view, entry):
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from developaid_monitor_statement_sources import _covers, _family, _family_references
    need = disk.need
    need(entry['filename'].lower().endswith('.xlsx'), 'Для автоприёма нужна книга XLSX.')
    peers = [e for e in view['entries'] if e['family'] == 'ks6'
             and e.get('contract_id') == entry['contract_id'] and e['status'] != 'already']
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
    need(len(dates) == 1 and dates[0] and dates[0] <= cut,
         'Нужна одна явная дата среза КС-6а, не позже дня загрузки.')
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
            old_fact = saved.get('fact_date') or snap['taken_at']
            old = dict(old, archive_snapshot_id=snap['snapshot_id'], source_date=old_fact)
            need(snap['taken_at'] < cut and old_fact < fact_date and old.get('file_sha256') != entry['sha256']
                 and family(old) == key and _covers(book, old),
                 'Редакция КС-6а расходится с сохранённой ведомостью. Сверьте периоды и объёмы.')
    def dated_commit(*args):
        return commit(*args, fact_date=fact_date)
    with guard():
        result = disk.apply_checked(project, staged['stage_token'], taken_at=cut,
                                    row_provider=rows, book_commit=dated_commit)
    outcome, = result['entries']
    return {'imported': 'Загружен', 'already': 'Уже в карточке'}.get(
        outcome['status'], outcome.get('reason') or 'Сверьте КС-6а.')
