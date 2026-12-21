"""Plan and fact of the contract's works in natural volumes, three percentages, lag, overdue and forecast.

The plan is the edition in force on the cut (`developaid_contract_plan`), the
fact is the KS-6a (or КС-2 when no statement is usable) priced by the estimate
(`developaid_contract_fact`); both lie on the same ГПР lines. Methodology of
12.11.2026 (docs/contract_schedule_control.md):

- a work is measured in its natural volume when all positions of its line are
  measured in one unit with a quantity; otherwise by its money, and it says so;
- three percentages of a work (rule 8): plan done on the cut = fact ÷ plan on the
  cut, readiness = fact ÷ the whole volume, deviation = (fact − plan) ÷ plan, with
  the deviation also in volume; no percent when its base is zero;
- the contract (rule 9, owner's decision 3А): readiness and plan done on the cut
  include natural readiness of works and separately measured material deliveries, weighted by their costs;
  works and materials each weigh their separately priced contribution, capped at whole; over-volume never makes
  another unfinished work look done;
- lag (rule 10, decision 5А) = days back from the cut to the day when the
  accumulated plan equalled today's readiness; ahead = days forward to the day
  when the plan reaches it. Overdue is apart: days since the end of the work in
  the ГПР (or the contract deadline) while the work is not finished.

A line is finished when its natural fact reached its volume, when the KS-6a
completed the full volume of its positions, or (without a volume) when its fact
reached its cost (owner's decision А): it has no lag, its finish is the end of
its last KS period, compared with the line's end in the ГПР, and a fact below
the cost is a shortfall in money, not a lag.

The forecast keeps the lag of each line until its end: an unfinished line
behind the plan finishes later by its lag, a line on or ahead of the plan by
its schedule, a finished line on its last KS period. The latest finish is
compared with the contract deadline of the register, else with the end of the
schedule. KS periods the fact could not take (its `review`) are named with their
reasons, and the lag and the deviation are marked incomplete without them. This is a separate report of the
contract: it does not move the project РНВ (6А).
"""
from __future__ import annotations

import datetime as dt
import math

import developaid_contract_plan as plan
from developaid_monitor_statement_union import _unit

CALCULATION_REVISION = 'contract-gpr-source-material-components-v13'
BOOK_READ_ADMISSION_REVISION = CALCULATION_REVISION+'-book-seal-v2'


def is_calculation_result(value):
    """One shape predicate for fresh calculation stamps and retained readers."""
    return isinstance(value, dict) and any(key in value for key in
        ('register', 'control', 'comparison', 'rds_comparison', 'gpr', 'gpr_export', 'comparison_export'))

ASSUMPTION = ("Отставание в днях — на сколько дней назад от даты среза план нарастающим итогом был равен "
              "сегодняшнему факту. Просрочка считается отдельно: сколько дней прошло после срока работы по "
              "графику, а работа не закончена. Прогноз считает, что отставание строки сохранится до её "
              "окончания: срок отстающей строки сдвигается на число дней отставания, а срок остальных строк "
              "остаётся по графику. Работа закончена, когда выполнен весь её объём; дата окончания — конец "
              "последнего периода КС по ней.")
WEIGHTS = ("Общая готовность учитывает работы и поставку материалов с весами по их отдельной стоимости в расчёте. "
           "Вклад — стоимость компонента, умноженная на его готовность. Готовность работ и поставка показаны отдельно: поставка не подтверждает монтаж. "
           "Каждый компонент каждой строки учитывается не больше чем целиком: избыток материалов не закрывает работы. "
           "План поставки распределён по той же строке ГПР, что и её стоимость; отдельный срок поставки не выдумывается.")
_ROUND = 1.0  # A ruble: the plan is spread over days, so a smaller gap is rounding, not a deviation.
_SHARE = 1e-6  # Of a volume: the KS and the estimate print the same numbers, only float noise differs.


def _day(iso):
    return dt.date.fromisoformat(iso)


