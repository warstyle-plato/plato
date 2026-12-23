"""Source-bound readiness: one declared full scope, explicit weights, no archive union."""
from __future__ import annotations

from developaid_reports_cache_events import after_source_write

import hashlib
import html
import json
import math
import copy

import developaid_monitor as monitor
import developaid_schedule_versions as versions
import developaid_schedule_gpr_physical as physical
import developaid_cumulative_progress as quantities
import developaid_schedule_completed_facts as completed
import developaid_schedule_elements as elements

MAX_MEMBERS = 3000
BASIS = {'smr_cost': 'Полная стоимость СМР', 'estimated_elements': 'Оценочные доли строительных элементов'}
CURRENT_ESTIMATE = 'construction_estimate'
CURRENT_ESTIMATE_NOTE = 'Оценка по известным работам действующего ГПР. Полный состав строительства не подтверждён.'
CONFIG_FIELDS = {'label', 'scope_kind', 'scope_note', 'basis', 'source_reference', 'building_type',
                 'full_source_sha256', 'effective_from', 'full_scope_confirmed', 'included_ids', 'excluded_ids',
                 'crosswalk', 'outside_completed_ids', 'owner_note', 'weights', 'element_profile'}


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _events(project):
    path = monitor._project_dir(project)/'readiness_profiles.json'
    if not path.exists():
        return []
    if path.stat().st_size > 16*1024*1024:
        raise ValueError('История профилей превышает допустимый размер.')
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError('История профилей готовности не читается.')
    events = data.get('events')
    if data.get('schema') != 1 or not isinstance(events, list) or len(events) > 100:
        raise ValueError('История профилей готовности не читается.')
    for number, event in enumerate(events, 1):
        if not isinstance(event, dict):
            raise ValueError('Запись профиля готовности повреждена.')
        if (not isinstance(event.get('profile'), dict)
                or not {'basis', 'scope_kind', 'full_source_sha256', 'remaining_source_sha256',
                        'full_fingerprint', 'effective_from', 'included_ids', 'excluded_ids',
                        'crosswalk', 'outside_completed_ids', 'weights'} <= set(event['profile'])):
            raise ValueError('Запись профиля готовности повреждена.')
        if event.get('revision') != number or _digest(event['profile']) != event.get('profile_sha256'):
            raise ValueError('Отпечаток профиля готовности не совпадает с сохранённым.')
        if event['profile']['effective_from'] < event['recorded_at'][:10]:
            raise ValueError('Подтверждение состава не может предшествовать его записи.')
    return events


def _catalog(project, sha, *, full=False, effective_from=None):
    state = monitor._baseline_state(project)
    legacy = monitor._legacy_baseline_file(project)
    paths = []
    legacy_sha = state['versions'][0]['previous_source_sha256'] if state['versions'] else state['source_sha256']
    if legacy is not None and sha == legacy_sha:
        paths.append(legacy)
    for event in state['versions']:
        if event['source_sha256'] == sha and (not full or event.get('baseline_scope', 'full_schedule') == 'full_schedule'):
            if full and effective_from and event['effective_from'] > effective_from:
                raise ValueError('Полный источник ещё не действует на дату профиля.')
            paths.append(monitor._project_dir(project)/'baseline'/'schedule_sources'/(sha+'.xlsx'))
    if not paths:
        raise ValueError('Выберите сохранённый полный ГПР этого проекта; остаточный план не является полным составом.')
    data = versions._read(paths[0])
    if versions.digest(data) != sha:
        raise ValueError('Отпечаток сохранённого полного состава изменился.')
    rows = monitor._read_baseline_gpr_bytes(data)['works']
    if not rows or len(rows) > MAX_MEMBERS:
        raise ValueError('Полный состав пуст или превышает допустимый размер.')
    result = {}
    for row in rows:
        key = str(row.get('id') or row.get('wbs') or '')
        if not key or key in result:
            raise ValueError('Идентификатор полного состава повторяется; неоднозначные строки требуют проверки.')
        result[key] = row
    return result


def _fingerprint(rows):
    return _digest(sorted(physical.definition(row) for row in rows.values()))


def _ids(value, name):
    if not isinstance(value, list) or len(value) > MAX_MEMBERS or any(not isinstance(x, str) or not x for x in value):
        raise ValueError('Укажите идентификаторы: '+name+'.')
    if len(set(value)) != len(value):
        raise ValueError('Идентификатор повторяется: '+name+'.')
    return set(value)


