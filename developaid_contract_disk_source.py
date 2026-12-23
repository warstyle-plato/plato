"""Manual, source-bound intake from Yandex Disk; folder names are hints only.

Scan -> download/native preflight -> explicit apply. No cron, remote writes,
source removal, signature confirmation, or filename-based financial identity.
"""
from __future__ import annotations

from developaid_reports_cache_events import after_source_write
from contextvars import ContextVar
import datetime as dt
import hashlib
import io
from itertools import chain
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import developaid_contract_identity_store as ns

SCHEMA = 'contract-disk-intake-v7'
API = 'https://cloud-api.yandex.net/v1/disk/public/resources'
ACT_ROLES = {'Экономист', 'Сметчик'}
ROLES = {'Юрист'} | ACT_ROLES
EXCLUDED_ROOTS = {'Сметчик (архив)', 'Строитель', 'Бухгалтер', 'Служебные'}
KINDS = {'Договор', 'Дополнительные соглашения', 'РДС', 'ГПР', 'КС-2', 'КС-6а', 'Акты передачи площадки'}
LEGAL_DOCUMENTS = 'Документы договора'
COMMON = 'Сводная по закрытию'
MAX_FILE, MAX_BATCH, MAX_JSON = 20*1024*1024, 50*1024*1024, 2*1024*1024
HASH = re.compile(r'[0-9a-f]{64}\Z')

class DiskSourceProblem(ValueError):
    pass

def need(ok, text):
    if not ok:
        raise DiskSourceProblem(text)

def source_url(value):
    need(isinstance(value, str) and len(value) <= 512, 'Укажите публичную ссылку на папку Яндекс.Диска.')
    url = urllib.parse.urlsplit(value.strip())
    need(url.scheme == 'https' and url.netloc in {'disk.yandex.ru', 'disk.360.yandex.ru'} and re.fullmatch(r'/d/[A-Za-z0-9_-]{5,160}/?', url.path)
         and not url.query and not url.fragment, 'Нужна ссылка https://disk.yandex.ru/d/… без параметров и пароля.')
    return 'https://disk.yandex.ru'+url.path.rstrip('/')

def label(value):
    return ' '.join(unicodedata.normalize('NFC', str(value or '')).split())

def contract_folder(number):
    return label(number).replace('/', '_')

def location(path):
    parts = list(PurePosixPath(path).parts)
    if parts and parts[0] == '/':
        parts.pop(0)
    if len(parts) == 3 and parts[:2] == ['Общие по проекту', COMMON]:
        return {'role': parts[0], 'party': '', 'contract': '', 'kind': COMMON, 'layout': 'current'}
    if not parts or parts[0] not in ROLES:
        return None
    if (parts[0] == 'Юрист' and (len(parts) == 4 or len(parts) == 5 and parts[3] == 'Приложения')
            and parts[1].strip() and parts[2].strip()):
        return dict(role=parts[0], party=parts[1], contract=parts[2], kind=LEGAL_DOCUMENTS, layout='current')
    if len(parts) != 5:
        return None
    role, party, contract, kind, _ = parts
    layout = 'current' if (role == 'Сметчик' and kind in {'КС-2', 'КС-6'}
                           or role == 'Экономист' and kind in {'КС-2', 'КС-2, КС-3', 'КС-6', 'КС-6а'}) else 'legacy'
    if party in KINDS | {'КС-6'}:
        role, kind, party, contract, _ = parts
        layout = 'legacy'
    kind = {'КС-6': 'КС-6а', 'КС-2, КС-3': 'КС-2'}.get(kind, kind)
    if kind not in KINDS or not party.strip() or not contract.strip():
        return None
    return dict(role=role, party=party, contract=contract, kind=kind, layout=layout)


def location_purpose(loc):
    """Role directs the workflow; it never proves the document's content."""
    if loc.get('kind') == COMMON and loc.get('role') == 'Общие по проекту':
        return 'summary_book'
    if loc.get('role') == 'Юрист' and loc.get('kind') not in {'КС-2', 'КС-6а'}:
        return 'legal_pdf'
    if loc.get('role') in ACT_ROLES:
        return {'КС-2': 'ks2_pdf', 'КС-6а': 'ks6_book'}.get(loc.get('kind'), '')
    return ''


def pdf_document_types(record):
    """Only actual native reader results supply semantic document types."""
    if record.get('act'):
        return ['КС-2']
    types = []
    if record.get('agreement'):
        types.append('Дополнительное соглашение')
    if record.get('estimates'):
        types.append('РДС')
    if record.get('schedule'):
        types.append('ГПР')
    return types or ['Документ договора']


def pdf_role_reason(entry, record):
    purposes = {location_purpose(loc) for loc in entry.get('locations') or []}
    wanted = 'ks2_pdf' if record.get('act') else 'legal_pdf'
    if purposes != {wanted}:
        return ('По содержимому это акт КС-2: он должен находиться в папке КС-2 у Экономиста или Сметчика.'
                if wanted == 'ks2_pdf' else
                'В PDF не подтверждён акт КС-2. Сверьте тип документа. Договор, допники и приложения принимаются из раздела Юриста.')
    return ''

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

class Client:
    """Public API; admin/session/auth headers never enter this transport."""
    def __init__(self):
        self.opener = urllib.request.build_opener(NoRedirect())
        self.deadline, self.calls = time.monotonic()+150, 0

    def read(self, url, limit, *, download=False):
        for redirects in range(4):
            self.calls += 1
            need(self.calls <= 400 and time.monotonic() < self.deadline, 'Папка слишком велика для одной проверки.')
            p = urllib.parse.urlsplit(url)
            # The public download API redirects to this exact storage host;
            # no wildcard storage/Yandex origins or API redirects are admitted.
            allowed = (p.netloc in {'downloader.disk.yandex.ru', 'mds.storage.yandex.net'} or re.fullmatch(r'[a-z0-9-]+\.(?:[a-z0-9-]+\.)?disk\.yandex\.net', p.netloc)) if download else p.netloc == 'cloud-api.yandex.net'
            need(p.scheme == 'https' and allowed and not p.username and not p.password, 'Диск вернул неподдерживаемый адрес файла.')
            request = urllib.request.Request(url, headers={'Accept': 'application/octet-stream' if download else 'application/json', 'User-Agent': 'DevelopAid-Manual-Source-Intake/1'})
            try:
                response = self.opener.open(request, timeout=min(20, max(1, self.deadline-time.monotonic())))
            except urllib.error.HTTPError as exc:
                if download and exc.code in {301,302,303,307,308} and redirects < 3:
                    url = urllib.parse.urljoin(url, exc.headers.get('Location', ''))
                    continue
                raise DiskSourceProblem('Диск не отдал папку или файл. Проверьте доступность ссылки.') from None
            except (OSError, ValueError):
                raise DiskSourceProblem('Не удалось прочитать Диск. Принятые источники Монитора сохранены.') from None
            with response:
                size = response.headers.get('Content-Length')
                need(not size or size.isdigit() and int(size) <= limit, 'Файл превышает допустимый размер.')
                raw = response.read(limit+1)
            need(len(raw) <= limit, 'Файл превышает допустимый размер.')
            return raw
        raise DiskSourceProblem('Слишком много перенаправлений при получении файла.')

    def metadata(self, url, path='/', offset=0):
        q = urllib.parse.urlencode(dict(public_key=source_url(url), path=path, limit=100, offset=offset))
        try:
            result = json.loads(self.read(API+'?'+q, MAX_JSON))
        except (ValueError, UnicodeError):
            raise DiskSourceProblem('Каталог Яндекс.Диска не прочитан.') from None
        need(isinstance(result, dict), 'Диск вернул неподдерживаемый каталог.')
        return result

    def download(self, url, path, sha, size):
        need(HASH.fullmatch(sha) and type(size) is int and 0 < size <= MAX_FILE, 'Размер или контрольная сумма файла не подтверждены.')
        q = urllib.parse.urlencode(dict(public_key=source_url(url), path=path))
        try:
            result = json.loads(self.read(API+'/download?'+q, 64*1024))
        except (ValueError, UnicodeError):
            raise DiskSourceProblem('Диск не вернул адрес исходного файла.') from None
        need(isinstance(result, dict) and isinstance(result.get('href'), str), 'Адрес исходника отсутствует.')
        raw = self.read(result['href'], MAX_FILE, download=True)
        need(len(raw) == size and hashlib.sha256(raw).hexdigest() == sha, 'Файл изменился после проверки каталога. Проверьте Диск заново.')
        return raw

