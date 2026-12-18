"""Closed native Source boundary for the executive saved CORE.

All source/data functions are injected through the ordinary reports install.
Provider MARKET is deliberately absent from this financial input inventory.
"""
from __future__ import annotations

import importlib.metadata
import json
from pathlib import Path
import re
import stat
import os
import time
import sys
import zlib

from developaid_reports_inputs import DERIVED_PROJECT_PATHS, Ineligible, Manifest, Root, digest
from developaid_reports_saved import SCHEMA


class Sources:
    def __init__(self, core, *, monitor, identity, ledgers, finance, management,
                 sales_store, legal):
        self.core, self.monitor, self.identity = core, monitor, identity
        self.ledgers, self.finance, self.management = ledgers, finance, management
        self.sales_store, self.legal = sales_store, legal
        self.manifest = Manifest()
        self.dependencies = digest(sorted((str(item.metadata.get('Name', '')), item.version)
                                          for item in importlib.metadata.distributions()))

    def producer(self):
        commit, version = getattr(self.core, 'COMMIT', ''), getattr(self.core, 'VERSION', '')
        if not isinstance(commit, str) or not re.fullmatch('[0-9a-f]{40}', commit) or not version:
            raise Ineligible('full native producer revision unavailable')
        return digest({'schema': SCHEMA, 'commit': commit, 'version': str(version),
                       'dependencies': self.dependencies,
                       'runtime': {'python': sys.version, 'implementation': sys.implementation.cache_tag,
                                   'zlib': zlib.ZLIB_RUNTIME_VERSION, 'byteorder': sys.byteorder},
                       'input_policy': 1})

    @staticmethod
    def _identity(path):
        path = Path(path).absolute()
        if path != path.resolve(strict=False):
            raise Ineligible('linked input root')
        try:
            info = path.lstat()
        except FileNotFoundError:
            return [str(path), 'absent']
        if not stat.S_ISDIR(info.st_mode):
            raise Ineligible('input root is not a directory')
        return [str(path), info.st_dev, info.st_ino]

    def params(self, value, *, existing_only=False):
        project = value['project']
        with self.identity.namespace(project):
            root = self.identity.project_root(project)
            if existing_only and not root.is_dir():
                raise Ineligible('source project removed')
            namespace = json.dumps(self._identity(root), separators=(',', ':'))
        return {**value, 'namespace': namespace, 'producer': self.producer()}

    def normalize(self, params):
        # This is the same idempotent initialization performed by legal's old
        # report read. Its authoritative hidden markers are pinned AFTER it.
        from developaid_reports_cache_events import after_source_write
        @after_source_write(project_position=None, project_keyword=None, success=lambda value: False)
        def normalize_seed():
            if params['producer'] != self.producer():
                raise Ineligible('producer revision changed')
            with self.identity.namespace(params['project']):
                root = self.identity.project_root(params['project']).absolute()
                if not root.is_dir():
                    raise Ineligible('source project removed')
                namespace = json.dumps(self._identity(root), separators=(',', ':'))
                if params['namespace'] != namespace:
                    raise Ineligible('namespace changed')
                self.identity.assert_namespace(params['project'])
                # Native legal and notes readers create these directories even
                # for empty sections. Do so before the first source capture,
                # keeping both directories and all their contents in scope.
                for section in ('legal', 'notes'):
                    (root / section).mkdir(exist_ok=True)
                self.legal.ensure_seed(params['project'])
                self.identity.assert_namespace(params['project'])
        normalize_seed()

    def finance_absent(self, params):
        """Prove the exact baseline absence, rather than inferring it from errors.

        The enclosing CORE before/after whole manifest also binds this path.
        Permission/stat/namespace failures are not absence and propagate closed.
        """
        with self.identity.namespace(params['project']):
            root = self.identity.project_root(params['project']).absolute()
            namespace = json.dumps(self._identity(root), separators=(',', ':'))
            if namespace != params['namespace']:
                raise Ineligible('namespace changed')
            path = root / 'baseline' / 'finance.xlsx'
            roots = [Root('finance_absence', path)]
            policy = {'namespace': namespace, 'producer': params['producer']}
            before = self.manifest.capture(roots, policy)
            try:
                path.lstat()
            except FileNotFoundError:
                if self.manifest.capture(roots, policy) == before:
                    self.identity.assert_namespace(params['project'])
                    return True
            return False

    def capture(self, params):
        project = params['project']
        if params['producer'] != self.producer():
            raise Ineligible('producer revision changed')
        # Resolve without creating Source directories, then use ONE canonical
        # name throughout the held native scope. The validator re-enters that
        # slug and deliberately rejects a different display label when nested.
        # A removed/retargeted old ticket must fail before native _root mkdir.
        existing = self.identity.project_root(project).absolute()
        if not existing.is_dir() or json.dumps(self._identity(existing), separators=(',', ':')) != params['namespace']:
            raise Ineligible('namespace changed')
        canonical = existing.name
        with self.identity.namespace(canonical):
            root = self.identity.project_root(canonical).absolute()
            namespace = json.dumps(self._identity(root), separators=(',', ':'))
            if (params['namespace'] != namespace or root != existing
                    or self.monitor._resolved_slug(project) != canonical):
                raise Ineligible('namespace changed')
            native = self.ledgers.snapshot_job_context(canonical)
            self.ledgers.validate_snapshot_job_context(native)
            finance_pin = self.finance.source_pin(canonical)
            global_root = Path(self.monitor._SNAPSHOT_DIR).absolute()
            sales_root = Path(self.sales_store.default_dir()).absolute()
            sales_identity = self._identity(sales_root)
            link = self.management.sales_link(canonical)
            selected = (link or {}).get('sales_project') or ''
            if type(selected) is not str:
                raise Ineligible('unbound linked sales source')
            roots = [Root('project', root, exclusions=DERIVED_PROJECT_PATHS),
                     Root('monitor_global', global_root, recursive=False),
                     Root('legal_seed', Path(self.legal._seed_file()).absolute())]
            if selected:
                # The native cabinet path function owns slugs/collision rules;
                # never guess the link by Monitor project display name.
                roots.append(Root('linked_sales', self.sales_store._path(sales_root, selected).absolute()))
            policy = {'producer': params['producer'], 'namespace': namespace,
                      'monitor_root': self._identity(global_root), 'sales_root': sales_identity,
                      'sales_selection': link, 'native_context': native, 'finance_pin': finance_pin,
                      # Undated legacy workbook versions use native local
                      # date.fromtimestamp(st_mtime); budget fallbacks use UTC.
                      'local_timezone': [os.environ.get('TZ'), list(time.tzname),
                                         time.timezone, time.altzone, time.daylight],
                      # Financial qualifiers use the explicit requested cut.
                      # Live ACL/ticket expiry and MARKET age are checked apart.
                      'date': params['date'], 'period': params['period'], 'valid_until': None}
            result = self.manifest.capture(roots, policy)
            if self.finance.source_pin(canonical) != finance_pin:
                raise Ineligible('finance source changed')
            self.ledgers.validate_snapshot_job_context(native)
            self.identity.assert_namespace(canonical)
        return result