def preview(project, configuration, *, expected_source_sha256, expected_source_revision, expected_revision):
    """Definitions come from saved sources, never caller names, paths or books."""
    if type(expected_source_revision) is not int or type(expected_revision) is not int or min(expected_source_revision, expected_revision) < 0:
        raise ValueError('Укажите целые неотрицательные ревизии.')
    allowed = CONFIG_FIELDS
    if not isinstance(configuration, dict) or set(configuration)-allowed:
        raise ValueError('Профиль принимает только идентификаторы, основания и веса, без строк исходника или путей.')
    cfg = dict(configuration)
    for name in ('label', 'scope_note', 'source_reference'):
        if not isinstance(cfg.get(name), str) or not cfg[name].strip() or len(cfg[name]) > 1000:
            raise ValueError('Укажите название, границы состава и источник весов.')
    if not isinstance(cfg.get('basis'), str) or not isinstance(cfg.get('scope_kind'), str) or cfg['basis'] not in BASIS or cfg['scope_kind'] not in {'construction', 'gpr_all', CURRENT_ESTIMATE}:
        raise ValueError('Выберите сметные веса или оценочные доли и явно назовите состав.')
    if cfg['basis'] == 'estimated_elements' and (cfg['scope_kind'] not in {'construction', CURRENT_ESTIMATE} or not isinstance(cfg.get('building_type'), str) or not cfg['building_type'].strip()):
        raise ValueError('Для оценочных долей нужны тип здания и отдельный строительный состав.')
    day = versions._day(cfg.get('effective_from'))
    if day < versions._now().date():
        raise ValueError('Подтверждение состава не может менять прошлые срезы.')
    current = monitor._working_baseline_state(project)
    if (current['source_sha256'] != expected_source_sha256 or current['revision'] != expected_source_revision
            or len(current['versions']) != expected_source_revision or len(_events(project)) != expected_revision):
        raise versions.ScheduleVersionConflict('Источник или профиль готовности изменён. Перечитайте состояние.')
    if not isinstance(cfg.get('full_source_sha256'), str) or not versions._SHA.fullmatch(cfg['full_source_sha256']):
        raise ValueError('Укажите отпечаток одного полного ГПР.')
    current_estimate = cfg['scope_kind'] == CURRENT_ESTIMATE
    if current_estimate and (cfg['basis'] != 'estimated_elements' or cfg.get('element_profile') is None
                             or cfg['full_source_sha256'] != current['source_sha256'] or cfg.get('full_scope_confirmed') is not False):
        raise ValueError('Оценка по текущему ГПР использует его собственный источник и не подтверждает полный состав строительства.')
    full = _catalog(project, cfg['full_source_sha256'], full=not current_estimate, effective_from=cfg['effective_from'])
    remaining = _catalog(project, current['source_sha256'])
    element_profile = cfg.get('element_profile')
    if element_profile is not None:
        if cfg['basis'] != 'estimated_elements':
            raise ValueError('Оценочный профиль элементов не смешивается со сметными весами.')
        elements.validate(element_profile, full)
        # Origin and building type belong to the code catalog, never caller prose.
        cfg.update(label=elements.TITLE, building_type=elements.TITLE, source_reference=elements.SOURCE)
    included = _ids(cfg.get('included_ids', list(full) if cfg['scope_kind'] == 'gpr_all' else None), 'состав показателя')
    excluded = _ids(cfg.get('excluded_ids', []), 'исключения')
    if not included or included & excluded or included | excluded != set(full):
        raise ValueError('Состав показателя и явные исключения должны без пересечений покрывать выбранный полный источник.')
    if cfg['scope_kind'] == 'gpr_all' and excluded:
        raise ValueError('Показатель gpr_all должен включать весь полный ГПР без исключений.')
    if element_profile is not None and set(element_profile['assignments']) & excluded:
        raise ValueError('Исключённая работа не должна одновременно иметь долю элемента.')
    # Exact unique definitions are used immediately. Only exceptions need an override.
    by_definition = {}
    for key, row in full.items():
        by_definition.setdefault(physical.definition(row), []).append(key)
    links = {key: by_definition[physical.definition(row)][0] for key, row in remaining.items()
             if len(by_definition.get(physical.definition(row), [])) == 1}
    overrides = cfg.get('crosswalk') or []
    if not isinstance(overrides, list) or len(overrides) > MAX_MEMBERS:
        raise ValueError('Слишком много исключений сопоставления.')
    seen = set()
    for link in overrides:
        if not isinstance(link, dict) or set(link) != {'remaining_id', 'full_id'}:
            raise ValueError('Исключение сопоставления задаётся двумя идентификаторами.')
        rid, fid = link['remaining_id'], link['full_id']
        if not isinstance(rid, str) or not isinstance(fid, str) or rid not in remaining or fid not in full or rid in seen:
            raise ValueError('Неизвестное или повторное сопоставление работы.')
        if str(remaining[rid].get('object') or '').strip().casefold() != str(full[fid].get('object') or '').strip().casefold():
            raise ValueError('Нельзя переносить выполнение между разными корпусами.')
        links[rid] = fid
        seen.add(rid)
    if (set(links) != set(remaining) or len(set(links.values())) != len(links)) and not (element_profile is not None and cfg.get('full_scope_confirmed') is not True):
        raise ValueError('Не все работы остаточного ГПР однозначно сопоставлены с полным составом. Уточните только исключения.')
    outside = set(full)-set(links.values())
    declared = _ids(cfg.get('outside_completed_ids', []), 'подтверждённые работы вне остаточного перечня')
    outside_confirmed = declared == outside and (not outside or isinstance(cfg.get('owner_note'), str) and bool(cfg['owner_note'].strip()))
    if element_profile is not None:
        generated, _ = elements.weights(element_profile, {k: row for k, row in full.items() if k in included})
        cfg['weights'] = [{'full_id': key, 'value': value} for key, value in generated.items()]
    weights = cfg.get('weights') or []
    if not isinstance(weights, list) or len(weights) > MAX_MEMBERS:
        raise ValueError('Слишком много весов.')
    weight_ids, positions = set(), set()
    for weight in weights:
        if not isinstance(weight, dict) or set(weight)-{'full_id', 'value', 'planned_cost_split', 'basis', 'valuation_key', 'position_keys'}:
            raise ValueError('Вес содержит неизвестные поля.')
        key, value = weight.get('full_id'), weight.get('value')
        if not isinstance(key, str) or key not in included or key in weight_ids or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError('Вес должен быть конечным неотрицательным числом одной работы выбранного состава.')
        weight_ids.add(key)
        if cfg['basis'] == 'smr_cost':
            if weight.get('planned_cost_split') is not True or weight.get('basis') not in {'with_vat', 'without_vat', 'unspecified'}:
                raise ValueError('Для сметного веса нужны полная стоимость СМР и основание НДС.')
            valuation = weight.get('valuation_key')
            if not isinstance(valuation, list) or len(valuation) > 5 or any(not isinstance(v, (str, int)) or isinstance(v, bool) for v in valuation):
                raise ValueError('Укажите однозначное основание оценки стоимости.')
            keys = _ids(weight.get('position_keys'), 'позиции стоимости СМР')
            if not keys or positions & keys:
                raise ValueError('Позиции стоимости повторяются в нескольких работах; двойной вес не допускается.')
            positions.update(keys)
        elif set(weight)-{'full_id', 'value'}:
            raise ValueError('Оценочные доли и сметные основания не смешиваются.')
    cfg.update(included_ids=sorted(included), excluded_ids=sorted(excluded),
               crosswalk=[{'remaining_id': rid, 'full_id': fid,
                           'basis': 'explicit_override' if rid in seen else 'exact_definition'} for rid, fid in sorted(links.items())],
               outside_completed_ids=sorted(declared), weights=sorted(weights, key=lambda x: x['full_id']),
               remaining_source_sha256=current['source_sha256'], full_fingerprint=_fingerprint(full),
               remaining_fingerprint=_fingerprint(remaining))
    # Validate a complete supplied weight set now; partial profiles may save
    # their scope but cannot yield a number until every weight is available.
    if weight_ids == included and element_profile is None:
        _weight_check(cfg)
    sha = _digest(cfg)
    return {'profile': cfg, 'profile_sha256': sha, 'expected_revision': expected_revision,
            'review': {'full_works': len(full), 'remaining_works': len(remaining), 'included_works': len(included),
                       'excluded_works': len(excluded), 'outside_completed_works': len(declared), 'outside_candidate_ids': sorted(outside), 'outside_confirmed': outside_confirmed,
                       'automatic_links': len(links)-len(seen), 'explicit_links': len(seen),
                       'known_weights': len(weights), 'full_scope_confirmed': cfg.get('full_scope_confirmed') is True,
                       'objects': sorted({row.get('object') or 'Общие работы' for key, row in full.items() if key in included})},
            'applied': False}


