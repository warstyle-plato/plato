"""Admission of changes in a comparable, published weekly manifest."""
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
    rows, commit = intake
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
            reason = 'Укажите дату снимка при ручной проверке ведомости.'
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
    return outcomes, retry
