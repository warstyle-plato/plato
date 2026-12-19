"""Private owner tickets for dated, immutable executive publications.

Opening a publication never invokes a financial builder or captures live
Source. The API authenticates every call; this wrapper retains native
owner/profile/expiry checks and verifies the current project namespace and
the immutable publication outside native job metadata locks.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hmac
import os
from pathlib import Path
import re
import stat
import threading
import time

import developaid_management_report_jobs as jobs

PREFIX = 'p_'
PROFILE = 'executive-published-v1'
EXECUTIVE_PROFILE = 'executive-results-v3'
REFERENCE_BYTES = 8192
_REF_KEYS = frozenset({'schema', 'artifact', 'sha256', 'project', 'date', 'period',
                       'namespace', 'producer', 'built_at', 'quality', 'failures'})
_SECTIONS = frozenset({'report', 'gpr', 'budget', 'sales', 'market'})
_PUBLIC_TICKET = re.compile(r'^p_([0-9a-f]{32})$')


def is_ticket(value):
    """Recognise the reserved selector shape; this never grants access."""
    return type(value) is str and _PUBLIC_TICKET.fullmatch(value) is not None


class NotPrepared(jobs.JobProblem):
    def __init__(self):
        super().__init__(404, 'Сохранённый отчёт ещё не подготовлен. Можно обновить его вручную.')
        # This is a separate publication outcome, not a generic job failure.
        self.code = 'not_prepared'


class RefreshBusy(jobs.JobProblem):
    def __init__(self):
        super().__init__(429, 'Отчёт уже обновляется. Сохранённый отчёт можно открыть.')
        self.code = 'refresh_busy'


def _changed():
    return jobs.JobProblem(409, 'Проект отчёта изменился. Откройте сохранённый отчёт заново.',
                           code='source_changed')


def _storage():
    return jobs.JobProblem(503, 'Сохранённый отчёт сейчас недоступен. Повторите открытие позже.',
                           code='storage_failed')


class Store:
    def __init__(self, native, publications, namespace_resolver, build_callback):
        if native.context_validator is not None:
            raise ValueError('published references require a separate native store')
        self.native = native
        self.publications = publications
        self.namespace_resolver = namespace_resolver
        self.build_callback = build_callback

    def _namespace(self, project):
        if type(project) is not str or not project:
            raise _changed()
        try:
            value = self.namespace_resolver(project)
        except jobs.JobProblem:
            raise
        except (ValueError, OSError):
            raise _changed() from None
        if type(value) is not str or not value:
            raise _changed()
        return value

    @staticmethod
    def _selectors(project, period):
        if (type(project) is not str or not project or type(period) is not str
                or period not in {'week', 'month'}):
            raise jobs.JobProblem(422, 'Выберите проект и период отчёта.')

    @staticmethod
    def _ref(ref, context):
        if (type(ref) is not dict or set(ref) != _REF_KEYS
                or any(ref.get(key) != context.get(key) for key in ('project', 'period', 'namespace'))
                or context.get('operation') == 'refresh' and ref.get('date') != context.get('date')
                or context.get('operation') == 'open' and ref != context.get('publication')):
            raise _changed()
        return ref

    @staticmethod
    def _public_ticket(ticket):
        match = _PUBLIC_TICKET.fullmatch(ticket) if type(ticket) is str else None
        if match is None:
            raise jobs.JobProblem(404, jobs.MISSING)
        return match.group(1)

    @staticmethod
    def _profile(profile):
        if profile != EXECUTIVE_PROFILE:
            raise jobs.JobProblem(404, jobs.MISSING)

    def _publication(self, function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except jobs.JobProblem:
            raise
        except (ValueError, OSError) as exc:
            if getattr(exc, 'code', '') == 'namespace_changed':
                raise _changed() from None
            if getattr(exc, 'code', '') == 'capacity':
                raise jobs.JobProblem(429, 'Недостаточно места для нового сохранённого отчёта.') from None
            raise _storage() from None

    @contextlib.contextmanager
    def _admission(self):
        # Serialise the ready-reference lookup and native pending admission.
        # No publication read, Source check or financial work occurs here.
        root = Path(self.native.root).absolute()
        if root != root.resolve(strict=False):
            raise _storage()
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(root / '.publication-admission',
                     os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        with os.fdopen(fd, 'a+b') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise _storage()
            jobs._claim(handle)
            yield

    def _existing(self, owner, context):
        now = jobs.time.time()
        with self.native._locked():
            entries = self.native._entries()
            if len(entries) > self.native.max_retained:
                raise _storage()
            for meta in entries:
                if (meta.get('profile') != PROFILE or meta.get('context') != context
                        or type(meta.get('owner')) is not str
                        or not hmac.compare_digest(meta['owner'], owner)
                        or not 0 <= now - meta.get('created', -1) <= jobs.TTL_SECONDS):
                    continue
                if meta.get('state') == 'done' and context['operation'] == 'open':
                    return meta['ticket']
                if meta.get('state') == 'pending' and self.native._busy(meta['ticket']):
                    return meta['ticket']
            if context['operation'] == 'refresh' and any(
                    meta.get('profile') == PROFILE and meta.get('state') == 'pending'
                    and (meta.get('context') or {}).get('operation') == 'refresh'
                    and self.native._busy(meta['ticket']) for meta in entries):
                # One long refresh leaves the other native slot available for
                # short ready-reference admissions. Background work is already
                # serialised by the publication builder lease.
                raise RefreshBusy()
        return None

    def _start(self, owner, context, builder):
        if type(owner) is not str or not owner:
            raise jobs.JobProblem(404, jobs.MISSING)
        with self._admission():
            ticket = self._existing(owner, context)
            if ticket is None:
                result = self.native.start(owner, PROFILE, {'operation': context['operation']}, builder,
                                           result_limit_bytes=REFERENCE_BYTES, context=context)
                ticket = result['ticket']
            else:
                result = self.native.poll(ticket, owner, PROFILE)
            if context['operation'] == 'open':
                # The worker writes only the small private reference. Briefly
                # finishing that write prevents simultaneous readers exhausting
                # transient native slots; full DTO decode stays outside locks.
                deadline = time.monotonic() + .5
                while result.get('pending') and time.monotonic() < deadline:
                    threading.Event().wait(.005)
                    result = self.native.poll(ticket, owner, PROFILE)
        return self.poll(PREFIX + ticket, owner, EXECUTIVE_PROFILE)

    def open(self, owner, project, period):
        self._selectors(project, period)
        namespace = self._namespace(project)
        ref = self._publication(self.publications.latest, project, period, namespace)
        if ref is None:
            raise NotPrepared()
        context = {'operation': 'open', 'project': project, 'period': period,
                   'namespace': namespace, 'publication': ref}
        self._ref(ref, context)
        # Retention is pinned while the exact immutable artifact is verified.
        self._publication(self.publications.read, ref, namespace, pin_seconds=jobs.TTL_SECONDS)
        if self._namespace(project) != namespace:
            raise _changed()
        return self._start(owner, context, lambda: {'_publication': ref})

    def refresh(self, owner, value):
        if type(value) is not dict or set(value) != {'project', 'date', 'period'}:
            raise jobs.JobProblem(422, 'Выберите проект, дату и период отчёта.')
        self._selectors(value['project'], value['period'])
        try:
            valid_date = type(value['date']) is str and dt.date.fromisoformat(value['date']).isoformat() == value['date']
        except ValueError:
            valid_date = False
        if not valid_date:
            raise jobs.JobProblem(422, 'Выберите дату обновления отчёта.')
        namespace = self._namespace(value['project'])
        context = {'operation': 'refresh', **value, 'namespace': namespace}

        def build():
            if self._namespace(value['project']) != namespace:
                raise _changed()
            ref = self._publication(self.publications.prepare, dict(value), namespace,
                                    self.build_callback)
            self._ref(ref, context)
            self._publication(self.publications.read, ref, namespace, pin_seconds=jobs.TTL_SECONDS)
            if self._namespace(value['project']) != namespace:
                raise _changed()
            return {'_publication': ref}

        return self._start(owner, context, build)

    def _read(self, public_ticket, owner, profile):
        self._profile(profile)
        ticket = self._public_ticket(public_ticket)
        context = self.native.context(ticket, owner, PROFILE)
        if type(context) is not dict or context.get('operation') not in {'open', 'refresh'}:
            raise _changed()
        if self._namespace(context.get('project')) != context.get('namespace'):
            raise _changed()
        envelope = self.native.poll(ticket, owner, PROFILE)
        if envelope.get('pending'):
            if (self.native.context(ticket, owner, PROFILE) != context
                    or self._namespace(context['project']) != context['namespace']):
                raise _changed()
            return {'pending': True, 'ticket': public_ticket,
                    'detail': ('Обновляем сохранённый отчёт.' if context['operation'] == 'refresh'
                               else 'Открываем сохранённый отчёт.')}, None
        if set(envelope) != {'pending', 'ticket', '_publication'}:
            raise _storage()
        ref = self._ref(envelope['_publication'], context)
        value = self._publication(self.publications.read, ref, context['namespace'])
        if (type(value) is not dict or any(value.get(key) != ref.get(key) for key in ('project', 'date', 'period'))
                or type(value.get('sections')) is not dict or not _SECTIONS <= set(value['sections'])):
            raise _storage()
        if (self.native.poll(ticket, owner, PROFILE) != envelope
                or self.native.context(ticket, owner, PROFILE) != context
                or self._namespace(context['project']) != context['namespace']):
            raise _changed()
        if ref.get('quality') not in {'complete', 'partial'}:
            raise _storage()
        public = {'date': ref['date'], 'built_at': ref['built_at'], 'quality': ref['quality'],
                  'failures': ['incomplete_sources'] if ref['quality'] == 'partial' else []}
        return {**value, 'pending': False, 'ticket': public_ticket, 'publication': public}, ref

    def poll(self, public_ticket, owner, profile):
        return self._read(public_ticket, owner, profile)[0]

    def reference(self, public_ticket, owner, profile):
        result, ref = self._read(public_ticket, owner, profile)
        if result['pending']:
            raise jobs.JobProblem(409, 'Дождитесь обновления сохранённого отчёта.')
        return {'params': {key: ref[key] for key in ('project', 'date', 'period', 'namespace', 'producer')},
                'reference': ref}
