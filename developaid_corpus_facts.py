"""Reviewed corpus observations. Never import workbook dates into the plan."""
import datetime as dt
import hashlib
import json
from collections import defaultdict

import developaid_gpr_corpus as corpus
import developaid_monitor as monitor
import developaid_schedule_versions as versions


def _index(source):
    # Cell addresses move when a contractor inserts columns. Count duplicates
    # even when one occurrence is blank, so a blank cannot resolve ambiguity.
    index = defaultdict(list)
    for package in source['packages']:
        for scope in package['scopes']:
            key = tuple(' '.join(value.split()).casefold() for value in (
                scope['corpus'], package['group'], package['stage'], package['name']))
            index[key].append(scope)
    return index


def _events(root):
    # All consumers of one Monitor/report build see the same set of events.
    context = monitor._APPROVED_SCHEDULE_READ.get()
    key = ('corpus-observations', str(root))
    if context is not None and key in context:
        events = context[key]
    else:
        events = [json.loads(path.read_text(encoding='utf-8'))
                  for path in sorted((root / 'corpus_observations').glob('*.json'))]
        if context is not None:
            context[key] = events
    return events


def historical_plan(project, day, current):
    """Read a confirmed historical observation with its own plan and weights."""
    historical = monitor._baseline_state(project, day)
    approved = historical.get('approved_at') or ''
    if not approved or approved[:10] > day:
        return current
    events = _events(monitor._project_dir(project))
    if not any(e['visible_from'] <= day and e['revision'] == historical['revision']
               and e['plan'] == historical['source_sha256'] for e in events):
        return current
    from developaid_readiness_date_carry import DateCarryProblem, parent_facts
    try:
        # Keep the existing verified date-only projection when available.
        parent_facts(project, current['source_sha256'], day)
    except DateCarryProblem:
        return historical
    return current


def _targets(root, version):
    """Only explicit, unique pairs from the exact journaled workbook."""
    sha = version['source_sha256']
    path = root / 'baseline' / 'schedule_sources' / (sha + '.xlsx')
    raw = versions._read(path)
    if versions.digest(raw) != sha:
        raise ValueError('Не совпадает отпечаток версии ГПР.')
    source = corpus.read(raw)
    if not source:
        return {}
    ids = {w['id'] for w in corpus.as_schedule(source)['works']}
    targets = {}
    for key, rows in _index(source).items():
        if len(rows) == 1:
            tid = 'corpus:ГПР!' + rows[0]['source_cells']['progress']
            if tid in ids:
                targets[key] = tid
    return targets


def readings(root, state, cut):
    """Require continuous identity across every intervening revision."""
    catalogs = {}
    for event in _events(root):
        if event['visible_from'] > cut.isoformat():
            continue
        start, end = event['revision'], state['revision']
        items = event['items']
        if start == end and event['plan'] == state['source_sha256']:
            mapped = [(item['id'], item['value']) for item in items]
        elif 0 <= start < end:
            chain = state['versions'][start:end]
            if (not chain or chain[0]['previous_source_sha256'] != event['plan']
                    or chain[-1]['source_sha256'] != state['source_sha256']):
                continue
            # A missing/ambiguous row breaks lineage, even if it later returns.
            eligible = {tuple(i['identity']): i['value'] for i in items if i.get('identity')}
            for version in chain:
                sha = version['source_sha256']
                if sha not in catalogs:
                    catalogs[sha] = _targets(root, version)
                targets = catalogs[sha]
                eligible = {k: v for k, v in eligible.items() if k in targets}
                if not eligible:
                    break
            mapped = [(targets[k], value) for k, value in eligible.items()]
        else:
            continue
        for tid, value in mapped:
            yield tid, dt.date.fromisoformat(event['fact_day']), value


