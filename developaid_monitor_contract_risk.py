"""Contract deadline and unworked-advance warnings for the contract register.

One owner for the legal team's signals. The register (`developaid_monitor_contracts.build`)
calls :func:`assess` once per contract row and :func:`payments` once per build;
the Monitor page and the management summary read the stored result.

Deadline forecast. The contract is a money obligation: it is fulfilled when its
full confirmed price is executed. The pace is the money of dated, deduplicated,
completed cumulative periods that lie wholly within the last 90 days, divided by
the calendar days from the first such period's start to the last one's end. A
pace older than 45 days is not extrapolated. Without a confirmed full price, a
comparable VAT basis or a pace, the forecast stays unknown with its reason.
This is an indicator from accepted money, not physical readiness.

Works and materials. When the books separate «Стоимость СМР» and «Стоимость
материалы», the pace is works only and the unworked advance is paid over works;
paid over works plus delivered materials is a reference line.

Unworked advance. Payments come from «Реестр платежей» of the same RSS workbook.
The full current raw owner roster resolves an exact number and provided party/
date constraints. A missing contract date does not block a unique owner; raw
dates are never filled. L/M distributions are a separate, nonadditive level.
Payments after the cut are not facts for the cut. Paid minus executed is
shown as «оплачено сверх выполнения»; the word «аванс» in a payment purpose is
reference only and never classifies money.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re
from typing import Any

PACE_WINDOW_DAYS = 90
STALE_AFTER_DAYS = 45

# Order is severity; the page and the summary sort by it.
STATUSES = {
    "overdue": "Срок договора прошёл",
    "late": "Не успевает к сроку",
    "stalled": "Работы стоят",
    "unknown": "Прогноз неизвестен",
    "no_deadline": "Срок не указан",
    "on_track": "Успевает",
    "done": "Выполнено",
}
WARNING_STATUSES = ("overdue", "late", "stalled")


def _day(value: Any) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        text = str(value or "")
        day = dt.date.fromisoformat(text)
        return day if day.isoformat() == text else None
    except ValueError:
        return None


def _tolerance(value: float) -> float:
    return max(0.01, abs(value) * 1e-7)


def forecast(*, amount: float | None, completed: float | None, comparable: bool,
             periods: list[tuple], cut: dt.date, deadline: dt.date | None,
             works: float | None = None, materials: float | None = None) -> dict:
    """Status of one contract against its deadline from accepted money pace.

    When the books separate works (СМР) and materials, the pace is works only:
    a delivery of materials does not move the deadline (owner's decision). The
    remaining part is the price less executed works and delivered materials;
    materials still to come stay inside it, so the forecast errs on the late
    side. Without the split the total pace is used and the reason says so."""
    split = works is not None and materials is not None
    result = {"status": "unknown", "label": "", "forecast_finish": None, "delay_days": None,
              "remaining": None, "pace_per_day": None, "pace_window": None, "reason": "",
              "pace_basis": "works" if split else "total"}

    def done(status: str, reason: str = "", **values) -> dict:
        return dict(result, status=status, label=STATUSES[status], reason=reason, **values)

    if amount is None or amount <= 0:
        reason = ("Нет подтверждённой полной суммы договора. Завершение по накопительным неизвестно, "
                  "срок окончания не прогнозируется.")
        return done("overdue" if deadline and deadline < cut else "unknown", reason)
    if completed is None or not comparable:
        reason = ("Выполнение по накопительным на дату среза не подтверждено." if completed is None else
                  "Сумма договора и выполнение по накопительным имеют несопоставимую базу НДС.")
        reason += " Завершение по накопительным неизвестно, срок окончания не прогнозируется."
        return done("overdue" if deadline and deadline < cut else "unknown", reason)
    remaining = amount - completed
    if remaining <= _tolerance(amount):
        return done("done", "Выполнение по накопительным достигло полной суммы договора.", remaining=0.0)
    window_start = cut - dt.timedelta(days=PACE_WINDOW_DAYS)
    # (start, end, money) where money is works when split, else the total.
    periods = [(p[0], p[1], (p[3] if split else p[2]) if len(p) > 3 else p[2]) for p in periods
               if not split or len(p) > 3 and p[3] is not None]
    recent = sorted(p for p in periods if p[0] >= window_start and p[1] <= cut)
    pace = None
    finish = None
    reason = ""
    if not recent:
        reason = "В последние 90 дней нет закрытых периодов выполнения; текущий темп неизвестен."
    elif (cut - recent[-1][1]).days > STALE_AFTER_DAYS:
        reason = "Последний период выполнения закончился больше 45 дней назад; текущий темп не экстраполируется."
    else:
        days = (recent[-1][1] - recent[0][0]).days + 1
        money = math.fsum(p[2] for p in recent)
        if money <= 0:
            reason = "В последних периодах нет положительного выполнения."
        else:
            pace = money / days
            remaining_days = math.ceil(remaining / money * days - 1e-10)
            if remaining_days > 36500:
                reason = "При текущем темпе остаток займёт больше 100 лет; прогноз не показывается."
                pace = None
            else:
                finish = cut + dt.timedelta(days=remaining_days)
    if not split:
        note = "В накопительных работы и материалы не разделены: темп посчитан по общей сумме."
        reason = (reason + " " + note).strip()
    values = {"remaining": remaining, "pace_per_day": pace,
              "pace_window": ([recent[0][0].isoformat(), recent[-1][1].isoformat()] if pace else None),
              "forecast_finish": finish.isoformat() if finish else None}
    if deadline and deadline < cut:
        delay = ((finish or cut) - deadline).days
        return done("overdue", reason, delay_days=delay if finish else (cut - deadline).days, **values)
    if pace is None:
        # No current production with work remaining is itself the warning.
        return done("stalled" if recent or periods else "unknown", reason, **values)
    if not deadline:
        return done("no_deadline", "Срок договора не указан; прогноз окончания показан без сравнения.", **values)
    if finish > deadline:
        return done("late", reason, delay_days=(finish - deadline).days, **values)
    return done("on_track", reason, delay_days=0, **values)


def _norm(value: Any) -> str:
    value = str(value or "").casefold().replace("ё", "е")
    return re.sub(r"\s+", " ", re.sub(r'[«»“”"]', "", value)).strip()


def payment_identity(row: dict, *, reference_key) -> tuple:
    """The same canonical party/number policy used for RSS, never persisted IDs."""
    _, contractor, number = reference_key(row)
    return contractor, number, _day(row.get("contract_date"))


_PAYMENT_PURPOSES = ('advance', 'execution', 'guarantee_return', 'unclassified')
_PAYMENT_PURPOSE_ENTRY_LIMIT = 100
_PAYMENT_PURPOSE_TEXT_LIMIT = 512


def _payment_purpose(text: Any, *, allocation: bool = False, observed: bool = True) -> tuple[str, str]:
    """Describe an explicit source label, never the residual of another sum."""
    if not observed or not isinstance(text, str) or not text.strip():
        return 'unclassified', 'Назначение платежа не указано или роль столбца не подтверждена.'
    purpose = re.sub(r'\s+', ' ', text.casefold().replace('ё', 'е')).strip()
    if allocation:
        category = {'аванс': 'advance', 'выполнение': 'execution', 'гу': 'guarantee_return'}.get(purpose)
    else:
        # Only a direct phrase and a closed contract reference are allowed.
        # A free-text suffix could contain a second, unrelated payment purpose.
        reference = (r' по договору(?: подряда)?\s*№\s*'
            r'[0-9a-zа-я]+(?:\s*[./-]\s*[0-9a-zа-я]+)*'
            r'(?:\s+от\s*(?P<reference_date>[0-9]{2}\.[0-9]{2}\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2}))?')
        phrases = {'advance': ('аванс', 'авансовый платеж'),
            'execution': ('оплата выполненных работ', 'оплата выполнения'),
            'guarantee_return': ('возврат гарантийного удержания', 'возврат гарантийных удержаний', 'возврат гу')}
        category = None
        for name, values in phrases.items():
            for phrase in values:
                match = re.fullmatch(re.escape(phrase) + '(?:' + reference + ')?', purpose)
                if match is None:
                    continue
                day = match.group('reference_date')
                if day:
                    try:
                        parts = day.split('.') if '.' in day else day.split('-')[::-1]
                        dt.date(int(parts[2]), int(parts[1]), int(parts[0]))
                    except ValueError:
                        continue
                category = name
                break
            if category is not None:
                break
    return (category, '') if category else ('unclassified', 'В исходной пометке нет одного явного назначения платежа.')


def _purpose_evidence(text: Any, cell: str | None, *, allocation: bool = False,
                      observed: bool = True) -> dict:
    category, reason = _payment_purpose(text, allocation=allocation, observed=observed)
    text = text if isinstance(text, str) else ''
    return {'category': category, 'reason': reason, 'text': text[:_PAYMENT_PURPOSE_TEXT_LIMIT],
            'text_truncated': len(text) > _PAYMENT_PURPOSE_TEXT_LIMIT, 'cell': cell,
            'level': 'allocation' if allocation else 'primary'}


def _cash_origin(payment: dict) -> tuple | None:
    source = payment.get('source') or {}
    key, sheet, row = source.get('payment_source_key'), source.get('sheet'), source.get('row')
    if (isinstance(key, str) and re.fullmatch(r'[0-9a-f]{64}', key)
            and sheet == 'Реестр платежей' and type(row) is int and row > 0):
        return key, sheet, row
    return None


def _purpose_scope(rows: list[dict], *, state: str, total: float | None,
                   conflicts: set, detail: str) -> dict:
    """Partition one existing scope; bound evidence, never combine the levels."""
    categories = {key: {'amount': None, 'count': 0} for key in _PAYMENT_PURPOSES}
    entries, amounts, origins = [], {key: [] for key in _PAYMENT_PURPOSES}, set()
    incomplete = state in {'unavailable', 'incomplete'}
    for payment in rows:
        evidence = dict(payment.get('purpose_evidence') or _purpose_evidence(None, None))
        category = evidence.get('category')
        category = category if category in categories else 'unclassified'
        origin = _cash_origin(payment)
        if origin in conflicts:
            category = 'unclassified'
            evidence['reason'] = 'У одной строки платежа противоречат пометки назначения для этого договора.'
        # Native L/M supplies one observation per cash cell. Repeated origin
        # evidence is not a second payment or a certified partition.
        if origin is not None and origin in origins:
            incomplete = True
        if origin is not None:
            origins.add(origin)
        amount = payment.get('amount')
        if type(amount) not in {int, float} or not math.isfinite(amount) or payment.get('date') is None:
            incomplete = True
        else:
            amounts[category].append(amount)
        categories[category]['count'] += 1
        if len(entries) < _PAYMENT_PURPOSE_ENTRY_LIMIT:
            source = payment.get('source') or {}
            source_row = source.get('row')
            cells = ({key: str(value)[:16] for key, value in (source.get('cells') or {}).items()
                      if key in {'contractor', 'contract', 'purpose', 'amount'}}
                     if source.get('kind') == 'contract_allocation' else
                     {'purpose': f'F{source_row}', 'amount': f'J{source_row}'} if type(source_row) is int else {})
            entries.append({'category': category, 'reason': evidence.get('reason') or '',
                'purpose': evidence.get('text') or '', 'purpose_truncated': evidence.get('text_truncated') is True,
                'amount': amount, 'date': (_day(payment.get('date')) or '').isoformat()
                    if _day(payment.get('date')) else None,
                'level': evidence.get('level'),
                'identity': {'contractor': str(payment.get('contractor') or '')[:512],
                    'contract': str(payment.get('contract') or '')[:256],
                    'contract_date': _day(payment.get('contract_date')).isoformat()
                        if _day(payment.get('contract_date')) else None},
                'source': {'filename': str(source.get('filename') or '')[:256],
                    'sheet': str(source.get('sheet') or '')[:256], 'row': source_row,
                    'payment_source_key': origin[0] if origin else None, 'cells': cells,
                    'header_roles': {key: value for key, value in (source.get('header_roles') or {}).items()
                        if key in {'contractor', 'contract', 'purpose'} and value in {'observed', 'unknown'}}}})
    if not incomplete:
        for key in categories:
            categories[key]['amount'] = math.fsum(amounts[key])
    elif state not in {'unavailable', 'absent'}:
        state = 'unavailable' if state in {'complete', 'known_subset'} else 'incomplete'
    return {'state': state, 'total': total, 'categories': categories, 'entries': entries,
            'omitted_entries': max(0, sum(x['count'] for x in categories.values()) - len(entries)), 'detail': detail}


def _payment_breakdown(exact: list[dict] | None = None, allocations: list[dict] | None = None,
                       *, total: float | None = None, complete: bool = False,
                       allocation_total: float | None = None, conflicts: set | None = None) -> dict:
    conflicts = conflicts or set()
    return {'schema': 'rss-purpose-observations-v1',
        'confirmed': _purpose_scope(exact or [], state=('complete' if complete else 'known_subset')
            if exact is not None else 'unavailable', total=total, conflicts=conflicts,
            detail='Назначение указано в реестре платежей; оно не подтверждает выполнение работ.'),
        'allocation_recorded': _purpose_scope(allocations or [],
            state=('recorded_without_contract_date' if allocation_total is not None else 'incomplete')
                if allocations else 'absent', total=allocation_total, conflicts=conflicts,
            detail='Дата договора в распределении РСС не указана. Это отдельный уровень той же строки платежа; '
                   'с подтверждённой оплатой не складывается.')}


def payments(path: Any, cut: dt.date) -> tuple[list[dict] | None, list[str]]:
    """Retain unresolved source rows instead of turning their absence into zero."""
    import developaid_actuals as actuals
    from pathlib import Path
    if path is None:
        return None, ["Реестр платежей РСС не загружен; оплаты по договорам не показаны."]
    try:
        rows = actuals.read_payments(path, include_incomplete=True,
                                    include_contract_allocation=True).get("rows") or []
    except (KeyError, ValueError, OSError):
        return None, ["Реестр платежей в выбранном снимке РСС не прочитан; оплаты по договорам не показаны."]
    out, undated = [], 0
    source_key = hashlib.sha256(str(Path(path).resolve()).encode()).hexdigest()
    for row in rows:
        if actuals.payment_is_zero(row):
            continue
        day = _day(row.get("date"))
        if day is not None and day > cut:
            continue
        if day is None:
            undated += 1
        amount = row.get("amount")
        try:
            amount = None if amount is None or isinstance(amount, bool) else float(amount)
        except (TypeError, ValueError):
            amount = None
        if amount is not None and not math.isfinite(amount):
            amount = None
        out.append({"contractor": row.get("contractor") or "",
                    "contract": row.get("contract") or "",
                    "contract_date": _day(row.get("contract_date")),
                    "amount": amount, "date": day,
                    "advance_label": "аванс" in _norm(row.get("purpose")),
                    "purpose_evidence": _purpose_evidence(row.get('purpose'), f"F{row.get('source_row')}"),
                    "source": {"label": "Реестр платежей РСС", "filename": Path(path).name,
                               "payment_source_key": source_key,
                               "sheet": actuals._PAYMENTS_SHEET, "row": row.get("source_row")}})
        allocation = row.get('contract_allocation')
        if allocation is not None:
            purpose = _norm(allocation.get('purpose'))
            out.append({'contractor': allocation.get('contractor') or '',
                        'contract': allocation.get('contract') or '',
                        'contract_date': None, 'date': day, 'amount': amount,
                        'advance_label': True if purpose == 'аванс' else
                            False if purpose in {'выполнение', 'гу'} else None,
                        'purpose_evidence': _purpose_evidence(allocation.get('purpose'),
                            allocation['source_cells'].get('purpose'), allocation=True,
                            observed=allocation['header_roles'].get('purpose') == 'observed'),
                        'source': {'label': 'Распределение платежа по договору в РСС',
                                   'kind': 'contract_allocation', 'filename': Path(path).name,
                                   'payment_source_key': source_key,
                                   'sheet': actuals._PAYMENTS_SHEET, 'row': row.get('source_row'),
                                   'cells': allocation['source_cells'],
                                   'header_roles': allocation['header_roles']}})
    warnings = ([f"В реестре платежей {undated} строк без даты платежа; итог оплаты по подходящим договорам неизвестен."]
                if undated else [])
    return out, warnings


def _generic_payment_number(number):
    return (not number or number in {'б/н', 'бн', 'безномера', '—', '-', 'н/д', 'н/н'}
            or not re.search('[0-9a-zа-я]', number))


def _payment_reference_candidates(owners, candidates, party, date):
    possible, excluded, checks = [], [], []
    for identifier in candidates:
        target_party, _, target_date = owners[identifier]['identity']
        party_state = 'not_provided' if not party else 'target_unknown' if not target_party else 'agree' if party == target_party else 'conflict'
        date_state = 'not_provided' if not date else 'target_unknown' if not target_date else 'agree' if date == target_date else 'conflict'
        checks.append({'owner_raw_id': identifier, 'party_check': party_state, 'date_check': date_state})
        if 'conflict' in {party_state, date_state}:
            excluded.append(identifier)
        else:
            possible.append((identifier, party_state, date_state))
    return possible, excluded, checks


def payment_attributions(rows: list[dict], paid_rows: list[dict] | None, *,
                         project: str, namespace: str, cut: str, reference_key) -> dict:
    """One fresh full-roster resolution; no source identity/date is rewritten."""
    if not project or not namespace or _day(cut) is None:
        raise ValueError('Для привязки платежей нужен проект, пространство источников и срез.')
    owners, numbers = {}, {}
    for row in rows:
        identifier = row.get('id')
        if not isinstance(identifier, str) or not identifier:
            raise ValueError('В полном реестре нет идентификатора исходной карточки.')
        party, number, day = payment_identity(row, reference_key=reference_key)
        identity = (party, number, day.isoformat() if day else None)
        owner = owners.setdefault(identifier, {'identity': identity, 'conflict': False})
        owner['conflict'] |= owner['identity'] != identity
        if number:
            numbers.setdefault(number, set()).add(identifier)
    context = {'project': project, 'namespace': namespace, 'cut': cut, 'raw_owner_count': len(owners)}
    context['roster_sha256'] = hashlib.sha256(json.dumps([context, owners], sort_keys=True,
        ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    by_owner = {identifier: [] for identifier in owners}
    observations = []
    for original in paid_rows or []:
        if _day(original.get('date')) is not None and _day(original.get('date')) > _day(cut):
            continue
        payment = dict(original)
        party, number, day = payment_identity(payment, reference_key=reference_key)
        date = day.isoformat() if day else None
        allocation = (payment.get('source') or {}).get('kind') == 'contract_allocation'
        candidates = sorted(numbers.get(number, ()))
        placeholder = _generic_payment_number(number)
        possible, excluded, checks = _payment_reference_candidates(owners, candidates, party, date)
        state, basis, owner_id, reason = 'unresolved', None, None, 'Номер договора в источнике не указан или отсутствует в реестре проекта.'
        if len(possible) > 1:
            state, reason = 'ambiguous', 'Реквизитам платежа соответствуют несколько исходных карточек договора.'
        elif len(possible) == 1:
            identifier, party_state, date_state = possible[0]
            strict = bool(party and date and party_state == date_state == 'agree')
            if owners[identifier]['conflict']:
                state, reason = 'conflict', 'Исходная карточка имеет противоречивые реквизиты в реестре.'
            elif party and party_state != 'agree':
                state, reason = 'incomplete', 'Контрагент указан в платеже, но в карточке его нельзя проверить.'
            elif placeholder and not strict:
                state, reason = 'incomplete', 'Пометка «без номера» не доказывает однозначный номер договора.'
            else:
                state, owner_id, reason = 'assigned', identifier, ''
                basis = 'strict_full_identity' if strict else 'unique_number_provided_constraints'
        elif candidates:
            state, reason = 'conflict', 'Указанные контрагент или дата противоречат договору с этим номером.'
        # A missing number may explain an incomplete known-party payment, but
        # never permits a party-only assignment. Empty template rows were
        # already removed by the native reader, not by a global roster gate.
        diagnostic_ids = [p[0] for p in possible] or candidates
        if not number:
            diagnostic_ids = [identifier for identifier, owner in owners.items()
                if (not party or not owner['identity'][0] or owner['identity'][0] == party)
                and (not date or not owner['identity'][2] or owner['identity'][2] == date)]
        match = {'state': state, 'basis': basis, 'owner_raw_id': owner_id,
            'candidate_ids': [p[0] for p in possible], 'excluded_ids': excluded,
            'candidate_checks': checks,
            'relevance_ids': diagnostic_ids if state != 'assigned' else [],
            'number_key': number, 'source_contract_date': date,
            'source_party': str(payment.get('contractor') or '')[:512],
            'source_contract': str(payment.get('contract') or '')[:256],
            'party_check': possible[0][1] if len(possible) == 1 else None,
            'date_check': possible[0][2] if len(possible) == 1 else None,
            'source_level': 'contract_allocation' if allocation else 'primary_cash', 'reason': reason}
        payment['payment_match'] = match
        observations.append(payment)
        for identifier in ([owner_id] if owner_id else diagnostic_ids):
            by_owner[identifier].append(payment)
    # Same source J is one cash observation even across different owners.
    # Contradictions in physical cash are retained, never picked by level.
    cash = {}
    for index, payment in enumerate(observations):
        cash.setdefault(_cash_origin(payment) or ('unproven', index), []).append(payment)
    for group in cash.values():
        values = {(p.get('amount'), p.get('date')) for p in group}
        primary_owners = {p['payment_match']['owner_raw_id'] for p in group
                          if p['payment_match']['source_level'] == 'primary_cash'
                          and p['payment_match']['state'] == 'assigned'}
        if len(values) > 1 or len(primary_owners) > 1:
            for payment in group:
                payment['payment_cash_conflict'] = True
    return {'schema': 'rss-project-payment-attributions-v1', 'context': context,
            'owners': owners, 'number_owners': numbers, 'by_owner': by_owner, 'observations': observations,
            'source_available': paid_rows is not None}


def _payment_match_evidence(match):
    result = dict(match)
    for key in ('candidate_ids', 'excluded_ids', 'candidate_checks', 'relevance_ids'):
        values = result[key]
        result[key + '_count'] = len(values)
        result[key] = values[:_PAYMENT_PURPOSE_ENTRY_LIMIT]
    return result


def _attributed_cash_amount(payment):
    amount = payment.get('amount')
    return amount if type(amount) in {int, float} and math.isfinite(amount) else None


def _attributed_advance(row, attributions, *, reference_key, completed_basis, payment_context):
    context = attributions.get('context') or {}
    if (attributions.get('schema') != 'rss-project-payment-attributions-v1'
            or payment_context != (context.get('project'), context.get('namespace'), context.get('cut'))):
        raise ValueError('Реестр привязки платежей относится к другому проекту или срезу.')
    identifier = row.get('id')
    party, number, day = payment_identity(row, reference_key=reference_key)
    identity = (party, number, day.isoformat() if day else None)
    if (attributions.get('owners', {}).get(identifier) or {}).get('identity') != identity:
        raise ValueError('Реквизиты карточки изменились после построения реестра платежей.')
    result = advance(row, None, reference_key=reference_key, completed_basis=completed_basis)
    result['payment_match_context'] = dict(context)
    if not attributions['source_available']:
        return result
    related = attributions['by_owner'][identifier]
    result['sources'] = [p['source'] for p in related if p.get('source')]
    grouped = {}
    for index, payment in enumerate(related):
        grouped.setdefault(_cash_origin(payment) or ('unproven', index), []).append(payment)
    exact, unresolved, allocations, allocation_unresolved, conflicts = [], [], [], [], set()
    for origin, group in grouped.items():
        categories = {p.get('purpose_evidence', {}).get('category') for p in group
                      if p['payment_match']['state'] == 'assigned'} - {None, 'unclassified'}
        if len(categories) > 1:
            conflicts.add(origin)
        for level, good, bad in [('primary_cash', exact, unresolved),
                                 ('contract_allocation', allocations, allocation_unresolved)]:
            observed = [p for p in group if p['payment_match']['source_level'] == level]
            if not observed:
                continue
            payment = observed[0]  # One physical origin, never one sum per level occurrence.
            qualified = (all(p['payment_match']['state'] == 'assigned' for p in observed)
                and not any(p.get('payment_cash_conflict') for p in group)
                and _cash_origin(payment) is not None and _day(payment.get('date')) is not None
                and _attributed_cash_amount(payment) is not None)
            (good if qualified else bad).append(payment)
    confirmed = math.fsum(p['amount'] for p in exact)
    confirmed_advance = math.fsum(p['amount'] for p in exact if p['advance_label'])
    result.update(confirmed_paid=confirmed, confirmed_paid_advance_labelled=confirmed_advance,
        payments_count=len(exact), unmatched_candidates=len(unresolved),
        unmatched_amount=(math.fsum(p['amount'] for p in unresolved)
            if unresolved and all(_attributed_cash_amount(p) is not None and not p.get('payment_cash_conflict')
                                  for p in unresolved) else None), reason='')
    allocation_total = math.fsum(p['amount'] for p in allocations) if allocations else None
    unknown_primary = not exact and bool(unresolved or allocations or allocation_unresolved)
    if unknown_primary:
        result.update(confirmed_paid=None, confirmed_paid_advance_labelled=None)
    if allocations or allocation_unresolved:
        result.update(allocation_recorded_total=allocation_total, allocation_recorded_count=len(allocations),
            allocation_unmatched_count=len(allocation_unresolved), allocation_linked=bool(allocations),
            allocation_total_complete=not allocation_unresolved)
    result['payment_breakdown'] = _payment_breakdown(None if unknown_primary else exact, allocations,
        total=None if unknown_primary else confirmed,
        complete=not unresolved, allocation_total=allocation_total, conflicts=conflicts)
    allocated_scope = result['payment_breakdown']['allocation_recorded']
    if allocations:
        allocated_scope.update(state='known_subset' if allocation_unresolved else 'linked',
            detail='Договор определён по номеру и имеющимся реквизитам. Распределение РСС — отдельный уровень '
                   'той же строки платежа; с банковской оплатой не складывается.')
    if allocation_unresolved and not allocations:
        allocated_scope.update(state='incomplete', detail='Принадлежность или сумма распределения требует уточнения; исходные строки сохранены.')
    for scope, payments_in_scope in [(result['payment_breakdown']['confirmed'], exact), (allocated_scope, allocations)]:
        for entry, payment in zip(scope['entries'], payments_in_scope):
            entry['match'] = _payment_match_evidence(payment['payment_match'])
    pending = [p for p in related if p.get('payment_cash_conflict') or p in unresolved or p in allocation_unresolved]
    result['payment_candidates'] = [{'amount': _attributed_cash_amount(p), 'match': _payment_match_evidence(p['payment_match']),
        'purpose': (p.get('purpose_evidence') or {}).get('text') or '',
        'date': _day(p.get('date')).isoformat() if _day(p.get('date')) else None,
        'source': dict(p.get('source') or {}), 'cash_conflict': p.get('payment_cash_conflict') is True}
        for p in pending[:_PAYMENT_PURPOSE_ENTRY_LIMIT]]
    result['omitted_payment_candidates'] = max(0, len(pending) - _PAYMENT_PURPOSE_ENTRY_LIMIT)
    if unresolved:
        reasons = list(dict.fromkeys(p['payment_match']['reason'] or
            'Сумма, дата платежа или согласованность исходной строки не подтверждены.' for p in unresolved))
        return dict(result, reason=' '.join(reasons) + ' Итог банковской оплаты и оплата сверх выполнения неизвестны.')
    if not exact and (allocations or allocation_unresolved):
        return dict(result, allocation_only=bool(allocations), reason=
            'По распределению РСС сумма известна. Отдельная банковская оплата по основному уровню этого договора не установлена.'
            if allocations else 'Распределение РСС требует уточнения принадлежности или суммы. Исходные строки показаны отдельно.')
    if not exact:
        possible, _, _ = _payment_reference_candidates(attributions['owners'],
            sorted(attributions['number_owners'].get(number, ())), party, identity[2])
        qualified = (bool(number) and len(possible) == 1 and possible[0][0] == identifier
            and not attributions['owners'][identifier]['conflict']
            and (not _generic_payment_number(number) or all(identity)))
        if not qualified:
            result.update(confirmed_paid=None, confirmed_paid_advance_labelled=None)
            result['payment_breakdown']['confirmed'] = _payment_breakdown()['confirmed']
            return dict(result, reason='Номер и имеющиеся реквизиты исходной карточки не определяют '
                'однозначный договор в полном реестре; отсутствие платежей не принято за нулевую оплату.')
    return _finish_advance(row, result, confirmed, confirmed_advance, completed_basis)


def advance(row: dict, paid_rows: list[dict] | None, *, reference_key,
            completed_basis: str, identity_counts: dict | None = None,
            attributions: dict | None = None, payment_context: tuple | None = None) -> dict:
    """Legacy strict identity, or the complete project's explicit attribution.

    A known subset is separate from the authoritative total. An unresolved row
    could add a payment, so neither total paid nor unworked advance becomes zero.
    """
    if attributions is not None:
        return _attributed_advance(row, attributions, reference_key=reference_key,
            completed_basis=completed_basis, payment_context=payment_context)
    result = {"paid": None, "paid_advance_labelled": None, "unworked": None, "payments_count": 0,
              "unworked_with_materials": None, "basis": "total",
              "confirmed_paid": None, "confirmed_paid_advance_labelled": None,
              "unmatched_candidates": 0, "unmatched_amount": None, "reason": "", "sources": [],
              "payment_breakdown": _payment_breakdown()}
    if paid_rows is None:
        return dict(result, reason="Реестр платежей не прочитан.")
    identity = payment_identity(row, reference_key=reference_key)
    if not all(identity):
        return dict(result, reason="Подрядчик, номер или дата договора не подтверждены; оплаты не сопоставлены.")

    def compatible(key):
        return all(not part or part == expected for part, expected in zip(key, identity))

    related = [(payment, payment_identity(payment, reference_key=reference_key))
               for payment in paid_rows]
    related = [(payment, key) for payment, key in related if compatible(key)]
    source_observations = [payment['source'] for payment, _ in related if payment.get('source')]
    # L/M observations are a second attribution level of the same cash row.
    # They never enter a confirmed paid amount without the legal date.
    allocations = [p for p, key in related if (p.get('source') or {}).get('kind') == 'contract_allocation'
                   and all(key[:2]) and key[:2] == identity[:2]]
    if allocations:
        result.update(allocation_recorded_total=None, allocation_recorded_count=0)
    if allocations and all(p.get('amount') is not None and p.get('date') is not None for p in allocations):
        result.update(allocation_recorded_total=math.fsum(p['amount'] for p in allocations),
                      allocation_recorded_count=len(allocations))
    # Both levels can identify the same contract. They describe one source
    # cash cell, including when its legal identity is incomplete. Correlate
    # only the reader's explicit source key and coordinates, never amounts or
    # matching names alone. Keep each observed identity intact.
    grouped = {}
    for index, (payment, key) in enumerate(related):
        origin = _cash_origin(payment) or ('unproven', index)
        grouped.setdefault(origin, []).append((payment, key))
    correlated, conflicting_cash = [], False
    for group in grouped.values():
        levels = {(p.get('source') or {}).get('kind') == 'contract_allocation' for p, _ in group}
        if levels != {False, True}:
            correlated.extend(group)
            continue
        chosen = max(group, key=lambda pair: (all(pair[1]), all(pair[1][:2]),
                     sum(bool(part) for part in pair[1]),
                     (pair[0].get('source') or {}).get('kind') != 'contract_allocation'))
        if any((p.get('amount'), p.get('date')) != (chosen[0].get('amount'), chosen[0].get('date')) for p, _ in group):
            conflicting_cash = True
            chosen = (dict(chosen[0], amount=None, date=None), chosen[1])
        correlated.append(chosen)
    related = correlated
    purpose_conflicts = set()
    for origin, group in grouped.items():
        categories = {(p.get('purpose_evidence') or {}).get('category') for p, key in group
                      if all(key[:2]) and key[:2] == identity[:2]}
        categories.discard(None)
        categories.discard('unclassified')
        if len(categories) > 1:
            purpose_conflicts.add(origin)
    if conflicting_cash:
        result['allocation_recorded_total'] = None
    result["sources"] = source_observations
    if identity_counts is not None and identity_counts.get(identity, 0) != 1:
        return dict(result, unmatched_candidates=len(related),
                    unmatched_amount=(math.fsum(p["amount"] for p, _ in related)
                                      if related and all(p.get("amount") is not None for p, _ in related) else None),
                    reason="Подрядчик, номер и дата подходят нескольким договорам из накопительных; "
                           "платежи не распределены между разными карточками.")
    exact = [payment for payment, key in related if all(key) and key == identity
             and payment.get("date") is not None and payment.get("amount") is not None]
    unresolved = [payment for payment, _ in related if payment not in exact]
    confirmed = math.fsum(p["amount"] for p in exact)
    confirmed_advance = math.fsum(p["amount"] for p in exact if p["advance_label"])
    result.update(confirmed_paid=confirmed, confirmed_paid_advance_labelled=confirmed_advance,
                  payments_count=len(exact), unmatched_candidates=len(unresolved),
                  unmatched_amount=(math.fsum(p["amount"] for p in unresolved)
                                    if unresolved and all(p.get("amount") is not None for p in unresolved) else None))
    result['payment_breakdown'] = _payment_breakdown(exact, allocations, total=confirmed,
        complete=not unresolved, allocation_total=result.get('allocation_recorded_total'), conflicts=purpose_conflicts)
    if unresolved:
        missing_date = any(not p.get("contract_date") for p in unresolved)
        return dict(result, reason=("Наблюдения одной строки платежа противоречат друг другу. " if conflicting_cash else "")
                    + f"Ещё {len(unresolved)} подходящих строк реестра платежей "
                    + ("без даты договора" if missing_date else "с неполными реквизитами, датой платежа или суммой")
                    + "; итог оплаты и неотработанный аванс неизвестны. Проверьте исходные строки.")
    return _finish_advance(row, result, confirmed, confirmed_advance, completed_basis)


def _finish_advance(row, result, confirmed, confirmed_advance, completed_basis):
    """The unchanged bank-cash/accepted-execution arithmetic for both match bases."""
    paid = confirmed
    result.update(paid=paid, paid_advance_labelled=confirmed_advance)
    notes = []
    completed = row.get("completed")
    if completed is None:
        notes.append("Выполнение по накопительным не подтверждено; переплата сверх выполнения не считается.")
    elif completed_basis in {"without_vat", "conflicting"}:
        notes.append("Выполнение указано без НДС или с разными базами НДС, а оплаты — фактические платежи; "
                     "переплата не считается без сверки.")
    else:
        works, materials = row.get("completed_works"), row.get("completed_materials")
        if row.get("works_materials_split") and works is not None and materials is not None:
            result.update(unworked=max(0.0, paid - works), basis="works",
                          unworked_with_materials=max(0.0, paid - works - materials))
        else:
            result["unworked"] = max(0.0, paid - completed)
            notes.append("Работы и материалы в накопительных не разделены; сравнение с общим выполнением.")
        if completed_basis == "unspecified":
            notes.append("База НДС выполнения не указана; сравнение с оплатами — оценка.")
    return dict(result, reason=" ".join(notes))


def summary(rows: list[dict]) -> dict:
    """Unknown or partial payment coverage never becomes a zero total."""
    risk = [r.get("risk") or {} for r in rows]
    unworked = [r.get("advance") or {} for r in rows]
    at_risk = [r for r in rows if (r.get("risk") or {}).get("status") in WARNING_STATUSES]
    exposed = [r for r in at_risk if ((r.get("advance") or {}).get("unworked") or 0) > 0]
    unknown = sum(x.get("unworked") is None for x in unworked)
    risk_unknown = sum((r.get("advance") or {}).get("unworked") is None for r in at_risk)
    confirmed = math.fsum(x["unworked"] for x in unworked if x.get("unworked") is not None)
    risk_confirmed = math.fsum(r["advance"]["unworked"] for r in exposed)
    return {
        "counts": {status: sum(1 for x in risk if x.get("status") == status) for status in STATUSES},
        "warning_count": len(at_risk),
        "unworked_total": None if unknown else confirmed,
        "unworked_confirmed_total": confirmed,
        "unworked_unknown_count": unknown,
        "unworked_at_risk_total": None if risk_unknown else risk_confirmed,
        "unworked_at_risk_confirmed_total": risk_confirmed,
        "unworked_at_risk_unknown_count": risk_unknown,
        "unworked_at_risk_count": len(exposed),
    }


def severity(row: dict) -> tuple:
    status = (row.get("risk") or {}).get("status") or "unknown"
    order = list(STATUSES).index(status) if status in STATUSES else len(STATUSES)
    return (order, -((row.get("advance") or {}).get("unworked") or 0), -((row.get("risk") or {}).get("delay_days") or 0))