def _first_day(curve, target, low: dt.date, high: dt.date, tol: float) -> dt.date:
    """The earliest day of [low, high] on which the non-decreasing `curve` reaches `target`; `high` if none."""
    while low < high:
        middle = low + (high - low) // 2
        if curve(middle) >= target - tol:
            high = middle
        else:
            low = middle + dt.timedelta(days=1)
    return low


def _span(line, start):
    begin, finish = _day(line["start"]), _day(line["finish"])
    if start and start > begin:
        begin, finish = start, max(finish, start)
    return begin, finish


def _measure(curve, ready, due, begin, finish, day, tol, complete=False):
    """State of a plan `curve` (share of the whole) against the share `ready` on `day`: lag, ahead, forecast."""
    if complete or ready >= 1 - tol:
        state = "done"
    elif abs(ready - due) <= tol:
        state = "on_plan" if due > tol else "not_due"
    else:
        state = "behind" if ready < due else "ahead"
    lag = ahead = 0
    if state == "behind":
        lag = (day - _first_day(curve, ready, begin - dt.timedelta(days=1), day, tol)).days
    elif state in ("ahead", "done") and ready > due + tol:
        ahead = (_first_day(curve, min(ready, 1.0), day, max(finish, day), tol) - day).days
    forecast = None if state == "done" else finish + dt.timedelta(days=lag)
    return state, lag, ahead, forecast


def _volume(line, share, volumes, money):
    known = line.get("volume")
    if not known or not known.get("quantity") or (money and not volumes):
        return None
    unit = _unit(known["unit"])
    if any(_unit(v["unit"]) != unit for v in volumes):
        return None
    done = sum(v["quantity"] for v in volumes)
    planned = known["quantity"] * share
    return {"unit": known["unit"], "quantity": known["quantity"], "planned": planned, "fact": done,
            "behind": max(planned - done, 0.0), "deviation": done - planned}


def _ratio(part, whole):
    return part / whole if whole else None


def _material_positions(line, got, due):
    """One capped contribution per RDS component; equal operation areas are not pooled."""
    from developaid_contract_statement_components import numeric
    if 'material_parts' not in line:
        return None
    parts=line['material_parts']
    observed={p['key']:p for p in got.get('material_position_facts') or []}
    keys=[p.get('key') for p in parts]
    known=(bool(parts) and all(keys) and len(keys)==len(set(keys))
        and all(numeric(p.get('amount')) and p['amount']>=0 for p in parts)
        and numeric(line.get('material_amount')) and
        abs(sum(p['amount'] for p in parts)-line['material_amount'])<=.01
        and not got.get('material_positions_unknown'))
    counted=0.0
    shown=[]
    for part in parts:
        amount=part.get('amount');whole=part.get('quantity');unit=part.get('unit')
        fact=observed.get(part.get('key'))
        quantity=fact.get('quantity') if fact else 0.0
        ready=None
        basis='quantity'
        if (numeric(amount) and amount>=0 and numeric(whole) and whole>0 and _unit(unit)
                and numeric(quantity) and quantity>=0 and
                (not fact or _unit(fact.get('unit'))==_unit(unit))):
            if fact or got.get('material_fact') is not None or got.get('material_current_source'):
                ready=quantity/whole
        elif numeric(amount) and amount>0 and fact and numeric(fact.get('amount')) and fact['amount']>=0:
            ready=fact['amount']/amount
            basis='historical_money'
        if ready is None:
            known=False
        contribution=amount*min(max(ready,0.0),1.0) if ready is not None and numeric(amount) else None
        if contribution is not None:
            counted+=contribution
        shown.append({'key':part.get('key'),'number':part.get('number'),'name':part.get('name'),
            'unit':unit,'quantity':whole,'fact_quantity':quantity if ready is not None and basis=='quantity' else None,
            'amount':amount,'readiness':ready,'contribution':contribution,'basis':basis,
            'source':part.get('source') or {},'last':(fact or {}).get('last')})
    amount=line.get('material_amount')
    ready=counted/amount if known and amount else None
    volume=None
    if len(shown)==1 and shown[0]['basis']=='quantity' and shown[0]['readiness'] is not None:
        part=shown[0]
        volume={'unit':part['unit'],'quantity':part['quantity'],'planned':part['quantity']*due,
                'fact':part['fact_quantity'],'deviation':part['fact_quantity']-part['quantity']*due}
    return {'readiness':ready,'contribution':counted if known else None,'known_contribution':counted,
            'positions':shown,'volume':volume,'basis':'source_positions'}


