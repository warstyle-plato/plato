"""Управленческая сводка по проекту: стройка, деньги стройки, продажи.

Сводка собирается здесь один раз и раздаётся всем поверхностям: сообщению
в Telegram, PDF и странице. Своих расчётов у неё нет — она читает тех,
кто уже отвечает за каждое число:

* физическое выполнение — проценты работ из еженедельного ГПР-факта и
  точечных фактов страницы (`manager._baseline_status`), план — по датам
  утверждённого ГПР (`monitor._plan_progress`);
* бюджет месяца — план из план-факта БДДС против реестра платежей РСС
  (`developaid_monthly_budget`);
* общая информация — записи, введённые руками на странице проекта
  (`developaid_project_notes`);
* продажи — договоры контрактации, план финмодели по месяцам
  (`contracting.fm_plan_by_month`) и квартальный план банка.

Чего нет, то названо причиной: пустой блок не равен нулю.
"""

from __future__ import annotations

from developaid_reports_cache_events import after_source_write
import developaid_reports_timing as report_timing

import datetime
import copy
import sys
import html
import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import developaid_actuals as actuals
import developaid_admin_expenses as admin_expenses
import developaid_admin_expenses_cash as admin_cash
import developaid_credit_repayment as credit_repayment
import developaid_monitor as monitor
import developaid_funding_schedule as funding_schedule
import developaid_monitor_manager as manager
import developaid_monthly_budget as monthly_budget
import developaid_legal_cases as legal_cases
import developaid_project_notes as project_notes
import developaid_site_photos as site_photos
import developaid_report_charts as charts
import developaid_report_gantt as report_gantt
import developaid_report_schedule as report_schedule
from market_search import contracting, salesroom, sales_store, chessboard

PERIODS = {"week": "неделю", "month": "месяц"}
_PREVIOUS = {"week": "прошлую неделю", "month": "прошлый месяц"}
_GPR_UNCONFIRMED = 'Оценка учтённых работ не подтверждена для этого источника и даты среза.'


def _sold(amount: float | None) -> str:
    """«продано на 178,0 млн ₽» или «продаж не было» — вместо «— 0 ₽»."""
    if amount is None:
        return "продажи не посчитаны"
    return f"продано на {_rub(amount)}" if amount > 0.5 else "продаж не было"

_MONTHS = ("январь", "февраль", "март", "апрель", "май", "июнь", "июль",
           "август", "сентябрь", "октябрь", "ноябрь", "декабрь")


def _date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return datetime.date.fromisoformat(str(value)[:10])


def period_bounds(kind: str, end: Any) -> dict[str, datetime.date]:
    """Границы периода, который заканчивается днём ``end`` включительно.

    Неделя — семь дней по ``end``; месяц — календарный месяц, в котором
    лежит ``end`` (месячная сводка уходит первого числа за прошлый месяц).
    """
    if kind not in PERIODS:
        raise ValueError(f"неизвестный период сводки: {kind!r}")
    last = _date(end)
    first = (last - datetime.timedelta(days=6) if kind == "week"
             else last.replace(day=1))
    return {"start": first, "end": last,
            "before": first - datetime.timedelta(days=1)}


def previous_bounds(kind: str, bounds: dict[str, datetime.date]) -> dict[str, datetime.date]:
    """Предыдущий период той же длины — для «неделя к неделе», «месяц к месяцу»."""
    return period_bounds(kind, bounds["before"])


def _missing(reason: str) -> dict[str, Any]:
    return {"state": "missing", "reason": reason}


# --------------------------------------------------------------------------
# Стройка: физическое выполнение по ГПР
# --------------------------------------------------------------------------

def _weighted(items: list[tuple[float, float]]) -> float | None:
    total = sum(weight for weight, _ in items)
    if total <= 0:
        return None
    return sum(weight * value for weight, value in items) / total


def _snapshot_day(project: str, upto: datetime.date) -> str:
    statuses = manager._baseline_status(project, upto.isoformat())
    return max((row["progress_date"] for row in statuses.values()
                if row.get("progress") is not None and row.get("progress_origin") == "weekly_gpr"
                and row.get("progress_date")), default="")


def _physical_notes(block: dict[str, Any]) -> list[str]:
    """Откуда проценты и чего не хватает — одни слова для сообщения и PDF."""
    source = block.get("source") or {}
    out = [f"Проценты — {source.get('label') or 'из графика работ'}: то же, что "
           "показывает Монитор на эту дату."]
    if not block.get("fact_snapshot"):
        out.append(("Однозначный недельный ГПР-факт для текущего выполнения не используется: "
                    if source.get("weekly_present") else
                    "Недельный ГПР-факт с процентами в Монитор не загружали: ") +
                   "выполнение показано по указанным датированным источникам.")
    elif not block.get("fresh"):
        out.append(f"За этот период новый график с процентами не загружали, "
                   f"последний — от {_day(block['fact_snapshot'])}.")
    if block.get('delta') is None:
        out.append("Прирост за период посчитать не из чего: на начало "
                   "периода не было ни одного графика с процентами выполнения.")
    if source.get("packages"):
        out.append(_packages_note(source["packages"]))
    return out


def _packages_note(packages: dict[str, Any]) -> str:
    """Как укрупнённый ГПР по пакетам лёг на работы — одной фразой.

    Списки несопоставленных пакетов — в сообщении Монитора при загрузке, не в
    сводке (владелец, 30.10.2026: «не надо лишнее грузить в сводку»)."""
    on = f" (факт на {_day(packages['fact_day'])})" if packages.get("fact_day") else ""
    return (f"График загружен по пакетам работ{on}: процент пакета поставлен его работам, "
            f"это укрупнённая оценка. С работами утверждённого ГПР сопоставлено пакетов: "
            f"{packages.get('matched_packages', 0)} из {packages.get('packages', 0)}.")


def _gpr_source(project: str, end: datetime.date, statuses: dict[str, dict]) -> dict[str, Any]:
    """Name the exact canonical readings used, not newer source filenames."""
    used = [row for row in statuses.values() if row.get("progress") is not None
            and row.get("progress_date") and row["progress_date"] <= end.isoformat()]
    def latest(origin):
        return max((row["progress_date"] for row in used if row.get("progress_origin") == origin), default="")
    baseline_day, fact_day, manual_day = latest("approved_gpr"), latest("weekly_gpr"), latest("manual")
    manual = sum(row.get("progress_origin") == "manual" for row in used)
    packages = None
    if fact_day:
        try:
            packages = (monitor.latest_schedule_fact(project, fact_day) or {}) \
                .get("packages")
        except Exception:  # noqa: BLE001 — нечитаемый снимок Монитор тоже пропускает
            packages = None
    label = (f"ГПР-факт{' по пакетам' if packages else ''} от {_day(fact_day)}" if fact_day else
             f"утверждённый ГПР от {_day(baseline_day)}" if baseline_day else "")
    if manual:
        label += ((" и " if label else "") + f"решения в Мониторе по {manual} "
                  f"{_plural(manual, 'работе', 'работам', 'работам')} (последнее — "
                  f"{_day(manual_day)})")
    return {"baseline": baseline_day or None, "fact": fact_day or None,
            "manual_works": manual, "manual_last": manual_day or None,
            "weekly_present": monitor._latest(project, "schedule_fact", ".xlsx", end.isoformat()) is not None,
            "day": max(filter(None, [fact_day, manual_day, baseline_day]),
                       default=""),
            "label": label or "нет датированных процентов на выбранную дату", "packages": packages}


def _dated(baseline: dict[str, Any]) -> list[tuple[str, dict[str, Any], float]]:
    """Работы утверждённого ГПР с датами: (id, работа, вес по длительности)."""
    out = []
    for work in baseline.get("works") or []:
        start, finish = work.get("start"), work.get("finish")
        tid = str(work.get("id") or work.get("wbs") or "").strip()
        if tid and start and finish:
            out.append((tid, work, float(max(1, (finish - start).days))))
    return out


def _progress(works: list[tuple[str, dict[str, Any], float]],
              statuses: dict[str, dict[str, Any]], day: datetime.date) -> dict[str, Any]:
    """Факт и план на день по работам, у которых процент известен."""
    fact, plan, unknown = [], [], 0
    objects: dict[str, dict[str, list[tuple[float, float]]]] = {}
    sections: dict[str, dict[str, list[tuple[float, float]]]] = {}
    each: dict[str, dict[str, Any]] = {}
    for tid, work, weight in works:
        progress = (statuses.get(tid) or {}).get("progress")
        if progress is None:
            unknown += 1
            continue
        planned = monitor._plan_progress(work["start"], work["finish"], day)
        fact.append((weight, progress))
        plan.append((weight, planned))
        each[tid] = {"plan": planned, "fact": progress}
        for groups, key in ((objects, "object"), (sections, "section")):
            group = groups.setdefault(str(work.get(key) or "").strip()
                                      or "Без названия", {"plan": [], "fact": []})
            group["plan"].append((weight, planned))
            group["fact"].append((weight, progress))
    return {"fact": _weighted(fact), "plan": _weighted(plan), "works": len(fact),
            "unknown": unknown, "each": each,
            "objects": [{"object": name, "plan": _weighted(g["plan"]),
                         "fact": _weighted(g["fact"])} for name, g in sorted(objects.items())],
            "sections": {name: {"plan": _weighted(g["plan"]), "fact": _weighted(g["fact"]),
                                "weight": sum(w for w, _ in g["fact"])}
                         for name, g in sections.items()}}


def _breakdown(works: list[tuple[str, dict[str, Any], float]], now: dict[str, Any],
               before: dict[str, Any] | None) -> dict[str, Any]:
    """Разделы ГПР, самые отстающие работы и работы без прироста за период."""
    sections = []
    for name, item in now["sections"].items():
        earlier = ((before or {}).get("sections") or {}).get(name) or {}
        sections.append({"section": name, "plan": item["plan"], "fact": item["fact"],
                         "lag": item["fact"] - item["plan"],
                         "delta": (item["fact"] - earlier["fact"])
                         if earlier.get("fact") is not None else None,
                         "weight": item["weight"]})
    sections.sort(key=lambda row: -row["weight"])
    laggards, stalled = [], []
    for tid, work, _ in works:
        point = now["each"].get(tid)
        if not point:
            continue
        row = {"name": str(work.get("name") or tid), "object": str(work.get("object") or ""),
               "section": str(work.get("section") or ""), "plan": point["plan"],
               "fact": point["fact"], "lag": point["fact"] - point["plan"],
               "finish": work["finish"].isoformat()}
        if row["lag"] < -0.005:
            laggards.append(row)
        earlier = ((before or {}).get("each") or {}).get(tid)
        # Без прироста: работа идёт по плану (план вырос за период), не
        # закончена, а процент тот же, что на начало периода.
        if (earlier and point["fact"] < 0.999 and point["plan"] > earlier["plan"] + 1e-6
                and abs(point["fact"] - earlier["fact"]) < 1e-6):
            stalled.append(row)
    laggards.sort(key=lambda row: row["lag"])
    stalled.sort(key=lambda row: row["lag"])
    return {"sections": sections, "laggards": laggards[:8], "laggards_total": len(laggards),
            "stalled": stalled[:8], "stalled_total": len(stalled),
            "stalled_known": before is not None}


def _plan_curve(works: list[tuple[str, dict[str, Any], float]],
                days: list[datetime.date]) -> list[float | None]:
    return [_weighted([(w, monitor._plan_progress(work["start"], work["finish"], day))
                       for _, work, w in works]) for day in days]


@monitor.approved_schedule_read
def physical(project: str, kind: str, end: Any) -> dict[str, Any]:
    """Физическое выполнение: факт ГПР на конец и начало периода против плана.

    Процент работы — тот, что прораб ставит в ГПР-факте (или точечный факт со
    страницы). Общий процент — среднее по работам, взвешенное длительностью
    работы по утверждённому ГПР: стоимости у работы в ГПР нет. Отставание —
    факт минус план на ту же дату; его изменение за период — динамика.
    """
    bounds = period_bounds(kind, end)
    try:
        baseline = monitor._read_working_baseline_gpr(project, bounds['end'])
    except FileNotFoundError:
        return _missing("Не загружен утверждённый ГПР проекта.")
    statuses = manager._baseline_status(project, bounds["end"].isoformat())
    source = _gpr_source(project, bounds["end"], statuses)
    if monitor._working_baseline_state(project, bounds['end'].isoformat()).get('baseline_scope') == 'remaining_work':
        return {'state': 'not_aggregated', 'fact': None, 'plan': None, 'source': source,
                'reason': 'Это план оставшихся работ. Без полной сопоставимой базы общий процент готовности проекта не рассчитан.'}
    now_day = source["fact"]
    works = _dated(baseline)
    now = _progress(works, statuses, bounds["end"])
    if not now["works"]:
        return _missing(f"В графике ({source['label']}) нет процентов выполнения "
                        "ни у одной работы.")
    before_day = _snapshot_day(project, bounds["before"])
    before = (_progress(works, manager._baseline_status(project, bounds["before"].isoformat()),
                        bounds["before"]) if before_day else None)
    lag = now["fact"] - now["plan"]
    lag_before = (before["fact"] - before["plan"]
                  if before and before["fact"] is not None else None)
    return {
        "state": "ok",
        # На какой день состояние графика: ГПР-факт или решение в Мониторе.
        "snapshot": source["day"],
        "fact_snapshot": now_day or None,
        "source": source,
        "snapshot_before": before_day or None,
        # Новый ГПР-факт за период не пришёл — прирост ноль не наблюдён,
        # а просто не измерен заново.
        "fresh": bool(now_day) and now_day >= bounds["start"].isoformat(),
        "plan": now["plan"],
        "fact": now["fact"],
        "lag": lag,
        "fact_before": before["fact"] if before else None,
        "plan_before": before["plan"] if before else None,
        "lag_before": lag_before,
        "delta": (now["fact"] - before["fact"]) if before else None,
        "works": now["works"],
        "works_unknown": now["unknown"],
        "objects": now["objects"],
        "breakdown": _breakdown(works, now, before),
        "series": _physical_series(project, works, bounds["end"]),
    }


