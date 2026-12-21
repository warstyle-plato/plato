"""Trace physical evidence without altering financial selection or valuation."""
from __future__ import annotations
import math
import copy
import datetime as dt
from collections import Counter
from developaid_contract_fact import match, _printed_unit_pair, statement_identity, lifetime_unit_pair
from developaid_monitor_statement_union import _unit


def numeric(value):
    return type(value) in (float, int) and math.isfinite(value)


def _matched_sources(current, fact):
    for item in fact.get('physical_source_rows') or []:
        evidence = statement_identity(item)
        yield item, evidence, match(evidence, current.get('estimates') or [])


def _cutoff_periods(current, fact, cut):
    """Index selected future evidence; absence and raw cumulative zero never enter."""
    rows = fact.get('cutoff_source_periods') or []
    if not rows or fact.get('note'):
        return {}
    blocked = {(r.get('estimate'), r.get('index')) for r in fact.get('rds_unread') or []}
    for row in fact.get('review') or []:
        at = match(row, current.get('estimates') or [])
        if not isinstance(at, str):
            blocked.add(at[:2])
    found = {}
    for row in rows:
        at = row.get('estimate'), row.get('index')
        found.setdefault(at, []).append(row)
    def future(row):
        try:
            end = dt.date.fromisoformat(row['end'])
            return (row.get('eligible') is True and end > dt.date.fromisoformat(cut)
                    and (not row.get('start') or dt.date.fromisoformat(row['start']) <= end))
        except (ValueError, TypeError, KeyError):
            return False
    catalog = {}
    for row in fact.get('cutoff_source_catalog') or []:
        catalog.setdefault((row.get('estimate'), row.get('index')), []).append(row)
    selected = {}
    for row in fact.get('cutoff_selected_periods') or []:
        selected.setdefault(row.get('signature'), []).append(row)
    start = current.get('start')
    def outside_scope(row):
        try:
            end = dt.date.fromisoformat(row['end'])
            return (row.get('dated') is True and
                    (end > dt.date.fromisoformat(cut) or start and end < dt.date.fromisoformat(start)))
        except (ValueError, TypeError, KeyError):
            return False
    result = {}
    for at, rows in found.items():
        raw = catalog.get(at) or []
        required = [s for row in raw for s in row['signatures']]
        if (at in blocked or not raw or not required or not all(isinstance(s, str) for s in required)
                or not all(future(r) for r in rows)):
            continue
        counts = Counter(required)
        if (any(len(selected.get(s) or []) != count for s, count in counts.items()) or
                not all(outside_scope(row) for s in counts for row in selected[s])):
            continue
        result[at] = {'periods': rows, 'covered_source_rows': len(raw)}
    return result


def prepare(current, fact, cut):
    """One audit callable for one immutable RDS build; never a shared cache.

    Only native ``match`` produces the retained outcomes. The caller supplies
    no precomputed identities, and every new build binds a fresh full catalog
    and source snapshot. Keep preparation lazy for a table with no leaf rows.
    """
    matched, cutoff = None, None
    def audit(position, identity, observed, binding):
        nonlocal matched, cutoff
        if matched is None:
            matched = tuple(_matched_sources(current, fact))
            cutoff = _cutoff_periods(current, fact, cut)
        return _position_audit(position, identity, current, fact, observed, binding, cut, matched, cutoff)
    return audit


def position_audit(position, identity, current, fact, observed, binding, cut):
    """Standalone audit retains the original uncached native matching path."""
    return _position_audit(position, identity, current, fact, observed, binding, cut,
                           _matched_sources(current, fact), _cutoff_periods(current, fact, cut))


def qualify_schedule(current, fact, cut):
    """Qualify KS-6a work evidence once, before canonical schedule control.

    Cash stays in its existing accumulators. A cumulative source number is
    not an accepted physical increment, including when that number is zero.
    Keep every RDS identity even when several rows share a position key.
    """
    from developaid_contract_schedule_links import position_key
    audit = prepare(current, fact, cut)
    observed = {}
    for row in fact.get('rds_positions') or []:
        observed.setdefault((row['estimate'], row['index']), []).append(row)
    lines = {}
    for e, estimate in enumerate(current.get('estimates') or []):
        if estimate.get('scope') == 'accepted':
            continue
        bindings = {}
        for binding in (estimate.get('links') or {}).get('positions') or []:
            if binding.get('status') in ('proposed', 'confirmed'):
                bindings.setdefault(binding.get('key'), []).append(binding)
        for i, position in enumerate(estimate.get('positions') or []):
            key = position_key(position)
            for binding in bindings.get(key) or []:
                work = binding.get('work_amount', (position.get('amount') or {}).get('work'))
                material = binding.get('material_amount', (position.get('amount') or {}).get('material'))
                if work == 0 and material not in (None, 0):
                    continue  # A supply-only RDS component is not installation.
                candidates = observed.get((e, i)) or []
                own = candidates[0] if len(candidates) == 1 else None
                proof = audit(position, (e, i), own, binding)
                known = numeric(proof['accepted_work_quantity'])
                money_known = bool(own and own.get('work_observed') and
                                   own.get('periods') and numeric(own.get('work_amount')))
                if proof['state'] == 'before_first_dated_period':
                    money_known = proof['cutoff_money_known']
                qualified = {'key': key, 'estimate': e, 'index': i,
                    'known': known, 'money_known': money_known,
                    'accepted_work_quantity': proof['accepted_work_quantity'],
                    'state': proof['state'], 'reason': proof['reason']}
                for target in binding.get('lines') or []:
                    if target.get('share'):
                        lines.setdefault(target['code'], []).append(qualified)
    return {'schema': 'ks6a-work-qualification-v1', 'lines': [
        {'code': code, 'known': all(p['known'] for p in positions),
         'money_known': all(p['money_known'] for p in positions), 'positions': positions}
        for code, positions in lines.items()]}