def _weight_check(profile, weights=None, *, require_total=True):
    weights = profile['weights'] if weights is None else weights
    if (len({w.get('full_id') for w in weights}) != len(weights)
            or any(isinstance(w.get('value'), bool) or not isinstance(w.get('value'), (int, float))
                   or not math.isfinite(w['value']) or w['value'] < 0 for w in weights)):
        raise ValueError('Веса повторяются или содержат недопустимое значение.')
    if not weights or math.fsum(w['value'] for w in weights) <= 0:
        raise ValueError('Нет положительных весов полного состава.')
    if profile['basis'] != 'estimated_elements':
        metric = quantities.aggregate_quantities([{'member_key': w['full_id'], 'progress': 0,
            'unit': 'доля работы', 'planned_work_amount': w['value'], 'planned_cost_split': w['planned_cost_split'],
            'planned_work_amount_basis': w['basis'], 'valuation_key': w.get('valuation_key') or []} for w in weights])
        if metric['ratio'] is None:
            raise ValueError(metric['reason'])


@after_source_write(project_position=0, project_keyword='project')
def save(project, configuration, *, expected_source_sha256, expected_source_revision,
         expected_revision, expected_profile_sha256, author=''):
    folder = monitor._project_dir(project)
    with versions.lock(folder/'baseline'):
        # A fresh, uncached source read under the same cross-worker lock.
        fresh = versions.state(folder/'baseline', monitor._legacy_baseline_file(project), versions._now().date().isoformat())
        if fresh['source_sha256'] != expected_source_sha256 or fresh['revision'] != expected_source_revision or len(fresh['versions']) != expected_source_revision:
            raise versions.ScheduleVersionConflict('Утверждённый источник изменился.')
        result = preview(project, configuration, expected_source_sha256=expected_source_sha256,
            expected_source_revision=expected_source_revision, expected_revision=expected_revision)
        if result['profile_sha256'] != expected_profile_sha256:
            raise versions.ScheduleVersionConflict('Профиль изменился после проверки.')
        draft = result['profile'].get('element_profile') is not None and result['profile'].get('full_scope_confirmed') is not True
        if not draft and not result['review']['outside_confirmed']:
            raise ValueError('Решение100% должно явно покрывать работы вне остаточного перечня и иметь основание.')
        if len(_events(project)) >= 100:
            raise ValueError('Достигнут предел профилей готовности.')
        if not draft and result['profile'].get('full_scope_confirmed') is not True:
            raise ValueError('Подтвердите полный состав выбранного показателя, а не только наличие файла.')
        events = _events(project)
        if events and result['profile']['effective_from'] < events[-1]['profile']['effective_from']:
            raise ValueError('Нельзя обойти уже сохранённый будущий профиль.')
        event = {'revision': len(events)+1, 'recorded_at': versions._now().isoformat(), 'author': str(author)[:200],
                 'profile_sha256': result['profile_sha256'], 'profile': result['profile']}
        if event['profile']['effective_from'] < event['recorded_at'][:10]:
            raise ValueError('Дата изменилась во время проверки. Проверьте профиль заново.')
        encoded = json.dumps({'schema': 1, 'events': [*events, event]}, ensure_ascii=False).encode()
        if len(encoded) > 16*1024*1024:
            raise ValueError('Достигнут предел истории профилей.')
        versions._atomic(folder/'readiness_profiles.json', encoded)
    return {'revision': event['revision'], 'profile_sha256': event['profile_sha256'], 'applied': True}