def catalog(client, url, *, coverage=None):
    coverage = {} if coverage is None else coverage
    coverage.update(allowed_roots=sorted(ROLES | {'Общие по проекту'}), scanned_roots=[], not_scanned_roots=[])
    found, queue, seen = [], ['/'], set()
    root_name, root_role = None, None
    while queue:
        path, offset = queue.pop(0), 0
        while True:
            value = client.metadata(url, path, offset)
            need(value.get('type') == 'dir', 'Ссылка должна вести на папку проекта или раздел роли.')
            if path == '/':
                if offset == 0:
                    root_name = value.get('name')
                    need(root_name is None or isinstance(root_name, str) and len(root_name) <= 240
                         and not any(c in root_name for c in '/\\\x00'), 'Название корневой папки не подтверждено.')
                    need(root_name not in EXCLUDED_ROOTS,
                         'Этот раздел не просматривается. Укажите папку проекта, Юриста, Экономиста или Сметчика.')
                    root_role = root_name if root_name in ROLES | {'Общие по проекту'} else None
                    coverage.update(source_kind='role' if root_role else 'project', root_role=root_role)
                    if root_role:
                        coverage['scanned_roots'].append(root_role)
                else:
                    need(value.get('name') == root_name,
                         'Корневая папка изменилась во время чтения. Повторите проверку.')
            embedded = value.get('_embedded') or {}
            items, total = embedded.get('items'), embedded.get('total')
            need(isinstance(items, list) and type(total) is int and 0 <= total <= 2000, 'Состав папки не подтверждён.')
            for item in items:
                need(isinstance(item, dict), 'Состав папки не подтверждён.')
                name = item.get('name')
                need(isinstance(name, str) and name not in {'.','..'} and not any(c in name for c in '/\\\x00') and len(name) <= 240, 'В каталоге недопустимое имя.')
                child = path.rstrip('/')+'/'+name
                need(child not in seen, 'Каталог изменился во время чтения. Повторите проверку.')
                seen.add(child)
                if path == '/' and not root_role:
                    if name not in ROLES | {'Общие по проекту'}:
                        coverage['not_scanned_roots'].append(name)
                        continue
                    if item.get('type')=='dir':
                        coverage['scanned_roots'].append(name)
                if item.get('type') == 'dir':
                    classified = '/'+root_role+child if root_role else child
                    need(len(PurePosixPath(classified).parts) <= 6, 'Вложенность слишком велика. Используйте Роль / Контрагент / Договор / Тип.')
                    queue.append(child)
                elif item.get('type') == 'file':
                    need(len(found) < 500, 'В папке слишком много файлов для одной проверки.')
                    # The provider path stays public-root-relative. Only classification
                    # gains the role observed in metadata for a direct-role share.
                    found.append(dict(path=child, classification_path='/'+root_role+child if root_role else child,
                        filename=name, sha256=item.get('sha256'), bytes=item.get('size'), modified=item.get('modified')))
                else:
                    raise DiskSourceProblem('Тип элемента каталога не подтверждён.')
            offset += len(items)
            if offset >= total:
                break
            need(bool(items), 'Диск вернул неполную страницу каталога.')
    coverage['scanned_roots'].sort()
    coverage['not_scanned_roots'].sort()
    coverage['scanned_files']=len(found)
    coverage['not_scanned_file_count']=None
    return found

def folder(project):
    ns.assert_namespace(project)
    root = ns.project_root(project)
    need(root.is_dir(), 'Выберите существующий проект Монитора.')
    path = root/'.contract_disk_sources'
    need(not path.is_symlink(), 'Хранилище исходников Диска требует проверки.')
    path.mkdir(mode=0o700, exist_ok=True)
    for name in ('catalogs','stages','bytes'):
        child = path/name
        need(not child.is_symlink(), 'Хранилище исходников Диска требует проверки.')
        child.mkdir(mode=0o700, exist_ok=True)
    return path

def load(path):
    raw = ns.read_bytes(path, MAX_JSON)
    need(raw is not None, 'Сохранённая проверка не найдена. Проверьте каталог заново.')
    try:
        value = json.loads(raw)
    except (ValueError, UnicodeError):
        raise DiskSourceProblem('Сохранённая проверка не прочитана.') from None
    need(isinstance(value, dict), 'Сохранённая проверка не подтверждена.')
    return value

def save(path, value, *, raw=False):
    need(not path.is_symlink(), 'Ссылка вместо сохранённого источника; операция остановлена.')
    data = value if raw else ns.canonical(value)
    if raw:
        need(len(data) <= MAX_FILE, 'Подготовленный исходник превышает допустимый размер.')
        existing = list(path.parent.glob('*.bin'))
        need(len(existing) <= 512 and sum(item.lstat().st_size for item in existing) + (0 if path.exists() else len(data)) <= 256*1024*1024,
             'Хранилище подготовленных исходников заполнено. Принятые источники сохранены; обратитесь к администратору.')
    else:
        need(len(data) <= MAX_JSON, 'Проверка содержит слишком много данных.')
        if path.parent.name in {'catalogs','stages'} and not path.exists():
            need(len(list(path.parent.glob('*.json'))) < 128,
                 'Достигнут предел сохранённых проверок. Принятые источники сохранены; обратитесь к администратору.')
    fd, temporary = tempfile.mkstemp(prefix='.disk-', dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)

def rows(project, cut):
    import developaid_monitor_contracts as contracts
    register = contracts.build(project, cut, include_history=False)
    selected = {}
    # Until the adapter uses the native operational admission, an active role
    # selection cannot be bypassed by addressing one of its original raw rows.
    for event in ns.load(project)['active']:
        if event.get('action') != 'correct_sources':
            continue
        payload = event.get('payload') or {}
        frame = {'event_id': event['event_id'], 'roles': payload.get('roles'),
                 'members': payload.get('members')}
        for member in payload.get('members') or []:
            selected[member['raw_id']] = frame
    return [{**row, '_disk_source_correction': selected[row['id']]} if row['id'] in selected else row
            for row in contracts.raw_rows(register)]

def row_guard(row):
    return ns.digest({key: row.get(key) for key in ('id','contractor','customer','contract','contract_date','document_source_ids','source_correction','logical_contract_id','_disk_source_correction','_disk_operational','_disk_native_owner','_disk_execution_owner','_disk_review_reason')})

def party_folder(value):
    import developaid_monitor_contracts as contracts
    words = contracts._party_norm(value).split()
    forms = {short for _, short in contracts._LEGAL_FORMS}
    return ' '.join(words[1:] if words and words[0] in forms else words)

def match_rows(loc, candidates, *, spreadsheet_hint=False, legal_pdf_hint=False):
    import developaid_monitor_contracts as contracts
    # Folder aliases are hints only. Multiple legal identities remain ambiguous;
    # preflight later checks the exact legal form and requisites inside the file.
    party = [row for row in candidates
             if party_folder(row.get('contractor')) == party_folder(loc['party'])]
    exact = [row for row in party if
             contract_folder(contracts._contract_number(row.get('contract'))).upper() == label(loc['contract']).upper()]
    if (legal_pdf_hint and loc.get('role') == 'Юрист' and loc.get('kind') == LEGAL_DOCUMENTS
            and loc.get('layout') == 'current'):
        # A slash cannot occur inside a folder name. Require identical remaining
        # punctuation and reject collisions, including an exact hyphenated ID.
        return [row for row in party if row in exact or
                label(contracts._contract_number(row.get('contract'))).replace('/', '-').upper()
                == label(loc['contract']).upper()]
    if exact or not spreadsheet_hint or loc['role'] not in ACT_ROLES:
        return exact
    # A folder is only a way to find candidates for native content checks.
    # Preserve the ordered tokens: 12/3 is not 123. Never alter legal identity.
    def tokens(value):
        parts = [part for part in re.split(r'[/_.\-\s]+', label(value).casefold()) if part]
        return parts if all(part.isalnum() for part in parts) else []
    wanted = tokens(loc['contract'])
    return [row for row in party if wanted and tokens(contracts._contract_number(row.get('contract'))) == wanted]


