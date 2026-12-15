"""Closed content manifests for saved executive reports.

This module has no report/data imports. The caller supplies the complete set of
Source roots. An unreadable, unstable or unbounded input disables reuse; it is
never interpreted as an unchanged source. No work here runs under jobs.Store's
global lock.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import datetime as dt
import json
import os
from pathlib import Path
import stat
import threading

MAX_FILES = 16384
MAX_BYTES = 4 * 1024 * 1024 * 1024
MAX_DEPTH = 64
STABLE_ATTEMPTS = 2
DERIVED_PROJECT_PATHS = frozenset({
    # site_photos.preview: JPEG derived from original SHA + preview version.
    'photos/.report-previews',
    # ledgers.verified_archive -> archive_cache.locked(_root(project)).
    # Only parsed evidence is derived; cumulative authority journals stay in.
    'cumulative/.parsed-evidence',
})


class Ineligible(ValueError):
    """The closed input boundary could not be proved for cache reuse."""


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Root:
    label: str
    path: Path
    recursive: bool = True
    exclusions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Capture:
    digest: str
    stamp: str
    files: int
    bytes: int


class Manifest:
    def __init__(self, *, max_files=MAX_FILES, max_bytes=MAX_BYTES):
        self.max_files, self.max_bytes = max_files, max_bytes
        self._memo = {}
        self._lock = threading.RLock()

    @staticmethod
    def _signature(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns,
                info.st_ctime_ns, info.st_mode, info.st_nlink)

    def _file(self, path, info):
        signature = self._signature(info)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Ineligible('unsupported source file')
        key = str(path)
        cached = self._memo.get(key)
        if cached and cached[0] == signature:
            return cached[1], signature
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            before = os.fstat(fd)
            if self._signature(before) != signature:
                raise Ineligible('source replaced during capture')
            hasher = hashlib.sha256()
            count = 0
            while True:
                chunk = os.read(fd, 1024 * 1024)
                if not chunk:
                    break
                count += len(chunk)
                if count > info.st_size:
                    raise Ineligible('source grew during capture')
                hasher.update(chunk)
            if count != info.st_size or self._signature(os.fstat(fd)) != signature:
                raise Ineligible('source changed during capture')
            if self._signature(path.lstat()) != signature:
                raise Ineligible('source replaced during capture')
        finally:
            os.close(fd)
        result = hasher.hexdigest()
        self._memo[key] = (signature, result)
        return result, signature

    def _scan(self, roots, policy):
        entries, stamps = [], []
        count = total = nodes = 0
        seen_labels = set()
        for root in roots:
            if (not isinstance(root, Root) or not root.label or root.label in seen_labels
                    or not root.path.is_absolute() or root.path != root.path.resolve(strict=False)):
                raise Ineligible('unbound source root')
            seen_labels.add(root.label)
            for excluded in root.exclusions:
                if (not excluded or Path(excluded).is_absolute()
                        or '..' in Path(excluded).parts):
                    raise Ineligible('unsafe source exclusion')
            try:
                info = root.path.lstat()
            except FileNotFoundError:
                # Pin the selected pathname and nearest existing parent identity,
                # not directory mtimes changed by unrelated/derived writes.
                parent = root.path.parent
                while not parent.exists() and parent != parent.parent:
                    parent = parent.parent
                p = parent.lstat()
                if parent != parent.resolve() or not stat.S_ISDIR(p.st_mode):
                    raise Ineligible('unbound missing source parent')
                entry = [root.label, str(root.path), 'absent', p.st_dev, p.st_ino]
                entries.append(entry)
                stamps.append(entry)
                continue
            if stat.S_ISLNK(info.st_mode):
                raise Ineligible('linked source root')
            entries.append([root.label, str(root.path), 'root', info.st_dev, info.st_ino])

            def visit(path, relative, data):
                nonlocal count, total, nodes
                if relative in root.exclusions:
                    return
                nodes += 1
                if nodes > self.max_files * 2 or len(Path(relative).parts) > MAX_DEPTH:
                    raise Ineligible('source tree bound exceeded')
                if stat.S_ISDIR(data.st_mode):
                    entries.append([root.label, relative, 'directory'])
                    # Directory inode/ctime detects replacement and ABA while
                    # building. Content equality still controls later cache hits.
                    stamps.append([root.label, relative, data.st_dev, data.st_ino,
                                   data.st_ctime_ns])
                    with os.scandir(path) as children:
                        bounded = []
                        for child in children:
                            bounded.append(child)
                            if len(bounded) > self.max_files * 2:
                                raise Ineligible('source directory bound exceeded')
                        children = sorted(bounded, key=lambda child: child.name)
                    for child in children:
                        child_rel = str(Path(relative) / child.name) if relative else child.name
                        if child_rel in root.exclusions:
                            continue
                        child_info = child.stat(follow_symlinks=False)
                        if stat.S_ISDIR(child_info.st_mode) and not root.recursive:
                            continue
                        visit(Path(child.path), child_rel, child_info)
                    return
                count += 1
                total += data.st_size
                if count > self.max_files or total > self.max_bytes:
                    raise Ineligible('source manifest bound exceeded')
                sha, signature = self._file(path, data)
                # Native legacy-date/version selection uses mtime; original
                # cumulative qualification additionally binds inode/ctime.
                # Byte-equal replacement/touch is therefore not generally a hit.
                # The native legacy funding selector interprets undated XLSX
                # mtimes in the effective local timezone. TZif rules can change
                # a historical day without changing tzname/timezone summaries.
                local_day = dt.date.fromtimestamp(data.st_mtime).isoformat() if path.suffix.casefold() == '.xlsx' else None
                entries.append([root.label, relative, 'file', sha, *signature, local_day])
                stamps.append([root.label, relative, *signature])

            visit(root.path, '', info)
        # Delete dead memo entries and bound memory; cache entries are hints only.
        if len(self._memo) > self.max_files * 2:
            self._memo.clear()
        return Capture(digest({'policy': policy, 'inputs': entries}),
                       digest(stamps), count, total)

    def capture(self, roots, policy):
        """Two equal complete captures prove a stable point; failures stay closed."""
        roots = tuple(roots)
        if not roots:
            raise Ineligible('empty source boundary')
        with self._lock:
            try:
                for _ in range(STABLE_ATTEMPTS):
                    try:
                        first = self._scan(roots, policy)
                        second = self._scan(roots, policy)
                    except (OSError, ValueError, TypeError) as exc:
                        if isinstance(exc, Ineligible):
                            continue
                        raise Ineligible('source capture unavailable') from None
                    if first == second:
                        return second
            finally:
                # Failed/over-bound captures are not allowed to grow a hidden
                # digest cache indefinitely by trying different partial roots.
                if len(self._memo) > self.max_files * 2:
                    self._memo.clear()
        raise Ineligible('source did not stabilize')
