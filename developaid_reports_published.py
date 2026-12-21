"""Dated immutable executive reports, independent of the current Source cache.

Only the trusted preparation callback reads/calculates Source. Ordinary reads
verify an existing publication and its namespace; they never prepare a report.
Viewer identity, owner tickets and live ancillary-input checks belong to the
API transport, not this private filesystem store.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from zoneinfo import ZoneInfo

SCHEMA = 'executive-publication-v1'
MAX_ARTIFACT = 64 * 1024 * 1024
# Committed retained bytes. Atomic replacement may temporarily retain one new
# MAX_ARTIFACT-sized body in addition; it never deletes a referenced old body
# before the replacement index is durable.
MAX_BYTES = 256 * 1024 * 1024
MAX_SELECTORS = 64
MAX_ARTIFACTS = 256
MAX_INDEX_BYTES = 2 * 1024 * 1024
REFERENCE_SECONDS = 3600
MAX_PIN_SECONDS = 2 * REFERENCE_SECONDS
AUTO_ATTEMPTS = 2
AUTO_RETRY_SECONDS = 2 * 3600
_HASH = re.compile(r'^[a-f0-9]{64}$')
_SLOT = re.compile(r'^weekly-(\d{4}-\d{2}-\d{2})$')
_PARAMS = {'project', 'date', 'period', 'namespace', 'producer'}
_REF = {'schema', 'artifact', 'sha256', *_PARAMS, 'built_at', 'quality', 'failures'}
_FAILURES = frozenset({
    'monitor_view', 'admin_expenses', 'admin_expenses_cash', 'physical', 'crew',
    'schedule', 'gantt', 'budget', 'sales', 'funding', 'funding_schedule',
    'credit', 'credit_due', 'legal', 'contract_risks', 'notes', 'photos',
    'admin_cash_sources', 'finance_qualification', 'finance_snapshot',
    'finance_management_history', 'finance_allocation_source',
    'finance_allocation_history', 'gpr_brief', 'finance_unit_metadata',
    'admin_cash_source', 'gpr_physical_sources', 'schedule_physical_sources',
    'funding_source_metadata', 'finance_source_pair', 'funding_contract_register',
    'rss_bank_observations', 'funding_schedule_source', 'funding_schedule_metadata',
    'sales_workbook', 'contract_identity_resolution', 'schedule_confirmation_history',
    'baseline_status', 'baseline_history', 'finance_metadata', 'ahr_source', 'other',
})


class PublishedProblem(ValueError):
    def __init__(self, code):
        super().__init__('Сохранённый отчёт сейчас недоступен.')
        self.code = code


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'), allow_nan=False).encode('utf-8')


def _digest(value):
    return hashlib.sha256(_json(value)).hexdigest()


def _day(value):
    try:
        return type(value) is str and dt.date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _number(value):
    return type(value) in (float, int) and math.isfinite(value) and value >= 0


def weekly_slot(now=None):
    """The latest Monday 09:00 Moscow, including a catch-up after downtime."""
    zone = ZoneInfo('Europe/Moscow')
    if now is None:
        now = dt.datetime.now(zone)
    if not isinstance(now, dt.datetime) or now.tzinfo is None:
        raise PublishedProblem('invalid_context')
    moment = now.astimezone(zone)
    monday = moment.date() - dt.timedelta(days=moment.weekday())
    at = dt.datetime.combine(monday, dt.time(9), zone)
    if moment < at:
        monday -= dt.timedelta(days=7)
    return 'weekly-' + monday.isoformat(), (monday - dt.timedelta(days=1)).isoformat()


class Publications:
    def __init__(self, root, *, clock=time.time, max_artifact=MAX_ARTIFACT,
                 max_bytes=MAX_BYTES, max_selectors=MAX_SELECTORS):
        if (type(max_artifact) is not int or not 1 <= max_artifact <= MAX_ARTIFACT
                or type(max_bytes) is not int or not 1 <= max_bytes <= MAX_BYTES
                or type(max_selectors) is not int or not 1 <= max_selectors <= MAX_SELECTORS):
            raise ValueError('invalid publication policy')
        self.root = Path(root).absolute()
        self.clock = clock
        self.max_artifact, self.max_bytes = max_artifact, max_bytes
        self.max_selectors = max_selectors

    def _now(self):
        value = self.clock()
        if not _number(value):
            raise PublishedProblem('clock_changed')
        return value

    def _prepare(self):
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.root != self.root.resolve() or not stat.S_ISDIR(self.root.lstat().st_mode):
            raise PublishedProblem('storage_failed')

    def _open(self, name, flags=os.O_RDONLY):
        descriptor = os.open(self.root / name, flags | os.O_NOFOLLOW, 0o600)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            os.close(descriptor)
            raise PublishedProblem('storage_failed')
        return os.fdopen(descriptor, 'r+b' if flags & os.O_RDWR else 'rb')

    @contextlib.contextmanager
    def _lease(self, name, *, wait=True):
        try:
            import fcntl
        except ImportError:
            raise PublishedProblem('unsupported_environment') from None
        try:
            self._prepare()
            handle = self._open(name, os.O_CREAT | os.O_RDWR)
        except OSError:
            raise PublishedProblem('storage_failed') from None
        with handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
            except BlockingIOError:
                mine = False
            except OSError:
                raise PublishedProblem('storage_failed') from None
            else:
                mine = True
            yield mine

    def _atomic(self, name, raw):
        descriptor, temporary = tempfile.mkstemp(prefix='.write-', dir=self.root)
        try:
            with os.fdopen(descriptor, 'wb') as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.root / name)
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _params(params):
        if (not isinstance(params, dict) or set(params) != _PARAMS
                or any(type(v) is not str or not v for v in params.values())
                or len(params['project']) > 512 or len(params['namespace']) > 3072
                or len(params['producer']) > 256 or not _day(params['date'])
                or params['period'] not in {'week', 'month'}):
            raise PublishedProblem('invalid_context')
        try:
            if len(_json(params)) > 4096:
                raise PublishedProblem('invalid_context')
        except (ValueError, UnicodeError):
            raise PublishedProblem('invalid_context') from None
        return params

    @staticmethod
    def _key(project, period, namespace):
        return _digest([SCHEMA, project, period, namespace])

    def _valid_ref(self, ref):
        if (not isinstance(ref, dict) or set(ref) != _REF or ref.get('schema') != SCHEMA
                or type(ref.get('artifact')) is not str or not _HASH.fullmatch(ref['artifact'])
                or ref.get('sha256') != ref['artifact'] or not _number(ref.get('built_at'))
                or ref.get('quality') not in {'complete', 'partial'}
                or not isinstance(ref.get('failures'), list) or len(ref['failures']) > len(_FAILURES)
                or any(type(item) is not str or item not in _FAILURES for item in ref['failures'])
                or ref['failures'] != sorted(set(ref['failures']))
                or (ref['quality'] == 'complete' and ref['failures'])):
            raise PublishedProblem('invalid_reference')
        self._params({key: ref[key] for key in _PARAMS})
        return ref

    def _load(self):
        try:
            with self._open('index.json') as handle:
                raw = handle.read(MAX_INDEX_BYTES + 1)
            data = json.loads(raw)
            if (len(raw) > MAX_INDEX_BYTES or set(data) != {'schema', 'selectors', 'artifacts'}
                    or data['schema'] != SCHEMA or not isinstance(data['selectors'], dict)
                    or not isinstance(data['artifacts'], dict)
                    or len(data['selectors']) > self.max_selectors
                    or len(data['artifacts']) > MAX_ARTIFACTS):
                raise ValueError()
            for name, item in data['artifacts'].items():
                if (not _HASH.fullmatch(name) or set(item) != {'ref', 'bytes', 'created', 'used', 'pinned_until'}
                        or self._valid_ref(item['ref'])['artifact'] != name
                        or type(item['bytes']) is not int or not 0 < item['bytes'] <= self.max_artifact
                        or any(not _number(item[key]) for key in ('created', 'used', 'pinned_until'))
                        or item['created'] != item['ref']['built_at']):
                    raise ValueError()
            for key, item in data['selectors'].items():
                if (not _HASH.fullmatch(key)
                        or set(item) != {'project', 'period', 'namespace', 'latest', 'last_complete', 'last_slot',
                                         'attempt_slot', 'attempts', 'last_attempt', 'last_error'}
                        or (item['latest'] and item['latest'] not in data['artifacts'])
                        or (item['last_complete'] and item['last_complete'] not in data['artifacts'])
                        or (item['last_slot'] and not self._valid_slot(item['last_slot']))
                        or (item['attempt_slot'] and not self._valid_slot(item['attempt_slot']))
                        or type(item['attempts']) is not int or not 0 <= item['attempts'] <= AUTO_ATTEMPTS
                        or not _number(item['last_attempt'])
                        or item['last_error'] not in {'', 'preparation_failed'}):
                    raise ValueError()
                self._params({'project': item['project'], 'period': item['period'],
                              'namespace': item['namespace'], 'date': '2000-01-01', 'producer': 'selector'})
                if key != self._key(item['project'], item['period'], item['namespace']):
                    raise ValueError()
                if item['latest']:
                    ref = data['artifacts'][item['latest']]['ref']
                    if any(ref[key] != item[key] for key in ('project', 'period', 'namespace')):
                        raise ValueError()
                if item['last_complete']:
                    ref = data['artifacts'][item['last_complete']]['ref']
                    if ref['quality'] != 'complete' or any(
                            ref[key] != item[key] for key in ('project', 'period', 'namespace')):
                        raise ValueError()
            return data
        except FileNotFoundError:
            return {'schema': SCHEMA, 'selectors': {}, 'artifacts': {}}
        except (OSError, ValueError, TypeError, KeyError):
            raise PublishedProblem('storage_failed') from None

    def _save(self, data):
        raw = _json(data)
        if len(raw) > MAX_INDEX_BYTES:
            raise PublishedProblem('capacity')
        self._atomic('index.json', raw)

    @staticmethod
    def _selector(params):
        return {key: params[key] for key in ('project', 'period', 'namespace')} | {
            'latest': '', 'last_complete': '', 'last_slot': '', 'attempt_slot': '', 'attempts': 0,
            'last_attempt': 0, 'last_error': ''}

    @staticmethod
    def _valid_slot(value):
        match = _SLOT.fullmatch(value) if type(value) is str else None
        return bool(match and _day(match[1]) and dt.date.fromisoformat(match[1]).weekday() == 0)

    def _prune(self, data, now, reserve, *, new_artifact=True, protect=()):
        """Plan a bounded retention transaction without deleting any files."""
        artifacts = data['artifacts']
        latest = {item[key] for item in data['selectors'].values()
                  for key in ('latest', 'last_complete') if item[key]}
        protected = latest | set(protect) | {
            name for name, item in artifacts.items() if item['pinned_until'] > now}
        with os.scandir(self.root) as iterator:
            files = []
            for entry in iterator:
                files.append(entry)
                if len(files) > 4096:
                    raise PublishedProblem('capacity')
        orphans = []
        for item in files:
            basename = item.name.removesuffix('.published')
            artifact = item.name.endswith('.published') and _HASH.fullmatch(basename)
            if item.name not in {'index.json', '.metadata.lock', '.build.lock'} and not (
                    item.name.startswith('.write-') or artifact):
                raise PublishedProblem('storage_failed')
            if item.name.startswith('.write-') or (artifact and basename not in artifacts):
                if not item.is_file(follow_symlinks=False):
                    raise PublishedProblem('storage_failed')
                orphans.append(item.name)
        sizes = {}
        for name in artifacts:
            try:
                info = (self.root / (name + '.published')).lstat()
            except FileNotFoundError:
                sizes[name] = 0
            else:
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise PublishedProblem('storage_failed')
                sizes[name] = info.st_size
        total = sum(sizes.values())
        candidates = sorted((name for name in artifacts if name not in protected),
                            key=lambda name: (artifacts[name]['used'], name))
        retired = []
        for name in candidates:
            if (total + reserve <= self.max_bytes
                    and len(artifacts) - len(retired) + int(new_artifact) <= MAX_ARTIFACTS):
                break
            total -= sizes[name]
            retired.append(name)
        if (total + reserve > self.max_bytes
                or len(artifacts) - len(retired) + int(new_artifact) > MAX_ARTIFACTS):
            raise PublishedProblem('capacity')
        return retired, orphans

    def publish(self, params, value, *, quality='complete', failures=(), _slot=None):
        params = dict(self._params(params))
        if _slot is not None and (not self._valid_slot(_slot) or params['date'] < (
                dt.date.fromisoformat(_slot[7:]) - dt.timedelta(days=1)).isoformat()):
            raise PublishedProblem('invalid_context')
        if (not isinstance(value, dict)
                or any(value.get(key) != params[key] for key in ('project', 'date', 'period'))
                or quality not in {'complete', 'partial'}
                or not isinstance(failures, (list, tuple, set, frozenset)) or len(failures) > 128):
            raise PublishedProblem('invalid_context')
        safe_failures = sorted({item if type(item) is str and item in _FAILURES else 'other'
                                for item in failures})
        if quality == 'complete' and safe_failures:
            raise PublishedProblem('invalid_context')
        if quality == 'partial' and not safe_failures:
            safe_failures = ['other']
        now = self._now()
        envelope = {'schema': SCHEMA, 'params': params, 'built_at': now,
                    'quality': quality, 'failures': safe_failures, 'value': value}
        try:
            raw = _json(envelope)
        except (ValueError, TypeError, UnicodeError):
            raise PublishedProblem('invalid_context') from None
        if not 0 < len(raw) <= self.max_artifact:
            raise PublishedProblem('result_too_large')
        sha = hashlib.sha256(raw).hexdigest()
        ref = {'schema': SCHEMA, 'artifact': sha, 'sha256': sha, **params,
               'built_at': now, 'quality': quality, 'failures': safe_failures}
        key = self._key(params['project'], params['period'], params['namespace'])
        with self._lease('.metadata.lock'):
            data = self._load()
            if key not in data['selectors'] and len(data['selectors']) >= self.max_selectors:
                raise PublishedProblem('capacity')
            previous = data['selectors'].get(key)
            if previous and previous['latest'] and now < data['artifacts'][previous['latest']]['created']:
                raise PublishedProblem('clock_changed')
            retired, orphans = self._prune(
                data, now, 0 if sha in data['artifacts'] else len(raw),
                new_artifact=sha not in data['artifacts'], protect={sha})
            # Only bodies already absent from the durable index are safe to
            # remove before commit. This bounds scratch after a previous crash.
            for name in orphans:
                (self.root / name).unlink(missing_ok=True)
            for name in retired:
                del data['artifacts'][name]
            self._atomic(sha + '.published', raw)
            before = data['artifacts'].get(sha) or {}
            data['artifacts'][sha] = {'ref': ref, 'bytes': len(raw), 'created': now,
                                     'used': now, 'pinned_until': max(before.get('pinned_until', 0),
                                                                      now + REFERENCE_SECONDS)}
            item = data['selectors'].setdefault(key, self._selector(params))
            if not item['latest'] or ref['date'] >= data['artifacts'][item['latest']]['ref']['date']:
                item['latest'] = sha
            if quality == 'complete' and (not item['last_complete'] or ref['date'] >=
                    data['artifacts'][item['last_complete']]['ref']['date']):
                item['last_complete'] = sha
            if _slot is not None:
                item.update(last_slot=_slot, last_error='')
            self._save(data)
            # The index no longer names these unpinned historical bodies. A
            # cleanup failure leaves only orphans, never dangling references;
            # they must be removed before the next body allocation.
            for name in retired:
                try:
                    (self.root / (name + '.published')).unlink(missing_ok=True)
                except OSError:
                    pass
        return ref

    def latest(self, project, period, namespace, date=None):
        self._params({'project': project, 'period': period, 'namespace': namespace,
                      'date': date or '2000-01-01', 'producer': 'selector'})
        if date is not None and not _day(date):
            raise PublishedProblem('invalid_context')
        key = self._key(project, period, namespace)
        with self._lease('.metadata.lock'):
            data = self._load()
            item = data['selectors'].get(key)
            if item is None or not item['latest']:
                return None
            if date is None:
                return dict(data['artifacts'][item['latest']]['ref'])
            choices = [item['ref'] for item in data['artifacts'].values()
                       if (item['ref']['project'], item['ref']['period'], item['ref']['namespace'], item['ref']['date'])
                       == (project, period, namespace, date)]
            return dict(max(choices, key=lambda ref: ref['built_at'])) if choices else None

    def read(self, ref, namespace, *, pin_seconds=0):
        ref = dict(self._valid_ref(ref))
        if ref['namespace'] != namespace:
            raise PublishedProblem('namespace_changed')
        if not _number(pin_seconds) or pin_seconds > MAX_PIN_SECONDS:
            raise PublishedProblem('invalid_context')
        now = self._now()
        with self._lease('.metadata.lock'):
            data = self._load()
            item = data['artifacts'].get(ref['artifact'])
            if not item or item['ref'] != ref:
                raise PublishedProblem('not_found')
            try:
                handle = self._open(ref['artifact'] + '.published')
            except OSError:
                raise PublishedProblem('storage_failed') from None
            try:
                if pin_seconds:
                    item['pinned_until'] = max(item['pinned_until'], now + pin_seconds)
                item['used'] = now
                self._save(data)
            except BaseException:
                handle.close()
                raise
            expected_bytes = item['bytes']
        with handle:
            raw = handle.read(self.max_artifact + 1)
        if len(raw) != expected_bytes or hashlib.sha256(raw).hexdigest() != ref['sha256']:
            raise PublishedProblem('corrupt')
        try:
            envelope = json.loads(raw)
            if set(envelope) != {'schema', 'params', 'built_at', 'quality', 'failures', 'value'}:
                raise ValueError()
            found = {'schema': envelope['schema'], **envelope['params'],
                     'artifact': ref['artifact'], 'sha256': ref['sha256'],
                     'built_at': envelope['built_at'], 'quality': envelope['quality'],
                     'failures': envelope['failures']}
            value = envelope['value']
            if found != ref or not isinstance(value, dict) or any(
                    value.get(key) != ref[key] for key in ('project', 'date', 'period')):
                raise ValueError()
        except (ValueError, TypeError, KeyError, RecursionError):
            raise PublishedProblem('corrupt') from None
        with self._lease('.metadata.lock'):
            current = self._load()['artifacts'].get(ref['artifact'])
            if not current or current['ref'] != ref:
                raise PublishedProblem('not_found')
        return value

    def prepare(self, value, namespace, build_callback, *, slot=None, wait=True):
        if not isinstance(value, dict) or set(value) != {'project', 'date', 'period'}:
            raise PublishedProblem('invalid_context')
        self._params({**value, 'namespace': namespace, 'producer': 'preparation'})
        if type(wait) is not bool:
            raise PublishedProblem('invalid_context')
        if slot is not None:
            if (not self._valid_slot(slot)
                    or value['date'] < (dt.date.fromisoformat(slot[7:]) - dt.timedelta(days=1)).isoformat()):
                raise PublishedProblem('invalid_context')
        with self._lease('.build.lock', wait=wait) as mine:
            if not mine:
                return None
            if slot is not None:
                key = self._key(value['project'], value['period'], namespace)
                with self._lease('.metadata.lock'):
                    data = self._load()
                    item = data['selectors'].get(key)
                    if item and item['latest']:
                        current = data['artifacts'][item['latest']]['ref']
                        scheduled_cut = (dt.date.fromisoformat(slot[7:]) - dt.timedelta(days=1)).isoformat()
                        scheduled_at = dt.datetime.combine(
                            dt.date.fromisoformat(slot[7:]), dt.time(9),
                            ZoneInfo('Europe/Moscow')).timestamp()
                        if item['last_slot'] >= slot or (current['date'] >= scheduled_cut
                                                        and current['built_at'] >= scheduled_at):
                            # A newer manual/catch-up output covers this slot;
                            # do not replace it with an older scheduled cut.
                            item['last_slot'] = max(item['last_slot'], slot)
                            self._save(data)
                            return dict(current)
                    if item is None:
                        if len(data['selectors']) >= self.max_selectors:
                            raise PublishedProblem('capacity')
                        item = self._selector({**value, 'namespace': namespace})
                        data['selectors'][key] = item
                    now = self._now()
                    if item['attempt_slot'] != slot:
                        item.update(attempt_slot=slot, attempts=0, last_attempt=0, last_error='')
                    if item['attempts'] >= AUTO_ATTEMPTS:
                        raise PublishedProblem('attempts_exhausted')
                    if item['attempts'] and now < item['last_attempt'] + AUTO_RETRY_SECONDS:
                        raise PublishedProblem('retry_later')
                    item.update(attempts=item['attempts'] + 1, last_attempt=now)
                    self._save(data)
            try:
                prepared = build_callback(dict(value))
                if (not isinstance(prepared, dict)
                        or set(prepared) != {'params', 'value', 'quality', 'failures'}):
                    raise PublishedProblem('invalid_context')
                params = self._params(prepared['params'])
                if any(params[key] != value[key] for key in value) or params['namespace'] != namespace:
                    raise PublishedProblem('namespace_changed')
                return self.publish(params, prepared['value'], quality=prepared['quality'],
                                    failures=prepared['failures'], _slot=slot)
            except Exception:
                if slot is not None:
                    try:
                        with self._lease('.metadata.lock'):
                            data = self._load()
                            item = data['selectors'].get(key)
                            if item is not None:
                                item['last_error'] = 'preparation_failed'
                                self._save(data)
                    except Exception:
                        pass  # do not mask the original preparation failure
                raise

    def prepare_due(self, projects, namespace_resolver, builder, now=None):
        """Called by the existing engine loop; installs no timer or thread."""
        if not isinstance(projects, (list, tuple)):
            raise PublishedProblem('invalid_context')
        if any(type(project) is not str or not project for project in projects):
            raise PublishedProblem('invalid_context')
        # A long project list must not block existing selectors or projects
        # that still fit. prepare() enforces the real limit under the metadata
        # lock for each (project, period, namespace), including across workers.
        if now is None:
            now = dt.datetime.fromtimestamp(self._now(), ZoneInfo('Europe/Moscow'))
        slot, cut = weekly_slot(now)
        today = now.astimezone(ZoneInfo('Europe/Moscow')).date().isoformat()
        prepared = []
        for project in dict.fromkeys(projects):
            try:
                namespace = namespace_resolver(project)
            except Exception:
                continue  # source trouble for one project never erases old output
            for period in ('week', 'month'):
                try:
                    current = self.latest(project, period, namespace)
                    actual_cut = today if current is None else cut
                    ref = self.prepare({'project': project, 'date': actual_cut, 'period': period},
                                       namespace, builder, slot=slot, wait=False)
                except Exception:
                    continue  # the unfinished slot remains eligible next engine tick
                if ref is None:
                    return prepared  # another worker owns the global build lease
                prepared.append(ref)
        return prepared