def _materials(lines, facts, day, start):
    """Delivery has its own quantity, price and dates; never reuse installed work quantities."""
    from developaid_contract_statement_components import CURRENT_MATERIAL_BASIS
    rows = []
    for line in lines:
        amount = line.get('material_amount', 0.0)
        if amount == 0:
            continue
        got = facts.get(line['code']) or {'material_fact': 0.0, 'material_volumes': []}
        actual = got.get('material_fact')
        begin, finish = _span(line, start)
        curve = lambda d, line=line: plan.done(line, d, start)
        due = curve(day)
        volume = _volume({'volume': line.get('material_volume')}, due,
                         got.get('material_volumes') or [], actual)
        individual=_material_positions(line,got,due)
        unknown = amount is None or amount < 0 or actual is None
        ready = None if unknown else volume['fact']/volume['quantity'] if volume else _ratio(actual, amount)
        if individual is not None:
            volume=individual['volume']
            ready=individual['readiness']
            unknown=ready is None
        tol = _SHARE if volume else _ROUND/amount if amount else _SHARE
        state, lag, ahead, forecast = (('unknown', 0, 0, None) if ready is None else
                                      _measure(curve, ready, due, begin, finish, day, tol))
        finished = got.get('material_last') if state == 'done' else None
        rows.append({'code': line['code'], 'name': line['name'] + ' — поставка материалов',
            'component': 'material', 'supply_only': bool(line.get('supply_only')),
            **({'component_contribution':individual['contribution'],
                'known_component_contribution':individual['known_contribution'],
                'component_positions':individual['positions'],'component_basis':CURRENT_MATERIAL_BASIS} if individual is not None else {}),
            'start': line['start'], 'finish': line['finish'], 'due': finish.isoformat(),
            'amount': amount, 'planned': amount*due if amount is not None else None,
            'fact': actual, 'volume': volume, 'basis': 'volume' if volume else 'money',
            'deviation': actual-amount*due if actual is not None and amount is not None else None,
            'readiness': ready, 'plan_share': due,
            'plan_done': ready/due if ready is not None and due > tol else None,
            'percent': ready/due-1 if ready is not None and due > tol else None,
            'state': state, 'lag_days': lag, 'ahead_days': ahead,
            'overdue_days': None if unknown else (day-finish).days if state != 'done' and day > finish else 0,
            'behind_amount': max(amount*(due-min(max(ready,0),1)),0) if ready is not None else None,
            'forecast_finish': forecast.isoformat() if forecast else None,
            'finished': finished, 'late_days': (_day(finished)-finish).days if finished else None,
            'date_unknown': state == 'done' and not finished,
            'reason': 'Стоимость или объём поставки материалов не подтверждены.' if unknown else
                      'Дата завершения поставки не подтверждена.' if state == 'done' and not finished else ''})
    return rows