def model(work_fact, *, cut, baseline_scope, source_sha256, profile=None, full_rows=None, blockers=()):
    """Pure projection; profile absence never expands a remaining list to a project."""
    works = work_fact.get('works') or {}
    entries = [dict(value, id=key, primary=value.get('primary') or {}) for key, value in works.items()]
    reason = 'Нет подтверждённого полного состава и весов. Показан текущий остаточный перечень.' if baseline_scope == 'remaining_work' else 'Нет подтверждённого профиля полного состава и весов.'
    current_estimate = bool(profile and profile.get('scope_kind') == CURRENT_ESTIMATE)
    active = bool(profile and (profile.get('full_scope_confirmed') is True or current_estimate)
                  and (not current_estimate or profile.get('full_source_sha256') == source_sha256)
                  and profile.get('remaining_source_sha256') == source_sha256
                  and profile['effective_from'] <= cut and full_rows)
    if active:
        links = profile['crosswalk']
        matched = {link['full_id'] for link in links}
        outside = set(full_rows)-matched
        if (len(matched) != len(links) or {link['remaining_id'] for link in links} != set(works)
                or len({link['remaining_id'] for link in links}) != len(links)
                or matched-set(full_rows) or set(profile['outside_completed_ids']) != outside
                or (current_estimate and outside)
                or set(profile['included_ids']) & set(profile['excluded_ids'])
                or set(profile['included_ids']) | set(profile['excluded_ids']) != set(full_rows)):
            active = False
            reason = 'Полный состав или сопоставление работ не подтверждены однозначно.'
    if active:
        full = full_rows
        reverse = {link['full_id']: link['remaining_id'] for link in profile['crosswalk']}
        entries = []
        for fid in profile['included_ids']:
            row = full[fid]
            if fid in reverse:
                fact = (works.get(reverse[fid]) or {}).get('primary') or {}
            else:
                fact = {'value': 1.0, 'basis': 'owner_outside_remaining', 'label': 'Решение владельца',
                        'source': 'Подтверждённые работы вне остаточного перечня', 'date': profile['effective_from'], 'actual_finish': None}
                identity = physical.definition(row)
                if any(tuple(b.get('definition') or ()) == identity and any(
                    completed._supersedes(tuple(reading), (profile['effective_from'], profile.get('recorded_at') or '')) for reading in b.get('observations') or []) for b in blockers):
                    fact = dict(fact, value=None, requires_reconciliation=True, reason='Есть более позднее противоречащее показание; требуется сверка.')
            entries.append(dict(row, id=fid, primary=fact))
    elif profile:
        reason = 'Профиль относится к другому источнику или ещё не действует на выбранную дату.'
    weight_map = {w['full_id']: w['value'] for w in (profile or {}).get('weights') or []} if active else {}

    def group(name, rows, *, project_group=False):
        counts = {'completed': 0, 'in_progress': 0, 'not_started': 0, 'unknown': 0}
        dates, sources, numeric, eligible_count, reconcile = set(), set(), 0, 0, 0
        weighted, row_values = [], []
        own_weights = [w for w in (profile or {}).get('weights') or [] if w['full_id'] in {row['id'] for row in rows}] if active else []
        weight_reason = ''
        complete_weights = active and {w['full_id'] for w in own_weights} == {row['id'] for row in rows} and len(own_weights) == len(rows)
        if complete_weights:
            try:
                _weight_check(profile, own_weights, require_total=project_group)
            except ValueError as exc:
                complete_weights, weight_reason = False, str(exc)
        for row in rows:
            fact = row.get('primary') or {}
            value = fact.get('value')
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and 0 <= value <= 1
            numeric += valid
            blocked = fact.get('requires_reconciliation') is True
            reconcile += blocked
            day = monitor._day(fact.get('date'))
            eligible = valid and day is not None and day.isoformat() <= cut and not blocked
            eligible_count += eligible
            counts['unknown' if not eligible else 'completed' if value == 1 else 'not_started' if value == 0 else 'in_progress'] += 1
            if eligible:
                dates.add(day.isoformat())
                if fact.get('label'):
                    sources.add(fact['label'])
                row_values.append(value)
                if row['id'] in weight_map:
                    weighted.append(value*weight_map[row['id']])
        total_weight = math.fsum(w['value'] for w in own_weights)
        value = math.fsum(weighted)/total_weight if complete_weights and total_weight > 0 and counts['unknown'] == 0 else None
        group_reason = ''
        if not active:
            group_reason = reason
        elif not complete_weights:
            group_reason = weight_reason or 'Не для всех работ этого состава подтверждены веса.'
        elif counts['unknown']:
            group_reason = ('Показания требуют сверки.' if reconcile else 'Не все работы имеют пригодное датированное показание на выбранную дату.')
        if value is not None and value >= 1-1e-9 and any(p < 1-1e-9 for p in row_values):
            value = None
            group_reason = 'Есть незавершённая работа с нулевым весом;100%веса не подтверждают завершение всех работ.'
        return {'name': name, 'progress': value, 'counts': counts, 'total': len(rows), 'known_readings': eligible_count,
                'numeric_readings': numeric, 'known_weights': len(own_weights), 'requires_reconciliation': reconcile,
                'source_dates': sorted(dates), 'sources': sorted(sources), 'reason': group_reason,
                'work_ids': [row['id'] for row in rows]}
    corpora = {}
    for row in entries:
        corpora.setdefault(row.get('object') or 'Общие работы', []).append(row)
    project = group('Проект', entries, project_group=True)
    result = {'project': project, 'corpora': [group(name, rows) for name, rows in sorted(corpora.items())],
            'full_scope_confirmed': active and not current_estimate,
            'scope_label': ('Оценочная готовность по текущему ГПР' if current_estimate else 'Строительная готовность СМР' if profile['scope_kind'] == 'construction' else 'Готовность работ по ГПР') if active else 'Текущий остаточный перечень' if baseline_scope == 'remaining_work' else 'Текущий ГПР',
            'basis_label': BASIS[profile['basis']] if active else None, 'estimated': active and profile['basis'] == 'estimated_elements',
            'profile_label': profile.get('label') if active else None, 'source_reference': profile.get('source_reference') if active else None,
            'excluded_works': len(profile['excluded_ids']) if active else 0,
            'reason': project['reason'],
            'historical_completed_works': ((work_fact.get('completed_facts') or {}).get('counts') or {}).get('confirmed_works', 0),
            'source_sha256': source_sha256, 'cut': cut}
    element_config = (profile or {}).get('element_profile')
    projection = elements.projection(entries, element_config, cut=cut, confirmed=active)
    result.update({key: value for key, value in projection.items() if key not in {'project', 'corpora'}})
    if element_config is not None:
        result.update(project=projection['project'], corpora=projection['corpora'], reason=projection['project']['reason'],
                      source_reference=elements.SOURCE, estimated=True, profile_label=elements.TITLE,
                      basis_label=BASIS['estimated_elements'])
    if active and current_estimate:
        groups = [result['project'], *result['corpora'],
                  *(cell for row in result['matrix'] for cell in row['cells'])]
        for group in groups:
            group['partial'] = True
            group['reason'] = ' '.join(filter(None, (CURRENT_ESTIMATE_NOTE, group['reason'])))
        result['reason'] = result['project']['reason']
    if active and element_config is None:
        result['weighted_calendar_weights'] = weight_map
    # Only the owner's explicitly confirmed full-source completions can
    # bridge a missing current row. Do not infer completion or construction
    # classification from the residual list; preserve reconciliation flags.
    if active and not current_estimate:
        result['weighted_calendar_outside'] = {}
        for row in entries:
            if reverse.get(row['id']) is not None:
                continue
            fact = row.get('primary') or {}
            if fact.get('basis') != 'owner_outside_remaining':
                continue
            start, end = monitor._day(row.get('start')), monitor._day(row.get('finish'))
            result['weighted_calendar_outside'][row['id']] = dict(
                construction_work=row.get('construction_work'),
                object=row.get('object'), section=row.get('section'), name=row.get('name'),
                plan_start=start.isoformat() if start else None,
                plan_finish=end.isoformat() if end else None,
                display_progress=dict(value=fact.get('value'), date=fact.get('date'),
                                      requires_reconciliation=fact.get('requires_reconciliation')))
    if not active:
        result['weighted_calendar_weights'] = {}
        result['forecast_scope'] = {}  # An old profile cannot scope current rows.
    # Projection groups use full-source IDs for an active profile. Display
    # rows retain current-source IDs, even when the same strings mean other
    # works. Only the validated crosswalk may bridge those namespaces.
    result['forecast_identity'] = dict(
        id_scope='full_source' if active else 'current_source',
        source_sha256=source_sha256,
        full_source_sha256=profile.get('full_source_sha256') if active else None,
        remaining_ids={str(row['id']): reverse.get(row['id']) if active else row['id']
                       for row in entries})
    result['profile_state'] = 'active' if active else 'invalid' if profile else 'absent'
    result['profile_state_reason'] = ('bound_profile' if active else
                                    'profile_identity_or_membership' if profile else 'no_profile')
    result['profile_reference_source_sha256'] = profile.get('full_source_sha256') if active else None
    return result


