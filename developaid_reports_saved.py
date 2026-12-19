"""Private saved CORE artifacts, shared across the native server workers.

The only long-held lock is the single build lease. Metadata locks never cover
Source capture, calculations or JSON decoding. Tickets/ACL are owned by the
normal reports transport; this module exposes no route or filesystem URL.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time
from dataclasses import dataclass

from developaid_reports_inputs import Ineligible, digest
import developaid_reports_timing as timing

SCHEMA = 'executive-saved-core-v1'
MAX_HOT = 16
MAX_PROJECT_HOT = 2
MAX_ARTIFACT = 64 * 1024 * 1024
MAX_RETAINED_BYTES = 256 * 1024 * 1024
RETENTION_SECONDS = 7 * 24 * 3600
REFERENCE_SECONDS = 3600
HASH = re.compile(r'^[a-f0-9]{64}$')
ERROR = 'Сохранённый отчёт пока не готов. Повторите загрузку.'


class SavedProblem(ValueError):
    def __init__(self, code):
        super().__init__(ERROR)
        self.code = code


def _flock(handle, *, wait=True):
    try:
        import fcntl
    except ImportError:
        raise SavedProblem('unsupported_environment') from None
    fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


@dataclass(frozen=True)
class Uncacheable:
    """Useful ordinary qualified response; never a reusable ready-cache hit."""
    value: dict


class Cache:
    def __init__(self, root, *, capture, build, normalize=lambda params: None,
                 clock=time.time, max_hot=MAX_HOT, max_project_hot=MAX_PROJECT_HOT,
                 max_artifact=MAX_ARTIFACT, max_bytes=MAX_RETAINED_BYTES,
                 retention=RETENTION_SECONDS, reference_seconds=REFERENCE_SECONDS):
        self.root = Path(root).absolute()
        self.capture, self.build, self.normalize = capture, build, normalize
        self.clock = clock
        self.max_hot, self.max_project_hot = max_hot, max_project_hot
        self.max_artifact, self.max_bytes = max_artifact, max_bytes
        self.retention, self.reference_seconds = retention, reference_seconds

    def _prepare(self):
        try:
            import fcntl  # noqa: F401 — ordinary Windows imports stay usable
        except ImportError:
            raise SavedProblem('unsupported_environment') from None
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.root != self.root.resolve() or not stat.S_ISDIR(self.root.lstat().st_mode):
            raise SavedProblem('storage_failed')

    def _open(self, name, flags=os.O_RDONLY):
        fd = os.open(self.root / name, flags | os.O_NOFOLLOW, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            os.close(fd)
            raise SavedProblem('storage_failed')
        return os.fdopen(fd, 'r+b' if flags & os.O_RDWR else 'rb')

    @contextlib.contextmanager
    def _locked(self):
        self._prepare()
        with self._open('.metadata.lock', os.O_RDWR | os.O_CREAT) as handle:
            _flock(handle)
            yield

    def _load(self):
        try:
            with self._open('index.json') as handle:
                raw = handle.read(256 * 1024 + 1)
            data = json.loads(raw)
            if (len(raw) > 256 * 1024 or data.get('schema') != SCHEMA
                    or not isinstance(data.get('hot'), dict)
                    or not isinstance(data.get('artifacts'), dict)):
                raise ValueError()
            return data
        except FileNotFoundError:
            return {'schema': SCHEMA, 'hot': {}, 'artifacts': {}}
        except (OSError, ValueError, TypeError):
            raise SavedProblem('storage_failed') from None

    def _atomic(self, name, raw):
        fd, temporary = tempfile.mkstemp(prefix='.write-', dir=self.root)
        try:
            with os.fdopen(fd, 'wb') as handle:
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

    def _save(self, data):
        self._atomic('index.json', json.dumps(data, sort_keys=True, ensure_ascii=False,
                                            separators=(',', ':'), allow_nan=False).encode())

    def _key(self, params):
        if (not isinstance(params, dict) or set(params) != {'project', 'namespace', 'date', 'period', 'producer'}
                or any(type(params[key]) is not str or not params[key] for key in params)
                or len(json.dumps(params).encode()) > 4096):
            raise SavedProblem('invalid_context')
        return digest({'schema': SCHEMA, 'params': params})

    def _prune(self, data, now, *, reserve=0):
        artifacts = data['artifacts']
        if any(type(name) is not str or not HASH.fullmatch(name) for name in artifacts):
            raise SavedProblem('storage_failed')
        # Account for interrupted publication and abandoned atomic writes too.
        # All _atomic callers hold this metadata lock; no live temp is swept.
        with os.scandir(self.root) as iterator:
            paths = []
            for path in iterator:
                paths.append(path)
                if len(paths) > 4096:
                    raise SavedProblem('capacity')
        for path in paths:
            orphan = path.name.endswith('.core') and path.name[:-5] not in artifacts
            temporary = path.name.startswith('.write-')
            if orphan or temporary:
                info = path.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise SavedProblem('storage_failed')
                os.unlink(path.path)
        active = {(entry.get('ready') or {}).get('artifact') for entry in data['hot'].values()
                  if entry['state'] == 'building'}
        sizes = {}
        for artifact, item in artifacts.items():
            try:
                info = (self.root / (artifact + '.core')).lstat()
            except FileNotFoundError:
                sizes[artifact] = 0
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise SavedProblem('storage_failed')
            if info.st_size != item['bytes']:
                # A damaged derived result must not block every other project.
                # Metadata lock owns this observed path; no Source file is read
                # or removed. Preserve pin records, invalidate matching pointer,
                # and let this lease drain its bounded repair after other keys.
                (self.root / (artifact + '.core')).unlink()
                for entry in data['hot'].values():
                    if (entry.get('ready') or {}).get('artifact') == artifact:
                        entry.update(state='pending', epoch=entry['epoch'] + 1)
                        entry.pop('ready', None)
                self._save(data)
                sizes[artifact] = 0
                continue
            sizes[artifact] = info.st_size
        total = sum(sizes.values())
        removals = []
        for artifact, item in sorted(list(artifacts.items()), key=lambda pair: pair[1]['used']):
            # Rollback cannot expire a reference or make an old build current.
            pinned = (item.get('pinned_until', 0) >= now or now < item['created']
                      or artifact in active)
            if pinned:
                continue
            if total + reserve <= self.max_bytes and now - item['used'] <= self.retention:
                continue
            if not HASH.fullmatch(artifact):
                raise SavedProblem('storage_failed')
            total -= sizes[artifact]
            removals.append(artifact)
        if total + reserve > self.max_bytes:
            # Refusal must not leave an unchanged index pointing at deleted
            # entries. Plan the entire eviction before deleting any indexed file.
            raise SavedProblem('capacity')
        for artifact in removals:
            (self.root / (artifact + '.core')).unlink(missing_ok=True)
            del artifacts[artifact]

    def _unreferenced(self, entry, data, now):
        ref = entry.get('ready') or {}
        artifact = data['artifacts'].get(ref.get('artifact')) or {}
        return artifact.get('pinned_until', 0) < now

    def _retire_obsolete(self, data, producer):
        """Producer is resolved by the server, never admitted from public JSON.

        The native deployment runs workers of one producer. Old-code tickets
        already fail the full producer Source gate; their pins cannot reserve
        all current hot/storage capacity for another hour after a deployment.
        A live build lease and current-producer references remain protected.
        """
        lease = self._claim_run_locked()
        try:
            removed = {key for key, entry in data['hot'].items()
                       if entry['params']['producer'] != producer
                       and (entry['state'] != 'building' or lease is not None)}
            for key in removed:
                del data['hot'][key]
            for item in data['artifacts'].values():
                if item['key'] in removed:
                    item['pinned_until'] = 0
        finally:
            if lease is not None:
                lease.close()

    def _admit_locked(self, data, params, now):
        key = self._key(params)
        hot = data['hot']
        if key not in hot:
            same = [k for k, v in hot.items() if v['params']['namespace'] == params['namespace']]
            while len(hot) >= self.max_hot or len(same) >= self.max_project_hot:
                candidates = same if len(same) >= self.max_project_hot else list(hot)
                removable = [k for k in candidates if hot[k]['state'] != 'building'
                             and self._unreferenced(hot[k], data, now)]
                if not removable:
                    raise SavedProblem('capacity')
                remove = min(removable, key=lambda k: hot[k]['used'])
                del hot[remove]
                same = [k for k in same if k != remove]
            hot[key] = {'params': params, 'used': now, 'epoch': 0, 'completed': -1,
                        'state': 'pending', 'attempted': 0}
        hot[key]['used'] = now
        return key, hot[key]

    def _claim_run_locked(self):
        handle = self._open('.build.lock', os.O_RDWR | os.O_CREAT)
        try:
            _flock(handle, wait=False)
            return handle
        except BlockingIOError:
            handle.close()
            return None

    def _kick_locked(self):
        handle = self._claim_run_locked()
        if handle is None:
            return
        try:
            threading.Thread(target=self._drain, args=(handle,), name='saved-report-core',
                             daemon=True).start()
        except BaseException:
            handle.close()
            raise

    @timing.measured('admission')
    def admit(self, params):
        """Register a bounded hot context. No Source reads or computations here."""
        with self._locked():
            data = self._load()
            self._retire_obsolete(data, params['producer'])
            key, entry = self._admit_locked(data, params, self.clock())
            admission_state = entry['state']
            if entry['state'] in {'error', 'uncached'}:
                entry.update(state='pending', epoch=entry['epoch'] + 1)
            self._save(data)
            pending = sum(item['state'] in {'pending', 'building'} for item in data['hot'].values())
            self._kick_locked()
        timing.event('queue', state=admission_state, pending=pending)
        return key

    def changed(self, project=None):
        """Post-success event, never an upload/admission acknowledgement.

        All hot aliases are conservatively invalidated: the selected namespace
        can have been merged/retargeted. At most16 bounded contexts are touched.
        This path never admits a cold context. No Source locks or recursive
        manifests are acquired by this callback.
        """
        if not (self.root / 'index.json').is_file():
            return
        with self._locked():
            data = self._load()
            if not data['hot']:
                return
            for entry in data['hot'].values():
                entry['epoch'] += 1
                if entry['state'] != 'building':
                    entry['state'] = 'pending'
            self._save(data)
            self._kick_locked()

    def invalidate(self, project=None):
        """Fence legacy references without scheduling an unsolicited rebuild.

        Published reports have their own weekly preparation. An explicitly
        running legacy build keeps its original invalidation/retry lifecycle;
        idle contexts, including work orphaned by a restart, stay stopped until
        another explicit legacy admission.
        """
        if not (self.root / 'index.json').is_file():
            return
        with self._locked():
            lease = self._claim_run_locked()
            try:
                data = self._load()
                for entry in data['hot'].values():
                    entry['epoch'] += 1
                    if entry['state'] != 'building' or lease is not None:
                        entry.update(state='error', failure='source_changed', completed=entry['epoch'])
                self._save(data)
            finally:
                if lease is not None:
                    lease.close()

    def resume(self, *, producer=None):
        """Native startup continuation. A kernel lease, never a TTL, owns work."""
        with self._locked():
            data = self._load()
            now = self.clock()
            recent = [dict(entry['params']) for entry in sorted(data['hot'].values(),
                      key=lambda item: item['used'], reverse=True)
                      if 0 <= now - entry['used'] <= self.retention][:self.max_hot]
            if producer is not None:
                self._retire_obsolete(data, producer)
                self._save(data)
            # _drain recovers building entries only after obtaining the lease.
            # Do not rewrite a live worker's state because its TTL elapsed.
            self._kick_locked()
            return recent

    @timing.measured('wait')
    def wait(self, params, *, admitted=False):
        key = self._key(params) if admitted else self.admit(params)
        # This wait runs only in the existing asynchronous viewer job worker.
        # The shared builder owns all expensive work and drains Source events.
        event = threading.Event()
        observed_state, observed_at = None, time.monotonic()
        while True:
            with self._locked():
                data = self._load()
                entry = data['hot'].get(key)
                if entry is None or entry['params'] != params:
                    raise SavedProblem('capacity')
                state, ref = entry['state'], entry.get('ready')
            if state != observed_state:
                now = time.monotonic()
                if observed_state is not None:
                    timing.event('wait_state', state=observed_state, seconds=now - observed_at)
                observed_state, observed_at = state, now
            if state in {'ready', 'uncached'} and ref:
                try:
                    self.read(ref, params=params, pin=True)
                except SavedProblem as exc:
                    if exc.code != 'source_changed':
                        raise
                    self._refresh(ref)
                else:
                    return {'_saved_core': ref, '_saved_params': params}
            elif state == 'error':
                raise SavedProblem(entry.get('failure', 'builder_failed'))
            event.wait(.1)

    def _refresh(self, ref):
        with self._locked():
            data = self._load()
            entry = data['hot'].get(ref['key'])
            if entry and entry['state'] in {'ready', 'uncached'} and entry.get('ready') == ref:
                entry.update(state='pending', epoch=entry['epoch'] + 1)
                self._save(data)
            self._kick_locked()

    @staticmethod
    def _file_stamp(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def _corrupt_locked(self, data, ref, observed):
        entry = data['hot'].get(ref['key'])
        path = self.root / (ref['artifact'] + '.core')
        try:
            matches = self._file_stamp(path.lstat()) == observed
        except FileNotFoundError:
            matches = True
        if entry and entry.get('ready') == ref and matches:
            # Derived corrupt output is replaceable; Original/Source bytes are
            # untouched. Do not remove a concurrently repaired different inode.
            path.unlink(missing_ok=True)
            entry.update(state='pending', epoch=entry['epoch'] + 1)
            entry.pop('ready', None)
            self._save(data)
            self._kick_locked()

    def _corrupt(self, ref, observed):
        with self._locked():
            data = self._load()
            self._corrupt_locked(data, ref, observed)

    def pin(self, ref):
        with self._locked():
            data = self._load()
            item = self._artifact(data, ref)
            item['pinned_until'] = max(item.get('pinned_until', 0), self.clock() + self.reference_seconds)
            self._save(data)

    @staticmethod
    def _artifact(data, ref):
        if (not isinstance(ref, dict) or set(ref) != {'key', 'generation', 'artifact'}
                or any(not HASH.fullmatch(str(ref.get(k, ''))) for k in ref)):
            raise SavedProblem('storage_failed')
        item = data['artifacts'].get(ref['artifact'])
        if not item or item['key'] != ref['key'] or item['generation'] != ref['generation']:
            raise SavedProblem('source_changed')
        return item

    @timing.measured('read')
    def read(self, ref, *, params, pin=False):
        """Freshness and JSON decoding are outside both global metadata locks."""
        key = self._key(params)
        if not isinstance(ref, dict) or ref.get('key') != key:
            raise SavedProblem('source_changed')
        with timing.span('read_capture_before'):
            before = self.capture(params)
        if before.digest != ref.get('generation'):
            raise SavedProblem('source_changed')
        with self._locked():
            data = self._load()
            item = dict(self._artifact(data, ref))
            entry = data['hot'].get(key)
            if (not entry or entry['params'] != params or entry.get('ready') != ref
                    or entry['state'] not in {'ready', 'uncached'} or entry['epoch'] != entry['completed']
                    or self.clock() < item['created']):
                raise SavedProblem('source_changed')
            epoch = entry['epoch']
            try:
                handle = self._open(ref['artifact'] + '.core')
            except OSError:
                entry.update(state='pending', epoch=entry['epoch'] + 1)
                entry.pop('ready', None)
                self._save(data)
                self._kick_locked()
                raise SavedProblem('source_changed') from None
            observed = self._file_stamp(os.fstat(handle.fileno()))
            if observed[2] != item['bytes']:
                handle.close()
                self._corrupt_locked(data, ref, observed)
                raise SavedProblem('source_changed')
            if pin:
                # Pin while the SAME immutable ref is opened and checked. No
                # read→pin eviction gap can strand a newly admitted viewer.
                data['artifacts'][ref['artifact']]['pinned_until'] = max(
                    item.get('pinned_until', 0), self.clock() + self.reference_seconds)
                self._save(data)
        with timing.span('artifact_decode'):
            with handle:
                raw = handle.read(self.max_artifact + 1)
            if len(raw) != item['bytes'] or hashlib.sha256(raw).hexdigest() != item['sha256']:
                self._corrupt(ref, observed)
                raise SavedProblem('source_changed')
            try:
                value = json.loads(raw)
            except (ValueError, RecursionError):
                self._corrupt(ref, observed)
                raise SavedProblem('source_changed') from None
        with timing.span('read_capture_after'):
            after = self.capture(params)
        if after != before:
            raise SavedProblem('source_changed')
        with self._locked():
            data = self._load()
            self._artifact(data, ref)
            entry = data['hot'].get(key)
            if (not entry or entry['params'] != params or entry.get('ready') != ref
                    or entry['state'] not in {'ready', 'uncached'} or entry['epoch'] != epoch
                    or entry['completed'] != epoch):
                raise SavedProblem('source_changed')
            data['artifacts'][ref['artifact']]['used'] = self.clock()
            self._save(data)
        return value

    @timing.measured('drain')
    def _drain(self, lease):
        """One global native worker; completion drains the newest dirty intent.

        An event while any build is running only advances persisted epochs.
        The lease owner checks those epochs after EVERY completion, including
        the second/superseding build. Fair selection prevents a noisy key from
        starving other hot contexts. There is no external scheduler/watch.
        """
        try:
            while True:
                with self._locked():
                    data = self._load()
                    pending = [(k, e) for k, e in data['hot'].items()
                               if e['state'] in {'pending', 'building'}]
                    if not pending:
                        # Release while metadata remains locked: an event cannot
                        # observe a busy lease and then strand its new intent.
                        lease.close()
                        return
                    key, entry = min(pending, key=lambda pair: (pair[1]['attempted'], pair[0]))
                    params, epoch = dict(entry['params']), entry['epoch']
                    if entry.get('attempt_epoch') != epoch:
                        entry.update(attempt_epoch=epoch, self_retries=0)
                    entry.update(state='building', attempted=self.clock())
                    self._save(data)
                timing.event('queue', state='building', pending=len(pending))
                try:
                    with timing.span('normalize'):
                        self.normalize(params)
                    # Existing legal initialization may commit authoritative
                    # seeded cases and emit native Source events. Adopt that
                    # newest requested epoch BEFORE pinning/building; none of
                    # those writes is hidden or treated as derived cache output.
                    with self._locked():
                        data = self._load()
                        entry = data['hot'].get(key)
                        if not entry or entry['params'] != params:
                            raise SavedProblem('source_changed')
                        epoch = entry['epoch']
                        if entry.get('attempt_epoch') != epoch:
                            entry.update(attempt_epoch=epoch, self_retries=0)
                        self._save(data)
                    with timing.span('build_capture_before'):
                        before = self.capture(params)
                    # A post-commit event may not change relevant bytes. Avoid
                    # recalculation after proving those complete inputs equal.
                    with self._locked():
                        data = self._load()
                        ready = data['hot'][key].get('ready')
                        existing = data['artifacts'].get((ready or {}).get('artifact'))
                        if existing and self.clock() < existing['created']:
                            raise SavedProblem('clock_changed')
                        reused = bool(ready and existing and existing.get('reusable', True)
                                      and ready['generation'] == before.digest
                                      and data['hot'][key]['epoch'] == epoch)
                        if reused:
                            data['hot'][key].update(state='ready', completed=epoch)
                            self._save(data)
                        else:
                            self._prune(data, self.clock(), reserve=self.max_artifact)
                            self._save(data)
                    if reused:
                        timing.event('cache_hit', cacheable=True)
                        continue
                    with timing.span('native_build'):
                        value = self.build(params)
                    reusable = not isinstance(value, Uncacheable)
                    if not reusable:
                        value = value.value
                    raw = json.dumps(value, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')).encode()
                    if not 0 < len(raw) <= self.max_artifact:
                        raise SavedProblem('result_too_large')
                    with timing.span('build_capture_after'):
                        after = self.capture(params)
                    if before != after:
                        raise SavedProblem('source_changed')
                    sha256 = hashlib.sha256(raw).hexdigest()
                    artifact = digest([key, before.digest, sha256, reusable])
                    ref = {'key': key, 'generation': before.digest, 'artifact': artifact}
                    with self._locked():
                        data = self._load()
                        entry = data['hot'].get(key)
                        if not entry or entry['params'] != params or entry['epoch'] != epoch:
                            raise SavedProblem('source_changed')
                        self._prune(data, self.clock(), reserve=len(raw))
                        # Artifact durability precedes the pointer. A crash here
                        # leaves an unreferenced file, never a published half DTO.
                        self._atomic(artifact + '.core', raw)
                        now = self.clock()
                        previous = data['artifacts'].get(artifact) or {}
                        data['artifacts'][artifact] = {'key': key, 'generation': before.digest,
                            'created': now, 'used': now, 'bytes': len(raw),
                            'pinned_until': previous.get('pinned_until', 0),
                            'sha256': sha256, 'reusable': reusable}
                        entry.update(ready=ref, state='ready' if reusable else 'uncached', completed=epoch)
                        entry.pop('failure', None)
                        self._save(data)
                    timing.event('build_result', state='ready' if reusable else 'uncached', cacheable=reusable)
                except Exception as exc:
                    code = ('ineligible' if isinstance(exc, Ineligible) else
                            exc.code if isinstance(exc, SavedProblem) else 'builder_failed')
                    with self._locked():
                        data = self._load()
                        entry = data['hot'].get(key)
                        if entry:
                            newer = entry['epoch'] != epoch
                            if code == 'source_changed' and not newer:
                                entry['self_retries'] = entry.get('self_retries', 0) + 1
                            retry = code == 'source_changed' and entry.get('self_retries', 0) < 2
                            entry.update(state='pending' if newer or retry else 'error',
                                         failure=code, completed=epoch)
                            self._save(data)
                    timing.event('build_result', state=entry['state'] if entry else 'other', failures=[code])
        finally:
            lease.close()