def _component(rows, amount_key, lines, day, start):
    """One capped contribution per component of a schedule line, on its own plan curve."""
    amount = None if any(r.get(amount_key) is None for r in rows) else sum(r[amount_key] for r in rows)
    known = amount is not None and all(r.get('readiness') is not None and r[amount_key] >= 0 for r in rows)
    planned = sum(r[amount_key]*r['plan_share'] for r in rows) if amount is not None else None
    counted = sum(r['component_contribution'] if 'component_contribution' in r else
                  r[amount_key]*(1.0 if r['state'] == 'done' else min(max(r['readiness'],0.0),1.0))
                  for r in rows) if known else None
    ready = counted/amount if known and amount else None
    result = {'amount': amount, 'planned': planned, 'counted': counted, 'readiness': ready,
              'plan_share': planned/amount if amount else None, 'lag_days': None, 'ahead_days': None}
    if ready is not None:
        spans = [_span(line,start) for line in lines]
        curve = lambda d: sum(line.get(amount_key,line['amount'])*plan.done(line,d,start) for line in lines)/amount
        _,lag,ahead,_ = _measure(curve,ready,result['plan_share'],min(b for b,_ in spans),
                                  max(f for _,f in spans),day,_ROUND/amount,
                                  all(r['state']=='done' for r in rows))
        result.update(lag_days=lag,ahead_days=ahead)
    return result


def _operation_rows(line, got, day, start, physical_groups, qualification=None):
    """Measure each indexed operation; their areas never become the parent's physical area."""
    operations = line.get('operations')
    if not operations:
        return None
    group = dict(operations['group'])
    group['physical_fact'] = None
    group['physical_fact_reason'] = ('Объём выполненной конструкции не определён: каркас, узлы, '
                                     'остекление и другие операции учитываются отдельно.')
    if group.get('quantity') is None:
        candidates = [item for item in physical_groups
                      if group.get('section') and item.get('number') == group['number']
                      and item.get('section') == group['section']]
        if len(candidates) == 1:
            observed = candidates[0]
            group.update(quantity=observed.get('quantity'), unit=observed.get('unit'),
                         source=observed.get('source') or {}, source_kind='ks6a')
    else:
        group['source_kind'] = 'contract_estimate'
    facts = {part['key']: part for part in got.get('position_facts') or []}
    begin, finish = _span(line, start)
    curve = lambda d: plan.done(line, d, start)
    due = curve(day)
    result = []
    for part in operations['parts']:
        known = part.get('quantity')
        quantity = known * part['share'] if known is not None else None
        observed = facts.get(part['key']) or {}
        actual = observed.get('quantity', 0.0) if ('position_facts' in got or got.get('fact') == 0) else None
        proofs = [p for p in (qualification or {}).get('positions') or [] if p['key'] == part['key']]
        if proofs and (not all(p['known'] for p in proofs) or
                       not observed and not all(p['accepted_work_quantity'] == 0 for p in proofs)):
            actual = None
        natural = quantity is not None and quantity > 0 and bool(part.get('unit'))
        if natural and actual is not None:
            ready = actual / quantity
            state, lag, ahead, forecast = _measure(curve, ready, due, begin, finish, day, _SHARE)
            finished = observed.get('last') if state == 'done' else None
            if state == 'done' and not finished:
                state, forecast = 'unknown', None
        else:
            ready, state, lag, ahead, forecast, finished = None, 'unknown', 0, 0, None, None
        result.append({'code': line['code'] + '::operation:' + part['key'],
            'display_code': part['number'], 'name': part['name'], 'parent_code': line['code'],
            'position_key': part['key'], 'source': part.get('source') or {},
            'start': line['start'], 'finish': line['finish'], 'due': finish.isoformat(),
            'volume': {'unit': part['unit'], 'quantity': quantity, 'planned': quantity * due,
                       'fact': actual, 'deviation': actual - quantity * due if actual is not None else None} if natural else None,
            'planned': None, 'fact': None, 'deviation': None,
            'readiness': ready, 'plan_done': ready / due if ready is not None and due > _SHARE else None,
            'percent': ready / due - 1 if ready is not None and due > _SHARE else None,
            'state': state, 'lag_days': lag, 'ahead_days': ahead,
            'overdue_days': (None if state == 'unknown' else
                             (day-finish).days if state != 'done' and day > finish else 0),
            'forecast_finish': forecast.isoformat() if forecast else None,
            'finished': finished, 'late_days': (_day(finished)-finish).days if finished else None})
    return {'group': group, 'lines': result}