def build(project, cut, schedule):
    try:
        events = _events(project)
        history_error = None
    except (OSError, ValueError, KeyError, TypeError) as exc:
        events, history_error = [], 'Профиль готовности не прочитан. Текущие показания работ сохранены.'
    event = next((event for event in reversed(events) if event['profile']['effective_from'] <= cut), None)
    profile, full = (dict(event['profile'], recorded_at=event['recorded_at']) if event else None), None
    error = None
    if profile:
        try:
            full = _catalog(project, profile['full_source_sha256'], full=profile.get('scope_kind') != CURRENT_ESTIMATE, effective_from=profile['effective_from'])
            if _fingerprint(full) != profile['full_fingerprint']:
                raise ValueError('Полный состав изменился после подтверждения.')
        except (OSError, ValueError) as exc:
            error, profile = str(exc), None
    selected = schedule.get('approved_plan') or {}
    carry = None
    if (profile and profile.get('scope_kind') == CURRENT_ESTIMATE
            and profile['remaining_source_sha256'] != selected.get('source_sha256')):
        from developaid_readiness_date_carry import DateCarryProblem, project as date_projection
        try:
            profile, full, carry = date_projection(project, profile, selected.get('source_sha256'))
            carry.update(profile_revision=event['revision'], profile_sha256=event['profile_sha256'],
                         profile_effective_from=event['profile']['effective_from'], recorded_at=event['recorded_at'])
        except DateCarryProblem as exc:
            # A failed proof never revives an old profile or substitutes weights.
            profile, full = None, None
            error = 'Перенос долей на новый источник не подтверждён. '+str(exc)+' Текущие показания сохранены.'
    result = model(schedule.get('work_fact') or {}, cut=cut, baseline_scope=schedule.get('baseline_scope', 'full_schedule'),
                   source_sha256=selected.get('source_sha256'), profile=profile, full_rows=full,
                   blockers=(schedule.get('completed_facts') or {}).get('completion_blockers') or [])
    if error or history_error:
        result['reason'] = error or history_error
    result['profile_revision'] = (event or {}).get('revision', 0)
    result['profile_sha256'] = (event or {}).get('profile_sha256', '')
    result['profile_effective_from'] = ((event or {}).get('profile') or {}).get('effective_from', '')
    # Keep the owner event's source before the audited date-only projection.
    result['profile_reference_source_sha256'] = ((event or {}).get('profile') or {}).get('full_source_sha256')
    if carry:
        result['profile_source_carry'] = carry
    if schedule.get('fact_source_carry'):
        result['fact_source_carry'] = schedule['fact_source_carry']
    latest = events[-1] if events else {}
    result.update(latest_profile_revision=latest.get('revision', 0),
                  latest_profile_sha256=latest.get('profile_sha256', ''),
                  latest_profile_effective_from=(latest.get('profile') or {}).get('effective_from', ''),
                  pending_profile='future' if latest and latest['profile']['effective_from'] > cut else None)
    if latest and not event:
        result['reason'] = 'Сохранённый профиль ещё не действует на выбранную дату. Текущие показания показаны отдельно.'
        result.update(profile_state='future', profile_state_reason='profile_not_yet_effective')
    if error or history_error:
        result.update(profile_state='invalid', profile_state_reason=(
            'profile_history_unreadable' if history_error else 'profile_source_unconfirmed'))
    return result


