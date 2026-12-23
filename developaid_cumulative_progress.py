"""Source-qualified quantity observations across immutable KS snapshots.

Archive admission controls visibility. A separately verified statement fact date
measures the observation; neither date invents KS execution or act dates.
Only an exact, unique contract/work/scope/unit/plan identity crosses snapshots.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re

import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers

WINDOW_DAYS = 90
STALE_DAYS = 45
MAX_SNAPSHOTS = 180


def _day(value):
    return contracts._date(value)


def snapshot_date(snapshot):
    value = (snapshot or {}).get('taken_at') or str((snapshot or {}).get('snapshot_id') or '')[:10]
    day = _day(value)
    sid = str((snapshot or {}).get('snapshot_id') or '')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}-[0-9a-f]{64}', sid):
        if day != sid[:10] or (snapshot or {}).get('sha256', sid[11:]) != sid[11:]:
            return None
    return day


def ledger_fact_date(snapshot, ledger):
    # Use explicit immutable factual dating only after admission is verified.
    admission = snapshot_date(snapshot)
    explicit = 'fact_date' in (snapshot or {}) or 'fact_dates' in (snapshot or {})
    if not explicit:
        return admission
    value = ledgers.statement_fact_date(snapshot, ledger)
    if not admission or _day(value) != value or not value or value > admission:
        raise ledgers.LedgerProblem('Не подтверждены дата факта и дата допуска ведомости.')
    return value


def common_fact_date(views):
    days = [view.get('observation_date') for view in views if view is not None]
    return days[0] if days and len(days) == len(views) and days[0] and len(set(days)) == 1 else None


def contract_identity(ledger):
    return contracts._source_identity(ledger) or ('', '', '', None)


def annual_work_identity(ledger, item):
    """Physical work identity before annual quantities, plans or price weights.

    A different filename, annual year, plan or unit does not prove that this is
    a second independent work. An unknown source date cannot be replaced by a
    filename-based date identity for this comparison.
    """
    identity = contract_identity(ledger)
    name, position = contracts._norm(item.get('name')), contracts._norm(item.get('position'))
    scope = contracts._norm(item.get('scope'))
    declared = [(field, contracts._norm(item.get(field) or ledger.get(field)))
                for field in ('object_scope', 'system_scope', 'site_scope')]
    sections = [(contracts._norm(row.get('position')), contracts._norm(row.get('name')))
                if isinstance(row, dict) else ('', contracts._norm(row)) for row in item.get('section_path') or []]
    if (not all(identity) or str(identity[-1]).startswith('unverified-source:') or not name or not position
            or not (scope or any(value for _, value in declared) or sections)):
        return None
    return hashlib.sha256(json.dumps((identity, position, name, scope, declared, sections),
        ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def annual_component_reason(rows):
    """Qualify one annual work before adding its execution quantities.

    Preceding headings are not ancestry and cannot prove independence. If
    they conflict without an equal proved section path, continuity is unknown.
    A manual full-package checkbox cannot turn different source works into one
    annual component with one denominator.
    """
    if len(rows) < 2:
        return ''
    keys = {row.get('annual_work_key') if row else None for row in rows}
    if None in keys or len(keys) != 1:
        return 'Строки не подтверждают один и тот же полный объём разных лет: различается или неизвестна идентичность работы КС.'
    if not all(row.get('section_path') for row in rows):
        contexts = {tuple((contracts._norm(entry.get('position')), contracts._norm(entry.get('name')))
                          if isinstance(entry, dict) else ('', contracts._norm(entry))
                          for entry in row.get('context_headings') or []) for row in rows}
        if len(contexts) > 1:
            return 'Различаются окружающие заголовки исходных строк; без доказанного общего раздела связь лет не подтверждена.'
    return ''


def position_identity(ledger, item):
    """A bounded fingerprint, not a fuzzy work-name or row-number match."""
    customer, contractor, number, contract_date = contract_identity(ledger)
    plan = contracts._number(item.get('plan_quantity'))
    year = ledger.get('period_year')
    unit = ''.join(str(item.get('unit') or '').casefold().replace('²', '2').replace('³', '3').split())
    name, scope = contracts._norm(item.get('name')), contracts._norm(item.get('scope'))
    position = contracts._norm(item.get('position'))
    if (not all((customer, contractor, number, contract_date, name, scope, unit, position))
            or type(year) is not int or year <= 0 or plan is None or plan <= 0):
        return None
    declared_scope = {field: item.get(field) or ledger.get(field) for field in
                      ('object_scope', 'system_scope', 'site_scope')}
    sections = [(row.get('position'), row.get('name')) if isinstance(row, dict) else row
                for row in item.get('section_path') or []]
    payload = (customer, contractor, number, contract_date, year, position, name, scope, unit, plan,
               declared_scope, sections)
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def position_view(ledger, item, cut, observation_date, *, admission_date=None, snapshot_id=None, _duplicates=None):
    """Canonical quantity plus explicit source metadata, with no new formula."""
    view = contracts._physical(item, dict(ledger, source_date=observation_date,
        archive_snapshot_id=snapshot_id or ledger.get('archive_snapshot_id')), cut, _duplicates=_duplicates)
    result = dict(view, observation_date=observation_date, source_admission_date=admission_date,
                contract=ledger.get('contract') or '',
                contract_date=ledger.get('contract_date') or '', contractor=ledger.get('contractor') or '',
                customer=ledger.get('customer') or '', position_key=None if view.get('is_duplicate') else position_identity(ledger, item),
                annual_work_key=annual_work_identity(ledger, item),
                duplicate_marker_present=item.get('is_duplicate') is True,
                source_date_key=contracts._source_date_key(ledger),
                contract_date_evidence=ledger.get('contract_date_evidence') or ledger.get('date_evidence') or [],
                file_sha256=ledger.get('file_sha256'), ledger_source=ledger.get('source') or {},
                planned_work_amount=item.get('planned_work_amount'),
                planned_material_amount=item.get('planned_material_amount'),
                planned_cost_split=item.get('planned_cost_split') is True,
                planned_work_amount_basis=item.get('planned_work_amount_basis'),
                valuation_key=((item.get('source') or {}).get('filename'),
                               (item.get('source') or {}).get('sheet'), ledger.get('period_year')),
                is_group=item.get('is_group') is True, section_path=item.get('section_path') or [],
                context_headings=item.get('context_headings') or [], parent_row=item.get('parent_row'),
                object_scope=item.get('object_scope') or ledger.get('object_scope'),
                system_scope=item.get('system_scope') or ledger.get('system_scope'),
                site_scope=item.get('site_scope') or ledger.get('site_scope'),
                scope_evidence=ledger.get('scope_evidence') or {}, planned_cost_method=item.get('planned_cost_method'))
    ledgers.stamp_duplicate_view(result)
    return result


def quantity_views(snapshot, cut):
    """Use the same position calculation as the contract table."""
    admission = snapshot_date(snapshot)
    out = {}
    explicit = 'fact_date' in (snapshot or {}) or 'fact_dates' in (snapshot or {})
    if explicit and admission and admission > cut:
        return out
    for li, ledger in enumerate((snapshot or {}).get('ledgers') or []):
        day = ledger_fact_date(snapshot, ledger)
        # Explicit source dating is evidence up to the fact date, not the
        # later admission date or an arbitrary later report cut.
        quantity_cut = min(cut, day) if explicit and day else cut
        duplicates = ledgers.verified_duplicate_sources(ledger.get('items') or [])
        for ii, item in enumerate(ledger.get('items') or []):
            out[f'{li}:{ii}'] = position_view(ledger, item, quantity_cut, day,
                admission_date=admission, snapshot_id=(snapshot or {}).get('snapshot_id'), _duplicates=duplicates)
    return out


def aggregate_quantities(members):
    """One owner of heterogeneous natural progress, weighted only by explicit SMR.

    A monetary completion percentage is a different metric. Materials never
    weight these already calculated quantity fractions; a zero-price real leaf
    remains part of coverage and of the all-complete decision.
    """
    leaves = ledgers.aggregation_members(members)
    result = {'ratio': None, 'basis': 'smr_cost_weighted_quantities',
              'label': 'По объёмам работ с весом стоимости СМР', 'complete_coverage': False,
              'member_keys': [member.get('member_key') for member in leaves],
              'members': len(leaves), 'excluded_groups': sum(member.get('is_group') is True for member in members),
              'excluded_duplicates': len(members)-len(ledgers.aggregation_members(members, include_groups=True)),
              'all_complete': False, 'requires_reconciliation': False, 'reason': ''}
    if not leaves:
        return dict(result, reason='Нет отдельных позиций работ для расчёта процента.')
    if any(member.get('is_duplicate') is True for member in leaves):
        return dict(result, requires_reconciliation=True,
                    reason='Отметка о копии строки не подтверждена полным составом источника; привязка требует проверки.')
    ratios = [contracts._number(member.get('progress')) for member in leaves]
    if any(ratio is None or ratio < 0 for ratio in ratios):
        return dict(result, reason='В одной из позиций не подтверждён выполненный объём.')
    units = [str(member.get('unit') or '').strip() for member in leaves]
    if any(not unit for unit in units):
        return dict(result, reason='В одной из позиций не указана единица измерения.')
    result['all_complete'] = all(abs(ratio-1.0) <= 1e-7 for ratio in ratios)
    result['requires_reconciliation'] = any(ratio > 1.0+1e-7 for ratio in ratios)
    if len(leaves) == 1:
        return dict(result, ratio=ratios[0], basis='natural_quantity', label='По объёму работы', complete_coverage=True)
    weights = [contracts._number(member.get('planned_work_amount')) for member in leaves]
    if any(member.get('planned_cost_split') is not True or weight is None or weight < 0
           for member, weight in zip(leaves, weights)):
        return dict(result, reason='Для общего процента не хватает явно выделенной полной стоимости СМР по каждой позиции.')
    bases = {member.get('planned_work_amount_basis') for member in leaves} - {None, '', 'unspecified'}
    if 'conflicting' in bases or len(bases) > 1:
        return dict(result, reason='Позиции имеют разные основания НДС стоимости СМР; общий процент не рассчитан.')
    positive = [member for member, weight in zip(leaves, weights) if weight > 0]
    valuations = {tuple(member.get('valuation_key') or ()) for member in positive}
    if len(valuations) > 1 and any(member.get('planned_work_amount_basis') not in
                                  {'with_vat', 'without_vat'} for member in positive):
        return dict(result, reason='Для стоимостных весов разных ведомостей не подтверждена общая база.')
    total = math.fsum(weights)
    if total <= 0:
        return dict(result, reason='Нет положительной полной стоимости СМР для весов общего процента.')
    if any(weight == 0 and abs(ratio-1.0) > 1e-7 for weight, ratio in zip(weights, ratios)):
        result['requires_reconciliation'] = True
        result['reason'] = 'Есть незавершённые работы с нулевой стоимостью СМР; 100% стоимостного веса не подтверждают завершение всех работ.'
    fingerprint = hashlib.sha256(json.dumps(sorted([(member.get('member_key'), weight,
        member.get('planned_work_amount_basis'), member.get('valuation_key'))
        for member, weight in zip(leaves, weights)], key=lambda value: str(value[0])),
        ensure_ascii=False, sort_keys=True, default=list).encode()).hexdigest()
    return dict(result, ratio=math.fsum(ratio*weight for ratio, weight in zip(ratios, weights))/total,
                complete_coverage=True, planned_work_amount=total, weight_fingerprint=fingerprint)


def source_hierarchy(views):
    """Read exact same-ledger ancestry; no name or row-number guess."""
    rows = {}
    for key, view in views.items():
        source = view.get('source') or {}
        coordinate = (key.split(':', 1)[0], source.get('filename'), source.get('sheet'), source.get('row'))
        rows.setdefault(coordinate, []).append(key)
    result = {}
    for key, view in views.items():
        source = view.get('source') or {}
        coordinate = (key.split(':', 1)[0], source.get('filename'), source.get('sheet'), source.get('row'))
        ancestors, seen, parent = [], {coordinate}, view.get('parent_row')
        while parent is not None:
            parent_coordinate = (*coordinate[:3], parent)
            matches = rows.get(parent_coordinate) or []
            if parent_coordinate in seen or len(matches) != 1:
                break
            ancestors.append(parent_coordinate)
            seen.add(parent_coordinate)
            parent = views[matches[0]].get('parent_row')
        result[key] = {'item_id': key, 'source': dict(source), 'coordinate': coordinate,
                       'parent_row': view.get('parent_row'), 'ancestors': ancestors,
                       'annual_work_key': view.get('annual_work_key'),
                       'is_group': view.get('is_group') is True}
    return result


def aggregate_bound_quantities(members):
    """Do not silently turn a saved aggregate/child selection into one child."""
    result = aggregate_quantities(members)
    groups = [member for member in members if member.get('is_group') is True]
    if len(members) > 1 and groups:
        group_rows = {tuple(row['coordinate']) for group in groups for row in group.get('source_rows') or []
                      if row.get('is_group') is True}
        overlaps = [row.get('item_id') for member in members for row in member.get('source_rows') or []
                    if any(tuple(parent) in group_rows for parent in row.get('ancestors') or [])]
        reason = ('В привязке одновременно выбраны общий итог КС и его отдельные позиции; '
                  'общий процент не рассчитан до подтверждения полного отдельного состава.' if overlaps else
                  'В привязке есть общий итог КС; общий процент не рассчитан до его отдельной декомпозиции.')
        return dict(result, ratio=None, complete_coverage=False, all_complete=False,
                    requires_reconciliation=True, overlapping_item_ids=overlaps, reason=reason)
    if len(members) > 1:
        claims, unknown = {}, False
        for index, member in enumerate(members):
            source_rows = member.get('source_rows') or []
            unknown = unknown or not source_rows
            for row in source_rows:
                key = row.get('annual_work_key')
                if key:
                    claims.setdefault(key, set()).add(index)
                else:
                    unknown = True
        repeated = [key for key, indexes in claims.items() if len(indexes) > 1]
        if repeated or unknown:
            reason = ('Одна работа КС выбрана в нескольких компонентах; полный план может учитываться дважды. '
                      'Для общего процента объедините её годовые строки в один компонент.' if repeated else
                      'Для объединения компонентов не подтверждена полная идентичность отдельных работ КС.')
            return dict(result, ratio=None, complete_coverage=False, all_complete=False,
                        requires_reconciliation=True, repeated_work_keys=repeated, reason=reason)
    return result


def project_configuration(previous, current, configuration, *, diagnostics=None):
    """Carry an explicit mapping only through unique exact source positions.

    This is an in-memory projection. It neither creates an assignment by name
    nor records a new manual confirmation on behalf of the operator.
    """
    old, old_seen, old_duplicates = {}, set(), set()
    old_owner = {}
    current_owners = {contracts._reference_key(ledger) for ledger in (current or {}).get("ledgers") or []}
    for li, ledger in enumerate((previous or {}).get('ledgers') or []):
        retained = {id(item) for item in ledgers.aggregation_members(ledger.get('items') or [], include_groups=True)}
        for ii, item in enumerate(ledger.get('items') or []):
            if id(item) not in retained:
                old[f'{li}:{ii}'] = None
                continue
            key = position_identity(ledger, item)
            old_owner[f'{li}:{ii}'] = contracts._identity(ledger)
            if item.get('is_duplicate') is True:
                old[f'{li}:{ii}'] = None
                old_duplicates.add(key)
                continue
            if key in old_seen:
                old_duplicates.add(key)
            old_seen.add(key)
            old[f'{li}:{ii}'] = key
    new, duplicates = {}, set()
    for li, ledger in enumerate((current or {}).get('ledgers') or []):
        retained = {id(item) for item in ledgers.aggregation_members(ledger.get('items') or [], include_groups=True)}
        for ii, item in enumerate(ledger.get('items') or []):
            if id(item) not in retained:
                continue
            key = position_identity(ledger, item)
            if item.get('is_duplicate') is True:
                duplicates.add(key)
                continue
            if key in new:
                duplicates.add(key)
            new[key] = f'{li}:{ii}'
    components, unresolved = [], set()
    for component in configuration.get('components') or []:
        keys = [old.get(item_id) for item_id in component['item_ids']]
        if (any(key is None or key in duplicates or key in old_duplicates or key not in new for key in keys)
                or len(set(keys)) != len(keys)):
            unresolved.add(component['task_id'])
            if diagnostics is not None:
                # Record old positions only under their original archive. Never
                # interpret a positional index against the newest archive.
                origins = [{"snapshot_id": (previous or {}).get("snapshot_id"),
                            "item_id": item_id, "position_key": key}
                           for item_id, key in zip(component['item_ids'], keys)
                           if key and key not in old_duplicates]
                absent = bool(keys and all(all(owner) for owner in current_owners) and all(key and key not in old_duplicates and key not in new and
                    key not in duplicates and old_owner.get(item_id) and
                    old_owner[item_id][:3] not in current_owners
                    for item_id, key in zip(component['item_ids'], keys)))
                diagnostics.append({"task_id": component['task_id'], "component_id": component['component_id'],
                                    "reason": "prior_contract_missing" if absent else "position_changed_or_ambiguous",
                                    "origins": origins})
            continue
        components.append(dict(component, item_ids=[new[key] for key in keys]))
    # Preserve exact components even if another component of the same task
    # cannot be projected; the full task remains explicitly unconfirmed.
    if unresolved and not components and all(task['mode'] == 'quantities' for task in configuration.get('tasks') or []):
        return None
    return dict(configuration, tasks=[dict(task, scope_confirmed=False) if task['task_id'] in unresolved else dict(task)
                                     for task in configuration.get('tasks') or []], components=components)


def _observation(view):
    if (view.get('future_periods_excluded') is not False or view.get('is_duplicate') is True
            or view.get('duplicate_marker_present') is True):
        return None
    plan = contracts._number(view.get('plan_quantity'))
    done = contracts._number(view.get('completed_quantity'))
    if done is None:
        done = contracts._number(view.get('reported_completed_quantity'))
    if plan is None or plan <= 0 or done is None or done < 0:
        return None
    return {'plan': plan, 'done': done, 'ratio': done / plan, 'unit': view.get('unit') or '',
            'requires_reconciliation': done > plan + max(1e-6, plan * 1e-7),
            **{field: view.get(field) for field in ('period_year', 'planned_work_amount', 'planned_cost_split',
                                                  'planned_work_amount_basis', 'valuation_key')}}


def observation_index(project, cut, snapshot, keys):
    """Read each historic source at most once for a bounded set of positions."""
    current_day = snapshot_date(snapshot)
    if not current_day or current_day > cut:
        return []
    keys = {key for key in keys if key}
    if not keys:
        return []
    # An unrelated incremental archive supplies no observation of this
    # contract. A new archive of the SAME contract with changed/missing
    # work identity is still an explicit comparison gap.
    scopes = {}
    for ledger in (snapshot or {}).get('ledgers') or []:
        identity = contract_identity(ledger)
        for item in ledger.get('items') or []:
            key = position_identity(ledger, item)
            if key in keys:
                scopes[key] = identity
    def relevant(identity):
        def unknown_date(value):
            return not value or str(value).startswith(('raw-date:', 'unverified-source:'))
        return {key for key in keys if key not in scopes or not all(identity[:3])
                or identity == scopes[key]
                or (identity[:3] == scopes[key][:3]
                    and (unknown_date(identity[-1]) or unknown_date(scopes[key][-1])))}
    history_unavailable = False
    try:
        manifests = [m for m in ledgers.list_snapshots(project)
                     if _day(m.get('taken_at')) and m['taken_at'] <= current_day]
    except (OSError, ValueError, KeyError, TypeError):
        manifests, history_unavailable = [], True
    by_day = {}
    for manifest in manifests:
        by_day.setdefault(manifest['taken_at'], []).append(manifest)
    current_id = (snapshot or {}).get('snapshot_id')
    selected = sorted(by_day, reverse=True)[:MAX_SNAPSHOTS]
    sources = []
    for day in reversed(selected):
        if len(by_day[day]) != 1:
            sources.append({'snapshot_id': None, 'taken_at': day, 'source_unavailable': True,
                            'source_ambiguous': True, 'ledgers': []})
            continue
        manifest = by_day[day][0]
        if manifest.get('snapshot_id') == current_id:
            source = snapshot
        else:
            try:
                source = ledgers.effective_snapshot(project, day,
                    snapshot=ledgers.read_snapshot(project, manifest['snapshot_id']))
            except (OSError, ValueError, KeyError, TypeError):
                source = {'snapshot_id': manifest['snapshot_id'], 'taken_at': day,
                          'source_unavailable': True, 'ledgers': []}
        sources.append(source)
    if not any(s.get('snapshot_id') == current_id for s in sources) and len(by_day.get(current_day, [])) <= 1:
        sources.append(snapshot)
    out = []
    for source in sources:
        admission = snapshot_date(source)
        if not admission or admission > current_day:
            continue
        groups = {}
        # Split mixed batches by actual fact date. Different contract facts
        # admitted together are not a common dated observation.
        for ledger in source.get('ledgers') or []:
            try:
                day = ledger_fact_date(source, ledger)
            except (OSError, ValueError, TypeError, KeyError):
                out.append({'date': admission, 'admission_date': admission,
                    'snapshot_id': source.get('snapshot_id'), 'positions': {},
                    'relevant_keys': sorted(relevant(contract_identity(ledger))),
                    'source_unavailable': True})
                continue
            group = groups.setdefault(day, {'positions': {}, 'duplicates': set(), 'relevant_keys': set()})
            group['relevant_keys'].update(relevant(contract_identity(ledger)))
            if not day or type(ledger.get('period_year')) is not int or ledger['period_year'] > int(day[:4]):
                continue
            positions, duplicates = group['positions'], group['duplicates']
            source_duplicates = ledgers.verified_duplicate_sources(ledger.get('items') or [])
            for item in ledgers.aggregation_members(ledger.get('items') or []):
                key = position_identity(ledger, item)
                if key not in keys:
                    continue
                if key in positions:
                    duplicates.add(key)
                    continue
                view = position_view(ledger, item, day, day, admission_date=admission,
                    snapshot_id=source.get('snapshot_id'), _duplicates=source_duplicates)
                positions[key] = _observation(view)
        if not groups:
            groups[admission] = {'positions': {}, 'duplicates': set(), 'relevant_keys': set(keys)}
        for day, group in groups.items():
            if not day:
                continue
            for key in group['duplicates']:
                group['positions'][key] = None
            out.append({'date': day, 'admission_date': admission, 'snapshot_id': source.get('snapshot_id'),
                        'positions': group['positions'], 'relevant_keys': sorted(group['relevant_keys']),
                        'source_unavailable': source.get('source_unavailable') is True,
                        'source_ambiguous': source.get('source_ambiguous') is True})
    if history_unavailable:
        out.append({'date': current_day, 'admission_date': current_day, 'snapshot_id': None,
                    'positions': {}, 'source_unavailable': True})
    return sorted(out, key=lambda row: (row['date'], row.get('admission_date') or row['date'], str(row['snapshot_id'])))


def _relevant_record(record, keys):
    # Old caller-built indexes have no scope proof. Keep their conservative
    # gap behavior instead of assuming every omitted row is unrelated.
    return 'relevant_keys' not in record or bool(set(keys) & set(record['relevant_keys']))


def component_history(keys, index, current, cut):
    """Summarize changes of already calculated, comparable position quantities."""
    result = {'state': 'single_snapshot', 'basis': 'snapshot_observations', 'date_basis': 'snapshot',
              'points': [], 'delta_quantity': None, 'delta_progress': None,
              'rate_per_day': None, 'rate_window_start': None, 'rate_window_end': None,
              'forecast_eligible': False,
              'reason': 'Для динамики нужен предыдущий сопоставимый снимок ведомостей.'}
    if not keys or any(key is None for key in keys) or len(set(keys)) != len(keys):
        return dict(result, state='identity_unknown',
                    reason='Текущий объём известен; для сравнения снимков не подтверждена точная идентичность позиции.')
    points, same_day, conflicts = [], {}, set()
    index = [record for record in index if _relevant_record(record, keys)]
    for record in index:
        values = [record['positions'].get(key) for key in keys]
        if any(value is None for value in values):
            continue
        # Multiple annual rows are one component with one full plan.
        plans = [value['plan'] for value in values]
        if any(abs(value - current['plan_quantity']) > max(1e-6, current['plan_quantity'] * 1e-7) for value in plans):
            continue
        done = math.fsum(value['done'] for value in values)
        point = {'date': record['date'], 'admission_date': record.get('admission_date') or record['date'],
                 'snapshot_id': record['snapshot_id'], 'completed_quantity': done,
                 'plan_quantity': current['plan_quantity'], 'progress': done / current['plan_quantity'],
                 'date_basis': 'snapshot',
                 'requires_reconciliation': done > current['plan_quantity'] + max(1e-6, current['plan_quantity'] * 1e-7)}
        # The exact per-position values matter; equal totals can hide
        # opposite corrections in two annual rows.
        fingerprint = tuple(tuple(value.get(field) for field in ('plan', 'done', 'unit', 'period_year'))
                            for value in values)
        seen = same_day.get(point['date'])
        if seen is not None:
            previous_signature, position = seen
            if previous_signature == fingerprint:
                points[position] = point  # same factual reading, latest admission only
                continue
            conflicts.add(point['date'])
        same_day[point['date']] = (fingerprint, len(points))
        points.append(point)
    result['points'] = points
    if conflicts:
        return dict(result, state='requires_reconciliation', requires_reconciliation=True,
                    conflicting_fact_dates=sorted(conflicts),
                    reason='На одну дату факта сохранены разные объёмы ведомости; требуется сверка.')
    current_day = current.get('observation_date')
    if not points or points[-1]['date'] != current_day:
        return dict(result, state='not_comparable',
                    reason='Текущий объём известен; позиции снимков не сопоставлены однозначно.')
    if len(points) < 2:
        if points[-1].get('requires_reconciliation'):
            return dict(result, state='requires_reconciliation', requires_reconciliation=True,
                        reason='Ведомость показывает превышение полного объёма; требуется сверка.')
        if any(record.get('source_unavailable') for record in index):
            result.update(state='previous_unavailable', reason='Текущий объём известен; предыдущий снимок сейчас не читается.')
        return result
    previous, latest = points[-2:]
    days = (dt.date.fromisoformat(latest['date']) - dt.date.fromisoformat(previous['date'])).days
    if days <= 0:
        return dict(result, state='not_comparable', reason='Для динамики нужны снимки на разные даты.')
    delta = latest['completed_quantity'] - previous['completed_quantity']
    result.update(delta_quantity=delta, delta_progress=latest['progress'] - previous['progress'],
                  previous_date=previous['date'], date=latest['date'])
    if latest.get('requires_reconciliation'):
        return dict(result, state='requires_reconciliation', requires_reconciliation=True,
                    reason='Ведомость показывает превышение полного объёма; требуется сверка.')
    if delta < -1e-7:
        return dict(result, state='correction', reason='Объём в последнем снимке уменьшился; нужна сверка корректировки.')
    if abs(delta) <= 1e-7:
        return dict(result, state='unchanged', rate_per_day=0.0,
                    reason='Между сопоставимыми снимками прироста объёма нет.')
    day = dt.date.fromisoformat(cut)
    window = [p for p in points if dt.date.fromisoformat(p['date']) >= day - dt.timedelta(days=WINDOW_DAYS)]
    if len(window) >= 2 and any(window[0]['date'] <= record['date'] <= window[-1]['date']
            and any(record['positions'].get(key) is None for key in keys) for record in index):
        return dict(result, state='comparison_gap',
                    reason='Промежуточный снимок не сопоставлен по полному составу; темп для прогноза не подтверждён.')
    if any(point.get('requires_reconciliation') for point in window):
        return dict(result, state='requires_reconciliation', requires_reconciliation=True,
                    reason='В истории ведомостей есть превышение полного объёма; темп для прогноза не подтверждён.')
    if (len(window) < 2 or (day - dt.date.fromisoformat(latest['date'])).days > STALE_DAYS
            or any(record.get('source_unavailable') and dt.date.fromisoformat(record['date']) >= day - dt.timedelta(days=WINDOW_DAYS)
                   for record in index)
            or any(b['completed_quantity'] < a['completed_quantity'] - 1e-7 for a, b in zip(window, window[1:]))):
        return dict(result, state='growing', reason='Прирост объёма известен; для прогноза нет свежего сопоставимого темпа без корректировок.')
    elapsed = (dt.date.fromisoformat(window[-1]['date']) - dt.date.fromisoformat(window[0]['date'])).days
    growth = window[-1]['completed_quantity'] - window[0]['completed_quantity']
    if elapsed <= 0 or growth <= 0:
        return result
    return dict(result, state='growing', rate_per_day=growth / elapsed,
                rate_window_start=window[0]['date'], rate_window_end=window[-1]['date'],
                forecast_eligible=True, reason='По изменению объёмов между сопоставимыми снимками ведомостей.')


def weighted_history(components, index, current_metric, observation_date):
    """Read the same aggregate at every snapshot; changed weights are explicit."""
    result = {'basis': 'smr_cost_weighted_quantities', 'date_basis': 'snapshot', 'points': [],
              'state': 'single_snapshot', 'delta_progress': None, 'delta_quantity': None,
              'reason': 'Для динамики нужен предыдущий сопоставимый снимок ведомостей.'}
    histories = [component.get('statement_history') or component.get('observation_history') or {}
                 for component in components]
    if any(history.get('conflicting_fact_dates') for history in histories):
        return dict(result, state='requires_reconciliation', requires_reconciliation=True,
                    reason='На одну дату факта есть разные объёмы; сравнение общего процента требует сверки.')
    if not observation_date:
        return dict(result, state='mixed_dates', reason='Составляющие относятся к разным датам факта; общий темп не определён.')
    series = []
    wanted = {key for component in components for key in (component.get('quantity_member') or {}).get('item_keys') or []}
    index = [record for record in index if _relevant_record(record, wanted)]
    lookups = [{(point['date'], point.get('snapshot_id')): point
                for point in (component.get('statement_history') or component.get('observation_history') or {}).get('points') or []}
               for component in components]
    for record in index:
        members, invalid = [], False
        for component, lookup in zip(components, lookups):
            member = component.get('quantity_member') or {}
            point = lookup.get((record['date'], record.get('snapshot_id')))
            values = [record['positions'].get(key) for key in member.get('item_keys') or []]
            if point is None or not values or any(value is None for value in values):
                invalid = True
                break
            latest = max(values, key=lambda value: value.get('period_year') or 0)
            members.append(dict(member, progress=point['progress'], **{field: latest.get(field) for field in
                ('planned_work_amount', 'planned_cost_split', 'planned_work_amount_basis', 'valuation_key')}))
        metric = aggregate_quantities(members) if not invalid else {'ratio': None, 'reason': 'Состав снимка не сопоставлен.'}
        point = {'date': record['date'], 'admission_date': record.get('admission_date') or record['date'],
                 'snapshot_id': record.get('snapshot_id'), 'progress': metric['ratio'],
                 'basis_fingerprint': metric.get('weight_fingerprint'),
                 'requires_reconciliation': metric.get('requires_reconciliation', False),
                 'reason': metric.get('reason', ''), 'date_basis': 'snapshot'}
        if series and series[-1]['date'] == point['date']:
            # Component histories already disqualify contradictory factual
            # readings; take the last admission at a repeated identical date.
            series[-1] = point
        else:
            series.append(point)
    result['points'] = series
    if len(series) < 2 or series[-1]['date'] != observation_date:
        return result
    previous, current = series[-2:]
    if (previous['progress'] is None or current['progress'] is None
            or current_metric.get('ratio') is None
            or abs(current['progress']-current_metric['ratio']) > 1e-7):
        return dict(result, state='comparison_gap', reason='Не подтверждён состав или полный вес одного из снимков.')
    if any(point['requires_reconciliation'] for point in (previous, current)):
        return dict(result, state='requires_reconciliation', reason='Объёмы требуют сверки; изменение общего процента не оценено.')
    if (not previous['basis_fingerprint'] or not current['basis_fingerprint']
            or previous['basis_fingerprint'] != current['basis_fingerprint']):
        return dict(result, state='basis_changed', reason='Стоимостные веса СМР в снимках различаются; проценты не сравнены.')
    days = (dt.date.fromisoformat(current['date'])-dt.date.fromisoformat(previous['date'])).days
    if days <= 0:
        return dict(result, state='comparison_gap', reason='Для динамики нужны снимки на разные даты.')
    delta = current['progress']-previous['progress']
    state = 'correction' if delta < -1e-7 else 'unchanged' if abs(delta) <= 1e-7 else 'growing'
    return dict(result, state=state, delta_progress=delta, previous_date=previous['date'], date=current['date'],
                reason='Изменение того же натурального показателя с неизменными весами СМР.')