def _qualified_money_zero(current, fact, cut):
    proof = fact.get('money_zero_qualification') or {}
    if (proof.get('schema') != 'ks6a-linked-money-zero-v1' or proof.get('cut') != cut
            or proof.get('source') != fact.get('source') or proof.get('source') != 'ks6a'
            or not current.get('sha256') or proof.get('edition_sha256') != current['sha256']
            or proof.get('estimate_sha256') != current.get('estimate_sha256')):
        return False
    codes = {line['code'] for line in current['lines']}
    bindings = {}
    for position in current.get('position_links') or []:
        if position.get('status') in ('proposed', 'confirmed'):
            for target in position.get('lines') or []:
                if target['code'] in codes and target.get('share'):
                    bindings.setdefault(target['code'], set()).add((position.get('estimate'), position['key']))
    for row in proof.get('lines') or []:
        expected = bindings.get(row['code']) or set()
        positions = row.get('positions') or []
        if (row['code'] in codes and expected and positions
                and {(p.get('estimate'), p.get('key')) for p in positions} == expected
                and all(p.get('known') is True and p.get('money_known') is True
                    and type(p.get('accepted_work_quantity')) in (int, float)
                    and p['accepted_work_quantity'] == 0
                    and p.get('state') in ('confirmed_zero', 'before_first_dated_period') for p in positions)):
            return True
    return False