def _position_audit(position, identity, current, fact, observed, binding, cut, matched, cutoff):
    sources, rejected = [], []
    for item, evidence, linked in matched:
        if isinstance(linked, str):
            if evidence['number'] != position.get('number'):
                continue
            rejected.append(linked)
        elif linked[:2] != identity:
            continue
        source = item.get('source') or {}
        raw = item.get('reported_completed_quantity')
        if raw is None:
            raw = item.get('completed_quantity')
        sources.append({'number':evidence['number'], 'name':evidence['name'], 'source':source,
            'unit':evidence['unit'], 'plan_quantity':item.get('plan_quantity'),
            'reported_work_quantity':raw,
            'reported_material_quantity':item.get('reported_material_quantity', item.get('material_quantity')),
            'snapshot_date':item.get('snapshot_date') or source.get('source_date'),
            'period_count':len(item.get('periods') or [])+len(item.get('undated_periods') or []),
            'quantity_bases':sorted({p.get('quantity_basis') or 'explicit_quantity' for p in (item.get('periods') or [])+(item.get('undated_periods') or [])}),
            'match':linked if isinstance(linked,str) else linked[2],
            'match_status':'rejected' if isinstance(linked,str) else 'linked',
            'conversion':'1:1' if (_unit(evidence['unit']) == _unit(position.get('unit'))
                or (not isinstance(linked, str) and (
                    _printed_unit_pair(evidence['unit'], position.get('unit'))
                    or ('lifetime_plan' in evidence and lifetime_unit_pair(evidence['unit'], position.get('unit'))))))
                else 'unit_conflict'})
    known = bool(observed and observed.get('work_observed') and numeric(observed.get('work_quantity')))
    quantity = observed.get('work_quantity') if known else None
    # These are already accepted, position-bound increments, not a raw KS-6
    # accumulated cell. Keep their original quantity/date/coordinates intact.
    accepted_events = []
    for event in (observed or {}).get('reporting_events') or []:
        try:
            event_day = dt.date.fromisoformat(event.get('end') or '').isoformat()
        except (TypeError, ValueError):
            continue
        if (known and event_day <= cut and event.get('quantity_kind') == 'increment'
                and numeric(event.get('work_quantity')) and event['work_quantity'] >= 0
                and isinstance(event.get('source'), dict) and event['source']):
            accepted_events.append(copy.deepcopy(event))
    linked_sources = [source for source in sources if source['match_status'] == 'linked']
    details = [row.get('reason') for row in fact.get('rds_unread') or []
               if (row.get('estimate'),row.get('index')) == identity and row.get('reason')]
    coverage = (cutoff or {}).get(identity) or {}
    periods = coverage.get('periods') or []
    from developaid_contract_schedule_links import position_key
    # This is the existing period-end cutoff rule, not a fictional dated zero
    # event or a claim that the cumulative source contains an accepted zero.
    cutoff_zero = bool(not known and observed is None and periods and linked_sources
                       and not rejected and not details
                       and coverage.get('covered_source_rows') == len(linked_sources)
                       and all(p.get('key') == position_key(position) for p in periods)
                       and all(s['period_count'] > 0 for s in linked_sources))
    derived_zero = quantity == 0 and any('нулевой суммой' in basis.lower() for x in linked_sources for basis in x['quantity_bases'])
    if cutoff_zero:
        known, quantity, state = True, 0.0, 'before_first_dated_period'
        reason = ('Пригодные датированные периоды этой позиции заканчиваются после среза. '
                  'По принятому правилу окончания периода накопленный объём на срез равен нулю; '
                  'новый период или дата выполнения не добавлены.')
    elif known and derived_zero:
        state = 'accounted_zero_physical_unknown'
        reason = ('По КС учтено 0 работ: ноль выведен из нулевой стоимости компонента, а ячейка объёма пуста. '
                  'Это не подтверждённый физический ноль на площадке. Поставка известна отдельно; физический объём требует подтверждения.')
        known = False
        quantity = None
    elif known:
        state = 'confirmed_zero' if quantity == 0 else 'confirmed_quantity'
        reason = 'Объём подтверждён принятыми физическими записями КС; единица совпадает с РДС.'
    elif rejected and not linked_sources:
        reason = '; '.join(dict.fromkeys(rejected))
        state = 'unit_conflict' if 'измеряется' in reason else 'known_value_unlinked'
    elif linked_sources and any(numeric(x['reported_work_quantity']) for x in linked_sources):
        state = 'known_source_value_unaccepted'
        reason = ('В исходном накопительном итоге есть число, но нет принятой датированной записи объёма работ. '
                  'Нулевой итог при пустых периодах не подтверждает нулевое выполнение. '
                  'Исходное число и координаты сохранены в аудите; факт на срез неизвестен.')
        if (fact.get('source') == 'ks6a' and 1 < len(linked_sources) <= 6
                and all(x.get('conversion') == '1:1' for x in linked_sources)
                and any(x['reported_work_quantity'] is None for x in linked_sources)):
            def describe(item):
                value = item['reported_work_quantity']
                shown = str(value).replace('.', ',') if numeric(value) else 'объём не указан'
                return f"№ {item['number']} — {shown}"
            reason = 'В КС-6а ' + ', '.join(map(describe, linked_sources)) + '. Общий объём не подтверждён.'
    elif linked_sources:
        state, reason = 'source_quantity_missing', 'Строка КС найдена, но физический объём работ не подтверждён. Поставка не означает монтаж.'
    elif fact.get('source') == 'ks2' and known is False:
        state, reason = 'source_missing', 'Позиция не найдена в принятых КС-2; отсутствие не доказывает ноль.'
    elif observed:
        state, reason = 'processing_or_component_gap', ' '.join(observed.get('reasons') or []) or 'Запись есть, но компонент работ не определён.'
    else:
        state, reason = 'source_missing', 'Исходная строка КС для этой позиции не найдена.'
    if details:
        reason += ' '+ '; '.join(dict.fromkeys(details))
    estimates = current.get('estimates') or []
    source = (estimates[identity[0]].get('source_document') or {}) if identity[0] < len(estimates) else {}
    return {'state':state, 'reason':reason, 'sources':sources, 'rds_position':list(identity),
        'rds_number':position.get('number'), 'rds_unit':position.get('unit'), 'rds_quantity':position.get('quantity'),
        'estimate_sha256':source.get('sha256') or current.get('estimate_sha256'), 'cut':cut,
        'accepted_work_quantity':quantity, 'accounted_work_quantity':(observed or {}).get('work_quantity'), 'accepted_material_quantity':(observed or {}).get('material_quantity'),
        'accepted_sources':(observed or {}).get('sources') or [],
        'accepted_events':accepted_events if known else [],
        **({'cutoff_money_known':all(p['money_known'] for p in periods),
            'cutoff_source_periods':copy.deepcopy(periods)} if cutoff_zero else {}),
        'gpr_binding':binding, 'conversion':'1:1' if known else None,
        'schedule_reason':(binding or {}).get('reason') or ''}