def editor(project, *, full_source_sha256=''):
    """Load saved choices from disk; callers supply no work labels or paths."""
    events = _events(project)
    current = monitor._working_baseline_state(project)
    base = monitor._baseline_state(project)
    legacy_sha = base['versions'][0]['previous_source_sha256'] if base['versions'] else base['source_sha256']
    choices = []
    if legacy_sha and monitor._legacy_baseline_file(project) is not None:
        choices.append({'sha256': legacy_sha, 'label': 'Первый сохранённый ГПР — полноту нужно подтвердить'})
    today = versions._now().date().isoformat()
    for event in base['versions']:
        if event.get('baseline_scope', 'full_schedule') == 'full_schedule' and event['effective_from'] <= today and event['source_sha256'] not in {c['sha256'] for c in choices}:
            choices.append({'sha256': event['source_sha256'], 'label': 'Полный ГПР от '+event['effective_from']})
    if current.get('baseline_scope') == 'remaining_work' and current.get('source_sha256'):
        choices.append({'sha256': current['source_sha256'], 'label': 'Действующий ГПР — оценка по известным работам',
                        'scope_kind': CURRENT_ESTIMATE})
    latest = events[-1] if events else None
    previous_sha = ((latest or {}).get('profile') or {}).get('full_source_sha256')
    if previous_sha not in {choice['sha256'] for choice in choices}:
        previous_sha = None
    sha = full_source_sha256 or previous_sha or (current.get('source_sha256') if choices else '')
    if not sha:
        return {'available': False, 'reason': 'Среди сохранённых источников нет подтверждённого полного ГПР. Остаточный перечень не заменяет полный состав.'}
    if not isinstance(sha, str) or not versions._SHA.fullmatch(sha):
        raise ValueError('Выберите отпечаток сохранённого полного ГПР.')
    selected_choice = next((choice for choice in reversed(choices) if choice['sha256'] == sha), {})
    scope_kind = selected_choice.get('scope_kind', 'construction')
    full = _catalog(project, sha, full=scope_kind != CURRENT_ESTIMATE, effective_from=today)
    remaining = _catalog(project, current['source_sha256'])
    previous = next((e for e in reversed(events) if e['profile']['full_source_sha256'] == sha and e['profile'].get('element_profile')), None)
    carry = None
    history_sha = sha
    history_events = events
    if previous is None and scope_kind == CURRENT_ESTIMATE and sha == current['source_sha256']:
        candidate = next((e for e in reversed(events) if e['profile']['effective_from'] <= today), None)
        if candidate:
            from developaid_readiness_date_carry import DateCarryProblem, project as date_projection
            try:
                projected, full, carry = date_projection(project, candidate['profile'], sha)
                previous = dict(candidate, profile=projected)
                history_sha = candidate['profile']['full_source_sha256']
                history_events = [e for e in events if e['revision'] <= candidate['revision']]
                carry.update(profile_revision=candidate['revision'], profile_sha256=candidate['profile_sha256'],
                             profile_effective_from=candidate['profile']['effective_from'], recorded_at=candidate['recorded_at'])
            except DateCarryProblem:
                pass  # The existing unsaved blank editor remains available.
    if previous:
        cfg = copy.deepcopy({k: v for k, v in previous['profile'].items() if k in CONFIG_FIELDS})
        cfg['crosswalk'] = [{k: link[k] for k in ('remaining_id', 'full_id')} for link in cfg['crosswalk'] if link.get('basis') == 'explicit_override']
        if previous['profile']['remaining_source_sha256'] != current['source_sha256']:
            cfg.update(full_scope_confirmed=False, outside_completed_ids=[], owner_note='', crosswalk=[])
    else:
        cfg = dict(label=elements.TITLE, scope_kind=scope_kind,
                   scope_note=CURRENT_ESTIMATE_NOTE if scope_kind == CURRENT_ESTIMATE else 'Явно подтверждённый строительный состав жилых корпусов; паркинг отдельно.',
                   basis='estimated_elements', source_reference=elements.SOURCE, building_type=elements.TITLE,
                   full_source_sha256=sha, full_scope_confirmed=False, included_ids=list(full), excluded_ids=[],
                   outside_completed_ids=[], owner_note='', crosswalk=[], weights=[],
                   element_profile=dict(id=elements.PROFILE_ID, overrides={}, assignments={}, objects={}))
    cfg['effective_from'] = max(today, cfg.get('effective_from') or today)
    by_definition = {}
    for key, row in full.items():
        by_definition.setdefault(physical.definition(row), []).append(key)
    automatic = {key: by_definition[physical.definition(row)][0] for key, row in remaining.items() if len(by_definition.get(physical.definition(row), [])) == 1}
    links = dict(automatic)
    links.update({link['remaining_id']: link['full_id'] for link in cfg['crosswalk']})
    outside = set(full)-set(links.values())
    shares = elements.catalog(cfg['element_profile']['overrides'])
    weights, weight_reasons = elements.weights(cfg['element_profile'], {k: row for k, row in full.items() if k in cfg['included_ids']})
    element_values = {row['id']: row['value'] for row in shares}
    def work_editor(key, row):
        assignment = cfg['element_profile']['assignments'].get(key) or {}
        element_value = element_values.get(assignment.get('element_id'), 0)
        share = weights[key]/element_value*100 if key in weights and element_value > 0 else None
        return dict(id=key, name=row.get('name') or key, object=row.get('object') or 'Общие работы',
                    section=row.get('section') or 'Без этапа', calculated_share=share,
                    weight_reason=weight_reasons.get(key, ''))
    for share in shares:
        changes, previous_override = [], None
        for e in history_events:
            if e['profile']['full_source_sha256'] != history_sha:
                continue
            overrides = (e['profile'].get('element_profile') or {}).get('overrides', {})
            override = overrides.get(share['id'])
            if override is not None and override != previous_override:
                changes.append(e)
            previous_override = override
        if share['origin'] == 'manual' and changes:
            change = changes[-1]
            share.update(author=change['author'], recorded_at=change['recorded_at'])
    def history_methods(event):
        assignments = (event['profile'].get('element_profile') or {}).get('assignments', {})
        try:
            return elements.internal.methods(assignments)
        except KeyError:
            # History is evidence, not an active weight or a guessed method.
            return ['Неизвестное основание внутренних долей']
    return dict(available=True, configuration=cfg, options=dict(expected_source_sha256=current['source_sha256'], expected_source_revision=current['revision'], expected_revision=len(events)),
                source_carry=carry,
                sources=choices, elements=shares, profile_id=elements.PROFILE_ID, title=elements.TITLE, source=elements.SOURCE, source_url=elements.SOURCE_URL, accepted_on=elements.ACCEPTED_ON,
                works=[work_editor(key, row) for key, row in full.items()],
                unmatched=[dict(id=key, name=row.get('name') or key, object=row.get('object') or 'Общие работы') for key, row in remaining.items() if key not in automatic],
                outside=[dict(id=key, name=full[key].get('name') or key, object=full[key].get('object') or 'Общие работы') for key in sorted(outside)],
                history=[dict(revision=e['revision'], recorded_at=e['recorded_at'], author=e['author'],
                              source_sha256=e['profile']['full_source_sha256'], profile_sha256=e['profile_sha256'],
                              effective_from=e['profile']['effective_from'],
                              corpus_shares=(e['profile'].get('element_profile') or {}).get('corpus_shares', {}),
                              internal_methods=history_methods(e),
                              overrides=(e['profile'].get('element_profile') or {}).get('overrides', {})) for e in history_events if e['profile']['full_source_sha256'] == history_sha])