def native_hashes(project):
    """Retained file metadata only; never warms old PDF readers or restores removals."""
    import developaid_monitor_ledgers as ledgers
    result = {'project': project, 'documents': {}, 'ks6': {}, 'origins': {}}
    docs = ns.project_root(project)/'contract_documents'
    budget, count = 0, 0
    if docs.exists():
        need(not docs.is_symlink(), 'Хранилище документов требует проверки.')
        for card in docs.iterdir():
            if not HASH.fullmatch(card.name):
                continue
            need(card.is_dir() and not card.is_symlink(), 'Хранилище документов требует проверки.')
            count += 1
            need(count <= 500, 'Слишком много карточек для одной проверки источников.')
            hashes = set()
            for path in (path for path in card.iterdir() if path.suffix in {'.pdf', '.xls', '.xlsx'}):
                need(HASH.fullmatch(path.stem) and not path.is_symlink(), 'Исходник документа требует проверки.')
                need(len(hashes) < 500, 'Слишком много исходников в одной карточке.')
                if (card/(path.stem+'.json')).is_file():
                    hashes.add(path.stem)
            result['documents'][card.name] = hashes
    snapshots = ledgers.list_snapshots(project, include_removed=True)
    need(len(snapshots) <= 128, 'Слишком много снимков для одной проверки источников.')
    for snapshot in snapshots:
        path = ledgers._root(project)/(snapshot['snapshot_id']+'.json')
        raw = ns.read_bytes(path, ledgers.MAX_PARSED_BYTES)
        need(raw is not None, 'Сохранённый архив не прочитан.')
        budget += len(raw)
        need(budget <= 64*1024*1024, 'История исходников слишком велика для одной проверки.')
        parsed = json.loads(raw)
        scopes = {}
        for ledger in parsed.get('ledgers') or []:
            scopes.setdefault(ledger.get('file_sha256'), set()).add(legal_identity(ledger))
        for summary in parsed.get('summary_contracts') or []:
            scopes.setdefault(summary.get('file_sha256'), set()).add('project')
        for source in parsed.get('files') or []:
            sha = source.get('sha256')
            if isinstance(sha, str) and HASH.fullmatch(sha):
                result['ks6'].setdefault(sha, set()).update(scopes.get(sha, set()))
                result['origins'].setdefault(sha, []).append((snapshot['snapshot_id'], source['filename']))
    return result

def native_owner(row, *, execution=False):
    return (row.get('_disk_execution_owner' if execution else '_disk_native_owner') or row) if row else row


def act_owner(owner, execution):
    """Keep the document owner. A work label outside quotes is not a legal name."""
    if not owner or not execution:
        return owner
    match = re.fullmatch(r'(ООО (?:«[^«»]{1,120}»|"[^"]{1,120}")) \((?:грунт|монолит)\)',
                         str(owner.get('contractor') or ''), re.I)
    if not match or not ns.day(owner.get('contract_date')) or not owner.get('contract') or not owner.get('customer'):
        return owner
    candidate = dict(owner, contractor=match[1])
    return candidate if legal_identity(candidate) == legal_identity(execution) else owner


def document_row(entry, row):
    owner = native_owner(row)
    locations = entry.get('locations')
    if (row.get('_disk_operational') and locations and
            all(location_purpose(loc) == 'ks2_pdf' for loc in locations)):
        return act_owner(owner, row.get('_disk_execution_owner'))
    return owner


def native_family(project, row):
    import developaid_contract_files as files
    return files.source_family(project, native_owner(row))


def capture_source_guard(project, row, *, pdf):
    import developaid_monitor_ledgers as ledgers
    with ns.locked(project):
        if pdf:
            import developaid_contract_files as files
            import developaid_contract_identity as identity
            row = native_owner(row)
            family = files.source_family(project, row)
            with identity._binding_locks(project, family, correction=True):
                return files.source_preservation_guard(project, row)
        root = ledgers._root(project, create=True)
        with ledgers._lock(root):
            return {'archive_revision': ledgers.snapshot_inventory(project)['revision']}


def legal_identity(row):
    import developaid_monitor_contracts as contracts
    return ns.digest(dict(customer=contracts._party_norm(row.get('customer')),
                          party=contracts._party_norm(row.get('contractor')),
                          contract=contracts._contract_number(row.get('contract')),
                          contract_date=row.get('contract_date')))

def known(entry, hashes):
    sha, project = entry['sha256'], hashes['project']
    if entry['family'] in ('pdf', 'act_book', 'ks2'):
        family = entry.get('source_family') or [entry.get('contract_id')]
        owner = next((member for member in family if sha in hashes['documents'].get(member, set())), None)
        if owner is None:
            return False
        card = ns.project_root(project)/'contract_documents'/owner
        record = ns.read_bytes(card/(sha+'.json'), 16*1024*1024)
        need(record, 'Сохранённая карточка исходника отсутствует.')
        record = ns.strict_json(record)
        import developaid_contract_files as files
        suffix = files.original_suffix(record)
        need(suffix == '.pdf' if entry['family'] == 'pdf' else suffix in {'.xls', '.xlsx'},
             'Формат сохранённого исходника не совпал с проверкой.')
        raw = ns.read_bytes(card/(sha+suffix), MAX_FILE)
        need(raw and hashlib.sha256(raw).hexdigest() == sha and record.get('sha256') == sha,
             ('Сохранённый PDF' if suffix == '.pdf' else 'Сохранённый исходник')
             + ' не совпал с его отпечатком. Проверьте исходник карточки.')
        if pdf_role_reason(entry, record):
            return False
        return True
    if entry['identity'] not in hashes['ks6'].get(sha, set()):
        return False
    import developaid_monitor_ledgers as ledgers
    for snapshot_id, filename in hashes['origins'].get(sha, []):
        original = ns.read_bytes(ledgers._root(project)/(snapshot_id+'.zip'), MAX_FILE)
        need(original and hashlib.sha256(original).hexdigest() == snapshot_id[11:],
             'Сохранённый архив не совпал с отпечатком. Проверьте исходник снимка.')
        for member, raw in ledgers._zip_members(original):
            if member == filename and hashlib.sha256(raw).hexdigest() == sha:
                return True
    raise DiskSourceProblem('Сохранённая ведомость не найдена в исходном архиве.')


def scope_notice(scope):
    scanned = ', '.join(scope.get('scanned_roots') or []) or 'не найдены'
    text = 'Проверены только найденные разделы: '+scanned+'.'
    if scope.get('source_kind') == 'role':
        text += ' По этой ссылке открыт отдельный раздел. Остальные разделы проекта не проверялись.'
    omitted = scope.get('not_scanned_roots') or []
    if omitted:
        text += ' Не просмотрены: '+', '.join(omitted)+'. Содержимое этих разделов, включая прежние папки ГПР, не проверялось; число файлов в них неизвестно.'
    return text


def _ks_history(root, project):
    path = root/'ks6_history.json'
    if not path.exists():
        return []
    value = load(path)
    need(value.get('project') == ns.project_scope(project) and isinstance(value.get('events'), list),
         'Журнал проверок КС-6а недоступен.')
    return value['events']


def _ks_record(project, revision, entries, *, selection=None):
    """Diagnostic only. Never feed an earlier decision back into eligibility."""
    try:
        with ns.locked(project):
            root = folder(project)
            view = load(root/'catalogs'/(revision+'.json'))
            need(ns.digest(view) == revision and view.get('project_scope') == ns.project_scope(project),
                 'Каталог проверки КС-6а изменился.')
            books = [e for e in view['entries'] if e.get('family') == 'ks6']
            results = {e['id']: e for e in entries}
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            added = []
            for book in books:
                item = results.get(book['id'])
                if item is None:
                    if selection is None or book['id'] in selection or book['status'] not in ('new','changed'):
                        continue
                    item = {'status': 'not_selected'}
                added.append(dict(at=now, source=ns.digest(view['source']), revision=revision,
                                  id=book['id'], status=item['status'],
                                  reason=str(item.get('reason') or '')[:240] if item['status']=='review' else '',
                                  snapshot_id=item.get('snapshot_id')))
            if added:
                events = (_ks_history(root, project) + added)[-1000:]
                save(root/'ks6_history.json', dict(project=ns.project_scope(project), events=events))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def _ks_recent(root, project, source, entries):
    try:
        source_id = ns.digest(source)
        by_id = {}
        for event in reversed(_ks_history(root, project)):
            if event['source'] == source_id:
                recent = by_id.setdefault(event['id'], [])
                if len(recent) < 3:
                    recent.append({key:event[key] for key in ('at','status','reason','snapshot_id')})
        for entry in entries:
            if entry['family'] == 'ks6' and entry['id'] in by_id:
                entry['ks_history'] = by_id[entry['id']]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


def scan(project, source, cut, *, client=None, row_provider=None):
    source = source_url(source)
    coverage = {}
    candidates, files = (row_provider or rows)(project, cut), catalog(client or Client(), source,coverage=coverage)
    return classify(project, source, cut, candidates, files, coverage, manual=True)


