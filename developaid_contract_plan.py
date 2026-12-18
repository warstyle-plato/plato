"""Accumulated plan of a contract: money of the confirmed links spread over the ГПР lines.

An edition of the plan is a document of the card that brings a «Расчёт» or a
schedule: the latest estimate and the latest schedule at or before it make the
plan from its date until the next edition (owner's decision 7А: an agreement
recalculates the accumulated plan). A confirmed link and an unambiguous proposed
one enter the plan at once (methodology of 12.11.2026, rule 3: checking a link
by hand is an option, not a gate); a position on review or an extra one is
counted outside it with its money, and the reason stays with the position.

Use reconciled daily quantities when printed. Otherwise spread the cost evenly
over the active days and label this assumption (2А). An estimate
«на завершение работ» holds only the work left at its agreement date: its money
is spread over the part of each bar from that date, and a line whose bar ended
before the agreement is due on the agreement date. Work accepted before such an
agreement is not in this plan; an annex «на выполненные и принятые работы» of the
same agreement is shown beside it.
"""
from __future__ import annotations

import calendar
import math
import datetime as dt

import developaid_contract_schedule_links as links
from developaid_monitor_statement_union import _unit

EVEN_SPLIT = ("Стоимость строки распределена поровну по дням её полос: незакрашенные промежутки в план не входят. "
              "Если отдельных полос нет, используется указанный срок строки. В графике нет сумм по месяцам, "
              "это допущение, а не данные графика.")
_OUTSIDE = ("review", "extra")
_LINKED = ("confirmed", "proposed")


def _day(iso):
    return dt.date.fromisoformat(iso)


def _shown(day):
    return day.strftime("%d.%m.%Y")


DAILY_SPLIT = ("Стоимость распределена пропорционально дневным объёмам ГПР, если их сумма совпадает "
               "с количеством по строке и даты совпадают с полосами. Для остальных строк используется "
               "равномерное распределение по активным дням.")


def _daily_share(line, segments, day, start):
    daily = line.get('daily_plan')
    total = line.get('quantity')
    if (not isinstance(daily, dict) or not daily or type(total) not in (float, int)
            or not math.isfinite(total) or total <= 0 or not segments
            or line.get('start') != segments[0][0].isoformat()
            or line.get('finish') != segments[-1][1].isoformat()):
        return None
    dates = {}
    for key, value in daily.items():
        if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
            return None
        try:
            date = _day(key)
        except (ValueError, TypeError):
            return None
        if date.isoformat() != key:
            return None
        if value:
            dates[date] = value
    if (len(dates) != sum((end-begin).days+1 for begin, end in segments)
            or not all(any(begin <= date <= end for begin, end in segments) for date in dates)
            or not math.isclose(math.fsum(dates.values()), total, abs_tol=1e-8, rel_tol=0)):
        return None
    remaining = {d: q for d, q in dates.items() if not start or d >= start}
    if not remaining:
        return None
    return math.fsum(q for d, q in remaining.items() if d <= day) / math.fsum(remaining.values())


def done(line: dict, day: dt.date, start: dt.date | None = None) -> float:
    """Planned share of `line` by the end of `day`; the plan starts not before `start`."""
    segments = links.dated_segments(line)
    if segments:
        if line.get("daily_plan"):
            share = _daily_share(line, segments, day, start)
            if share is not None:
                return share
        if start and start > segments[-1][1]:
            return 1.0 if day >= start else 0.0
        active = [(max(begin, start) if start else begin, finish) for begin, finish in segments
                  if not start or finish >= start]
        total = sum((finish-begin).days+1 for begin, finish in active)
        elapsed = sum(max(0, (min(day, finish)-begin).days+1) for begin, finish in active)
        return min(1.0, elapsed/total) if total else 0.0
    begin, finish = _day(line["start"]), _day(line["finish"])
    if start and start > begin:
        if start > finish:
            return 1.0 if day >= start else 0.0
        begin = start
    if day < begin:
        return 0.0
    return min(1.0, ((day - begin).days + 1) / ((finish - begin).days + 1))


def _month_ends(first: dt.date, last: dt.date):
    year, month = first.year, first.month
    while (year, month) <= (last.year, last.month):
        yield dt.date(year, month, calendar.monthrange(year, month)[1])
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def _volume(parts):
    """Natural volume of a line: only when all its positions are measured in one unit with a quantity."""
    if not parts or len({_unit(unit) for unit, _, _ in parts}) != 1 or any(q is None for _, q, _ in parts):
        return None
    return {"unit": parts[0][0], "quantity": sum(q * share for _, q, share in parts)}