def performed_positions(listed, cut):
    """Count only a complete match to the active scope, independent of price or schedule."""
    import developaid_contract_estimate_composition as composition
    plan, fact = listed.get('plan') or {}, listed.get('fact') or {}
    confirmation = fact.get('confirmation') or {}
    active = [e for e in plan.get('editions') or [] if e.get('in_force')]
    if (not cut or plan.get('cut') != cut or fact.get('cut') != cut or len(active) != 1
            or not active[0].get('estimate_sha256') or fact.get('preliminary')
            or fact.get('source') not in ('ks2', 'ks6a') or fact.get('rds_unread')
            or confirmation.get('state') != 'confirmed' or confirmation.get('issues')
            or confirmation.get('missing_acts') or confirmation.get('upload_required')
            or listed.get('estimate_discoveries') or listed.get('scan_table_limitation')
            or (listed.get('gpr') or {}).get('withdrawal_review')):
        return 0
    docs = {d['sha256']: d for d in listed['documents'] if d.get('sha256') and not d.get('removed_at')}
    document = composition.document(active[0], docs)
    if not document:
        return 0
    if not active[0].get('estimate_composition'):
        from developaid_contract_files import _edition
        if any(other.get('estimates') and not other.get('act') and sha != document['sha256']
               and _edition(other) == _edition(document) for sha, other in docs.items()):
            return 0
    positions = {}
    for e, estimate in enumerate(document.get('estimates') or []):
        if estimate.get('scope') != 'full' or estimate.get('additional_only') or not estimate.get('positions'):
            return 0
        for i, position in enumerate(estimate['positions']):
            positions[e, i] = (composition.source(estimate, document['sha256']), position)
    observed = fact.get('rds_positions') or []
    if not positions or len(positions) != len(observed):
        return 0
    for item in observed:
        key = item.get('estimate'), item.get('index')
        sha, position = positions.pop(key, (None, {}))
        qty = position.get('quantity')
        if (not sha or sha != item.get('estimate_sha256') or not position.get('unit')
                or not numeric(qty) or qty <= 0 or not item.get('work_observed')
                or not numeric(item.get('work_quantity')) or item['work_quantity'] != qty):
            return 0
    return len(observed)