def classify(project, source, cut, candidates, files, coverage, *, manual=False):
    hashes = native_hashes(project)
    with ns.locked(project):
        root = folder(project)
        previous = load(root/'latest.json') if (root/'latest.json').exists() else {}
        old = {x['path']: x['sha256'] for x in previous.get('locations') or [] if previous.get('source') == source}
        grouped, issues = {}, []
        for item in files:
            loc = location(item.get('classification_path', item['path']))
            reason = ('Нужен путь Юрист / Контрагент / Договор / Файл либо Экономист или Сметчик / Контрагент / Договор / КС-2 или КС-6а / Файл.' if not loc else
                      'Контрольная сумма или допустимый размер файла не подтверждены.' if not isinstance(item['sha256'], str) or not HASH.fullmatch(item['sha256']) or type(item['bytes']) is not int or not 0 < item['bytes'] <= MAX_FILE else '')
            if reason:
                issues.append({**item, 'status': 'review', 'reason': reason})
                continue
            purpose = location_purpose(loc)
            if not purpose:
                issues.append({**item, 'status':'review', 'reason':
                    'Договор, допники, РДС, ГПР и приложения хранятся у Юриста; КС-2 и КС-6 — у Экономиста или Сметчика. Файл не принят из папки другого назначения.'})
                continue
            common = loc['kind'] == COMMON
            suffix = PurePosixPath(item['filename']).suffix.lower()
            family = ('ks6' if purpose in {'ks6_book','summary_book'} and suffix in {'.xls','.xlsx','.xlsm'} else
                      'act_book' if purpose == 'ks2_pdf' and suffix == '.xlsx'
                      and re.match(r'^КС[\s‐‑–—-]*2(?![0-9])', item['filename'], re.I) else
                      'ks2' if purpose == 'ks2_pdf' and suffix in {'.xls','.xlsx'} else
                      'pdf' if purpose in {'legal_pdf','ks2_pdf'} and suffix == '.pdf' else '')
            matches = [] if common else match_rows(loc, candidates,
                spreadsheet_hint=family in {'ks2', 'act_book', 'ks6'}, legal_pdf_hint=family == 'pdf')
            row = matches[0] if len(matches) == 1 else None
            scope = 'project' if common else row['id'] if row else ns.digest(dict(party=loc['party'], contract=loc['contract']))
            identifier = ns.digest(dict(scope=scope, sha256=item['sha256']))
            entry = grouped.setdefault(identifier, dict(id=identifier, sha256=item['sha256'], bytes=item['bytes'], filename=item['filename'], family=family,
                locations=[], kinds=[], status='new', contract_id=row and row['id'], row_guard=row and row_guard(row), scope=scope, source_family=native_family(project,row) if row else [], identity='project' if common else legal_identity(native_owner(row,execution=True)) if row else None, native_context=row.get('_disk_operational') if row else None))
            entry['locations'].append({**loc, 'path':item['path']})
            if loc['kind'] not in entry['kinds']:
                entry['kinds'].append(loc['kind'])
            if not family:
                entry.update(status='review', reason='Excel-приложение сохранено на Диске, но его приём как РДС или ГПР пока не поддерживается. Это не КС-6; нужен отдельный поддерживаемый разбор.' if purpose=='legal_pdf' and suffix in {'.xls','.xlsx','.xlsm'} else
                    'Для договора, допников и приложений нужен PDF; для КС-2 — PDF, XLS или XLSX; для КС-6 и общей сводной — XLS, XLSX либо XLSM.')
            elif not common and row is None:
                entry.update(status='review', reason='Договор не найден однозначно. Сверьте реквизиты или сначала создайте карточку через приём исходного PDF.')
            elif family == 'ks6' and entry['sha256'] in hashes['ks6'] and not known(entry, hashes):
                entry.update(status='review', reason='Этот исходник уже сохранён с другой или неподтверждённой принадлежностью. Сверьте реквизиты.')
            elif row and row.get('_disk_review_reason'):
                entry.update(status='review', reason=row['_disk_review_reason'])
            elif row and row.get('_disk_source_correction'):
                entry.update(status='review', reason='Для договора подтверждён выбор источников. Обновление требует штатного операционного допуска из карточки договора; автоматическая привязка к исходной карточке запрещена.')
            elif known(entry, hashes):
                entry['status'] = 'already'
            elif old.get(item['path']) and old[item['path']] != item['sha256']:
                entry['status'] = 'changed'
        entries, by_sha = list(grouped.values()), {}
        for entry in entries:
            by_sha.setdefault(entry['sha256'], set()).add(entry['scope'])
        for entry in entries:
            if len(by_sha[entry['sha256']]) > 1:
                entry.update(status='review', reason='Одинаковый файл лежит у разных договоров. Принадлежность нужно сверить.')
        body = dict(schema=SCHEMA, project_scope=ns.project_scope(project), source=source, cut=cut, scope=coverage, entries=entries, issues=issues)
        revision = ns.digest(body)
        save(root/'catalogs'/(revision+'.json'), body)
        if manual:
            save(root/'latest.json', dict(source=source, revision=revision, locations=files))
        history_ok = not manual or _ks_recent(root, project, source, entries)
        return dict(revision=revision, scope=coverage, scope_notice=scope_notice(coverage), checked_at=dt.datetime.now(dt.timezone.utc).isoformat(), entries=entries, issues=issues,
                    missing_previous_files=[p for p in old if p not in {x['path'] for x in files}],
                    notice='Проверка каталога не меняет Монитор. Исчезнувшие файлы не удаляются из принятых источников.'
                    + ('' if history_ok else ' Журнал проверок КС-6а недоступен.'))

def archive_bytes(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_STORED) as archive:
        for index, (name, raw) in enumerate(files):
            info = zipfile.ZipInfo(str(index+1)+'/'+PurePosixPath(name).name, (1980,1,1,0,0,0))
            archive.writestr(info, raw)
    need(stream.tell() <= MAX_FILE, 'Совокупный ZIP превышает20МБ. Выберите меньше ведомостей.')
    return stream.getvalue()

def _closed_periods(parsed, cut, row):
    """Preview intact source periods. Never create an edited workbook or infer signatures."""
    from developaid_monitor_ledger_lifetime import valid_scope, work_projection
    books = parsed['ledgers']
    if not any(t.get('period_scope') == 'construction_lifetime' for t in books):
        return None
    if not ns.day(cut) or not all(valid_scope(t) for t in books):
        return dict(hold='Сверьте дату среза и состав листов КС-6а.')
    periods = set()
    for book in books:
        projected = work_projection(book, parsed.get('customer_material_blocks', []))
        for item in projected['items']:
            for p in item.get('periods') or []:
                if p.get('invalid_fields'):
                    return dict(hold='Не прочитаны значения периода КС-6а. Сверьте исходные ячейки.')
                if not any(p.get(k) for k in ('quantity', 'material_quantity', 'amount',
                                               'work_amount', 'material_amount')):
                    continue
                start, end = ns.day(p.get('date_start')), ns.day(p.get('date_end'))
                if not start or not end or start > end:
                    return dict(hold='Есть выполнение без корректного периода. Сверьте даты в КС-6а.')
                periods.add((start, end))
    future = sorted(end for _, end in periods if end > cut)
    closed = sorted(end for _, end in periods if end <= cut)
    result = dict(hold=('В книге есть выполнение по ' + dt.date.fromisoformat(future[0]).strftime('%d.%m.%Y') + '. Для этого среза выберите предыдущую редакцию без будущего выполнения.')
                  if future else '')
    if len(books) != 1 or not closed:
        return result
    book = work_projection(books[0], parsed.get('customer_material_blocks', []))
    if not book.get('financial_source_complete'):
        return result
    from developaid_contract_execution_books import _summary
    summary = _summary(book, closed[-1])
    if summary['completed'] is None:
        return result
    result.update(through=closed[-1], amount=round(summary['completed'], 2))
    prior = row.get('summary_progress') or {}
    previous = prior.get('completed')
    if (prior.get('origin') == 'closing_summary_statement' and previous is not None
            and ns.day(row.get('summary_source_date')) and row['summary_source_date'] <= cut
            and row['summary_source_date'] <= closed[-1]):
        result['same_basis'] = (summary['completed_basis'] in ('with_vat', 'without_vat')
                                and prior.get('completed_amount_basis') == summary['completed_basis'])
        result.update(previous_date=row['summary_source_date'], previous=previous)
        if result['same_basis']:
            result['difference'] = round(result['amount'] - previous, 2)
    return result


# The native writer re-reads each original under the source lock. Give that
# validation the request's effective date without changing the commit protocol.
_apply_limit = ContextVar('ks6_apply_limit', default=None)