def render(state, *, show_forecast=True):
    """One compact state and substantive corpus facts before the work chart."""
    if not state:
        return ''
    esc = lambda value: html.escape(str(value if value is not None else ''), quote=True)
    from developaid_schedule_visual import date_text
    from developaid_gpr_summary import gpr_summary
    summary = gpr_summary(state, state.get('cut'))
    project = state['project']
    def facts(row):
        c = row['counts']
        return 'Завершено: '+str(c['completed'])+' · в работе: '+str(c['in_progress'])+' · не начато: '+str(c['not_started'])+' · неизвестно: '+str(c['unknown'])
    def evidence(row):
        eligible = row.get('eligible_readings', row['known_readings'])
        weighted = ' · включено во взвешенный расчёт: '+str(row['known_readings']) if 'eligible_readings' in row else ''
        weight_label = 'веса полного состава' if state['full_scope_confirmed'] else 'работы с заданным весом'
        return 'Пригодные показания: '+str(eligible)+' из '+str(row['total'])+weighted+' · '+weight_label+': '+str(row['known_weights'])+' из '+str(row['total'])+'. Даты учтённых источников: '+(', '.join(date_text(day) for day in row['source_dates']) or 'нет учтённых показаний')+'. '+', '.join(row['sources'])
    def card(row):
        value = 'Не определена' if row['progress'] is None else f"{row['progress']*100:.1f}%".replace('.', ',')
        partial = '<p>По известным данным; состав учтён не полностью.</p>' if row.get('partial') and row['progress'] is not None else ''
        coverage = ('<p>Покрытие веса: '+esc(f"{row['coverage']:.1f}%".replace('.', ','))+
                    (' · показания от '+esc(date_text(row['oldest_date'])) if row.get('oldest_date') else '')+'</p>') if row.get('coverage') is not None else ''
        bar = '' if row['progress'] is None else '<span class="readiness-meter" aria-hidden="true"><i style="width:'+str(max(0,min(100,row['progress']*100)))+'%"></i></span>'
        return '<article class="readiness-item"><h4>'+esc(row['name'])+'</h4><strong>'+esc(value)+'</strong>'+bar+'<details><summary>Данные</summary>'+partial+coverage+'<p>'+esc(facts(row))+'</p><p>'+esc(evidence(row))+'</p><p>'+esc(row['reason'])+'</p></details></article>'
    known = project['progress'] is not None or any(row['progress'] is not None for row in state['corpora'])
    heading = state['scope_label']+(' · оценочный профиль' if state['estimated'] and not state['scope_label'].startswith('Оценочная') else '')
    out = ['<style>.readiness-summary{padding:12px 16px;border-bottom:1px solid #dce3ed;overflow-wrap:anywhere}.readiness-summary h3{font-size:15px;margin:0 0 7px}.readiness-summary p{font-size:12px;line-height:1.45;margin:5px 0}.readiness-summary summary{cursor:pointer;font-size:12px}.readiness-project-value{display:block;font-size:24px;margin:5px 0}.readiness-corpus-table,.readiness-estimate-table{width:100%;border-collapse:collapse;font-size:12px;margin:9px 0}.readiness-corpus-table th,.readiness-corpus-table td,.readiness-estimate-table th,.readiness-estimate-table td{padding:7px 4px;border-bottom:1px solid #dce3ed;text-align:right;vertical-align:top}.readiness-corpus-table th:first-child,.readiness-estimate-table th{text-align:left;overflow-wrap:anywhere}.readiness-corpus-table thead th{font-weight:600;font-size:11px}.readiness-corpus-table tbody th{max-width:120px}.readiness-estimate-reference{margin-top:9px}.readiness-estimate-reference p{max-width:850px}.readiness-matrix{max-width:100%;overflow-x:auto}.readiness-matrix table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:12px}.readiness-matrix th,.readiness-matrix td{padding:7px;border:1px solid #dce3ed;overflow-wrap:anywhere;vertical-align:top}@media(max-width:640px){.readiness-summary{padding:10px 12px}.readiness-corpus-table{font-size:11px}.readiness-corpus-table th,.readiness-corpus-table td{padding:6px 3px}.readiness-corpus-table thead th{font-size:10px}}</style>',
           '<section class="readiness-summary"><h3>'+esc(heading)+'</h3>']
    out.append('<style>@media print{.readiness-project-gap::details-content{content-visibility:visible!important;display:block!important}}</style>')
    out.append('''<style>
.readiness-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(250px,100%),1fr));gap:10px}.readiness-item{border:1px solid #dce3ed;border-radius:7px;padding:10px}.readiness-item h4{margin:0 0 7px}.readiness-item strong{font-size:20px}.readiness-item details{margin-top:7px}
.readiness-meter{display:block;height:5px;border-radius:4px;background:#e6edf5;overflow:hidden;margin-top:7px}.readiness-meter i{display:block;height:100%;background:#34567a;border-radius:4px}
.readiness-cell-plan{display:block;font-size:9px;line-height:1.15;margin-top:4px;color:#465d72}.readiness-cell-plan time{white-space:nowrap}.readiness-forecast-label{display:block;font-size:9px;line-height:1.1;margin-top:4px}.readiness-cell-forecast{display:block;font-size:10px;line-height:1.15;white-space:nowrap;margin-top:2px;color:#465d72}.readiness-forecast-basis,.readiness-forecast-coverage{display:block;font-size:9px;line-height:1.1;margin-top:2px;color:#607084}
.readiness-matrix table{min-width:calc(90px + var(--readiness-columns)*70px)}.readiness-matrix th:first-child{width:30%}.readiness-matrix td{text-align:center;vertical-align:middle}.readiness-matrix td strong{white-space:nowrap;font-size:14px}.readiness-matrix .readiness-total{background:#eaf1fa}.readiness-total strong{font-size:17px!important}.readiness-matrix-evidence{margin-top:10px}.readiness-matrix-evidence article{border-bottom:1px solid #dce3ed;padding:6px 0}.readiness-matrix-evidence h4{font-size:12px;margin:4px 0}.readiness-method{margin:8px 0}.readiness-grid{margin:8px 0 10px}
@media(max-width:640px){.readiness-summary{padding:10px}.readiness-grid{grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}.readiness-item{padding:8px 6px}.readiness-item h4{font-size:11px}.readiness-item strong{font-size:21px}.readiness-item:has(details[open]){grid-column:1/-1}.readiness-matrix th,.readiness-matrix td{padding:7px 4px}.readiness-matrix th{font-size:11px}.readiness-matrix th:first-child{width:30%}.readiness-matrix td strong{font-size:13px}.readiness-total strong{font-size:14px!important}}
@media print{.readiness-summary details::details-content{content-visibility:visible!important;display:block!important}body.gpr-print-mode .readiness-summary .readiness-weighted-evidence{display:block!important}}
</style>''')
    milestone = state.get('milestone_plan') or {}
    if milestone.get('date'):
        out.append('<p class="readiness-milestone-plan"><b>'+esc(milestone['label'])+': '+esc(date_text(milestone['date']))+'</b></p>')
    if known:
        if any(row.get('partial') for row in state['corpora']):
            out.append('<p>По известным данным · состав учтён не полностью.</p>')
        out.append('<div class="readiness-grid">'+''.join(card(row) for row in state['corpora'])+'</div>')
    if project['progress'] is not None:
        out.append('<h4>Всего по жилым корпусам</h4>' if state.get('estimated') else '<h4>Общая готовность</h4>')
        out.append('<strong class="readiness-project-value">'+esc(summary['value'])+'</strong>')
        if project.get('coverage') is not None:
            out.append('<p class="readiness-project-coverage">Расчёт охватывает '+esc(f"{project['coverage']:.1f}%".replace('.', ','))+' оценочного веса разделов.</p>')
        if state.get('project_weight_estimated'):
            out.append('<p class="readiness-corpus-assumption">'+esc(state['project_weight_basis'])+'. Допущение для общей оценки СМР; ПИР и паркинг в неё не включены.</p>')
        if show_forecast and summary['plan_text']:
            out.append('<p class="readiness-project-plan"><b>'+esc(summary['plan_text'])+'</b></p>')
        if show_forecast and summary['finish']:
            out.append('<p class="readiness-project-forecast"><b>'+esc(summary['forecast_text'])+'</b></p>')
        out.append('<p class="readiness-project-asof">'+esc(summary['as_of_text'])+'</p>')
        if project.get('partial'):
            out.append('<p>Оценка по известной части состава.</p><details class="readiness-project-reasons"><summary>Что не учтено в оценке</summary><p>'+esc(project['reason'])+'</p></details>')
    elif known:
        out.append('<details class="readiness-project-gap readiness-gap"><summary>Общий показатель проекта пока не определён</summary><p>'+esc(project.get('reason') or state.get('reason'))+'</p><p>'+esc(facts(project))+'</p><p>'+esc(evidence(project))+'</p></details>')
    else:
        out.append('<p class="readiness-gap">Общая готовность пока не определена. '
                   +esc(project.get('reason') or state.get('reason'))+'</p>')
    if known:
        out.append('<details class="readiness-corpus-counts readiness-weighted-evidence"><summary>Состав и показания по корпусам</summary>')
    eligible = project.get('eligible_readings', project['known_readings'])
    dates = ', '.join(date_text(day) for day in project['source_dates']) or 'дата не указана'
    out.append('<p class="readiness-work-coverage"><b>Пригодные показания: '+str(eligible)+' из '+str(project['total'])+'</b> · '+esc(dates)+'. Процент каждой работы доступен в графике ниже.</p>')
    corps = [row for row in state['corpora'] if row['total']]
    weighted = any(row['progress'] is not None for row in corps)
    unknown = any(row['counts']['unknown'] for row in corps)
    out.append('<table class="readiness-corpus-table"><thead><tr><th scope="col">Корпус</th><th scope="col">Работ</th><th scope="col">Завершено</th><th scope="col">В работе</th><th scope="col">Не начато</th>'+('<th scope="col">Нет данных</th>' if unknown else '')+('<th scope="col">Готовность</th>' if weighted else '')+'</tr></thead><tbody>')
    for row in corps:
        counts = row['counts']
        value = '—' if row['progress'] is None else f"{row['progress']*100:.1f}%".replace('.', ',')+(' · частично' if row.get('partial') else '')
        if row.get('coverage') is not None and row['progress'] is not None:
            value += ' · покрытие веса '+f"{row['coverage']:.1f}%".replace('.', ',')
            if row.get('oldest_date'):
                value += ' · показания от '+date_text(row['oldest_date'])
        out.append('<tr data-corpus-facts-object="'+esc(row['name'])+'"><th scope="row">'+esc(row['name'])+'</th><td>'+str(row['total'])+'</td>'+''.join('<td>'+str(counts[k])+'</td>' for k in ('completed','in_progress','not_started'))+('<td>'+str(counts['unknown'])+'</td>' if unknown else '')+('<td>'+esc(value)+'</td>' if weighted else '')+'</tr>')
    out.append('</tbody></table>')
    if not known:
        out.append('<details class="readiness-corpus-counts"><summary>Основание общей готовности и источники</summary>')
    out.append('<p>'+esc(state.get('reason'))+'</p><p>'+esc(evidence(project))+'</p><p>'+esc(facts(project))+'</p></details>')
    out.append('<details class="readiness-method"><summary>Как рассчитана готовность</summary>')
    if state.get('estimated'):
        out.append('<p>Оценка по удельным весам видов работ'+(' с ручными долями' if state.get('manual') else '')+', не по объёмам этого проекта.</p>')
    if state.get('internal_weight_methods'):
        out.append('<p>Внутри разделов: '+esc('; '.join(state['internal_weight_methods']))+'. Число задач вес не определяет.</p>')
    if state.get('project_weight_basis'):
        out.append('<p>'+('Заданы экспертные доли корпусов: ' if state.get('project_weight_estimated') else 'Доли корпусов в общей готовности определены по полному сопоставимому плану: ')+esc(state['project_weight_basis'])+'. Оценочные доли разделов внутри корпуса сохранены.</p>')
    if state.get('profile_label') or state.get('basis_label'):
        out.append('<p>'+esc(state.get('profile_label'))+' · '+esc(state.get('basis_label'))+'</p>')
    out.append('</details>')
    # A matrix full of unknown weights adds no information to known work facts.
    meaningful = any(cell.get('progress') is not None for stage in state.get('matrix', []) for cell in stage['cells'])
    if meaningful:
        out.append(elements.render_matrix(state))
    out.append('<details class="readiness-estimate-reference"><summary>Оценочные доли видов работ</summary><p>'+esc(elements.TITLE)+'. '+('Исходная карта; применение и ручные изменения показаны в настройке состава.' if state['full_scope_confirmed'] or state.get('estimated') else 'Карта пока не применена к этому проекту: соответствия работ и полный состав не подтверждены.')+'</p><table class="readiness-estimate-table"><tbody>'+''.join('<tr><th scope="row">'+esc(row['name'])+'</th><td>'+str(row['default'])+'%</td></tr>' for row in elements.catalog())+'</tbody></table><p><a href="'+esc(elements.SOURCE_URL)+'">'+esc(elements.SOURCE)+'</a></p></details>')
    return ''.join(out)+'</section>'
