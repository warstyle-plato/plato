"""Weekly public metadata discovery with optional native admission of changes."""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import fcntl
import hashlib
import hmac
import math
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import tempfile
import threading
import time

import developaid_contract_disk_source as disk
import developaid_contract_identity_store as ns
import developaid_monitor as monitor
import developaid_disk_metadata_transport as metadata_transport

SCHEMA = 'contract-disk-weekly-v1'
INTERVAL = 7 * 24 * 3600
RETRY = 3600
DEFER = 120
MAX_JSON = 2 * 1024 * 1024
MAX_MANIFESTS = 128
MAX_PENDING = 2000
MAX_CONNECTIONS = 256
MAX_CALLS = 400
MAX_SECONDS = 150
HASH = re.compile(r'[0-9a-f]{64}\Z')
GENERATION = re.compile(r'[0-9a-f]{32}\Z')
ERRORS = {
    'provider': 'Не удалось полностью проверить Диск. Прежний каталог сохранён.',
    'invalid': 'Метаданные Диска неполны или изменились во время обхода. Прежний каталог сохранён.',
    'capacity': 'Достигнут предел сохранённых наблюдений. Просмотрите накопленные изменения; прежние данные сохранены.',
    'storage': 'Хранилище автоматических проверок недоступно. Прежние данные сохранены.',
    'auth': 'Автопроверка приостановлена после изменения доступа. Сохраните настройку с текущим ключом администратора.',
    'interrupted': 'Предыдущая проверка прервалась. Прежний каталог сохранён.',
    'changed': 'Настройка или список наблюдений изменились. Откройте сведения о проверке ещё раз.',
}


class WeeklyProblem(ValueError):
    def __init__(self, code='storage', status=409):
        self.code, self.status = code, status
        super().__init__(ERRORS.get(code, ERRORS['storage']))


class Deferred(Exception):
    pass


def _now(now=None):
    value = time.time() if now is None else now
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise WeeklyProblem('invalid')
    return float(value)


def _stamp(value):
    return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat() if value is not None else None


def authorization_epoch(secret, binding):
    if not isinstance(secret, str) or not secret.strip():
        return None
    return hmac.new(secret.strip().encode(), ns.canonical(['weekly-disk-authorization-v1', binding]), hashlib.sha256).hexdigest()


def _private(path, cap=MAX_JSON):
    if not path.exists():
        if path.is_symlink():
            raise WeeklyProblem()
        return None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > cap
                    or stat.S_IMODE(info.st_mode) != 0o600):
                raise WeeklyProblem()
            raw = source.read(cap+1)
            after = os.fstat(source.fileno())
            if len(raw) != info.st_size or (info.st_ino, info.st_size, info.st_mtime_ns) != (
                    after.st_ino, after.st_size, after.st_mtime_ns):
                raise WeeklyProblem()
        value = ns.strict_json(raw)
        if not isinstance(value, dict):
            raise WeeklyProblem()
        return value
    except (OSError, ns.IdentityProblem):
        raise WeeklyProblem() from None


def _folder(project, *, create=False):
    ns.assert_namespace(project)
    root = ns.project_root(project)
    if not root.is_dir() or root.is_symlink():
        raise WeeklyProblem('storage', 404)
    for child in (root/'.contract_disk_sources', root/'.contract_disk_sources'/'weekly'):
        if create:
            child.mkdir(mode=0o700, exist_ok=True)
        if child.exists() and (child.is_symlink() or not child.is_dir()
                               or stat.S_IMODE(child.stat().st_mode) != 0o700):
            raise WeeklyProblem()
    return root/'.contract_disk_sources'/'weekly'