def _physical_series(project: str, works: list[tuple[str, dict[str, Any], float]],
                     end: datetime.date) -> dict[str, Any]:
    """S-кривая: план по утверждённому ГПР помесячно и факт каждого ГПР-факта."""
    import developaid_schedule_gpr_forecast as gpr_forecast
    from collections import Counter
    counts = Counter(tid for tid, _, _ in works)
    history = gpr_forecast.history(project, end)
    # An ignored duplicate/unknown file is not a second measurement of an
    # older percentage. Only real dated weekly readings create curve points.
    days = sorted({day.isoformat() for tid, points in history.items() if counts.get(tid) == 1
                   for day, _progress_value, origin in points if origin == "weekly_gpr"})
    facts = []
    for day in days:
        moment = _date(day)
        point = _progress(works, manager._baseline_status(project, day), moment)
        facts.append({"day": day, "fact": point["fact"], "plan": point["plan"]})
    first = min(work["start"] for _, work, _ in works)
    last = max(work["finish"] for _, work, _ in works)
    months = []
    cursor = first.replace(day=1)
    while cursor <= last:
        months.append(cursor)
        cursor = (cursor.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
    months.append(last)
    return {"plan": [{"day": day.isoformat(), "plan": value}
                     for day, value in zip(months, _plan_curve(works, months))],
            "fact": facts}


# --------------------------------------------------------------------------
# Люди на площадке
# --------------------------------------------------------------------------

def _crew_rows(reports: list[dict[str, Any]], first: datetime.date,
               last: datetime.date) -> list[dict[str, Any]]:
    return [r for r in reports if first.isoformat() <= str(r.get("date") or "") <= last.isoformat()]


def _crew_stats(rows: list[dict[str, Any]]) -> dict[str, Any]:
    workers = [float((r.get("parsed") or {}).get("workers_total") or 0) for r in rows]
    itr = [float((r.get("parsed") or {}).get("itr_total") or 0) for r in rows]
    return {"days": len(rows),
            "workers_avg": sum(workers) / len(workers) if workers else None,
            "workers_max": max(workers) if workers else None,
            "itr_avg": sum(itr) / len(itr) if itr else None}


def _works_done(rows: list[dict[str, Any]], parties: list[str] | None = None
                ) -> list[dict[str, Any]]:
    """Работы за период из раздела «По работам» ежедневных отчётов бота.

    Строка приписана подрядчику тем же правилом и по тому же списку известных
    подрядчиков, что в карточке Монитора (`daily.attribute_works`,
    `daily.known_parties`). Одна и та же строка в разные дни — одна строка
    с числом дней: прораб пишет «Корпус 1 монолит» каждый день, повтор не
    новая работа.
    """
    import developaid_monitor_daily as daily
    import developaid_monitor_contract_links as contract_links

    groups: dict[str, dict[str, Any]] = {}
    for report_row in sorted(rows, key=lambda r: str(r.get("date") or "")):
        parsed = report_row.get("parsed") or {}
        for item in contract_links.attribute_work_items(parsed, list(parties or [])):
            line = str(item.get("line") or "")
            if item.get("named_inline"):
                # Имя подрядчика уже в колонке «Подрядчик» — в строке оно лишнее.
                line = daily._split_inline(line)[-1]
            line = " ".join(line.split()).strip(" ;.")
            if not line:
                continue
            name = item.get("contractor") or "подрядчик не назван"
            group = groups.setdefault(name, {"contractor": name, "lines": {}})
            entry = group["lines"].setdefault(line.lower(), {"line": line, "days": []})
            day = str(report_row.get("date") or "")
            if day not in entry["days"]:
                entry["days"].append(day)
    out = []
    for group in groups.values():
        lines = sorted(group["lines"].values(), key=lambda e: (-len(e["days"]), e["days"][0]))
        out.append({"contractor": group["contractor"], "lines": lines,
                    "days": len({d for e in lines for d in e["days"]})})
    out.sort(key=lambda g: (-g["days"], -len(g["lines"])))
    return out


def crew(project: str, kind: str, end: Any) -> dict[str, Any]:
    """Численность на площадке из ежедневных отчётов, которые приносит бот.

    Тот же разбор, что у карточки «Люди на площадке». День без отчёта —
    пропуск, а не ноль: средняя считается по дням, когда отчёт был.
    Плановой численности в ГПР нет — сравнение «план против факта» не
    выдумывается.
    """
    import developaid_monitor_daily as daily

    bounds = period_bounds(kind, end)
    reports = daily._load_reports(project)
    if not reports:
        return _missing("Ежедневные отчёты со стройки не приходили: чат стройки "
                        "не связан с ботом или отчётов ещё не было.")
    now = _crew_rows(reports, bounds["start"], bounds["end"])
    previous = previous_bounds(kind, bounds)
    before = _crew_rows(reports, previous["start"], previous["end"])
    last = max((str(r.get("date") or "") for r in reports
                if str(r.get("date") or "") <= bounds["end"].isoformat()), default="")
    contractors: dict[str, dict[str, float]] = {}
    for report_row in now:
        for item in (report_row.get("parsed") or {}).get("contractors") or []:
            block = contractors.setdefault(item.get("name") or "без имени",
                                           {"workers": 0.0, "itr": 0.0, "days": 0})
            block["workers"] += float(item.get("workers") or 0)
            block["itr"] += float(item.get("itr") or 0)
            block["days"] += 1
    by_contractor = sorted(
        ({"name": name, "workers_avg": b["workers"] / b["days"], "itr_avg": b["itr"] / b["days"],
          "days": b["days"]} for name, b in contractors.items()),
        key=lambda row: -row["workers_avg"])
    window = 31 if kind == "month" else 28
    days = [bounds["end"] - datetime.timedelta(days=n) for n in range(window - 1, -1, -1)]
    by_day = {str(r.get("date")): r for r in reports}
    series = [{"day": day.isoformat(),
               "workers": (float((by_day[day.isoformat()].get("parsed") or {})
                                 .get("workers_total") or 0)
                           if day.isoformat() in by_day else None)} for day in days]
    parties = daily.known_parties(project, bounds["end"])
    context = None
    reconciliation_warning = ""
    try:
        import developaid_monitor_contract_links as contract_links
        context = contract_links.prepare_report_context(project, now, bounds["start"], bounds["end"], parties)
        if context is not None:
            parties = context["parties"]
    except (ImportError, OSError, ValueError, KeyError):
        # The money/schedule report stays available if a new register cannot be
        # read. Do not expose exception paths or silently assert a legal link.
        reconciliation_warning = "Связи работ с договорами не удалось проверить. Откройте вкладку «Договоры и сверка» в Мониторе."
    works = _works_done(now, parties)
    if context is not None:
        works = contract_links.enrich_report_works(project, works, bounds["start"], bounds["end"], context=context)
    return {"state": "ok", "now": _crew_stats(now), "previous": _crew_stats(before),
            "period_days": (bounds["end"] - bounds["start"]).days + 1,
            "last_report": last or None, "by_contractor": by_contractor[:10],
            "series": series,
            "works": works, **({"contract_link_warning": reconciliation_warning} if reconciliation_warning else {})}


# --------------------------------------------------------------------------
# Деньги стройки: бюджет месяца
# --------------------------------------------------------------------------

def budget(project: str, kind: str, end: Any) -> dict[str, Any]:
    """План месяца из план-факта БДДС против оплат по РСС: стройка и коммерция.

    Месяц — тот, в котором кончается период. Карта строк и кодов РСС живёт в
    `developaid_monthly_budget`.
    """
    return monthly_budget.month_budget(project, period_bounds(kind, end)["end"])


# --------------------------------------------------------------------------
# Финансирование
# --------------------------------------------------------------------------

def _borrowed(source: Any) -> bool:
    return actuals.borrowed(source)


def _borrowed_rows(rss: Path, chapters: Any):
    """Платежи кредитом; с главами — только по этим главам РСС (их признак — Монитора)."""
    if not chapters:
        return lambda row: _borrowed(row.get("source"))
    import developaid_monitor_dashboard as dashboard

    inside = dashboard.payment_in_chapters(actuals.read_estimate(rss), chapters)
    return lambda row: _borrowed(row.get("source")) and inside(row)


def _sums(rows: list[dict[str, Any]], bounds: dict[str, datetime.date],
          keep) -> dict[str, Any]:
    """Accounted source sums; an unreadable selected row is never zero."""
    month_start = bounds["end"].replace(day=1)
    known_part = {"period": 0.0, "month": 0.0, "total": 0.0}
    known = dict.fromkeys(known_part, True)
    monthly, monthly_known, issues = {}, {}, []
    undated = False
    for row in rows:
        if actuals.payment_is_zero(row):
            continue
        day = row.get("date")
        if day is not None and day > bounds["end"]:
            continue
        scope = keep(row)
        if scope is False:
            continue
        amount = actuals.money_value(row.get("amount"))
        fields = (["scope"] if scope is None else []) + (["date"] if day is None else []) \
                 + (["amount"] if amount is None else [])
        targets = ["total"] + (["month"] if day is None or day >= month_start else []) \
                  + (["period"] if day is None or day >= bounds["start"] else [])
        if fields:
            for key in targets:
                known[key] = False
            issues.append({"source_row": row.get("source_row"), "fields": fields,
                           **actuals.payment_issue_context(row)})
        else:
            for key in targets:
                known_part[key] += amount
        if day is None:
            undated = True
        else:
            month = day.strftime("%Y-%m")
            monthly.setdefault(month, 0.0)
            monthly_known[month] = monthly_known.get(month, True) and not fields
            if not fields:
                monthly[month] += amount
    return {**{key: value if known[key] else None for key, value in known_part.items()},
            "state": "observed" if all(known.values()) else "incomplete",
            "known_fields": known, "known_part": known_part, "incomplete_rows": issues,
            "by_month": {month: amount if monthly_known[month] and not undated else None
                         for month, amount in monthly.items()},
            "by_month_known_part": monthly, "unallocated_undated_rows": undated,
            "observation_scope": "accounted_saved_payments", "payments_complete_through_cut": None}


def _payment_observation_note(observation: dict[str, Any]) -> str:
    if observation.get("state") != "incomplete":
        return ""
    from developaid_funding_reconciliation import payment_gap_note

    reason = payment_gap_note(observation.get('incomplete_rows') or [])
    return ("Выборка кредита не определена полностью. "
            + (reason or "Для части оплат не определены дата, сумма или вид расходов.") + " "
            "Известная часть учтённых оплат — " + _rub((observation.get("known_part") or {}).get("total"))
            + ". Это не полный итог выбранных расходов.")



def _payment_total_gap_note(observation: dict[str, Any]) -> str:
    """Explain an unknown saved payment total without replacing it with draws."""
    rows = observation.get("incomplete_rows") or []
    if not rows:
        payments = (observation.get("source_completeness") or {}).get("payments") or {}
        # An unclassified payment is retained under every possibly selected
        # chapter. It is one source row, not several independent omissions.
        unique = {}
        for chapter_rows in payments.values():
            for row in chapter_rows:
                key = (row.get("source_row"), tuple(sorted(row.get("fields") or [])))
                unique[key] = row
        rows = list(unique.values())
    if not rows:
        return ""
    from developaid_funding_reconciliation import payment_gap_note

    return "Полный итог оплат не определён. " + payment_gap_note(rows)


def _budget_missing_plan_note(block: dict[str, Any], line: dict[str, Any]) -> str:
    """A missing monthly plan is distinct from an unreadable or zero value."""
    try:
        month = _date(block['month']) if block.get('month') else None
    except (ValueError, TypeError):
        month = None
    label = _months_label(month.isoformat()) if month else 'выбранный месяц'
    if line.get('plan') == 0:
        return f'План за {label} равен нулю. Процент выполнения не определяется.'
    reason = str(block.get('reason') or '').strip()
    if (block.get('state') == 'partial' and not block.get('budget_file')
            and month and reason.startswith('Не загружен бюджет')
            and 'плана на месяц нет' in reason):
        return f'В загруженных бюджетах нет плана на {label}.'
    if reason:
        return reason
    return ('В загруженном бюджете нет плановой суммы для этого раздела.'
            if block.get('budget_file') else 'План на выбранный месяц не получен.')


def _monitor_view(project: str, end: datetime.date) -> dict[str, Any]:
    """Срез Монитора на конец периода — со всеми слоями, как на его странице."""
    import developaid_monitor_page  # noqa: F401 — ставит слои среза, как на странице

    return monitor.build(project, cut=end.isoformat(), upto=end.isoformat())


def _monitor_dashboard(project: str, end: datetime.date) -> dict[str, Any]:
    """Панель Монитора на конец периода: срок, финансирование — его расчётом."""
    return _monitor_view(project, end).get("dashboard") or {}


def _monitor_funding(project: str, end: datetime.date) -> dict[str, Any]:
    """Финансирование стройки так, как его считает панель Монитора."""
    return (_monitor_dashboard(project, end).get("funding")) or {
        "known": False, "reason": "панель Монитора не собрала финансирование"}


def _credit_parts(sales_project: str, data_dir: Path | None) -> tuple[list, Any]:
    kept = sales_store.load(data_dir or sales_store.default_dir(), sales_project)
    sources = kept.get("sources") or {}
    contracts = ((sources.get("contracting") or {}).get("data")) or {}
    credit = ((sources.get("credit") or {}).get("data")) or None
    return contracts.get("rows") or [], credit


def _commissioning(dashboard: dict[str, Any] | None) -> dict[str, str] | None:
    """Срок ввода для эскроу — утверждённый, из того же `schedule`, что блок «Срок».

    Владелец, 27.10.2026: «Откуда в сводке взят ввод этот? Ввод в сентябре
    2027» — решение «ввод — утверждённый, прогноз отдельно». Прогноз Монитора по
    темпу работ к эскроу не подставляется: он показан рядом своей строкой
    (`_forecast_shift`). Нет утверждённого срока — нет и ответа «к вводу».
    """
    block = schedule(dashboard or {})
    if block.get("state") != "ok" or not block.get("approved"):
        return None
    return {"date": str(block["approved"])[:10], "source": "утверждённый срок"}


def _forecast_shift(dashboard: dict[str, Any] | None,
                    commissioning: dict[str, str] | None) -> dict[str, Any] | None:
    """Прогноз Монитора, если он позже утверждённого ввода: дата и работа, которая тянет."""
    block = schedule(dashboard or {})
    if (block.get("state") != "ok" or not block.get("forecast") or not block.get("known")
            or block.get("estimate")):
        # A GPR estimate without the chain to the permit does not shift loans.
        return None
    date = str(block["forecast"])[:10]
    if commissioning and date <= commissioning["date"]:
        return None
    return {"date": date, "source": "прогноз Монитора", "driver": block.get("driver"),
            "approved": commissioning["date"] if commissioning else ""}


def _repaid_after(queue: dict[str, Any], block: dict[str, Any]) -> str:
    """Месяц раскрытия, если на следующем план финмодели гасит кредит из эскроу
    (ряд эскроу падает); иначе пусто — ряд накопленный и сравним дальше."""
    month = block.get("disclosure") if block.get("disclosure_known") else ""
    series = queue.get("escrow") or {}
    later = sorted(m for m in series if month and m > month)
    if not month or month not in series or not later:
        return ""
    return month if float(series[later[0]] or 0.0) < float(series[month] or 0.0) - 0.5 else ""


def _escrow(sales_project: str, data_dir: Path | None,
            commissioning: dict[str, str] | None = None,
            shift: dict[str, Any] | None = None) -> dict[str, Any]:
    if not str(sales_project or "").strip():
        return _missing("Проект не связан с отчётом о продажах — эскроу и план "
                        "кредита взять неоткуда.")
    rows, credit = _credit_parts(sales_project, data_dir)
    got = contracting.escrow_sufficiency({}, rows, credit,
                                         settle=commissioning["date"][:7] if commissioning else "")
    if got.get("missing"):
        return _missing("Эскроу: " + "; ".join(got["missing"]) + ".")
    # Владелец, 26.10.2026: «в блоке финансирование не хватает прогноза
    # достаточности эскроу на момент ввода». Тот же темп и тот же план, что у
    # ответа «к раскрытию», — на месяц ввода.
    for block, queue in zip(got.get("queues") or [], (credit or {}).get("queues") or []):
        at = (contracting.escrow_at(block, queue, commissioning["date"][:7])
              if commissioning else None)
        # Ввод позже раскрытия, на котором план гасит кредит из эскроу: план на
        # месяц ввода — уже остаток после погашения, с накопленным прогнозом
        # его не сравнить. План берётся на месяц раскрытия, до погашения.
        cut = _repaid_after(queue, block)
        if at and cut and at["month"] > cut:
            plan_escrow = contracting.plan_on(queue.get("escrow") or {}, cut)
            plan_pf = contracting.plan_on(queue.get("pf") or {}, cut)
            at.update(plan_at=cut, plan_escrow=plan_escrow, plan_pf=plan_pf,
                      plan_coverage=(plan_escrow / plan_pf) if plan_escrow is not None and plan_pf
                      else None,
                      keeping_coverage=(at["keeping_escrow"] / plan_pf) if plan_pf else None)
        block["at_commissioning"] = dict(at, **commissioning) if at else None
        # Второе число — к дате прогноза, если ввод по темпу работ уедет. План
        # кредита на ту дату уже гасит кредит из эскроу с утверждённого ввода,
        # поэтому кредит берётся остатком перед погашением (на раскрытие по
        # плану): до ввода гасить его нечем.
        # Ввод уехал — рассрочку гасят к новой дате: прогноз к ней же.
        keeping = (contracting.keeping_at(block, shift["date"][:7], settle=shift["date"][:7])
                   if shift else None)
        owed = block.get("plan_pf_at")
        block["at_forecast"] = ({"date": shift["date"], "source": shift["source"],
                                 "shifted": bool(shift.get("approved")),
                                 "keeping_escrow": keeping, "credit": owed,
                                 "credit_at": block.get("disclosure"),
                                 "keeping_coverage": keeping / owed if owed else None}
                                if keeping is not None else None)
    plan_escrow: dict[str, float] = {}
    plan_pf: dict[str, float] = {}
    for queue in (credit or {}).get("queues") or []:
        for month, value in (queue.get("escrow") or {}).items():
            plan_escrow[month] = plan_escrow.get(month, 0.0) + float(value or 0.0)
        for month, value in (queue.get("pf") or {}).items():
            plan_pf[month] = plan_pf.get(month, 0.0) + float(value or 0.0)
    return {"state": "ok", "queues": got.get("queues") or [],
            "partial_month": got.get("partial_month"),
            # Помесячно: план эскроу и остатка кредита (нарастающим, сумма
            # очередей) и поступления на эскроу по договорам.
            "plan_escrow": plan_escrow, "plan_pf": plan_pf,
            "actual_escrow": contracting.escrow_actual(rows)}


def _quarter_end(quarter: str) -> str:
    """«2026 Q3» → «2026-09»: месяц, на конец которого банк ставит остаток."""
    year, part = quarter.split(" Q")
    return f"{year}-{int(part) * 3:02d}"


def _bank_escrow(sales_project: str, data_dir: Path | None,
                 end: datetime.date) -> dict[str, Any]:
    """Эскроу против плана банка: на конец закрытого квартала и на сейчас.

    План — строка «…(утверждено по CF)» листа плана банка, нарастающим по
    кварталам; факт — поступления на эскроу по графикам договоров, тоже
    нарастающим. План финмодели (лист «КРЕДИТЫ») — другой документ, и под
    словом «план банка» он не показывается.
    """
    if not str(sales_project or "").strip():
        return _missing("Проект не связан с отчётом о продажах — плана банка нет.")
    kept = sales_store.load(data_dir or sales_store.default_dir(), sales_project)
    sources = kept.get("sources") or {}
    bank = ((sources.get("bank_plan") or {}).get("data")) or None
    if not bank:
        return _missing("План банка не загружен: в книге проекта нужен лист "
                        + " или ".join(f"«{name}»" for name in contracting.BANK_SHEETS) + ".")
    plan = contracting.bank_escrow_plan(bank)
    if not plan:
        return _missing(f"В плане банка (лист «{bank.get('sheet') or ''}») нет строки "
                        f"«{contracting.BANK_ESCROW_LABEL}».")
    contracts = ((sources.get("contracting") or {}).get("data")) or {}
    inflow = contracting.escrow_actual(contracts.get("rows") or [])
    month = end.strftime("%Y-%m")

    def accumulated(upto: str) -> float:
        return sum(value for key, value in inflow.items() if key <= upto)

    closed = [q for q in sorted(plan, key=_quarter_end) if _quarter_end(q) < month]
    current = next((q for q in sorted(plan, key=_quarter_end) if _quarter_end(q) >= month), None)
    out: dict[str, Any] = {"state": "ok", "sheet": bank.get("sheet") or "", "plan": plan}
    if closed:
        last = closed[-1]
        actual = accumulated(_quarter_end(last))
        out["closed"] = {"quarter": last, "plan": plan[last], "actual": actual,
                         "gap": actual - plan[last]}
    if current:
        out["current"] = {"quarter": current, "plan": plan[current],
                          "actual": accumulated(month), "measured_at": month}
    return out


def _quarter_of(month: str) -> str:
    """«2026-10» → «2026 Q4»."""
    return f"{int(month[:4])} Q{(int(month[5:7]) - 1) // 3 + 1}"


def _next_quarter(quarter: str) -> str:
    year, part = (int(piece) for piece in quarter.split(" Q"))
    return f"{year + part // 4} Q{part % 4 + 1}"


def _escrow_track(sales_project: str, data_dir: Path | None, end: datetime.date,
                  escrow: dict[str, Any], bank: dict[str, Any],
                  commissioning: dict[str, str] | None) -> dict[str, Any]:
    """Эскроу по кварталам: план банка, план финмодели, факт или прогноз.

    Владелец, 26.10.2026: «сравнивать с планом банка, а не только ФМ, и
    желательно оба сравнения — с прогнозом и планом до конца». Кварталы — от
    первого, где есть деньги, до квартала ввода или раскрытия эскроу. Прошедший
    квартал — факт (накоплено по графикам договоров на его конец), текущий и
    будущие — продолжение нынешнего темпа на конец квартала (`keeping_at`, тот
    же расчёт, что «к вводу»). Нет плана — «нет данных», а не ноль. Текст и
    документ читают эти строки, второго счёта нет.
    """
    if not str(sales_project or "").strip():
        return _missing("Проект не связан с отчётом о продажах — эскроу взять неоткуда.")
    rows, _credit = _credit_parts(sales_project, data_dir)
    inflow = contracting.escrow_actual(rows)
    bank_plan = (bank.get("plan") or {}) if bank.get("state") == "ok" else {}
    fm_plan = (escrow.get("plan_escrow") or {}) if escrow.get("state") == "ok" else {}
    queues = (escrow.get("queues") or []) if escrow.get("state") == "ok" else []
    # Темп и замер у всех очередей одни: поступления по договорам — по проекту.
    pace = queues[0] if queues else None
    now = end.strftime("%Y-%m")
    starts = ([q for q, value in bank_plan.items() if value]
              + [_quarter_of(m) for m, value in fm_plan.items() if value]
              + [_quarter_of(m) for m, value in inflow.items() if value and m <= now])
    if not starts:
        return _missing("Эскроу: нет ни плана банка, ни плана финмодели, ни поступлений "
                        "по договорам.")
    marks: dict[str, list[str]] = {}
    if commissioning:
        marks.setdefault(_quarter_of(commissioning["date"][:7]), []).append(
            f"ввод {_day(commissioning['date'])}")
    disclosure = next((q.get("disclosure") for q in queues
                       if q.get("disclosure_known") and q.get("disclosure")), "")
    if disclosure:
        marks.setdefault(_quarter_of(disclosure), []).append(
            f"раскрытие эскроу, {_months_label(disclosure)}")
    ends = list(marks) or (list(bank_plan) + [_quarter_of(m) for m in fm_plan])
    first = min(starts, key=_quarter_end)
    last = max(ends + [_quarter_of(now)], key=_quarter_end)

    def accumulated(upto: str) -> float:
        return sum(value for key, value in inflow.items() if key <= upto)

    # Провал ряда финмодели на раскрытии виден по самим числам: нет провала —
    # ряд остаётся накопленным и сравним с остальными до конца.
    cut = _fm_cut(escrow)
    step = _disclosure_step(escrow, cut) if cut else None
    out_rows = []
    quarter = first
    while _quarter_end(quarter) <= _quarter_end(last):
        month = _quarter_end(quarter)
        state = ("closed" if month < now else
                 "current" if quarter == _quarter_of(now) else "ahead")
        fact = (accumulated(month) if state == "closed" else
                accumulated(now) if state == "current" else None)
        forecast = contracting.keeping_at(pace, month) if pace and state != "closed" else None
        value = fact if state == "closed" else forecast
        planned_bank = bank_plan.get(quarter)
        # План финмодели после раскрытия — остаток после погашения кредита, а
        # факт, прогноз и план банка — накопленное: сравнивать их нельзя
        # (владелец, 27.10.2026, на провале 7,31 → 1,96 млрд: «по прогнозу ФМ
        # нет уточнения, что она тут гасит долг»). В квартале раскрытия план
        # финмодели берётся на месяц раскрытия, после него — «нет данных».
        fm_at = month if not cut or month <= cut else cut
        after = bool(cut) and month > cut
        planned_fm = (contracting.plan_on(fm_plan, fm_at)
                      if fm_plan and not (after and quarter != _quarter_of(cut)) else None)
        out_rows.append({
            "quarter": quarter, "month": month, "state": state,
            "bank": planned_bank, "fm": planned_fm, "fm_at": fm_at if after else "",
            "fact": fact, "forecast": forecast, "after_disclosure": after,
            "gap_bank": (value - planned_bank) if value is not None and planned_bank is not None else None,
            "gap_fm": ((value - planned_fm) if value is not None and planned_fm is not None
                       and not after else None),
            "marks": marks.get(quarter, [])})
        quarter = _next_quarter(quarter)
    return {"state": "ok", "rows": out_rows, "measured_at": now,
            "disclosure": step if cut else None,
            "pace": pace.get("pace") if pace else None,
            "pace_months": list(pace.get("pace_months") or []) if pace else [],
            **({key: pace.get(key) for key in ("settle", "owed", "sales_pace", "paid_now",
                                                "data_month")} if pace else {}),
            "bank_known": bool(bank_plan), "fm_known": bool(fm_plan),
            "bank_reason": "" if bank_plan else (bank.get("reason") or ""),
            "fm_reason": "" if fm_plan else (escrow.get("reason") or "")}


def funding(project: str, kind: str, end: Any, sales_project: str = "",
            data_dir: Path | None = None,
            dashboard: dict[str, Any] | None = None) -> dict[str, Any]:
    """Финансирование: лимит банка и дефицит, выборка кредита, проценты, эскроу.

    Выборка — платежи РСС из заёмных средств (кредит банк перечисляет сразу
    подрядчикам); комиссии и услуги банка — статья 3.5 РСС «Услуги банка» (это
    не проценты по кредиту: владелец, 02.11.2026). Лимит, остаток и
    дефицит — тот же расчёт, что в карточке финансирования Монитора. Эскроу и
    план кредита — из отчёта о продажах (лист «КРЕДИТЫ» финмодели).
    """
    bounds = period_bounds(kind, end)
    rss = monitor._latest(project, "estimate", ".xlsx", bounds["end"].isoformat())
    if rss is None:
        return _missing("Не загружен ни один отчёт РСС с реестром платежей "
                        f"на {bounds['end']:%d.%m.%Y}.")
    payments = actuals.read_payments(rss, include_incomplete=True, include_cell_metadata=True)["rows"]
    previous = previous_bounds(kind, bounds)
    if dashboard is not None:
        limit = dashboard.get("funding") or {
            "known": False, "reason": dashboard.get("error")
            or "панель Монитора не собрала финансирование"}
    else:
        try:
            limit = _monitor_funding(project, bounds["end"])
        except Exception as exc:  # noqa: BLE001 — причина уходит в сводку
            limit = {"known": False, "reason": f"{type(exc).__name__}: {exc}"}
    if not limit.get("known") and not limit.get("source_dates"):
        import developaid_monitor_dashboard as funding_dashboard

        limit = {**limit, "source_dates": funding_dashboard._funding_source_dates(
            project, rss, bounds["end"])}
    if not limit.get('known') and not limit.get('bank_observations'):
        import developaid_monitor_dashboard as funding_dashboard
        try:
            limit = {**limit, 'bank_observations': funding_dashboard._rss_bank_observations(rss, bounds['end'])}
        except Exception as exc:
            limit = {**limit, 'bank_observations': {'reason': type(exc).__name__+': '+str(exc)}}
    # Выборка — по тем же главам РСС, что лимит Монитора (владелец,
    # 22.10.2026: «лимит 4,64, выбрано 4,80, остаток 1,00 — так не
    # сходится»). Лимит не посчитан — все главы, как раньше.
    keep = _borrowed_rows(rss, limit.get("chapters") if limit.get("known") else None)
    draws = _sums(payments, bounds, keep)
    out: dict[str, Any] = {
        "state": "ok", "rss": rss.stem,
        "draws": draws,
        "draws_previous": _sums(payments, previous, keep)["period"],
        "draws_monthly": draws["by_month"],
        "draws_monthly_known_part": draws["by_month_known_part"],
        "interest": _sums(payments, bounds, lambda row: monthly_budget._under(
            str(row.get("estimate_code") or "").rstrip("."), "3.5")),
        "limit": limit,
    }
    commissioning = _commissioning(dashboard)
    shift = _forecast_shift(dashboard, commissioning)
    out["commissioning_shift"] = shift
    out["escrow"] = _escrow(sales_project, data_dir, commissioning, shift)
    out["escrow_bank"] = _bank_escrow(sales_project, data_dir, bounds["end"])
    out["escrow_track"] = _escrow_track(sales_project, data_dir, bounds["end"], out["escrow"],
                                        out["escrow_bank"], commissioning)
    escrow = out["escrow"]
    if escrow.get("state") == "ok":
        month = bounds["end"].strftime("%Y-%m")
        actual = escrow.get("actual_escrow") or {}
        escrow["inflow_month"] = actual.get(month)
        escrow["inflow_total"] = sum(v for m, v in actual.items() if m <= month)
    return out


# --------------------------------------------------------------------------
# Продажи
# --------------------------------------------------------------------------

def _signed(row: dict[str, Any]) -> datetime.date | None:
    try:
        return _date(row["signed"]) if row.get("signed") else None
    except ValueError:
        return None


def _fact(rows: list[dict[str, Any]]) -> dict[str, Any]:
    totals = contracting._totals(rows)
    flats = contracting._totals(
        [row for row in rows
         if contracting.product_name(row["product"]) == "Квартира"])
    # Метры — только у товаров, которые продаются метром (квартиры, помещения).
    # Машиноместа и кладовые продаются штукой: их деньги в сумме, а метры в
    # «площади» смешали бы паркинг с жильём, и общая строка не сходилась бы ни
    # с одним планом (финансист, 21.10.2026: «сумма учитывает машиноместа, а
    # площадь машиномест не учитывается»). Штуки названы рядом.
    measured = [row for row in rows if contracting.product_measure(
        contracting.product_name(row["product"])) == "area"]
    pieces: dict[str, float] = {}
    for row in rows:
        name = contracting.product_name(row["product"])
        if contracting.product_measure(name) == "units":
            pieces[name] = pieces.get(name, 0.0) + float(row.get("units") or 1.0)
    return {"contracts": int(totals["contracts"]), "units": totals["units"],
            "area": sum(float(row["area"] or 0.0) for row in measured),
            "amount": totals["amount"],
            # Сколько по этим договорам уже на эскроу: сумма договоров и деньги
            # на счёте расходятся на рассрочку (владелец, 27.10.2026: «Обе
            # цифры важны»).
            "escrow": totals["escrow"],
            "area_unknown": sum(1 for row in measured if not row["area"]),
            "pieces": pieces,
            # Цена — по квартирам: банк и финмодель называют её так же, а
            # общая цена метра смешала бы паркинг с жильём.
            "price_flats": flats["price_per_sqm"] or None}


def sales(sales_project: str, kind: str, end: Any,
          data_dir: Path | None = None) -> dict[str, Any]:
    """Продажи за период и с начала квартала против плана ФМ и банка."""
    if not str(sales_project or "").strip():
        return _missing("Проект не связан с отчётом о продажах: выберите его "
                        "на странице «Сводка руководству».")
    bounds = period_bounds(kind, end)
    kept = sales_store.load(data_dir or sales_store.default_dir(), sales_project)
    sources = kept.get("sources") or {}

    def part(name: str) -> Any:
        return ((sources.get(name) or {}).get("data")) or None

    contracts = part("contracting")
    if not contracts:
        return _missing(f"В отчёте о продажах проекта «{sales_project}» "
                        "не загружена контрактация.")
    rows = contracts.get("rows") or []
    dated = [(row, _signed(row)) for row in rows]
    undated = sum(1 for _, day in dated if day is None)

    def between(first: datetime.date, last: datetime.date | None = None) -> list[dict[str, Any]]:
        last = last or bounds["end"]
        return [row for row, day in dated
                if day is not None and first <= day <= last]

    previous = previous_bounds(kind, bounds)

    month_start = bounds["end"].replace(day=1)
    quarter_start = month_start.replace(month=(month_start.month - 1) // 3 * 3 + 1)
    month_key = month_start.strftime("%Y-%m")
    quarter = contracting.quarter_of(month_key)

    fm = contracting.fm_plan_by_month(part("fm_plan"))
    fm_month = fm.get(month_key)
    fm_quarter_months = [values for month, values in fm.items()
                         if contracting.quarter_of(month) == quarter]
    fm_quarter = ({"amount": sum(v["amount"] for v in fm_quarter_months),
                   "area": sum(v["area"] for v in fm_quarter_months)}
                  if fm_quarter_months else None)

    bank = part("bank_plan") or {}
    bank_quarter = None
    bank_reason = ""
    # Ряд «факт против планов» нарастающим итогом — тот же, что рисует отчёт
    # о продажах: один счёт кварталов и остатка банка на дату его плана.
    summary = contracting.summarise(contracts, part("ledger") or {})
    comparison = contracting.plan_comparison(
        dict(summary, fm_plan=part("fm_plan"), bank_plan=bank or None))
    opening = comparison.get("bank_opening") or {}
    if not bank:
        bank_reason = "План банка не загружен."
    elif quarter in (bank.get("gross_by_quarter") or {}):
        if opening.get("quarter") == quarter:
            bank_reason = ("В первом квартале плана банка лежат продажи с начала "
                           "проекта — с кварталом его сравнивать нельзя.")
        else:
            bank_quarter = {
                "amount": float(bank["gross_by_quarter"][quarter]),
                "area": (bank.get("area_by_quarter") or {}).get(quarter),
                "price": (bank.get("price_by_quarter") or {}).get(quarter)}
    else:
        bank_reason = f"В плане банка нет квартала {quarter}."

    uploaded = (sources.get("contracting") or {}).get("at") or ""
    return {
        "state": "ok",
        "project": kept.get("project") or sales_project,
        "uploaded": uploaded or None,
        # Договоры, подписанные после загрузки контрактации, сводке не видны.
        "stale": bool(uploaded) and uploaded[:10] < bounds["end"].isoformat(),
        "undated": undated,
        "period": _fact(between(bounds["start"])),
        "previous": _fact(between(previous["start"], previous["end"])),
        "products": _by_product(between(bounds["start"]), between(datetime.date(1900, 1, 1)),
                                part("fm_plan"), quarter),
        # Последние 12 месяцев с начала продаж; пустой месяц — нулём, средние
        # с начала продаж — нарастающим итогом от первого договора.
        "pace": contracting.pace_since_start(summary.get("dynamics") or [], month_key)[-12:],
        "payments": [{"name": item["name"], "count": item["count"], "amount": item["amount"],
                      "area": item["area"]} for item in summary.get("by_payment") or []],
        "pool": _pool(contracting.pool_progress(summary, rows, part("fm_plan"), part("pool"))),
        "chessboard": chessboard.overlay(part("chessboard"), rows, bounds["end"].isoformat(), contracts.get("coverage")),
        "series": [{"label": q["label"],
                    "fact": q.get("fact_amount_cum"), "fm": q.get("fm_amount_cum"),
                    "bank": q.get("bank_amount_cum"),
                    "fact_area": q.get("fact_area_cum"), "fm_area": q.get("fm_area_cum"),
                    "bank_area": q.get("bank_area_cum"), "partial": q.get("partial")}
                   for q in comparison.get("quarters") or []],
        "month": {"key": month_key, "fact": _fact(between(month_start)),
                  "fm": fm_month},
        # Помесячный план продаж финмодели — для продаж после ввода в погашении НКЛ.
        "fm_by_month": {m: v["amount"] for m, v in sorted(fm.items()) if v.get("amount")},
        "quarter": {"key": quarter, "fact": _fact(between(quarter_start)),
                    "fm": fm_quarter, "bank": bank_quarter,
                    "bank_reason": bank_reason or None,
                    "edge": _edge(between(quarter_start - datetime.timedelta(days=EDGE_DAYS),
                                          quarter_start - datetime.timedelta(days=1)))},
        # Подписано в месяце против «зарегистрировано в месяце» из отчёта отдела
        # продаж и объяснение разницы — тот же расчёт, что в кабинете.
        "registered": salesroom.registration_check(part("salesroom"), rows, month_key,
                                                   bounds["end"].isoformat(),
                                                   (sources.get("contracting") or {}).get("at")),
        # Воронка из ежедневных отчётов отдела продаж (чат: бот или выгрузка).
        "funnel": salesroom.funnel(part("salesroom"), bounds["start"].isoformat(),
                                   bounds["end"].isoformat()),
        # Звонки → встречи → новые брони → договоры, по отделу и менеджерам —
        # тот же расчёт, что в отчёте о продажах кабинета.
        "pipeline": salesroom.sales_funnel(part("salesroom"), rows,
                                           bounds["start"].isoformat(),
                                           bounds["end"].isoformat()),
        # Брони из того же отчёта против договоров контрактации.
        "booking_warning": salesroom.booking_coverage(part("salesroom"), bounds["end"].isoformat()),
        "bookings": salesroom.booking_outcomes(part("salesroom"), rows, uploaded or None,
                                               bounds["start"].isoformat(),
                                               bounds["end"].isoformat()),
    }


def _edge(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Договоры последних дней прошлого квартала — их отдел продаж может
    посчитать в этом квартале по дате регистрации."""
    if not rows:
        return None
    fact = _fact(rows)
    return {"contracts": fact["contracts"], "amount": fact["amount"],
            "days": sorted({str(row["signed"]) for row in rows})}


def _by_product(period: list[dict[str, Any]], total: list[dict[str, Any]],
                fm: dict[str, Any] | None, quarter: str) -> list[dict[str, Any]]:
    """По типам (как их называет отчёт о продажах): период, с начала, план ФМ квартала."""
    out: dict[str, dict[str, Any]] = {}
    for scope, rows in (("period", period), ("total", total)):
        for row in rows:
            name = contracting.product_name(row["product"])
            item = out.setdefault(name, {"product": name,
                                         "measure": contracting.product_measure(name)})
            block = item.setdefault(scope, {"units": 0.0, "area": 0.0, "amount": 0.0})
            block["units"] += float(row.get("units") or 0.0)
            block["area"] += float(row.get("area") or 0.0)
            block["amount"] += float(row.get("amount") or 0.0)
    plans = (fm or {}).get("plan") or {}
    for name, item in out.items():
        for scope in ("period", "total"):
            block = item.setdefault(scope, {"units": 0.0, "area": 0.0, "amount": 0.0})
            divisor = block["units"] if item["measure"] == "units" else block["area"]
            block["price"] = block["amount"] / divisor if divisor else None
        months = [v for m, v in (plans.get(name) or {}).items()
                  if contracting.quarter_of(m) == quarter]
        item["fm_quarter"] = ({"amount": sum(float(v.get("amount") or 0.0) for v in months),
                               "area": sum(float(v.get("area") or 0.0) for v in months),
                               "units": sum(float(v.get("units") or 0.0) for v in months)}
                              if months else None)
    return sorted(out.values(), key=lambda item: -item["total"]["amount"])


def _pool(got: dict[str, Any]) -> dict[str, Any]:
    """Остаток нераспроданного по продуктам — из счёта отчёта о продажах."""
    products = [{"product": p["product"], "sold_units": p["sold_units"],
                 "pool_units": p["pool_units"], "sold_area": p["sold_area"],
                 "pool_area": p["pool_area"], "area_share": p["area_share"]}
                for p in got.get("products") or [] if p.get("pool_area") or p.get("pool_units")]
    return {"products": products, "total": got.get("total") or {},
            "missing": got.get("missing") or []}


# --------------------------------------------------------------------------
# Сводка целиком
# --------------------------------------------------------------------------

def schedule(dashboard: dict[str, Any]) -> dict[str, Any]:
    """Срок ввода: утверждённый и прогноз Монитора по темпу (его расчёт)."""
    if dashboard.get("error"):
        return _missing(f"Прогноз срока не посчитан: {dashboard['error']}")
    block = dashboard.get("schedule") or {}
    qualified = block.get("qualified_rnv")
    if qualified is not None:
        return {"state": "ok", "approved": qualified.get("approved"),
                "forecast": qualified.get("forecast"),
                # An estimate from the GPR is shown with its caveat; only a
                # confirmed forecast moves financing (see _forecast_shift).
                "known": qualified.get("state") in {"complete", "estimate"},
                "estimate": qualified.get("state") == "estimate",
                "source": "; ".join(qualified.get("reasons") or []) or "PM-сеть",
                "delay_days": qualified.get("delay_days") if qualified.get("state") in {"complete", "estimate"} else None,
                "qualification": qualified, "stalled": list(block.get("stalled") or []),
                "driver": block.get("driver")}
    if not block.get("approved_finish") and not block.get("forecast_finish"):
        return _missing("Прогноз срока не посчитан: нет утверждённого срока и прогноза.")
    return {"state": "ok", "approved": block.get("approved_finish"),
            "forecast": block.get("forecast_finish"),
            "known": block.get("forecast_known", True),
            "source": block.get("forecast_source") or "",
            "delay_days": block.get("rnv_delay_days"),
            "stalled": list(block.get("stalled") or []),
            "driver": block.get("driver")}


def _driver_words(driver: dict[str, Any] | None) -> str:
    """«срок тянет работа «Фасады» (корпус 2): принято 12 % объёма, по нынешнему
    темпу закончится 15.12.2028 вместо 31.05.2027»."""
    if not driver or not driver.get("name"):
        return ""
    text = f"срок тянет работа «{driver['name']}»"
    # Статья сметы рядом: процент принятого считается по ней, и неверная
    # привязка работы к статье видна сразу, а не после разбора.
    where = [str(driver["object"])] if driver.get("object") else []
    codes = [str(code) for code in driver.get("rss_codes") or [] if code]
    if codes:
        where.append(f"статья сметы {', '.join(codes)}")
    if where:
        text += f" ({'; '.join(where)})"
    facts = []
    if driver.get("progress") is not None:
        facts.append(f"принято {float(driver['progress']) * 100:.0f} % объёма")
    if driver.get("forecast_finish") and driver.get("plan_finish"):
        facts.append(f"по нынешнему темпу закончится {_day(driver['forecast_finish'])} "
                     f"вместо {_day(driver['plan_finish'])} по плану")
    return text + (": " + ", ".join(facts) if facts else "")


def _stalled_words(block: dict[str, Any]) -> str:
    """The same source-aware risk sentence in the conclusion and its details."""
    return report_schedule.stalled_text(block.get("stalled") or [],
                                       (block.get("qualification") or {}).get("basis"))


def gantt(view: dict[str, Any], dashboard: dict[str, Any]) -> dict[str, Any]:
    """Сроки работ по корпусам — из дерева графика Монитора (`report_gantt`)."""
    if dashboard.get("error"):
        return _missing(f"Монитор не собрал срез: {dashboard['error']}")
    schedule_view = view.get("schedule") or {}
    result = report_gantt.model(schedule_view.get("management") or [])
    result['calendar'] = report_gantt.calendar(schedule_view, view.get('cut'))
    if 'work_forecast' in schedule_view:
        result['work_forecast'] = result['calendar']['work_forecast']
        result['approved_plan'] = copy.deepcopy(schedule_view.get('approved_plan'))
        result['work_forecast_groups'] = copy.deepcopy(schedule_view.get('display_groups'))
    result["dependency_timeline"] = schedule_view.get("dependency_timeline")
    result["corpus_gpr"] = schedule_view.get("corpus_gpr")
    result["work_fact"] = schedule_view.get("work_fact")
    result["readiness"] = schedule_view.get("readiness")
    result['source_format'] = schedule_view.get('source_format') or ''
    if 'work_forecast_applicable' in schedule_view:
        result['work_forecast_applicable'] = schedule_view['work_forecast_applicable']
    result['approved_plan'] = schedule_view.get('approved_plan')
    if (isinstance(result['readiness'], dict) and result['calendar'].get('readiness_forecast_invalid')
            and isinstance(result['readiness'].get('project'), dict)):
        # A broken display membership must not leave its global calendar date
        # qualified in the cover/readiness. Physical facts and weights remain.
        result['readiness'] = copy.deepcopy(result['readiness'])
        result['readiness']['project']['forecast'] = {}
    result["version_comparison"] = {"state": "not_calculated"}
    result["source"] = {"basis": schedule_view.get("basis"),
                        "fact": schedule_view.get("fact_source"),
                        "forecast": schedule_view.get("forecast_method")}
    return result


_SCENARIOS = ("pace", "fm")


def _fm_cut(escrow: dict[str, Any]) -> str:
    """Месяц раскрытия, после которого ряд эскроу финмодели уже гасит кредит.

    Провал ряда виден по самим числам: нет провала — ряд накопленный до конца,
    и месяц не нужен. Один ответ для «Эскроу по кварталам» и «Погашения кредитов».
    """
    queues = (escrow.get("queues") or []) if escrow.get("state") == "ok" else []
    disclosure = next((q.get("disclosure") for q in queues
                       if q.get("disclosure_known") and q.get("disclosure")), "")
    step = _disclosure_step(escrow, disclosure)
    return disclosure if step and step["released"] > 0.5 else ""


def credit_fm_plan(funding_block: dict[str, Any]) -> dict[str, Any] | None:
    """Эскроу по плану финмодели для расчёта процентов: ряд и месяц раскрытия.

    Тот же ряд, что колонка «План финмодели» в «Эскроу по кварталам»; нет ряда —
    ``None``, и проценты по плану финмодели не считаются.
    """
    escrow = (funding_block or {}).get("escrow") or {}
    series = (escrow.get("plan_escrow") or {}) if escrow.get("state") == "ok" else {}
    if not series:
        return None
    return {"series": series, "cut": _fm_cut(escrow)}


def _fm_escrow_at(plan: dict[str, Any] | None, month: str) -> float | None:
    if not plan:
        return None
    cut = plan.get("cut") or ""
    return contracting.plan_on(plan["series"], min(month, cut) if cut else month)


def _loan_interest(item: dict[str, Any] | None) -> float:
    """Проценты, отложенные проценты с процентами на них и плата за лимит одной НКЛ."""
    item = item or {}
    return sum(float(item.get(part) or 0.0)
               for part in ("interest", "deferred", "interest_on_deferred", "fee"))


def _interest_by_date(run: dict[str, Any] | None, dates: list[str], first: str,
                      scale: float) -> dict[str, dict[str, float]] | None:
    """Проценты и плата к оплате по датам погашения основного долга.

    Всё, что банк берёт между двумя датами графика (ежемесячные проценты, плата
    за лимит, накопленное за отсрочку), относится к ближайшей следующей дате;
    после последней — к последней. ``scale`` — доля увеличения лимита к лимиту
    первой НКЛ: его проценты — как у неё, но начисленные с даты РСС (отложенное
    до неё — по выданному раньше, увеличения тогда не было).
    """
    if not run or run.get("state") != "ok":
        return None
    out = {day: {"base": 0.0, "extra": 0.0} for day in dates}
    opening = float((run.get("opening_deferred") or {}).get(first) or 0.0)
    for row in run["base"]["rows"]:
        if row.get("interest_and_fees") is None:
            return None
        day = next((d for d in dates if row["date"] <= d), dates[-1])
        out[day]["base"] += row["interest_and_fees"]
        item = (row.get("loans") or {}).get(first) or {}
        past = min(opening, float(item.get("deferred") or 0.0)
                   + float(item.get("interest_on_deferred") or 0.0))
        opening -= past
        out[day]["extra"] += (_loan_interest(item) - past) * scale
    return out


def _own_money(rows: list[dict[str, Any]], key: str, with_extra: bool = True) -> None:
    """Свои деньги нарастающим итогом: остаток эскроу переходит на следующий
    платёж, внесённое своё в недостаток следующих дат уже не входит."""
    paid = own = 0.0
    tag = key if with_extra else key + "_base"
    for row in rows:
        interest = row["interest"][key] if with_extra else row["interest_base"][key]
        escrow = row["money"][key]
        if escrow is None:
            for later in rows[rows.index(row):]:
                later["own"][tag] = later["left"][tag] = later["total"][tag] = None
            return
        # Процентов нет — долг и эскроу всё равно известны: недостаток считается
        # без процентов, и тексты это говорят (владелец, 27.10.2026: «Нет якобы
        # данных» при известных графиках НКЛ и эскроу).
        total = (row["principal"] if with_extra else row["principal_base"]) + (interest or 0.0)
        left = escrow - (paid - own)
        put = max(0.0, total - left)
        row["total"][tag], row["left"][tag], row["own"][tag] = total, left, put
        paid += total
        own += put


def credit_due(credit_block: dict[str, Any], funding_block: dict[str, Any],
               plan_block: dict[str, Any] | None = None,
               sales_block: dict[str, Any] | None = None) -> dict[str, Any]:
    """Когда возникают обязательства по НКЛ и хватит ли на них эскроу.

    Владелец, 27.10.2026: «Речь шла о простом расчёте: когда возникают
    обязательства и будет ли чем их покрыть с учётом процентов по прогнозам».
    Основной долг — прямо из графиков договоров: доля × полный лимит, без модели
    выборок; ожидаемое увеличение лимита («Потребность в допфинансировании
    банка» сводки) — по графику и на условиях первой НКЛ. Проценты — из прогноза
    раздела кредитов при двух эскроу: по нынешнему темпу (``credit_block``) и по
    плану финмодели (``plan_block`` — тот же расчёт с рядом эскроу финмодели).
    Эскроу по темпу — `contracting.keeping_at`, как «Эскроу по кварталам»; по
    плану — ряд финмодели до раскрытия. После ввода к эскроу прибавляются
    продажи (`_sales_after`): деньги за них приходят напрямую и идут на
    погашение (владелец, 28.10.2026: «продажи после РНВ почему-то не учтены…
    По ФМ точно план есть после ввода»). Своих денег — нарастающим итогом.
    """
    if (credit_block or {}).get("state") != "ok":
        return _missing((credit_block or {}).get("reason")
                        or "Погашение кредитов не посчитано.")
    preset = credit_repayment.PRESETS[credit_block.get("preset_id") or "kutuzov_city"]
    loans = preset["loans"]
    funding_ok = (funding_block or {}).get("state") == "ok"
    limit = ((funding_block or {}).get("limit") or {}) if funding_ok else {}
    reconciliation = limit.get('reconciliation')
    if reconciliation is None:
        reconciliation = (limit.get('own_money') or {}).get('reconciliation')
    has_reconciliation = reconciliation is not None
    reconciliation = reconciliation if isinstance(reconciliation, dict) else {}
    need = _approved_need(limit) if limit and not has_reconciliation else None
    from developaid_funding_reconciliation import number, calculation_values
    # The funding bridge owns the current additional need. An absent amount
    # cannot silently become the no-increase scenario or revive an old ladder.
    amount = (number(calculation_values(reconciliation).get('calculated_additional')) if has_reconciliation else
              number(need.get('deficit')) if need and _model_basis(limit) else None)
    extra_known = amount is not None and amount >= 0
    extra = amount if extra_known and amount > 0.5 else 0.0
    extra_note = ('Расчётная дополнительная потребность по учтённым оплатам; '
                  'её привлечение в банке на условиях первой НКЛ — допущение, не одобренный кредит. '
                  + str(reconciliation.get('source_scope_short_note') or '') if has_reconciliation else '')
    due: dict[str, dict[str, float]] = {}
    for loan in loans:
        for item in credit_repayment._schedule(loan, loan["limit"]):
            due.setdefault(item["date"], {})[loan["id"]] = item["amount"]
    if extra:
        for item in credit_repayment._schedule(loans[0], extra):
            due.setdefault(item["date"], {})["extra"] = item["amount"]
    dates = sorted(due)
    scale = extra / loans[0]["limit"]
    interest = {"pace": _interest_by_date(credit_block, dates, loans[0]["id"], scale),
                "fm": _interest_by_date(plan_block, dates, loans[0]["id"], scale)}

    escrow = (funding_block or {}).get("escrow") or {} if funding_ok else {}
    queues = (escrow.get("queues") or []) if escrow.get("state") == "ok" else []
    basis = queues[0] if queues else None
    plan = credit_fm_plan(funding_block or {})
    settle = (basis or {}).get("settle") or ""
    after = _sales_after(basis, plan, sales_block, settle)
    rows = []
    for day in dates:
        parts = due[day]
        base = sum(v for k, v in parts.items() if k != "extra")
        got = {key: (interest[key] or {}).get(day) if interest[key] else None
               for key in _SCENARIOS}
        rows.append({
            "date": day, "loans": parts, "principal": base + parts.get("extra", 0.0),
            "principal_base": base, "principal_extra": parts.get("extra", 0.0),
            "interest": {key: (got[key]["base"] + got[key]["extra"]) if got[key] else None
                         for key in _SCENARIOS},
            "interest_base": {key: got[key]["base"] if got[key] else None
                              for key in _SCENARIOS},
            "escrow": {"pace": contracting.keeping_at(basis, day[:7]) if basis else None,
                       "fm": _fm_escrow_at(plan, day[:7])},
            "after": {key: _sold_after(after[key], day[:7]) for key in _SCENARIOS},
            "before_disclosure": bool(settle) and day[:7] < settle,
            "total": {}, "left": {}, "own": {}})
        row = rows[-1]
        row["money"] = {key: (row["escrow"][key] + (row["after"][key] or 0.0))
                        if row["escrow"][key] is not None else None for key in _SCENARIOS}
    for key in _SCENARIOS:
        _own_money(rows, key)
        _own_money(rows, key, with_extra=False)

    def total(field: str, key: str) -> float | None:
        values = [row[field][key] for row in rows]
        return None if any(v is None for v in values) else sum(values)

    own = {tag: (None if any(row["own"].get(tag) is None for row in rows)
                 else sum(row["own"][tag] for row in rows))
           for tag in ("pace", "fm", "pace_base", "fm_base")}
    peak = max(rows, key=lambda row: row["own"].get("pace") or 0.0)
    drawn = ((funding_block or {}).get("draws") or {}).get("total") if funding_ok else None
    interest_reason = {key: _interest_gap(run) for key, run in
                       (("pace", credit_block), ("fm", plan_block)) if interest[key] is None}
    plan_reason = ""
    if interest["fm"] is None:
        plan_reason = ((plan_block or {}).get("reason")
                       or ("в финмодели нет ряда эскроу" if not plan
                           else "проценты по плану финмодели не посчитаны"))
    return {"state": "ok", "rows": rows,
            "loans": [{"id": loan["id"], "short": loan["short"], "limit": loan["limit"]}
                      for loan in loans],
            "first_short": loans[0]["short"], "extra": extra,
            "extra_known": extra_known, "extra_note": extra_note,
            "extra_reason": ("" if extra else
                             "расчётная дополнительная потребность не определена"
                             if not extra_known else
                             "лимита банка хватает — увеличения нет"),
            "principal_total": sum(row["principal"] for row in rows),
            "principal_base_total": sum(row["principal_base"] for row in rows),
            "interest_total": {key: total("interest", key) for key in _SCENARIOS},
            "interest_base_total": {key: total("interest_base", key) for key in _SCENARIOS},
            "own_total": own, "peak": peak["date"] if (peak["own"].get("pace") or 0) > 0.5 else "",
            "deferral_end": loans[0]["deferral_limit"], "settle": settle,
            "drawn": drawn, "drawn_at": (funding_block or {}).get("rss") or "",
            "escrow_reason": "" if basis else (escrow.get("reason") or "прогноза эскроу нет"),
            "plan_reason": plan_reason, "interest_reason": interest_reason,
            "sales_after": after}


def _next_month_key(month: str) -> str:
    year, number = int(month[:4]), int(month[5:7])
    return f"{year + number // 12}-{number % 12 + 1:02d}"


def _sales_after(basis: dict[str, Any] | None, plan: dict[str, Any] | None,
                 sales_block: dict[str, Any] | None, settle: str) -> dict[str, dict[str, Any]]:
    """Продажи после ввода по месяцам — деньги, которыми тоже гасят НКЛ.

    По нынешнему темпу — темп подписания «Эскроу по кварталам» (`sales_pace`)
    каждый месяц после ввода, пока не распродан остаток: стоимость всего
    проекта по финмодели минус продано и минус продажи до ввода по тому же
    темпу. По плану финмодели — её помесячный план продаж после месяца
    раскрытия (до него продажи уже в ряде эскроу финмодели). Деньги — по сумме
    договоров: после ввода рассрочки на эскроу нет.
    """
    sales = sales_block if (sales_block or {}).get("state") == "ok" else {}
    out: dict[str, dict[str, Any]] = {
        "pace": {"start": settle, "monthly": {}, "pace": None, "cap": None, "reason": ""},
        "fm": {"start": (plan or {}).get("cut") or settle, "monthly": {}, "reason": ""}}
    if not settle:
        for part in out.values():
            part["reason"] = "срока ввода нет — продажи после ввода не считаются"
        return out
    pace = float((basis or {}).get("sales_pace") or 0.0)
    total = ((sales.get("pool") or {}).get("total") or {})
    if basis and pace > 0.5 and total.get("pool_amount"):
        span = 0
        month = (basis.get("data_month") or settle)
        while month < settle:
            month, span = _next_month_key(month), span + 1
        cap = max(0.0, float(total["pool_amount"]) - float(total.get("sold_amount") or 0.0)
                  - pace * span)
        out["pace"].update(pace=pace, cap=cap)
        left, month = cap, settle
        while left > 0.5:
            month = _next_month_key(month)
            out["pace"]["monthly"][month] = min(pace, left)
            left -= out["pace"]["monthly"][month]
    elif basis and pace > 0.5:
        # Без остатка к продаже темп пришлось бы продлевать без предела — это
        # завысило бы деньги и спрятало недостаток.
        out["pace"]["reason"] = ("объём проекта по финмодели не прочитан — продажи после ввода "
                                 "по нашему темпу не учтены")
    else:
        out["pace"]["reason"] = "нынешнего темпа продаж нет"
    fm = sales.get("fm_by_month") or {}
    start = out["fm"]["start"]
    out["fm"]["monthly"] = {m: float(v) for m, v in sorted(fm.items()) if m > start and v}
    if not fm:
        out["fm"]["reason"] = "помесячного плана продаж финмодели нет"
    return out


def _sold_after(part: dict[str, Any], month: str) -> float:
    """Продажи после ввода нарастающим итогом по месяц ``month`` включительно."""
    return sum(v for m, v in part["monthly"].items() if m <= month)


def _interest_gap(run: dict[str, Any] | None) -> str:
    """Почему проценты прогноза пустые — из пропусков самого прогноза, с датой."""
    if not run or run.get("state") != "ok":
        return (run or {}).get("reason") or "прогноза нет"
    gaps = [gap for gap in run["base"].get("gaps") or []
            if "процент" in gap or "ставк" in gap]
    if gaps:
        return gaps[0].rstrip(".")
    day = next((row["date"] for row in run["base"]["rows"]
                if row.get("interest_and_fees") is None), "")
    return f"в прогнозе кредитов нет процентов на {_day(day)}" if day else "причина не названа"


def _without_interest(block: dict[str, Any]) -> str:
    """« — без процентов: их не посчитали (причина)», если процентов по темпу нет."""
    reason = (block.get("interest_reason") or {}).get("pace")
    return f" — без процентов: их не посчитали ({reason})" if reason else ""


def _bn(value: float | None) -> str:
    return _rub(value) if value is not None else "нет данных"


def credit_interest_line(block: dict[str, Any]) -> str:
    """«Проценты сверх долга: X по темпу, Y по плану финмодели (разница Z)»."""
    if block.get("state") != "ok":
        return block.get("reason") or "Погашение кредитов не посчитано."
    pace, fm = block["interest_total"]["pace"], block["interest_total"]["fm"]
    if pace is None:
        return ("Проценты сверх основного долга не посчитаны: "
                f"{(block.get('interest_reason') or {}).get('pace') or 'причина не названа'}.")
    if fm is None:
        return (f"Проценты сверх основного долга: {_rub(pace)} по нынешнему темпу продаж; "
                f"по плану финмодели не посчитаны — {block['plan_reason']}.")
    return (f"Проценты сверх основного долга: {_rub(pace)} по нынешнему темпу продаж, "
            f"{_rub(fm)} по плану финмодели (разница {_rub(abs(pace - fm))}).")


def credit_verdict(block: dict[str, Any]) -> str:
    """«Эскроу хватает до … / первый недостаток …» — над таблицей, в
    «Финансировании» и на плитке; считается по нынешнему темпу продаж."""
    if block.get("state") != "ok":
        return block.get("reason") or "Погашение кредитов не посчитано."
    rows = block["rows"]
    if any(row["own"].get("pace") is None for row in rows):
        return ("Хватит ли эскроу на платежи по НКЛ, не посчитано: нет прогноза эскроу — "
                f"{block.get('escrow_reason') or 'причина не названа'}.")
    short = next((row for row in rows if row["own"]["pace"] > 0.5), None)
    if short is None:
        last = rows[-1]
        return (f"Эскроу хватает на все платежи по НКЛ до {_day(last['date'])}: после "
                f"последнего платежа останется {_rub(last['left']['pace'] - last['total']['pace'])} "
                f"по нынешнему темпу продаж{_without_interest(block)}.")
    index = rows.index(short)
    fm = short["own"].get("fm")
    fm_words = ("" if fm is None else
                f" (по плану финмодели — {'хватает' if fm <= 0.5 else 'не хватает ' + _rub(fm)})")
    head = (f"Эскроу хватает до {_day(rows[index - 1]['date'])}, первый недостаток"
            if index else "Первый недостаток")
    return (f"{head} — {_day(short['date'])}: не хватает {_rub(short['own']['pace'])} по "
            f"нынешнему темпу продаж{fm_words}{_without_interest(block)}.")


def _due_sentence(row: dict[str, Any], first: bool) -> str:
    """Одна дата словами владельца: гасим, будет на эскроу, хватает или дефолт."""
    pace_total, interest = row["total"]["pace"], row["interest"]["pace"]
    if pace_total is None:
        return (f"{_day(row['date'])} гасим основной долг {_rub(row['principal'])}. Сколько к "
                "этой дате будет на эскроу, не посчитано.")
    text = (f"{_day(row['date'])} гасим {_rub(pace_total)} (долг {_rub(row['principal'])} + "
            f"проценты {_rub(interest)}). " if interest is not None else
            f"{_day(row['date'])} гасим основной долг {_rub(row['principal'])} и проценты "
            "(их не посчитали). ")
    fm = row["left"].get("fm")
    fm_words = f"; по плану ФМ было бы {_rub(fm)}" if fm is not None else ""
    if first:
        text += (f"На эскроу к этой дате скорее всего будет {_rub(row['left']['pace'])} "
                 f"(по нынешнему темпу{fm_words}). ")
    elif row["left"]["pace"] > 0.5:
        text += (f"{_money_words(row)} скорее всего будет {_rub(row['left']['pace'])} "
                 f"(по нынешнему темпу{fm_words}). ")
    else:
        text += (f"{_money_words(row, spent=True)} (по нынешнему темпу"
                 + (f"; по плану ФМ осталось бы {_rub(fm)}" if fm is not None and fm > 0.5
                    else "") + "). ")
    if row["before_disclosure"]:
        text += "Эскроу к этой дате ещё не раскрыто — платить из него банк не даст. "
    put = row["own"]["pace"]
    if put > 0.5:
        return text + (f"Не хватает {_rub(put)}: их нужно внести из своих денег, иначе банк "
                       "вправе объявить дефолт.")
    return text + "Хватает."


def _money_words(row: dict[str, Any], spent: bool = False) -> str:
    """Чем платить к дате: остаток эскроу, а после ввода — и деньги от продаж."""
    sold = any((row["after"].get(key) or 0.0) > 0.5 for key in _SCENARIOS)
    if spent:
        return ("Свободных денег к этой дате не будет: эскроу и продажи после ввода ушли на "
                "прошлые платежи" if sold else
                "Эскроу к этой дате уже ушло на прошлые платежи")
    return ("Денег на этот платёж (остаток эскроу и продажи после ввода)" if sold else
            "На эскроу после прошлых платежей")


def _own_total_sentence(block: dict[str, Any]) -> str:
    own = block["own_total"]
    if own["pace"] is None:
        return "Сколько своих денег понадобится, не посчитано: нет прогноза эскроу."
    if own["pace"] <= 0.5:
        text = "Своих денег не понадобится: эскроу по нынешнему темпу хватает на все платежи"
        text += (f" (по плану ФМ — {_rub(own['fm'])})" if own["fm"] and own["fm"] > 0.5 else "")
        return text + "."
    text = (f"За весь срок, по {_day(block['rows'][-1]['date'])}, своих денег понадобится "
            f"{_rub(own['pace'])} по нынешнему темпу"
            + (f" / {_rub(own['fm'])} по плану ФМ" if own["fm"] is not None else "")
            + (f", пик — {_day(block['peak'])}" if block.get("peak") else ""))
    if block["extra"]:
        text += (f"; это с учётом увеличения лимита на {_rub(block['extra'])} "
                 f"({_rub(own['pace_base'])} без него)")
    return text + _without_interest(block) + "."


def credit_lines(block: dict[str, Any]) -> list[str]:
    """Текст по датам платежей и итог своих денег — для страницы, PDF и сообщения."""
    if block.get("state") != "ok":
        return [block.get("reason") or "Погашение кредитов не посчитано."]
    return ([_due_sentence(row, index == 0) for index, row in enumerate(block["rows"])]
            + [_own_total_sentence(block)])


def credit_main(block: dict[str, Any]) -> str:
    """«Главное» и сообщение: первая дата и итог своих денег — в одну-две фразы."""
    if block.get("state") != "ok":
        return block.get("reason") or "Погашение кредитов не посчитано."
    row = block["rows"][0]
    if row["total"]["pace"] is None:
        return credit_verdict(block)
    put = row["own"]["pace"]
    owed = (f"{_rub(row['total']['pace'])} (долг {_rub(row['principal'])} + проценты "
            f"{_rub(row['interest']['pace'])})" if row["interest"]["pace"] is not None
            else f"основной долг {_rub(row['principal'])} и проценты (их не посчитали)")
    text = (f"{_day(row['date'])} гасим {owed}, на эскроу "
            f"к этой дате скорее всего будет {_rub(row['left']['pace'])}: "
            + (f"не хватает {_rub(put)} — их нужно внести из своих денег, иначе банк вправе "
               "объявить дефолт." if put > 0.5 else "хватает."))
    return text + " " + _own_total_sentence(block)


def _credit_due_html(block: dict[str, Any]) -> str:
    esc = html.escape
    if block.get("state") != "ok":
        return f"<p class='missing'>{esc(block.get('reason') or 'Данных нет.')}</p>"
    out = []
    for with_extra, title in [(False, 'Без допфинансирования'), (True, 'С допфинансированием')]:
        out.append('<section class="credit-financing-scenario" data-financing="'+('extra' if with_extra else 'base')+'"><h3>'+title+'</h3>')
        if with_extra and block.get('extra_known', bool(block.get('extra'))) is False:
            out.append('<p class="missing">Не рассчитано: '+esc(block.get('extra_reason') or 'сумма допфинансирования неизвестна')+'.</p></section>')
            continue
        variant = _credit_financing_variant(block, with_extra=with_extra)
        if with_extra:
            out.append('<p class="note">Допфинансирование: '+esc(_rub(block['extra']))+
                       '. Погашение и проценты — на условиях '+esc(block['first_short'])+'. '
                       +esc(block.get('extra_note') or 'Увеличение лимита — допущение расчёта.')+'</p>')
        out.append('<p class="note"><b>'+esc(credit_interest_line(variant))+'</b></p>')
        out.append('<p class="note"><b>'+esc(credit_verdict(variant))+'</b></p>')
        out += _credit_due_table(variant, include_base_total=False)
        out.append('</section>')
    out.append('<h4>Платежи словами — '+('с допфинансированием' if block.get('extra') else 'без допфинансирования')+'</h4>')
    out.append("<ul class='credit-dates'>" + "".join(
        f"<li>{esc(line)}</li>" for line in credit_lines(block)) + "</ul>")
    out.append(f"<p class='note'>{esc(_credit_assumptions(block))}</p>")
    for reason in (block.get("escrow_reason"), block.get("plan_reason")):
        if reason:
            out.append(f"<p class='missing'>{esc(reason)}</p>")
    return "\n".join(out)


def _credit_financing_variant(block: dict[str, Any], *, with_extra: bool) -> dict[str, Any]:
    """Select already computed values; do not calculate a second money model."""
    if with_extra:
        return block
    variant = dict(block, extra=0.0, principal_total=block['principal_base_total'],
                   interest_total=block['interest_base_total'])
    variant['rows'] = [dict(row, principal=row['principal_base'], interest=row['interest_base'],
        **{field: {key: row[field].get(key+'_base') for key in _SCENARIOS}
           for field in ['own','left','total']}) for row in block['rows']]
    variant['own_total'] = {key: block['own_total'].get(key+'_base') for key in _SCENARIOS}
    return variant


_GROUPS = (("pace", "Наш прогноз (нынешний темп продаж)"), ("fm", "План финмодели"))


def _first_due_words(block: dict[str, Any]) -> str:
    """Первый платёж с явным сценарием лимита и сравнением без его увеличения."""
    row = block["rows"][0]
    extra = block.get("extra")
    if extra:
        scope = (f"С учётом расчётного увеличения лимита банка на {_rub(extra)}. "
                 f"Условия увеличения приняты как у {block['first_short']}; "
                 "это допущение расчёта. ")
    else:
        scope = "По действующим НКЛ, без увеличения лимита. "
        if block.get("extra_reason"):
            scope += f"Допфинансирование не включено: {block['extra_reason']}. "
    interest = row["interest"]["pace"]
    owed = (f"платёж {_rub(row['total']['pace'])} (долг {_rub(row['principal'])} и проценты "
            f"{_rub(interest)})" if interest is not None else
            f"основной долг {_rub(row['principal'])}, проценты не посчитаны")
    text = (scope + f"{_day(row['date'])} по графикам НКЛ {owed}, на эскроу к этой дате "
            f"{_rub(row['escrow']['pace'])} по нашему прогнозу.")
    fm = row["own"].get("fm")
    if fm is not None:
        text += (" По плану финмодели хватает." if fm <= 0.5 else
                 f" По плану финмодели не хватает {_rub(fm)}.")
    if extra:
        base = row["own"].get("pace_base")
        text += " Без увеличения лимита к этой же дате по нашему прогнозу "
        text += ("результат не посчитан" if base is None else
                 "эскроу хватает" if base <= 0.5 else f"не хватает {_rub(base)}")
        if base is not None and row["interest_base"].get("pace") is None:
            text += " (без процентов: они не посчитаны)"
        text += "."
    return text


def _money_line(block: dict[str, Any]) -> str:
    """Над таблицей: сколько на эскроу к вводу и что прибавляется после него."""
    rows = block["rows"]
    after = block.get("sales_after") or {}
    first = rows[0]
    if first["escrow"]["pace"] is None:
        return ""
    words = (f"На эскроу к первому платежу {_day(first['date'])}: "
             f"{_rub(first['escrow']['pace'])} по нашему прогнозу")
    if first["escrow"]["fm"] is not None:
        words += f", {_rub(first['escrow']['fm'])} по плану финмодели"
    pace, fm = after.get("pace") or {}, after.get("fm") or {}
    last = rows[-1]["date"][:7]
    parts = []
    if pace.get("monthly"):
        parts.append(f"по нашему прогнозу — {_rub(pace['pace'])} в месяц"
                     + (f", пока не распродан остаток {_rub(pace['cap'])}"
                        if pace.get("cap") is not None else ""))
    if fm.get("monthly"):
        parts.append(f"по плану финмодели — по её графику, {_rub(_sold_after(fm, last))} к "
                     f"{_day(rows[-1]['date'])}")
    if parts:
        words += (". После ввода к ним прибавляются деньги от продаж: " + "; ".join(parts)
                  + ". Колонка «Эскроу и продажи к дате» — всё вместе, нарастающим итогом.")
    else:
        reasons = "; ".join(r for r in (pace.get("reason"), fm.get("reason")) if r)
        words += (". Продажи после ввода не учтены" + (f": {reasons}" if reasons else "") + ".")
    return words


def _nb(value: float | None) -> str:
    """Сумма без переноса внутри: «2,41 млрд ₽» не рвётся на «млрд» и «₽»."""
    return _bn(value).replace(" ", "\u00a0")


def _credit_due_table(block: dict[str, Any], *, include_base_total=True) -> list[str]:
    """Таблица погашения: две группы — наш прогноз и план финмодели, в каждой
    проценты, сколько не хватает к дате и нарастающим итогом (владелец,
    28.10.2026: «Нагляднее… сколько не хватает по ФМ и сколько по нашему
    прогнозу и накопленный итог»). Эскроу, одинаковое во всех датах, — строкой
    над таблицей, а не двумя колонками повторов."""
    esc = html.escape
    rows = block["rows"]
    out = [f"<p class='note'>{esc(_money_line(block))}</p>"] if _money_line(block) else []

    def shortage(value: float | None) -> str:
        if value is None:
            return "<td>нет данных</td>"
        if value > 0.5:
            return f"<td class='short'>{_nb(value)}</td>"
        return "<td class='ok'>хватает</td>"

    head = ["<tr><th rowspan='2'>Дата</th><th rowspan='2'>Основной долг</th>"]
    head += [f"<th class='grp' colspan='4'>{esc(title)}</th>" for key, title in _GROUPS]
    head.append("</tr><tr>")
    for key, _ in _GROUPS:
        head.append("<th>Проценты</th><th>Эскроу и продажи к дате</th>"
                    "<th>Не хватает</th><th>Нарастающим итогом</th>")
    head.append("</tr>")
    body = []
    running = {key: 0.0 for key, _ in _GROUPS}
    for row in rows:
        cells = [f"<td>{_day(row['date'])}</td>", f"<td>{_nb(row['principal'])}</td>"]
        for key, _ in _GROUPS:
            put = row["own"].get(key)
            if put is not None and running[key] is not None:
                running[key] += put
            else:
                running[key] = None
            cells.append(f"<td>{_nb(row['interest'][key])}</td>")
            cells.append(f"<td>{_nb(row['money'][key])}</td>")
            cells.append(shortage(put))
            total = running[key]
            cells.append("<td>нет данных</td>" if total is None else
                         f"<td class='{'short' if total > 0.5 else 'ok'}'>"
                         f"{_nb(total) if total > 0.5 else '—'}</td>")
        body.append("<tr>" + "".join(cells) + "</tr>")
    own = block["own_total"]

    def total_row(title: str, principal: float, interest: dict, put: dict) -> str:
        cells = [f"<td>{esc(title)}</td>", f"<td>{_nb(principal)}</td>"]
        for key, _ in _GROUPS:
            cells.append(f"<td>{_nb(interest[key])}</td><td></td>")
            cells.append(shortage(put.get(key)) + "<td></td>")
        return "<tr class='total'>" + "".join(cells) + "</tr>"

    body.append(total_row("Итого", block["principal_total"], block["interest_total"],
                          {"pace": own["pace"], "fm": own["fm"]}))
    if block["extra"] and include_base_total:
        body.append(total_row("Без увеличения лимита", block["principal_base_total"],
                              block["interest_base_total"],
                              {"pace": own["pace_base"], "fm": own["fm_base"]}))
    out.append("<div class='credit-table-scroll'><table class='credit-due'>" + "".join(head) + "".join(body) + "</table></div>")
    out.append(f"<p class='note'>{esc(_totals_words(block))}</p>")
    return out


def _totals_words(block: dict[str, Any]) -> str:
    """Из чего сложены «Нарастающим итогом» и «Итого» — за весь срок, не к вводу."""
    return (f"«Нарастающим итогом» и строка «Итого» — сколько своих денег понадобится за весь "
            f"срок, по {_day(block['rows'][-1]['date'])}: платежи по графикам НКЛ с процентами "
            "минус эскроу к вводу и деньги от продаж после ввода. Это не нехватка к вводу: к "
            f"вводу — только первая строка ({_day(block['rows'][0]['date'])}).")


def _credit_assumptions(block: dict[str, Any]) -> str:
    """Одна строка допущений под таблицей (владелец, 27.10.2026); остальное — в
    «Как посчитано»."""
    limits = ", ".join(f"{loan['short']} — {credit_repayment.mln(loan['limit'], 1)} млн ₽"
                       for loan in block["loans"])
    extra = (f" и ожидаемое увеличение лимита на {_rub(block['extra'])} по графику "
             f"{block['first_short']} (условия приняты как у {block['first_short']}; проценты "
             "на него — с даты РСС, оценка сверху)"
             if block["extra"] else f"; допфинансирование не включено: {block['extra_reason']}")
    drawn = (f" Выбрано по РСС {_rub(block['drawn'])}." if block.get("drawn") is not None
             else "")
    return (f"Долг — по графикам договоров от полного лимита ({limits}){extra}.{drawn} "
            f"Проценты — по условиям договоров с платой за лимит и отложенными за отсрочку до "
            f"{_day(block['deferral_end'])}, ключевая ставка — из финмодели. Эскроу по темпу — "
            "рассрочка и продажи нынешним темпом до утверждённого ввода; по плану ФМ — ряд "
            "эскроу финмодели до раскрытия. После ввода к эскроу прибавляются деньги от продаж: "
            "по темпу — пока не распродан остаток, по плану ФМ — её план продаж. Своих денег — нарастающим итогом: остаток эскроу "
            "переходит на следующий платёж.")


# --------------------------------------------------------------------------
# Связь проекта Монитора с проектом отчёта о продажах
# --------------------------------------------------------------------------
#
# Склады разные и имена в них разные («Гродненская» в Мониторе, «ЖК
# Гродненская» в отчёте о продажах), поэтому связь — явная запись, сделанная
# человеком один раз, а не догадка по имени. Лежит на сервере в каталоге
# проекта Монитора: её читают страница, PDF и рассылка, у всех одна.

_SALES_LINK = "sales_link.json"


def sales_projects(data_dir: Path | None = None) -> list[str]:
    """Проекты, по которым загружен отчёт о продажах."""
    return [item["project"] for item in sales_store.projects(data_dir or sales_store.default_dir())
            if str(item.get("project") or "").strip()]


def sales_link(project: str) -> dict[str, Any] | None:
    """Связь с отчётом о продажах; ``None`` — её ещё не задавали.

    Пустое ``sales_project`` в записи — решение «продаж в сводке нет», а не
    отсутствие решения.
    """
    place = monitor._project_dir(project) / _SALES_LINK
    if not place.exists():
        return None
    try:
        got = json.loads(place.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not isinstance(got, dict) or not isinstance(got.get("sales_project"), str):
        return None
    return got


@after_source_write(project_position=0, project_keyword='project')
def link_sales(project: str, sales_project: str, author: str,
               data_dir: Path | None = None) -> dict[str, Any]:
    """Запомнить, какой проект отчёта о продажах у проекта Монитора."""
    name = str(sales_project or "").strip()
    if name and name not in sales_projects(data_dir):
        raise ValueError(f"В отчёте о продажах нет проекта «{name}».")
    record = {"sales_project": name, "by": author, "revision": os.urandom(16).hex(),
              "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    folder = monitor._project_dir(project)
    # Два воркера: запись через временный файл и замену, читатель видит
    # либо старую связь, либо новую, но не половину файла.
    handle, tmp = tempfile.mkstemp(dir=folder, prefix=".sales_link.", suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(record, out, ensure_ascii=False)
    os.replace(tmp, folder / _SALES_LINK)
    return record


def build(project: str, kind: str, end: Any, sales_project: str | None = None,
          sales_dir: Path | None = None, *, executive_photos: bool = False,
          cache_failures: list[str] | None = None) -> dict[str, Any]:
    """Сводка за неделю или месяц по проекту мониторинга ``project``.

    ``sales_project`` не передан — берётся сохранённая связь проекта.
    """
    bounds = period_bounds(kind, end)
    declined = False
    if sales_project is None:
        link = sales_link(project)
        sales_project = (link or {}).get("sales_project") or ""
        declined = link is not None and not sales_project
    blocks: dict[str, Any] = {}
    # Срез Монитора — один расчёт на всю сводку: срок, график по корпусам и
    # финансирование.
    try:
        with report_timing.span('block_monitor_view', enabled=cache_failures is not None, slow_only=True):
            view = _monitor_view(project, bounds["end"])
        dashboard = view.get("dashboard") or {}
    except Exception as exc:  # noqa: BLE001 — причина уходит в сводку
        if cache_failures is not None:
            cache_failures.append('monitor_view')
        view = {}
        dashboard = {"error": f"{type(exc).__name__}: {exc}"}
    for name, collect in (
            ("admin_expenses", lambda: view.get("admin_expenses") or
                admin_expenses.for_project(project, bounds["end"].isoformat())),
            ("admin_expenses_cash", lambda: view.get("admin_expenses_cash") or
                admin_cash.for_project(project, bounds["end"].isoformat())),
            ("physical", lambda: physical(project, kind, bounds["end"])),
            ("crew", lambda: crew(project, kind, bounds["end"])),
            ("schedule", lambda: schedule(dashboard)),
            ("gantt", lambda: gantt(view, dashboard)),
            ("budget", lambda: budget(project, kind, bounds["end"])),
            ("sales", lambda: sales(sales_project, kind, bounds["end"], sales_dir)),
            ("funding", lambda: funding(project, kind, bounds["end"], sales_project,
                                        sales_dir, dashboard)),
            ("funding_schedule", lambda: funding_schedule.execution(project, bounds["end"])),
            ("credit", lambda: credit_repayment.for_project(
                project, sales_project or "", sales_dir, end=bounds["end"],
                commissioning=_commissioning(dashboard),
                shift=_forecast_shift(dashboard, _commissioning(dashboard)))),
            # Те же проценты при эскроу по плану финмодели — второй прогон той же
            # модели (владелец, 27.10.2026: «проценты в двух сценариях эскроу»).
            ("credit_due", lambda: credit_due(
                blocks.get("credit") or {}, blocks.get("funding") or {},
                _credit_on_plan(project, sales_project or "", sales_dir, bounds["end"],
                                dashboard, blocks), blocks.get("sales"))),
            ("legal", lambda: dict(legal_cases.for_report(
                project, bounds["start"], bounds["end"]), state="ok")),
            ("contract_risks", lambda: contract_risks(project, bounds["end"])),
            ("notes", lambda: dict(project_notes.for_period(
                project, bounds["start"], bounds["end"]), state="ok")),
            ("photos", lambda: dict(site_photos.for_report(
                project, bounds["start"], bounds["end"], **({'executive': True} if executive_photos else {})), state="ok"))):
        try:
            with report_timing.span('block_' + name, enabled=cache_failures is not None, slow_only=True):
                blocks[name] = collect()
        except Exception as exc:  # noqa: BLE001
            if cache_failures is not None:
                cache_failures.append(name)
            # Сломанный файл одного блока не должен гасить всю сводку, но
            # причина должна дойти до читателя, а не остаться в логе.
            blocks[name] = _missing(
                f"Блок не собран: {type(exc).__name__}: {exc}")
    if cache_failures is not None:
        # Explicit technical Source states must not become an indefinitely
        # reusable healthy snapshot. Missing economic inputs remain missing.
        cash = blocks.get('admin_expenses_cash') or {}
        if (cash.get('coverage') or {}).get('source_errors'):
            cache_failures.append('admin_cash_sources')
        for item in (dashboard, (blocks.get('funding') or {}).get('limit') or {}):
            if item.get('management_allocation_problem') or item.get('allocation_problem'):
                cache_failures.append('finance_qualification')
    if declined:
        blocks["sales"] = _missing("Продажи в сводку не входят: так выбрано на "
                                   "странице «Сводка руководству».")
    # Keep the source-specific physical/RNV DTO intact. The selected-project
    # display below is a separate projection, not an approval of these facts.
    blocks["construction_summary"] = _source_schedule(blocks)
    blocks["findings"] = findings({"kind": kind, "end": bounds["end"].isoformat(), **blocks})
    return {"project": project, "kind": kind,
            "start": bounds["start"].isoformat(),
            "end": bounds["end"].isoformat(), **blocks,
            # Чем и когда собрана: старая сводка с прошлой сборкой выглядела как
            # новая, и «это исправлено?» было не проверить по самому документу.
            "built": {"at": _now_moscow(), "version": _engine_version()}}


def _credit_on_plan(project: str, sales_project: str, sales_dir: Path | None,
                    end: datetime.date, dashboard: dict[str, Any],
                    blocks: dict[str, Any]) -> dict[str, Any] | None:
    """Прогноз кредитов при эскроу по плану финмодели; нет базового или ряда — нет."""
    plan = credit_fm_plan(blocks.get("funding") or {})
    if (blocks.get("credit") or {}).get("state") != "ok" or not plan:
        return None
    commissioning = _commissioning(dashboard)
    return credit_repayment._plan_interest_for_project(project, sales_project, sales_dir, end=end,
                                        commissioning=commissioning,
                                        shift=_forecast_shift(dashboard, commissioning),
                                        escrow_plan=plan)


def _now_moscow() -> str:
    from zoneinfo import ZoneInfo

    return datetime.datetime.now(ZoneInfo("Europe/Moscow")).isoformat(timespec="minutes")


def _engine_version() -> str:
    """Номер сборки движка (`VERSION`) — объявлен один раз, в движке."""
    for name in ("developaid_core", "main_legacy"):
        module = sys.modules.get(name)
        if module is not None and getattr(module, "VERSION", ""):
            return str(module.VERSION)
    return ""


def _built_words(report: dict[str, Any]) -> str:
    """«Сформировано 24.10.2026 в 23:31 (МСК), сборка 0.27.61»."""
    built = report.get("built") or {}
    if not built.get("at"):
        return ""
    at = datetime.datetime.fromisoformat(built["at"])
    words = f"Сформировано {at.strftime('%d.%m.%Y')} в {at.strftime('%H:%M')} (МСК)"
    return words + (f", сборка {built['version']}" if built.get("version") else "") + "."


# --------------------------------------------------------------------------
# Главное за период
# --------------------------------------------------------------------------

def _share(part: float | None, whole: float | None) -> float | None:
    return part / whole if part is not None and whole else None


def _cover_line(report: dict[str, Any]) -> str:
    due = report.get("credit_due") or {}
    return ("Хватит ли эскроу на платежи по НКЛ с процентами: " + credit_verdict(due)
            + (" Таблица — в разделе «Погашение кредитов»." if due.get("state") == "ok" else ""))


def findings(report: dict[str, Any]) -> list[dict[str, str]]:
    """Выводы для первой страницы — из посчитанных блоков, с числом и источником.

    Ничего нового здесь не считается: только сравнение того, что уже есть в
    блоках. Нет данных — вывод говорит, чего нет.
    """
    out: list[dict[str, str]] = []
    period = PERIODS[report["kind"]]

    def add(topic: str, text: str, source: str, tone: str = "") -> None:
        out.append({"topic": topic, "text": text, "source": source, "tone": tone})

    block = report.get("physical") or {}
    readiness = _report_gpr_summary(report)
    if readiness is not None:
        add('Стройка', readiness['readiness_text'], 'ГПР',
            'missing' if readiness['progress'] is None else '')
    elif _report_uses_owner(report):
        add('Стройка', _GPR_UNCONFIRMED, 'ГПР', 'missing')
    elif block.get("state") == "ok":
        lag = block["lag"]
        text = _sentence(f"По ГПР выполнено {_pct(block['fact'])} при плане "
                         f"{_pct(block['plan'])} — " + (f"отставание {_pp(-lag)[1:]}" if lag < 0
                                                       else f"опережение {_pp(lag)[1:]}"))
        if block.get("lag_before") is not None:
            change = lag - block["lag_before"]
            if abs(change) < 0.0005:
                text += f" За {period} отставание не изменилось."
            else:
                text += _sentence(f" За {period} отставание "
                                  f"{'сократилось' if change > 0 else 'выросло'} на "
                                  f"{_pp(abs(change))[1:]}")
        add("Стройка", text, block["source"]["label"],
            "bad" if lag < -0.02 else "")
    else:
        add("Стройка", block.get("reason") or "Данных нет.", "", "missing")

    stroika = report.get("physical") or {}
    block = report.get("crew") or {}
    if block.get("state") == "ok":
        now, before = block["now"], block["previous"]
        if now["days"]:
            text = (f"В среднем {now['workers_avg']:.0f} рабочих и {now['itr_avg']:.0f} ИТР в день, "
                    f"максимум {now['workers_max']:.0f} — по {now['days']} "
                    f"{_plural(now['days'], 'отчёту', 'отчётам', 'отчётам')} из "
                    f"{block['period_days']} дней периода")
            tone = ""
            if before["days"] and before["workers_avg"]:
                change = now["workers_avg"] / before["workers_avg"] - 1
                text += (f"; в предыдущий такой же период — {before['workers_avg']:.0f} "
                         f"({'+' if change >= 0 else '−'}{abs(change) * 100:.0f}%)")
                worse = (stroika.get("lag_before") is not None
                         and stroika["lag"] < stroika["lag_before"])
                if change < -0.05 and worse:
                    text += ". Людей стало меньше, а отставание выросло — под нужный темп их не хватает"
                    tone = "bad"
            add("Люди на площадке", _sentence(text),
                "ежедневные отчёты со стройки (бот)", tone)
        else:
            add("Люди на площадке",
                f"За период ни одного отчёта со стройки; последний — от "
                f"{_day(block.get('last_report'))}.", "ежедневные отчёты со стройки (бот)",
                "missing")
    elif block.get("reason"):
        add("Люди на площадке", block["reason"], "", "missing")
    breakdown = stroika.get("breakdown") or {}
    if breakdown.get("laggards"):
        worst = "; ".join(f"{row['name']}{(' (' + row['object'] + ')') if row['object'] else ''} — "
                          f"{_pp(-row['lag'])[1:]}" for row in breakdown["laggards"][:3])
        text = f"Больше всего отстают: {worst}"
        if breakdown.get("stalled_total"):
            text += (f". Без прироста за {period} при идущем плане — "
                     f"{breakdown['stalled_total']} "
                     f"{_plural(breakdown['stalled_total'], 'работа', 'работы', 'работ')}")
        add("Отстающие работы", _sentence(text), stroika["source"]["label"],
            "bad")

    block = report.get("schedule") or {}
    executive = _executive_schedule(report)
    if readiness is not None:
        text = readiness['forecast_text']+' '+readiness['scope_text']+' '+readiness['as_of_text']
        if executive.get('stalled_text'):
            text += ' Данные о темпе по всему текущему ГПР. '+executive['stalled_text']
            if executive.get('driver'):
                text += ' Работа с известной оценкой: '+executive['driver']+'. '+str(executive.get('driver_reason') or '')
        add('Срок', text,
            'ГПР', 'missing' if not readiness['finish'] else '')
    elif block.get("qualification") or (report.get("gantt") or {}).get("dependency_timeline"):
        text = report_schedule.conclusion(executive)
        if executive.get("action"):
            text += " " + executive["action"]
        delay = executive.get("delay_days")
        add("Срок", text, executive["source_label"],
            "bad" if isinstance(delay, (int, float)) and delay > 0 else "missing" if not executive.get("forecast") else "")
    elif block.get("reason"):
        add("Срок", block["reason"], "", "missing")
    if executive.get("facts"):
        add("Натуральный факт", " ".join(report_schedule.fact_text(f) for f in executive["facts"][:3]),
            "подтверждённые накопительные")
    late = [corpus for corpus in (report.get("gantt") or {}).get("corpora") or []
            if (corpus.get("delta_days") or 0) > 0]
    if late:
        worst = max(late, key=lambda corpus: corpus["delta_days"])
        when = ("по работам с известным темпом" if worst.get("forecast_partial")
                else f"работы по прогнозу закончатся {_day(worst['forecast_finish'])}")
        add("Корпуса", f"Сильнее всех опаздывает {worst['name']}: {when} — на "
            f"{worst['delta_days']} дн. позже утверждённого графика"
            + (f"; всего с опозданием {len(late)} "
               f"{_plural(len(late), 'корпус', 'корпуса', 'корпусов')}." if len(late) > 1 else "."),
            "график Монитора по корпусам, прогноз по темпу", "bad")

    block = report.get("budget") or {}
    if block.get("state") in {"ok", "partial"}:
        month = _date(block["month"])
        end = _date(report["end"])
        days = ((month.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
                - month).days
        elapsed = min(1.0, (end - month).days / days + 1 / days) if end >= month else 0.0
        parts = []
        table = block.get("by_budget_article") or {}
        total = table.get("total") or {}
        if total.get("plan"):
            # Итог и статьи — из той же таблицы, что в документе.
            parts.append(f"по стройке и коммерческим расходам оплачено {_rub(total['fact'])} "
                         f"из {_rub(total['plan'])} ({_pct(total['share'])}), "
                         f"осталось {_rub(total['remaining'])}")
            for chapter in table["chapters"]:
                line = chapter["total"]
                if (chapter["key"] != "service" and line.get("plan")
                        and line.get("fact") is not None):
                    parts.append(f"{chapter['label'].lower()} — оплачено {_rub(line['fact'])} "
                                 f"из {_rub(line['plan'])} ({_pct(line['share'])})")
            rows = {row["key"]: row for chapter in table["chapters"] for row in chapter["rows"]}
            over = [rows[key] for key in table.get("overrun") or []]
            if over:
                parts.append("перерасход: " + ", ".join(
                    f"«{row['label']}» на {_rub(-row['remaining'])}" for row in over[:3]))
            left = rows.get(table.get("largest_left") or "")
            if left:
                parts.append(f"больше всего не оплачено по статье «{left['label']}» — "
                             f"{_rub(left['remaining'])} из {_rub(left['plan'])}")
            loose = [row for chapter in table["chapters"] for row in chapter["rows"]
                     if row["key"] == "unplanned" and chapter["key"] != "service"]
            if loose:
                parts.append(f"без плана в бюджете оплачено {_rub(sum(r['fact'] for r in loose))}")
        forecast = _budget_forecast(block, end)
        build = next((row for row in forecast if row["label"].startswith("Стройка")), None)
        if build:
            parts.append(f"по нынешнему темпу к концу месяца стройке оплатят около "
                         f"{_rub(build['forecast'])} — "
                         + (f"на {_rub(build['gap'])} больше плана" if build["gap"] > 0
                            else f"на {_rub(-build['gap'])} меньше плана"))
        if parts:
            text = "; ".join(parts)
            add("Бюджет месяца", text[:1].upper() + text[1:]
                + f". Прошло {_pct(elapsed)} месяца.",
                f"план-факт БДДС от {_day(block.get('budget_file'))}, РСС от {_day(block['rss'])}",
                "bad" if (table.get("overrun") or (total.get("share") is not None
                                                   and total["share"] > elapsed + 0.1)) else "")
        else:
            add("Бюджет месяца", block.get("reason") or "Плана на месяц нет.",
                f"РСС от {_day(block['rss'])}", "missing")
    else:
        add("Бюджет месяца", block.get("reason") or "Данных нет.", "", "missing")

    block = report.get("sales") or {}
    if block.get("state") == "ok":
        quarter = block["quarter"]
        fact = quarter["fact"]
        # Продают лоты, а договоры заключают (владелец, 23.10.2026: «Проданы
        # договоры?»).
        lots = int(round(float(fact.get("units") or 0.0)))
        # Полными фразами (владелец, 27.10.2026: «Сложный язык, непонятный»).
        text = (f"С начала квартала продано {lots} {_plural(lots, 'лот', 'лота', 'лотов')} "
                f"({fact['contracts']} {_plural(fact['contracts'], 'договор', 'договора', 'договоров')}) "
                f"на {_rub(fact['amount'])}, {_area(fact['area'])} ({SIGNED_BASIS}).")
        shares = [f"{_pct(_share(fact['amount'], plan['amount']))} плана {name} "
                  f"({_rub(plan['amount'])})"
                  for name, plan in (("финмодели", quarter.get("fm")), ("банка", quarter.get("bank")))
                  if plan and plan.get("amount")]
        if shares:
            text += (" Это " + " и ".join(shares) + ", а квартал прошёл на "
                     f"{_pct(_quarter_elapsed(_date(report['end'])))}.")
        previous = block.get("previous") or {}
        text += (f" За {period} {_sold(block['period']['amount'])}. "
                 f"За {_PREVIOUS[report['kind']]} {_sold(previous.get('amount'))}.")
        pace = [p for p in block.get("pace") or [] if p.get("area")]
        if len(pace) >= 4:
            last, before = pace[-2], pace[-5:-2]
            average = sum(p["area"] for p in before) / len(before)
            if average:
                change = last["area"] / average - 1
                text += (f" В {_in_month(last['month'])} продано {_area(last['area'])} — на "
                         f"{abs(change) * 100:.0f}% {'больше' if change >= 0 else 'меньше'}, "
                         "чем в среднем за три месяца до этого.")
        pool = (block.get("pool") or {}).get("total") or {}
        if pool.get("pool_area"):
            text += (f" Всего с начала продаж продано {_pct(pool.get('area_share'))} площади, осталось "
                     f"{_area(pool['pool_area'] - pool['sold_area'])}.")
        add("Продажи", text, f"отчёт о продажах от {_day(block.get('uploaded'))}, планы финмодели и банка",
            "bad" if quarter.get("fm") and fact["amount"] < quarter["fm"]["amount"] else "")
    else:
        add("Продажи", block.get("reason") or "Данных нет.", "", "missing")

    block = report.get("funding") or {}
    if block.get("state") == "ok":
        limit = block.get("limit") or {}
        pieces = []
        if limit.get("known"):
            need = _approved_need(limit)
            # При финмодели «не хватает на достройку» и «не хватает по
            # финмодели» — одно число (лестница сходится с водопадом), и
            # повтор подряд читался как два разных дефицита (владелец,
            # 25.10.2026, на «Главном»: «Сам додумаешься?»).
            if need and need["deficit"] is not None and not _model_basis(limit):
                pieces.append(f"по утверждённому бюджету {_rub(need['approved'])} не хватает "
                              f"на достройку {_rub(need['deficit'])}"
                              if need["deficit"] > 0 else
                              f"утверждённый бюджет {_rub(need['approved'])} покрыт лимитами и резервом")
            extra = float(limit.get("additional_financing") or 0.0)
            source = "по финмодели" if _model_basis(limit) else "по РСС"
            parts = _chapter_gap_words(limit)
            own = limit.get("own_money")
            reconciliation = (own or {}).get("reconciliation")
            model = report.get("admin_expenses_cash") or {}
            summary = _funding_cash_summary(limit, model)
            if reconciliation or summary.get("scope") in {"calculated_total", "unconfirmed_total", "bank_only"}:
                extra = summary["amount"]
                if extra is not None:
                    label = ("потребность по банковской смете" if summary.get("scope") == "bank_only"
                             else "расчётная потребность в допфинансировании")
                    detail = ((f" {_since(limit.get('additional_financing_from'))}"
                               + (f" ({parts})" if parts else ""))
                              if summary.get("scope") == "bank_only" and extra > 0 else "")
                    pieces.append(f"{label} {_rub(extra)}" + detail)
                pieces.append(summary["note"].rstrip("."))
            elif own:
                extra = float(own["need"])
                pieces.append(f"нужно своих денег сверх сметы банка {_rub(extra)}"
                              + (f", первый месяц нехватки — {_month_word(own['from'])}"
                                 if own.get("from") else "")
                              if extra > 0 else "утверждённый бюджет укладывается в смету банка")
            else:
                pieces.append(f"{source} не хватает {_rub(extra)} "
                              f"{_since(limit.get('additional_financing_from'))}"
                              + (f" ({parts})" if parts else "")
                              if extra > 0 else
                              ("по финмодели остатка лимита глав 2–3 хватает до конца стройки"
                               if _model_basis(limit)
                               else "по РСС лимитов и резерва хватает до ввода"))
        pieces.append(f"выборка кредита за {period} — {_rub(block['draws']['period'])} "
                      f"(за предыдущий такой же период — {_rub(block.get('draws_previous'))})")
        escrow = block.get("escrow") or {}
        closed = _track_closed(block.get("escrow_track") or {})
        if closed and closed.get("gap_bank") is not None:
            pieces.append(f"эскроу на конец {closed['quarter']} "
                          f"{'выше' if closed['gap_bank'] >= 0 else 'ниже'} плана банка на "
                          f"{_rub(abs(closed['gap_bank']))}")
        if escrow.get("state") == "ok" and escrow.get("inflow_month") is not None:
            pieces.append(f"на эскроу за {_months_label(report['end'])} поступило "
                          f"{_rub(escrow['inflow_month'])}")
        # Заглавная — только первая буква: capitalize() ронял регистр всего
        # текста («по рсс», «2026 q3»).
        text = "; ".join(pieces)
        text = text[:1].upper() + text[1:] + "."
        own = limit.get("own_money") if limit.get("known") else None
        reconciliation = (own or {}).get("reconciliation")
        short = (reconciliation.get("calculated_additional") if reconciliation else
                 float(own["need"]) if own
                 else float(limit.get("additional_financing") or 0) if limit.get("known") else 0.0)
        model = report.get("admin_expenses_cash") or {}
        summary = _funding_cash_summary(limit, model)
        if reconciliation or summary.get("scope") in {"calculated_total", "unconfirmed_total", "bank_only"}:
            short = summary["amount"]
        # Фраза «участок и проценты не входят» — про потребность банка по главам
        # 2–3; у «своих денег сверх сметы» участок входит, и её там нет.
        if (not own and short is not None and short > 0 and _gap_note(limit)
                and (report.get("admin_expenses_cash") or {}).get("balance_after_observed_payments") is None):
            text += " " + _gap_note(limit)
        add("Финансирование", text,
            f"РСС от {_day(block['rss'])}, расчёт Монитора, план финмодели",
            "bad" if short is not None and short > 0 else "missing" if short is None else "")
    else:
        add("Финансирование", block.get("reason") or "Данных нет.", "", "missing")

    block = report.get("legal") or {}
    if block.get("state") == "ok" and block.get("open"):
        opened = block["open"]
        # В «Главном» — перечень споров со стадией, без сумм и шагов (владелец,
        # 23.10.2026: «просто перечисление всех со стадией, без деталей. Типа
        # поданы иски, суд тогда-то, или идёт претензионная работа»). Суммы,
        # требования и хронология — в блоке «Споры и претензии».
        text = f"Открытых споров: {len(opened)} — " + "; ".join(
            f"{_legal_name(item['card'], opened)} — {_legal_stage(item['card'])}"
            for item in opened)
        waiting = sum(1 for item in opened if item.get("unchecked"))
        add("Споры", _sentence(text),
            f"реестр споров; {waiting} из {len(opened)} карточек внесены по документам "
            "владельца и ждут проверки юриста" if waiting
            else "реестр споров, карточки подтверждены по документам")
    elif block.get("state") == "ok" and not block.get("recorded"):
        add("Споры", LEGAL_EMPTY, "реестр споров", "missing")

    block = report.get("contract_risks") or {}
    if block.get("state") == "ok" and (block.get("summary") or {}).get("warning_count"):
        add("Договоры", _contract_risk_words(block),
            "накопительные КС, сроки договоров и «Реестр платежей» РСС", "bad")

    block = report.get("notes") or {}
    if block.get("state") == "ok":
        opened = block.get("open") or []
        fresh = [n for n in opened if n.get("changed")]
        if opened:
            text = f"Открытых вопросов: {len(opened)}"
            if fresh:
                text += (f", новых или изменённых за {period}: {len(fresh)} — "
                         + ", ".join(f"«{n['topic']}»" for n in fresh[:3]))
            add("Открытые вопросы", text + ".", "общая информация по проекту")
    due = report.get("credit_due") or {}
    if due.get("state") == "ok":
        short = (due["own_total"]["pace"] or 0.0) > 0.5
        add("Погашение кредитов", credit_main(due),
            "графики договоров НКЛ, проценты по прогнозу, эскроу по темпу и плану финмодели",
            "bad" if short else "")
    return out


# --------------------------------------------------------------------------
# Текст сообщения
# --------------------------------------------------------------------------

def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value * 100:.1f}".replace(".", ",") + "%"


# Стадия спора словами — из реестра споров (один источник названий стадий,
# `legal_cases.STATUSES`), с ближайшей датой, если она записана.
def _legal_stage(card: dict[str, Any]) -> str:
    name = legal_cases.STATUSES.get(card.get("status") or "", card.get("status") or "")
    stage = name[:1].lower() + name[1:]
    if card.get("deadline"):
        stage += f", ближайшая дата {_day(card['deadline'])}"
    return stage


def _legal_name(card: dict[str, Any], items: list[dict[str, Any]]) -> str:
    """Контрагент; у двух споров с одним контрагентом — ещё номер дела, чтобы различались."""
    same = sum(1 for item in items
               if item["card"]["counterparty"].casefold() == card["counterparty"].casefold())
    if same > 1 and card.get("court_case"):
        return f"{card['counterparty']} (дело {card['court_case']})"
    return card["counterparty"]


def _legal_sum(totals: dict[str, float]) -> list[str]:
    """Сумма требования с направлением; есть требования в обе стороны — два числа."""
    out = []
    if totals.get("to_them"):
        out.append(f"наши требования {_rub(totals['to_them'])}")
    if totals.get("to_us"):
        out.append(f"требования к нам {_rub(totals['to_us'])}")
    return out


def _sentence(text: str) -> str:
    """Точка в конце — одна: «п. п.» уже кончается точкой."""
    return text if text.endswith(".") else text + "."


def _plural(count: int, one: str, few: str, many: str) -> str:
    tail = count % 100
    if 11 <= tail <= 14:
        return many
    return {1: one, 2: few, 3: few, 4: few}.get(count % 10, many)


def _pp(value: float) -> str:
    sign = "+" if value >= 0 else "−"
    return f"{sign}{abs(value) * 100:.1f}".replace(".", ",") + " п. п."


def _rub(value: float | None) -> str:
    if value is None:
        return "—"
    sign = "−" if value < 0 else ""
    amount = abs(value)
    if amount >= 1e9:
        text = f"{amount / 1e9:.2f} млрд ₽"
    elif amount >= 1e6:
        text = f"{amount / 1e6:.1f} млн ₽"
    else:
        text = f"{amount:,.0f} ₽".replace(",", " ")
    return sign + text.replace(".", ",")


def _area(value: float | None) -> str:
    return "—" if value is None else f"{value:,.0f} м²".replace(",", " ")


def _day(value: str | None) -> str:
    return _date(value).strftime("%d.%m.%Y") if value else "—"


def _title(report: dict[str, Any]) -> str:
    start, end = _date(report["start"]), _date(report["end"])
    if report["kind"] == "month":
        return f"за {_MONTHS[end.month - 1]} {end.year}"
    return f"за неделю {start:%d.%m} — {end:%d.%m.%Y}"


_PIECE_WORDS = {"Машиноместо": ("машиноместо", "машиноместа", "машиномест"),
                "Кладовая": ("кладовая", "кладовые", "кладовых")}


def _pieces(fact: dict[str, Any]) -> str:
    """«3 машиноместа, 1 кладовая» — то, что продаётся штукой."""
    out = []
    for name, count in sorted((fact.get("pieces") or {}).items()):
        words = _PIECE_WORDS.get(name, (name.lower(),) * 3)
        out.append(f"{count:.0f} {_plural(int(count), *words)}")
    return ", ".join(out)


def _stage_words(stages: dict[str, Any], bookings_word: str = "новые брони") -> list[str]:
    """«целевые звонки 7 → встречи 5 (71,4%) → …»: ступень, которой в отчётах
    нет, так и названа, а не пропущена. Встреч больше, чем звонков, — доля
    не печатается: больше 100% — не конверсия (`salesroom.MORE_MEETINGS`)."""
    out = []
    for key, word, share in (("calls", "целевые звонки", None),
                             ("meetings", "встречи", "meetings_share"),
                             ("bookings", bookings_word, "bookings_share"),
                             ("deals", "договоры", "deals_share")):
        value = stages.get(key)
        if value is None:
            out.append(f"{word} — в отчётах не названы")
            continue
        conversion = stages.get(share) if share else None
        out.append(f"{word} {float(value):.0f}" + (f" ({_pct(conversion)})" if conversion is not None else ""))
    return out


def _agent_words(agent: dict[str, Any]) -> str:
    """«Через агентов: агентские брони 1 → договоры 0 (0,0%); брокер-туров 2.»"""
    if agent.get("bookings") is None:
        text = "Через агентов: брони в отчётах не названы"
    else:
        share = agent.get("deals_share")
        text = (f"Через агентов: агентские брони {agent['bookings']:.0f} → договоры "
                f"{agent['deals']:.0f}" + (f" ({_pct(share)})" if share is not None else ""))
    if agent.get("broker_tours") is not None:
        text += f"; брокер-туров {agent['broker_tours']:.0f}"
    return text + "."


def _funnel_line(block: dict[str, Any], kind: str) -> str:
    """Воронка за период двумя путями (владелец, 24.10.2026: «Звонок — встреча
    — бронь»; 02.11.2026: «напротив брони „Агентская“. Значит это не по
    звонку»): прямой — целевые звонки → встречи → прямые брони → договоры,
    и отдельно агентские брони → договоры с брокер-турами рядом."""
    pipe = block.get("pipeline") or {}
    state = block.get("funnel") or {}
    if not pipe and not state:
        return ""
    text = f"Воронка за {PERIODS[kind]}. "
    if pipe:
        direct = pipe.get("direct") or pipe.get("total") or {}
        text += "Прямой путь: " + " → ".join(_stage_words(direct, "прямые брони")) + "."
        if pipe.get("more_meetings_text"):
            text += " " + pipe["more_meetings_text"][:1].upper() + pipe["more_meetings_text"][1:] + "."
        if pipe.get("agent"):
            text += " " + _agent_words(pipe["agent"])
        total = pipe.get("total") or {}
        if total.get("bookings") is not None:
            text += (f" Всего новых броней {total['bookings']:.0f}, договоров "
                     f"{float(total.get('deals') or 0):.0f}.")
    else:
        text += "Отчётов нет."
        if state.get("broker_tours") is not None:
            text += f" Брокер-туров {state['broker_tours']:.0f}."
    text += " В скобках — доля от предыдущей ступени; договоры — по дате подписания."
    now = ", ".join(f"{word} {state[key]:.0f}" for key, word in (
        ("bookings", "броней"), ("registering", "ДДУ на регистрации")) if state.get(key) is not None)
    if now:
        text += f" Сейчас {now}."
    days = int(pipe.get("days") or state.get("days") or 0)
    return text + f" По отчётам отдела продаж за {days} {_plural(days, 'день', 'дня', 'дней')}."


def _funnel_figure(block: dict[str, Any], kind: str) -> str:
    """Та же воронка картинкой (владелец, 24.10.2026: «нарисуй воронку
    картинкой») — из тех же чисел, что строка над ней: прямой путь и рядом
    агентский."""
    pipe = block.get("pipeline") or {}
    direct = pipe.get("direct") or pipe.get("total") or {}
    if not direct:
        return ""
    caption = "доля — от предыдущей ступени; договоры — по дате подписания"
    if pipe.get("more_meetings_text"):
        caption = pipe["more_meetings_text"] + "; " + caption
    out = charts.funnel_chart(
        f"Воронка продаж за {PERIODS[kind]}: прямой путь",
        [("Целевые звонки", direct.get("calls"), None),
         ("Встречи", direct.get("meetings"), direct.get("meetings_share")),
         ("Прямые брони", direct.get("bookings"), direct.get("bookings_share")),
         ("Договоры", direct.get("deals"), direct.get("deals_share"))],
        caption)
    agent = pipe.get("agent") or {}
    if agent.get("bookings"):
        out += charts.funnel_chart(
            f"Через агентов за {PERIODS[kind]}",
            [("Агентские брони", agent.get("bookings"), None),
             ("Договоры", agent.get("deals"), agent.get("deals_share"))],
            "договор наследует канал брони на ту же квартиру")
    return out


def _split_words(row: dict[str, Any], key: str) -> str:
    """«(прямых 1, через агентов 1)» — разбивка по каналу, если она есть."""
    direct, agent = int(row.get(f"direct_{key}") or 0), int(row.get(f"agent_{key}") or 0)
    parts = ([f"прямых {direct}"] if direct else []) + ([f"через агентов {agent}"] if agent else [])
    return " (" + ", ".join(parts) + ")" if parts else ""


def _managers_line(block: dict[str, Any]) -> str:
    """По менеджерам — тем же расчётом, что воронка отдела («и плюс
    статистика менеджеров», владелец, 24.10.2026), с разбивкой брони и
    договоров на прямые и через агентов."""
    pipe = block.get("pipeline") or {}
    if not pipe:
        return ""
    notes = list(pipe.get("notes") or [])
    managers = pipe.get("managers") or []
    text = ""
    if managers:
        text = "По менеджерам: " + ", ".join(
            f"{row['author']} — {row['bookings']} "
            f"{_plural(row['bookings'], 'новая бронь', 'новые брони', 'новых броней')}"
            f"{_split_words(row, 'bookings')} и "
            f"{row['deals']} {_plural(row['deals'], 'договор', 'договора', 'договоров')}"
            f"{_split_words(row, 'deals')}"
            for row in managers) + "."
    if notes:
        text += (" " if text else "Оговорки: ") + "; ".join(notes) + "."
    return text.strip()


# Договор относится к периоду по дате подписания: так задан план финмодели
# («Заключенные договоры»). Ежедневный отчёт отдела продаж считает по дате
# регистрации, и договор, подписанный в конце месяца, у него попадает в
# следующий (владелец, 24.10.2026: «Странно. Продажники считают не так» —
# 4 ДДУ на 178,0 млн у сводки против 6 на 291,5 у продажников; решение —
# считать по подписанию и говорить об этом).
SIGNED_BASIS = "по дате подписания"
# Знак сноски у суммы продаж на плашках; сама сноска — под плашками.
SALES_MARK = "*"
SIGNED_NOTE = ("Расхождение с отделом продаж — из-за разных дат учёта. Сводка считает "
               "продажи по дате подписания договора, как план финмодели, а отдел продаж "
               "в ежедневном отчёте — по дате регистрации. Поэтому договор, подписанный "
               "в конце месяца, у отдела продаж попадает в следующий месяц.")
# Сколько дней до начала квартала смотреть на договоры, которые отдел продаж
# может отнести к кварталу по регистрации. Даты регистрации в выгрузке
# контрактации нет, поэтому сумма «по регистрации» — верхняя граница, и
# примечание говорит «если зарегистрированы в квартале» (владелец, 24.10.2026:
# «надо в отчёте это расхождение примечанием пометить» — с цифрами).
EDGE_DAYS = salesroom.REGISTRATION_DAYS


def _signed_note(quarter: dict[str, Any], registered: dict[str, Any] | None = None) -> str:
    """Примечание о подписании и регистрации — одно на месяц и квартал.

    ``registered`` — сверка месяца (`salesroom.registration_check`): подписано
    по выгрузке договоров, зарегистрировано по отчёту отдела продаж и чем
    закрывается разница. Если сверка месяца есть и месяц — первый в квартале,
    абзац о квартале повторил бы те же договоры конца прошлого месяца и
    опускается.
    """
    month_lines = list((registered or {}).get("lines") or [])
    text = " ".join([SIGNED_NOTE] + month_lines)
    edge = quarter.get("edge") or {}
    compared = bool((registered or {}).get("signed"))
    first_of_quarter = str((registered or {}).get("month") or "")[5:7] in ("01", "04", "07", "10")
    if not edge.get("contracts") or (compared and first_of_quarter):
        return text
    days = " и ".join(_date(day).strftime("%d.%m") for day in edge["days"])
    count = int(edge["contracts"])
    total = float(quarter["fact"]["amount"]) + float(edge["amount"])
    lead = "По кварталу: сейчас это" if month_lines else "Сейчас это"
    return (f"{text} {lead} {count} "
            f"{_plural(count, 'договор', 'договора', 'договоров')} на {_rub(edge['amount'])}: "
            f"{_plural(count, 'он подписан', 'они подписаны', 'они подписаны')} {days}, в конце "
            "прошлого квартала, и сводка относит их туда. Если их зарегистрировали уже в этом "
            f"квартале, у отдела продаж квартал — {_rub(total)}, а в сводке — "
            f"{_rub(quarter['fact']['amount'])}.")


def _booked_words(item: dict[str, Any]) -> str:
    # Площадь — как в отчёте, с десятыми: по ней квартира и узнаётся.
    area = (f", {item['area']:.1f}".replace(".", ",") + " м²"
            if item.get("area") is not None else "")
    return f"кв. {item['apartment']}{area}"


def _bookings_line(block: dict[str, Any] | None, kind: str, *, stale: bool = False) -> str:
    """«Брони за неделю: из списка ушли 3 — 2 стали договорами, 1 снята без
    сделки (кв. 20, 90,2 м², держалась 12 дней)…» (владелец, 24.10.2026: «надо
    следить, сколько броней не вышло в сделку в итоге»)."""
    if not block:
        return ""
    period = block.get("period") or []
    deals = [item for item in period if item["outcome"] == "deal"]
    dropped = [item for item in period if item["outcome"] == "dropped"]
    unknown = [item for item in period if item["outcome"] == "unknown"]
    registering = [item for item in period if item["outcome"] == "registering"]
    if period:
        parts = []
        if deals:
            parts.append(f"{len(deals)} {_plural(len(deals), 'стала договором', 'стали договорами', 'стали договорами')}")
        if dropped:
            names = "; ".join(f"{_booked_words(item)}, держалась {item['days']} "
                              f"{_plural(item['days'], 'день', 'дня', 'дней')}" for item in dropped)
            parts.append(f"{len(dropped)} {_plural(len(dropped), 'снята', 'сняты', 'снято')} "
                         f"без сделки ({names})")
        if unknown:
            parts.append(f"по {len(unknown)} договора в загруженной контрактации пока нет")
        if registering:
            parts.append(f"{len(registering)} передано на регистрацию по отчёту отдела продаж")
        text = (f"Брони за {PERIODS[kind]}: из списка ушли {len(period)} — "
                + ", ".join(parts) + ".")
    elif stale:
        text = "В доступных списках за период уход броней не зафиксирован."
    else:
        text = f"Брони за {PERIODS[kind]}: из списка не ушла ни одна."
    total = block.get("total") or {}
    closed = int(total.get("deal") or 0) + int(total.get("dropped") or 0)
    if closed:
        share = int(total.get("deal") or 0) / closed
        text += (f" С {_day(block['since'])} из {closed} закрытых броней договорами стали "
                 f"{int(total.get('deal') or 0)} ({_pct(share)}), без сделки — "
                 f"{int(total.get('dropped') or 0)}.")
    held = block.get("held") or []
    if held:
        oldest = held[0]
        when = f"На {_day(block['latest'])}" if stale else "Сейчас"
        text += (f" {when} в списке {len(held)} "
                 f"{_plural(len(held), 'бронь', 'брони', 'броней')}, самая давняя — "
                 f"{_booked_words(oldest)}, с {_day(oldest['first'])} "
                 f"({oldest['days']} {_plural(oldest['days'], 'день', 'дня', 'дней')}).")
    return text


def _sales_line(label: str, fact: dict[str, Any]) -> str:
    price = (f", квартиры в среднем по {_rub(fact['price_flats'])} за м²"
             if fact.get("price_flats") else "")
    if not fact["contracts"]:
        return f"{label} договоров нет."
    word = _plural(fact["contracts"], "договор", "договора", "договоров")
    pieces = _pieces(fact)
    return (f"{label} — {fact['contracts']} {word} на {_rub(fact['amount'])}, "
            f"квартиры и помещения — {_area(fact['area'])}"
            + (f", {pieces}" if pieces else "") + f"{price}.")


def _months_label(key: str | None) -> str:
    if not key:
        return "—"
    year, month = str(key)[:7].split("-")
    return f"{_MONTHS[int(month) - 1]} {year}"


_MONTHS_SINCE = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля",
                 "августа", "сентября", "октября", "ноября", "декабря")


def _since(key: str | None) -> str:
    """«с ноября 2026» — месяц после предлога «с»."""
    if not key:
        return "—"
    year, month = str(key)[:7].split("-")
    return f"с {_MONTHS_SINCE[int(month) - 1]} {year}"


def _times(value: float | None) -> str:
    return "—" if value is None else f"{value:.2f}".replace(".", ",") + "×"


def _track_closed(track: dict[str, Any]) -> dict[str, Any] | None:
    """Последний закрытый квартал таблицы эскроу."""
    closed = [row for row in track.get("rows") or [] if row["state"] == "closed"]
    return closed[-1] if closed else None


def _against(plan: float | None, gap: float | None, name: str) -> str:
    """«план банка 70,0 млн ₽ (больше на 5,0 млн ₽)» или «план банка — нет данных»."""
    if plan is None:
        return f"{name} — нет данных"
    if gap is None:
        return f"{name} {_rub(plan)}"
    if abs(gap) < 0.5:
        return f"{name} {_rub(plan)} (как в плане)"
    return f"{name} {_rub(plan)} ({'больше' if gap > 0 else 'меньше'} на {_rub(abs(gap))})"


def _disclosure_step(escrow: dict[str, Any], month: str) -> dict[str, Any] | None:
    """Раскрытие по плану финмодели: сколько уходит с эскроу и сколько — в погашение.

    Берётся из тех же рядов, что колонка «План финмодели» (лист «КРЕДИТЫ»,
    сумма очередей): остаток на эскроу на месяц раскрытия и на следующий,
    остаток кредита на те же месяцы. Следующего месяца в плане нет — шага не
    видно, и он не придумывается.
    """
    if not month or escrow.get("state") != "ok":
        return None
    plan_escrow = escrow.get("plan_escrow") or {}
    plan_pf = escrow.get("plan_pf") or {}
    later = sorted(m for m in plan_escrow if m > month)
    if month not in plan_escrow or not later:
        return None
    after = later[0]
    before_pf, after_pf = plan_pf.get(month), plan_pf.get(after)
    return {"month": month, "next": after,
            "before": plan_escrow[month], "after": plan_escrow[after],
            "released": plan_escrow[month] - plan_escrow[after],
            "credit_before": before_pf, "credit_after": after_pf,
            "repaid": (before_pf - after_pf) if before_pf is not None and after_pf is not None
            else None}


def _disclosure_words(step: dict[str, Any] | None) -> str:
    if not step:
        return ""
    text = (f"Раскрытие эскроу, {_months_label(step['month'])}: по плану финмодели на эскроу "
            f"{_rub(step['before'])}, в {_in_month(step['next'])} — {_rub(step['after'])}: "
            f"раскрыто {_rub(step['released'])}")
    if step.get("repaid") is not None:
        text += (f", из них на погашение кредита {_rub(step['repaid'])} (остаток кредита с "
                 f"{_rub(step['credit_before'])} до {_rub(step['credit_after'])})")
    return text + (". Дальше план финмодели показывает остаток после погашения, поэтому "
                   "в квартале раскрытия он взят на месяц раскрытия, а отклонение к нему "
                   "не считается: факт, прогноз и план банка — накопленное без раскрытия.")


_MONTHS_IN = ("январе", "феврале", "марте", "апреле", "мае", "июне", "июле", "августе",
              "сентябре", "октябре", "ноябре", "декабре")


def _in_month(key: str) -> str:
    """«в сентябре 2027» — месяц после предлога «в»."""
    year, month = str(key)[:7].split("-")
    return f"{_MONTHS_IN[int(month) - 1]} {year}"


def _fm_cell(row: dict[str, Any]) -> str:
    if row.get("fm") is None:
        return "нет данных"
    if row.get("fm_at"):
        return f"{_rub(row['fm'])} (на {_months_label(row['fm_at'])}, до раскрытия)"
    return _rub(row["fm"])


def _plans_words(row: dict[str, Any]) -> str:
    fm = _against(row.get("fm"), row.get("gap_fm"), "план финмодели")
    if row.get("fm_at") and row.get("fm") is not None:
        fm += f" на {_months_label(row['fm_at'])}, до раскрытия"
    elif row.get("after_disclosure"):
        fm = "план финмодели после раскрытия — нет данных: в нём остаток после погашения кредита"
    return _against(row.get("bank"), row.get("gap_bank"), "план банка") + ", " + fm


def _track_label(row: dict[str, Any], measured_at: str) -> str:
    label = row["quarter"]
    if row.get("marks"):
        label += " — " + ", ".join(row["marks"])
    if row["state"] == "current":
        label += f" (квартал не закрыт, накоплено на {_months_label(measured_at)})"
    return label


def _escrow_track_lines(track: dict[str, Any]) -> list[str]:
    """Эскроу словами: последний закрытый квартал, текущий и квартал ввода — из
    той же таблицы по кварталам, что в документе."""
    if not track:
        return []
    if track.get("state") != "ok":
        return [track.get("reason") or "Эскроу по кварталам: данных нет."]
    rows = track["rows"]
    out = []
    closed = _track_closed(track)
    if closed:
        out.append(f"Эскроу на конец {closed['quarter']}: накоплено {_rub(closed['fact'])}; "
                   f"{_plans_words(closed)}.")
    current = next((row for row in rows if row["state"] == "current"), None)
    if current:
        text = (f"В {current['quarter']} (квартал не закрыт) на "
                f"{_months_label(track['measured_at'])} накоплено {_rub(current['fact'])}")
        if current.get("forecast") is not None:
            text += (f"; к концу квартала по прогнозу будет "
                     f"{_rub(current['forecast'])} — {_plans_words(current)}")
        out.append(text + ".")
    final = rows[-1] if rows and rows[-1]["state"] == "ahead" else None
    if final:
        when = f" ({', '.join(final['marks'])})" if final.get("marks") else ""
        if final.get("forecast") is not None:
            out.append(f"К концу {final['quarter']}{when} по прогнозу будет "
                       f"{_rub(final['forecast'])} — {_plans_words(final)}.")
        else:
            out.append(f"К концу {final['quarter']}{when}: {_plans_words(final)}; "
                       "прогноза нет — не посчитан темп поступлений.")
    if out:
        out.append(_forecast_method_words(track))
    step = _disclosure_words(track.get("disclosure"))
    if step and rows and any(row.get("after_disclosure") for row in rows):
        out.append(step)
    return out


def _shift_lines(block: dict[str, Any]) -> list[str]:
    """Прогноз Монитора отдельно от утверждённого ввода: дата, работа, эскроу к ней."""
    shift = block.get("commissioning_shift")
    if not shift:
        return []
    text = (f"По темпу работ ввод может сдвинуться на {_day(shift['date'])} (прогноз Монитора)"
            if shift.get("approved") else
            "Утверждённого срока ввода в данных Монитора нет; по темпу работ ввод — "
            f"{_day(shift['date'])} (прогноз Монитора)")
    driver = _driver_words(shift.get("driver"))
    out = [text + (f" — {driver}" if driver else "") + "."]
    escrow = block.get("escrow") or {}
    queues = escrow.get("queues") or []
    for queue in queues:
        at = queue.get("at_forecast")
        if not at:
            continue
        named = _escrow_of(queue, queues)
        # Без своего покрытия: покрытие в сводке одно — вывод таблицы погашения.
        line = (("Если ввод сдвинется, к " if shift.get("approved") else "К ")
                + f"{_day(at['date'])} по прогнозу на {named} "
                f"будет {_rub(at['keeping_escrow'])}")
        out.append(line + ".")
    return out


def _forecast_method_words(basis: dict[str, Any]) -> str:
    """Как построен прогноз эскроу — одной фразой для таблицы и текста."""
    months = basis.get("pace_months") or []
    window = (" — средний за " + ", ".join(_months_label(m) for m in months)) if months else ""
    if basis.get("settle") and basis.get("owed") is not None:
        return (f"Прогноз — накоплено на {_months_label(basis['data_month'])} "
                f"({_rub(basis.get('paid_now'))}) плюс остаток к оплате по подписанным "
                f"договорам, то есть рассрочка ({_rub(basis['owed'])}), и новые продажи по "
                f"нынешнему темпу подписания ({_rub(basis.get('sales_pace'))} в месяц{window}): "
                f"деньги приходят равномерно до ввода "
                f"({_months_label(basis['settle'])}), к вводу всё на эскроу.")
    if basis.get("pace") is None:
        return "Прогноза нет: не посчитан темп поступлений."
    return (f"Прогноз — если темп поступлений останется нынешним ({_rub(basis['pace'])} в "
            f"месяц{window}); срок ввода неизвестен, поэтому рассрочка к вводу не учтена.")


def _escrow_track_html(track: dict[str, Any]) -> str:
    """Одна таблица эскроу по кварталам: планы банка и финмодели, факт или прогноз."""
    esc = html.escape
    if not track:
        return ""
    if track.get("state") != "ok":
        return f"<p class='missing'>{esc(track.get('reason') or 'Эскроу по кварталам: данных нет.')}</p>"

    def money(value: float | None, absent: str) -> str:
        return _rub(value) if value is not None else absent

    rows = []
    for row in track["rows"]:
        rows.append([esc(_track_label(row, track["measured_at"])),
                     money(row.get("bank"), "нет данных"), esc(_fm_cell(row)),
                     money(row.get("fact"), "—"),
                     money(row.get("forecast"), "—" if row["state"] == "closed" else "нет данных"),
                     _signed_rub(row.get("gap_bank")),
                     "нет данных" if row.get("after_disclosure") else _signed_rub(row.get("gap_fm"))])
    out = [_table(["Эскроу по кварталам", "План банка", "План финмодели", "Факт",
                   "Прогноз", "К плану банка", "К плану финмодели"], rows)]
    note = ("Остаток на эскроу на конец квартала, нарастающим итогом. Факт — накоплено по "
            "графикам договоров. " + _forecast_method_words(track))
    note += (" Отклонение — факт за прошедший квартал или прогноз за текущий и будущие "
             "минус план; минус — меньше плана.")
    out.append(f"<p class='note'>{esc(note)}</p>")
    step = _disclosure_words(track.get("disclosure"))
    if step and any(row.get("after_disclosure") for row in track["rows"]):
        out.append(f"<p class='note'>{esc(step)}</p>")
    for reason in (track.get("bank_reason"), track.get("fm_reason")):
        if reason:
            out.append(f"<p class='missing'>{esc(reason)}</p>")
    return "\n".join(out)


def _by_chapter_words(parts: dict[str, Any] | None) -> str:
    """«из них по 1 главе …, по 2 главе …, по 3 главе …» — только главы с числом."""
    items = [(code, float(value)) for code, value in sorted((parts or {}).items())
             if value]
    if not items:
        return ""
    return "из них " + ", ".join(f"по {code} главе {_rub(value)}" for code, value in items)


def _reserve_inside(limit: dict[str, Any]) -> dict[str, Any] | None:
    """Резервы 2.8/2.9 сметы при финмодели — они уже внутри остатка лимита.

    У финмодели своя строка резерва пустая, и «Резерв 0 ₽» читался как «резервов
    нет» (владелец, 24.10.2026: «Резерв разве 0»). Резервы банка лежат в лимите
    главы 2 и уже вошли в остаток, поэтому их называют, но не прибавляют.
    """
    inside = limit.get("reserve_inside") if _model_basis(limit) else None
    return inside if inside and float(inside.get("total") or 0.0) > 0 else None


def _reserve_label(limit: dict[str, Any]) -> str:
    inside = _reserve_inside(limit)
    if inside is None:
        return "Резерв"
    codes = "/".join(sorted(inside.get("parts") or {}))
    return (f"Резервы банка {codes} (уже входят в остаток лимита главы "
            f"{inside.get('chapters') or '2'})")


def _reserve_value(limit: dict[str, Any]) -> float:
    inside = _reserve_inside(limit)
    return float(inside["total"]) if inside else float(limit.get("reserve") or 0.0)


def _reserve_words(limit: dict[str, Any]) -> str:
    """«резервы: Непредвиденные 209,7 млн ₽ и Удорожание 96,4 млн ₽» — по строкам книги."""
    inside = _reserve_inside(limit)
    source = inside or {"parts": limit.get("reserve_parts"), "names": limit.get("reserve_names")}
    parts = {code: float(value) for code, value in (source.get("parts") or {}).items()
             if value}
    if not parts:
        return f"резерв {_rub(limit.get('reserve'))}" if limit.get("reserve") else ""
    names = source.get("names") or {}
    pieces = [f"{names.get(code) or 'статья ' + code} {_rub(value)}"
              for code, value in sorted(parts.items())]
    word = "резерв" if len(pieces) == 1 else "резервы"
    words = f"{word}: " + " и ".join(pieces)
    if inside:
        words += f" — уже входят в остаток лимита главы {inside.get('chapters') or '2'}"
    return words


def _remaining_words(limit: dict[str, Any], borrowed: float | None = None,
                     short: bool = False) -> str:
    """Как из лимита получился остаток — словами, чтобы вычитание читалось.

    Остаток считается по статьям: лимит статьи минус всё оплаченное по ней —
    кредитом и своими деньгами, а статья с перерасходом идёт нулём. Разницу
    раскладывает Монитор (`remaining_check`); здесь она только называется.
    """
    check = limit.get("remaining_check") or {}
    paid = float(limit.get("paid_actual") or 0.0)
    if borrowed is None:
        borrowed = limit.get("paid_borrowed")
    if _model_basis(limit):
        scope = limit.get("remaining_scope") or {}
        words = (f"главы {scope.get('chapters')}: лимит {_rub(scope.get('limit'))} минус всё "
                 f"оплаченное {_rub(scope.get('paid'))}")
        borrowed = None
    else:
        words = f"лимит минус всё оплаченное {_rub(paid)}"
    if borrowed is not None:
        words += f" (кредитом {_rub(borrowed)}, своими деньгами {_rub(paid - float(borrowed))})"
    if short:
        return words
    # Поправка меньше 0,1% лимита — округление, а не отдельная строка.
    tiny = 0.001 * float(limit.get("bank_limit") or 0.0)
    if float(check.get("overpaid") or 0.0) > tiny:
        words += f"; перерасход по статьям {_rub(check['overpaid'])} остаток не уменьшает"
    gap = float(check.get("book_gap") or 0.0)
    if abs(gap) > tiny:
        words += (f"; лимиты по статьям {'больше' if gap > 0 else 'меньше'} "
                  f"общего лимита на {_rub(abs(gap))}")
    return words


def _model_basis(limit: dict[str, Any]) -> bool:
    """Потребность измерена разделами финмодели против глав 2–3 сметы.

    Владелец (24.10.2026): «сколько надо ещё денег в банке взять, чтобы
    достроить и продать (2–3 главы)»; «на плашке расписать: потребность в
    допфинансировании банка такая-то, из неё на 2 главу … а на 3 …»; «тогда
    по модели».
    """
    return (limit.get("need_basis") or "") == "model"


def _remaining_by_chapter_words(limit: dict[str, Any]) -> str:
    """«по 2 главе 1,12 млрд ₽, по 3 главе 155,4 млн ₽» — остаток лимита по главам
    (владелец, 24.10.2026: «остаток лимита лучше расписывать по главам»). Числа —
    те же, что в разбивке потребности: лимит главы минус оплаченное по ней."""
    rows = limit.get("need_by_chapter") or {}
    return ", ".join(f"по {chapter} главе {_rub(rows[chapter]['remaining'])}"
                     for chapter in sorted(rows))


def _escrow_of(queue: dict[str, Any], queues: list[dict[str, Any]]) -> str:
    """«эскроу» при одной очереди, «эскроу 1-й очереди» при нескольких.

    «Эскроу очереди «1 очередь»» читалось масло масляным, а при одной
    очереди называть её незачем (владелец, 25.10.2026).
    """
    if len(queues) <= 1:
        return "эскроу"
    name = str(queue.get("queue") or "").strip()
    number = re.fullmatch(r"(\d+)(?:-?[яй])?\s*очеред\w*", name, re.I)
    return f"эскроу {number.group(1)}-й очереди" if number else f"эскроу очереди «{name}»"


def _gap_chapters(limit: dict[str, Any]) -> list[dict[str, Any]]:
    """Дофинансирование по главам — строки водопада Монитора, не пересчёт.

    Старый снимок Монитора без `additional_financing_by_chapter` читается из
    `need_by_chapter` (там те же непокрытые доли, без месяца).
    """
    rows = limit.get("additional_financing_by_chapter")
    if rows is None:
        rows = [{"chapter": ch, "label": row.get("label") or "",
                 "label_acc": row.get("label_acc") or row.get("label") or "",
                 "amount": float(row.get("gap") or 0.0), "from": row.get("gap_from")}
                for ch, row in sorted((limit.get("need_by_chapter") or {}).items())]
    return [row for row in rows if float(row.get("amount") or 0.0) > 0]


def _gap_chapter_name(row: dict[str, Any]) -> str:
    """«на стройку по главе 2» или «по главе 4», когда у главы нет имени."""
    acc = row.get("label_acc") or row.get("label")
    return (f"на {acc} " if acc else "") + f"по главе {row['chapter']}"


def _chapter_gap_words(limit: dict[str, Any]) -> str:
    """«на стройку по главе 2 — 1,93 млрд ₽ с января 2027, …» — коротко, для «Главного»."""
    return ", ".join(f"{_gap_chapter_name(row)} — {_rub(row['amount'])}"
                     + (f" {_since(row['from'])}" if row.get("from") else "")
                     for row in _gap_chapters(limit))


def _reconciliation_lines(limit: dict[str, Any]) -> list[str]:
    """Сверка «лимит → оплачено → остаток → достроить → не хватает» — фразы Монитора."""
    import developaid_monitor_dashboard as dashboard

    return dashboard.funding_reconciliation_lines(limit, _rub)


def _funding_cash_summary(limit: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    import developaid_monitor_dashboard as dashboard

    return dashboard.funding_cash_summary(limit, model, _rub)


def _own_money_lines(limit: dict[str, Any], with_admin: bool = True, *, cash_model=None) -> list[str]:
    """«Нужно своих денег сверх сметы банка» — фразы Монитора, деньги сводки."""
    import developaid_monitor_dashboard as dashboard

    lines = dashboard.own_money_lines(limit.get("own_money"), _rub, with_reconciliation=False,
                                      with_admin=with_admin)
    if (lines and not (limit.get("own_money") or {}).get("reconciliation")
            and admin_cash.funding_summary(None, cash_model or {}, _rub).get("scope") == "unconfirmed_total"):
        lines[0] = lines[0].replace("Нужно своих денег сверх сметы банка", "По главам сметы до уточнения АХР", 1)
        lines.append(dashboard.funding_source_notes(limit)["need"])
    return lines


def _month_word(key: str | None) -> str:
    """«январь 2027»."""
    import developaid_monitor_dashboard as dashboard

    return dashboard._month_name(key)


def _budget_hint(limit: dict[str, Any]) -> list[str]:
    """Состав утверждённого бюджета, его сверка и источник — фразы Монитора."""
    import developaid_monitor_dashboard as dashboard

    return dashboard.budget_hint_lines(limit, _rub)


def _gap_note(limit: dict[str, Any]) -> str:
    """Что в сумму дофинансирования не входит — фраза Монитора, как есть."""
    return str(limit.get("additional_financing_note") or "")


def _chapter_need_words(limit: dict[str, Any]) -> str:
    """«на стройку 1,93 млрд ₽ (нужно 3,05, лимита 1,12), на коммерцию …»."""
    parts = []
    for chapter in sorted(limit.get("need_by_chapter") or {}):
        row = limit["need_by_chapter"][chapter]
        parts.append(f"на {row.get('label_acc') or row['label']} {_rub(row['gap'])} "
                     f"(нужно {_rub(row['need'])}, "
                     f"лимита {_rub(row['remaining'])})")
    return ", ".join(parts)


def _approved_need(limit: dict[str, Any]) -> dict[str, float] | None:
    """Потребность по утверждённому бюджету — из расчёта Монитора, не заново.

    РСС — то, что даёт банк; утверждённая модель — сколько надо, чтобы
    построить (владелец, 30.08.2026). Шапка Монитора считает дефицит от модели
    («лестница» `deficit_ladder.total`), а сводка показывала только дефицит по
    РСС, и утверждённого бюджета в ней не было вовсе (владелец, 21.10.2026:
    «в мониторе есть бюджет строительства по утверждённому бюджету, 6 с лишним
    млрд. Где это учтено?»).
    """
    reconciliation = limit.get("reconciliation") or (limit.get("own_money") or {}).get("reconciliation")
    if reconciliation and reconciliation.get("budget") is None:
        return None
    approved = float(reconciliation["budget"] if reconciliation else limit.get("approved") or 0.0)
    if not limit.get("known") or (approved <= 0 and not reconciliation):
        return None
    total = (limit.get("deficit_ladder") or {}).get("total")
    return {"approved": approved,
            "remaining": float(limit.get("approved_remaining") or 0.0),
            "fuel": float(limit.get("bank_remaining") or 0.0) + float(limit.get("reserve") or 0.0),
            "deficit": float(total) if total is not None else None}


def _bank_observation_rows(limit):
    bank = limit.get('bank_observations') or {}
    if bank.get('scope') != 'rss_chapters_1_2_3':
        return []
    calculation = bank.get('calculation') or {}
    return [('Лимит банка по РСС', bank.get('bank_limit')),
            ('Учтено оплат по РСС', calculation.get('paid_at_cut', bank.get('paid_actual'))),
            ('Из них заёмными средствами', bank.get('paid_borrowed')),
            ('Доступный остаток лимита по РСС', calculation.get('available_bank_limit', bank.get('available_bank_limit')))]


def _funding_text(report: dict[str, Any]) -> list[str]:
    """Строки блока «Финансирование» — одни и те же для сообщения и PDF."""
    block = report.get("funding") or {}
    if block.get("state") != "ok":
        return [block.get("reason") or "Данных нет."]
    lines = []
    for item in tiles(report):
        if item.get("group") == "additional_funding":
            lines.append(f"{item['label']}: {item['value']}. {item['note']}")
    limit = block.get("limit") or {}
    if _bank_observation_rows(limit):
        lines.extend(label+': '+_rub(value)+'.' for label, value in _bank_observation_rows(limit))
        lines.append(limit['bank_observations']['note'])
    reconciliation = limit.get("reconciliation") or (limit.get("own_money") or {}).get("reconciliation")
    if reconciliation:
        lines.extend(_own_money_lines(limit))
    elif limit.get("known"):
        lines.append(f"Лимит банка: {_rub(limit.get('bank_limit'))}; "
                     f"остаток лимитов {_rub(limit.get('bank_remaining'))}"
                     + (f" ({_remaining_by_chapter_words(limit)})"
                        if _model_basis(limit) and _remaining_by_chapter_words(limit) else "")
                     + " — "
                     f"{_remaining_words(limit, (block.get('draws') or {}).get('total'))}; "
                     + (f"{_reserve_words(limit)}." if _reserve_inside(limit) else
                        f"резерв {_rub(limit.get('reserve'))}."))
        need = _approved_need(limit)
        credit = _model_basis(limit)
        if need and credit:
            line = (f"Утверждённый бюджет: {_rub(need['approved'])}; "
                    f"на стройку и коммерцию по финмодели нужно {_rub(need['remaining'])} "
                    f"при остатке лимита глав 2–3 {_rub(need['fuel'])}")
            if need["deficit"] is not None:
                line += (f" — потребность в допфинансировании банка {_rub(need['deficit'])}: "
                         f"{_chapter_need_words(limit)}"
                         if need["deficit"] > 0 else " — хватает")
            lines.append(line + ".")
        elif need:
            line = (f"Утверждённый бюджет: "
                    f"{_rub(need['approved'])}; "
                    f"остаток потребности (бюджет минус оплаченное) {_rub(need['remaining'])} "
                    f"при лимитах статей и резерве {_rub(need['fuel'])}")
            if need["deficit"] is not None:
                line += (f" — не хватает по утверждённому бюджету {_rub(need['deficit'])}"
                         if need["deficit"] > 0 else " — хватает")
            lines.append(line + ".")
        else:
            lines.append(limit.get("reason") or "Утверждённый бюджет не загружен (нет финансовой книги): дефицит "
                         "посчитан только по РСС.")
        extra = float(limit.get("additional_financing") or 0.0)
        source = "По финмодели" if credit else "По РСС"
        if extra > 0:
            parts = _chapter_gap_words(limit)
            lines.append(f"{source} не хватает: {_rub(extra)}, "
                         f"начиная {_since(limit.get('additional_financing_from'))}"
                         + (f"; по главам: {parts}" if parts else "") + ".")
            if _gap_note(limit):
                lines.append(_gap_note(limit))
        elif credit:
            lines.append("По финмодели остатка лимита глав 2–3 хватает до конца стройки.")
        else:
            lines.append("По РСС лимитов и резерва хватает до ввода по прогнозу Монитора.")
        own_text = _own_money_lines(limit, cash_model=report.get("admin_expenses_cash"))
        if own_text:
            lines.append("Расчёт по главам сметы.")
            lines.extend(own_text)
        recon = _reconciliation_lines(limit)
        if recon:
            lines.append("Как сходится дофинансирование.")
            lines.extend(recon)
    else:
        lines.append(f"Лимит и дефицит не посчитаны: {limit.get('reason') or 'нет данных'}.")
        import developaid_monitor_dashboard as funding_dashboard
        lines.extend(funding_dashboard.funding_source_notes(limit).values())
        scope_note = (limit.get("source_dates") or {}).get("source_scope_note")
        if scope_note:
            lines.append(scope_note)
    period = PERIODS[report["kind"]]
    draws, interest = block["draws"], block["interest"]
    lines.append(f"Выборка кредита: за {period} "
                 f"{_rub(draws['period'])}, с начала месяца {_rub(draws['month'])}, "
                 f"с начала проекта {_rub(draws['total'])}.")
    if _payment_observation_note(draws):
        lines.append(_payment_observation_note(draws))
    lines.append(f"Комиссии и услуги банка: за {period} "
                 f"{_rub(interest['period'])}, с начала месяца {_rub(interest['month'])}, "
                 f"с начала проекта {_rub(interest['total'])}.")
    lines.extend(_escrow_track_lines(block.get("escrow_track") or {}))
    escrow = block.get("escrow") or {}
    if escrow.get("state") != "ok":
        lines.append(escrow.get("reason") or "Эскроу: данных нет.")
    # Покрытие эскроу — одно число на всю сводку: вывод таблицы погашения НКЛ
    # (владелец, 27.10.2026: «три разных покрытия» — 0,48×, 0,51× и «хватает»).
    lines.append(_cover_line(report))
    lines.extend(_shift_lines(block))
    words = _schedule_words(report.get("funding_schedule") or {})
    if words:
        lines.append(words)
    lines.append(f"Платежи — из отчёта РСС от {_day(block['rss'])}.")
    return lines


def _plus_rub(value: float | None) -> str:
    """Отклонение со знаком: «+12,0 млн ₽» — оплачено больше плана."""
    if value is None:
        return "—"
    return ("+" if value > 0.5 else "") + _rub(value)


def _schedule_month_words(month: dict[str, Any]) -> str:
    """«сентябрь 2026» или «октябрь 2026 (месяц не закрыт, оплачено на 25.10.2026)»."""
    label = _months_label(month["month"])
    if not month.get("closed"):
        label += f" (месяц не закрыт, оплачено на {_day(month.get('fact_at'))})"
    return label


def _schedule_words(block: dict[str, Any]) -> str:
    """Строка сообщения: как исполнен график в последнем закрытом и текущем месяце."""
    if block.get("state") != "ok":
        return ""
    parts = []
    for month in [m for m in block["months"] if not m.get("no_plan")][-2:]:
        if month.get("plan") is None:
            continue
        parts.append(f"{_schedule_month_words(month)} — оплачено {_rub(month['fact'])} "
                     f"при плане {_rub(month['plan'])} ({_pct(month.get('share'))})")
    if not parts:
        return ""
    day = _schedule_data_day(block, block["versions"][-1])
    source = (f"График финансирования от {_day(day)}" if day else
              "График финансирования (дата данных не указана)")
    return (source + " исполнен: "
            + "; ".join(parts) + ".")


def _schedule_table(head: list[str], rows: list[list[str]]) -> str:
    """Таблица раздела: последняя колонка — примечание, переносится и не распирает лист."""
    return _table(head, rows).replace("<table>", "<table class='schedule'>", 1)


def _schedule_notes(line: dict[str, Any]) -> str:
    """Примечания строки; оговорка о статье 2.6 — коротко, полностью — под таблицами."""
    notes = [note for note in line.get("notes") or [] if not note.startswith("В статье 2.6")]
    if line.get("service"):
        notes.append("в РСС здесь и офис — см. ниже")
    return html.escape("; ".join(notes))


def _schedule_data_day(block: dict[str, Any], version: str) -> str | None:
    """Известная дата данных, отдельно от ключа выбора версии графика."""
    return ((block.get("sources") or {}).get(version) or {}).get("data_date")


def _schedule_sources(block: dict[str, Any]) -> str:
    """«График взят из: финмодель (файл finance.xlsx), версия от 01.10.2026»."""
    places = block.get("sources") or {}
    if not places:
        return ""
    return "График взят из: " + "; ".join(
        f"{place['where']} (файл {place['file']}), "
        + (f"версия от {_day(place['data_date'])}" if place.get("data_date")
           else "дата данных не указана")
        for day, place in places.items()) + "."


SCHEDULE_LINE_GAP = 1_000_000.0


def _schedule_lines_total(months: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Статьи графика за все месяцы вместе: план и оплачено нарастающим итогом.

    План — только по месяцам, где он у статьи есть; нет ни в одном — «нет
    плана», а не ноль. Порядок — по величине отклонения.
    """
    total: dict[str, dict[str, Any]] = {}
    for month in months:
        for line in month["lines"]:
            item = total.setdefault(line["code"], {
                "code": line["code"], "work": line["work"], "plan": None, "fact": 0.0,
                "notes": [], "service": line.get("service")})
            if line.get("plan") is not None:
                item["plan"] = (item["plan"] or 0.0) + line["plan"]
            item["fact"] += line["fact"]
            item["notes"] += [note for note in line.get("notes") or []
                              if note not in item["notes"]]
    for item in total.values():
        item["gap"] = item["fact"] - item["plan"] if item["plan"] is not None else None
        item["share"] = item["fact"] / item["plan"] if item["plan"] else None
    return sorted(total.values(), key=lambda item: -abs(item["gap"] if item["gap"] is not None
                                                         else item["fact"]))


def _schedule_html(block: dict[str, Any]) -> str:
    """Исполнение графика финансирования: месяцы, статьи месяца, сверка «Выплачено»."""
    esc = html.escape
    if block.get("absent"):
        # Графика финансирования не загружали — сверять не с чем, раздела нет.
        return ""
    out = ["<h3>Исполнение графика финансирования</h3>"]
    if block.get("state") != "ok":
        out.append(f"<p class='missing'>{esc(block.get('reason') or 'Данных нет.')}</p>")
        return "\n".join(out)
    out.append(f"<p class='note'>План — график финансирования (лист «{funding_schedule.SHEET}»), "
               "для каждого месяца — версия, которая на него действовала. Оплачено — реестр "
               f"платежей РСС от {_day(block['rss'])}, по коду статьи. Отклонение со знаком плюс — "
               "оплачено больше плана.</p>")
    taken = _schedule_sources(block)
    if taken:
        out.append(f"<p class='note'>{esc(taken)}</p>")
    rows = []
    for month in block["months"]:
        note = []
        if month.get("no_plan"):
            day = _schedule_data_day(block, month["version"])
            note.append("плана в графике нет" + (
                f": дата данных графика {_day(day)}" if day and month.get("earlier_than_version") else ""))
        if month.get("outside"):
            note.append(f"ещё {_rub(month['outside'])} оплачено по статьям, которых нет в графике")
        if (month.get("plan") is not None and month.get("lines_plan") is not None
                and abs(month["plan"] - month["lines_plan"]) >= funding_schedule.PAID_TOLERANCE):
            note.append(f"сумма статей графика {_rub(month['lines_plan'])} не равна строке "
                        f"«ИТОГО» {_rub(month['plan'])}")
        rows.append([esc(_schedule_month_words(month)), _day(_schedule_data_day(block, month["version"])),
                     _rub(month.get("plan")), _rub(month["fact"]), _plus_rub(month.get("gap")),
                     _pct(month.get("share")), esc("; ".join(note))])
    # Итог — сумма месяцев; план без месяцев «плана нет» (владелец, 28.10.2026:
    # «Итого где строка»).
    plans = [m["plan"] for m in block["months"] if m.get("plan") is not None]
    if len(block["months"]) > 1:
        plan_sum = sum(plans) if plans else None
        fact_sum = sum(m["fact"] for m in block["months"])
        outside = sum(m.get("outside") or 0.0 for m in block["months"])
        rows.append(["<b>Итого</b>", "", _rub(plan_sum), _rub(fact_sum),
                     _plus_rub(fact_sum - plan_sum if plan_sum is not None else None),
                     _pct(fact_sum / plan_sum if plan_sum else None),
                     esc(f"ещё {_rub(outside)} оплачено по статьям, которых нет в графике")
                     if outside else ""])
    out.append(_schedule_table(["Месяц", "Дата данных графика", "План", "Оплачено", "Отклонение",
                                "Исполнено", "Примечание"], rows))
    # По статьям — одна таблица нарастающим итогом за все месяцы графика, а не
    # таблица на каждый месяц (владелец, 28.10.2026: «4!!! разных блока …
    # зачем 4 и откуда эти 4»). Видны статьи с заметным отклонением.
    lines = _schedule_lines_total(block["months"])
    shown = [line for line in lines if line["plan"] is None or line["gap"] is None
             or abs(line["gap"]) >= SCHEDULE_LINE_GAP]
    if shown:
        first, last = block["months"][0], block["months"][-1]
        upto = (_day(last["fact_at"]) if last.get("fact_at")
                else _months_label(last["month"]))
        out.append(f"<div class='sub'>По статьям графика с {esc(_months_label(first['month']))} "
                   f"по {esc(upto)}, нарастающим итогом: статьи с отклонением от "
                   f"{_rub(SCHEDULE_LINE_GAP)} и оплаты без плана</div>")
        table = [[esc(f"{line['code']} {line['work']}"), _rub(line["plan"]), _rub(line["fact"]),
                  _plus_rub(line["gap"]), _pct(line["share"]), _schedule_notes(line)]
                 for line in shown]
        # Итог — по всем статьям, и по скрытым с малым отклонением.
        plan_all = [line["plan"] for line in lines if line["plan"] is not None]
        plan_sum = sum(plan_all) if plan_all else None
        fact_sum = sum(line["fact"] for line in lines)
        table.append(["<b>Итого по всем статьям графика</b>", _rub(plan_sum), _rub(fact_sum),
                      _plus_rub(fact_sum - plan_sum if plan_sum is not None else None),
                      _pct(fact_sum / plan_sum if plan_sum else None), ""])
        out.append(_schedule_table(["Статья", "План", "Оплачено", "Отклонение", "Исполнено",
                                    "Примечание"], table))
        if len(shown) < len(lines):
            out.append(f"<p class='note'>Остальные {len(lines) - len(shown)} статей исполнены "
                       f"с отклонением меньше {_rub(SCHEDULE_LINE_GAP)}.</p>")
    check = block.get("paid_check") or {}
    if check:
        day = _schedule_data_day(block, check["at"])
        source = f"графика от {_day(day)}" if day else "графика (дата данных не указана)"
        out.append(f"<p class='note'>Колонка «Выплачено» {source}: "
                   f"{_rub(check.get('graph'))}, по реестру платежей для сверки на {_day(check['at'])} "
                   f"{_rub(check['register'])}, разница {_plus_rub(check['gap'])}.</p>")
    service = next((note for month in block["months"] for line in month["lines"]
                    for note in line["notes"] if note.startswith("В статье 2.6")), "")
    if service:
        out.append(f"<p class='note'>{esc(service)}.</p>")
    out.append(f"<p class='note'>Суммы графика: {esc(block.get('unit') or '')}.</p>")
    return "\n".join(out)


def _funding_html(report: dict[str, Any]) -> str:
    esc = html.escape
    block = report.get("funding") or {}
    if block.get("state") != "ok":
        return f"<p class='missing'>{esc(block.get('reason') or 'Данных нет.')}</p>"
    out = []
    for item in tiles(report):
        if item.get("group") == "additional_funding":
            out.append(f"<p class='note'><b>{esc(item['label'])}: {esc(item['value'])}.</b> {esc(item['note'])}</p>")
    limit = block.get("limit") or {}
    if _bank_observation_rows(limit):
        out.append(_table(['Банковские данные РСС', 'Сумма'],
                          [[label, _rub(value)] for label, value in _bank_observation_rows(limit)]))
        out.append('<p class="note">'+esc(limit['bank_observations']['note'])+'</p>')
        if limit['bank_observations'].get('calculation'):
            from developaid_funding_reconciliation import calculation_note
            out.append('<p class="note">'+esc(calculation_note(limit['bank_observations']))+'</p>')
    reconciliation = limit.get("reconciliation") or (limit.get("own_money") or {}).get("reconciliation")
    if reconciliation:
        rows = [[row["label"], (row.get("prefix", "") if row["value"] is not None else "") + _rub(row["value"])]
                for row in reconciliation["display_rows"]]
        out.append(_table(["Сверка бюджета и финансирования", "Сумма"], rows))
        admin = reconciliation.get("admin_expenses") or {}
        if admin.get("rows"):
            article = admin.get("management_article")
            admin_title = "АХР" + (f" · управленческая статья {article}" if article else "") + " в составе бюджета"
            out.append(f"<h4>{esc(admin_title)}</h4>" + _table(
                ["АХР", "Всего", "Факт модели", "План модели"],
                [[esc(row["label"]), _rub(row["total"]), _rub(row["model_fact"]), _rub(row["model_plan"])]
                 for row in admin["rows"]]))
            out.append(f"<p class='note'>{esc(admin.get('note') or '')}</p>")
        out.extend(f"<p class='note'>{esc(line)}</p>" for line in _own_money_lines(limit, with_admin=not admin))
        detail = reconciliation.get("need_breakdown") or {}
        source_rows = detail.get("display_rows") or []
        if source_rows:
            out.append("<details class='funding-work-breakdown'><summary>По работам и месяцам</summary>"
                       "<p>Итоги глав и их месяцы показаны отдельно от перечня работ. "
                       "Покрытие отдельных работ из графика ещё не разобрано и не подтверждено. "
                       "План или остаток статьи сам по себе не является её дефицитом.</p>")
            for title, kinds in (("Итоги по главам", {"chapter"}),
                                 ("Расшифровка итогов по месяцам", {"month", "past"}),
                                 ("Работы и статьи источников", {"model_article", "admin", "schedule_article"})):
                selected = [row for row in source_rows if row["kind"] in kinds]
                if selected:
                    out.append("<h4>" + title + "</h4>"
                               + _table(["Работа / глава", "Период / источник", "План источника", "К оплате", "Из лимита", "Не покрыто"],
                                        [[esc(row["name"]), esc(row["period"]), _rub(row["source_plan"]),
                                          _rub(row["to_pay"]), _rub(row["covered"]), _rub(row["uncovered"])]
                                         for row in selected]))
            out.append("</details>")
    elif limit.get("known"):
        extra = float(limit.get("additional_financing") or 0.0)
        check = limit.get("remaining_check") or {}
        rows = [["Лимит", _rub(limit.get("bank_limit"))],
                ["Оплачено с начала проекта (кредитом и своими деньгами)", _rub(limit.get("paid_actual"))]]
        rows.append(["в том числе кредитом", _rub((block.get("draws") or {}).get("total"))])
        tiny = 0.001 * float(limit.get("bank_limit") or 0.0)
        if float(check.get("overpaid") or 0.0) > tiny:
            rows.append(["Перерасход по статьям (остаток не уменьшает)", _rub(check["overpaid"])])
        if abs(float(check.get("book_gap") or 0.0)) > tiny:
            rows.append(["Лимиты по статьям против общего лимита", _signed_rub(check["book_gap"])])
        credit = _model_basis(limit)
        out.append(_table(["Лимит банка", "Сумма"], rows + [
            ["Остаток лимита глав 2–3 (лимит минус оплаченное)" if credit
             else "Остаток лимитов статей", _rub(limit.get("bank_remaining"))],
            [_reserve_label(limit), _rub(_reserve_value(limit))],
            ["Не хватает по финмодели" if credit else "Не хватает по РСС",
             (f"{_rub(extra)} {_since(limit.get('additional_financing_from'))}"
              if extra > 0 else "хватает до ввода")]]
            + ([] if credit or extra <= 0 else
               [[f"в том числе {_gap_chapter_name(row)}",
                 f"{_rub(row['amount'])} {_since(row.get('from'))}"]
                for row in _gap_chapters(limit)])))
        if extra > 0 and _gap_note(limit):
            out.append(f"<p class='note'>{esc(_gap_note(limit))}</p>")
        own_text = _own_money_lines(limit, cash_model=report.get("admin_expenses_cash"))
        if own_text:
            out.append("<p class='note'><b>Расчёт по главам сметы</b></p>"
                       + "".join(f"<p class='note'>{esc(line)}</p>" for line in own_text))
        recon = _reconciliation_lines(limit)
        if recon:
            out.append("<p class='note'><b>Как сходится дофинансирование</b></p>"
                       + "".join(f"<p class='note'>{esc(line)}</p>" for line in recon))
        need = _approved_need(limit)
        if need and credit:
            rows = [["Утверждённый бюджет", _rub(need["approved"])]]
            for chapter in sorted(limit.get("need_by_chapter") or {}):
                row = limit["need_by_chapter"][chapter]
                acc = row.get("label_acc") or row["label"]
                by_schedule = (limit.get("schedule_need") or {}).get("chapter") == chapter
                rows.append([f"Нужно на {acc} по "
                             + ("графику финансирования" if by_schedule else "финмодели"),
                             _rub(row["need"])])
                rows.append([f"Остаток лимита главы {chapter}", _rub(row["remaining"])])
                rows.append([f"Не хватает на {acc}", _rub(row["gap"])
                             + (f" {_since(row['gap_from'])}"
                                if row.get("gap_from") and float(row["gap"] or 0) > 0 else "")])
            rows.append(["Потребность в допфинансировании банка",
                         "—" if need["deficit"] is None
                         else (_rub(need["deficit"]) if need["deficit"] > 0 else "хватает")])
            out.append(_table(["Утверждённый бюджет", "Сумма"], rows))
            out.extend(f"<p class='note'>{esc(line)}</p>" for line in _budget_hint(limit))
        elif need:
            out.append(_table(["Утверждённый бюджет", "Сумма"], [
                ["Утверждённый бюджет", _rub(need["approved"])],
                ["Оплачено с начала проекта", _rub(limit.get("paid_actual"))],
                ["Остаток потребности (бюджет минус оплаченное)", _rub(need["remaining"])],
                ["Лимиты статей и резерв по РСС", _rub(need["fuel"])],
                ["Не хватает по утверждённому бюджету",
                 "—" if need["deficit"] is None
                 else (_rub(need["deficit"]) if need["deficit"] > 0 else "хватает")]]))
        else:
            out.append("<p class='missing'>" + esc(limit.get("reason") or
                       "Утверждённый бюджет не загружен (финансовая книга, нет финансовой книги): "
                       "дефицит посчитан только по РСС.") + "</p>")
    else:
        out.append(f"<p class='missing'>Лимит и дефицит не посчитаны: "
                   f"{esc(limit.get('reason') or 'нет данных')}.</p>")
        import developaid_monitor_dashboard as funding_dashboard
        out.extend("<p class='note'>" + esc(line) + "</p>"
                   for line in funding_dashboard.funding_source_notes(limit).values())
        scope_note = (limit.get("source_dates") or {}).get("source_scope_note")
        if scope_note:
            out.append("<p class='note funding-source-scope'>" + esc(scope_note) + "</p>")
    draws, interest = block["draws"], block["interest"]
    if _payment_observation_note(draws):
        out.append("<p class='missing'>" + esc(_payment_observation_note(draws)) + "</p>")
    out.append(_table(["", f"За {PERIODS[report['kind']]}", "С начала месяца", "С начала проекта"], [
        ["Выборка кредита", _rub(draws["period"]),
         _rub(draws["month"]), _rub(draws["total"])],
        ["Комиссии и услуги банка", _rub(interest["period"]),
         _rub(interest["month"]), _rub(interest["total"])]]))
    out.append(_escrow_track_html(block.get("escrow_track") or {}))
    escrow = block.get("escrow") or {}
    if escrow.get("state") != "ok":
        out.append(f"<p class='missing'>{esc(escrow.get('reason') or 'Эскроу: данных нет.')}</p>")
    out.append(f"<p class='note'><b>{esc(_cover_line(report))}</b></p>")
    out.extend(f"<p class='note warn'>{esc(line)}</p>" for line in _shift_lines(block))
    out.append(f"<p class='note'>Платежи — из отчёта РСС от {_day(block['rss'])}.</p>")
    return "\n".join(out)


def render_text(report: dict[str, Any]) -> str:
    """Сообщение для Telegram (разметка HTML) — из той же сводки, что и PDF."""
    esc = html.escape
    lines = [f"<b>Сводка по проекту «{esc(report['project'])}» {_title(report)}</b>"]

    lines += ["", "<b>Главное</b>"]
    for item in report.get("findings") or []:
        lines.append(f"• <b>{esc(item['topic'])}.</b> {esc(item['text'])}")

    lines += ["", "<b>Стройка</b>"]
    block = report.get("physical") or {}
    assessment = _report_gpr_summary(report)
    if _report_uses_owner(report):
        lines.append(esc(assessment['readiness_text']) if assessment else
                     _GPR_UNCONFIRMED)
        if block.get('state') == 'ok':
            lines.extend(esc(line) for line in _physical_notes(block))
    elif block.get("state") == "ok":
        lines.append(f"Выполнено по графику работ {_pct(block['fact'])}, "
                     f"по плану к этой дате должно быть {_pct(block['plan'])}.")
        if block.get("delta") is not None:
            lines.append(_sentence(
                f"За {PERIODS[report['kind']]} выполнение "
                f"{'выросло' if block['delta'] >= 0 else 'снизилось'} на "
                f"{_pp(abs(block['delta']))[1:]}"))
        lines.extend(esc(line) for line in _physical_notes(block))
    else:
        lines.append(esc(block.get("reason") or "Данных нет."))

    block = report.get("crew") or {}
    if block.get("state") == "ok" and block["now"]["days"]:
        now = block["now"]
        lines.append(f"Люди: в среднем {now['workers_avg']:.0f} рабочих и {now['itr_avg']:.0f} ИТР "
                     f"в день по {now['days']} отчётам, максимум {now['workers_max']:.0f}.")
    elif block.get("reason"):
        lines.append(esc(block["reason"]))
    for group in (block.get("works") or [])[:4]:
        shown = "; ".join(entry["line"] + _work_contract_text(entry)
                          for entry in group["lines"][:3])
        more = len(group["lines"]) - 3
        lines.append(esc(f"Работы {group['contractor']}: {shown}"
                         + (f" и ещё {more}" if more > 0 else "") + "."))
    if block.get("contract_link_warning"):
        lines.append(esc(block["contract_link_warning"]))
    chosen = len((report.get("photos") or {}).get("items") or [])
    if chosen:
        lines.append(f"Фото со стройки: {chosen} — в PDF.")
    breakdown = (report.get("physical") or {}).get("breakdown") or {}
    for row in breakdown.get("laggards", [])[:3]:
        lines.append(esc(f"Отстаёт: {row['name']}"
                         + (f" ({row['object']})" if row["object"] else "")
                         + f" — {_pct(row['fact'])} при плане {_pct(row['plan'])}."))

    lines.extend(esc(line) for line in report_gantt.text_lines(report.get("gantt") or {}))

    lines += ["", "<b>Продажи</b>"]
    escrow_total = _escrow_total_tile(report)
    lines.append(esc(f"{escrow_total['label']}: {escrow_total['value']}. {escrow_total['note']}"))
    block = report.get("sales") or {}
    if block.get("state") == "ok":
        lines.append(_sales_line(f"За {PERIODS[report['kind']]}", block["period"]))
        month = block["month"]
        if month.get("fm"):
            lines.append(f"План финмодели на месяц — {_rub(month['fm']['amount'])} "
                         f"({_area(month['fm']['area'])}), продано с начала месяца на "
                         f"{_rub(month['fact']['amount'])} ({_area(month['fact']['area'])}).")
        quarter = block["quarter"]
        lines.append(_sales_line(f"С начала квартала ({_quarter_name(quarter['key'])})", quarter["fact"]))
        if quarter.get("fm"):
            lines.append(f"План финмодели на квартал — {_rub(quarter['fm']['amount'])} "
                         f"({_area(quarter['fm']['area'])}).")
        if quarter.get("bank"):
            lines.append(f"План банка на квартал — {_rub(quarter['bank']['amount'])} "
                         f"({_area(quarter['bank'].get('area'))}).")
        elif quarter.get("bank_reason"):
            lines.append(esc(quarter["bank_reason"]))
        if _pace_average_line(block.get("pace") or []):
            lines.append(esc(_pace_average_line(block.get("pace") or [])))
        if block.get("funnel") or block.get("pipeline"):
            lines.append(esc(_funnel_line(block, report["kind"])))
        if _managers_line(block):
            lines.append(esc(_managers_line(block)))
        if block.get("booking_warning"):
            lines.append(esc(block["booking_warning"]))
        if block.get("bookings"):
            lines.append(esc(_bookings_line(block["bookings"], report["kind"], stale=bool(block.get("booking_warning")))))
        lines.append(esc(_signed_note(quarter, block.get("registered"))))
        if block.get("stale"):
            lines.append(f"Внимание: договоры загружены {_day(block['uploaded'])}, "
                         "более поздние сделки в сводку не попали.")
    else:
        lines.append(esc(block.get("reason") or "Данных нет."))

    lines += ["", "<b>Финансирование</b>"]
    admin = report.get("admin_expenses") or admin_expenses.unavailable("Расшифровка АХР не получена.")
    lines.append("<b>Административные расходы</b>")
    cash = report.get('admin_expenses_cash') or {}
    lines.extend(f"{esc(item['label'])}: {esc(item['value'])}. {esc(item['note'])}"
                 for item in admin_cash.tiles(cash))
    lines.append(esc(admin_expenses.NOTE))
    lines.append(esc(admin_expenses.BANK_NOTE))
    lines += [esc(line) for line in _funding_text(report)]
    lines.append(esc("Погашение кредитов: " + credit_main(report.get("credit_due") or {})))

    lines += ["", "<b>Бюджет месяца</b>"]
    block = report.get("budget") or {}
    if block.get("state") in {"ok", "partial"}:
        month = _date(block["month"])
        name = f"{_MONTHS[month.month - 1]} {month.year}"
        for line in block["lines"]:
            if line.get("plan") is not None and line.get("fact") is None:
                lines.append(f"{line['label']} за {name}: план {_rub(line['plan'])}, "
                             "оплат в РСС нет.")
            elif line.get("plan") is not None:
                lines.append(f"{line['label']} за {name}: план {_rub(line['plan'])}, "
                             f"оплачено {_rub(line['fact'])}, "
                             f"осталось {_rub(line['remaining'])}"
                             + (f" — {line['note']}." if line.get("note") else "."))
            else:
                lines.append(f"{line['label']} за {name}: оплачено {_rub(line['fact'])}.")
        if block.get("reason"):
            lines.append(esc(block["reason"]))
        lines.append(f"Оплаты взяты из отчёта РСС от {_day(block['rss'])}.")
    else:
        lines.append(esc(block.get("reason") or "Данных нет."))

    lines += ["", "<b>Общая информация</b>"]
    lines.extend(_legal_lines(report.get("legal") or {}))
    block = report.get("notes") or {}
    if block.get("state") != "ok":
        lines.append(esc(block.get("reason") or "Данных нет."))
    elif not block.get("open") and not block.get("closed"):
        lines.append("Открытых вопросов нет, за период записей не было.")
    else:
        for note in block.get("open") or []:
            mark = " (новое)" if note.get("changed") else ""
            lines.append(f"• <b>{esc(note['topic'])}</b>{mark}: {esc(note['text'])} "
                         f"— {_day(note['at'])}, {esc(note['author'])}.")
        for note in block.get("closed") or []:
            lines.append(f"• <b>{esc(note['topic'])}</b> — вопрос закрыт: "
                         f"{esc(note['text'])} — {_day(note['at'])}, {esc(note['author'])}.")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Документ для PDF и для просмотра на странице
# --------------------------------------------------------------------------

REPORT_STYLE = """
.credit-financing-scenario{max-width:100%;overflow-wrap:anywhere}.credit-table-scroll{max-width:100%;overflow-x:auto}table.credit-due{min-width:820px}
@media print{.credit-table-scroll{overflow:visible}table.credit-due{min-width:0;table-layout:fixed;width:100%;font-size:8px;break-inside:auto}table.credit-due :is(th,td){white-space:normal;overflow-wrap:anywhere;min-width:0;padding:4px 2px}table.credit-due td:first-child,table.credit-due th:first-child{position:static}}

.report-source-screen{margin:10px 0;color:#5b6b7d}
.report-source-screen>summary{cursor:pointer;font-size:11px}
.executive-action{padding:9px 12px;background:#fff6e6;border-left:3px solid #d59c38;font-size:12px;line-height:1.5}
.executive-facts{padding-left:18px;font-size:13px;line-height:1.5}
.executive-source-state{font-size:12px;line-height:1.5}

body{font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#17202a;font-size:11.5px;line-height:1.4;margin:0}
h1{font-size:20px;margin:0 0 2px;color:#0f2a4d}
h2{break-after:avoid;page-break-after:avoid;font-size:15px;color:#1f4e8c;margin:20px 0 8px;border-bottom:2px solid #1f4e8c;padding-bottom:3px}
h3{break-after:avoid;page-break-after:avoid;font-size:12px;margin:14px 0 4px;color:#17202a}
.sub{color:#5b6b7d;font-size:11px;margin-bottom:8px}
table{border-collapse:collapse;width:100%;margin:4px 0 6px;break-inside:avoid;page-break-inside:avoid}
tr{break-inside:avoid;page-break-inside:avoid}
th,td{border-bottom:1px solid #e1e6ec;padding:4px 6px;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
th:first-child,td:first-child{text-align:left;white-space:normal;min-width:110px}
.keep{break-inside:avoid;page-break-inside:avoid}th{background:#eef2f7;font-weight:600;color:#334155;border-bottom:1px solid #c5cfdb}
.neg{color:#b42318;font-weight:600}
.photos{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin:6px 0}
figure.photo{margin:0;break-inside:avoid;page-break-inside:avoid}figure.photo img{width:100%;height:230px;object-fit:cover;border-radius:4px;border:1px solid #d6dde6;display:block}
figure.photo figcaption{font-size:10.5px;margin-top:3px}
table.legal td{vertical-align:top;text-align:left;white-space:normal}
table.schedule td:last-child,table.schedule th:last-child{text-align:left;white-space:normal;color:#5b6b7d;font-size:10.5px}table.legal td:first-child{width:24%}table.legal td:last-child{text-align:right}
table.works td,table.works th{vertical-align:top;white-space:normal;overflow-wrap:anywhere}table.works td:nth-child(2),table.works th:nth-child(2){text-align:left}table.works td:nth-child(3){color:#5b6b7d;font-size:10.5px}
table.works.contract-works{table-layout:fixed;width:100%;min-width:780px}
table.works.contract-works th:first-child,table.works.contract-works td:first-child{min-width:0}
.work-contract-scroll{max-width:100%;overflow-x:auto}
@media print{.work-contract-scroll{overflow:visible}table.works.contract-works{min-width:0;break-inside:auto;page-break-inside:auto}}
.contract-performance-scroll{max-width:100%;overflow-x:auto}
table.contract-performance{table-layout:fixed;min-width:680px;font-size:10.5px;break-inside:auto;page-break-inside:auto}
table.contract-performance th,table.contract-performance td{min-width:0;text-align:left;vertical-align:top;white-space:normal;overflow-wrap:anywhere;padding:6px 8px}
.contract-caption{font-size:10px;color:#5b6b7d;margin-top:4px}
.contract-performance-details{font-size:10px;color:#5b6b7d;margin-top:5px}
.contract-performance-details summary{cursor:pointer}.contract-performance-details ul{padding-left:15px}
@media screen and (max-width:700px){
 .contract-performance-scroll{overflow:visible}
 table.contract-performance{display:block;min-width:0;width:100%;font-size:13px;line-height:1.4}
 table.contract-performance>colgroup,table.contract-performance>thead{display:none}
 table.contract-performance>tbody{display:block}
 table.contract-performance>tbody>tr{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr);gap:14px 12px;border:1px solid #d6dde6;border-radius:6px;padding:12px;margin:0 0 12px}
 table.contract-performance>tbody>tr>td{display:block;min-width:0;border:0;padding:0}
 table.contract-performance>tbody>tr>td::before{content:attr(data-label);display:block;font-size:12px;font-weight:600;color:#5b6b7d;margin-bottom:4px}
 .contract-performance .contract-caption,.contract-performance-details{font-size:12px}
}
@media print{.contract-performance-scroll{overflow:visible}table.contract-performance{min-width:0;font-size:9px}table.contract-performance thead{display:table-header-group}.contract-performance .contract-caption{font-size:8.5px}.contract-performance-details{display:none}}
table.articles tr.chapter td{background:#f4f7fb;font-weight:600}
table.articles tr.total td{border-top:2px solid #1f4e8c;font-weight:600}
table.articles tr.over td{background:#fdecea}table.articles tr.left td{background:#fff6dd}
.note{color:#5b6b7d;font-size:10.5px;margin:4px 0;overflow-wrap:anywhere}.warn{color:#9a5b00}.missing{color:#9a5b00;font-style:italic}
.item{margin:4px 0}.item b{font-weight:600}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:12px 0 4px}
.tile{min-width:0;overflow-wrap:anywhere;border:1px solid #d6dde6;border-top:4px solid #1f4e8c;border-radius:4px;padding:7px 9px;break-inside:avoid;background:#fff}
.tile.good{border-top-color:#2e7d32}.tile.bad{border-top-color:#b42318;background:#fff8f7}.tile.missing{border-top-color:#9aa5b1}
.tile .k{font-size:10px;color:#5b6b7d;text-transform:uppercase;letter-spacing:.02em}
.tile .v{font-size:20px;font-weight:700;margin:2px 0;color:#0f2a4d}.tile.bad .v{color:#b42318}.tile.missing .v{font-size:13px;color:#7b8794;font-weight:600}
.tile .n{font-size:10px;color:#475569}
.tile .k .i{display:inline-block;width:12px;height:12px;line-height:12px;border-radius:50%;border:1px solid #5b6b7d;text-align:center;font-size:9px;font-style:italic;text-transform:none;cursor:help}
@media print{.tile .k .i{display:none}}
.gpr-broader-physical>summary{cursor:pointer;font-size:12px;color:#526277;margin:10px 0}
.dependency-timeline,.corpus-gpr-source{max-width:100%;overflow-wrap:anywhere}
@media print{.dependency-timeline svg{min-width:0!important}.corpus-gpr-source table{min-width:0!important;table-layout:fixed;break-inside:auto;page-break-inside:auto}.corpus-gpr-source td,.corpus-gpr-source th{white-space:normal;overflow-wrap:anywhere;min-width:0}}
ul.findings{margin:6px 0;padding-left:18px}ul.findings li{margin:5px 0;padding-left:2px}
ul.findings li.bad::marker{color:#b42318}ul.findings li.missing{color:#5b6b7d}
ul.findings li b{font-weight:700}ul.findings li.bad b{color:#b42318}
.finding .source{color:#7b8794;font-size:10px}
.pagebreak{break-after:page;page-break-after:always}
h2.block{break-before:page;page-break-before:always}h2.block.first{break-before:auto;page-break-before:auto}
ol.toc{margin:6px 0 10px;padding-left:22px;columns:2;column-gap:24px}ol.toc li{margin:2px 0;break-inside:avoid}ol.toc a{color:#1f4e8c;text-decoration:none}
section{break-inside:auto}
.switch-charts .switch{display:none}
figure.chart{margin:10px 0 6px;break-inside:avoid;page-break-inside:avoid}figure.chart figcaption{font-size:11.5px;color:#17202a;margin-bottom:3px;font-weight:600}
svg.chart{display:block;max-width:100%}
.credit-status{padding:6px 9px;border-radius:4px;background:#f4f7fb;margin:6px 0}.credit-status.bad{background:#fdecea}.credit-status.warn{background:#fff6dd}.credit-status.good{background:#eaf5ec}
table.credit-table tr.loan td{color:#5b6b7d;font-size:10.5px;border-bottom:1px dotted #e1e6ec}table.credit-table tr.loan td:first-child{padding-left:16px}table.credit-table th{white-space:normal}
table.credit-due th{white-space:normal}table.credit-due th.grp{text-align:center;border-left:2px solid #c5cfdb}table.credit-due td.short{color:#b42318;font-weight:600}table.credit-due td.ok{color:#2e7d32}table.credit-due tr.total td{border-top:2px solid #1f4e8c;font-weight:600}table.credit-due td:first-child,table.credit-due th:first-child{position:sticky;left:0;z-index:1;text-align:left}table.credit-due td:first-child{background:#fff}
table.credit-top td:last-child{text-align:left;white-space:normal}details.how summary,.credit details>summary{cursor:pointer;color:#1f4e8c}.credit details{margin:6px 0}details.how div{white-space:normal;font-size:10.5px;max-width:520px}
"""


def _month_name(key: str) -> str:
    """«2026-10» → «октябрь 2026»."""
    year, month = str(key).split("-")[:2]
    return f"{_MONTHS[int(month) - 1]} {year}"


def _quarter_name(key: str) -> str:
    """«2026 Q4» → «4 квартал 2026»."""
    year, number = str(key).split(" Q")
    return f"{number} квартал {year}"


def _row(cells: list[str], head: bool = False) -> str:
    tag = "th" if head else "td"
    return "<tr>" + "".join(f"<{tag}>{cell}</{tag}>" for cell in cells) + "</tr>"


def _table(head: list[str], rows: list[list[str]]) -> str:
    return "<table>" + _row(head, True) + "".join(_row(row) for row in rows) + "</table>"


def _breakdown_html(breakdown: dict[str, Any], kind: str, charts_shown: bool = True) -> str:
    esc = html.escape
    out = []
    sections = breakdown.get("sections") or []
    if len(sections) > 1:
        out.append("<h3>По разделам графика работ</h3>")
        out.append(_table(["Раздел", "План к дате", "Выполнено", "Отставание",
                           f"Прирост за {PERIODS[kind]}"], [
            [esc(row["section"]), _pct(row["plan"]), _pct(row["fact"]), _pp(row["lag"]),
             _pp(row["delta"]) if row.get("delta") is not None else "—"]
            for row in sections[:12]]))
        shown = sections[:8]
        if charts_shown:
            out.append(charts.bar_chart(
                "Разделы графика: план и факт выполнения", [row["section"][:22] for row in shown],
                [{"name": "План", "values": [row["plan"] * 100 for row in shown]},
                 {"name": "Факт", "values": [row["fact"] * 100 for row in shown]}], "%", digits=0))
    if breakdown.get("laggards"):
        total = breakdown["laggards_total"]
        out.append(f"<h3>Больше всего отстают (с отставанием {total} "
                   f"{_plural(total, 'работа', 'работы', 'работ')})</h3>")
        out.append(_table(["Работа", "Объект", "План к дате", "Выполнено", "Отставание", "Окончание по плану"], [
            [esc(row["name"]), esc(row["object"]), _pct(row["plan"]), _pct(row["fact"]),
             _pp(row["lag"]), _day(row["finish"])] for row in breakdown["laggards"]]))
    if breakdown.get("stalled"):
        out.append(f"<h3>Без прироста за {PERIODS[kind]} ({breakdown['stalled_total']})</h3>")
        out.append("<p class='note'>План работы за период вырос, а процент выполнения тот же, "
                   "что на начало периода.</p>")
        out.append(_table(["Работа", "Объект", "План к дате", "Выполнено"], [
            [esc(row["name"]), esc(row["object"]), _pct(row["plan"]), _pct(row["fact"])]
            for row in breakdown["stalled"]]))
    elif breakdown and not breakdown.get("stalled_known"):
        out.append("<p class='note'>Работы без прироста не выделены: на начало периода не было "
                   "графика с процентами.</p>")
    return "\n".join(out)


def _crew_html(block: dict[str, Any], kind: str) -> str:
    esc = html.escape
    if block.get("state") != "ok":
        return f"<p class='missing'>{esc(block.get('reason') or 'Данных нет.')}</p>"
    now, before = block["now"], block["previous"]
    out = []
    if not now["days"]:
        out.append(f"<p class='missing'>За период ни одного отчёта со стройки; последний — "
                   f"от {_day(block.get('last_report'))}.</p>")
    else:
        def num(value: float | None) -> str:
            return "—" if value is None else f"{value:.0f}"

        out.append(_table(["", f"За {PERIODS[kind]}", "Предыдущий такой же период"], [
            ["Дней с отчётом", f"{now['days']} из {block['period_days']}", str(before["days"])],
            ["Рабочих в среднем в день", num(now["workers_avg"]), num(before["workers_avg"])],
            ["Рабочих максимум", num(now["workers_max"]), num(before["workers_max"])],
            ["ИТР в среднем в день", num(now["itr_avg"]), num(before["itr_avg"])]]))
        if block.get("by_contractor"):
            out.append(_table(["Подрядчик", "Рабочих в среднем", "ИТР в среднем", "Дней в отчётах"], [
                [esc(row["name"]), f"{row['workers_avg']:.0f}", f"{row['itr_avg']:.0f}",
                 str(row["days"])] for row in block["by_contractor"]]))
    series = block.get("series") or []
    if any(point["workers"] is not None for point in series):
        out.append(charts.line_chart(
            "Рабочих на площадке по дням (пропуск — дня без отчёта)",
            [_date(p["day"]).strftime("%d.%m") for p in series],
            [{"name": "Рабочие", "values": [p["workers"] for p in series]}],
            "чел.", label_every=charts.every(len(series))))
    out.append("<p class='note'>Плановой численности в графике работ нет — сравнение с "
               "планом не приводится.</p>")
    return "\n".join(out)


def _work_contract_text(entry: dict[str, Any]) -> str:
    if "contract_links" not in entry:
        return ""
    links = entry.get("contract_links") or []
    if not links:
        return " (" + _work_contract_missing(entry) + ")"
    text = "; ".join(f"{link['label']}: {_work_contract_progress(link)}; "
                     f"{_work_contract_forecast(link)}" for link in links)
    if entry.get("contract_match_reason"):
        text += "; " + _work_contract_missing(entry)
    return " (" + text + ")"


def _work_contract_missing(entry: dict[str, Any]) -> str:
    candidates = entry.get("contract_candidates") or []
    reason = entry.get("contract_match_reason") or "Договор не уточнён"
    if candidates:
        return reason + " " + ", ".join(str(item["label"]) for item in candidates)
    return reason


def _work_statement_sources(link: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """The registry already owns these qualified monetary percentages."""
    known = []
    for index, source in enumerate(link.get("reported_performance_sources") or [], start=1):
        value = source.get("completion_ratio")
        if (source.get("amount_scope") == "statement"
                and source.get("future_periods_excluded") is False
                and source.get("monetary_comparable") is True
                and isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value)):
            known.append((index, source))
    return known


def _work_statement_percentages(link: dict[str, Any]) -> str:
    """Format the registry's qualified source ratios without recomputing them."""
    known = _work_statement_sources(link)
    if not known:
        return ""
    years = [source.get("period_year") for _, source in known]
    parts = []
    for index, source in known:
        year = source.get("period_year")
        label = (str(year) if type(year) is int and years.count(year) == 1 else
                 f"{year}, ведомость {index}" if type(year) is int else f"Ведомость {index}")
        parts.append(f"{label} — {_pct(source['completion_ratio'])}")
    return "По стоимости ведомостей: " + "; ".join(parts)


def _work_closing_summary(link: dict[str, Any]) -> bool:
    return (link.get("source_kind") == "closing_summary" or
            (link.get("progress") or {}).get("origin") in {"dated_closing_summary", "closing_summary_statement"})


def _work_contract_metric(link: dict[str, Any]) -> dict[str, Any]:
    """Select the existing qualified observation, including explicit unknowns."""
    progress = link.get("progress") or {}
    statement = link.get("statement_progress") or {}
    summary = link.get("summary_progress") or {}
    selected = progress or (summary if summary.get("state") == "known" else
                            statement if statement.get("state") == "known" else {})
    if selected.get('ratio') is not None:
        return selected
    if not progress and link.get('completion_ratio') is not None:
        return {'ratio': link['completion_ratio'], 'basis_label':
                'суммы КС-2 по сводной' if _work_closing_summary(link) else 'суммы договора'}
    return selected


def _work_contract_progress(link: dict[str, Any], *, include_change: bool = True,
                            include_reason: bool = True) -> str:
    progress = link.get("progress") or {}
    statement, summary = link.get('statement_progress') or {}, link.get('summary_progress') or {}
    selected = _work_contract_metric(link)
    if selected.get("ratio") is not None:
        basis = selected.get("basis_label") or ("суммы КС-2 по сводной" if _work_closing_summary(link) else "по накопительным")
        label = f"{_pct(selected['ratio'])} {basis}"
        if (link.get('amount_documents') and selected.get('basis') in {'statement', 'statement_union'}
                and selected.get('planned') is not None):
            label += f" (база {_rub(selected['planned'])})"
        delta = selected.get("delta_percent_points")
        if include_change and selected.get("comparison_state") == "comparable" and delta is not None:
            change = "Корректировка" if selected.get("change_kind") == "correction" else "Изменение"
            delta_text = f"{delta:+.1f}".replace('.', ',')
            label += f". {change} {delta_text} п.п. за {selected.get('period_days')} дн."
        if link.get("scope_note"):
            label += ". " + str(link["scope_note"])
        return label
    sources = _work_statement_percentages(link)
    reason = progress.get("reason") or summary.get("why") or statement.get("why")
    if sources or reason or progress or statement or summary:
        label = sources or "Доля неизвестна"
        if include_reason:
            label += ". " + str(reason or "Общий процент по ведомостям не подтверждён.")
        if link.get("scope_note"):
            label += ". " + str(link["scope_note"])
        return label
    if link.get("amount") is None or link["amount"] <= 0:
        return "Доля неизвестна: нет полной суммы договора"
    if link.get("completed") is None:
        return "Доля неизвестна: нет выполнения на дату"
    return "Доля неизвестна: суммы несопоставимы"


def _work_contract_forecast(link: dict[str, Any]) -> str:
    risk = link.get("risk") or {}
    progress = link.get("progress") or {}
    summary = _work_closing_summary(link)
    finish, delay = risk.get("forecast_finish"), risk.get("delay_days")
    if finish:
        text = f"Прогноз закрытия по сводной: {_day(finish)}" if summary else f"Окончание {_day(finish)}"
        if delay and delay > 0:
            return text + f". Задержка {int(delay)} дн."
        return text + (". В срок" if link.get("deadline") else ". Срок договора не указан")
    if risk.get("status") == "done":
        return "Закрыто по КС-2 из сводной" if summary else "Выполнено по накопительной"
    prefix = f"Срок прошёл на {int(delay)} дн. " if risk.get("status") == "overdue" and delay else ""
    if summary:
        reason = ((progress.get("reason") or (link.get("summary_progress") or {}).get("why"))
                  if progress.get("ratio") is None else None)
        return prefix + "Прогноз закрытия не рассчитан. " + str(reason or
            "Нужны сопоставимые датированные КС-2 из сводной.")
    statement = link.get("statement_progress") or {}
    source_observation = (progress.get("origin") == "cumulative_statement"
                          or (progress.get("ratio") is None
                              and (progress or link.get("completion_ratio") is None)
                              and (progress or statement or _work_statement_percentages(link))))
    observation = link.get("observation_forecast") or {}
    if source_observation and observation.get("scope") == "uploaded_statements":
        if observation.get("eligible") is True and observation.get("forecast_finish"):
            return prefix + f"Ориентир 100% стоимости ведомостей: {_day(observation['forecast_finish'])}. По снимкам."
        if observation.get("reason"):
            return prefix + "Прогноз не рассчитан. " + str(observation["reason"])
    if source_observation:
        reason = ((progress.get("reason") or statement.get("why")) if progress.get("ratio") is None else None)
        return prefix + "Прогноз не рассчитан. " + str(reason or
            "Нужен темп изменения стоимости ведомостей по сопоставимым снимкам.")
    if link.get("amount") is None or link["amount"] <= 0:
        why = "нет полной суммы договора"
    elif link.get("completed") is None:
        why = "нет выполнения на дату"
    elif "НДС" in str(risk.get("reason") or ""):
        why = "суммы с разным НДС"
    elif "нет положительного выполнения" in str(risk.get("reason") or ""):
        why = "в последних периодах нет выполнения"
    elif "100 лет" in str(risk.get("reason") or ""):
        why = "текущего темпа недостаточно для окончания работ"
    else:
        why = "нет свежих данных о темпе"
    return prefix + "Прогноз неизвестен: " + why


def _works_html(block: dict[str, Any], kind: str) -> str:
    """Выполненные работы за период — как их назвали прорабы в отчётах бота."""
    esc = html.escape
    if block.get("state") != "ok":
        return ""
    title = f"<h3>Выполненные работы за {PERIODS[kind]} — по ежедневным отчётам со стройки</h3>"
    groups = block.get("works") or []
    if not groups:
        days = (block.get("now") or {}).get("days")
        why = ("в отчётах за период нет раздела «По работам»" if days
               else "за период не было ни одного отчёта со стройки")
        return title + f"<p class='missing'>Работы не перечислены: {why}.</p>"
    rows = []
    linked = any("contract_links" in entry for group in groups for entry in group["lines"])
    for group in groups:
        for index, entry in enumerate(group["lines"]):
            dates = ", ".join(_date(day).strftime("%d.%m") for day in entry["days"])
            cells = [f"<b>{esc(group['contractor'])}</b>" if index == 0 else "",
                     esc(entry["line"]), dates]
            if linked:
                links = entry.get("contract_links") or []
                cells.append("<br>".join(
                    # A relative URL works on screen but vanishes as a PDF
                    # annotation when Chromium prints an in-memory document.
                    f"<a href='https://developaid.ru{esc(link['href'], quote=True)}'>{esc(link['label'])}</a>"
                    if str(link.get("href") or "").startswith("/monitor#tab=contracts&")
                    else esc(link["label"]) for link in links)
                             if links else esc(_work_contract_missing(entry)))
                cells.append("<br>".join(esc(_work_contract_progress(link)) for link in links) if links else "—")
                cells.append("<br>".join(esc(_work_contract_forecast(link)) for link in links) if links else "—")
                if links and entry.get("contract_match_reason"):
                    cells[-3] += "<br>" + esc(_work_contract_missing(entry))
            rows.append(cells)
    headings = ["Подрядчик", "Работы", "Дни в отчётах"] + (["Договор", "Выполнение, %", "Прогноз срока"] if linked else [])
    warning = ("<p class='missing'>" + esc(block["contract_link_warning"]) + "</p>"
               if block.get("contract_link_warning") else "")
    table = ("<table class='works contract-works'><colgroup>"
             + "".join(f"<col style='width:{width}%'>" for width in (14, 26, 9, 15, 16, 20))
             + "</colgroup>" if linked else "<table class='works'>")
    return (title + warning + ("<div class='work-contract-scroll' tabindex='0' aria-label='Работы и договоры'>" if linked else "")
            + table + _row(headings, True)
            + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
            + "</table>" + ("</div><p class='note'>Денежное выполнение и прогноз показаны "
                            "в пределах указанного источника.</p>" if linked else ""))


def _photos_html(block: dict[str, Any], kind: str) -> str:
    """Compressed daily selection; unreadable chosen photos have visible reasons."""
    esc = html.escape
    items = block.get("items") or []
    skipped = block.get('skipped') or []
    if not items and not skipped:
        return ""
    notice = '<p class="note">'+esc(block['notice'])+'</p>' if block.get('notice') else ''
    problems = ('<ul class="photo-problems">'+''.join('<li>'+esc(_day(item.get('day')))+': '+esc(item['reason'])+'</li>'
                 for item in skipped)+'</ul>') if skipped else ''
    cells = []
    for item in items:
        note = " · ".join(part for part in (_date(item["day"]).strftime("%d.%m.%Y"),
                                            item.get("author") or "") if part)
        caption = (f"{esc(item['caption'])}<br>" if item.get("caption") else "")
        cells.append(f"<figure class='photo'><img src='{item['src']}' alt='{esc(item.get('caption') or 'фото со стройки')}'>"
                     f"<figcaption>{caption}<span class='note'>{esc(note)}</span></figcaption></figure>")
    return (f"<h3>Фото со стройки за {PERIODS[kind]}</h3>"+notice+problems+"<div class='photos'>"
            + "".join(cells) + "</div>")


def _month_elapsed(month: datetime.date, end: datetime.date) -> float:
    days = ((month.replace(day=28) + datetime.timedelta(days=4)).replace(day=1) - month).days
    return min(1.0, max(0.0, ((end - month).days + 1) / days))


def _budget_forecast(block: dict[str, Any], end: datetime.date) -> list[dict[str, Any]]:
    """Сколько оплатят к концу месяца, если темп с начала месяца сохранится."""
    elapsed = _month_elapsed(_date(block["month"]), end)
    out = []
    for line in block.get("lines") or []:
        # Служба заказчика: факт РСС шире плана (см. примечание строки) —
        # прогноз против плана был бы ложной тревогой.
        # Земля и АХР платятся разово, темп месяца к ним не применим.
        if (not line.get("plan") or not elapsed
                or line["key"] in {"service", "land", "admin"}):
            continue
        forecast = line["fact"] / elapsed
        out.append({"label": line["label"], "plan": line["plan"], "fact": line["fact"],
                    "forecast": forecast, "gap": forecast - line["plan"]})
    return out


# Меры темпа продаж — одна таблица для кнопок и графиков. Порядок — порядок
# кнопок; первая мера открыта на странице.
PACE_MEASURES = (
    ("area", "м²", "м² договоров", 1.0, 0),
    ("units", "лоты", "лотов всех типов (квартиры, помещения, машиноместа, кладовые)", 1.0, 0),
    ("amount", "млн ₽", "сумма договоров, млн ₽", 1e6, 1),
)


# Подписи пунктирных средних в легенде графика темпа.
PACE_AVERAGE_NAMES = {"pace": "Средний темп с начала продаж",
                      "price": "Средняя цена с начала продаж"}


def _pace_charts(pace: list[dict[str, Any]]) -> str:
    """Темп продаж по месяцам — один предмет в трёх мерах, цена линией на каждом.

    Владелец (22.10.2026): «может совместить для экономии места? и отдельно
    лотами и млн рублей сделать такие же графики? на странице переключением как
    в отчёте о продажах, а в пдф подряд три графика». Разметка одна: страница
    показывает одну меру и кнопки, документ — все три подряд без кнопок.
    """
    if not pace:
        return ""
    months = [_month_short(p["month"]) for p in pace]
    prices = [p.get("price_flats") for p in pace]
    line = ({"name": "Цена квартир, тыс. ₽/м²", "values": charts.scaled(prices, 1e3),
             "unit": "тыс. ₽/м²", "digits": 0} if any(prices) else None)
    avg_prices = [p.get("avg_price_flats") for p in pace]
    price_average = ({"name": PACE_AVERAGE_NAMES["price"], "axis": "right", "digits": 0,
                      "values": charts.scaled(avg_prices, 1e3)} if any(avg_prices) else None)
    buttons, panes = [], []
    for index, (key, name, words, divisor, digits) in enumerate(PACE_MEASURES):
        averages = [{"name": PACE_AVERAGE_NAMES["pace"], "axis": "left", "digits": digits,
                     "values": charts.scaled([p.get(f"avg_{key}") for p in pace], divisor)}]
        if price_average:
            averages.append(price_average)
        figure = charts.bar_chart(
            f"Темп продаж по месяцам: {words}" + (" и цена квартир" if line else ""),
            months, [{"name": name, "values": charts.scaled([p.get(key) for p in pace], divisor)}],
            name, digits=digits, line=line, averages=averages)
        if not figure:
            continue
        on = " on" if not panes else ""
        buttons.append(f'<button type="button" data-pane="{key}" class="{on.strip()}">{name}</button>')
        panes.append(f'<div class="pane{on}" data-pane="{key}">{figure}</div>')
    if not panes:
        return ""
    note = _pace_average_note(pace)
    return ('<div class="switch-charts" data-switch="sales-pace">'
            f'<div class="switch">{"".join(buttons)}</div>{"".join(panes)}</div>'
            + (f"<p class='note pace-average'>{html.escape(note)}</p>" if note else ""))


def _pace_average_note(pace: list[dict[str, Any]]) -> str:
    """Как считаются пунктирные средние — с месяцем начала продаж из данных."""
    if not pace or not pace[-1].get("months_since_start"):
        return ""
    count = pace[-1]["months_since_start"]
    first = _month_short(_month_shift_key(pace[-1]["month"], 1 - count))
    return (f"Пунктир — средние с начала продаж ({first}, месяцев: {count}). "
            "Средний темп — всё, что продано с первого месяца продаж по этот месяц, "
            "делённое на число месяцев; месяцы без договоров тоже считаются. "
            "Средняя цена — сумма договоров квартир, делённая на их метры за то же "
            "время, поэтому крупные месяцы весят в ней больше.")


def _pace_average_line(pace: list[dict[str, Any]]) -> str:
    """Средние с начала продаж одной строкой — те же числа, что у пунктира."""
    last = pace[-1] if pace else {}
    if not last.get("months_since_start"):
        return ""
    count = last["months_since_start"]
    first = _month_short(_month_shift_key(last["month"], 1 - count))
    units = f"{last['avg_units']:.1f}".replace(".", ",")
    text = (f"С начала продаж ({first}, месяцев: {count}) в среднем в месяц: "
            f"{_area(last['avg_area'])}, лотов — {units}, на {_rub(last['avg_amount'])}")
    if last.get("avg_price_flats"):
        text += f"; средняя цена квартир — {_rub(last['avg_price_flats'])} за м²"
    return text + "."


def _month_shift_key(key: str, shift: int) -> str:
    index = int(key[:4]) * 12 + int(key[5:7]) - 1 + shift
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _signed_rub(value: float | None) -> str:
    """Отклонение: минус — красным (перерасход, отставание, недобор)."""
    if value is None:
        return "—"
    return f"<span class='neg'>{_rub(value)}</span>" if value < -0.5 else _rub(value)


# Строки бюджета месяца под итогом «стройка и коммерческие расходы»: они идут
# во «Всего по бюджету месяца», но не в сравнимый итог.
_BELOW_TOTAL = {"service", "land", "admin"}


def _budget_articles_html(table: dict[str, Any]) -> str:
    """Бюджет месяца по статьям БДДС: план, оплачено по РСС, остаток, процент."""
    esc = html.escape
    if not table.get("chapters"):
        return ""
    over = set(table.get("overrun") or [])
    left = table.get("largest_left")
    rows = []

    def cells(row: dict[str, Any], label: str, codes: str = "") -> list[str]:
        if row.get("plan") is not None:
            plan = _rub(row["plan"])
        elif row.get("key") == "unplanned":
            plan = "без плана"
        elif row.get("in_budget") is False:
            plan = "нет в бюджете"
        else:
            plan = "—"
        fact = _rub(row["fact"]) if row["fact"] is not None else "нет в РСС"
        return [label, esc(codes), plan, fact, _signed_rub(row.get("remaining")),
                _pct(row.get("share"))]

    whole = table.get("whole")
    for chapter in table["chapters"]:
        if whole and chapter["key"] in _BELOW_TOTAL:
            continue
        single = chapter["key"] == "service"
        if not single:
            rows.append(("chapter", cells(chapter["total"], f"<b>{esc(chapter['label'])}</b>"), False))
        for row in chapter["rows"]:
            if row.get("plan") is None and not row["fact"]:
                continue
            tone = "over" if row["key"] in over else ("left" if row["key"] == left else "")
            label = esc(row["label"]) if single else "&nbsp;&nbsp;" + esc(row["label"])
            rows.append((tone, cells(row, label, row.get("rss", "")), False))
    rows.append(("total", cells(table["total"], f"<b>{esc(table['total']['label'])}</b>"), not bool(whole)))
    if whole:
        for chapter in table["chapters"]:
            if chapter["key"] in _BELOW_TOTAL:
                row = chapter["total"]
                rows.append(("", cells(row, esc(row["label"]), row.get("rss", "")), False))
        rows.append(("total", cells(whole, f"<b>{esc(whole['label'])}</b>"), True))
    head = ["Статья бюджета", "Коды РСС", "План месяца", "Оплачено", "Осталось", "Выполнено"]
    body = "".join(f"<tr class='{tone}'" + (" data-budget-total='true'" if total else "")
                   + ">" + "".join(f"<td>{c}</td>" for c in row) + "</tr>"
                   for tone, row, total in rows)
    out = [f"<table class='articles'>{_row(head, True)}{body}</table>"]
    notes = ["Красным — статьи с перерасходом, жёлтым — статья с самым большим "
             "неоплаченным остатком."]
    if any(chapter["key"] == "service" for chapter in table["chapters"]):
        notes.append("Служба заказчика в итог стройки и коммерческих расходов не входит: "
                     "в её оплатах кроме самой службы и охраны лежат зарплаты офиса и связь, "
                     "которые бюджет относит к административным расходам, — её процент с "
                     "планом не сравним.")
    if whole:
        notes.append("«Всего по бюджету месяца» — все расходы бюджета: стройка, "
                     "коммерческие расходы, служба заказчика, земля и "
                     "административно-хозяйственные расходы. Оплачено по земле и "
                     "административно-хозяйственным расходам — по факту бюджета "
                     "(их платят мимо РСС); если факта в бюджете нет, земля — по РСС.")
    if not table.get("has_plan"):
        notes.append("Бюджета на этот месяц нет — показаны только оплаты.")
    out.append("<p class='note'>" + " ".join(notes) + "</p>")
    return "\n".join(out)


def _quarter_elapsed(end: datetime.date) -> float:
    start = datetime.date(end.year, (end.month - 1) // 3 * 3 + 1, 1)
    stop = _month_shift_up(start, 3)
    return min(1.0, ((end - start).days + 1) / (stop - start).days)


def _month_shift_up(month: datetime.date, ahead: int) -> datetime.date:
    index = month.year * 12 + month.month - 1 + ahead
    return datetime.date(index // 12, index % 12 + 1, 1)


def _escrow_total_tile(report: dict[str, Any]) -> dict[str, str]:
    """Present the existing financing pair; never recalculate buyer cash here."""
    funding = report.get("funding") or {}
    track = funding.get("escrow_track") or {}
    notes = []

    def known(value):
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and value >= 0)

    try:
        end = _date(report.get("end"))
    except (TypeError, ValueError):
        end = None
    month = str(track.get("data_month") or "")
    month_known = contracting._valid_month(month)
    uploaded = (report.get("sales") or {}).get("uploaded")
    try:
        uploaded_at = datetime.datetime.fromisoformat(str(uploaded).replace("Z", "+00:00"))
        if uploaded_at.tzinfo is not None:
            uploaded_at = uploaded_at.astimezone(datetime.timezone(datetime.timedelta(hours=3)))
        uploaded_day = uploaded_at.date()
    except (TypeError, ValueError):
        uploaded_day = None

    current = funding.get("state") == "ok" and track.get("state") == "ok"
    if not current:
        notes.append(str(track.get("reason") or funding.get("reason")
                         or "Расчёт наполнения эскроу не подключён."))
    elif not month_known or end is None:
        current = False
        notes.append("Не удалось сопоставить месяц учтённых поступлений с датой сводки.")
    elif month > end.strftime("%Y-%m") or uploaded_day is not None and uploaded_day > end:
        current = False
        notes.append("Последние загруженные данные позже даты сводки. Состояние на выбранную дату не подтверждено.")

    paid = track.get("paid_now") if current and known(track.get("paid_now")) else None
    owed = track.get("owed") if current and known(track.get("owed")) else None
    notes.append(f"Ещё ожидается {_rub(owed)} по загруженным договорам." if owed is not None
                 else "Сколько ещё ожидается от покупателей, не определено.")
    if paid is None:
        notes.append("Оплаченная сумма не определена.")
    if month_known:
        notes.append(f"Последний месяц учтённых поступлений — {_months_label(month)}.")
    notes.append(f"Источник загружен {_day(uploaded_day)}." if uploaded_day
                 else "Дата загрузки источника не указана.")
    notes.append("Оплата по загруженным договорам всех периодов с учётом отражённых возвратов. "
                 "Это не остаток банка после раскрытий.")
    return {"label": "Оплачено на эскроу всего",
            "value": _rub(paid) if paid is not None else "нет данных",
            "note": " ".join(notes), "tone": "" if paid is not None and owed is not None else "missing",
            "hint": "Те же оплаченная сумма и остаток к оплате, что в расчёте наполнения эскроу "
                    "отчёта о продажах. Период сводки не ограничивает их одним месяцем или кварталом. "
                    "Дата загрузки не является датой состояния банковских счетов."}


def tiles(report: dict[str, Any]) -> list[dict[str, str]]:
    """Плитки первой страницы: главное число блока и тон отклонения.

    Числа — из уже посчитанных блоков, как и выводы; нет данных — плитка так и
    говорит, а не показывает ноль.
    """
    end = _date(report["end"])
    period = PERIODS[report["kind"]]
    out: list[dict[str, str]] = []

    def add(label: str, value: str | None, note: str, tone: str = "", hint: str = "") -> None:
        if value is None:
            out.append({"label": label, "value": "нет данных", "note": note, "tone": "missing"})
        else:
            out.append({"label": label, "value": value, "note": note, "tone": tone})
        if hint:
            out[-1]["hint"] = hint

    def add_need(label, note, *, reconciliation=None):
        model = report.get("admin_expenses_cash") or {}
        limit = (report.get("funding") or {}).get("limit") or {}
        base = admin_cash.funding_base_for_limit(limit, model)
        summary = _funding_cash_summary(limit, model)
        amount = summary["amount"]
        label = summary.get("label") or ("Потребность по банковской смете"
                 if summary.get("scope") == "bank_only" else label)
        if summary.get("scope") == "unconfirmed_total":
            label = "Потребность в допфинансировании"
        # A partial cash balance is an observation; the combined need is unknown.
        if summary.get("scope") == "unconfirmed_total":
            reason = limit.get("reason") if not limit.get("known") else ""
            base_note = (f"Без АХР — {_rub(max(0.0, base))}."
                         if base is not None and reconciliation is None else "")
            note = " ".join(filter(None, (reason.rstrip(" .;") + "." if reason else "",
                                          base_note, summary["note"])))
        else:
            if reconciliation is not None and summary.get("scope") == "calculated_total":
                from developaid_funding_reconciliation import calculation_note

                # The shared summary supplies this qualifier once, after the row's explanation.
                note = note.removesuffix(calculation_note(reconciliation)).rstrip()
            note = ". ".join(part for part in (note.rstrip(" .;"), summary["note"]) if part)
        add(label, _rub(amount) if amount is not None else None,
            note, "bad" if amount is not None and amount > 0 else "good" if amount is not None else "missing")
        out[-1]["group"] = "additional_funding"

    block = report.get("physical") or {}
    readiness = _report_gpr_summary(report)
    if readiness is not None:
        add(readiness['label'], readiness['value'] if readiness['progress'] is not None else None,
            readiness['scope_text']+' '+readiness['as_of_text'], hint=readiness['reason'])
        full_note = readiness['forecast_text']+' '+readiness['scope_text']+' '+readiness['as_of_text']
        add(readiness.get('forecast_label') or 'Оценка окончания учтённых работ', _day(readiness['finish']) if readiness['finish'] else ('Не определено' if readiness.get('executive_weighted') else None),
            readiness.get('forecast_short') or full_note)
        if readiness.get('forecast_short'):
            out[-1]['details'] = readiness['forecast_help']
        for role, tile in zip(('readiness', 'forecast'), out[-2:]):
            tile['group'] = 'gpr_readiness'
            tile['gpr_role'] = role
        if readiness.get('executive_weighted'):
            tail = readiness.get('tail_finish')
            add(readiness['tail_forecast_label'], _day(tail) if tail else None,
                'Самая поздняя оценка отдельной учтённой работы. Не РНВ.')
            out[-1]['group'] = 'gpr_readiness'
            out[-1]['gpr_role'] = 'tail_risk'
            # RNV stays an independent qualified milestone, never the work tail.
            rnv = _executive_schedule(report)
            context = rnv.get('rnv_context') or {}
            target = context.get('approved') if context.get('owner_rnv') else None
            note = 'Подтверждённая цепочка до ввода.'
            if not rnv.get('rnv_forecast'):
                note = ('План ввода — '+_day(target)+'. ' if target else '') + 'Для прогноза нужны перечень обязательных работ, сроки испытаний и приёмки до выдачи разрешения.'
                gaps = [line for line in context.get('reasons') or []
                        if isinstance(line, str) and line.startswith('Без оценки окончания ')]
                if gaps:
                    note += ' ' + gaps[0]
            add('Прогноз РНВ', _day(rnv['rnv_forecast']) if rnv.get('rnv_forecast') else
                ('Срок не определён' if target else None), note)
            out[-1]['group'] = 'gpr_readiness'
            out[-1]['gpr_role'] = 'rnv'
    elif _report_uses_owner(report):
        add('Готовность по ГПР', None, _GPR_UNCONFIRMED)
        add('Оценка окончания учтённых работ', None, _GPR_UNCONFIRMED)
        for role, tile in zip(('readiness', 'forecast'), out[-2:]):
            tile['group'] = 'gpr_readiness'
            tile['gpr_role'] = role
    elif block.get("state") == "ok":
        lag = block.get("lag")
        add("Выполнение по ГПР", _pct(block["fact"]),
            f"план {_pct(block.get('plan'))}"
            + (f", {_pp(lag)}" if lag is not None else ""),
            "bad" if lag is not None and lag < -0.02 else "good")
    else:
        add("Выполнение по ГПР", None, "нет графика с процентами")

    block = report.get("crew") or {}
    now = (block.get("now") or {}) if block.get("state") == "ok" else {}
    if now.get("days"):
        before = block["previous"]
        change = (now["workers_avg"] / before["workers_avg"] - 1
                  if before.get("days") and before.get("workers_avg") else None)
        add("Рабочих в среднем в день", f"{now['workers_avg']:.0f}",
            f"в прошлый период {before['workers_avg']:.0f}" if change is not None
            else f"по {now['days']} отчётам",
            "bad" if change is not None and change < -0.05 else "")
    else:
        add("Рабочих в среднем в день", None, "отчётов со стройки за период нет")

    block = report.get("sales") or {}
    quarter = (block.get("quarter") or {}) if block.get("state") == "ok" else {}
    pace = _quarter_elapsed(end)
    for name, key in (("финмодели", "fm"), ("банка", "bank")):
        plan = (quarter.get(key) or {}).get("amount")
        if quarter and plan:
            share = quarter["fact"]["amount"] / plan
            add(f"Продажи квартала к плану {name}", _pct(share),
                f"продано на {_rub(quarter['fact']['amount'])}{SALES_MARK} из {_rub(plan)}, а "
                f"квартал прошёл на {_pct(pace)}",
                "bad" if share < pace - 0.05 else "good")
        else:
            add(f"Продажи квартала к плану {name}", None,
                "плана нет" if quarter else "отчёт о продажах не подключён")
    # Продажи — по сумме договоров; рядом — сколько по ним уже на эскроу.
    fact = (quarter or {}).get("fact") or {}
    if fact.get("contracts"):
        rest = float(fact["amount"]) - float(fact.get("escrow") or 0.0)
        add("На эскроу по продажам квартала", _rub(fact.get("escrow")),
            f"из {_rub(fact['amount'])}{SALES_MARK} по договорам квартала"
            + (f", ещё {_rub(rest)} покупатели внесут позже" if rest > 0.5
               else ", оплачено полностью"))
    elif quarter:
        add("На эскроу по продажам квартала", None, "договоров в квартале нет")

    out.append(_escrow_total_tile(report))

    # Деньги стройки — пятью плашками подряд (владелец, 21.10.2026: «в
    # плашках сверху должен быть ещё бюджет утверждённый, лимит банка,
    # выбрано у банка, остаток лимита, дефицит на достройку»). Все числа — из
    # того же расчёта Монитора и тех же платежей РСС, что и раздел ниже.
    block = report.get("funding") or {}
    limit = (block.get("limit") or {}) if block.get("state") == "ok" else {}
    need = _approved_need(limit) if limit.get("known") else None
    # Подписи плиток — коротко (владелец, 22.10.2026: «Слишком много текста.
    # Лучше писать из них по 2 главе и по 3 главе столько-то в лимитах РСС. И
    # отдельно резервы такие-то. Выбрано у банка можно писать из них за неделю
    # и за месяц»).
    # Состав бюджета — по разделам финмодели, а не только главами сметы
    # (владелец, 02.11.2026: не понимал, откуда 9,6); подробно — в «i».
    raw_reconciliation = (limit.get("reconciliation") or
                          (limit.get("own_money") or {}).get("reconciliation") or {}).get(
                              "observation_scope") == "raw_saved_sources"
    from developaid_funding_reconciliation import chapter_disclosure_notes, display_rows as reconciliation_display_rows

    chapter_notes = chapter_disclosure_notes(limit, _rub) if raw_reconciliation else {}
    sections = ((limit.get("budget_composition") or {}).get("sections") or []) if need else []
    add("Утверждённый бюджет", _rub(need["approved"]) if need else None,
        "Без налогов." if raw_reconciliation else (("по разделам финмодели " + ", ".join(item["code"] for item in sections)
         + ("; без процентов по кредиту"
            if not (limit.get("budget_composition") or {}).get("interest_rows") else "")
         if sections else
         (_by_chapter_words(limit.get("approved_by_chapter")) or "по финмодели")) if need
        else ("; ".join((limit.get("reconciliation") or {}).get("reasons") or [])
              or limit.get("reason") or admin_expenses.availability_note(report.get("admin_expenses") or {}))),
        hint=" ".join(_budget_hint(limit)) if limit.get("known") else "")
    draws = block.get("draws") if block.get("state") == "ok" else None
    # Плашки складываются (владелец, 02.11.2026): «лимит банка» — смета, в неё
    # банк засчитывает все оплаты; лимит = оплачено + остаток, бюджет = лимит
    # + свои деньги сверх сметы. Считает Монитор (`own_money`).
    own = limit.get("own_money") if limit.get("known") else None
    if limit.get("known"):
        canonical = (own or {}).get("reconciliation")
        add("Лимит банка", _rub(canonical["bank_limit_total"] if canonical else limit.get("bank_limit")),
            chapter_notes.get("bank_limits", "Полный лимит, включая оплаты.") if raw_reconciliation else "; ".join(filter(None, [
                "смета банка: в неё засчитываются все оплаты, кредитом и своими деньгами"
                if own else "",
                _by_chapter_words(limit.get("limit_by_chapter")) or "по смете РСС",
                _reserve_words(limit)])))
    else:
        bank = limit.get('bank_observations') or {}
        add("Лимит банка", _rub(bank['bank_limit']) if bank.get('bank_limit') is not None else None,
            bank.get('note') or limit.get('reason') or 'лимит не посчитан')
    if draws:
        bounds = period_bounds(report["kind"], report["end"])
        span = f"{bounds['start']:%d.%m.%Y}–{bounds['end']:%d.%m.%Y}"
        month_start = bounds["end"].replace(day=1)
        note = (f"из них за период {span} {_rub(draws['period'])}; с начала месяца "
                f"({month_start:%d.%m.%Y}–{bounds['end']:%d.%m.%Y}) {_rub(draws['month'])}"
                if report["kind"] != "month" else
                f"из них с начала месяца ({span}) {_rub(draws['period'])}")
        total_drawn = draws.get("total")
        over = total_drawn - float(limit.get("bank_limit") or 0.0) if total_drawn is not None else None
        if limit.get("known") and over is not None and over > 0:
            note += f"; больше лимита на {_rub(over)}"
        note = " ".join(part for part in (note, _payment_observation_note(draws)) if part)
        known_part = (draws.get('known_part') or {}).get('total')
        value = (_rub(total_drawn) if total_drawn is not None else
                 'учтено '+_rub(known_part) if known_part is not None else None)
        add("Выбрано у банка", value, note,
            "bad" if limit.get("known") and over is not None and over > 0 else "")
    else:
        add("Выбрано у банка", None, "отчёт РСС не загружен")
    if own:
        reconciliation = own.get("reconciliation")
        if reconciliation:
            for row in reconciliation["display_rows"]:
                # The cover keeps the five principal money readings. Every
                # diagnostic canonical row remains in the Funding block below.
                if row["key"] in {"paid_at_cut", "available_bank_limit"}:
                    note = row["note"]
                    if row["key"] == "available_bank_limit" and chapter_notes.get("available_limits"):
                        from developaid_funding_reconciliation import calculation_note

                        note = chapter_notes["available_limits"] + " " + calculation_note(reconciliation)
                    if row["value"] is None and not reconciliation.get("calculation"):
                        note = " ".join(filter(None, (note, _payment_total_gap_note(reconciliation))))
                    add(row["label"], row.get("prefix", "") + _rub(row["value"]) if row["value"] is not None else None, note)
                elif row["key"] == "calculated_additional":
                    note = row["note"]
                    if chapter_notes.get("need_bridge"):
                        generated = next(item["note"] for item in reconciliation_display_rows(reconciliation)
                                         if item["key"] == "calculated_additional")
                        if note == generated:
                            note = ""
                    add_need(row["label"], note, reconciliation=reconciliation)
        else:
            add("Оплачено с начала проекта", _rub(own["paid"]),
                f"из них кредитом {_rub(own['borrowed'])}, своими деньгами {_rub(own['own_paid'])}")
            left = own["left_by_chapter"]
            add("Остаток лимита банка", _rub(own["left"]),
                "лимит минус всё оплаченное; "
                + ", ".join(f"по главе {ch} {_rub(left[ch])}" for ch in sorted(left)),
                "bad" if own["left"] < 0 else "")
            chapter_amounts = []
            for row in own.get("rows") or []:
                name = f"Глава {row['chapter']}" if row.get("chapter") else "Вне глав сметы"
                if row.get("label"):
                    name += f" ({row['label']})"
                chapter_amounts.append(f"{name} — {_rub(row.get('amount'))}")
            add_need("Нужно своих денег сверх сметы банка",
                ("; ".join(chapter_amounts) or "Разбивка по главам не получена")
                + (f"; первая нехватка — {_month_word(own['from'])}" if own.get("from") else ""))
    elif limit.get("known"):
        extra = float(limit.get("additional_financing") or 0.0)
        # Число и одна строка (владелец на проде, 27.10.2026: подписи плиток —
        # «простыни»); разбивка по главам — в разделе «Финансирование».
        # Плашки складываются (владелец, 02.11.2026: «Тут что-то не бьётся»):
        # «лимит − выбрано» — это «можно ещё выбрать у банка», а остаток по
        # смете вычитает все оплаты, и кредитом, и своими деньгами. Разница
        # названа; разбор по частям — в разделе «Финансирование».
        bridge = (limit.get("limit_reconciliation") or {}).get("tiles") or {}
        remaining = float(limit.get("bank_remaining") or 0.0)
        if draws and draws.get("total") is not None:
            can_draw = float(limit.get("bank_limit") or 0.0) - float(draws["total"])
            gap = can_draw - remaining
            add("Можно ещё выбрать у банка", _rub(can_draw),
                "лимит минус выбранное кредитом"
                + (f"; это на {_rub(abs(gap))} {'больше' if gap > 0 else 'меньше'} остатка "
                   "по смете — почему, сказано в разделе «Финансирование»"
                   if abs(gap) > 0.001 * max(1.0, float(limit.get("bank_limit") or 0.0))
                   else ""),
                "bad" if can_draw < 0 else "")
        overpaid = "; ".join(f"по главе {item['chapter']} оплачено больше сметы на "
                             f"{_rub(item['amount'])}" for item in bridge.get("overpaid") or [])
        add("Осталось по смете после всех оплат", _rub(remaining),
            "смета минус всё оплаченное, кредитом и своими деньгами; "
            + (f"{overpaid}; " if overpaid else "")
            + (f"не хватит {_rub(extra)} {_since(limit.get('additional_financing_from'))}"
               if extra > 0 else "хватает до ввода"),
            "bad" if extra > 0 else "good")
    else:
        bank = limit.get('bank_observations') or {}
        calculation = bank.get('calculation') or {}
        payment_note = _payment_total_gap_note(bank)
        note = " ".join(filter(None, (bank.get('note') or limit.get('reason'), payment_note)))
        paid = calculation.get('paid_at_cut', bank.get('paid_actual'))
        prefix = 'учтено ' if calculation.get('partial') else ''
        add("Оплачено с начала проекта", prefix + _rub(paid) if paid is not None else None,
            note or 'оплаты не прочитаны')
        value = calculation.get('available_bank_limit', bank.get('available_bank_limit'))
        prefix = 'расчётно ' if calculation.get('partial') else ''
        add("Осталось по смете после всех оплат", prefix + _rub(value) if value is not None else None,
            note or 'лимит не посчитан')
    if own:
        pass
    elif need and need["deficit"] is not None and _model_basis(limit):
        add_need("Потребность в допфинансировании банка",
            (f"{_since(limit.get('additional_financing_from'))}; участок и проценты по "
             "кредиту сюда не входят, разбивка по главам — в разделе «Финансирование»"
             if need["deficit"] > 0 else "лимита хватает до ввода"))
    elif need and need["deficit"] is not None:
        add_need("Дефицит на достройку",
            f"утверждённый бюджет минус оплаченное ({_rub(need['remaining'])}) против "
            f"остатка лимитов и резерва ({_rub(need['fuel'])})")
    else:
        add_need("Дефицит на достройку", limit.get("reason") or "утверждённый бюджет не загружен")
    if limit.get("known") or limit.get("source_dates"):
        import developaid_monitor_dashboard as dashboard

        notes = dashboard.funding_source_tile_notes(limit)
        source_for = {"Утверждённый бюджет": "budget", "Лимит банка": "limit",
                      "Оплачено с начала проекта": "paid", "Выбрано у банка": "paid",
                      "Остаток лимита банка": "left",
                      "Доступный остаток лимита банка": "left",
                      "Осталось по смете после всех оплат": "left",
                      "Нужно своих денег сверх сметы банка": "need",
                      "Расчётная дополнительная потребность": "need",
                      "Потребность в допфинансировании банка": "need",
                      "Потребность в допфинансировании": "need", "Дефицит на достройку": "need"}
        source_for["Расчётная потребность в допфинансировании"] = "need"
        source_for["Потребность по банковской смете"] = "need"
        for item in out:
            key = source_for.get(item["label"])
            if key:
                source_note = notes[key]
                scope_note = limit.get("source_scope_short_note") or limit.get("source_scope_note")
                if scope_note and scope_note in item["note"]:
                    item["note"] = item["note"].replace(scope_note, "").strip()
                item["note"] = ". ".join(filter(None, (item["note"].rstrip(" .;"), source_note)))
    # Хватит ли эскроу на платежи по НКЛ с процентами — тот же вывод, что над
    # таблицей погашения: одно число на всю сводку (владелец, 27.10.2026).
    due = report.get("credit_due") or {}
    if due.get("state") == "ok":
        # Плитка — только первый платёж, к вводу (владелец, 28.10.2026, через сессию
        # «Погашение кредитов»: сумма за весь срок рядом с «первый раз 30.09.2027»
        # читалась как нехватка к вводу — «бредовое число и пояснение»). Сумма за
        # весь срок — в таблице раздела, с подписью, из чего она сложена.
        row = due["rows"][0]
        put = row["own"].get("pace")
        if put is None:
            add("Хватит ли эскроу на погашение кредита", None, credit_verdict(due))
        else:
            add("Хватит ли эскроу на погашение кредита",
                f"не хватает {_rub(put)}" if put > 0.5 else "хватает", _first_due_words(due),
                "bad" if put > 0.5 else "good")
    else:
        add("Хватит ли эскроу на погашение кредита", None,
            "Параметры кредита не подтверждены." if raw_reconciliation else due.get("reason") or "не посчитано")
    out[-1]['group'] = 'credit_due'

    block = report.get("budget") or {}
    table = block.get("by_budget_article") or {}
    elapsed = (_month_elapsed(_date(block["month"]), end)
               if block.get("state") in {"ok", "partial"} else 0.0)
    over = set(table.get("overrun") or [])
    for key, label in (("construction", "Бюджет стройки"), ("commercial", "Бюджет коммерции")):
        chapter = next((c for c in table.get("chapters") or [] if c["key"] == key), None)
        line = (chapter or {}).get("total") or {}
        if line.get("plan"):
            hit = [row for row in chapter["rows"] if row["key"] in over]
            add(f"{label} за месяц", _pct(line["share"]),
                f"оплачено {_rub(line['fact'])} из {_rub(line['plan'])}; прошло {_pct(elapsed)} месяца"
                + (f"; перерасход по {len(hit)} "
                   f"{_plural(len(hit), 'статье', 'статьям', 'статьям')}" if hit else ""),
                "bad" if hit or line["share"] > elapsed + 0.1 else "")
        else:
            add(f"{label} за месяц", None, _budget_missing_plan_note(block, line))
        out[-1]['group'] = 'monthly_budget'
    return out


def _source_schedule(report: dict[str, Any]) -> dict[str, Any]:
    """The original physical/RNV population, independent of display readiness."""
    if report.get('construction_summary') is not None:
        return report['construction_summary']
    timeline = (report.get("gantt") or {}).get("dependency_timeline") or {}
    schedule_block = report.get("schedule") or {}
    if not timeline:
        timeline = {"rnv": schedule_block.get("qualification") or {
            "state": "complete" if schedule_block.get("known") else "unknown",
            "approved": schedule_block.get("approved"), "forecast": schedule_block.get("forecast"),
            "delay_days": schedule_block.get("delay_days")}}
    return report_schedule.model(timeline, stalled=schedule_block.get('stalled'))


def _executive_schedule(report: dict[str, Any]) -> dict[str, Any]:
    legacy = _source_schedule(report)
    timeline = (report.get('gantt') or {}).get('dependency_timeline') or {}
    schedule_block = report.get('schedule') or {}
    readiness = (report.get('gantt') or {}).get('readiness')
    if not _report_uses_owner(report):
        if (report.get('gantt') or {}).get('work_forecast_applicable') is False:
            legacy = dict(legacy, forecast=_report_gpr_compact(report)['finish'])
        return legacy
    # This is the presentation summary, built after credit/funding. Keep the
    # independent RNV qualification intact and never send this conditional
    # selected-work date back into financial inputs or the official milestone.
    assessment = _report_gpr_summary(report)
    rnv = timeline.get('rnv') or schedule_block.get('qualification') or {}
    return dict(legacy, forecast=(assessment or {}).get('finish'),
                forecast_label=(assessment or {}).get('forecast_label') or 'Оценка окончания учтённых работ', assessment_basis='gpr_work_forecast',
                state='selected_gpr' if (assessment or {}).get('finish') else 'unknown',
                rnv_state=rnv.get('state', 'unknown'),
                delay_days=None, driver=None, driver_reason=None, driver_method=None,
                rnv_driver=legacy.get('rnv_driver') or legacy.get('driver'),
                rnv_driver_reason=legacy.get('rnv_driver_reason') or legacy.get('driver_reason'),
                rnv_driver_method=legacy.get('rnv_driver_method') or legacy.get('driver_method'),
                caveat=((assessment['forecast_text']+' '+assessment['scope_text']+' '+assessment['as_of_text'])
                        if assessment else _GPR_UNCONFIRMED),
                gpr_assessment=assessment, rnv_context=copy.deepcopy(rnv),
                rnv_forecast=rnv.get('forecast') if rnv.get('state') == 'complete' else None)


def _gantt_html(report: dict[str, Any]) -> str:
    schedule = report.get('schedule') or {}
    stalled = schedule.get('stalled') or []
    return report_gantt.render_compact(_report_gpr_compact(report),
        stalled_risk=_stalled_words(schedule),
        stalled_brief=report_schedule.stalled_text(stalled[:1], (schedule.get('qualification') or {}).get('basis')),
        stalled_count=len(stalled))


def _report_uses_owner(report: dict[str, Any]) -> bool:
    from developaid_gpr_work_forecast import owns_response
    return owns_response(report.get('gantt') or {})


def _report_gpr_compact(report: dict[str, Any]) -> dict[str, Any]:
    """All current and retained typed report rosters use the same owner."""
    block = report.get('gantt') or {}
    if _report_uses_owner(report):
        from developaid_gpr_work_forecast import report_model
        model = report_model(block, report.get('end'))
        rnv = (block.get('dependency_timeline') or {}).get('rnv') or (report.get('schedule') or {}).get('qualification') or {}
        model['rnv_forecast'] = rnv.get('forecast') if rnv.get('state') == 'complete' else None
        return model
    from developaid_gpr_work_forecast import legacy_report_model
    return legacy_report_model(block, report.get('end'))


def _report_gpr_summary(report: dict[str, Any]) -> dict[str, Any] | None:
    """The cover reads the already-validated canonical compact projection."""
    try:
        model = _report_gpr_compact(report)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if not model.get('assessment_qualified'):
        return None
    from developaid_gpr_work_forecast import executive_summary
    return executive_summary(model['summary'])



def _schedule_source_details(report: dict[str, Any]) -> str:
    executive = _executive_schedule(report)
    content = report_schedule.details(executive,
        include_completed=not bool((report.get('gantt') or {}).get('dependency_timeline')))
    if executive.get('rnv_driver_reason'):
        content += ('<p class="note">Отдельный состав проверки РНВ: «'
                    +html.escape(str(executive.get('rnv_driver') or 'Работа'))+'». '
                    +html.escape(str(executive['rnv_driver_reason']))
                    +' Это не основание общей оценки учтённых работ.</p>')
    block = report.get("schedule") or {}
    content += ''.join("<p class='note'>" + html.escape(line) + "</p>"
                       for line in report_gantt.notes(report.get("gantt") or {}, block))
    stalled = _stalled_words(block)
    if stalled:
        content += "<p class='note'>" + html.escape(stalled) + "</p>"
    return content


def tiles_footnote(report: dict[str, Any]) -> str:
    """Сноска под плашками к сумме продаж (владелец, 27.10.2026: «Возможно нужна
    сноска с суммы продаж внизу под плашками с пояснением, что расхождение с
    данными отдела продаж связано с методикой отнесения сделки к периоду»).
    Пусто, если на плашках суммы продаж нет."""
    block = report.get("sales") or {}
    quarter = (block.get("quarter") or {}) if block.get("state") == "ok" else {}
    if not (quarter.get("fact") or {}).get("contracts"):
        return ""
    text = (f"{SALES_MARK} Сумма продаж может расходиться с данными отдела продаж из-за "
            "методики: сводка относит сделку к периоду по дате заключения договора, а отдел "
            "продаж — по дате его регистрации.")
    edge = quarter.get("edge") or {}
    if edge.get("contracts"):
        count = int(edge["contracts"])
        days = " и ".join(_date(day).strftime("%d.%m") for day in edge["days"])
        text += (f" Сейчас разница может составить {count} "
                 f"{_plural(count, 'договор', 'договора', 'договоров')} на "
                 f"{_rub(edge['amount'])}, заключённые {days}.")
    return text


def _tiles_html(items: list[dict[str, str]], footnote: str = "") -> str:
    esc = html.escape
    # Keep full source/forecast notes at their normal font size on the cover.
    # Inline print rules leave REPORT_PAGE's scoped screen styles intact.
    return ("""<style>.gpr-explain{margin-top:5px;position:relative}.gpr-explain summary{cursor:pointer;font-size:13px;line-height:1.4;color:inherit}.gpr-explain p{position:fixed;box-sizing:border-box;max-height:50vh;max-height:50dvh;overflow-y:auto;overscroll-behavior:contain;z-index:120;left:50%;top:40%;transform:translateX(-50%);margin:4px 0;padding:12px;background:#fff;color:#192434;border:1px solid #ccd4de;border-radius:8px;box-shadow:0 6px 20px #0002;width:min(320px,80vw);font:14px/1.5 system-ui,sans-serif;overflow-wrap:anywhere}.gpr-method{margin-top:8px;overflow-wrap:anywhere}.gpr-method summary{cursor:pointer;font-size:inherit;line-height:1.4}.gpr-method p{font-size:inherit;line-height:1.45}@media(max-width:600px){.gpr-explain p{position:fixed;left:12px;right:12px;top:auto;bottom:85px;width:auto;transform:none;z-index:120}}@media print{.gpr-explain{display:none}
ol.toc{columns:4;column-gap:12px;margin-bottom:6px}
.tiles{gap:4px;margin-top:6px}.tile{padding:3px 5px}
.tile .v{margin:0;line-height:1.1}.tile .n{line-height:1.2}
.tile .k{line-height:1.2;text-transform:none;letter-spacing:0}
.tile[data-group='gpr_readiness']{grid-column:span 2}
.tile[data-group='credit_due']:not(.missing){grid-column:span 3}
.tiles:has(.tile[data-group='credit_due']:not(.missing)) .tile[data-group='monthly_budget']{grid-column:span 2}
#block-main{margin-top:10px}ul.findings{line-height:1.25}ul.findings li{margin:2px 0}
table.readiness-corpus-table,table.credit-due,.report-sales>table{table-layout:fixed;width:100%;max-width:100%}
table.readiness-corpus-table :is(th,td),table.credit-due :is(th,td),.report-sales>table :is(th,td){white-space:normal;overflow-wrap:anywhere;min-width:0}
}</style>"""
        "<div class='tiles'>" + "".join(
        f"<div class='tile {esc(item['tone'])}'"
        + (f" data-group='{esc(item['group'], quote=True)}'" if item.get('group') else "")
        + (f" data-gpr-role='{esc(item['gpr_role'], quote=True)}'" if item.get('gpr_role') else "")
        + f"><div class='k'>{esc(item['label'])}"
        + (f" <span class='i' tabindex='0' role='note' title='{esc(item['hint'], quote=True)}' "
           f"aria-label='{esc(item['hint'], quote=True)}'>i</span>" if item.get("hint") else "")
        + "</div>"
        f"<div class='v'>{esc(item['value'])}</div><div class='n'>{esc(item['note'])}</div>"
        + (f"<details class='gpr-explain'><summary aria-label='Пояснение прогноза'>ⓘ Пояснение</summary><p>{esc(item['details'])}</p></details>" if item.get('details') else "")
        + "</div>"
        for item in items) + "</div>"
        + (f"<p class='note tiles-note'>{esc(footnote)}</p>" if footnote else ""))


def _delta(value: float | None) -> str:
    """Отклонение со знаком; меньше рубля — ноль без знака, а не «−0 ₽»."""
    if value is None:
        return "—"
    if abs(value) < 0.5:
        return "0 ₽"
    return ("+" if value > 0 else "") + _rub(value)


def _plan_sources_words(trend: list[dict[str, Any]]) -> str:
    """Из какого загруженного бюджета взят план месяцев графика.

    Владелец (02.11.2026) загрузил бюджет октября, а план на графике не
    сменился: без имени файла не видно, что план идёт из другого бюджета.
    """
    groups: list[tuple[str, list[str]]] = []
    for point in trend:
        source = point.get("plan_file")
        if not source:
            continue
        period = "–".join(_months_label(f"{m}-01") for m in source["period"].split("–")
                          if m) if source.get("period") else ""
        key = f"бюджета от {_day(source['file'])}" + (f" ({period})" if period else "")
        if groups and groups[-1][0] == key:
            groups[-1][1].append(point["month"])
        else:
            groups.append((key, [point["month"]]))
    if not groups:
        return ""
    parts = []
    for key, months in groups:
        span = (_months_label(months[0]) if len(months) == 1
                else f"{_months_label(months[0])} — {_months_label(months[-1])}")
        parts.append(f"{span} — из {key}")
    return "План по месяцам взят из загруженных бюджетов: " + "; ".join(parts) + "."


def _budget_depth_html(block: dict[str, Any], end: datetime.date) -> str:
    esc = html.escape
    out = ['<section data-budget-panel="overview">']
    forecast = _budget_forecast(block, end)
    if forecast:
        out.append("<h3>Прогноз освоения до конца месяца по нынешнему темпу</h3>")
        out.append(_table(["Строка", "План месяца", "Оплачено", "Прогноз к концу месяца",
                           "Против плана"], [
            [esc(row["label"]), _rub(row["plan"]), _rub(row["fact"]), _rub(row["forecast"]),
             ("+" if row["gap"] >= 0 else "") + _rub(row["gap"])] for row in forecast]))
    out.append('</section><section data-budget-panel="months">')
    trend = block.get("trend") or []
    if any(point["fact"]["construction"] or point["plan"]["construction"] for point in trend):
        def money(value: float | None, gap: str) -> str:
            return gap if value is None else _rub(value)

        # Тренд — по обеим главам бюджета, не только по стройке (владелец,
        # 22.10.2026: «А почему такого же нет для 3 главы?»). Без плана и
        # оплат по коммерции второй график не рисуется.
        for key, title in (("construction", "Стройка и проектирование"),
                           ("commercial", "Коммерческие расходы")):
            if not any(p["fact"][key] or p["plan"][key] for p in trend):
                continue
            divisor, unit = _scale([v for p in trend for v in (p["plan"][key], p["fact"][key])])
            out.append(charts.bar_chart(
                f"{title}: план и оплачено по месяцам",
                [_month_short(p["month"][:7]) for p in trend],
                [{"name": "План", "values": charts.scaled(
                    [p["plan"][key] for p in trend], divisor)},
                 {"name": "Оплачено", "values": charts.scaled(
                     [p["fact"][key] for p in trend], divisor)}], unit, digits=0))
        out.append(_table(["Месяц", "Стройка: план", "Стройка: оплачено",
                           "Коммерция: план", "Коммерция: оплачено"], [
            [_months_label(p["month"]), money(p["plan"]["construction"], "нет плана"),
             money(p["fact"]["construction"], "нет данных"),
             money(p["plan"]["commercial"], "нет плана"),
             money(p["fact"]["commercial"], "нет данных")] for p in trend]))
        out.append("<p class='note'>«Нет данных» — месяц раньше первой оплаты в реестре РСС; "
                   "«нет плана» — месяца нет ни в одном загруженном бюджете.</p>")
        sources = _plan_sources_words(trend)
        if sources:
            out.append(f"<p class='note'>{esc(sources)}</p>")
    articles = block.get("articles") or {}
    if articles.get("known"):
        month_words = _months_label(articles["month"])
        budget_day = _day(articles["file"])

        def fact_cell(row: dict[str, Any]) -> str:
            if row.get("fact") is None:
                return "нет в РСС"
            mark = f" (факт по БДДС от {budget_day})" if row.get("source") == "budget" else ""
            return _rub(row["fact"]) + mark

        if articles.get("chapters"):
            out.append(f"<h3>Бюджет за {month_words} по главам</h3>")
            out.append(_table(["Глава бюджета", "План", "Факт", "Отклонение"], [
                [(f"<b>{esc(row['label'])}</b>" if row["key"] == "expenses" else esc(row["label"])),
                 _rub(row.get("plan")), fact_cell(row),
                 _delta(row["fact"] - row["plan"])
                 if row.get("plan") is not None and row.get("fact") is not None else "—"]
                for row in articles["chapters"]]))
        out.append(f"<h3>Отклонения по статьям бюджета за {month_words}</h3>")
        body = [
            [esc(row["article"]), _rub(row.get("plan")), _rub(row.get("fact")),
             _delta(row.get("delta"))] for row in articles["rows"][:10]]
        # Итог — по всем статьям, а не по показанным десяти (владелец,
        # 22.10.2026: «тут нет нигде итого»).
        every = articles["rows"]
        plan_sum = sum(row["plan"] for row in every if row.get("plan") is not None)
        fact_sum = sum(row["fact"] or 0.0 for row in every)
        body.append(["<b>Итого по статьям</b>", f"<b>{_rub(plan_sum)}</b>",
                     f"<b>{_rub(fact_sum)}</b>", f"<b>{_delta(fact_sum - plan_sum)}</b>"])
        out.append(_table(["Статья", "План", "Факт", "Отклонение"], body))
        # Один источник факта с графиком выше (владелец, 02.11.2026: «один
        # источник — реестр РСС»); из БДДС — план и помеченные строки.
        out.append("<p class='note'>Плюс — перерасход, минус — недоосвоение. План — из "
                   f"план-факта БДДС от {budget_day}. Факт — оплаты по реестру РСС от "
                   f"{_day(articles['rss'])}, те же, что на графике «план и оплачено по "
                   "месяцам»; где написано «факт по БДДС», оплаты в реестре РСС нет и факт "
                   "взят из файла бюджета."
                   + (" В статье 2.6 РСС кроме службы заказчика оплачиваются зарплаты офиса "
                      "и связь, поэтому её факт выше плана."
                      if any(row["key"] == "service" for row in articles.get("chapters") or [])
                      else "") + "</p>")
    elif articles.get("reason"):
        out.append(f"<p class='note'>Отклонения по статьям бюджета: {esc(articles['reason'])}.</p>")
    out.append('</section><section data-budget-panel="articles">')
    if block.get("by_article"):
        out.append("<h3>Оплачено с начала месяца по статьям РСС</h3>")
        shown = block["by_article"][:10]
        paid = sum(row["amount"] for row in block["by_article"])
        body = [[f"{esc(row['code'])} {esc(row['name'])}", _rub(row["amount"])] for row in shown]
        rest = paid - sum(row["amount"] for row in shown)
        if abs(rest) >= 0.5:
            body.append([f"Остальные статьи ({len(block['by_article']) - len(shown)})",
                         _rub(rest)])
        body.append(["<b>Итого оплачено с начала месяца</b>", f"<b>{_rub(paid)}</b>"])
        out.append(_table(["Статья РСС", "Оплачено"], body))
    if block.get("recipients"):
        out.append("<h3>Крупнейшие получатели оплат с начала месяца</h3>")
        def recipient_cell(row: dict[str, Any]) -> str:
            name = esc(row["name"])
            allocations = row.get("allocation") or []
            if not allocations:
                return name + " <small class='note'>Расшифровки по субподрядчикам в РСС нет.</small>"
            items = [
                f"<li>{esc(part['name'])} · "
                f"{'договор ' + esc(part['contract']) if part['contract'] else 'договор не указан'}"
                f" · {_rub(part['amount'])}</li>"
                for part in allocations
            ]
            if row.get("unallocated_count"):
                items.append(f"<li>Без расшифровки в РСС · {_rub(row['unallocated_amount'])}</li>")
            return (name + "<details><summary>Субподрядчики по РСС</summary><ul>"
                    + "".join(items) + "</ul></details>")
        body = [[recipient_cell(row), _rub(row["amount"])] for row in block["recipients"]]
        top = sum(row["amount"] for row in block["recipients"])
        body.append([f"<b>Итого по {len(block['recipients'])} крупнейшим</b>",
                     f"<b>{_rub(top)}</b>"])
        paid = sum(row["amount"] for row in block.get("by_article") or [])
        if paid > top + 0.5:
            body.append(["Все остальные получатели", _rub(paid - top)])
        out.append(_table(["Получатель по реестру платежей РСС", "Оплачено"], body))
        if any(row.get("allocation") for row in block["recipients"]):
            out.append("<p class='note'>Суммы по субподрядчикам — расшифровка тех же платежей "
                       "по данным РСС. Они не прибавляются к итогу и не подтверждают отдельные переводы.</p>")
    out.append('</section>')
    return "\n".join(out)


def _sales_depth_html(block: dict[str, Any], kind: str) -> str:
    esc = html.escape
    out = [chessboard.render(block.get("chessboard"))]
    products = block.get("products") or []
    if products:
        def price(item: dict[str, Any], scope: str) -> str:
            value = item[scope].get("price")
            if value is None:
                return "—"
            return _rub(value) + (" за лот" if item["measure"] == "units" else " за м²")

        out.append("<h3>По типам помещений</h3>")
        out.append(_table(["Тип", f"За {PERIODS[kind]}: лотов", "м²", "сумма",
                           "С начала продаж: лотов", "м²", "сумма", "Средняя цена",
                           "План ФМ на квартал"], [
            [esc(item["product"]), f"{item['period']['units']:.0f}", _area(item["period"]["area"]),
             _rub(item["period"]["amount"]), f"{item['total']['units']:.0f}",
             _area(item["total"]["area"]), _rub(item["total"]["amount"]), price(item, "total"),
             _rub((item.get("fm_quarter") or {}).get("amount")) if item.get("fm_quarter") else "—"]
            for item in products]))
    out.append(_pace_charts(block.get("pace") or []))
    payments = block.get("payments") or []
    total = sum(item["amount"] for item in payments)
    if payments and total:
        out.append("<h3>Формы оплаты (с начала продаж)</h3>")
        out.append(_table(["Форма оплаты", "Договоров", "Сумма", "Доля"], [
            [esc(item["name"]), str(item["count"]), _rub(item["amount"]),
             _pct(item["amount"] / total)] for item in payments]))
    pool = block.get("pool") or {}
    if pool.get("products"):
        out.append("<h3>Остаток по квартирографии или плану финмодели</h3>")
        out.append(_table(["Тип", "Продано лотов", "Всего лотов", "Продано м²", "Всего м²",
                           "Осталось м²"], [
            [esc(p["product"]), f"{p['sold_units']:.0f}",
             f"{p['pool_units']:.0f}" if p.get("pool_units") else "—",
             _area(p["sold_area"]), _area(p["pool_area"]),
             _area(max(0.0, p["pool_area"] - p["sold_area"])) if p["pool_area"] else "—"]
            for p in pool["products"]]))
    elif block.get("state") == "ok":
        out.append("<p class='note'>Сверка остатка с квартирографией и планом не выполнена: в отчёте о продажах "
                   "нет квартирографии или плана финмодели по объёмам.</p>")
    return "\n".join(out)


def _funding_depth_html(report: dict[str, Any]) -> str:
    block = report.get("funding") or {}
    if block.get("state") != "ok":
        return ""
    out = []
    escrow = block.get("escrow") or {}
    if escrow.get("state") == "ok":
        out.append(f"<p class='note'>Поступления на эскроу по графикам договоров: за "
                   f"{_months_label(_date(report['end']).isoformat())} — "
                   f"{_rub(escrow.get('inflow_month'))}, всего — {_rub(escrow.get('inflow_total'))}. "
                   "Поступления видны помесячно, поэтому за неделю их не выделить.</p>")
        end = _date(report["end"]).strftime("%Y-%m")
        months = sorted(m for m in escrow.get("plan_pf") or {} if m <= end
                        and (escrow["plan_pf"].get(m) or 0) > 0)[-18:]
        if months:
            actual = _cumulative(escrow.get("actual_escrow") or {}, months)
            out.append(charts.line_chart(
                "Эскроу к выбранному кредиту по месяцам — прошлое, факт и план финмодели",
                [_month_short(m) for m in months],
                [{"name": "Факт (эскроу / кредит по плану)",
                  "values": [a / escrow["plan_pf"][m] for a, m in zip(actual, months)]},
                 {"name": "План ФМ", "values": [(escrow["plan_escrow"].get(m) or 0) / escrow["plan_pf"][m]
                                               for m in months]}],
                "раз", digits=2, label_every=charts.every(len(months))))
    limit = block.get("limit") or {}
    if limit.get("known"):
        balance = limit.get("monthly_reserve_balance") or {}
        unfunded = limit.get("monthly_unfunded") or {}
        months = sorted(set(balance) | set(unfunded))[:24]
        if months:
            values = [balance.get(m) for m in months] + [unfunded.get(m) for m in months]
            divisor, unit = _scale(values)
            out.append(charts.line_chart(
                "Резерв и непокрытая потребность по месяцам (расчёт Монитора)",
                [_month_short(m[:7]) for m in months],
                [{"name": "Остаток резерва", "values": charts.scaled(
                    [balance.get(m) for m in months], divisor)},
                 {"name": "Не хватает в месяц", "values": charts.scaled(
                     [unfunded.get(m) for m in months], divisor)}],
                unit, digits=1 if divisor == 1e9 else 0, label_every=charts.every(len(months))))
    return "\n".join(out)


def _scale(values: list[float | None]) -> tuple[float, str]:
    """Делитель и подпись единицы — по величине чисел, одна пара на график."""
    peak = max((abs(v) for v in values if v is not None), default=0.0)
    return (1e9, "млрд ₽") if peak >= 2e9 else (1e6, "млн ₽")


PROGRESS_CHARTS_MIN_FACTS = 2


def progress_charts_shown(block: dict[str, Any]) -> bool:
    """Графики выполнения ГПР (кривая и разделы) — только от двух дат ГПР-факта.

    Одна точка — не динамика: владелец (02.11.2026) попросил скрыть графики,
    пока замер один; таблицы «План к дате / Выполнено» остаются. Единственный
    предикат для всех мест, где эти графики рисуются (страница и PDF — одна
    разметка ``render_html``).
    """
    facts = (block.get("series") or {}).get("fact") or []
    days = {point.get("day") for point in facts if point.get("day")}
    return len(days) >= PROGRESS_CHARTS_MIN_FACTS


def _physical_chart(block: dict[str, Any]) -> str:
    if not progress_charts_shown(block):
        return ""
    facts = (block.get("series") or {}).get("fact") or []
    facts = facts[-26:]
    labels = [_date(p["day"]).strftime("%d.%m") for p in facts]
    return charts.line_chart(
        "Выполнение по графику работ: план и факт на дату каждого ГПР-факта",
        labels,
        [{"name": "План", "values": [p["plan"] * 100 if p["plan"] is not None else None
                                     for p in facts]},
         {"name": "Факт", "values": [p["fact"] * 100 if p["fact"] is not None else None
                                     for p in facts]}],
        "%", label_every=charts.every(len(labels)))


def _sales_chart(block: dict[str, Any]) -> str:
    series = block.get("series") or []
    if block.get("state") != "ok" or not series:
        return ""
    values = [q[k] for q in series for k in ("fact", "fm", "bank")]
    divisor, unit = _scale(values)
    labels = [_quarter_name(q["label"]).replace(" квартал ", " кв. ") for q in series]
    lines = [{"name": "Факт", "values": charts.scaled([q["fact"] for q in series], divisor)},
             {"name": "План финмодели", "values": charts.scaled([q["fm"] for q in series], divisor)},
             {"name": "План банка", "values": charts.scaled([q["bank"] for q in series], divisor)}]
    return charts.line_chart("Продажи нарастающим итогом по кварталам, сумма договоров",
                             labels, [line for line in lines if any(
                                 v is not None for v in line["values"])],
                             unit, digits=1 if divisor == 1e9 else 0,
                             label_every=charts.every(len(labels)))


def _cumulative(monthly: dict[str, float], months: list[str]) -> list[float]:
    total = sum(v for m, v in monthly.items() if months and m < months[0])
    out = []
    for month in months:
        total += monthly.get(month, 0.0)
        out.append(total)
    return out


def _cumulative_observed(monthly: dict[str, float | None], months: list[str], *, undated=False) -> list[float | None]:
    """An unknown payment month cannot become a known cumulative zero."""
    prefix = [value for month, value in monthly.items() if months and month < months[0]]
    total = None if undated or any(value is None for value in prefix) else sum(prefix)
    output = []
    for month in months:
        value = monthly.get(month, 0.0)
        total = total + value if total is not None and value is not None else None
        output.append(total)
    return output



def _funding_chart(report: dict[str, Any]) -> str:
    block = report.get("funding") or {}
    if block.get("state") != "ok":
        return ""
    end = _date(report["end"]).strftime("%Y-%m")
    escrow = block.get("escrow") or {}
    known = (set(block.get("draws_monthly") or {}) | set(escrow.get("actual_escrow") or {})
             | {m for m in (escrow.get("plan_pf") or {}) if m <= end})
    months = sorted(m for m in known if m <= end)[-18:]
    if not months:
        return ""
    lines = [{"name": "Выборка кредита, факт",
              "values": _cumulative_observed(block.get("draws_monthly") or {}, months,
                  undated=(block.get("draws") or {}).get("unallocated_undated_rows", False))}]
    if escrow.get("state") == "ok":
        lines.append({"name": "Кредит по плану ФМ",
                      "values": [escrow["plan_pf"].get(m) for m in months]})
        lines.append({"name": "Эскроу, факт",
                      "values": _cumulative(escrow.get("actual_escrow") or {}, months)})
        lines.append({"name": "Эскроу по плану ФМ",
                      "values": [escrow["plan_escrow"].get(m) for m in months]})
    values = [v for line in lines for v in line["values"]]
    divisor, unit = _scale(values)
    for line in lines:
        line["values"] = charts.scaled(line["values"], divisor)
    return charts.line_chart("Выборка кредита и эскроу нарастающим итогом по месяцам",
                             [_month_short(m) for m in months], lines, unit,
                             digits=1 if divisor == 1e9 else 0,
                             label_every=charts.every(len(months)))


def _month_short(key: str) -> str:
    return f"{key[5:7]}.{key[2:4]}"


def _budget_chart(block: dict[str, Any]) -> str:
    if block.get("state") not in {"ok", "partial"}:
        return ""
    lines = block.get("lines") or []
    divisor, unit = _scale([v for line in lines for v in (line.get("plan"), line["fact"])])
    return charts.bar_chart(
        f"Бюджет на {_months_label(block['month'])}: план и оплачено по статьям",
        [line["label"] for line in lines],
        [{"name": "План", "values": charts.scaled([line.get("plan") for line in lines], divisor)},
         {"name": "Оплачено", "values": charts.scaled([line["fact"] for line in lines], divisor)}],
        unit, digits=1) + "".join(
            f"<p class='note'>{html.escape(line['label'])}: {html.escape(line['note'])}.</p>"
            for line in lines if line.get("note") and line.get("plan") is not None)


# Блоки документа по порядку владельца: ключ якоря и заголовок. Содержание,
# заголовки и якоря берут этот список — второй перечень разошёлся бы с первым.
BLOCKS = (
    ("main", "Главное за период"),
    ("build", "Стройка"),
    ("sales", "Продажи"),
    ("funding", "Финансирование"),
    ("credit", "Погашение кредитов"),
    ("budget", "Бюджет месяца"),
    ("legal", "Споры и претензии"),
    ("info", "Общая информация"),
)


def _block_heading(key: str) -> str:
    """Заголовок блока с якорем; в документе блок начинается с новой страницы."""
    title = dict(BLOCKS)[key]
    # «Главное» остаётся на первой странице под плитками (решение владельца об
    # оформлении); остальные блоки — каждый с новой страницы.
    classes = "block first" if key == BLOCKS[0][0] else "block"
    return f"<h2 class='{classes}' id='block-{key}'>{html.escape(title)}</h2>"


def _toc_html() -> str:
    """Содержание — в начале документа (владелец, 22.10.2026: «а в начало
    содержание?»). Номеров страниц нет: Chromium при печати их не считает, а
    блоки идут в этом же порядке, каждый с новой страницы; строки — ссылки."""
    return ("<ol class='toc'>" + "".join(
        f"<li><a href='#block-{key}'>{html.escape(title)}</a></li>" for key, title in BLOCKS)
        + "</ol>")


def render_html(report: dict[str, Any]) -> str:
    """Тело документа сводки — те же числа, что в сообщении, таблицами."""
    esc = html.escape
    out = [f"<h1>Сводка по проекту «{esc(report['project'])}»</h1>",
           f"<div class='sub'>{esc(_title(report))}</div>", _toc_html()]

    def missing(block: dict[str, Any]) -> str:
        return f"<p class='missing'>{esc(block.get('reason') or 'Данных нет.')}</p>"

    cover = [item for item in tiles(report)
             if (item.get('group') != 'gpr_readiness' and item['label'] != 'Выполнение по ГПР')
             or item.get('gpr_role') in ('forecast', 'rnv', 'tail_risk')]
    if not any(item.get('gpr_role') == 'forecast' for item in cover):
        cover.append(dict(label='Оценка окончания учтённых работ', value='нет данных',
                          note='На выбранную дату нет подтверждённого прогноза окончания работ. Плановая дата не заменяет прогноз.',
                          tone='missing', group='gpr_readiness', gpr_role='forecast'))
    out.append("<section data-executive-block='cover'>" + _tiles_html(cover, tiles_footnote(report)) + "</section>")
    findings_html = []
    for item in report.get("findings") or []:
        # Detailed GPR/source and alternate scope conclusions belong in Monitor.
        if item.get('topic') in {'Стройка', 'Срок', 'Корпуса', 'Натуральный факт', 'Отстающие работы'}:
            continue
        tone = f" {item['tone']}" if item.get("tone") else ""
        source = (f" <span class='source'>Источник: {esc(item['source'])}.</span>"
                  if item.get("source") else "")
        findings_html.append(f"<li class='finding{tone}' data-report-topic='{esc(item['topic'], quote=True)}'><b>{esc(item['topic'])}.</b> "
                             f"{esc(item['text'])}{source}</li>")
    out.append("<section data-executive-block='main'>" +
               (_block_heading("main") + "<ul class='findings'>" + ''.join(findings_html) + "</ul>"
                if findings_html else '') + "</section>")

    out.append("<section data-executive-block='gpr'>" + _block_heading("build"))
    out.append(_gantt_html(report) + "</section>")
    out.append("<section data-executive-block='people'><h3>Люди на площадке</h3>")
    out.append(_crew_html(report.get("crew") or {}, report["kind"]) + "</section>")
    out.append("<section data-executive-block='gpr-works'>" + _works_html(report.get("crew") or {}, report["kind"]) + "</section>")

    out.append("<section data-executive-block='photos'>" + _photos_html(report.get("photos") or {}, report["kind"]) + "</section>")

    out.append("<div class='report-sales' data-executive-block='sales'>" + _block_heading("sales"))
    block = report.get("sales") or {}
    if block.get("state") == "ok":
        def fact_cells(fact: dict[str, Any]) -> list[str]:
            return [str(fact["contracts"]), _rub(fact["amount"]), _area(fact["area"]),
                    _pieces(fact) or "—",
                    _rub(fact.get("price_flats")) if fact.get("price_flats") else "—"]

        month, quarter = block["month"], block["quarter"]
        rows = [[f"За {PERIODS[report['kind']]}", *fact_cells(block["period"])]]
        if report["kind"] != "month":
            rows.append([f"С начала месяца ({_month_name(month['key'])})",
                         *fact_cells(month["fact"])])
        rows.append([f"С начала квартала ({_quarter_name(quarter['key'])})",
                     *fact_cells(quarter["fact"])])
        out.append(_table(["Факт", "Договоров", "Сумма", "Площадь квартир и помещений",
                           "Машиноместа и кладовые", "Цена квартир, ₽/м²"], rows))
        plans = []
        if month.get("fm"):
            plans.append(["План финмодели на месяц", _rub(month["fm"]["amount"]),
                          _area(month["fm"]["area"])])
        if quarter.get("fm"):
            plans.append(["План финмодели на квартал", _rub(quarter["fm"]["amount"]),
                          _area(quarter["fm"]["area"])])
        if quarter.get("bank"):
            plans.append(["План банка на квартал", _rub(quarter["bank"]["amount"]),
                          _area(quarter["bank"].get("area"))])
        if plans:
            out.append(_table(["План", "Сумма", "Площадь"], plans))
        if quarter.get("bank_reason"):
            out.append(f"<p class='note'>{esc(quarter['bank_reason'])}</p>")
        if block.get("funnel") or block.get("pipeline"):
            out.append(f"<p>{esc(_funnel_line(block, report['kind']))}</p>")
            out.append(_funnel_figure(block, report["kind"]))
        if _managers_line(block):
            out.append(f"<p class='note'>{esc(_managers_line(block))}</p>")
        if block.get("booking_warning"):
            out.append(f"<p class='note warn'>{esc(block['booking_warning'])}</p>")
        if block.get("bookings"):
            out.append(f"<p>{esc(_bookings_line(block['bookings'], report['kind'], stale=bool(block.get('booking_warning'))))}</p>")
        out.append(f"<p class='note'>{esc(_signed_note(quarter, block.get('registered')))}</p>")
        if block.get("stale"):
            out.append(f"<p class='note warn'>Договоры загружены {_day(block['uploaded'])}, "
                       "более поздние сделки в сводку не попали.</p>")
    else:
        out.append(missing(block))

    out.append(_sales_chart(report.get("sales") or {}))
    if (report.get("sales") or {}).get("state") == "ok":
        out.append(_sales_depth_html(report["sales"], report["kind"]))

    out.append("</div><section data-executive-block='funding'>" + _block_heading("funding"))
    out.append(admin_cash.render(report.get("admin_expenses_cash") or {},
        admin_expenses.render(report.get("admin_expenses") or
        admin_expenses.unavailable("Расшифровка АХР не получена.")), show_tiles=False))
    out.append(_funding_html(report))
    out.append(_funding_chart(report))
    out.append(_funding_depth_html(report))
    out.append(_schedule_html(report.get("funding_schedule") or {}) + "</section>")

    out.append("<div class='keep' data-executive-block='credit'>" + _block_heading("credit"))
    # Главное — простая таблица (владелец, 27.10.2026); подробный расчёт того же
    # прогноза (проценты, отсрочка, раскрытие, допущения) — свёрнутым под ней.
    # Одним куском: заголовок раздела держится вместе с первым куском под ним.
    parts = [_credit_due_html(report.get("credit_due") or {})]
    block = report.get("credit") or {}
    if block.get("state") == "ok":
        parts.append("<details class='credit-more'><summary>Как посчитано: проценты, "
                     "отсрочка, раскрытие эскроу и допущения</summary>"
                     + credit_repayment.render_html(block) + "</details>")
    out.append("\n".join(parts) + "</div>")

    block = report.get("budget") or {}
    out.append('<section data-executive-block="budget"><section data-budget-panel="articles">')
    if block.get("state") in {"ok", "partial"}:
        month = _date(block["month"])
        elapsed = _month_elapsed(month, _date(report["end"]))
        # Заголовок, подпись и таблица статей — одним куском: заголовок внизу
        # страницы без таблицы под ним читается как пустой раздел.
        out.append("<div class='keep'>" + _block_heading("budget")
                   + f"<div class='sub'>{_MONTHS[month.month - 1]} {month.year}: план — "
                   f"БДДС, оплачено — РСС на "
                   f"{_day(report['end'])}; прошло {_pct(elapsed)} месяца</div>"
                   + _budget_articles_html(block.get("by_budget_article") or {}) + "</div>")
        if block.get("reason"):
            out.append(f"<p class='note warn'>{esc(block['reason'])}</p>")
        out.append(f"<p class='note'>Оплаты — из отчёта РСС от {_day(block['rss'])}.</p>")
    else:
        out.append(_block_heading("budget"))
        out.append(missing(block))

    out.append('</section>')
    out.append('<section data-budget-panel="overview">' + _budget_chart(report.get("budget") or {}) + '</section>')
    if (report.get("budget") or {}).get("state") in {"ok", "partial"}:
        out.append(_budget_depth_html(report["budget"], _date(report["end"])))

    out.append("</section><section data-executive-block='legal'>" + _block_heading("legal"))
    out.append(_legal_html(report.get("legal") or {}) + "</section>")
    out.append("<section data-executive-block='info'>" + _block_heading("info"))
    block = report.get("notes") or {}
    if block.get("state") != "ok":
        out.append(missing(block))
    elif not block.get("open") and not block.get("closed"):
        out.append("<p class='note'>Открытых вопросов нет, за период записей не было.</p>")
    else:
        for note in block.get("open") or []:
            mark = " (новое)" if note.get("changed") else ""
            out.append(f"<div class='item'><b>{esc(note['topic'])}</b>{mark}: "
                       f"{esc(note['text'])} <span class='note'>— {_day(note['at'])}, "
                       f"{esc(note['author'])}</span></div>")
        for note in block.get("closed") or []:
            out.append(f"<div class='item'><b>{esc(note['topic'])}</b> — вопрос закрыт: "
                       f"{esc(note['text'])} <span class='note'>— {_day(note['at'])}, "
                       f"{esc(note['author'])}</span></div>")
    out.append("</section>")
    if _built_words(report):
        out.append(f"<p class='note built'>{esc(_built_words(report))}</p>")
    return "\n".join(_keep_headings([part for part in out if part]))


def _claims_words(card: dict[str, Any], direction: str) -> str:
    items = [claim for claim in card["claims"] if claim["direction"] == direction]
    return "; ".join(f"{claim['label']} — {_rub(claim['amount'])}"
                     + (" (растёт)" if claim["growing"] else "") for claim in items)


LEGAL_UNCHECKED = ("(Внесено по документам владельца, юрист ещё не проверил — "
                   "проверьте и подтвердите на странице сводки.)")

LEGAL_EMPTY = ("Споры в реестр пока не внесены, поэтому в сводке их нет. Загрузите "
               "документы спора на странице сводки, проверьте карточку, которую "
               "предложит Платон, и подтвердите её.")
LEGAL_NONE_OPEN = "Открытых споров нет, за период ни один спор не закрыт."


def _legal_lines(block: dict[str, Any]) -> list[str]:
    """Споры для сообщения: строка на спор — текущий статус, без истории."""
    esc = html.escape
    if block.get("state") != "ok":
        return [esc(block.get("reason") or "Реестр споров не собран.")] if block else []
    if not block.get("recorded"):
        return [LEGAL_EMPTY]
    if not block.get("open") and not block.get("closed"):
        return [LEGAL_NONE_OPEN]
    out = []
    for item in (block.get("open") or []) + (block.get("closed") or []):
        card = item["card"]
        line = (f"• <b>{esc(card['counterparty'])}</b>"
                + (f", дело {esc(card['court_case'])}" if card.get("court_case") else "")
                + f" — {esc(_legal_stage(card))}."
                + (f" {esc(_sentence(card['subject']))}" if card["subject"] else ""))
        amounts = _legal_sum(item["totals"])
        if amounts:
            text = _sentence("; ".join(amounts))
            line += " " + text[:1].upper() + text[1:]
        if item.get("unchecked"):
            line += " " + LEGAL_UNCHECKED
        out.append(line)
    return out


CONTRACT_RISK_LIMIT = 30
_CONTRACT_PERFORMANCE_FIELDS = (
    'id', 'source_kind', 'contractor', 'customer', 'contract', 'contract_date', 'contract_identity_kind',
    'source_date', 'source', 'sources', 'subject', 'deadline', 'deadline_source', 'deadline_passed',
    'manual_deadline_reference', 'amount', 'amount_basis', 'amount_source_label', 'amount_source', 'amount_documents',
    'completed', 'completed_basis',
    'completion_ratio', 'monetary_comparable', 'completed_works', 'completed_materials', 'works_materials_split',
    'works_materials_note', 'progress', 'statement_progress', 'summary_progress', 'reported_performance_sources',
    'observation_forecast', 'risk', 'advance', 'warnings', 'performance_basis', 'date_evidence', 'rss_match',
    'logical_ownership', 'source_correction', 'raw_observations', 'raw_member_ids', 'logical_id', 'source_snapshot_id')


def contract_risks(project: str, end: Any) -> dict[str, Any]:
    """Complete performance records plus the existing bounded alert selection.

    The register is the one owner of the forecast and payments; the summary
    only selects and orders its rows."""
    import developaid_monitor_contract_risk as contract_risk
    import developaid_monitor_contracts as contracts
    view = contracts.build(project, _date(end).isoformat())
    rows = view.get("rows") or []
    if not rows:
        return dict(_missing(view.get("empty_reason") or "Договоров из накопительных на дату сводки нет."),
                    performance_rows=[], performance_summary={'records': 0, 'primary_known': 0,
                    'source_only_known': 0, 'unknown': 0, 'source_percentages': 0})
    at_risk = sorted((r for r in rows if (r.get("risk") or {}).get("status") in contract_risk.WARNING_STATUSES),
                     key=contract_risk.severity)
    def project_record(row):
        return copy.deepcopy({key: row.get(key) for key in _CONTRACT_PERFORMANCE_FIELDS})

    performance = [project_record(row) for row in rows]
    known = sum(_work_contract_metric(row).get('ratio') is not None for row in performance)
    source_only = sum(_work_contract_metric(row).get('ratio') is None and bool(_work_statement_sources(row))
                      for row in performance)
    return {"state": "ok", "total": len(rows), "summary": view.get("risk_summary") or {},
            "rows": [project_record(row) for row in at_risk[:CONTRACT_RISK_LIMIT]],
            "omitted": max(0, len(at_risk) - CONTRACT_RISK_LIMIT),
            "basis": view.get("risk_basis") or "",
            'performance_rows': performance,
            'performance_summary': {'records': len(performance), 'primary_known': known,
                'source_only_known': source_only, 'unknown': len(performance)-known-source_only,
                'source_percentages': sum(len(_work_statement_sources(row)) for row in performance)},
            'performance_source_date': view.get('source_date')}


def _contract_risk_words(block: dict[str, Any]) -> str:
    summary = block.get("summary") or {}
    counts = summary.get("counts") or {}
    parts = [f"{label}: {counts[key]}" for key, label in (
        ("overdue", "срок договора прошёл"), ("late", "не успевают к сроку"),
        ("stalled", "работы стоят")) if counts.get(key)]
    text = ("Договоры под угрозой срыва срока — " + "; ".join(parts) + "." if parts else
            "Подтверждённых предупреждений о срыве срока не найдено.")
    missing = counts.get("unknown", 0) + counts.get("no_deadline", 0)
    if missing:
        text += f" По {missing} договорам прогноз или срок не подтверждён; отсутствие сигнала не означает, что они успевают."
    unknown = summary.get("unworked_at_risk_unknown_count", 0)
    if unknown:
        text += f" По {unknown} договорам под угрозой итог оплаты сверх выполнения неизвестен."
        known = summary.get("unworked_at_risk_confirmed_total")
        if known:
            text += f" По договорам с подтверждёнными данными известная часть — {_rub(known)}."
    elif summary.get("unworked_at_risk_total"):
        text += (f" По ним оплачено сверх выполнения {_rub(summary['unworked_at_risk_total'])}"
                 " — риск неотработки аванса.")
    return text


def _contract_risk_lines(block: dict[str, Any]) -> list[str]:
    esc = html.escape
    if block.get("state") != "ok":
        return [esc(block.get("reason") or "Договоры не собраны.")] if block else []
    lines = [esc(_contract_risk_words(block))]
    for row in block.get("rows") or []:
        risk = row.get("risk") or {}
        advance = row.get("advance") or {}
        line = (f"• <b>{esc(row.get('contractor') or 'Подрядчик')}</b>, {esc(row.get('contract') or '')}"
                f" — {esc(risk.get('label') or '')}; срок {_day(row.get('deadline'))}"
                + (f", прогноз {_day(risk['forecast_finish'])}" if risk.get("forecast_finish") else "")
                + (f", сверх выполненных {'работ' if advance.get('basis') == 'works' else 'объёмов'} оплачено "
                   f"{_rub(advance['unworked'])}" if (advance.get("unworked") or 0) > 0 else "")
                + (f", оплата не подтверждена: {esc(advance.get('reason') or 'недостаточно данных')}"
                   if advance.get("paid") is None else "")
                + (f", переплата не определена: {esc(advance.get('reason') or 'недостаточно данных')}"
                   if advance.get("paid") is not None and advance.get("unworked") is None else "")
                + ".")
        lines.append(line)
    return lines


def _contract_brief(value: Any, limit: int = 130) -> str:
    text = re.sub(r'\s+', ' ', str(value or '')).strip()
    # The cause can follow a positive first clause ("totals are known; the
    # constituent quantities are not"). Keep both clauses when shortening.
    text = text.rstrip('. ')
    return text if len(text) <= limit else text[:limit-1].rsplit(' ', 1)[0] + '…'


def _contract_performance_change(row: dict[str, Any]) -> str:
    progress = row.get('progress') or {}
    delta = progress.get('delta_percent_points')
    if progress.get('comparison_state') == 'comparable' and delta is not None:
        label = 'Корректировка' if progress.get('change_kind') == 'correction' else 'Изменение'
        value = f'{delta:+.1f}'.replace('.', ',') if delta else '0,0'
        text = f'{label}: {value} п.п.'
        if progress.get('period_days') is not None:
            text += f" за {progress['period_days']} дн."
    elif len(progress.get('series') or []) == 1:
        text = 'Один снимок; изменения пока не определены'
    else:
        text = _contract_brief(progress.get('comparison_reason')) or 'Нет сопоставимых снимков'
    date = progress.get('observation_date')
    return html.escape(text) + (f"<div class='contract-caption'>Снимок {_day(date)}</div>" if date else '')


def _contract_performance_term(row: dict[str, Any]) -> str:
    risk, observation = row.get('risk') or {}, row.get('observation_forecast') or {}
    term = 'Срок ' + _day(row['deadline']) if row.get('deadline') else 'Срок не указан'
    if risk.get('forecast_finish') or risk.get('status') == 'done' or (
            observation.get('scope') == 'uploaded_statements' and observation.get('eligible') is True):
        signal = _work_contract_forecast(row)
    elif risk.get('status') == 'overdue':
        delay = risk.get('delay_days')
        signal = f'Срок прошёл на {int(delay)} дн.' if delay and delay > 0 else 'Срок договора прошёл'
    elif risk.get('status') == 'stalled':
        signal = 'Свежий темп не подтверждён'
    elif risk.get('status') == 'late':
        signal = risk.get('label') or 'Есть риск сдвига срока'
    else:
        signal = 'Прогноз не рассчитан'
    return html.escape(term) + "<div class='contract-caption'>" + html.escape(signal) + '</div>'


def _contract_performance_details(row: dict[str, Any]) -> str:
    esc = html.escape
    progress, risk, advance = row.get('progress') or {}, row.get('risk') or {}, row.get('advance') or {}
    messages = list(dict.fromkeys(str(value) for value in [
        row.get('performance_basis'), progress.get('reason'),
        (row.get('statement_progress') or {}).get('why'), (row.get('summary_progress') or {}).get('why'),
        progress.get('comparison_reason'), risk.get('reason'),
        (row.get('observation_forecast') or {}).get('reason'), advance.get('reason'),
        *(row.get('warnings') or [])] if value))
    sources = row.get('sources') or ([row['source']] if row.get('source') else [])
    body = ''.join('<div>' + esc(' · '.join(str(source.get(key)) for key in ('filename', 'sheet', 'row')
                                         if source.get(key))) + '</div>' for source in sources)
    if row.get('amount_documents'):
        body += '<div>Полная цена: '+esc(str(row.get('amount_source_label') or 'Договор или ДС'))+'</div>'
        source = row.get('amount_source') or {}
        if source.get('quote'):
            body += '<blockquote>'+esc(str(source['quote']))+'</blockquote>'
    for index, source in _work_statement_sources(row):
        year = f" за {source['period_year']} год" if source.get('period_year') else ''
        body += f"<div class='contract-source-percentage'>Ведомость {index}" + esc(year) + ': ' + _pct(source['completion_ratio']) + ' стоимости ведомости.</div>'
    if advance.get('paid') is not None:
        body += '<div>Оплачено по реестру: '+_rub(advance['paid'])+'.</div>'
    if advance.get('unworked') is not None:
        body += '<div>Оплачено сверх выполнения: '+_rub(advance['unworked'])+'.</div>'
    if messages:
        body += '<ul>' + ''.join('<li>'+esc(value)+'</li>' for value in messages) + '</ul>'
    series = progress.get('series') or []
    if series:
        body += '<table><thead><tr><th>Снимок</th><th>Показатель источника</th></tr></thead><tbody>'
        for point in series:
            value = _pct(point.get('ratio')) + ' ' + str(point.get('basis_label') or '')
            body += '<tr><td>'+_day(point.get('observation_date'))+'</td><td>'+esc(value)
            if point.get('ratio') is None and point.get('reason'):
                body += '<div>'+esc(point['reason'])+'</div>'
            body += '</td></tr>'
        body += '</tbody></table>'
    if row.get('source_correction'):
        body += '<p>Реквизиты уточнены владельцем. Цена и выполнение показаны по выбранным источникам.</p>'
        if row['source_correction'].get('warning'):
            body += '<p>'+esc(row['source_correction']['warning'])+'</p>'
    elif row.get('logical_ownership'):
        body += '<p>Исходные карточки сохранены отдельно. Финансовый источник, срок и общий прогноз между ними не выбраны.</p>'
        for source_row in row.get('raw_observations') or []:
            heading = ' · '.join(str(value) for value in
                (source_row.get('contract'), _day(source_row.get('contract_date')),
                 'данные на '+_day(source_row.get('source_date'))) if value)
            body += "<section class='contract-raw-observation' data-raw-contract='"+esc(str(source_row.get('id') or ''), quote=True)+"'><b>Исходная карточка: "+esc(heading)+'</b>'
            body += '<p>'+esc(_work_contract_progress(source_row))+'</p>'
            body += _contract_performance_details(source_row)+'</section>'
    return ("<details class='contract-performance-details'><summary>Источники и замечания</summary>"
            + body + '</details>') if body else ''


def _contract_performance_html(block: dict[str, Any]) -> str:
    esc = html.escape
    columns = ('Подрядчик и договор', 'Выполнение, %', 'Изменение', 'Срок и прогноз')
    out = ['<h3>Договоры: выполнение и сроки</h3>']
    if block.get('state') != 'ok':
        return ''.join(out) + "<p class='missing'>" + esc(block.get('reason') or 'Данные договоров не собраны.') + '</p>'
    records = block.get('performance_rows') or []
    summary = block.get('performance_summary') or {}
    words = f"Записей источников: {len(records)}. Общий процент известен: {summary.get('primary_known', 0)}."
    if summary.get('source_only_known'):
        words += f" Ещё у {summary['source_only_known']} показаны проценты отдельных ведомостей."
    if summary.get('unknown'):
        words += f" Не подтверждён показатель: {summary['unknown']}."
    out.append("<p class='contract-performance-summary'>"+esc(words)+'</p>')
    out.append("<div class='contract-performance-scroll' tabindex='0' aria-label='Договоры: выполнение и сроки'>"
               "<table class='contract-performance'><colgroup><col style='width:27%'><col style='width:25%'>"
               "<col style='width:24%'><col style='width:24%'></colgroup><thead>"
               + _row(columns, True) + '</thead><tbody>')
    for row in records:
        name = '<b>'+esc(row.get('contractor') or 'Подрядчик не указан')+'</b><div>'+esc(row.get('contract') or 'Номер не указан')
        if row.get('contract_date'):
            name += ' от '+_day(row['contract_date'])
        ownership = row.get('logical_ownership') or {}
        caption = ('Реквизиты уточнены' if row.get('source_correction') else
                   'Единый договор: исходные карточки отдельно' if ownership.get('resolution_status') == 'confirmed' else
                   'Принадлежность исходных карточек не подтверждена' if ownership else
                   'КС-2 по сводной' if _work_closing_summary(row) else 'Накопительные КС-6а')
        name += '</div><div class="contract-caption">'+caption+'</div>'
        if row.get('logical_ownership') and not row.get('source_correction'):
            name += '<div class="contract-ownership-summary"><p>Финансовый источник, срок и общий прогноз между карточками не выбраны.</p>'
            for raw in row.get('raw_observations') or []:
                source = 'Исходная карточка '+str(raw.get('contract') or 'без номера')
                source += ' от '+_day(raw.get('contract_date'))+' · данные на '+_day(raw.get('source_date'))
                name += '<div class="contract-ownership-observation"><b>'+esc(source)+'</b><div>'+esc(_work_contract_progress(raw, include_change=False))+'</div></div>'
            name += '</div>'
        name += _contract_performance_details(row)
        metric = esc(_work_contract_progress(row, include_change=False, include_reason=False)).replace('; ', '<br>')
        if _work_contract_metric(row).get('ratio') is None:
            reason = ((row.get('progress') or {}).get('reason') or (row.get('summary_progress') or {}).get('why')
                      or (row.get('statement_progress') or {}).get('why'))
            if reason:
                metric += "<div class='contract-caption'>"+esc(_contract_brief(reason))+'</div>'
        out.append("<tr data-contract-id='"+esc(str(row.get('id') or ''), quote=True)+"' data-source-kind='"
                   +esc(str(row.get('source_kind') or ''), quote=True)+"'>"
                   +''.join('<td data-label="'+esc(label, quote=True)+'">'+cell+'</td>'
                            for label, cell in zip(columns, (
                                name, metric, _contract_performance_change(row), _contract_performance_term(row))))+'</tr>')
    out.append('</tbody></table></div>')
    return ''.join(out)


def _contract_risks_html(block: dict[str, Any]) -> str:
    if 'performance_rows' in block:
        return _contract_performance_html(block)
    return _contract_alerts_html(block)


def _contract_alerts_html(block: dict[str, Any]) -> str:
    esc = html.escape
    out = ["<h3>Договоры под угрозой срыва срока</h3>"]
    if block.get("state") != "ok":
        out.append(f"<p class='missing'>{esc(block.get('reason') or 'Договоры не собраны.')}</p>")
        return "".join(out)
    out.append(f"<p>{esc(_contract_risk_words(block))}</p>")
    rows = []
    for row in block.get("rows") or []:
        risk = row.get("risk") or {}
        advance = row.get("advance") or {}
        delay = risk.get("delay_days")
        rows.append([
            f"<b>{esc(row.get('contractor') or 'Подрядчик не указан')}</b><br>{esc(row.get('contract') or '')}"
            + (f" от {_day(row.get('contract_date'))}" if row.get("contract_date") else ""),
            esc(risk.get("label") or "—"),
            _day(row.get("deadline")),
            esc(_work_contract_forecast(row)),
            (f"{_rub(row['completed'])}"
             + (f" из {_rub(row['amount'])}" if row.get("amount") is not None else "") + "<br>"
             if row.get("completed") is not None else "") + esc(_work_contract_progress(row)),
            _rub(advance.get("paid"))
            + (f"<br><span style='color:#5b6b7d'>{esc(advance.get('reason') or 'Итог оплаты не подтверждён.')}</span>"
               if advance.get("paid") is None else ""),
            (_rub(advance.get("unworked")) if advance.get("unworked") is not None else "—")
            + (f"<br><span style='color:#5b6b7d'>с материалами {_rub(advance['unworked_with_materials'])}</span>"
               if advance.get("unworked_with_materials") is not None and (advance.get("unworked") or 0) > 0 else "")
            + (f"<br><span style='color:#5b6b7d'>{esc(advance.get('reason') or 'Переплата не определена.')}</span>"
               if advance.get("paid") is not None and advance.get("unworked") is None else "")])
    if rows:
        out.append("<table class='legal'>" + _row(["Подрядчик, договор", "Сигнал", "Срок", "Прогноз",
                                                   "Выполнено", "Оплачено", "Сверх выполненных работ"], True)
                   + "".join(_row(row) for row in rows) + "</table>")
    if block.get("omitted"):
        out.append(f"<p class='note'>Ещё {block['omitted']} договоров под угрозой — полный список в Мониторе.</p>")
    return "".join(out)


def _legal_html(block: dict[str, Any]) -> str:
    """Споры и претензии: строка на спор — контрагент, предмет, стадия, ближайшая
    дата, сумма. Требования по пунктам, хронология и позиция — в карточке на
    странице, не в сводке (владелец, 23.10.2026: «надо текущий статус только»)."""
    esc = html.escape
    if block.get("state") != "ok":
        return f"<p class='missing'>{esc(block.get('reason') or 'Реестр споров не собран.')}</p>"
    items = (block.get("open") or []) + (block.get("closed") or [])
    if not block.get("recorded"):
        return f"<p class='missing'>{esc(LEGAL_EMPTY)}</p>"
    if not items:
        return f"<p>{esc(LEGAL_NONE_OPEN)}</p>"
    names = block.get("statuses") or legal_cases.STATUSES
    rows = []
    for item in items:
        card = item["card"]
        stage = names.get(card["status"], card["status"])
        if card["status"] == "closed":
            stage = "Закрыт за период"
        rows.append([
            f"<b>{esc(card['counterparty'])}</b>"
            + (f"<br><span style='color:#5b6b7d'>дело {esc(card['court_case'])}</span>"
               if card.get("court_case") else "")
            + (f"<br><i>{esc(LEGAL_UNCHECKED)}</i>" if item.get("unchecked") else ""),
            esc(card["subject"] or "—"),
            esc(stage),
            _day(card["deadline"]) if card["status"] != "closed" else "—",
            "<br>".join(esc(piece[:1].upper() + piece[1:])
                        for piece in _legal_sum(item["totals"])) or "—"])
    return ("<table class='legal'>"
            + _row(["Контрагент", "Предмет", "Стадия", "Ближайшая дата", "Сумма"], True)
            + "".join(_row(row) for row in rows) + "</table>")


def _keep_headings(parts: list[str]) -> list[str]:
    """Заголовок раздела — вместе с первым блоком под ним, чтобы не висел внизу страницы."""
    out: list[str] = []
    index = 0
    while index < len(parts):
        part = parts[index]
        if part.startswith("<h2") and part.endswith("</h2>") and index + 1 < len(parts):
            out.append(f"<div class='keep'>{part}{parts[index + 1]}</div>")
            index += 2
            continue
        out.append(part)
        index += 1
    return out