def check_ks6(entry, raw, row, *, cut=None, preview_row=None):
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    parsed = ledgers.parse_archive(archive_bytes([(entry['filename'],raw)]), 'Проверка.zip')
    common = COMMON in entry['kinds']
    if common:
        need(bool(parsed.get('summary_contracts')) and not parsed.get('ledgers'), 'В общей папке нужна сводная по закрытию, без ведомостей отдельных договоров.')
    else:
        need(row and ns.day(row.get('contract_date')), 'Дата договора не подтверждена в карточке. Уточните реквизиты перед приёмом с Диска.')
        need(bool(parsed.get('ledgers')) and not parsed.get('summary_contracts'), 'Книга должна содержать КС-6а одного договора. Сводную положите в общую папку проекта.')
        for ledger in parsed['ledgers']:
            need(contracts._party_norm(ledger.get('contractor')) == contracts._party_norm(row.get('contractor')) and
                 contracts._contract_number(ledger.get('contract')) == contracts._contract_number(row.get('contract')) and
                 bool(ledger.get('customer')) and contracts._party_norm(ledger.get('customer')) == contracts._party_norm(row.get('customer')) and
                 ledger.get('contract_date') == row.get('contract_date'),
                 'Реквизиты внутри КС-6а не совпадают с договором. Имя папки не подтверждает принадлежность файла.')
    checking_commit = cut is None
    limit = _apply_limit.get() if checking_commit else cut
    preview = None if common else _closed_periods(parsed, limit, preview_row or row)
    if checking_commit and preview:
        need(not preview.get('hold'), preview.get('hold'))
    return dict(kind='ks6', **({'period_preview': preview} if preview else {}), files=parsed['files'], ledgers=len(parsed['ledgers']), summary_contracts=len(parsed['summary_contracts']))


def check_ks2(entry, raw, row):
    import developaid_contract_spreadsheet_acts as spreadsheet_acts
    record = spreadsheet_acts.document(entry['filename'], raw)
    spreadsheet_acts.require_identity(record, row)
    act = record['act']
    need(bool(act.get('positions')) and not act.get('unread_positions'),
         'В книге КС-2 есть непрочитанные позиции или не найдены объёмы. Сверьте исходные ячейки.')
    need(not any((position.get('source') or {}).get('uncached_formulas') for position in act['positions']),
         'В позициях КС-2 есть формулы без сохранённого результата. Откройте и сохраните книгу в Excel.')
    need(all(act.get(key) is not None for key in ('number','date','start','finish','total')),
         'В книге КС-2 не подтверждены номер, дата, отчётный период или итог акта.')
    return dict(kind='ks2', acts=1, positions=len(act['positions']),
                document=record, financial_acceptance=False)

def _stacked_act_roles(page, proofs, *, portrait=False):
    """Match the two centred, two-line titles against the first-page role cells."""
    words = page.get_text('words')
    for role, proof in proofs.items():
        labels = [w for w in words if w[4].casefold() == proof['role_cell'].casefold()]
        if len(labels) != 1:
            return None
        label = labels[0]
        height = label[3]-label[1]
        if height <= 0:
            return None
        same_row = [w for w in words if abs(w[1]-label[1]) < height and w != label]
        # Only the person's name and initials may follow in the far right column.
        right = sorted((w for w in same_row if w[0] >= page.rect.width*.75), key=lambda w: w[0])
        if right and not re.fullmatch(r'[А-ЯЁ][а-яё-]+ (?:[А-ЯЁ]\. ?){2}', ' '.join(w[4] for w in right)):
            return None
        band = [w for w in same_row if w[0] < page.rect.width*.75]
        if any(w[0] <= label[2] for w in band):
            return None
        if portrait and band and all(abs(w[1]-label[1]) < height*.15 for w in band):
            line = ' '.join(w[4] for w in sorted(band, key=lambda w: w[0]))
            repeated = proof['quote'].replace('«', '"').replace('»', '"')
            if line not in ('Директор '+repeated, 'Генеральный директор '+repeated):
                return None
            proof.update(repeated_page=page.number+1, repeated_quote=repeated,
                         repeated_title=line[:-len(repeated)].strip())
            continue
        title = sorted((w for w in band if w[1] < label[1]), key=lambda w: w[0])
        name = sorted((w for w in band if w[1] > label[1]), key=lambda w: w[0])
        if not title or not name or len(title)+len(name) != len(band):
            return None
        if any(not .35 < abs(w[1]-label[1])/height < .8 for w in band):
            return None
        if abs(title[0][0]+title[-1][2]-name[0][0]-name[-1][2]) > 4:
            return None
        position = ' '.join(w[4] for w in title)
        repeated = ' '.join(w[4] for w in name)
        if (position.casefold() not in {'директор', 'генеральный директор'}
                or repeated != proof['quote'].replace('«', '"').replace('»', '"')):
            return None
        proof.update(repeated_page=page.number+1, repeated_quote=repeated, repeated_title=position)
    return proofs


def _act_party_cells(document, row):
    """Act with separate role cells, repeated beside the signature lines."""
    import developaid_monitor_contracts as contracts
    import developaid_contract_pdf_intake as intake
    end = document[-1]
    portrait = 2 <= len(document) <= 4 and all(p.rect.height > p.rect.width for p in document)
    if portrait:
        # Some print templates leave a final sheet containing only a page counter.
        if (len(document) > 2 and
                re.fullmatch(rf'Страница\s+{len(document)}\s+из\s+{len(document)}', end.get_text().strip())
                and not end.get_images() and not end.get_drawings() and not end.first_annot):
            end = document[-2]
        if any(re.search(r'подрядчик:|\bООО\b', document[i].get_text(), re.I)
               for i in range(1, end.number)):
            return None
    if ((len(document) not in (1, 2) and not portrait) or contracts._party_norm(row.get('customer')) ==
            contracts._party_norm(row.get('contractor'))):
        return None
    wide = len(document) == 2 and all(page.rect.width > page.rect.height for page in document) and any(
        b[4].strip().casefold().startswith('генподрядчик: ') for b in document[1].get_text('blocks'))
    quotes = str.maketrans({'«': '"', '»': '"'})
    gap = 45 if wide else 32 if portrait else 6
    proofs = {}
    adjacent_header = True
    for index, page in enumerate((document[0], end)):
        if index and (wide or portrait):
            stacked = _stacked_act_roles(page, {k:dict(v) for k,v in proofs.items()}, portrait=portrait)
            if stacked or wide or len(document) != 2 or not adjacent_header:
                return stacked
            # Preserve the original two-page adjacent-cell template.
            gap = 6
        blocks = [b for b in page.get_text('blocks') if b[6] == 0]
        for role, label in (('customer', 'Генподрядчик:'), ('contractor', 'Подрядчик:')):
            labels = [b for b in blocks if b[4].strip().casefold() == label.casefold()]
            if len(document) == 1:
                labels.sort(key=lambda b: b[1])
                if len(labels) != 2 or labels[0][3] >= page.rect.height/2 or labels[1][1] <= page.rect.height/2:
                    return None
                cell = labels[index]
            elif len(labels) == 1:
                cell = labels[0]
            else:
                return None
            band = [b for b in blocks if b != cell and b[1] < cell[3] and b[3] > cell[1]]
            adjacent = [b for b in band if b[0] <= cell[2]+gap]
            if any(intake._quoted_parties(b[4]) for b in band if b not in adjacent):
                return None
            if len(adjacent) != 1:
                return None
            other = adjacent[0]
            if not index and other[0]-cell[2] > 6:
                adjacent_header = False
            edge = 1 if index else 3
            if not (0 <= other[0]-cell[2] <= gap and abs(other[edge]-cell[edge]) < 1):
                return None
            line = other[4].splitlines()[0].strip()
            prefix = r'(?:Генеральный директор|Директор) ' if index else ''
            suffix = r'$' if index else r', (?:[0-9]{6}, |ИНН [0-9]{10} КПП [0-9]{9}\b)'
            match = re.match(prefix+r'(ООО (?:«[^«»]{1,120}»|"[^"]{1,120}"))' +suffix, line, re.I)
            named = contracts._party_norm(row.get(role))
            if (not match or not named or intake._quoted_parties(other[4]) != {named}
                    or contracts._party_norm(match[1]) != named):
                return None
            if not index:
                proofs[role] = dict(name=row[role], designation=label[:-1].lower(), page=1,
                                    quote=match[1], role_cell=cell[4].strip(), basis='act_cells')
            else:
                if proofs[role]['quote'].translate(quotes) != match[1].translate(quotes):
                    return None
                proofs[role].update(repeated_page=len(document), repeated_quote=line)
    return proofs


