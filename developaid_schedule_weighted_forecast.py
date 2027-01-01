"""Weighted calendar scenario for the construction portion of an approved GPR.

The original plan and the measured dates of individual works are unchanged.
Each unfinished work advances its own remaining fraction at planned duration;
parallel fronts aggregate by their actual weights, not a portfolio speed.
No missing weight is replaced by a count.
"""
from __future__ import annotations

from datetime import date, timedelta
from math import ceil, fsum, isfinite
from collections import defaultdict


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) else value if isinstance(value, date) else None
    except ValueError:
        return None


def _number(value):
    return type(value) in (float, int) and isfinite(value)


def _plan(row, day):
    start, end = row['start'].toordinal(), row['end'].toordinal()
    day = day.toordinal() if isinstance(day, date) else day
    if day < start:
        return 0.0
    if day >= end:
        return 1.0
    return (day-start) / (end-start)


def _curve(rows, day):
    return fsum(r['weight'] * _plan(r, day) for r in rows) / fsum(r['weight'] for r in rows)


def _earned(rows, progress):
    """First date on this group's weighted baseline with the earned fraction."""
    lo = min(r['start'] for r in rows)
    hi = max(r['end'] for r in rows)
    while lo < hi:
        mid = lo + timedelta(days=(hi-lo).days//2)
        if _curve(rows, mid) + 1e-12 >= progress:
            hi = mid
        else:
            lo = mid + timedelta(days=1)
    if progress <= 0 or lo <= min(r['start'] for r in rows):
        return float(lo.toordinal())
    prior = lo-timedelta(days=1)
    before, after = _curve(rows, prior), _curve(rows, lo)
    if after <= before:
        return float(lo.toordinal())
    return prior.toordinal() + max(0.0, min(1.0, (progress-before)/(after-before)))


def _row_rate(row, cut, history):
    """Measured pace only from the same unfinished work's dated observations."""
    origins = ('weekly_gpr', 'approved_gpr', 'manual')
    if row.get('origin') not in origins:
        return None, None, 'unqualified_origin'
    obs = {d: v for d, v, origin in history.get(row['id'], [])
           if isinstance(d, date) and d <= cut and origin in origins and _number(v) and 0 <= v <= 1}
    common = sorted(d for d in obs if 0 <= (cut-d).days <= 90)
    if len(common) < 2 or (cut-common[-1]).days > 45 or (common[-1]-common[0]).days < 14:
        return None, None, 'insufficient_recent_history'
    a, b = common[0], common[-1]
    window = [a.isoformat(), b.isoformat()]
    if row['source_date'] != b or abs(obs[b]-row['progress']) > 1e-9:
        return None, window, 'history_fact_mismatch'
    dp = _plan(row, b)-_plan(row, a)
    if dp < .01:
        return None, window, 'insufficient_own_plan_increment'
    df = obs[b]-obs[a]
    if df < 0:
        return None, window, 'regressing_fact'
    rate = df/dp
    if not isfinite(rate):
        return None, window, 'nonfinite_rate'
    return rate, window, 'stalled' if rate == 0 else None


def _row_at(row, cut, day, rate):
    """Advance only this work's remaining fraction from its own start."""
    fact = row['progress']
    anchor = max(cut, row['start'])
    if fact >= 1-1e-12:
        return 1.0
    if rate is None or day <= anchor:
        return fact
    days = (row['end']-row['start']).days
    if days == 0:
        return 1.0 if rate > 0 else fact
    elapsed = min(36500, (day-anchor).days * rate)
    return min(1.0, fact + elapsed/days)


def _at(group, day, rate=1.0):
    return fsum(r['weight'] * _row_at(r, group['cut'], day, rate)
                for r in group['rows']) / group['weight']


def _row_finish(row, cut, rate):
    if row['progress'] >= 1-1e-12 or not _number(rate) or rate <= 0:
        return None
    remaining = (row['end']-row['start']).days * (1-row['progress'])
    # Even a finite positive subnormal rate can overflow this ratio.
    ratio = remaining/rate
    if not isfinite(ratio) or ratio > 36500:
        return None
    days = max(1, ceil(ratio-1e-10))
    anchor = max(cut, row['start'])
    if days > (date.max-anchor).days:
        return None
    return anchor + timedelta(days=days)


def _finish(group):
    incomplete = [r for r in group['rows'] if r['progress'] < 1-1e-12]
    finishes = [_row_finish(row, group['cut'], 1.0) for row in incomplete]
    return max(finishes) if finishes and all(f is not None for f in finishes) else None


def _calibration(rows, cut, history):
    pending = [row for row in rows if row['progress'] < 1-1e-12]
    details = []
    for row in pending:
        rate, window, reason = _row_rate(row, cut, history)
        finish = _row_finish(row, cut, rate)
        if reason is None and finish is None:
            reason = 'outside_forecast_horizon'
        details.append(dict(id=row['id'], weight=row['weight'], rate=rate, window=window,
                            finish=finish.isoformat() if finish else None, reason=reason))
    required = fsum(r['weight'] for r in pending)
    known = fsum(r['weight'] for r in details if r['rate'] is not None)
    forecastable = fsum(r['weight'] for r in details if r['finish'] is not None)
    complete = bool(details) and all(r['finish'] is not None for r in details)
    state = ('completed' if not details else 'complete' if complete else
             'partial' if forecastable > 0 else 'unavailable')
    # Old scalar only if it represents all remaining rows; never apply its average.
    rates = {r['rate'] for r in details}
    windows = {tuple(r['window']) if r['window'] else None for r in details}
    rate = next(iter(rates)) if len(rates) == 1 else None
    window = next(iter(windows)) if len(windows) == 1 else None
    return dict(calibrated_finish=max(r['finish'] for r in details) if complete else None,
                calibrated_rate=rate, window=list(window) if window else None,
                calibration_state=state, calibration_required_weight=required,
                calibration_known_weight=known, calibration_forecastable_weight=forecastable,
                calibration_rows=details)


def calculate(records, cut, *, history=None, target=None):
    """`records` must have positive comparable weights, calendar and dated fact.

    Return a scenario for the known weighted scope, with unusable records
    reported rather than silently treated as zero. A 100% weight date is not
    completion of all contracts, a critical path or an RNV prediction.
    """
    cut, target = _day(cut), _day(target)
    if cut is None:
        raise ValueError('invalid cut')
    if target is not None and target < cut:
        target = None  # Do not backfill a past target with current facts.
    history = history or {}
    eligible, gaps, total_weight = [], [], 0.0
    seen = set()
    for r in records:
        key, weight = r.get('id'), r.get('weight')
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError('ambiguous weighted work identity')
        seen.add(key)
        if not _number(weight) or weight <= 0:
            gaps.append(dict(id=key, reason='no_positive_weight'))
            continue
        total_weight += weight
        if r.get('gap_reason') == 'unclassified_construction':
            gaps.append(dict(id=key, reason='unclassified_construction')); continue
        start, end, fact_date = _day(r.get('start')), _day(r.get('end')), _day(r.get('source_date'))
        fact = r.get('progress')
        if not start or not end or start > end:
            gaps.append(dict(id=key, reason='invalid_calendar')); continue
        if (not fact_date or fact_date > cut or not _number(fact) or not 0 <= fact <= 1
                or r.get('reconcile') or (fact < 1 and (cut-fact_date).days > 45)):
            gaps.append(dict(id=key, reason='unqualified_fact')); continue
        eligible.append(dict(r, start=start,end=end,source_date=fact_date))
    groups = defaultdict(list)
    for r in eligible:
        groups[(r.get('object') or 'Общие работы', r.get('group') or 'Без группы')].append(r)
    models, output = [], []
    for (obj, section), rows in sorted(groups.items()):
        w = fsum(r['weight'] for r in rows)
        actual = fsum(r['weight']*r['progress'] for r in rows)/w
        # Group earned date is a diagnostic against the original baseline only.
        # Never allocate this group progress to individual unfinished works.
        earned = _earned(rows, actual)
        end = max(r['end'] for r in rows)
        model = dict(rows=rows, weight=w, actual=actual, cut=cut)
        models.append(model)
        base = _finish(model)
        calibration = _calibration(rows, cut, history)
        output.append(dict(object=obj, group=section, weight=w, fact=actual, plan=_curve(rows, cut),
                           earned_date=date.fromordinal(int(earned)).isoformat(), finish=base.isoformat() if base else None,
                           plan_finish=end.isoformat(),
                           at_target=_at(model,target) if target else None, work_count=len(rows),
                           **calibration))
        # A zero reading after the scheduled start does not establish a new
        # mobilisation date. Keep the full-duration stress case for audit.
        if base:
            output[-1]['unconfirmed_starts'] = [
                dict(id=r['id'], start=r['start'].isoformat(), fact_date=r['source_date'].isoformat(),
                     days=(r['end']-r['start']).days, weight=r['weight'])
                for r in rows if r['progress'] == 0 and r['start'] < cut
                and _row_finish(r, cut, 1.0) == base]
    known = fsum(g['weight'] for g in models)
    if not known:
        return dict(state='unavailable', cut=cut.isoformat(), gaps=gaps, groups=[])
    dates = [d for g in output if (d:=g['finish'])]
    calibrated = [d for g in output if (d:=g['calibrated_finish'])]
    complete_projection = all(all(r['progress']>=1-1e-12 for r in g['rows']) or (_finish(g) is not None) for g in models)
    complete_calibration = not gaps and all(g['calibration_state'] in ('completed', 'complete') for g in output)
    calibration_required = fsum(g['calibration_required_weight'] for g in output)
    calibration_known = fsum(g['calibration_known_weight'] for g in output)
    calibration_forecastable = fsum(g['calibration_forecastable_weight'] for g in output)
    calibration_state = ('completed' if not calibration_required and not gaps else
                         'complete' if complete_calibration else
                         'partial' if calibration_forecastable else 'unavailable')
    stress = max(dates, default=None) if complete_projection else None
    blocked = [g for g in output if stress and g['finish'] == stress and g.get('unconfirmed_starts')]
    warning = ''
    if blocked:
        names = ', '.join(f"{g['object']} / {g['group']}" for g in blocked[:3])
        days = sorted({r['days'] for g in blocked for r in g['unconfirmed_starts']})
        warning = (f"Плановый старт прошёл, выполнение 0%. {names}. "
                   f"От даты среза повторно отсчитан весь плановый срок ({', '.join(map(str,days))} дн.). "
                   "Нужны актуальная дата начала и оставшаяся длительность.")
    return dict(start_warning=warning, state='partial' if gaps else 'conditional', cut=cut.isoformat(),
                known_weight=known, total_mapped_weight=total_weight,
                weight_coverage=known/total_weight if total_weight else None,
                fact=fsum(g['weight']*g['actual'] for g in models)/known,
                plan=fsum(g['weight']*_curve(g['rows'],cut) for g in models)/known,
                finish=stress, calibrated_finish=max(calibrated,default=None) if complete_calibration else None,
                calibration_state=calibration_state, calibration_required_weight=calibration_required,
                calibration_known_weight=calibration_known, calibration_forecastable_weight=calibration_forecastable,
                calibration_unmapped_weight=max(0.0, total_weight-known),
                target=target.isoformat() if target else None,
                at_target=fsum(g['weight']*_at(g,target) for g in models)/known if target else None,
                groups=output, gaps=gaps, note='Условная дата завершения учтённого веса при плановом темпе отдельных работ с учётом параллельности; не РНВ и не критический путь.')


def from_readiness(state, rows, history, target=None):
    """Use only profile-qualified identities and its actual weight allocation."""
    if state.get('profile_state') != 'active':
        return None
    weights = state.get('weighted_calendar_weights') or {}
    identity = state.get('forecast_identity') or {}
    if identity.get('source_sha256') != state.get('source_sha256') or not weights:
        return None
    mapping = identity.get('remaining_ids') or {}
    current = {r['id']: r for r in rows if r.get('id')}
    from developaid_schedule_groups import section
    records = []
    for ref, weight in weights.items():
        rid = mapping.get(ref)
        r = current.get(rid, {})
        # Full-source completion is admissible only when its explicit scope,
        # classification and dated fact survive readiness's own checks.
        if (state.get('forecast_scope') or {}).get(str(ref), {}).get('status') == 'excluded':
            continue
        if rid is None and state.get('full_scope_confirmed'):
            outside = (state.get('weighted_calendar_outside') or {}).get(ref, {})
            if outside.get('construction_work') is False:
                continue
            if outside.get('construction_work') is True:
                rid = 'confirmed-outside:'+str(ref)
                r = outside
        if r and r.get('construction_work') is False:
            continue
        if r and r.get('construction_work') is not True:
            records.append(dict(id=rid, weight=weight, gap_reason='unclassified_construction'))
            continue
        if not r:
            records.append(dict(id='unlinked:'+str(ref), weight=weight))
            continue
        f = r.get('display_progress') or {}
        records.append(dict(id=rid, weight=weight, name=r.get('name'), object=r.get('object'), group=section(r),
                            start=r.get('plan_start'),end=r.get('plan_finish'),progress=f.get('value'),
                            source_date=f.get('date'),origin=r.get('gpr_progress_origin'),
                            reconcile=f.get('requires_reconciliation') or r.get('requires_reconciliation')))
    if not records:
        return None
    if len({r['id'] for r in records}) != len(records):
        return None  # The profile identity is not one-to-one.
    result = calculate(records, state['cut'], history=history,target=target)
    if result.get('known_weight'):
        result['front_balance'] = front_balance(records, result)
    if not state.get('full_scope_confirmed') and result.get('state') != 'unavailable':
        result['state'] = 'partial'
    result.update(source_sha256=state['source_sha256'], profile_revision=state.get('profile_revision'),
                  readiness_weight_coverage=(state.get('project') or {}).get('coverage'))
    if result.get('note'):
        if result.get('weight_coverage') is not None:
            result['note'] += (' Покрытие календарного сценария: '+f"{result['weight_coverage']*100:.1f}%".replace('.', ',')+
                               ' заданного веса учитываемого состава (без незаданных весов). Проценты сценария рассчитаны от известного веса.')
        if result['readiness_weight_coverage'] is not None:
            result['note'] += (' Покрытие исходной оценки готовности: '+f"{result['readiness_weight_coverage']:.1f}%".replace('.', ',')+'.')
        if result.get('gaps'):
            result['note'] += f" Не учтены в календарном сценарии {len(result['gaps'])} работ без веса, корректных дат или показания."
        result['note'] += ' Для РНВ нужен отдельно подтверждённый состав работ до ввода; работы после ввода автоматически не исключаются.'
    return result


def front_balance(records, result):
    """Use rates qualified by this calculation only. No assumed RNV dependency."""
    cut, target = _day(result['cut']), _day(result.get('target'))
    known = result['known_weight']
    rates = {a['id']: a for group in result['groups'] for a in group['calibration_rows']}
    groups = defaultdict(list)
    for record in records:
        key = record['id']
        if key not in rates:
            continue
        row = dict(record, start=_day(record['start']), end=_day(record['end']))
        item = rates[key]
        rate = item['rate'] if item['finish'] and not item['reason'] else None
        plan = _row_finish(row, cut, 1)
        measured = _row_finish(row, cut, rate)
        def loss(speed):
            if not target or not speed:
                return None
            return 100 * row['weight'] * (1 - _row_at(row, cut, target, speed)) / known
        groups[row.get('group') or 'Без группы'].append(dict(
            id=key, name=row.get('name') or key, object=row.get('object'),
            fact_date=str(row['source_date']), remaining=row['weight']*(1-row['progress']),
            plan=str(plan) if plan else None, observed=str(measured) if measured else None,
            plan_pp=loss(1), observed_pp=loss(rate), reason=item['reason'],
            needs_start=row['progress']==0 and row['start']<cut))
    if not groups:
        return None
    def fmt(x):
        return f'{x:.3f}'.replace('.', ',')
    def day(x):
        return '.'.join(reversed(x.split('-')))
    def span(rows, mode):
        dates = sorted(x[mode] for x in rows if x[mode])
        if result.get('gaps') or len(dates) != len(rows):
            return 'недостаточно данных'
        if mode == 'plan' and any(x['needs_start'] for x in rows):
            return 'уточнить старт'
        if not dates:
            return 'нет данных'
        return day(dates[0]) + ('–'+day(dates[-1]) if dates[0]!=dates[-1] else '')
    rows = [x for members in groups.values() for x in members]
    missing = [x for x in rows if not x['observed']]
    late = [x for x in rows if x['observed_pp'] and x['observed_pp']>1e-9]
    stamps = sorted(set(x['fact_date'] for x in rows))
    stamp = day(stamps[0]) if len(stamps)==1 else day(stamps[0])+'–'+day(stamps[-1])
    short = (f"Срез {day(str(cut))} · факт {stamp}. Положительный темп у "
             f"{len(rows)-len(missing)} из {len(rows)} незавершённых работ с весом. "
             f"Без оценки по темпу — {len(missing)}. ")
    if target:
        short += f"Позже {day(str(target))} по этому темпу — {len(late)} из оценённых. " if len(rows)>len(missing) else ''
    if result.get('gaps'):
        short += f"Пропуски исходных данных — {len(result['gaps'])}. "
    details = ['Даты первой и последней работы показаны только при полном покрытии незавершённых строк группы с весом. Плановый сценарий отсчитывает остаток от среза или будущего старта. При нулевом факте прошедший старт требует проверки. Принадлежность работ к этапу после РНВ не установлена.']
    ordered = sorted(groups.items(), key=lambda pair: -sum(x['remaining'] for x in pair[1]))
    for name, members in ordered:
        measured = [x for x in members if x['observed']]
        line = (f"{name} · остаток {fmt(sum(x['remaining'] for x in members))} ед. веса. "
                f"Плановый сценарий {span(members,'plan')}. По темпу ({len(measured)}/{len(members)}) {span(members,'observed')}.")
        if target:
            for label, field, entries in [('план','plan_pp',members),('темп','observed_pp',measured)]:
                risks = [x for x in entries if x[field]>1e-9]
                if risks:
                    line += f" Остаток за целью по оценённым строкам ({label}) {fmt(sum(x[field] for x in risks))} п.п. — "
                    line += ', '.join(dict.fromkeys(x['name'] for x in risks)) + ' (' + ', '.join(x['id'].split('!')[-1] for x in risks) + ').'
        details.append(line)
    compact = f"Положительный темп у {len(rows)-len(missing)} из {len(rows)}."
    return dict(compact=compact, short=short, details=details, groups=dict(ordered), post_rnv=None)
