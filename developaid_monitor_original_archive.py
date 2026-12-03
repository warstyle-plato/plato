"""Bounded, private retrieval of one retained original; never a financial seal.

The HTTP caller checks the current administrator before invoking this module.
Only the existing native global lock file may be created. Source contents and
the native namespace/activity/reader policies are never changed.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat

import developaid_contract_identity_store as identity
import developaid_monitor as monitor
import developaid_monitor_ledgers as ledgers

MAX_ORIGINAL_BYTES = 2 * 1024 * 1024
MAX_ALIAS_BYTES = 64 * 1024
MAX_ACTIVITY_BYTES = 256 * 1024
MAX_ENTRIES = 144
MAX_SNAPSHOTS = 32
MAX_CONTENT_IO = 2 * (MAX_ALIAS_BYTES + 1) + 4 * (MAX_ACTIVITY_BYTES + 1) + MAX_ORIGINAL_BYTES + 1
_ALIASES = '.aliases.json'
_LOCK = '.aliases.lock'
_ACTIVITY = '.snapshot-activity.json'
_SNAPSHOT = re.compile(r'\d{4}-\d{2}-\d{2}-[0-9a-f]{64}\Z')
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class OriginalArchiveProblem(ValueError):
    def __init__(self, status: int, detail: str):
        self.status = status
        super().__init__(detail)


def _changed():
    raise OriginalArchiveProblem(409, 'Сохранённые источники изменились. Обновите список архивов и повторите получение оригинала.')


def _invalid():
    raise OriginalArchiveProblem(503, 'Сохранённые источники не подтверждены. Получение оригинала остановлено.')


def _missing():
    raise OriginalArchiveProblem(404, 'Сохранённый оригинал архива не найден.')


def _large():
    raise OriginalArchiveProblem(413, 'Сохранённые данные превышают предел безопасной выгрузки оригинала.')


def _pin(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size,
            info.st_mtime_ns, info.st_ctime_ns)


def _at(directory, name):
    try:
        return os.stat(name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _regular(info):
    if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        _invalid()


def _read_at(directory, name, cap, *, optional=False, positive=False):
    """One fixed sentinel read; never reopen a captured file outside its scope."""
    try:
        fd = os.open(name, _FILE_FLAGS, dir_fd=directory)
    except FileNotFoundError:
        if optional and _at(directory, name) is None:
            return None, None
        _missing()
    with os.fdopen(fd, 'rb', buffering=0) as source:
        before = os.fstat(source.fileno())
        _regular(before)
        if before.st_size > cap:
            _large()
        if positive and before.st_size <= 0:
            _invalid()
        present = _at(directory, name)
        if present is None or _pin(present) != _pin(before):
            _changed()
        raw = source.read(cap + 1)
        after = os.fstat(source.fileno())
        if not isinstance(raw, bytes) or len(raw) > cap:
            _large()
        current = _at(directory, name)
        if (len(raw) != before.st_size or _pin(after) != _pin(before)
                or current is None or _pin(current) != _pin(before)):
            _changed()
    return raw, _pin(before)


def _snapshot_id(value):
    if not isinstance(value, str) or not _SNAPSHOT.fullmatch(value) or identity.day(value[:10]) != value[:10]:
        raise OriginalArchiveProblem(400, 'Неверный номер сохранённого архива.')
    return value


def _selected_slug(project, raw, alias_pin, configured):
    """The native pure slug and one-hop str conversion, without its file reader."""
    source = monitor._slug(project)
    if raw is None:
        return source
    try:
        value = identity.strict_json(raw.decode('utf-8'))
    except (identity.IdentityProblem, ValueError, UnicodeError, RecursionError):
        _invalid()
    if not isinstance(value, dict):
        _invalid()
    aliases = value.get('aliases', {})
    if not isinstance(aliases, dict):
        _invalid()
    selected = str(aliases[source]) if source in aliases else source
    # A cache claiming this exact native file version must not contradict its
    # current bounded bytes. A stale/different cache key would be refreshed by
    # the native reader; it does not select this export's location.
    cache = monitor._ALIAS_CACHE
    expected_key = (str(configured / _ALIASES), alias_pin[5], alias_pin[4])
    if isinstance(cache, dict) and cache.get('key') == expected_key:
        mapping = cache.get('map')
        if not isinstance(mapping, dict) or mapping.get(source, source) != selected:
            _changed()
    return selected


def _safe_project_path(base, selected):
    if (not isinstance(selected, str) or selected in {'', '.', '..'}
            or any(char in selected for char in ('/', '\\', '\0'))):
        _invalid()
    location = os.path.normpath(os.path.join(str(base), selected))
    if os.path.dirname(location) != str(base) or not location.startswith(str(base) + os.sep):
        _invalid()
    return Path(location)


def _open_directory(path, *, parent=None):
    try:
        fd = os.open(path, _DIR_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        _missing()
    info = os.fstat(fd)
    if not stat.S_ISDIR(info.st_mode):
        os.close(fd)
        _invalid()
    return fd


def _check_path(path, fd, expected, real):
    try:
        current = os.lstat(path)
    except FileNotFoundError:
        _changed()
    if (not stat.S_ISDIR(current.st_mode) or _pin(current) != expected
            or _pin(os.fstat(fd)) != expected or os.path.realpath(path) != real):
        _changed()


@contextlib.contextmanager
def _location(project, final_metadata):
    """Export-only FD locator; it never enters or modifies native ContextVars."""
    configured = Path(monitor._SNAPSHOT_DIR)
    if monitor._ALIASES_FILE != _ALIASES:
        _invalid()
    base = Path(os.path.abspath(configured))
    descriptors = []
    lock = None
    try:
        parent_fd = _open_directory(base.parent)
        descriptors.append(parent_fd)
        base_fd = _open_directory(base)
        descriptors.append(base_fd)
        lock = os.open(_LOCK, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK,
                       0o600, dir_fd=base_fd)
        descriptors.append(lock)
        lock_info = os.fstat(lock)
        _regular(lock_info)
        current_lock = _at(base_fd, _LOCK)
        if current_lock is None or _pin(current_lock) != _pin(lock_info):
            _changed()
        try:
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OriginalArchiveProblem(409, 'Хранилище проекта занято. Повторите получение оригинала позже.') from None
        # Capture directory metadata AFTER the one permitted lock creation.
        parent_pin, base_pin = _pin(os.fstat(parent_fd)), _pin(os.fstat(base_fd))
        parent_real, base_real = os.path.realpath(base.parent), os.path.realpath(base)
        _check_path(base.parent, parent_fd, parent_pin, parent_real)
        _check_path(base, base_fd, base_pin, base_real)
        aliases, aliases_pin = _read_at(base_fd, _ALIASES, MAX_ALIAS_BYTES, optional=True)
        selected = _selected_slug(project, aliases, aliases_pin, configured)
        project_path = _safe_project_path(base, selected)
        project_fd = _open_directory(selected, parent=base_fd)
        descriptors.append(project_fd)
        cumulative = _open_directory('cumulative', parent=project_fd)
        descriptors.append(cumulative)
        root = project_path / 'cumulative'
        project_pin, root_pin = _pin(os.fstat(project_fd)), _pin(os.fstat(cumulative))
        project_real, root_real = os.path.realpath(project_path), os.path.realpath(root)
        _check_path(project_path, project_fd, project_pin, project_real)
        _check_path(root, cumulative, root_pin, root_real)
        yield cumulative
        final_aliases, final_alias_pin = _read_at(base_fd, _ALIASES, MAX_ALIAS_BYTES, optional=True)
        if (final_aliases, final_alias_pin) != (aliases, aliases_pin):
            _changed()
        if _selected_slug(project, final_aliases, final_alias_pin, configured) != selected:
            _changed()
        if Path(monitor._SNAPSHOT_DIR) != configured or monitor._ALIASES_FILE != _ALIASES:
            _changed()
        # This is deliberately AFTER the last content read. Directory metadata
        # alone cannot detect an in-place write to an existing ZIP or activity
        # file while the final aliases bytes are being captured.
        final_metadata(cumulative)
        _check_path(root, cumulative, root_pin, root_real)
        _check_path(project_path, project_fd, project_pin, project_real)
        _check_path(base, base_fd, base_pin, base_real)
        _check_path(base.parent, parent_fd, parent_pin, parent_real)
        if _pin(os.fstat(lock)) != _pin(lock_info):
            _changed()
        current_lock = _at(base_fd, _LOCK)
        if current_lock is None or _pin(current_lock) != _pin(lock_info):
            _changed()
        current_aliases = _at(base_fd, _ALIASES)
        if (None if current_aliases is None else _pin(current_aliases)) != aliases_pin:
            _changed()
    finally:
        if lock is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_UN)
            except OSError:
                pass
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _roster(directory):
    entries, stems = [], set()
    with os.scandir(directory) as stream:
        for entry in stream:
            if len(entries) == MAX_ENTRIES:
                _large()
            info = entry.stat(follow_symlinks=False)
            name = entry.name
            stem, suffix = os.path.splitext(name)
            if suffix in {'.json', '.zip'} and _SNAPSHOT.fullmatch(stem) and identity.day(stem[:10]) == stem[:10]:
                _regular(info)
                if suffix == '.json':
                    stems.add(stem)
                    if len(stems) > MAX_SNAPSHOTS:
                        _large()
            entries.append((name, _pin(info)))
    return tuple(sorted(entries)), stems


def _activity(directory):
    if ledgers._MAX_ACTIVITY_BYTES != MAX_ACTIVITY_BYTES or ledgers._ACTIVITY_FILE != _ACTIVITY:
        _invalid()
    raw, before = _read_at(directory, _ACTIVITY, MAX_ACTIVITY_BYTES, optional=True)
    proc = Path('/proc/self/fd') / str(directory)
    expected = os.fstat(directory)
    try:
        if _pin(proc.stat()) != _pin(expected):
            _invalid()
        state = ledgers._activity(proc)
        if _pin(proc.stat()) != _pin(expected):
            _changed()
        current = _at(directory, _ACTIVITY)
        if (None if current is None else _pin(current)) != before:
            _changed()
        captured = {'schema': 1, 'events': []} if raw is None else json.loads(raw)
        if state != captured:
            _changed()
        return state, before, raw
    except OriginalArchiveProblem:
        raise
    except (OSError, ValueError, TypeError, KeyError, ledgers.LedgerProblem):
        _invalid()


def _capture_zip(directory, snapshot_id):
    raw, _ = _read_at(directory, snapshot_id + '.zip', MAX_ORIGINAL_BYTES, positive=True)
    if hashlib.sha256(raw).hexdigest() != snapshot_id[11:]:
        _changed()
    return raw


def capture_original(project: str, snapshot_id: str) -> bytes:
    """Return one immutable original after its final closed locator checks."""
    if not isinstance(project, str) or not project.strip() or len(project) > 200:
        raise OriginalArchiveProblem(400, 'Выберите проект.')
    snapshot_id = _snapshot_id(snapshot_id)
    project = project.strip()
    try:
        def final_metadata(directory):
            after_roster, after_stems = _roster(directory)
            if after_roster != before_roster or after_stems != stems:
                _changed()

        with _location(project, final_metadata) as directory:
            before_roster, stems = _roster(directory)
            if snapshot_id not in stems:
                _missing()
            before_activity = _activity(directory)
            if snapshot_id in ledgers._removed(before_activity[0]):
                raise OriginalArchiveProblem(409, 'Архив исключён из расчёта. Его состояние не изменено.')
            raw = _capture_zip(directory, snapshot_id)
            after_activity = _activity(directory)
            if after_activity != before_activity:
                _changed()
            return raw
    except OriginalArchiveProblem:
        raise
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        _invalid()