def _signature_rows(document, row):
    from developaid_monitor_contracts import _party_norm
    page = document[-1]
    expected = [_party_norm(row.get(role)) for role in ('customer', 'contractor')]
    if not all(expected) or expected[0] == expected[1]:
        return None
    company = r'ООО "[^"\n]{1,120}"'
    for sheet in document:
        blocks = [b[4].strip() for b in sheet.get_text('blocks') if b[6] == 0]
        for marker, name in zip(('УТВЕРЖДЕНО', 'ОТПРАВЛЕНО'), expected):
            found = [b for b in blocks if b.startswith(marker)]
            match = re.match(marker + r'\s+(' + company + r'),', found[0]) if len(found) == 1 else None
            if not match or _party_norm(match[1]) != name:
                return None
    lines = [(b, ' '.join(word for word in text.split()))
             for block in page.get_text('dict', flags=0)['blocks'] for line in block.get('lines', [])
             for b, text in [(line['bbox'], ''.join(span['text'] for span in line['spans']))] if text.strip()]
    return expected, company, lines


def _compact_signature_cells(document, row, annex):
    """Two role labels immediately over aligned legal names, with EDI on every page."""
    from developaid_monitor_contracts import _party_norm
    if len(document) != (3 if annex else 2) or any(
            page.rotation or (page.rect.width > page.rect.height) != annex for page in document):
        return None
    checked = _signature_rows(document, row)
    if not checked:
        return None
    expected, _, lines = checked
    heads = sorted((b, text) for b, text in lines
                   if text.upper().rstrip(':') in ('ГЕНПОДРЯДЧИК', 'ПОДРЯДЧИК'))
    labels = ('ГЕНПОДРЯДЧИК', 'ПОДРЯДЧИК') if annex else ('Генподрядчик:', 'Подрядчик:')
    if tuple(text for b, text in heads) != labels:
        return None
    left, right = (b for b, _ in heads)
    page = document[-1]
    if (left[1] < page.rect.height * (0.5 if annex else 0.3)
            or not left[2] < page.rect.width * 0.4 < right[0] or abs(left[1]-right[1]) > 1):
        return None
    band = [(b, text) for b, text in lines if b[3] > left[1] and b[1] < left[1]+24]
    if len(band) != 4:
        return None
    proofs = {}
    for i, role in enumerate(('customer', 'contractor')):
        head, label = heads[i]
        below = [(b, text) for b, text in band if abs(b[0]-head[0]) < 1 and head[3] <= b[1]]
        if len(below) != 1:
            return None
        box, quote = below[0]
        prefix = ('Директор ', 'Генеральный директор ')[i] if annex else ''
        company = quote.removeprefix(prefix)
        if (not quote.startswith(prefix) or box[2] > (page.rect.width if i else right[0])
                or not re.fullmatch(r'ООО (?:"[^"«»]{1,120}"|«[^"«»]{1,120}»)', company)
                or _party_norm(company) != expected[i]):
            return None
        proofs[role] = dict(name=row[role], designation=label.rstrip(':').lower(), page=len(document),
                            quote=quote, role_cell=label, basis='compact_signature_cells')
    return proofs


def _annex_signature_cells(document, row):
    """Two aligned signature columns, corroborated by the EDI text on both sheets."""
    from developaid_monitor_contracts import _party_norm
    if len(document) != 2 or any(p.rotation or p.rect.width <= p.rect.height for p in document):
        return None
    page = document[-1]
    checked = _signature_rows(document, row)
    if not checked:
        return None
    expected, company, lines = checked
    labels = ('ГЕНПОДРЯДЧИК:', 'ПОДРЯДЧИК:')
    heads = sorted((b, text) for b, text in lines if text in labels)
    if len(heads) != 2 or tuple(text for b, text in heads) != labels:
        return None
    left, right = [b for b, text in heads]
    mid = page.rect.width / 2
    if left[1] < page.rect.height / 2 or not left[2] < mid < right[0] or abs(left[1]-right[1]) > 1:
        return None
    band = [(b, text) for b, text in lines if b[3] > left[1] and b[1] < left[1]+40]
    if len(band) != 6:
        return None
    proofs = {}
    for i, (role, title) in enumerate((('customer', 'Директор'), ('contractor', 'Генеральный директор'))):
        head, label = heads[i]
        col = sorted(((b, text) for b, text in band if abs(b[0]-head[0]) < 1), key=lambda x:x[0][1])
        if len(col) != 3 or col[0][1] != label or col[1][1] != title:
            return None
        box, quote = col[2]
        if (not head[3] <= col[1][0][1] < col[1][0][3] <= box[1]
                or any(b[2] > (page.rect.width if i else mid) for b, _ in col)
                or not re.fullmatch(company, quote) or _party_norm(quote) != expected[i]):
            return None
        proofs[role] = dict(name=row[role], designation=label[:-1].lower(), page=2,
                            quote=quote, role_cell=label, basis='annex_signature_cells')
    return proofs


def _multi_page_columns(document, row):
    """Corroborate aligned legal names with both EDI roles on every sheet."""
    from developaid_monitor_contracts import _party_norm
    if len(document) < 4 or any(p.rotation for p in document):
        return None
    checked = _signature_rows(document, row)
    if not checked:
        return None
    expected, _, lines = checked
    labels = ['Генподрядчик:', 'Подрядчик:']
    heads = sorted((b, t) for b, t in lines if t.casefold().rstrip(':') in ('генподрядчик', 'подрядчик'))
    if [t for b, t in heads] != labels:
        return None
    left, right = (b for b, t in heads)
    page = document[-1]
    if (left[1] < page.rect.height * .35 or abs(left[1]-right[1]) > 2
            or not left[2] < page.rect.width * .4 < right[0]):
        return None
    proofs = {}
    offsets = []
    for i, role in enumerate(('customer', 'contractor')):
        head, label = heads[i]
        column = sorted(((b, t) for b, t in lines if abs(b[0]-head[0]) < 1
                         and head[1]+2 < b[1] < head[1]+30), key=lambda x: x[0][1])
        names = [(b, t) for b, t in column if t.startswith('ООО ')]
        if len(names) != 1:
            return None
        box, quote = names[0]
        if (not re.fullmatch(r'ООО (?:"[^"«»]{1,120}"|«[^"«»]{1,120}»)', quote)
                or _party_norm(quote) != expected[i] or box[2] > (page.rect.width if i else right[0])
                or any(t != 'Директор' for b, t in column if b[1] < box[1])
                or not head[3]-1 <= box[1] <= head[1]+21):
            return None
        offsets.append(box[1])
        proofs[role] = dict(name=row[role], designation=label[:-1].lower(), page=len(document),
                            quote=quote, role_cell=label, basis='annex_signature_cells')
    return proofs if abs(offsets[0]-offsets[1]) <= 2 else None


def pdf_party_proofs(raw, row, *, act=False, annex=False, amendment=False):
    """Reuse native explicit party/role clauses; folder hints are not evidence."""
    import pymupdf
    import developaid_contract_pdf_intake as intake
    import developaid_monitor_contracts as contracts
    forms = {full for full, _ in contracts._LEGAL_FORMS} | {short for _, short in contracts._LEGAL_FORMS}
    starts = re.compile(r'(?<![а-я])(?:'+'|'.join(re.escape(x) for x in sorted(forms,key=len,reverse=True))+r')\s*[«“"]',re.I)
    proofs = {}
    with pymupdf.open(stream=raw,filetype='pdf') as document:
        if act:
            cells = _act_party_cells(document, row)
            if cells:
                return cells
        if annex:
            cells = _annex_signature_cells(document, row)
            if cells:
                return cells
        if not act and (annex or amendment):
            cells = _compact_signature_cells(document, row, annex) or _multi_page_columns(document, row)
            if cells:
                return cells
        texts = [page.get_text() for page in document]
    for role in ('customer','contractor'):
        named = contracts._party_norm(row.get(role))
        need(bool(named), 'В карточке не подтверждён состав сторон. Уточните реквизиты перед приёмом с Диска.')
        for page,text in enumerate(texts,1):
            text = ' '.join(text.split())
            matches = list(starts.finditer(text))
            for index, match in enumerate(matches):
                end = matches[index+1].start() if index+1 < len(matches) else len(text)
                # A single expressly quoted legal identity, never a whole-page
                # co-occurrence of two names used as evidence of their roles.
                chunk = text[match.start():end].strip()[:2000]
                if intake._quoted_parties(chunk) != {named}:
                    continue
                for designation in sorted(intake.ROLES[role]):
                    if intake._role_assertion(chunk,designation,named):
                        proof = dict(name=row[role],designation=designation,page=page,quote=chunk)
                        try:
                            intake._quote(proof,texts)
                        except intake.IntakeProblem:
                            continue
                        proofs[role] = proof
                        break
                if role in proofs:
                    break
            if role in proofs:
                break
        need(role in proofs, 'Роль и полное наименование стороны не подтверждены цитатой PDF. Откройте штатный приём документа договора.')
    return proofs