def _operations(parts, schedule_line):
    """Explicit indexed children of one printed parent, never equal-volume deduplication."""
    supplies = [part for part in parts if part.get('work_amount') == 0 and part.get('material_amount')]
    parts = [part for part in parts if not (part.get('work_amount') == 0 and part.get('material_amount'))]
    if len(parts) < 2:
        return None
    printed = links.printed(schedule_line)
    groups = [(part.get('group') or {}) for part in parts]
    if any(not group.get('number') or not (group['number'] == printed or
           group['number'].startswith(printed + '.')) for group in groups):
        return None
    if any(not str(part.get('number') or '').startswith(group['number'] + '.')
           for part, group in zip(parts, groups)):
        return None
    if len({part.get('section') for part in parts}) != 1 or len({part['key'] for part in parts}) != len(parts):
        return None
    direct = all(item['number'] == printed for item in groups)
    group = (dict(groups[0]) if direct else
             {'number': printed, 'name': schedule_line['name'],
              'nested_groups': list({(item['number'], item.get('name')): dict(item)
                                     for item in groups}.values())})
    group['section'] = parts[0].get('section') or ''
    declarations = {(item.get('unit'), item.get('quantity')) for item in groups}
    if len(declarations) != 1 or len({item.get('name') for item in groups}) != 1:
        group.pop('unit', None)
        group.pop('quantity', None)
    return {'group': group, 'parts': parts, 'supplies': supplies}


def edition(estimates: list[dict], schedule: dict | None, start: dt.date | None) -> dict:
    """Plan lines of linked `estimates` over `schedule`; `start` is the date of an estimate «на завершение»."""
    dated = {line["code"]: line for line in links.leaves(schedule)}
    money, outside, without = {}, {status: {"count": 0, "amount": 0.0} for status in _OUTSIDE}, 0
    volumes, auto, auto_positions = {}, {}, 0
    components, material_volumes, source_operations = {}, {}, {}
    accepted, accepted_without = None, 0
    position_links = []
    for estimate_index, estimate in enumerate(estimates):
        positions = (estimate.get("links") or {}).get("positions") or []
        if estimate.get('scope') != 'accepted':
            position_links.extend({'estimate': estimate_index, **position,
                **({'source_document':estimate['source_document']} if estimate.get('source_document') else {})}
                for position in positions)
        source_parts, raw_parts = {}, {}
        for raw in estimate.get('positions') or []:
            source_parts.setdefault(links.position_key(raw), []).append(raw.get('amount') or {})
            raw_parts.setdefault(links.position_key(raw), []).append(raw)
        if estimate.get("scope") == "accepted":
            # A position without a sum is named, not counted as zero: the sum is then of the others only.
            known = [p["amount"] for p in positions if p["amount"] is not None]
            accepted_without += len(positions) - len(known)
            if known or not positions:
                accepted = (accepted or 0.0) + sum(known)
            continue
        for position in positions:
            if position["amount"] is None:
                without += 1
            elif position["status"] in _OUTSIDE:
                outside[position["status"]]["count"] += 1
                outside[position["status"]]["amount"] += position["amount"]
            elif position["status"] in _LINKED:
                source = source_parts.get(position.get('key')) or []
                component = source[0] if len(source) == 1 else {}
                work = position.get('work_amount', component.get('work'))
                material = position.get('material_amount', component.get('material'))
                # A position split over several lines is one automatic link, not one per line.
                auto_positions += position["status"] == "proposed"
                for line in position["lines"]:
                    raw = raw_parts.get(position.get('key')) or []
                    if len(raw) == 1:
                        source_operations.setdefault(line['code'], []).append({
                            'key': position['key'], 'number': raw[0].get('number'),
                            'name': raw[0].get('name'), 'group': raw[0].get('group'),
                            'section': raw[0].get('section'), 'unit': raw[0].get('unit'),
                            'quantity': raw[0].get('quantity'), 'share': line['share'],
                            'work_amount': work, 'material_amount': material,
                            'source': {'annex': estimate.get('annex'), 'page': raw[0].get('page'),
                                **({key:estimate['source_document'][key] for key in ('sha256','title','estimate_index')}
                                   if estimate.get('source_document') else {})}})
                    money[line["code"]] = money.get(line["code"], 0.0) + position["amount"] * line["share"]
                    auto[line["code"]] = auto.get(line["code"], 0) + (position["status"] == "proposed")
                    parts = components.setdefault(line['code'], {'work': [], 'material': []})
                    parts['work'].append(None if work is None else work * line['share'])
                    parts['material'].append(None if material is None else material * line['share'])
                    if work != 0 or material in (None, 0):
                        volumes.setdefault(line["code"], []).append(
                            (position.get("unit"), position.get("quantity"), line["share"]))
                    if material is not None and material > 0:
                        material_volumes.setdefault(line['code'], []).append(
                            (position.get('unit'), position.get('quantity'), line['share']))
    component_total = lambda code, key: (None if any(v is None for v in components[code][key]) else
                                          sum(components[code][key]))
    lines = [{"code": code, "name": dated[code]["name"], "start": dated[code]["start"],
              **({'segments': dated[code]['segments']} if dated[code].get('segments') else {}),
              **({"daily_plan": dated[code]["daily_plan"], "quantity": dated[code].get("quantity")}
                 if dated[code].get("daily_plan") else {}),
              "finish": dated[code]["finish"], "amount": amount, "volume": _volume(volumes.get(code)),
              "work_amount": component_total(code, 'work'),
              "material_amount": component_total(code, 'material'),
              "material_volume": _volume(material_volumes.get(code)),
              "supply_only": component_total(code, 'work') == 0 and bool(component_total(code, 'material')),
              "auto": auto.get(code, 0),
              "overdue": bool(start and _day(dated[code]["finish"]) < start)}
             for code, amount in sorted(money.items(), key=lambda kv: list(dated).index(kv[0]))]
    for line in lines:
        line['material_parts']=[{**part,
            'quantity':part['quantity']*part['share'] if part.get('quantity') is not None else None,
            'amount':part['material_amount']*part['share'] if part.get('material_amount') is not None else None}
            for part in source_operations.get(line['code']) or [] if part.get('material_amount') != 0]
        operations = _operations(source_operations.get(line['code']) or [], dated[line['code']])
        if operations:
            line['operations'] = operations
            line['volume'] = None
    return {"lines": lines, 'position_links': position_links,
            "total": sum(line["amount"] for line in lines), "outside": outside,
            "auto": auto_positions,
            "without_amount": without, "accepted": accepted, "accepted_without_amount": accepted_without}


