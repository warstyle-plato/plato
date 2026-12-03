"""Closed source-only native replay capture. No parser, financial seal or writes.

The HTTP caller authenticates before calling this module and again after its
final checks. A generation is an export metadata observation, never a native
job/source/financial seal. Only the existing native aliases lock may be created.
"""
from __future__ import annotations

import base64
import contextlib
from dataclasses import dataclass
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import threading

import developaid_monitor as monitor
import developaid_monitor_ledgers as ledgers
import developaid_monitor_original_archive as original

SCHEMA = 'contracts-native-source-export-v1'
PURPOSE = 'contracts_native_replay_v1'
MAX_REQUEST = 65536
MAX_FILES = 2048
MAX_ENTRIES = 4096
MAX_PEERS = 256
MAX_DIRECTORIES = 272
MAX_MANIFESTS = 32
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_PART_BYTES = 4 * 1024 * 1024
MAX_FRAGMENTS = 64
MAX_PARTS = 128
MAX_CREDENTIAL_BYTES = 16384
HALO = MAX_CREDENTIAL_BYTES - 1
MAX_PART_IO = 7471046
MAX_ANCHOR_IO = 1179654
MAX_CATALOG_RESPONSE = 2 * 1024 * 1024
MAX_PART_RESPONSE = 6 * 1024 * 1024
MAX_FINISH_RESPONSE = 16384
_SLOT = threading.BoundedSemaphore(1)
_HASH = re.compile(r'[0-9a-f]{64}\Z')
_SNAPSHOT = re.compile(r'\d{4}-\d{2}-\d{2}-[0-9a-f]{64}\Z')
_ROOT_FILES = {
    'contract_identity_decisions.jsonl': ('identity_journal', 1024 * 1024),
    'contract_execution_book_choices.jsonl': ('execution_book_journal', 1024 * 1024),
    'cumulative_header_dates.json': ('header_dates', 4 * 1024 * 1024),
    'cumulative_terms.json': ('contract_terms', 4 * 1024 * 1024),
    'contract_links.json': ('work_links', 4 * 1024 * 1024),
    'contractors.json': ('declared_contractors', 4 * 1024 * 1024),
    'contract_pdf_sources.json': ('pdf_registry', 2 * 1024 * 1024),
}
_FAMILIES = ('cumulative', 'contract_documents', 'estimate', 'retention', 'daily')


class BootstrapProblem(ValueError):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


class _Lease:
    def __init__(self):
        if not _SLOT.acquire(blocking=False):
            _deny('source_busy', 409)
        self.active = True
        self._lock = threading.Lock()
        self._closing = False
        self._operations = 0

    def _release(self):
        if self.active and self._closing and self._operations == 0:
            self.active = False
            _SLOT.release()

    def close(self):
        with self._lock:
            self._closing = True
            self._release()

    @contextlib.contextmanager
    def work(self):
        # A cancelled ASGI waiter must not release a still-running native
        # thread's admission. The final active worker releases deferred close.
        with self._lock:
            if not self.active or self._closing:
                _deny('source_busy', 409)
            self._operations += 1
        try:
            yield
        finally:
            with self._lock:
                self._operations -= 1
                self._release()


def admit():
    """Auth-first HTTP caller holds this through its complete response lifecycle."""
    return _Lease()


def _deny(code='unsafe_source', status=503):
    raise BootstrapProblem(status, code)


def _changed():
    _deny('source_changed', 409)


def _limit():
    _deny('resource_limit', 413)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def _digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _day(value):
    try:
        return isinstance(value, str) and dt.date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _snapshot(value):
    return bool(_SNAPSHOT.fullmatch(value) and _day(value[:10]))


class _Budget:
    def __init__(self, cap):
        self.cap, self.reserved = cap, 0

    def reserve(self, count):
        if count < 0 or count > self.cap - self.reserved:
            _limit()
        self.reserved += count


