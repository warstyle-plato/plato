"""Owner-ticket transport for shared executive CORE artifacts.

The existing jobs.Store persists only a small private reference. Full artifact
capture/freshness/decoding is outside its global jobs lock. Every consumer,
including finance downloads and commentary admission, gets this same wrapper.
"""
from __future__ import annotations

import developaid_management_report_jobs as jobs
from developaid_reports_inputs import Ineligible
from developaid_reports_saved import SavedProblem


def problem(exc):
    if isinstance(exc, Ineligible):
        return jobs.JobProblem(503, 'Свежесть сохранённого отчёта пока не подтверждена. Повторите загрузку.')
    if isinstance(exc, SavedProblem):
        if exc.code == 'source_changed':
            return jobs.JobProblem(409, 'Исходные данные отчёта изменились. Загрузите обновлённую сводку.', code='source_changed')
        if exc.code == 'capacity':
            return jobs.JobProblem(429, 'Сервер обновляет сохранённые отчёты. Повторите загрузку чуть позже.')
        return jobs.JobProblem(503, 'Не удалось подготовить сохранённый отчёт. Повторите загрузку.',
                               code=exc.code)
    return exc


class Store:
    def __init__(self, native, cache, sources, *, context_validator=None):
        self.native, self.cache, self.sources = native, cache, sources
        self.context_validator = context_validator

    def start(self, owner, profile, value, builder=None, **kwargs):
        # The public request schema remains project/date/period. Neither paths,
        # profiles nor cache references/generations come from client JSON.
        if not isinstance(value, dict) or set(value) != {'project', 'date', 'period'}:
            raise ValueError('invalid executive request')
        try:
            params = self.sources.params(value)
            self.cache.admit(params)
        except (Ineligible, SavedProblem) as exc:
            raise problem(exc) from None
        def reference():
            try:
                return self.cache.wait(params, admitted=True)
            except (Ineligible, SavedProblem) as exc:
                raise problem(exc) from None
        # References are independently bounded. No64×64MiB viewer copies of a
        # shared report are retained by this executive profile.
        kwargs['result_limit_bytes'] = 8192
        if self.context_validator is not None:
            self.context_validator(kwargs.get('context'))
        result = self.native.start(owner, profile, params, reference, **kwargs)
        if self.context_validator is not None:
            self.context_validator(kwargs.get('context'))
        return result

    def poll(self, ticket, owner, profile):
        return self._read(ticket, owner, profile)[0]

    def reference(self, ticket, owner, profile):
        result, envelope = self._read(ticket, owner, profile)
        if result.get('pending'):
            raise jobs.JobProblem(409, 'Дождитесь готовой сводки проекта.')
        return {'params': envelope['_saved_params'], 'reference': envelope['_saved_core']}

    def _read(self, ticket, owner, profile):
        context = self.native.context(ticket, owner, profile)
        if self.context_validator is not None:
            self.context_validator(context)
        envelope = self.native.poll(ticket, owner, profile)
        if envelope.get('pending'):
            if self.native.context(ticket, owner, profile) != context:
                raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
            if self.context_validator is not None:
                self.context_validator(context)
            return envelope, envelope
        if set(envelope) != {'pending', 'ticket', '_saved_core', '_saved_params'}:
            # An old pre-cache ticket cannot bypass the new Source boundary.
            raise jobs.JobProblem(409, 'Обновите сводку проекта.', code='source_changed')
        try:
            result = self.cache.read(envelope['_saved_core'], params=envelope['_saved_params'])
        except (Ineligible, SavedProblem) as exc:
            raise problem(exc) from None
        # Owner/profile/expiry/native-context may change while decoding/checking
        # Source outside the jobs lock. Recheck the exact reference, never retarget
        # the old ticket to another freshly generated report.
        if self.native.poll(ticket, owner, profile) != envelope:
            raise jobs.JobProblem(409, 'Исходные данные отчёта изменились.', code='source_changed')
        if self.native.context(ticket, owner, profile) != context:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        if self.context_validator is not None:
            self.context_validator(context)
        return {'pending': False, 'ticket': ticket, **result}, envelope