def planned(plan: dict, day: dt.date, start: dt.date | None) -> float:
    return sum(line["amount"] * done(line, day, start) for line in plan["lines"])


def build(editions: list[dict], cut: str) -> dict:
    """The plan of every edition and the one in force on `cut`.

    Each edition: `title`, `sha256`, `date` (ISO or None), `estimates` with
    applied links, `estimate_title` (the document of the estimates), `schedule`
    (or None), `schedule_title`, `start` (ISO date of an estimate «на завершение»
    or None).
    """
    day = _day(cut)
    dated = [e for e in editions if e.get("date")]
    in_force = next((e for e in reversed(dated) if _day(e["date"]) <= day), None)
    shown = []
    for item in editions:
        start = _day(item["start"]) if item.get("start") else None
        plan = edition(item["estimates"], item.get("schedule"), start)
        later = next((e["date"] for e in dated if item.get("date") and e["date"] > item["date"]), None)
        entry = {"sha256": item["sha256"], "title": item["title"], "date": item.get("date"),
                 'estimate_sha256': item.get('estimate_sha256'),
                 "estimate": item.get("estimate_title") or item["title"],
                 "until": (_day(later) - dt.timedelta(days=1)).isoformat() if later else None,
                 "schedule": item.get("schedule_title") or "", "start": item.get("start"),
                 "start_source": item.get("start_source"),
                 "schedule_sha256": item.get("schedule_sha256") or "",
                 "in_force": item is in_force, **plan}
        if item.get('estimate_composition'):
            entry['estimate_composition'] = item['estimate_composition']
        # The plan on the cut belongs to the edition in force: an older one would answer with a superseded plan.
        for line in entry["lines"]:
            line["planned"] = line["amount"] * done(line, day, start) if entry["in_force"] else None
            for part in line.get('material_parts') or []:
                part['source'].update(title=part['source'].get('title') or item.get('estimate_title') or item['title'],
                    sha256=part['source'].get('sha256') or item.get('estimate_sha256'),edition_date=item.get('date'))
            if line.get('operations'):
                line['operations']['group']['source'] = {
                    'source_kind': 'contract_estimate', 'title': item.get('estimate_title') or item['title'],
                    'sha256': item.get('estimate_sha256'), 'edition_date': item.get('date'),
                    'page': line['operations']['group'].get('page')}
                for part in line['operations']['parts'] + line['operations'].get('supplies', []):
                    part['source'].update(title=part['source'].get('title') or item.get('estimate_title') or item['title'],
                                          sha256=part['source'].get('sha256') or item.get('estimate_sha256'), edition_date=item.get('date'))
        entry["planned"] = sum(line["planned"] for line in entry["lines"]) if entry["in_force"] else None
        entry["overdue"] = sum(1 for line in entry["lines"] if line["overdue"])
        if (item.get('estimate_composition') or {}).get('state') == 'unknown':
            entry.update(total=None, planned=None, note=item['estimate_composition']['reason'])
        if entry["lines"]:
            first = start or min(_day(line["start"]) for line in entry["lines"])
            last = max(max(_day(line["finish"]) for line in entry["lines"]), first)
            entry["months"] = [{"month": end.isoformat()[:7], "planned": planned(plan, end, start)}
                               for end in _month_ends(first, last)]
        else:
            entry["months"] = []
        if not item.get("date"):
            entry["note"] = "Дата документа не прочитана: для плана на дату среза эта редакция не выбирается."
        shown.append(entry)
    daily = any(line.get("daily_plan") for entry in shown if entry["in_force"] for line in entry["lines"])
    return {"cut": cut, "assumption": DAILY_SPLIT if daily else EVEN_SPLIT, "editions": shown,
            "in_force": in_force["sha256"] if in_force else None,
            "note": "" if in_force else (
                f"На дату среза {_shown(day)} ни одна редакция с Расчётом ещё не действовала." if dated
                else "")}