def _sync(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, value, *, immutable=False):
    raw = ns.canonical(value)
    if len(raw) > MAX_JSON:
        raise WeeklyProblem('capacity')
    if path.is_symlink():
        raise WeeklyProblem()
    if immutable:
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            if _private(path) != value:
                raise WeeklyProblem()
            return
        with os.fdopen(fd, 'wb') as out:
            out.write(raw); out.flush(); os.fsync(out.fileno())
        _sync(path.parent)
        return
    if path.exists():
        _private(path)
    fd, temporary = tempfile.mkstemp(prefix='.weekly-', dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(raw); out.flush(); os.fsync(out.fileno())
        os.replace(temporary, path)
        _sync(path.parent)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _open_lock(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
        os.close(fd)
        raise WeeklyProblem()
    return os.fdopen(fd, 'a+b')


@contextlib.contextmanager
def _locked(project, *, create=False, storage=None):
    with ns.namespace(project):
        if storage is not None and _storage(project) != storage:
            raise Deferred('changed')
        folder = _folder(project, create=create)
        if not folder.exists():
            yield folder
            return
        with _open_lock(folder/'config.lock') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                ns.assert_namespace(project)
                yield folder
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def _storage(project):
    root = ns.project_root(project)
    info = root.stat(follow_symlinks=False)
    return ns.digest([str(root.absolute()), info.st_dev, info.st_ino])


def _binding(project, config):
    return {**({'include_acts': True} if config.get('include_acts') is True else {}),
            **({'include_existing': True} if config.get('include_existing') is True else {}), 'project_scope': ns.project_scope(project), 'storage_scope': _storage(project),
            'source': config['source'], 'generation': config['generation'],
            'source_generation': config['source_generation']}


def _read(folder, project):
    value = _private(folder/'connection.json') if folder.exists() else None
    if value is None:
        return None
    if (value.get('schema') != SCHEMA or value.get('project_scope') != ns.project_scope(project)
            or not isinstance(value.get('config'), dict) or not isinstance(value.get('state'), dict)):
        raise WeeklyProblem('invalid')
    c, s = value['config'], value['state']
    if (type(c.get('enabled')) is not bool or type(c.get('generation')) is not int or c['generation'] < 1
            or not isinstance(c.get('source_generation'), str) or not GENERATION.fullmatch(c['source_generation'])
            or not isinstance(c.get('auth_epoch'), str) or not HASH.fullmatch(c['auth_epoch'])
            or disk.source_url(c.get('source')) != c['source'] or not isinstance(s.get('pending'), dict)
            or len(s['pending']) > MAX_PENDING):
        raise WeeklyProblem('invalid')
    for timestamp in (c.get('enabled_at'), s.get('last_success'), s.get('last_attempt'), s.get('retry_after')):
        if timestamp is not None:
            _now(timestamp)
    if c.get('enabled_at') is None or type(s.get('auth_paused')) is not bool:
        raise WeeklyProblem('invalid')
    if s.get('latest_manifest') is not None and (not isinstance(s['latest_manifest'], str)
                                                or not HASH.fullmatch(s['latest_manifest'])):
        raise WeeklyProblem('invalid')
    for token, observation in s['pending'].items():
        if (not isinstance(token, str) or not HASH.fullmatch(token) or not isinstance(observation, dict)
                or observation.get('observation_id') != token
                or observation.get('kind') not in ('baseline', 'discovered', 'modified', 'missing')
                or not isinstance(observation.get('sha256'), str) or not HASH.fullmatch(observation['sha256'])
                or not isinstance(observation.get('path'), str)):
            raise WeeklyProblem('invalid')
    running = s.get('running')
    if running is not None and (not isinstance(running, dict) or not isinstance(running.get('id'), str)
                                or not GENERATION.fullmatch(running['id'])):
        raise WeeklyProblem('invalid')
    return value


def _revision(bundle):
    return ns.digest(bundle['config']) if bundle else ''


def _pending_revision(bundle):
    return ns.digest({k: {key: v.get(key) for key in ('source_generation', 'path', 'sha256', 'kind')}
                      for k, v in bundle['state']['pending'].items()})


def _auth(bundle, project, epoch):
    if bundle['state'].get('auth_paused'):
        return False
    current = epoch(_binding(project, bundle['config']))
    if not current or not hmac.compare_digest(current, bundle['config']['auth_epoch']):
        bundle['state']['auth_paused'] = True
        bundle['state']['error'] = 'auth'
        bundle['state']['running'] = None
        return False
    return True


def _new_state():
    return {'pending': {}, 'last_success': None, 'last_attempt': None, 'retry_after': None,
            'latest_manifest': None, 'auth_paused': False, 'error': '', 'running': None,
            'baseline': 'none'}


def _due(bundle):
    c, s = bundle['config'], bundle['state']
    if s.get('requested'):
        return s['requested']
    interval = RETRY if any(not x['result'] for x in s.get('intake', {}).values()) else INTERVAL
    due = max(c['enabled_at'], s.get('last_success') or 0) + interval
    deferred = [(x.get('waiting_for_admission') or {}).get('not_before')
                for x in s.get('intake', {}).values()]
    dates = [value for value in deferred if type(value) is int and value > 0]
    return min(due, *dates) if dates else due


def _load_manifest(folder, digest):
    if not isinstance(digest, str) or not HASH.fullmatch(digest):
        raise WeeklyProblem('invalid')
    value = _private(folder/'manifests'/(digest+'.json'))
    if value is None or value.get('schema') != SCHEMA or ns.digest(value) != digest:
        raise WeeklyProblem('invalid')
    return value


def _view(folder, bundle, *, service_ready):
    if bundle is None:
        return {'configured': False, 'source': '', 'enabled': False, 'config_revision': '',
                'service_ready': service_ready, 'pending': [], 'files': [], 'pending_revision': '',
                'last_success_at': None, 'last_attempt_at': None, 'next_check_at': None,
                'scope': None, 'scope_notice': '', 'error': '', 'deferred': '', 'baseline': 'none',
                'running': False, 'status': 'not_configured',
                'notice': 'Первый обход создаёт опись. Результат приёма изменений указан у каждого файла.'}
    c, s = bundle['config'], bundle['state']
    pending = copy.deepcopy(list(s['pending'].values()))
    for event in pending:
        outcome = s.get('intake', {}).get(event['path'])
        if event.get('current') and outcome and outcome['sha256'] == event['sha256']:
            event['intake'] = outcome['result'] or 'Загрузка не завершена. Повтор при следующей проверке.'
        elif event.get('current') and event['kind'] == 'baseline':
            purpose = disk.location_purpose(disk.location(event.get('classification_path') or event['path']) or {})
            if not c.get('include_existing') or (purpose == 'ks2_pdf' and not c.get('include_acts')):
                event['inventory_disabled'] = True
                event['intake_notice'] = 'Только опись. Приём ранее найденных файлов этой группы выключен.'
            else:
                event['intake_notice'] = 'Файл из описи не в очереди. Проверьте область обхода и формат.'
        elif event.get('current'):
            event['intake_notice'] = 'Результата пока нет. Повтор при следующем обходе.'
    latest = _load_manifest(folder, s['latest_manifest']) if s.get('latest_manifest') else None
    next_check = max(_due(bundle), s.get('retry_after') or 0) if c['enabled'] else None
    status = ('service_off' if not service_ready else 'auth_paused' if s.get('auth_paused') else
              'disabled' if not c['enabled'] else 'checking' if s.get('running') else 'scheduled')
    return {'configured': True, 'include_acts': c.get('include_acts') is True, 'include_existing': c.get('include_existing') is True, 'source': c['source'], 'enabled': c['enabled'],
            'config_revision': _revision(bundle), 'service_ready': service_ready,
            'pending_revision': _pending_revision(bundle), 'pending': pending,
            'files': latest['files'] if latest else [], 'scope': latest['coverage'] if latest else None,
            'scope_notice': disk.scope_notice(latest['coverage']) if latest else '',
            'last_success_at': _stamp(s.get('last_success')), 'last_attempt_at': _stamp(s.get('last_attempt')),
            'next_check_at': _stamp(next_check) if service_ready and not s.get('auth_paused') else None,
            'status': status, 'error': ERRORS.get(s.get('error'), '') or (_service_error if c['enabled'] else ''),
            'deferred': s.get('deferred', ''),
            'baseline': s.get('baseline', 'none'), 'running': bool(s.get('running')),
            'notice': 'Первый обход создаёт опись. Результат приёма изменений указан у каждого файла.'}


def view(project, *, epoch, service_ready=True):
    with _locked(project) as folder:
        bundle = _read(folder, project)
        if bundle is not None:
            before = ns.canonical(bundle)
            _auth(bundle, project, epoch)
            if ns.canonical(bundle) != before:
                _write(folder/'connection.json', bundle)
        return _view(folder, bundle, service_ready=service_ready)


def configure(project, source, enabled, expected_revision, *, epoch, now=None, service_ready=True, include_existing=False, include_acts=False):
    if type(include_acts) is not bool or (include_acts and not (enabled and include_existing)):
        raise WeeklyProblem('invalid')
    if type(enabled) is not bool or type(include_existing) is not bool or not isinstance(expected_revision, str):
        raise WeeklyProblem('invalid')
    if enabled and not service_ready:
        raise WeeklyProblem('storage', 503)
    source, now = disk.source_url(source), _now(now)
    with _locked(project, create=True) as folder:
        old = _read(folder, project)
        if expected_revision != _revision(old):
            raise WeeklyProblem('changed')
        if old is not None:
            trial = copy.deepcopy(old)
            authorized = _auth(trial, project, epoch)
            if (authorized and old['config']['source'] == source and old['config']['enabled'] == enabled
                    and old['config'].get('include_acts', False) == include_acts
                    and old['config'].get('include_existing', False) == include_existing):
                return _view(folder, old, service_ready=service_ready)
        changed_source = old is None or old['config']['source'] != source
        state = copy.deepcopy(old['state']) if old else _new_state()
        c = {'source': source, 'enabled': enabled, 'generation': old['config']['generation']+1 if old else 1,
             'source_generation': secrets.token_hex(16) if changed_source else old['config']['source_generation'],
             'enabled_at': now if old is None or not old['config']['enabled'] or changed_source or not authorized
                               else old['config']['enabled_at']}
        if include_existing and enabled:
            c['include_existing'] = True
        if include_acts:
            c['include_acts'] = True
        c['auth_epoch'] = epoch(_binding(project, c))
        if not c['auth_epoch']:
            raise WeeklyProblem('auth', 403)
        if changed_source:
            state.pop('requested', None)
            state.update(last_success=None, latest_manifest=None, baseline='none', intake={})
        # A delayed retry must not outlive the grant for the inventory.
        for path, item in list(state.get('intake', {}).items()):
            grant = item.get('inventory_grant')
            if grant and not c.get(grant) and (not item['result'] or item.get('waiting_for_source')
                                              or item.get('waiting_for_admission')):
                del state['intake'][path]
        if enabled and include_existing:
            state['requested'] = now
        state.update(auth_paused=False, error='', retry_after=None, running=None)
        bundle = {'schema': SCHEMA, 'project': project.strip(), 'project_scope': ns.project_scope(project),
                  'config': c, 'state': state}
        _write(folder/'connection.json', bundle)
        return _view(folder, bundle, service_ready=service_ready)


def acknowledge(project, expected_revision, pending_revision, observation_ids, *, epoch, service_ready=True):
    if (not isinstance(observation_ids, list) or not observation_ids or len(observation_ids) > MAX_PENDING
            or len(set(observation_ids)) != len(observation_ids)
            or any(not isinstance(x, str) or not HASH.fullmatch(x) for x in observation_ids)):
        raise WeeklyProblem('invalid')
    with _locked(project) as folder:
        bundle = _read(folder, project)
        if bundle is None or expected_revision != _revision(bundle) or pending_revision != _pending_revision(bundle):
            raise WeeklyProblem('changed')
        if not _auth(bundle, project, epoch):
            _write(folder/'connection.json', bundle)
            raise WeeklyProblem('auth', 409)
        if any(x not in bundle['state']['pending'] for x in observation_ids):
            raise WeeklyProblem('invalid')
        for item in observation_ids:
            del bundle['state']['pending'][item]
        _write(folder/'connection.json', bundle)
        return _view(folder, bundle, service_ready=service_ready)


def manual_active():
    """Probe existing native run locks; never create/sweep/admit manual jobs."""
    root = Path(monitor._SNAPSHOT_DIR)/'.cumulative_jobs'
    if not root.exists():
        return False
    if root.is_symlink() or not root.is_dir():
        return True
    paths = list(root.glob('*.run'))
    if len(paths) > 256:
        return True
    for path in paths:
        if not re.fullmatch(r'[0-9a-f]{32}\.run', path.name):
            return True
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return True
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return True
                fcntl.flock(handle, fcntl.LOCK_UN)
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False


def _cancelled(stop):
    return stop is not None and stop.is_set()


def _current(project, revision, run_id, *, epoch, stop, storage, ready):
    if _cancelled(stop) or not ready():
        raise Deferred('stopped')
    if manual_active():
        raise Deferred('manual')
    with _locked(project, storage=storage) as folder:
        bundle = _read(folder, project)
        if (bundle is None or _revision(bundle) != revision or not bundle['config']['enabled']
                or (bundle['state'].get('running') or {}).get('id') != run_id):
            raise Deferred('changed')
        if not _auth(bundle, project, epoch):
            _write(folder/'connection.json', bundle)
            raise Deferred('auth')


class _MetadataOnly:
    def __init__(self, client, current):
        self.client, self.current = client, current
        self.deadline, self.calls, self.pages = time.monotonic()+MAX_SECONDS, 0, {}

    def metadata(self, source, path='/', offset=0):
        self.current()
        self.calls += 1
        if self.calls > MAX_CALLS or time.monotonic() >= self.deadline:
            raise WeeklyProblem('invalid')
        value = self.client.metadata(source, path, offset)
        self.current()
        if time.monotonic() >= self.deadline:
            raise WeeklyProblem('invalid')
        if not isinstance(value, dict):
            raise WeeklyProblem('invalid')
        embedded = value.get('_embedded') or {}
        items, total = embedded.get('items'), embedded.get('total')
        if (not isinstance(items, list) or type(total) is not int or not 0 <= total <= 2000
                or type(offset) is not int or offset < 0 or offset+len(items) > total
                or offset < total and not items):
            raise WeeklyProblem('invalid')
        previous = self.pages.get(path)
        if (previous is None and offset != 0) or (previous is not None and previous != (offset, total)):
            raise WeeklyProblem('invalid')
        self.pages[path] = (offset+len(items), total)
        return value


def _manifest(project, config, raw, coverage):
    if len(raw) > 500:
        raise WeeklyProblem('invalid')
    files, seen = [], set()
    for value in raw:
        path, name, sha, size = (value.get(k) for k in ('path', 'filename', 'sha256', 'bytes'))
        if (not isinstance(path, str) or not path.startswith('/') or len(path) > 1800
                or any(p in ('.', '..') for p in path.split('/')) or '\\' in path or '\0' in path
                or path in seen or not isinstance(name, str) or not name or len(name) > 240
                or not isinstance(sha, str) or not HASH.fullmatch(sha)
                or type(size) is not int or not 0 <= size <= 2**63-1):
            raise WeeklyProblem('invalid')
        classification = value.get('classification_path', path)
        if not isinstance(classification, str) or len(classification) > 2048:
            raise WeeklyProblem('invalid')
        seen.add(path)
        files.append({'path': path, 'filename': name, 'sha256': sha, 'bytes': size,
                      'classification_path': classification})
    fields = ('allowed_roots', 'source_kind', 'root_role', 'scanned_roots', 'not_scanned_roots')
    if coverage.get('source_kind') not in ('project', 'role'):
        raise WeeklyProblem('invalid')
    return {'schema': SCHEMA, 'project_scope': ns.project_scope(project),
            'source': config['source'], 'source_generation': config['source_generation'],
            'coverage': coverage, 'coverage_key': ns.digest({k: coverage.get(k) for k in fields}),
            'files': sorted(files, key=lambda x: x['path'])}


def _merge(bundle, previous, manifest, now):
    state, config = bundle['state'], bundle['config']
    comparable = (previous is not None and previous['source'] == manifest['source']
                  and previous['source_generation'] == manifest['source_generation']
                  and previous['coverage_key'] == manifest['coverage_key'])
    state['baseline'] = 'comparable' if comparable else 'first' if previous is None else 'coverage_changed'
    old = {x['path']: x for x in previous['files']} if comparable else {}
    current = {x['path']: x for x in manifest['files']}
    events = []
    prior = state.get('intake', {}) if comparable else {}
    state['intake'] = {}
    state.pop('requested', None)
    for path, item in current.items():
        kind = ('baseline' if not comparable else 'discovered' if path not in old else
                'modified' if old[path]['sha256'] != item['sha256'] else '')
        if kind in ('discovered', 'modified'):
            state['intake'][path] = {'sha256': item['sha256'], 'result': '', 'inventory_grant': None}
        elif path in prior:
            queued = prior[path]
            # Old workers did not distinguish inventory from new files. Rebuild
            # unfinished entries only from eligible pending observations below.
            unfinished = (not queued['result'] or queued.get('waiting_for_source')
                          or queued.get('waiting_for_admission'))
            if not unfinished or 'inventory_grant' in queued:
                state['intake'][path] = queued
        if kind:
            events.append((kind, item))
    if comparable:
        events.extend(('missing', item) for path, item in old.items() if path not in current)
    for kind, item in events:
        token = ns.digest([config['source_generation'], manifest['coverage_key'], item['path'], item['sha256'], kind])
        previous_event = state['pending'].get(token)
        state['pending'][token] = {'observation_id': token, **item, 'kind': kind,
            'source': config['source'], 'source_generation': config['source_generation'],
            'coverage_key': manifest['coverage_key'], 'first_seen_at': (previous_event or {}).get('first_seen_at', _stamp(now)),
            'last_seen_at': _stamp(now)}
    if len(state['pending']) > MAX_PENDING:
        raise WeeklyProblem('capacity')
    for event in state['pending'].values():
        same = (event['source_generation'] == config['source_generation']
                and event['coverage_key'] == manifest['coverage_key'])
        event['current'] = bool(event['path'] in current and current[event['path']]['sha256'] == event['sha256']) if same else None
        if event['current']:
            event['last_seen_at'] = _stamp(now)
            # Discovery predates the intake queue. Recover only still-pending
            # changes on this connection. Baseline acts need their own grant.
            legacy = comparable and event['kind'] in ('discovered', 'modified')
            initial = (config.get('include_existing') is True and event['kind'] == 'baseline'
                       and (comparable or previous is None))
            if legacy:
                # Older workers asked for a manual date without inspecting
                # the book. Retry only this exact outcome, once per SHA.
                item = current[event['path']]
                queued = state['intake'].get(event['path'])
                if (queued and queued['sha256'] == item['sha256']
                        and queued['result'] == 'Укажите дату снимка при ручной проверке ведомости.'
                        and not queued.get('date_preflight') and not queued.get('waiting_for_source')
                        and not queued.get('waiting_for_admission')
                        and event['source'] == config['source']
                        and event.get('classification_path') == item.get('classification_path')
                        and event['path'].lower().endswith('.xlsx')
                        and disk.location_purpose(disk.location(item.get('classification_path') or event['path']) or {}) == 'ks6_book'):
                    queued.update(result='', date_preflight=True, inventory_grant=None)
            if (legacy or initial) and event['path'] not in state['intake']:
                item = current[event['path']]
                loc = disk.location(item.get('classification_path', event['path']))
                suffix = event['path'].lower()
                purpose = disk.location_purpose(loc or {})
                admissible = (legacy
                              or purpose == 'ks2_pdf' and config.get('include_acts') is True
                              or purpose == 'legal_pdf' and suffix.endswith('.pdf')
                              or purpose == 'ks6_book' and suffix.endswith('.xlsx'))
                if (admissible and event.get('classification_path') == item.get('classification_path')
                        and event.get('source') == config['source']):
                    prior_item = prior.get(event['path'], {})
                    queued = {'sha256': item['sha256'], 'result': '', 'inventory_grant': None}
                    if prior_item.get('sha256') == item['sha256']:
                        # Preserve bindings and backoff across the migration.
                        queued.update(prior_item)
                    if initial:
                        queued['inventory_grant'] = 'include_acts' if purpose == 'ks2_pdf' else 'include_existing'
                    state['intake'][event['path']] = queued


def _complete(project, revision, run_id, *, epoch, storage, manifest=None, error='', deferred='', now=None,
              stop=None, ready=lambda: True):
    now = _now(now)
    if manifest is not None:
        if _cancelled(stop) or not ready():
            manifest, deferred = None, 'stopped'
        elif manual_active():
            manifest, deferred = None, 'manual'
    with ns.namespace(project):
        if _storage(project) != storage:
            return False
        return _publish(project, revision, run_id, epoch=epoch, storage=storage,
                        manifest=manifest, error=error, deferred=deferred, now=now, stop=stop, ready=ready)


def _publish(project, revision, run_id, *, epoch, storage, manifest, error, deferred, now,
             stop=None, ready=lambda: True):
    with _locked(project, storage=storage) as folder:
        bundle = _read(folder, project)
        if bundle is None or _revision(bundle) != revision or (bundle['state'].get('running') or {}).get('id') != run_id:
            return False
        if not _auth(bundle, project, epoch):
            _write(folder/'connection.json', bundle)
            return False
        # Recheck at the actual commit boundary, after acquiring the short
        # config lock. The outer preflight alone does not close this race.
        if manifest is not None:
            if _cancelled(stop) or not ready():
                manifest, deferred = None, 'stopped'
            elif manual_active():
                manifest, deferred = None, 'manual'
        state = bundle['state']
        if manifest is not None:
            # Current pending/ACK state is loaded above, NOT captured before IO.
            previous = _load_manifest(folder, state['latest_manifest']) if state.get('latest_manifest') else None
            _merge(bundle, previous, manifest, now)
            destination = folder/'manifests'
            destination.mkdir(mode=0o700, exist_ok=True)
            if destination.is_symlink() or stat.S_IMODE(destination.stat().st_mode) != 0o700:
                raise WeeklyProblem()
            digest = ns.digest(manifest)
            if not (destination/(digest+'.json')).exists() and len(list(destination.glob('*.json'))) >= MAX_MANIFESTS:
                raise WeeklyProblem('capacity')
            _write(destination/(digest+'.json'), manifest, immutable=True)
            state.update(last_success=now, latest_manifest=digest, error='', retry_after=None, running=None, deferred='')
        else:
            state.update(running=None, error=error, deferred=deferred,
                         retry_after=now+(DEFER if deferred else RETRY))
        _write(folder/'connection.json', bundle)
        return manifest is not None


def _connections(epoch):
    base = Path(monitor._SNAPSHOT_DIR)
    if not base.is_dir() or base.is_symlink():
        return []
    result, saved = [], 0
    for root in sorted(base.iterdir()):
        if root.name.startswith('.') or root.is_symlink() or not root.is_dir():
            continue
        folder = root/'.contract_disk_sources'/'weekly'
        if not (folder/'connection.json').exists():
            continue
        saved += 1
        if saved > MAX_CONNECTIONS:
            raise WeeklyProblem('capacity')
        try:
            raw = _private(folder/'connection.json')
            project = raw.get('project') if raw else None
            if not isinstance(project, str) or not 1 <= len(project) <= 200:
                continue
            with ns.namespace(project):
                if ns.project_root(project) != root:
                    continue
                storage = _storage(project)
            with _locked(project, storage=storage) as locked:
                bundle = _read(locked, project)
                before = ns.canonical(bundle)
                authorized = _auth(bundle, project, epoch)
                if ns.canonical(bundle) != before:
                    _write(locked/'connection.json', bundle)
                if authorized and bundle['config']['enabled']:
                    result.append((max(_due(bundle), bundle['state'].get('retry_after') or 0), project, storage))
        except (WeeklyProblem, ns.IdentityProblem, disk.DiskSourceProblem, OSError, Deferred):
            continue
    return sorted(result)


def request_check(project, source, *, epoch=None):
    """A successful manual check can wake only the same enabled connection."""
    with _locked(project) as folder:
        bundle = _read(folder, project) if folder.exists() else None
        if (bundle and bundle['config']['enabled'] and bundle['config']['source'] == source
                and not bundle['state'].get('auth_paused')):
            if epoch is not None and not _auth(bundle, project, epoch):
                _write(folder/'connection.json', bundle)
                return False
            bundle['state']['requested'] = _now()
            _write(folder/'connection.json', bundle)
            return bool(bundle['state'].get('latest_manifest') or bundle['config'].get('include_existing'))
    return False


def _receive(project, storage, revision, manifest, epoch, ready, stop, clock, client_factory, intake):
    import developaid_contract_disk_auto as auto

    @contextlib.contextmanager
    def guard():
        with _locked(project, storage=storage) as folder:
            bundle = _read(folder, project)
            if bundle and not _auth(bundle, project, epoch):
                _write(folder/'connection.json', bundle)
                raise Deferred('auth')
            if (not bundle or revision != _revision(bundle) or not bundle['config']['enabled']
                    or _cancelled(stop) or not ready()
                    or manual_active() or bundle['state']['latest_manifest'] != ns.digest(manifest)):
                raise Deferred('changed')
            yield folder, bundle

    instant = clock()
    day = dt.datetime.fromtimestamp(instant, dt.timezone.utc).date()
    cut = day.isoformat()
    with guard() as (_, bundle):
        pending = {}
        for path, item in bundle['state']['intake'].items():
            grant = item.get('inventory_grant')
            if 'inventory_grant' not in item or (grant is not None and bundle['config'].get(grant) is not True):
                continue
            wait = item.get('waiting_for_admission') or {}
            if wait and wait.get('not_before', 0) <= instant:
                pending[path] = wait.get('binding')
            elif not wait and (not item['result'] or item.get('waiting_for_source')):
                pending[path] = item.get('waiting_for_source')
    if not pending:
        return
    with ns.namespace(project):
        results, retry, deferred = auto.process(project, manifest, pending, (client_factory or disk.Client)(), intake, cut, guard)
    with guard() as (folder, bundle):
        state = bundle['state']
        tomorrow = dt.datetime.combine(day+dt.timedelta(days=1), dt.time(), tzinfo=dt.timezone.utc)
        for path, reason in results.items():
            item = state['intake'][path]
            item['result'] = reason[:600]
            if path in retry:
                item['waiting_for_source'] = retry[path]
            else:
                item.pop('waiting_for_source', None)
            if path in deferred:
                wait = deferred[path]
                # Date-only eligibility is evaluated in UTC, just like cut.
                # Capacity deferrals are tomorrow; a future fact may be later.
                item['waiting_for_admission'] = {'not_before': max(int(tomorrow.timestamp()), wait['not_before']),
                                                 'binding': wait['binding']}
            else:
                item.pop('waiting_for_admission', None)
        for path in pending.keys() - results.keys():
            wait = state['intake'][path].get('waiting_for_admission')
            if wait:
                wait['not_before'] = int(instant+RETRY)
        _write(folder/'connection.json', bundle)


def run_due(*, epoch, intake=None, now=None, clock=time.time, client_factory=None, stop=None, ready=lambda: True):
    """Publish metadata first, then admit eligible changes under the same run lock."""
    clock = (lambda: _now(now)) if now is not None else clock
    instant = _now(clock())
    if not ready():
        return {'checked': 0}
    candidates = _connections(epoch)
    due = [(project, storage) for when, project, storage in candidates if when <= instant]
    if not due or _cancelled(stop):
        return {'checked': 0}
    base = Path(monitor._SNAPSHOT_DIR)/'.contract_disk_weekly'
    base.mkdir(mode=0o700, exist_ok=True)
    if base.is_symlink() or stat.S_IMODE(base.stat().st_mode) != 0o700:
        raise WeeklyProblem()
    with _open_lock(base/'run.lock') as global_lock:
        try:
            fcntl.flock(global_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'checked': 0, 'busy': True}
        project, storage = due[0]
        with _locked(project, storage=storage) as folder:
            bundle = _read(folder, project)
            if (bundle is None or not bundle['config']['enabled'] or not _auth(bundle, project, epoch)
                    or max(_due(bundle), bundle['state'].get('retry_after') or 0) > instant):
                return {'checked': 0}
            project_handle = _open_lock(folder/'run.lock')
        with project_handle as project_lock:
            try:
                fcntl.flock(project_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {'checked': 0, 'busy': True}
            with _locked(project, storage=storage) as folder:
                bundle = _read(folder, project)
                if not bundle['config']['enabled'] or not _auth(bundle, project, epoch):
                    return {'checked': 0}
                if bundle['state'].get('running'):
                    retry = max((bundle['state'].get('last_attempt') or instant)+RETRY, instant)
                    bundle['state'].update(running=None, error='interrupted', retry_after=retry)
                    _write(folder/'connection.json', bundle)
                    if retry > instant:
                        return {'checked': 0, 'interrupted': True}
                revision, config = _revision(bundle), copy.deepcopy(bundle['config'])
                run_id = secrets.token_hex(16)
                bundle['state'].update(running={'id': run_id, 'started_at': instant}, last_attempt=instant)
                _write(folder/'connection.json', bundle)
            rpc = None
            try:
                check = lambda: _current(project, revision, run_id, epoch=epoch, stop=stop, storage=storage, ready=ready)
                check()
                if client_factory is None:
                    # Preserve the native metadata URL/query and catalog policy;
                    # isolate only its network reads in a credential-free child.
                    rpc = metadata_transport.MetadataRPC(check)
                    provider = disk.Client()
                    provider.read = rpc.read
                else:
                    provider = client_factory()
                client = _MetadataOnly(provider, check)
                coverage = {}
                raw = disk.catalog(client, config['source'], coverage=coverage)
                if any(observed != total for observed, total in client.pages.values()):
                    raise WeeklyProblem('invalid')
                with ns.namespace(project):
                    manifest = _manifest(project, config, raw, coverage)
                check()
                if time.monotonic() >= client.deadline:
                    raise WeeklyProblem('invalid')
                published = _complete(project, revision, run_id, epoch=epoch, storage=storage, manifest=manifest,
                                      now=clock(), stop=stop, ready=ready)
                if published and intake:
                    if rpc is not None:
                        rpc.close()
                        rpc = None
                    try:
                        _receive(project, storage, revision, manifest, epoch, ready, stop, clock, client_factory, intake)
                    except Deferred:
                        return {'checked': 1, 'deferred': True}
                    except Exception:
                        # Unfinished entries remain due even after a process restart.
                        return {'checked': 1, 'error': 'intake'}
                return {'checked': int(bool(published))}
            except Deferred as exc:
                _complete(project, revision, run_id, epoch=epoch, storage=storage, deferred=str(exc), now=clock())
                return {'checked': 0, 'deferred': True}
            except Exception as exc:
                code = exc.code if isinstance(exc, WeeklyProblem) else 'provider' if isinstance(exc, (disk.DiskSourceProblem, metadata_transport.MetadataProblem)) else 'storage'
                _complete(project, revision, run_id, epoch=epoch, storage=storage, error=code, now=clock())
                return {'checked': 0, 'error': code}
            finally:
                if rpc is not None:
                    rpc.close()


_worker_lock = threading.Lock()
_worker_thread = None
_worker_stop = None
_service_error = ''


def start_worker(*, epoch, ready, intake=None, client_factory=None, interval=DEFER):
    global _worker_thread, _worker_stop
    if not ready():
        return False
    with _worker_lock:
        if _worker_thread is not None and _worker_thread.is_alive():
            return False
        event = threading.Event()
        def loop():
            global _service_error
            while not event.is_set():
                try:
                    if ready():
                        run_due(epoch=epoch, client_factory=client_factory, stop=event, ready=ready, intake=intake)
                    _service_error = ''
                except Exception as exc:
                    _service_error = ERRORS.get(exc.code, ERRORS['storage']) if isinstance(exc, WeeklyProblem) else ERRORS['storage']
                event.wait(interval)
        _worker_stop = event
        _worker_thread = threading.Thread(target=loop, name='monitor-disk-weekly', daemon=True)
        _worker_thread.start()
        return True


def stop_worker(timeout=25):
    global _worker_thread, _worker_stop
    with _worker_lock:
        thread, event = _worker_thread, _worker_stop
        if event is not None:
            event.set()
    if thread is not None:
        thread.join(timeout)
        if thread.is_alive():
            return False
    with _worker_lock:
        if _worker_thread is thread:
            _worker_thread, _worker_stop = None, None
    return True