def _build(planned: dict, fact: dict, deadline: str | None, deadline_label: str, cut: str) -> dict:
    """Natural plan and fact, percentages, lag, overdue and forecast of the edition in force on `cut`."""
    result = {"cut": cut, "assumption": ASSUMPTION, "weights": WEIGHTS, "note": "", "total": None, "lines": [],
              "behind": [], "ahead": [], "done": [], "overdue": [], "forecast": None, "left_out": _left_out(fact),
              "source": fact.get("source"), "source_note": fact.get("source_note") or "",
              "confirmation": fact.get("confirmation"),
              'act_evidence': fact.get('act_evidence'),
              "preliminary": bool(fact.get("preliminary")), "data_gaps": _data_gaps(fact)}
    current = next((e for e in planned.get("editions") or [] if e.get("in_force")), None)
    if current is None:
        result["note"] = "Отклонение не рассчитано: на дату среза нет действующей редакции плана."
        return result
    if fact.get("note"):
        result["note"] = "Отклонение от плана не рассчитано, потому что нет факта. " + fact["note"]
        return result
    if not current["lines"]:
        result["note"] = "Отклонение не рассчитано: в плане нет ни одной строки, связанной с графиком."
        return result
    day = _day(cut)
    start = _day(current["start"]) if current.get("start") else None
    done_by_code = {x["code"]: x for x in fact.get("lines") or []}
    qualified = ({x['code']: x for x in (fact.get('work_qualification') or {}).get('lines') or []}
                 if fact.get('source') == 'ks6a' else {})
    finishes = []
    work_lines = [line for line in current['lines'] if not line.get('supply_only')]
    material_facts=done_by_code
    if fact.get('material_ownership_unknown'):
        material_facts={line['code']:{**done_by_code.get(line['code'],{'material_fact':None}),
            'material_positions_unknown':True} for line in current['lines']}
    result['materials'] = _materials(current['lines'], material_facts, day, start)
    for line in work_lines:
        qualification = qualified.get(line['code'])
        zero_proved = bool(qualification and qualification['known'] and
            all(p['accepted_work_quantity'] == 0 for p in qualification['positions']))
        absent = (0.0 if not qualification or zero_proved and qualification['money_known'] else None)
        got = done_by_code.get(line["code"]) or {"fact": absent, "work_fact": absent, "material_fact": 0.0,
                                                "volumes": [], "last": None, "complete": False}
        allocated = {p['key'] for p in got.get('position_facts') or []}
        allocation_unknown = bool(qualification and (
            line['code'] not in done_by_code and not zero_proved or
            any(p['known'] and p['accepted_work_quantity'] > 0 and p['key'] not in allocated
                for p in qualification['positions'])))
        begin, finish = _span(line, start)
        curve = lambda d, line=line: plan.done(line, d, start)
        due = line["planned"] / line["amount"] if line["amount"] else 0.0
        work_amount = line.get('work_amount', line['amount'])
        work_fact = got.get('work_fact', got['fact'] if 'work_amount' not in line else None)
        volume = _volume(line, due, got["volumes"], work_fact)
        physical_unknown = allocation_unknown or bool(qualification and not qualification['known'])
        if got.get('quantity_incomplete') or physical_unknown:
            volume = _volume(line, due, [], 0.0)
            if volume:
                volume.update(fact=None, behind=None, deviation=None)
        unknown = (bool(got.get('quantity_incomplete')) or allocation_unknown or
            physical_unknown and (volume is not None or not qualification['money_known']) or
            not volume and (work_amount is None or work_fact is None))
        if volume and not unknown:
            ready, tol = volume["fact"] / volume["quantity"], _SHARE
        elif unknown:
            ready, tol = 0.0, _SHARE
        else:
            ready, tol = _ratio(work_fact, work_amount) or 0.0, _ROUND / work_amount if work_amount else 1.0
        state, lag, ahead, forecast = (('unknown', 0, 0, None) if unknown else
            _measure(curve, ready, due, begin, finish, day, tol, got["complete"]))
        if state == "done" and not got["last"]:
            state, forecast = "behind", finish  # Done by the plan's numbers but no KS period dates its end.
        finished = _day(got["last"]) if state == "done" else None
        row = {"code": line["code"], "name": line["name"], "start": line["start"], "finish": line["finish"],
               "amount": line["amount"], "planned": line["planned"], "fact": got["fact"],
               "work_amount": work_amount, "work_fact": work_fact,
               "material_amount": line.get('material_amount'), "material_fact": got.get('material_fact'),
               "deviation": got["fact"] - line["planned"] if got['fact'] is not None else None,
               "basis": "volume" if volume else "money", "auto": line.get("auto", 0),
               "plan_share": due, "readiness": None if unknown else min(ready, 1.0) if state == "done" else ready,
               "plan_done": _ratio(ready, due) if not unknown and due > tol else None,
               "percent": _ratio(ready, due) - 1 if not unknown and due > tol else None,
               "state": state, "lag_days": lag, "ahead_days": ahead,
               "overdue_days": None if unknown else (day - finish).days if state != "done" and day > finish else 0,
               **({'reason': ' '.join(dict.fromkeys([*(got.get('reasons') or []),
                   *(['Объёмы КС не распределены в эту строку ГПР; факт и прогноз по ней не определены.']
                     if allocation_unknown else []),
                   *(p['reason'] for p in (qualification or {}).get('positions') or [] if not p['known'])]))}
                  if unknown else {}),
               "behind_amount": (0.0 if finished else max(work_amount * (due-ready), 0.0)
                                 if work_amount is not None and not unknown else None),
               "volume": volume,
               "forecast_finish": forecast.isoformat() if forecast else None,
               "over": ready > 1 + tol,
               "due": finish.isoformat(), "finished": finished.isoformat() if finished else None,
               "late_days": (finished - finish).days if finished else 0,
               "shortfall": (max(line["amount"] - got["fact"], 0.0) if got['fact'] is not None else None)
                             if finished else 0.0}
        operations = _operation_rows(line, got, day, start, fact.get('physical_groups') or [], qualification)
        if operations:
            row['operations'] = operations
        result["lines"].append(row)
        if forecast or finished:
            finishes.append((forecast or finished, row))
    rows = result["lines"]
    result["behind"] = [r["code"] for r in sorted((r for r in rows if r["state"] == "behind"),
                                                  key=lambda r: (-r["lag_days"], -(r["behind_amount"] or 0)))]
    result["ahead"] = [r["code"] for r in sorted((r for r in rows if r["ahead_days"] and r["state"] != "done"),
                                                 key=lambda r: -r["ahead_days"])]
    result["done"] = [r["code"] for r in sorted((r for r in rows if r["state"] == "done"),
                                                key=lambda r: -r["late_days"])]
    result["overdue"] = [r["code"] for r in sorted((r for r in rows if r["overdue_days"]),
                                                   key=lambda r: -r["overdue_days"])]
    components = result['components'] = {
        'work': _component(rows,'work_amount',work_lines,day,start),
        'material': _component(result['materials'],'amount',
                    [dict(line,amount=line.get('material_amount')) for line in current['lines']
                     if line.get('material_amount',0) != 0],day,start)}
    composition_unknown = any(line.get('work_amount',line['amount']) is None or
        line.get('material_amount',0) is None or line.get('work_amount',line['amount']) < 0 or
        line.get('material_amount',0) < 0 or abs(line.get('work_amount',line['amount']) +
            line.get('material_amount',0) - line['amount']) > _ROUND for line in current['lines'])
    amounts = [r['fact'] for r in fact.get('lines') or []
               if r['code'] in {line['code'] for line in current['lines']}]
    # Accounted priced money and whole physical readiness have different
    # evidence boundaries. An unrelated unread work must not hide a genuine
    # dated amount, while an empty accumulator is not evidence of money zero.
    dated_money = bool(amounts) or _qualified_money_zero(current, fact, cut)
    money_known = (fact.get('source') != 'ks6a' or dated_money and
        type(fact.get('total')) in (int, float) and math.isfinite(fact['total']))
    total_fact = (sum(amounts) if money_known and all(
        type(v) in (int, float) and math.isfinite(v) for v in amounts) else None)
    result['money'] = {'planned': current['planned'], 'fact': total_fact,
        'deviation': total_fact-current['planned'] if total_fact is not None else None,
        'scope': 'accounted_matched_periods',
        'partial': composition_unknown or any(r['readiness'] is None for r in rows)
                   or bool(result['left_out'].get('count'))}
    if composition_unknown or any(r['work_amount'] is None or r['readiness'] is None for r in rows) or any(
            r['amount'] is None or r['readiness'] is None for r in result['materials']):
        result['note'] = ('Готовность сопоставленных работ не рассчитана: для части работ КС-6а не подтверждены даты или объёмы.'
                          if fact.get('quantity_incomplete') else
                          'Общая готовность не рассчитана: стоимость или объём работ и поставки не отделены от материалов или не подтверждены.')
        result['data_gaps'].append(result['note'])
        return result
    spans = [_span(line, start) for line in current['lines']]
    first, last = min(b for b, _ in spans), max(f for _, f in spans)
    work_whole = sum(r['work_amount'] for r in rows)
    whole = work_whole + sum(r['amount'] for r in result['materials'])
    if not whole:
        result['note'] = 'Стоимость сопоставленного состава не определена: общая готовность не рассчитана.'
        return result
    work_planned = sum(r['work_amount'] * r['plan_share'] for r in rows)
    curve = lambda d: sum(line['amount'] * plan.done(line, d, start)
                          for line in current['lines']) / whole
    # A separate cap for work and material on every line; no cross-component compensation.
    counted = sum(component['counted'] for component in components.values())
    ready = counted / whole if whole else 0.0
    due = sum(component['planned'] for component in components.values()) / whole
    tol = _ROUND / whole if whole else 1.0
    all_done = all(r["state"] == "done" for r in rows + result['materials'])
    state, lag, ahead, _ = _measure(curve, ready, due, first, last, day, tol, all_done)
    result["total"] = {"amount": current['total'], "planned": current["planned"], "fact": total_fact,
                       "work_amount": work_whole, "work_planned": work_planned,
                       "deviation": total_fact - current["planned"] if total_fact is not None else None,
                       "readiness": ready, "plan_share": due,
                       "plan_done": ready / due if due > tol else None,
                       "percent": ready / due - 1 if due > tol else None,
                       "state": state, "lag_days": lag, "ahead_days": ahead,
                       "behind_amount": max(due*whole - counted, 0.0),
                       "shortfall": None if any(r['shortfall'] is None for r in rows) else sum(r["shortfall"] for r in rows),
                       "by_volume": sum(1 for r in rows if r["basis"] == "volume"),
                       "by_money": sum(1 for r in rows if r["basis"] == "money"),
                       "auto": current.get("auto", 0),
                       "overdue_works": len(result["overdue"]),
                       "preliminary": result["preliminary"],
                       # KS periods left out of the fact: the lag and the deviation are counted without them.
                       "incomplete": bool(result["left_out"]["count"] or result['data_gaps'])}
    for row in result['materials']:
        finish = row['forecast_finish'] or row['finished']
        if finish:
            finishes.append((_day(finish),dict(row,code=row['code']+'::material')))
    result["forecast"] = _forecast(finishes, deadline, deadline_label, last, current, day)
    if any(row['date_unknown'] for row in result['materials']):
        result['forecast'].update(finish=None,done=False,threat=False,days_over=0,days_early=0,drivers=[],
                                  note='Дата завершения части поставок не подтверждена: общий прогноз не определён.')
    forecast = result["forecast"]
    result["total"]["overdue_days"] = (day - _day(forecast["deadline"])).days \
        if forecast["passed"] and not all_done else 0
    return result