class _MatchingAct(DiskSourceProblem):
    """Same parsed work in another file. Never authorizes a new write."""


def _check_act_number(project, row, act):
    import developaid_contract_files as files
    number = str(act.get('number') or '').strip()
    need(number, 'Не прочитан номер КС-2.')
    matches = []
    for folder in files._folders(project, row['id'], row):
        for path in folder.glob('*.json'):
            if not HASH.fullmatch(path.stem):
                continue
            raw = ns.read_bytes(path, 16*1024*1024)
            need(raw, 'Карточка акта изменилась. Повторите проверку.')
            record = ns.strict_json(raw)
            need(isinstance(record, dict) and (not record.get('act') or isinstance(record['act'],dict)),
                 'Проверьте сохранённую карточку акта.')
            previous = record.get('act') or {}
            if str(previous.get('number') or '').strip().lstrip('0') != number.lstrip('0'):
                continue
            saved = files._preserved_record(folder, path.stem)
            need(saved == record, 'Состав актов изменился. Повторите проверку.')
            matches.append(saved)
    if not matches:
        return
    old = matches[0]
    if (len(matches) == 1 and not old.get('removed_at') and old.get('contract')
            and not files._same_contract(old['contract'], row)
            and act.get('positions') and not act.get('unread_positions')
            and old['act'] == act):
        raise _MatchingAct(f'КС-2 № {number}. Все прочитанные данные акта уже есть в карточке. '
                           'Файл отличается. Повторно объёмы не добавлены.')
    raise DiskSourceProblem(f'КС-2 № {number} уже встречается в карточке. Сверьте редакцию и период вручную.')


def check_document(entry, raw, row, project=None):
    if entry['family'] == 'pdf':
        if project and any(location_purpose(loc) == 'ks2_pdf' for loc in entry.get('locations', [])):
            return check_pdf(entry, raw, row, project)
        return check_pdf(entry, raw, row)
    import developaid_contract_act_xlsx as act_xlsx
    if entry['family'] in ('ks2', 'act_book') and not act_xlsx.has_kc2_sheet(raw, entry['filename']):
        need(entry.get('locations') and all(location_purpose(loc) == 'ks2_pdf' for loc in entry['locations']),
             'Сверьте расположение книги КС-2.')
        proof = check_ks2(entry, raw, row)
        if project:
            _check_act_number(project, row, proof['document']['act'])
        proof.update(document_types=['КС-2'], number=proof['document']['act']['number'])
        return proof
    need(entry['family'] in ('act_book', 'ks2') and entry.get('locations')
         and all(location_purpose(loc) == 'ks2_pdf' for loc in entry['locations']),
         'Сверьте расположение книги КС-2.')
    record = act_xlsx.read(raw, row, entry['filename'], '')
    if project:
        _check_act_number(project, row, record['act'])
    return dict(kind='act_book', document_types=['КС-2'], contract=record['contract'],
                number=record['act']['number'], positions=len(record['act']['positions']),
                notice='Прочитан лист KC2. Подписи не проверены.')


def check_pdf(entry, raw, row, project=None):
    import developaid_contract_files as files
    need(row and ns.day(row.get('contract_date')), 'Дата договора не подтверждена в карточке. Уточните реквизиты перед приёмом с Диска.')
    record = files._record(entry['sha256'], entry['filename'], raw, dt.datetime.now(dt.timezone.utc).isoformat())
    need(not record.get('scan'), 'PDF требует подтверждения реквизитов. Откройте штатный приём документа договора.')
    reason = pdf_role_reason(entry, record)
    need(not reason, reason)
    source_contract = record.get('contract')
    # Manual card upload permits ancillary documents without their own header.
    # Automated folder intake cannot use that exception to assign a source:
    # both requisites must have been parsed from these exact PDF bytes.
    need(isinstance(source_contract, dict)
         and isinstance(source_contract.get('number'), str)
         and bool(source_contract['number'].strip())
         and len(source_contract['number']) <= 80
         and ns.day(source_contract.get('date')) is not None,
         'В PDF не подтверждены номер и дата договора. Имя папки и совпадение сторон не заменяют реквизиты исходника.')
    reason = files._same_contract(source_contract, row)
    need(not reason, reason or 'Принадлежность PDF не подтверждена.')
    if project and record.get('act'):
        _check_act_number(project, row, record['act'])
    parties = (pdf_party_proofs(raw, row, act=True) if record.get('act')
               else pdf_party_proofs(raw, row, annex=True) if record.get('agreement') and any(
                   e.get('annex') and e.get('positions') for e in record.get('estimates') or [])
               else pdf_party_proofs(raw, row, amendment=True) if not record.get('estimates') and
                   (record.get('agreement') or {}).get('number') and ns.day(record['agreement'].get('date'))
               else pdf_party_proofs(raw, row))

    return dict(kind='pdf', **({'number':record['act']['number']} if record.get('act') else {}), document_types=pdf_document_types(record), semantic_basis='native_pdf_content',
                title=record.get('title'), contract=record.get('contract'), parties=parties,
                notice='Тип документа прочитан из PDF. Сохранение не подтверждает подпись, ГПР или финансовый факт.')

def stage(project, revision, item_ids, *, client=None, row_provider=None):
    need(isinstance(revision, str) and HASH.fullmatch(revision), 'Номер проверки каталога неверен.')
    need(isinstance(item_ids,list) and 1 <= len(item_ids) <= 20 and len(set(item_ids)) == len(item_ids), 'Выберите от1 до20 разных файлов.')
    root = folder(project)
    view = load(root/'catalogs'/(revision+'.json'))
    need(view.get('schema') == SCHEMA, 'Проверка выполнена прежней версией. Проверьте каталог заново.')
    need(view.get('project_scope') == ns.project_scope(project) and ns.digest(view) == revision, 'Проверка каталога не подтверждена для этого проекта.')
    entries = {x['id']:x for x in view['entries']}
    need(all(x in entries and entries[x]['status'] in {'new','changed'} for x in item_ids), 'Выбраны отсутствующие или требующие сверки источники.')
    need(sum(entries[x]['bytes'] for x in item_ids) <= MAX_BATCH, 'Одна проверка принимает не больше50МБ исходников.')
    native = {row['id']:row for row in (row_provider or rows)(project,view['cut'])}
    checked, client = [], client or Client()
    for item_id in item_ids:
        entry = dict(entries[item_id])
        row = native.get(entry.get('contract_id'))
        if COMMON not in entry['kinds']:
            if not (row and row_guard(row) == entry['row_guard']):
                entry.update(status='review',reason='Реквизиты договора изменились. Проверьте каталог заново.')
                checked.append(entry)
                continue
        path = root/'bytes'/(entry['sha256']+'.bin')
        raw = ns.read_bytes(path,MAX_FILE) if path.exists() else None
        if raw is None:
            raw = client.download(view['source'],entry['locations'][0]['path'],entry['sha256'],entry['bytes'])
        need(len(raw) == entry['bytes'] and hashlib.sha256(raw).hexdigest() == entry['sha256'], 'Исходник не совпал с проверенным файлом.')
        try:
            if entry['family'] in ('pdf', 'act_book', 'ks2'):
                need(entry.get('source_family') == native_family(project,row), 'Состав исходных карточек изменился. Проверьте каталог заново.')
            before = capture_source_guard(project,row,pdf=entry['family'] in ('pdf', 'act_book', 'ks2'))
            proof = check_document(entry,raw,document_row(entry,row),project) if entry['family'] in ('pdf', 'act_book', 'ks2') else check_ks6(
                entry, raw, native_owner(row, execution=True), cut=view['cut'], preview_row=row)
            after = capture_source_guard(project,row,pdf=entry['family'] in ('pdf', 'act_book', 'ks2'))
            need(before == after, 'Источники изменились во время разбора. Повторите проверку.')
            entry.update(status='ready',proof=proof,source_policy=after)
            if (proof.get('period_preview') or {}).get('hold'):
                entry.update(status='review', reason=proof['period_preview']['hold'])
        except _MatchingAct as exc:
            entry.update(status='matching_act', reason=str(exc))
        except ValueError as exc:
            entry.update(status='review',reason=str(exc))
        with ns.locked(project):
            if not path.exists():
                save(path,raw,raw=True)
        checked.append(entry)
    by_act = {}
    for entry in checked:
        if entry['status'] == 'ready' and entry.get('proof', {}).get('document_types') == ['КС-2']:
            key = (tuple(entry['source_family']), str(entry['proof']['number']).strip().lstrip('0'))
            by_act.setdefault(key, []).append(entry)
    for group in by_act.values():
        if len(group) > 1:
            for entry in group:
                entry.update(status='review',reason='Несколько файлов одного номера КС-2. Сверьте редакцию.')
    # Persist both verified spreadsheet layouts under the established act
    # family before sealing the batch. The UI keeps its original filter.
    staged_entries = [dict(entry, family='act_book') if entry['family'] == 'ks2'
                      else entry for entry in checked]
    body = dict(schema=SCHEMA,project_scope=view['project_scope'],cut=view['cut'],scope=view['scope'],catalog_revision=revision,entries=staged_entries)
    token = ns.digest(body)
    with ns.locked(project):
        save(root/'stages'/(token+'.json'),body)
    counts = {status: sum(entry['status'] == status for entry in checked) for status in ('ready', 'review')}
    notice = (f"Готово к применению: {counts['ready']}. Требуют сверки: {counts['review']}. "
              'Применение обновит Монитор только по проверенным файлам.' if counts['ready'] else
              f"Ни один файл не готов к применению. Требуют сверки: {counts['review']}. "
              'Причины указаны под каждым файлом.')
    repeats = sum(entry['status']=='matching_act' for entry in checked)
    if repeats:
        counts['matching_act'] = repeats
        notice += f' Совпали с актами карточки и пропущены: {repeats}.'
    if any(e['family']=='ks6' for e in checked) and not _ks_record(project, revision, checked, selection=item_ids):
        notice += ' Проверка не записана в журнал КС-6а.'
    return dict(stage_token=token,scope=view['scope'],scope_notice=scope_notice(view['scope']),
                entries=checked,counts=counts,notice=notice)