@dataclass(frozen=True)
class Capture:
    frame: dict
    reflection_buffers: tuple[bytes, ...]
    response_limit: int
    reserved_content_io: int


@dataclass(frozen=True)
class _Member:
    root: str
    path: str
    kind: str
    cap: int
    directory: int
    name: str
    pin: tuple
    name_sha: str | None = None

    @property
    def size(self):
        return self.pin[4]


class _Locator:
    def __init__(self, project, budget):
        self.project, self.budget = project, budget
        self.fds, self.lock = [], None

    def directory(self, path, parent=None):
        if len(self.fds) >= MAX_DIRECTORIES:
            _limit()
        fd = original._open_directory(path, parent=parent)
        self.fds.append(fd)
        return fd

    def alias_read(self):
        self.budget.reserve(original.MAX_ALIAS_BYTES + 1)
        raw, pin = original._read_at(self.base_fd, '.aliases.json', original.MAX_ALIAS_BYTES, optional=True)
        if raw is not None:
            # The native aliases reader reads UTF-8 text. json.loads(bytes)
            # alone would also accept UTF-16/32 and a BOM with different roots.
            raw.decode('utf-8')
            if raw.startswith(b'\xef\xbb\xbf'):
                _deny()
        return raw, pin

    def __enter__(self):
        try:
            self.configured = Path(monitor._SNAPSHOT_DIR)
            if monitor._ALIASES_FILE != '.aliases.json':
                _deny()
            self.base = Path(os.path.abspath(self.configured))
            self.parent_fd = self.directory(self.base.parent)
            self.base_fd = self.directory(self.base)
            self.lock = os.open('.aliases.lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                                0o600, dir_fd=self.base_fd)
            info = os.fstat(self.lock)
            original._regular(info)
            self.lock_pin = original._pin(info)
            present = original._at(self.base_fd, '.aliases.lock')
            if present is None or original._pin(present) != self.lock_pin:
                _changed()
            try:
                fcntl.flock(self.lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                _deny('source_busy', 409)
            # The only permitted creation precedes these directory pins.
            self.parent_pin = original._pin(os.fstat(self.parent_fd))
            self.base_pin = original._pin(os.fstat(self.base_fd))
            self.parent_real = os.path.realpath(self.base.parent)
            self.base_real = os.path.realpath(self.base)
            self.aliases, self.alias_pin = self.alias_read()
            self.namespace = original._selected_slug(project=self.project, raw=self.aliases,
                alias_pin=self.alias_pin, configured=self.configured)
            self.path = original._safe_project_path(self.base, self.namespace)
            if len(self.namespace.encode()) > 255:
                _deny()
            self.project_fd = self.directory(self.namespace, self.base_fd)
            self.project_pin = original._pin(os.fstat(self.project_fd))
            self.project_real = os.path.realpath(self.path)
            self.check()
            return self
        except BaseException:
            self.close()
            raise

    def check(self):
        if Path(monitor._SNAPSHOT_DIR) != self.configured or monitor._ALIASES_FILE != '.aliases.json':
            _changed()
        original._check_path(self.path, self.project_fd, self.project_pin, self.project_real)
        original._check_path(self.base, self.base_fd, self.base_pin, self.base_real)
        original._check_path(self.base.parent, self.parent_fd, self.parent_pin, self.parent_real)
        present = original._at(self.base_fd, '.aliases.lock')
        if (present is None or original._pin(present) != self.lock_pin
                or original._pin(os.fstat(self.lock)) != self.lock_pin):
            _changed()
        alias = original._at(self.base_fd, '.aliases.json')
        if (None if alias is None else original._pin(alias)) != self.alias_pin:
            _changed()

    def final_aliases(self):
        raw, pin = self.alias_read()
        if (raw, pin) != (self.aliases, self.alias_pin):
            _changed()
        if original._selected_slug(self.project, raw, pin, self.configured) != self.namespace:
            _changed()
        return raw

    def close(self):
        if self.lock is not None:
            try:
                fcntl.flock(self.lock, fcntl.LOCK_UN)
            finally:
                os.close(self.lock)
                self.lock = None
        for fd in reversed(self.fds):
            os.close(fd)
        self.fds.clear()

    def __exit__(self, *args):
        self.close()


class _Inventory:
    def __init__(self, locator):
        self.locator = locator
        self.directories = {'': (locator.project_fd, locator.project_pin)}
        self.walks = 0

    def _entries(self, directory):
        result = []
        with os.scandir(directory) as stream:
            for item in stream:
                self.entries += 1
                if self.entries > MAX_ENTRIES:
                    _limit()
                result.append(item.name)
        return sorted(result)

    def _directory(self, path, parent, name, final):
        info = original._at(parent, name)
        self.presence.append({'path': path, 'present': info is not None})
        if info is None:
            if path in self.directories:
                _changed()
            return None
        if not stat.S_ISDIR(info.st_mode):
            _deny()
        pin = original._pin(info)
        if final:
            if path not in self.directories:
                _changed()
            fd, expected = self.directories[path]
            if pin != expected or original._pin(os.fstat(fd)) != expected:
                _changed()
        else:
            fd = self.locator.directory(name, parent)
            if original._pin(os.fstat(fd)) != pin:
                _changed()
            self.directories[path] = fd, pin
        self.directory_pins.append((path, pin))
        return fd

    def _file(self, root, path, kind, cap, directory, name, *, name_sha=None, optional=False):
        info = original._at(directory, name)
        if info is None:
            if not optional:
                _changed()
            self.absent.append({'root': root, 'path': path})
            return
        original._regular(info)
        if info.st_size > cap:
            _limit()
        self.total += info.st_size
        if len(self.members) == MAX_FILES or self.total > MAX_TOTAL_BYTES:
            _limit()
        self.members.append(_Member(root, path, kind, cap, directory, name,
                                    original._pin(info), name_sha))

    def _dated_family(self, family, fd):
        for name in self._entries(fd):
            stem, suffix = os.path.splitext(name)
            eligible = suffix == '.json' or suffix == '.xlsx' and family != 'daily'
            if not eligible:
                continue
            if not _day(stem):
                _deny('unsupported_source_name', 409)
            cap = 4 * 1024 * 1024 if family == 'daily' else 16 * 1024 * 1024 if suffix == '.xlsx' else 65536
            self._file('project', family + '/' + name, family, cap, fd, name)

    def scan(self, final=False):
        self.walks += 1
        if self.walks != (2 if final else 1):
            _deny()
        self.members, self.presence, self.absent = [], [{'path': '', 'present': True}], []
        self.directory_pins = [('', self.locator.project_pin)]
        self.entries, self.total = 0, 0
        root = self.locator.project_fd
        self._entries(root)  # Count all root names; excluded trees are never traversed/stat'ed.
        self._file('base', '.aliases.json', 'aliases', 65536, self.locator.base_fd, '.aliases.json', optional=True)
        for name, (kind, cap) in sorted(_ROOT_FILES.items()):
            self._file('project', name, kind, cap, root, name, optional=True)
        peers, manifests = 0, set()
        for family in _FAMILIES:
            fd = self._directory(family, root, family, final)
            if fd is None:
                if family == 'cumulative':
                    self.absent.append({'root': 'project', 'path': 'cumulative/.snapshot-activity.json'})
                continue
            if family in {'estimate', 'retention', 'daily'}:
                self._dated_family(family, fd)
            elif family == 'cumulative':
                self._file('project', 'cumulative/.snapshot-activity.json', 'activity', 262144,
                           fd, '.snapshot-activity.json', optional=True)
                for name in self._entries(fd):
                    if name == '.snapshot-activity.json':
                        continue
                    stem, suffix = os.path.splitext(name)
                    if suffix not in {'.json', '.zip'}:
                        continue
                    if not _snapshot(stem):
                        _deny('unsupported_source_name', 409)
                    if suffix == '.json':
                        manifests.add(stem)
                        if len(manifests) > MAX_MANIFESTS:
                            _limit()
                    self._file('project', family + '/' + name,
                               'cumulative_manifest' if suffix == '.json' else 'cumulative_original',
                               24 * 1024 * 1024 if suffix == '.json' else 2 * 1024 * 1024,
                               fd, name, name_sha=stem[11:] if suffix == '.zip' else None)
            else:
                for identifier in self._entries(fd):
                    if not _HASH.fullmatch(identifier):
                        continue
                    peers += 1
                    if peers > MAX_PEERS:
                        _limit()
                    card_path = family + '/' + identifier
                    card = self._directory(card_path, fd, identifier, final)
                    if card is None:
                        _changed()
                    for name in self._entries(card):
                        stem, suffix = os.path.splitext(name)
                        special = name in {'links.json', 'gpr-events.json'}
                        if not special and suffix not in {'.json', '.pdf'}:
                            continue
                        if not special and not _HASH.fullmatch(stem):
                            _deny('unsupported_source_name', 409)
                        cap = 4 * 1024 * 1024 if special else 20 * 1024 * 1024 if suffix == '.pdf' else 16 * 1024 * 1024
                        self._file('project', card_path + '/' + name,
                                   'document_binding' if special else 'document_original' if suffix == '.pdf' else 'document_record',
                                   cap, card, name, name_sha=stem if suffix == '.pdf' else None)
        self.members.sort(key=lambda member: (member.root, member.path))
        self.presence.sort(key=lambda entry: entry['path'])
        self.absent.sort(key=lambda entry: (entry['root'], entry['path']))
        self.state = {'files': [(m.root, m.path, m.kind, m.pin) for m in self.members],
                      'directories': sorted(self.directory_pins), 'presence': self.presence, 'absent': self.absent}
        return self.state

    def activity(self, budget):
        budget.reserve(2 * (262144 + 1))
        cumulative = self.directories.get('cumulative')
        if cumulative is not None:
            result = original._activity(cumulative[0])
            observed = next((m.pin for m in self.members if m.kind == 'activity'), None)
            if result[1] != observed:
                _changed()
            return result
        # Native _activity itself establishes the empty-history semantics of a
        # genuinely absent fixed cumulative directory. No file is manufactured.
        if original._at(self.locator.project_fd, 'cumulative') is not None:
            _changed()
        proc = Path('/proc/self/fd') / str(self.locator.project_fd)
        if original._pin(proc.stat()) != original._pin(os.fstat(self.locator.project_fd)):
            _deny()
        # This is the native validator's exact FileNotFoundError result. Do
        # not traverse a formerly absent mutable suffix: an uncooperative
        # symlink creation must never make us read outside the held directory.
        if original._at(self.locator.project_fd, 'cumulative') is not None:
            _changed()
        return {'schema': 1, 'events': []}, None, None


def _plan(members):
    parts, fragments, size = [], [], 0

    def flush():
        nonlocal fragments, size
        if fragments:
            parts.append({'index': len(parts), 'bytes': size, 'fragments': fragments})
            fragments, size = [], 0
            if len(parts) > MAX_PARTS:
                _limit()

    for identifier, member in enumerate(members):
        offset = 0
        while offset < member.size or member.size == 0 and offset == 0:
            if size == MAX_PART_BYTES or len(fragments) == MAX_FRAGMENTS:
                flush()
            count = min(member.size - offset, MAX_PART_BYTES - size)
            fragments.append({'file_id': identifier, 'offset': offset, 'bytes': count})
            size += count
            offset += count
            if member.size == 0:
                break
    flush()
    return parts


def _fragments(members, part, budget):
    retained, buffers, frames = [], [], []
    try:
        for piece in part['fragments']:
            member = members[piece['file_id']]
            descriptor = os.open(member.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=member.directory)
            retained.append((descriptor, member))
            info = os.fstat(descriptor)
            original._regular(info)
            if original._pin(info) != member.pin:
                _changed()
            start = max(0, piece['offset'] - HALO)
            end = min(member.size, piece['offset'] + piece['bytes'] + HALO)
            read_size = end - start + 1
            budget.reserve(read_size)
            os.lseek(descriptor, start, os.SEEK_SET)
            raw = os.read(descriptor, read_size)
            expected = min(member.size - start, read_size)
            if len(raw) != expected or original._pin(os.fstat(descriptor)) != member.pin:
                _changed()
            # An extra interior byte is legitimate; it is not file overflow.
            halo = raw[:end - start]
            payload_start = piece['offset'] - start
            payload = halo[payload_start:payload_start + piece['bytes']]
            if len(payload) != piece['bytes']:
                _changed()
            buffers.append(halo)
            frames.append({**piece, 'sha256': hashlib.sha256(payload).hexdigest(),
                           'content_base64': base64.b64encode(payload).decode('ascii')})
        yield frames, buffers, retained
    finally:
        for descriptor, _ in retained:
            os.close(descriptor)


_fragments = contextlib.contextmanager(_fragments)


def _pins(retained):
    for descriptor, member in retained:
        present = original._at(member.directory, member.name)
        if (present is None or original._pin(present) != member.pin
                or original._pin(os.fstat(descriptor)) != member.pin):
            _changed()


def _runtime(value):
    if (not isinstance(value, dict) or set(value) != {'version', 'commit'}
            or any(not isinstance(v, str) or not v or len(v.encode()) > 64 for v in value.values())):
        _deny()
    return dict(value)


def capture(project, operation, *, runtime, expected_generation='', part_index=None, _lease=None):
    """One bounded source observation; authentication belongs to its caller."""
    if (not isinstance(project, str) or not project.strip() or len(project) > 200
            or not isinstance(operation, str) or operation not in {'catalog', 'part', 'finish'}):
        _deny('invalid_request', 422)
    if operation != 'catalog' and (not isinstance(expected_generation, str) or not _HASH.fullmatch(expected_generation)):
        _deny('invalid_request', 422)
    if operation == 'part' and (type(part_index) is not int or not 0 <= part_index < MAX_PARTS):
        _deny('invalid_request', 422)
    own_lease = _lease is None
    lease = admit() if own_lease else _lease
    if not isinstance(lease, _Lease) or not lease.active:
        _deny()
    try:
        with lease.work():
            return _capture(project.strip(), operation, _runtime(runtime), expected_generation, part_index)
    except BootstrapProblem:
        raise
    except original.OriginalArchiveProblem as exc:
        _deny('resource_limit' if exc.status == 413 else 'source_changed' if exc.status == 409 else 'source_missing' if exc.status == 404 else 'unsafe_source', exc.status)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError, ledgers.LedgerProblem):
        _deny()
    finally:
        if own_lease:
            lease.close()


def _capture(project, operation, runtime, expected_generation, part_index):
    budget = _Budget(MAX_PART_IO if operation == 'part' else MAX_ANCHOR_IO)
    with _Locator(project, budget) as locator:
        inventory = _Inventory(locator)
        state = inventory.scan()
        members = list(inventory.members)
        directories, absent = list(inventory.presence), list(inventory.absent)
        activity = inventory.activity(budget)
        alias_member = next((m.pin for m in members if m.kind == 'aliases'), None)
        if alias_member != locator.alias_pin:
            _changed()
        generation = _digest({'domain': SCHEMA, 'project': project, 'namespace': locator.namespace,
                              'runtime': runtime, 'configured_base': str(locator.configured),
                              'inventory': state, 'aliases': hashlib.sha256(locator.aliases).hexdigest() if locator.aliases is not None else None,
                              'activity': hashlib.sha256(activity[2]).hexdigest() if activity[2] is not None else None})
        if operation != 'catalog' and generation != expected_generation:
            _changed()
        parts = _plan(members)
        if operation == 'part' and part_index >= len(parts):
            _deny('invalid_request', 422)
        frame = {'schema': SCHEMA, 'purpose': PURPOSE, 'operation': operation, 'project': project,
                 'namespace': locator.namespace, 'runtime': runtime, 'generation': generation,
                 'financial_acceptance': False}
        totals = {'files': len(members), 'logical_bytes': sum(m.size for m in members), 'parts': len(parts)}
        buffers = [raw for raw in (locator.aliases, activity[2]) if raw is not None]
        selected = _fragments(members, parts[part_index], budget) if operation == 'part' else contextlib.nullcontext(([], [], []))
        with selected as (fragments, halos, retained):
            buffers.extend(halos)
            if operation == 'catalog':
                frame.update(directories=directories, absent_files=absent, parts=parts, totals=totals,
                    files=[{'id': index, 'root': m.root, 'path': m.path, 'kind': m.kind,
                            'bytes': m.size, 'name_sha256': m.name_sha} for index, m in enumerate(members)])
                limit = MAX_CATALOG_RESPONSE
            elif operation == 'part':
                frame.update(part_index=part_index, payload_bytes=parts[part_index]['bytes'], fragments=fragments)
                limit = MAX_PART_RESPONSE
            else:
                frame.update(source_generation_unchanged=True, totals=totals)
                limit = MAX_FINISH_RESPONSE
            final_activity = inventory.activity(budget)
            if final_activity != activity:
                _changed()
            locator.final_aliases()  # LAST content read in every operation.
            final_state = inventory.scan(final=True)  # Exactly the second complete walk.
            if final_state != state:
                _changed()
            _pins(retained)
            locator.check()
            for _, (descriptor, pin) in inventory.directories.items():
                if original._pin(os.fstat(descriptor)) != pin:
                    _changed()
            return Capture(frame, tuple(buffers), limit, budget.reserved)


def _shape(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        _limit()


def _text(value, cap):
    if not isinstance(value, str) or len(value) > cap or len(value.encode()) > cap:
        _limit()


def _integer(value, cap):
    if type(value) is not int or not 0 <= value <= cap:
        _limit()


def _piece(value):
    _shape(value, 'file_id offset bytes')
    _integer(value['file_id'], MAX_FILES - 1)
    _integer(value['offset'], 24 * 1024 * 1024)
    _integer(value['bytes'], MAX_PART_BYTES)


def _preflight(frame):
    """All variable strings, collections and scalar fields have fixed bounds."""
    common = 'schema purpose operation project namespace runtime generation financial_acceptance '
    operation = frame.get('operation') if isinstance(frame, dict) else None
    extra = {'catalog': 'directories absent_files files parts totals',
             'part': 'part_index payload_bytes fragments',
             'finish': 'source_generation_unchanged totals'}
    if not isinstance(operation, str) or operation not in extra:
        _limit()
    _shape(frame, common + extra[operation])
    if frame['schema'] != SCHEMA or frame['purpose'] != PURPOSE or frame['financial_acceptance'] is not False:
        _limit()
    _text(frame['project'], 800)
    _text(frame['namespace'], 255)
    _runtime(frame['runtime'])
    if not isinstance(frame['generation'], str) or not _HASH.fullmatch(frame['generation']):
        _limit()
    if operation != 'part':
        totals = frame['totals']
        _shape(totals, 'files logical_bytes parts')
        _integer(totals['files'], MAX_FILES)
        _integer(totals['logical_bytes'], MAX_TOTAL_BYTES)
        _integer(totals['parts'], MAX_PARTS)
    if operation == 'catalog':
        if any(not isinstance(frame[name], list) for name in ('files', 'directories', 'parts', 'absent_files')):
            _limit()
        files, parts = frame['files'], frame['parts']
        if (len(files) > MAX_FILES or len(frame['directories']) > MAX_DIRECTORIES
                or len(parts) > MAX_PARTS or len(frame['absent_files']) > 16):
            _limit()
        for item in frame['directories']:
            _shape(item, 'path present')
            _text(item['path'], 200)
            if type(item['present']) is not bool:
                _limit()
        for item in frame['absent_files']:
            _shape(item, 'root path')
            _text(item['path'], 200)
            if item['root'] not in {'base', 'project'}:
                _limit()
        for index, item in enumerate(files):
            _shape(item, 'id root path kind bytes name_sha256')
            _text(item['path'], 200)
            _text(item['kind'], 40)
            _integer(item['bytes'], 24 * 1024 * 1024)
            if item['id'] != index or type(item['id']) is not int or item['root'] not in {'base', 'project'}:
                _limit()
            if item['name_sha256'] is not None and (not isinstance(item['name_sha256'], str) or not _HASH.fullmatch(item['name_sha256'])):
                _limit()
        offsets, seen, last, count = [0] * len(files), set(), -1, 0
        for index, part in enumerate(parts):
            _shape(part, 'index bytes fragments')
            _integer(part['bytes'], MAX_PART_BYTES)
            if part['index'] != index or type(part['index']) is not int or not isinstance(part['fragments'], list) or not 1 <= len(part['fragments']) <= MAX_FRAGMENTS:
                _limit()
            amount = 0
            for piece in part['fragments']:
                _piece(piece)
                identifier = piece['file_id']
                if identifier >= len(files) or identifier < last or piece['offset'] != offsets[identifier]:
                    _limit()
                last = identifier
                offsets[identifier] += piece['bytes']
                if offsets[identifier] > files[identifier]['bytes'] or piece['bytes'] == 0 and identifier in seen:
                    _limit()
                seen.add(identifier)
                amount += piece['bytes']
                count += 1
            if amount != part['bytes']:
                _limit()
        if (count > MAX_FILES + MAX_TOTAL_BYTES // MAX_PART_BYTES or len(seen) != len(files)
                or offsets != [item['bytes'] for item in files]
                or frame['totals'] != {'files': len(files), 'logical_bytes': sum(offsets), 'parts': len(parts)}):
            _limit()
    elif operation == 'part':
        fragments = frame['fragments']
        _integer(frame['part_index'], MAX_PARTS - 1)
        _integer(frame['payload_bytes'], MAX_PART_BYTES)
        if not isinstance(fragments, list) or not 1 <= len(fragments) <= MAX_FRAGMENTS:
            _limit()
        for item in fragments:
            _shape(item, 'file_id offset bytes sha256 content_base64')
            _piece({key: item[key] for key in ('file_id', 'offset', 'bytes')})
            if (not isinstance(item['sha256'], str) or not _HASH.fullmatch(item['sha256'])
                    or not isinstance(item['content_base64'], str)
                    or len(item['content_base64']) != 4 * ((item['bytes'] + 2) // 3)
                    or not item['content_base64'].isascii()):
                _limit()
        if (sum(item['bytes'] for item in fragments) != frame['payload_bytes']
                or sum(len(item['content_base64']) for item in fragments) > 4 * ((MAX_PART_BYTES + 2) // 3) + 4 * MAX_FRAGMENTS):
            _limit()
    elif frame['source_generation_unchanged'] is not True:
        _limit()
    return {'catalog': MAX_CATALOG_RESPONSE, 'part': MAX_PART_RESPONSE, 'finish': MAX_FINISH_RESPONSE}[operation]


def encode(captured, *, _lease=None):
    if _lease is not None:
        if not isinstance(_lease, _Lease):
            _deny()
        with _lease.work():
            return _encode(captured)
    return _encode(captured)


def _encode(captured):
    """Bound every frame before materializing serialized output."""
    frame = captured.frame
    if _preflight(frame) != captured.response_limit:
        _limit()
    target = bytearray()
    for piece in json.JSONEncoder(ensure_ascii=False, separators=(',', ':'), allow_nan=False).iterencode(frame):
        encoded = piece.encode()
        if len(encoded) > captured.response_limit - len(target):
            _limit()
        target.extend(encoded)
    return bytes(target)