def _left_out(fact):
    """KS periods the fact could not take (`review`): their count and every reason once, in order."""
    review = fact.get("review") or []
    return {"count": len(review), "reasons": list(dict.fromkeys(r["reason"] for r in review))}


def _data_gaps(fact):
    # One native message may summarize many positions or a different cause,
    # such as historical edition conflicts. Its list length is not a row count.
    gaps = list(dict.fromkeys(fact.get('component_gaps') or []))
    if fact.get('source_incomplete'):
        gaps.append('Выполнение рассчитано по загруженным КС-2; полнота комплекта актов не подтверждена.')
        unread = (fact.get('act_evidence') or {}).get('unread_count', 0)
        if unread:
            gaps.append(f'Актов КС-2 без прочитанных позиций: {unread}; их объёмы в расчёт не вошли.')
    if fact.get('unread'):
        gaps.append(f'Работ КС-6а без подтверждённой истории выполнения: {len(fact["unread"])}.')
    outside = sum(v.get('count', 0) for v in (fact.get('outside') or {}).values())
    if outside:
        items = fact.get('outside_ks6_items')
        if fact.get('source') == 'ks6a' and type(items) is int and 0 < items <= outside:
            gaps.append(f'Без привязки к ГПР осталось строк КС-6а: {items}. Записей по периодам: {outside}.')
        else:
            gaps.append(f'Записей выполнения без привязки к ГПР: {outside}.')
    return gaps