@after_source_write(project_position=0, project_keyword='project', success=lambda result: False)
def apply(project,stage_token,*,taken_at='',row_provider=None,document_commit=None,book_commit=None):
    need(isinstance(stage_token,str) and HASH.fullmatch(stage_token), 'Номер проверки файлов неверен.')
    import developaid_contract_files as files
    import developaid_monitor_ledgers as ledgers
    with ns.locked(project):
        root = folder(project)
        staged = load(root/'stages'/(stage_token+'.json'))
        need(staged.get('schema') == SCHEMA, 'Проверка выполнена прежней версией. Проверьте исходники заново.')
        need(staged.get('project_scope') == ns.project_scope(project) and ns.digest(staged) == stage_token, 'Проверка исходников не подтверждена для этого проекта.')
        ready = [x for x in staged['entries'] if x['status'] == 'ready']
        need(bool(ready), 'Нет проверенных файлов для применения.')
        current = {row['id']:row for row in (row_provider or rows)(project,staged['cut'])}
        hashes, pending, outcomes = native_hashes(project), [], []
        for entry in ready:
            row = current.get(entry.get('contract_id'))
            need(COMMON in entry['kinds'] or row and row_guard(row) == entry['row_guard'], 'Реквизиты договора изменились. Повторите проверку перед применением.')
            raw = ns.read_bytes(root/'bytes'/(entry['sha256']+'.bin'),MAX_FILE)
            need(raw and len(raw) == entry['bytes'] and hashlib.sha256(raw).hexdigest() == entry['sha256'], 'Проверенный оригинал отсутствует или изменился.')
            if entry['family'] in ('pdf', 'act_book'):
                need(entry.get('source_family') == native_family(project,row), 'Состав исходных карточек изменился. Проверьте каталог заново.')
            if known(entry,hashes):
                outcomes.append(dict(id=entry['id'],status='already',sha256=entry['sha256']))
                continue
            # Validate the entire batch before the first native business write.
            if entry['family'] in ('pdf', 'act_book'):
                check_document(entry,raw,document_row(entry,row),project)
            else:
                check_ks6(entry,raw,native_owner(row,execution=True))
            pending.append((entry,raw,row))
        documents = [(entry,raw,row) for entry,raw,row in pending if entry['family'] in ('pdf', 'act_book')]
        books = [(entry,raw) for entry,raw,_ in pending if entry['family']=='ks6']
        baselines, carried = {}, {}
        for entry,_,_ in documents:
            policy = entry.get('source_policy')
            need(isinstance(policy,dict) and policy.get('family') == entry.get('source_family'),
                 'Проверка состава исходных карточек отсутствует. Проверьте файлы заново.')
            key = tuple(policy['family'])
            need(key not in baselines or baselines[key] == policy,
                 'Источники менялись между проверками файлов. Повторите проверку этой группы.')
            baselines[key] = policy
        archive_policies = [entry.get('source_policy') for entry,_ in books]
        if books:
            need(ns.day(taken_at), 'Укажите дату снимка КС-6а. Дата изменения файла не является датой выполнения.')
            need(all(isinstance(value,dict) and set(value)=={'archive_revision'} for value in archive_policies)
                 and all(value==archive_policies[0] for value in archive_policies),
                 'Состав снимков менялся между проверками. Проверьте ведомости заново.')
            archive = archive_bytes([(entry['filename'],raw) for entry,raw in books])
    # PDF guards share the original archive revision. Commit them before
    # our own optional KS import changes that revision; never rebase a pin
    # onto unrelated current state. Only a native own-write seal may carry
    # the exact same family's metadata to its next source in this batch.
    for entry,raw,row in documents:
        try:
            ns.assert_namespace(project)
            key = tuple(entry['source_policy']['family'])
            policy = carried.get(key, entry['source_policy'])
            if document_commit:
                result = document_commit(project,staged['cut'],row,entry,raw,policy)
            else:
                need(not entry.get('native_context'), 'Операционное обновление требует штатного обработчика карточки.')
                with ns.locked(project):
                    result = files.store(project,native_owner(row),entry['filename'],raw,source_policy=policy)
            if not result.get('already'):
                carried[key] = result['source_policy_guard']
            outcomes.append(dict(id=entry['id'],filename=entry['filename'],status='already' if result.get('already') else 'imported',
                                 sha256=entry['sha256'],contract_id=row['id'],preserved_removed=bool(result.get('preserved_removed'))))
        except (files.ContractFilesProblem,DiskSourceProblem) as exc:
            outcomes.append(dict(id=entry['id'],filename=entry['filename'],status='review',reason=str(exc),sha256=entry['sha256']))
    if books:
        try:
            ns.assert_namespace(project)
            if book_commit:
                snapshot = book_commit(project,staged['cut'],books,taken_at,archive,archive_policies[0])
            else:
                need(not any(entry.get('native_context') for entry,_ in books), 'Операционное обновление требует штатного обработчика карточки.')
                with ns.locked(project):
                    snapshot = ledgers.store_archive(project,archive,taken_at,'Обновление с Диска.zip',source_policy=archive_policies[0])
            outcomes.extend(dict(id=entry['id'],filename=entry['filename'],status='imported',sha256=entry['sha256'],snapshot_id=snapshot['snapshot_id']) for entry,_ in books)
        except (ledgers.LedgerProblem,DiskSourceProblem) as exc:
            outcomes.extend(dict(id=entry['id'],filename=entry['filename'],status='review',reason=str(exc),sha256=entry['sha256']) for entry,_ in books)
    return dict(scope=staged['scope'],scope_notice=scope_notice(staged['scope']),entries=outcomes,review=[x for x in staged['entries'] if x['status'] != 'ready'],
                notice='Обработаны только проверенные источники. Строки со статусом «Требует сверки» не применены. Подпись и редакция ГПР подтверждаются в карточке договора. Прежние версии сохранены.')


def apply_checked(project, stage_token, *, taken_at='', row_provider=None, document_commit=None, book_commit=None):
    """Bind the date to the verified stage, then journal only native outcomes."""
    need(isinstance(stage_token, str) and HASH.fullmatch(stage_token), 'Номер проверки файлов неверен.')
    with ns.locked(project):
        staged = load(folder(project)/'stages'/(stage_token+'.json'))
        need(staged.get('schema') == SCHEMA, 'Проверка выполнена прежней версией. Проверьте исходники заново.')
        need(staged.get('project_scope') == ns.project_scope(project) and ns.digest(staged) == stage_token,
             'Проверка исходников не подтверждена для этого проекта.')
    cut = staged['cut']
    token = _apply_limit.set(min(cut, ns.day(taken_at) or cut))
    try:
        result = apply(project, stage_token, taken_at=taken_at, row_provider=row_provider,
                       document_commit=document_commit, book_commit=book_commit)
    finally:
        _apply_limit.reset(token)
    if any(e['family'] == 'ks6' and e['status'] == 'ready' for e in staged['entries']):
        if not _ks_record(project, staged['catalog_revision'], result['entries']):
            result['notice'] += ' Результат не записан в журнал КС-6а.'
    return result
