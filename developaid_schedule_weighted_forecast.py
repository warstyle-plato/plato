"""Weighted calendar scenario for the construction portion of an approved GPR.

The original plan and the measured dates of individual works are unchanged.
A group is advanced along its planned weighted curve, not at a constant
percentage of the building per day. No missing weight is replaced by a count.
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


def _cohort_rate(rows, cut, history):
    # Exactly common dated GPR snapshots; no assumed progress on a missing date.
    observations = []
    for r in rows:
        if r.get('origin') not in ('weekly_gpr', 'approved_gpr', 'manual'):
            return None, None
        obs = {d: v for d, v, _ in history.get(r['id'], [])
               if isinstance(d, date) and d <= cut and _number(v) and 0 <= v <= 1}
        observations.append(obs)
    common = set.intersection(*(set(obs) for obs in observations)) if observations else set()
    common = sorted(d for d in common if 0 <= (cut-d).days <= 90)
    if len(common) < 2 or (cut-common[-1]).days > 45 or (common[-1]-common[0]).days < 14:
        return None, None
    a, b = common[0], common[-1]
    if any(r['source_date'] != b or abs(obs[b]-r['progress']) > 1e-9
           for r, obs in zip(rows, observations)):
        return None, None
    dp = _curve(rows, b)-_curve(rows, a)
    # A tiny/no planned increment is not evidence for a productivity ratio.
    if dp < .01:
        return None, None
    df = fsum(r['weight']*(obs[b]-obs[a]) for r, obs in zip(rows, observations))/fsum(r['weight'] for r in rows)
    if df < -1e-9:
        return None, None
    return max(0.0, df/dp), [a.isoformat(), b.isoformat()]


def _at(group, day, rate=1.0):
    if group['actual'] >= 1-1e-12:
        return 1.0
    if rate is None or day <= group['anchor']:
        return group['actual']
    advance = (day-group['anchor']).days * rate
    # Keep the as-of fact at the anchor even with a discrete earned date.
    on_plan = group['earned'] + min(36500, advance)
    return max(group['actual'], _curve(group['rows'], on_plan))


def _finish(group, rate=1.0):
    if group['actual'] >= 1-1e-12:
        return None
    if not rate or rate < 0:
        return None
    remaining = max(0.0, group['end'].toordinal()-group['earned'])
    days = max(1, ceil(remaining/rate-1e-10))
    if days > 36500:
        return None
    return group['anchor'] + timedelta(days=days)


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
        earned = _earned(rows, actual)
        start, end = min(r['start'] for r in rows), max(r['end'] for r in rows)
        model = dict(rows=rows, weight=w, actual=actual, earned=earned, anchor=max(cut,start),end=end)
        rate, window = _cohort_rate(rows, cut, history)
        model['rate'] = rate
        models.append(model)
        base, measured = _finish(model), _finish(model, rate)
        output.append(dict(object=obj, group=section, weight=w, fact=actual, plan=_curve(rows, cut),
                           earned_date=date.fromordinal(int(earned)).isoformat(), finish=base.isoformat() if base else None,
                           calibrated_finish=measured.isoformat() if measured else None,
                           calibrated_rate=rate, window=window, plan_finish=end.isoformat(),
                           at_target=_at(model,target) if target else None, work_count=len(rows)))
    known = fsum(g['weight'] for g in models)
    if not known:
        return dict(state='unavailable', cut=cut.isoformat(), gaps=gaps, groups=[])
    dates = [d for g in output if (d:=g['finish'])]
    calibrated = [d for g in output if (d:=g['calibrated_finish'])]
    complete_calibration = all(g['actual']>=1-1e-12 or (_finish(g,g['rate']) is not None) for g in models)
    return dict(state='partial' if gaps else 'conditional', cut=cut.isoformat(),
                known_weight=known, total_mapped_weight=total_weight,
                weight_coverage=known/total_weight if total_weight else None,
                fact=fsum(g['weight']*g['actual'] for g in models)/known,
                plan=fsum(g['weight']*_curve(g['rows'],cut) for g in models)/known,
                finish=max(dates,default=None), calibrated_finish=max(calibrated,default=None) if complete_calibration else None,
                target=target.isoformat() if target else None,
                at_target=fsum(g['weight']*_at(g,target) for g in models)/known if target else None,
                groups=output, gaps=gaps, note='Условная дата завершения учтённого веса при плановом темпе групп; не РНВ и не критический путь.')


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
        if r and r.get('construction_work') is not True:
            continue
        if not r:
            records.append(dict(id='unlinked:'+str(ref), weight=weight))
            continue
        f = r.get('display_progress') or {}
        records.append(dict(id=rid, weight=weight, object=r.get('object'), group=section(r),
                            start=r.get('plan_start'),end=r.get('plan_finish'),progress=f.get('value'),
                            source_date=f.get('date'),origin=r.get('gpr_progress_origin'),
                            reconcile=f.get('requires_reconciliation') or r.get('requires_reconciliation')))
    if not records:
        return None
    if len({r['id'] for r in records}) != len(records):
        return None  # The profile identity is not one-to-one.
    result = calculate(records, state['cut'], history=history,target=target)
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