def _forecast(finishes, deadline, deadline_label, last, current, day):
    if deadline:
        limit, label = _day(deadline), deadline_label or "срок договора"
    else:
        limit, label = last, "окончание графика действующей редакции"
    outside = sum(item["count"] for item in (current.get("outside") or {}).values())
    forecast = {"deadline": limit.isoformat(), "deadline_label": label, "from_register": bool(deadline),
                "finish": None, "done": bool(finishes) and all(row["state"] == "done" for _, row in finishes),
                "days_over": 0, "days_early": 0, "threat": False, "drivers": [], "outside": outside,
                "passed": limit < day}
    if not finishes:
        return forecast
    finish = max(f for f, _ in finishes)
    forecast["finish"] = finish.isoformat()
    forecast["days_over"] = max((finish - limit).days, 0)
    forecast["days_early"] = max((limit - finish).days, 0)
    forecast["threat"] = finish > limit
    forecast["drivers"] = [row["code"] for f, row in sorted(finishes, key=lambda x: x[0], reverse=True)
                           if f > limit]
    return forecast


def build(planned: dict, fact: dict, deadline: str | None, deadline_label: str, cut: str) -> dict:
    result=_build(planned,fact,deadline,deadline_label,cut)
    from developaid_contract_statement_components import summary
    result['statement_summary']=summary(fact,result)
    return result
