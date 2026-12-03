"""Bounded readonly height jobs; shared disk admission belongs to sunlight.Service.

No provider, project store or financial calculation is used. Legal permission
cannot be submitted by a public client as a self-attested verified document.
"""
import copy
import logging
import math
import re

from developaid_site_sunlight import Service as DiskJobs, SunlightProblem, JOB_TTL, PENDING_TTL

SCHEMA = 'site-height-exploration-v1'
MAX_REQUEST_BYTES = 256 * 1024
DEFAULT_CANDIDATES = (0, 4, 6, 9, 12, 18, 24)


def normalize_request(payload):
    if not isinstance(payload, dict) or set(payload) - {'inputs', 'tep', 'phasing', 'candidates', 'screening'}:
        raise SunlightProblem('Нужны параметры текущего проекта для сравнения этажности.')
    for name in ('inputs', 'tep', 'phasing'):
        if not isinstance(payload.get(name), dict):
            raise SunlightProblem('Не переданы вводные, площади или очереди текущего проекта.')
    # Bound nested structures before the native geometry helpers see them.
    count = 0
    def walk(v, depth=0):
        nonlocal count
        count += 1
        if count > 30000 or depth > 16:
            raise SunlightProblem('Слишком много параметров проекта.', 413)
        if isinstance(v, dict):
            for k, item in v.items():
                if not isinstance(k, str) or len(k) > 200:raise SunlightProblem('Неверное имя параметра.')
                walk(item, depth + 1)
        elif isinstance(v, list):
            if len(v) > 3000:raise SunlightProblem('Слишком много точек или строк проекта.', 413)
            for item in v:walk(item, depth + 1)
        elif isinstance(v, str):
            if len(v) > 10000:raise SunlightProblem('Слишком длинное описание проекта.', 413)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            if not math.isfinite(v) or abs(v) > 1e15:raise SunlightProblem('Некорректное число в проекте.')
        elif v is not None and not isinstance(v, bool):raise SunlightProblem('Некорректный параметр проекта.')
    walk(payload)
    x = payload['inputs']
    if any(k in x for k in ('_site_massing_project', '_massing_fit_sqm', '_massing_fit_pending')):
        raise SunlightProblem('Передайте вводные всего проекта, а не расчёт отдельной очереди.')
    try:
        if not 0 < float(x.get('site_area_ha', 0)) <= 1000:raise ValueError
        phases = float(payload['phasing'].get('phase_count') or 1)
        if phases != int(phases) or not 1 <= phases <= 12:raise ValueError
        values = payload.get('candidates', DEFAULT_CANDIDATES)
        if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 8:raise ValueError
        candidates = []
        for value in values:
            if isinstance(value, bool) or float(value) != int(value) or not 0 <= int(value) <= 60:raise ValueError
            if int(value) not in candidates:candidates.append(int(value))
        current = float(x.get('residential_storeys_typical') or 0)
        if 'candidates' not in payload and current.is_integer() and 0 < current <= 60 and int(current) not in candidates:
            candidates.append(int(current))
    except (ValueError, TypeError, OverflowError):
        raise SunlightProblem('Проверьте площадь участка, число очередей и этажность (от 1 до 60).') from None
    out = copy.deepcopy(payload)
    out['candidates'] = candidates
    out['schema'] = SCHEMA
    return out


class Service(DiskJobs):
    schema = SCHEMA
    busy_detail = 'Сейчас выполняется несколько сравнений этажности. Повторите запрос позже.'
    normalize = staticmethod(normalize_request)

    def _run(self, key, req, created):
        path = self.directory / f'job-{key}.json'
        try:
            job = self._read(path)
            if not job or job.get('status') != 'pending' or self.clock() - created > PENDING_TTL:return
            result = self.collector(req)
            job = self._read(path)
            if not job or job.get('status') != 'pending':return
            self._write(path, {'key': key, 'status': 'ready', 'created_at': created,
                              'schema': SCHEMA, 'cache_until': created + JOB_TTL, 'result': result})
        except Exception as exc:
            logging.getLogger(__name__).exception('Readonly height comparison failed')
            detail = exc.detail if isinstance(exc, SunlightProblem) else 'Не удалось обработать геометрию текущего проекта.'
            self._write(path, {'key': key, 'status': 'error', 'created_at': created,
                               'schema': SCHEMA, 'detail': 'Сравнение этажности не завершено. ' + detail})
        finally:
            self._slots.release()

    def poll(self, key):
        if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{40}', key):
            raise SunlightProblem('Неверный номер сравнения этажности.')
        return super().poll(key)