def _digest(review):
    return hashlib.sha256(json.dumps(review, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def review_source(project, source, state, fact_day):
    from developaid_schedule_gpr_forecast import history

    root = monitor._project_dir(project)
    today = versions._now().date()
    snapshot = source['taken_at']
    if not state.get('path') or not state.get('taken_at') or snapshot < state['taken_at']:
        raise ValueError('Выберите срез действующего утверждённого плана.')
    raw = versions._read(state['path'])
    if versions.digest(raw) != state['source_sha256']:
        raise ValueError('Изменился исходник утверждённого плана.')
    plan = corpus.read(raw)
    if not plan:
        return {'message': 'Файл сохранён для проверки. Утверждённый план не содержит корпусного ГПР.'}
    for previous in _events(root):
        if previous['file'] == source['sha256']:
            return {'duplicate': True, 'message': 'Этот файл уже применён. Дата факта — '
                    + monitor._dotted(previous['fact_day']) + '. Повторных записей нет.'}
    if fact_day:
        day = monitor._day(fact_day)
        if snapshot > today.isoformat():
            raise ValueError('Нельзя подтвердить будущий срез.')
        if not day or day.isoformat() != fact_day or day > today or fact_day > snapshot:
            raise ValueError('Укажите дату факта не позднее сегодняшнего дня и даты среза.')
    baseline = _index(plan)
    ids = {w['id'] for w in corpus.as_schedule(plan)['works']}
    points = history(project, today)
    items, skipped, headers = [], [], set()
    changed = stale = 0
    for key, scopes in _index(source).items():
        matches = baseline.get(key, [])
        for row in scopes:
            cell = row['source_cells']['progress']
            value = row['progress']
            if value is None:
                if row['raw']['progress'] or row['raw']['start'] or row['raw']['finish']:
                    skipped.append(cell + ' — нет процента')
                continue
            if not row['raw']['start'] and not row['raw']['finish'] and value == 0:
                skipped.append(cell + ' — ноль без подтверждённой применимости')
                continue
            if len(scopes) != 1 or len(matches) != 1:
                skipped.append(cell + ' — нет однозначной пары работы и корпуса')
                continue
            tid = 'corpus:ГПР!' + matches[0]['source_cells']['progress']
            if tid not in ids:
                skipped.append(cell + ' — вне состава плана')
                continue
            headers.add(row['fact_day'] or '')
            last = (points.get(tid) or [None])[-1]
            if last and last[1] != value and (row['fact_day'] or '') <= last[0].isoformat():
                stale += 1
            if fact_day and last and fact_day <= last[0].isoformat():
                skipped.append(cell + ' — уже есть показание на эту или более позднюю дату')
                continue
            changed += int(not last or last[1] != value)
            items.append(dict(id=tid, identity=key, cell=cell, value=value,
                              previous=last[1] if last else None,
                              previous_date=last[0].isoformat() if last else None))
    review = dict(project=project, plan=state['source_sha256'], revision=state['revision'], file=source['sha256'],
                  snapshot=snapshot, visible_from=max(snapshot, today.isoformat()), fact_day=fact_day, headers=sorted(headers), items=items,
                  skipped=skipped, changed=changed, stale=stale)
    dates = ', '.join(monitor._dotted(h) if h else 'не распознана' for h in sorted(headers))
    message = f'Факт ещё не применён. В шапке — {dates or "нет даты"}. '
    if stale:
        message += f'Изменены проценты со старой датой ({stale}). Проверьте дату замера. '
    if fact_day and headers != {fact_day}:
        message += 'Дата замера отличается от шапки. '
    if len(headers) > 1:
        message += 'В файле разные даты замеров. Уточните их в исходнике.'
    elif items:
        message += f'К применению {len(items)}, из них новых или изменённых {changed}. '
        message += ('Подтвердите дату факта ' + monitor._dotted(fact_day) + '.'
                    if fact_day else 'Укажите дату факта и проверьте результат.')
    else:
        message += 'Нет показаний для применения.'
    if skipped:
        message += f' Пропущено {len(skipped)}. ' + ' · '.join(skipped[:4])
    return dict(review=review, message=message, can_review=bool(items and len(headers) == 1),
                token=_digest(review) if fact_day and items and len(headers) == 1 else '')


def review_upload(project, result):
    """Enrich only the HTTP response, after the source writer has committed."""
    day = result['taken_at']
    active = monitor._working_baseline_state(project)
    if not active.get('path') or not active.get('taken_at') or day < active['taken_at']:
        return result
    source = result['corpus_gpr']
    # Remaining-work plans display the approved source instead of the upload.
    if 'archived_source_sha256' in result:
        source = corpus.latest(project, day)
        if (not source or source.get('taken_at') != day
                or source.get('sha256') != result['archived_source_sha256']):
            return result
    return {**result, **review_source(project, source, active, '')}


def confirm(project, snapshot, file_sha, plan_sha, revision, fact_day, token='', author=''):
    """Recompute the proposed rows under the same lock as plan/manual changes."""
    if (not project.strip() or not fact_day or not monitor._day(snapshot)
            or monitor._iso(monitor._day(snapshot)) != snapshot):
        raise ValueError('Укажите проект, дату среза и дату факта.')
    root = monitor._project_dir(project)
    with versions.lock(root / 'baseline'):
        state = monitor._working_baseline_state(project)
        if (state['source_sha256'], state['revision']) != (plan_sha, revision):
            raise versions.ScheduleVersionConflict('План изменился. Повторите проверку.')
        path = monitor._inside(root / 'gpr_corpus', snapshot + '.json')
        if not path.is_file():
            raise ValueError('Не найден сохранённый корпусный ГПР на эту дату.')
        source = json.loads(path.read_text(encoding='utf-8'))
        if source['sha256'] != file_sha or source['taken_at'] != snapshot:
            raise ValueError('Проверьте проект и исходный файл.')
        result = review_source(project, source, state, fact_day)
        if not token or result.get('duplicate'):
            return result
        if result.get('token') != token:
            raise versions.ScheduleVersionConflict('Показания изменились. Повторите проверку.')
        event = result['review']
        folder = root / 'corpus_observations'
        folder.mkdir(mode=0o700, exist_ok=True)
        target = monitor._inside(folder, snapshot + '.json')
        if target.exists():
            raise versions.ScheduleVersionConflict('На этот срез уже есть подтверждённый факт.')
        event.update(author=author, recorded_at=versions._now().isoformat())
        versions._atomic(target, json.dumps(event, ensure_ascii=False).encode())
        return {'applied': True, 'message': f"Применено показаний: {len(event['items'])}. "
                f"Пропущено: {len(event['skipped'])}. План и веса сохранены."}
