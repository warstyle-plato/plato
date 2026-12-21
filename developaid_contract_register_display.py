"""Source-qualified display of completion and finish in the contract register.

This projection adds no accepted financial evidence and changes no legal date.
Provisional ratios are presentation-only and never feed readiness or cashflows.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
import re

SCHEMA = 'contract-register-display-v3'
_BASES = {'with_vat', 'without_vat', 'unspecified'}
_UNSAFE = {'annual_evidence_conflict', 'source_qualification_conflict',
           'position_source_unverified', 'source_positions_missing',
           'source_identity_unknown', 'future_or_unverified_periods',
           'partial_source', 'tax_basis_mismatch', 'tax_basis_changed'}


def _number(value):
    try:
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None
    except OverflowError:
        return None


def _compatible(first, second):
    return isinstance(first, str) and isinstance(second, str) and first in _BASES and second in _BASES and (first == second or 'unspecified' in (first, second))


def _basis(value):
    if value is None or value == '':
        return 'unspecified'
    return value if isinstance(value, str) and value in _BASES else 'conflicting'


def _prior_choice_proven(row):
    choice = row.get('source_correction') or {}
    execution = (choice.get('provenance') or {}).get('execution') or {}
    return all(isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value)
               for value in (choice.get('decision_id'), execution.get('raw_id'), execution.get('token')))


def _day(value):
    try:
        return dt.date.fromisoformat(value).isoformat() if isinstance(value, str) else None
    except ValueError:
        return None


def _ratio(value, completed, planned, *, nonnegative=True):
    return (_number(value) is not None and _number(completed) is not None
            and _number(planned) is not None and planned > 0 and (not nonnegative or completed >= 0)
            and math.isclose(value, completed/planned, rel_tol=1e-9, abs_tol=1e-9))


def qualified_statements(row, cut):
    """Preserve separate qualified file/sheet/year observations, never sum them."""
    if (row.get('logical_ownership') and not row.get('source_correction')
            or (row.get('source_correction') or {}).get('warning') and not _prior_choice_proven(row)):
        return []
    groups = {}
    for value in row.get('reported_performance_sources') or []:
        source = value.get('source') or {}
        sha, sheet, year = source.get('file_sha256') or source.get('sha256'), source.get('sheet'), value.get('period_year')
        if (value.get('amount_scope') != 'statement' or value.get('future_periods_excluded') is not False
                or value.get('monetary_comparable') is not True
                or not _compatible(_basis(value.get('planned_amount_basis')),
                                   _basis(value.get('completed_amount_basis')))
                or not (value.get('financial_complete') is True
                        or value.get('financial_complete') is None and value.get('source_complete') is True)
                or not _ratio(value.get('completion_ratio'), value.get('completed'), value.get('planned'))
                or not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha)
                or not isinstance(sheet, str) or not sheet or type(year) is not int or not 2000 <= year <= 2099):
            continue
        observed = _day(value.get('source_date')) or _day(source.get('source_date'))
        if cut and ((observed and observed > cut) or year > int(cut[:4])):
            continue
        key = (sha, sheet, year)
        fingerprint = (value['planned'], value['completed'], value['completion_ratio'],
                       value.get('planned_amount_basis'), value.get('completed_amount_basis'))
        found = groups.setdefault(key, {'value': value, 'dates': [], 'fingerprint': fingerprint, 'conflict': False})
        found['conflict'] |= found['fingerprint'] != fingerprint
        if observed and observed not in found['dates']:
            found['dates'].append(observed)
    return [{'key': json.dumps(key, separators=(',', ':')), 'value': g['value'],
             'dates': sorted(g['dates']), 'conflict': g['conflict']}
            for key, g in groups.items()]


def qualified_lifetime_statements(row, cut):
    """One qualified dated lifetime source; never add it to annual observations."""
    if (row.get('logical_ownership') and not row.get('source_correction')
            or (row.get('source_correction') or {}).get('warning') and not _prior_choice_proven(row)):
        return []
    found = {}
    for value in row.get('reported_performance_sources') or []:
        source = value.get('source') or {}
        sha, sheet = source.get('file_sha256'), source.get('sheet')
        if (value.get('period_scope') != 'construction_lifetime' or value.get('period_year') is not None
                or value.get('native_lifetime_scope') is not True or value.get('monetary_cut_proven') is not True
                or value.get('quantity_cut') != cut or value.get('financial_complete') is not True
                or value.get('monetary_comparable') is not True or value.get('amount_scope') != 'statement'
                or not _compatible(_basis(value.get('planned_amount_basis')), _basis(value.get('completed_amount_basis')))
                or not _ratio(value.get('completion_ratio'),value.get('completed'),value.get('planned'))
                or not isinstance(sha,str) or not re.fullmatch('[a-f0-9]{64}',sha)
                or not isinstance(sheet,str) or not sheet or not _day(value.get('source_date'))
                or value['source_date'] > cut or source.get('source_date') != value.get('source_date') or not source.get('snapshot_id')):
            continue
        key=(sha,sheet)
        fingerprint=(value['planned'],value['completed'],value['completion_ratio'])
        record=found.setdefault(key,{'value':value,'fingerprint':fingerprint,'conflict':False})
        record['conflict'] |= record['fingerprint'] != fingerprint
    return [entry['value'] for entry in found.values() if not entry['conflict']]


def _reported_summary_reference(row, cut):
    """Retain the source's qualified printed ratio without rebinding its price."""
    summary = row.get('summary_progress') or {}
    value = summary.get('reported_observation') or {}
    progress = row.get('progress') or {}
    source = value.get('source') or {}
    choice = row.get('source_correction') or {}
    stale = bool(choice.get('warning'))
    execution = (choice.get('provenance') or {}).get('execution') or {}
    roles, freshness = choice.get('roles') or {}, choice.get('role_freshness') or {}
    execution_current = (stale and _prior_choice_proven(row)
        and freshness.get('execution') is True and freshness.get('price') is False
        and choice.get('source_policy') == 'follow_selected_native_v1'
        and execution.get('raw_id') == roles.get('execution_raw_id')
        and execution.get('token') == roles.get('execution_token')
        and execution.get('source_snapshot_id') == progress.get('snapshot_id'))
    ownership = row.get('logical_ownership') or {}
    owned_choice = (isinstance(ownership, dict) and execution_current
        and ownership.get('resolution_kind') == 'source_correction'
        and ownership.get('decision_id') == choice.get('decision_id')
        and ownership.get('financial_acceptance_required') is False)
    first, second = _basis(value.get('planned_amount_basis')), _basis(value.get('completed_amount_basis'))
    if (row.get('logical_ownership') and not owned_choice or stale and not execution_current
            or value.get('state') != 'known' or value.get('requires_reconciliation') is not False
            or value.get('basis') != 'closing_summary_contract'
            or value.get('origin') != 'closing_summary_statement'
            or not _compatible(first, second)
            or not _ratio(value.get('ratio'), value.get('completed'), value.get('planned'))):
        return None
    scope = value.get('scope_fingerprint')
    signature = value.get('basis_signature')
    if (not isinstance(scope, str) or not re.fullmatch(r'[a-f0-9]{64}', scope)
            or scope != summary.get('scope_fingerprint') or scope != progress.get('scope_fingerprint')
            or not isinstance(signature, str) or not re.fullmatch(r'[a-f0-9]{64}', signature)):
        return None
    expected = hashlib.sha256(json.dumps(['closing_summary_contract', value['planned'], first, second],
        ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if signature != expected:
        return None
    fields = ('filename', 'sheet', 'row', 'planned_amount_cell', 'completed_amount_cell')
    if (not all(source.get(key) == (summary.get('source') or {}).get(key)
                == (progress.get('source') or {}).get(key) for key in fields)
            or not all(isinstance(source.get(key), str) and source[key] for key in ('filename', 'sheet'))
            or type(source.get('row')) is not int or source['row'] <= 0
            or not all(isinstance(source.get(key), str) and re.fullmatch(r'[A-Z]{1,3}'+str(source['row']), source[key])
                       for key in ('planned_amount_cell', 'completed_amount_cell'))):
        return None
    observed = _day(progress.get('observation_date'))
    snapshot = progress.get('snapshot_id')
    if (not observed or not cut or observed > cut or progress.get('date_basis') != 'snapshot'
            or not isinstance(snapshot, str) or not re.fullmatch(observed+r'-[a-f0-9]{64}', snapshot)
            or snapshot != row.get('summary_source_snapshot_id')
            or observed != row.get('summary_source_date')):
        return None
    witnesses = {item.get('file_sha256') for item in row.get('sources') or []
        if item.get('filename') == source['filename'] and item.get('sheet') == source['sheet']
        and item.get('snapshot_id') == snapshot and item.get('source_date') == observed
        and isinstance(item.get('file_sha256'), str) and re.fullmatch(r'[a-f0-9]{64}', item['file_sha256'])}
    if len(witnesses) != 1:
        return None
    tax = ' НДС не сверён.' if 'unspecified' in (first, second) else ''
    choice_note = ' Подтверждение текущей цены устарело; показана прежняя база сводной.' if stale else ''
    return {'state': 'reference', 'ratio': value['ratio'], 'scope': 'source',
            'planned': value['planned'], 'completed': value['completed'],
            'basis_label': 'денежное закрытие по исходной сводной КС-2',
            'reference_label': 'Справочно по сводной на '+observed+'.'+tax+choice_note+' Доля полной цены договора не подтверждена.',
            'caveat': 'Сохранён процент исходной сводной; её база не заменена ценой действующего договора. '
                      'Дата сводной не является датой выполнения.',
            'why': 'Источник: '+source['filename']+' · '+source['sheet']+' · '
                   +source['planned_amount_cell']+'/'+source['completed_amount_cell'],
            'source': dict(source), 'snapshot_id': snapshot, 'source_file_sha256': next(iter(witnesses)),
            'scope_fingerprint': scope, 'basis_signature': signature}


def completion(row, cut):
    """Use accepted ratios first; label an unspecified-tax quotient explicitly."""
    empty = {'state': 'unknown', 'ratio': None, 'scope': None,
             'why': 'Нет сопоставимых суммы выполнения и базы процента.', 'caveat': ''}
    if (row.get('execution_book_choice') or {}).get('state') == 'stale':
        return {**empty, 'why': row['execution_book_choice']['reason']}
    if row.get('logical_ownership') and not row.get('source_correction'):
        return {**empty, 'why': 'Принадлежность источников договору требует уточнения.'}
    stale = bool((row.get('source_correction') or {}).get('warning'))
    if stale and not _prior_choice_proven(row):
        return {**empty, 'why': 'Выбранные источники изменились. Подтвердите актуальный выбор источников.'}
    references = row.get('reported_performance_sources') or []
    lifetime_present = any(v.get('period_scope') == 'construction_lifetime' and v.get('native_lifetime_scope') is True for v in references)
    if lifetime_present and any(type(v.get('period_year')) is int for v in references):
        return {**empty, 'why': 'Годовые и накопительные источники пересекаются. Общий процент не выбран автоматически; сверьте состав архивов накопительных. Выбор роли выполнения не выбирает отдельную книгу.'}
    if lifetime_present and row.get('lifetime_financial_sources_valid') is False:
        return {**empty, 'why': 'Общий денежный итог накопительной требует сверки. Исходные значения строк сохранены отдельно; общий процент не рассчитан.'}
    if lifetime_present and (row.get('detail_history') or {}).get('state') == 'unknown':
        return {**empty, 'why': 'История накопительных требует сверки. Исходные наблюдения сохранены отдельно.'}
    first, second = _basis(row.get('amount_basis')), _basis(row.get('completed_basis'))
    direct = row.get('completion_ratio')
    if not stale and row.get('monetary_comparable') is True and _compatible(first, second) and _ratio(direct, row.get('completed'), row.get('amount'), nonnegative=False):
        negative = direct < 0
        provisional = not negative and 'unspecified' in (first, second)
        return {'state': 'provisional' if provisional else 'known', 'ratio': direct, 'scope': 'contract',
                'planned': row['amount'], 'completed': row['completed'],
                'basis_label': 'денежное закрытие от полной цены договора',
                'reference_label': ('Корректировка по КС: отрицательное закрытие; требуется сверка.'
                    + (' НДС не сверён.' if 'unspecified' in (first, second) else '')) if negative else '',
                'caveat': 'Отрицательный подтверждённый итог сохранён как корректировка; это не отрицательная физическая готовность.' if negative else
                    'Предварительно: НДС не сверён. Показатель не используется в финансовых расчётах.' if provisional else '', 'why': ''}
    for key, scope, label in (('progress', 'contract', 'по сводной КС-2'),
                              ('summary_progress', 'contract', 'по сводной КС-2'),
                              ('statement_progress', 'statement', 'по сопоставленным ведомостям')):
        value = row.get(key) or {}
        if (not stale and value.get('state') == 'known'
                and _compatible(_basis(value.get('planned_amount_basis')),
                                _basis(value.get('completed_amount_basis')))
                and _ratio(value.get('ratio'), value.get('completed'), value.get('planned'))):
            value_scope = 'statement' if value.get('basis') in {'statement', 'statement_union'} else scope
            if value_scope == 'contract':
                if not _compatible(first, second):
                    continue
                same = all(_number(row.get(field)) is not None and math.isclose(
                    row[field], value[source_field], rel_tol=1e-9, abs_tol=1e-9)
                    for field, source_field in (('amount', 'planned'), ('completed', 'completed')))
                if not same:
                    return {'state': 'reference', 'ratio': value['ratio'], 'scope': 'source',
                            'planned': value['planned'], 'completed': value['completed'],
                            'basis_label': 'денежное закрытие по суммам источника',
                            'reference_label': 'Справочно по источнику; общая база текущего договора не подтверждена.',
                            'caveat': 'Числитель или знаменатель показателя источника отличается от текущих значений карточки.',
                            'why': value.get('basis_label') or label}
                provisional = 'unspecified' in (first, second)
                return {'state': 'provisional' if provisional else 'known', 'ratio': value['ratio'],
                        'scope': 'contract', 'planned': value['planned'], 'completed': value['completed'],
                        'basis_label': 'денежное закрытие от полной цены договора',
                        'caveat': 'Предварительно: НДС не сверён. Показатель не используется в финансовых расчётах.' if provisional else '',
                        'why': ''}
            return {'state': 'known', 'ratio': value['ratio'], 'scope': value_scope,
                    'planned': value['planned'], 'completed': value['completed'],
                    'basis_label': value.get('basis_label') or label,
                    'caveat': 'Доля полной цены договора не подтверждена.' if value_scope == 'statement' else '', 'why': ''}
    amount, actual = _number(row.get('amount')), _number(row.get('completed'))
    problems = {v.get('code') for v in (row.get('statement_progress') or {}).get('problems') or []}
    history = row.get('detail_history') or {}
    price = row.get('amount_documents') or {}
    if (not stale and amount is not None and amount > 0 and actual is not None and actual >= 0
            and _compatible(first, second) and 'unspecified' in (first, second)
            and (not price or price.get('state') == 'known')
            and history.get('state') != 'unknown' and not (problems & _UNSAFE)
            and _number(actual/amount) is not None):
        return {'state': 'provisional', 'ratio': actual/amount, 'scope': 'contract',
                'planned': amount, 'completed': actual,
                'basis_label': 'денежное закрытие от полной цены договора',
                'caveat': 'Предварительно: НДС не сверён. Показатель не используется в финансовых расчётах.',
                'why': 'Числитель — известный итог датированных неповторяющихся периодов КС; знаменатель — известная полная цена. '
                       'У одного из них основание НДС не указано.'}
    if history.get('state') != 'unknown' and not (problems & _UNSAFE):
        reported = _reported_summary_reference(row, cut)
        if reported:
            return reported
    lifetime_values = qualified_lifetime_statements(row, cut)
    if len(lifetime_values) == 1:
        value = lifetime_values[0]
        return {'state': 'reference' if stale else 'known', 'ratio': value['completion_ratio'], 'scope': 'statement',
                'planned': value['planned'], 'completed': value['completed'], 'source_count': 1, 'source_years': [],
                'basis_label': 'денежное закрытие с начала строительства по датированным периодам',
                'reference_label': 'Справочно по выбранному источнику.' if stale else '',
                'caveat': 'База — стоимость позиций этой ведомости. Это не годовой итог и не физическая готовность.', 'why': ''}
    if len(lifetime_values) > 1:
        return {**empty, 'why': 'Несколько накопительных источников не сопоставлены; общий процент не сложен.'}
    groups = qualified_statements(row, cut)
    values = [g['value'] for g in groups if not g['conflict']]
    if values:
        ratios = [v['completion_ratio'] for v in values]
        single = len(values) == 1
        previous = ((row.get('source_correction') or {}).get('role_freshness') or {}).get('execution') is not True
        reference_label = ('Справочно по прежним ведомостям; выбор источников изменился.' if previous else
                           'Справочно по выбранным ведомостям; выбор источников изменился.') if stale else ''
        return {'state': ('reference' if single else 'reference_range') if stale else ('known' if single else 'source_range'),
                'ratio': ratios[0] if single else None,
                'minimum': min(ratios), 'maximum': max(ratios), 'scope': 'statement',
                'planned': values[0]['planned'] if single else None,
                'completed': values[0]['completed'] if single else None,
                'source_count': len(values), 'source_years': sorted({v['period_year'] for v in values}),
                'basis_label': 'денежное закрытие по ведомости' if single else 'диапазон денежного закрытия по ведомостям',
                'reference_label': reference_label,
                'caveat': 'Доля полной цены договора не подтверждена. Проценты разных ведомостей не складываются.'
                          + (' Есть конфликтующие наблюдения источников.' if len(values) != len(groups) else ''), 'why': ''}
    reason = next((str((row.get(k) or {}).get('why') or (row.get(k) or {}).get('reason'))
                   for k in ('progress', 'statement_progress', 'summary_progress')
                   if (row.get(k) or {}).get('why') or (row.get(k) or {}).get('reason')), None)
    return {**empty, 'why': reason or empty['why']}


def schedule_reference(state):
    """Summarize the same active graph or preview already shown by the card."""
    if not isinstance(state, dict):
        return None
    preview = state.get('preview') if not state.get('source') else None
    schedule = (preview or {}).get('schedule') if preview else state.get('schedule')
    if not isinstance(schedule, dict):
        return None
    source = (preview or {}).get('source') if preview else state.get('source')
    dated = [line for line in schedule.get('lines') or [] if _day(line.get('start'))
             and _day(line.get('finish')) and line['start'] <= line['finish']]
    sha = (source or {}).get('sha256')
    provenance = isinstance(sha, str) and re.fullmatch(r'[a-f0-9]{64}', sha) is not None
    from developaid_contract_gpr import calendar_origin
    relative_missing = schedule.get('calendar_basis') == 'relative' and not _day(calendar_origin(schedule))
    result = {'kind': 'preview' if preview else 'gpr', 'source_sha256': sha,
              'pending_count': len(state.get('pending') or []),
              'date': max(line['finish'] for line in dated) if dated and provenance and not relative_missing else None,
              'start': min(line['start'] for line in dated) if dated and provenance and not relative_missing else None,
              'dated': len(dated), 'undated': len(schedule.get('lines') or [])-len(dated),
              'relative': schedule.get('calendar_basis') == 'relative',
              'anchor_missing': relative_missing,
              'conditions': state.get('conditions') or [], 'assumption': schedule.get('assumption') or ''}
    if 'joint_start' in schedule:
        result['joint_start_required'] = True
    return result


def finish(row):
    empty = {'state': 'unknown', 'date': None, 'label': 'Не определён', 'source_label': '',
             'caveat': 'Нет подтверждённой даты или условия завершения.'}
    if row.get('logical_ownership') and not row.get('source_correction'):
        return {**empty, 'caveat': 'Принадлежность источника срока требует уточнения.'}
    if (row.get('source_correction') or {}).get('warning'):
        from developaid_contract_term_admission import admitted_date
        legal = admitted_date(row)
        if legal:
            return {'state': 'known', 'date': legal, 'source_label': 'По договору', 'kind': 'contract',
                    'caveat': 'Срок проверен по выбранным документам. '
                        + ('В условии срока есть оговорки. ' if (row.get('deadline_source') or {}).get('conditional') else '')
                        + 'Подтверждение текущей цены требует обновления.'}
        return {**empty, 'caveat': 'Выбранные источники изменились. Подтвердите актуальный выбор источников.'}
    control = row.get('schedule_control') or {}
    legal = _day(row.get('deadline')) or (_day(control.get('deadline')) if control.get('from_register') is True else None)
    if legal:
        return {'state': 'known', 'date': legal, 'source_label': 'По договору', 'caveat': '', 'kind': 'contract'}
    source = control.get('schedule_source') or {}
    reference = control.get('gpr_reference') or {}
    sha = source.get('sha256') or ((control.get('gpr_binding') or {}).get('source') or {}).get('sha256')
    proven = isinstance(sha, str) and re.fullmatch(r'[a-f0-9]{64}', sha) is not None
    active = (_day(control.get('deadline')) or _day(source.get('finish'))) if proven and not reference.get('anchor_missing') else None
    if active:
        return {'state': 'known', 'date': active, 'source_label': 'По ГПР', 'kind': 'gpr',
                'caveat': 'Дата из графика; юридический срок договора отдельно не подтверждён.'}
    ref_sha = reference.get('source_sha256')
    if (_day(reference.get('date')) and not reference.get('anchor_missing')
            and isinstance(ref_sha, str) and re.fullmatch(r'[a-f0-9]{64}', ref_sha)):
        preview = reference.get('kind') == 'preview'
        return {'state': 'provisional' if preview else 'known', 'date': reference['date'],
                'source_label': 'Предпросмотр ГПР' if preview else 'По ГПР', 'kind': 'preview' if preview else 'gpr',
                'caveat': ('Редакция ГПР не принята для расчёта. ' if preview else '')
                    + ('Показан конец датированных строк; часть строк без дат. ' if reference.get('undated') else '')
                    + 'Это дата графика, не подмена договорного срока.'}
    conditions = reference.get('conditions') or []
    if not conditions:
        history = (row.get('deadline_documents') or {}).get('history') or []
        latest = max((str((h.get('source') or {}).get('edition_date') or '') for h in history), default='')
        conditions = [h.get('source') or {} for h in history
                      if str((h.get('source') or {}).get('edition_date') or '') == latest]
    durations = {(c.get('duration_days'), c.get('days_kind') or 'unspecified') for c in conditions
                 if type(c.get('duration_days')) is int and c['duration_days'] > 0}
    if len(durations) == 1:
        days, kind = next(iter(durations))
        unit = 'рабочих дней' if kind == 'working' else 'календарных дней' if kind == 'calendar' else 'дней'
        return {'state': 'conditional', 'date': None, 'kind': 'condition',
                'label': str(days)+' '+unit+' от начала работ', 'source_label': 'Условие договора',
                'caveat': 'Для календарной даты нужно подтвердить основания начала работ.'}
    if reference.get('anchor_missing') and reference.get('joint_start_required'):
        return {'state': 'conditional', 'date': None, 'kind': 'relative_gpr',
                'label': 'После аванса и передачи площадки', 'source_label': 'Относительный ГПР',
                'caveat': reference.get('assumption')}
    if reference.get('anchor_missing'):
        return {'state': 'conditional', 'date': None, 'kind': 'relative_gpr',
                'label': 'От даты передачи площадки', 'source_label': 'Относительный ГПР',
                'caveat': 'Дата передачи площадки не указана; календарное окончание не рассчитано.'}
    return empty


def gpr_plan_fact(row, cut):
    """Display the canonical cost-weighted work component on its matched scope.

    The separate monetary closure percentage may include materials and another
    denominator. It is never an input to this plan/fact comparison.
    """
    empty = {'state': 'unknown', 'cut': _day(cut), 'basis': 'cost_weighted_work',
             'why': 'План и факт работ по ГПР не получены. Обновите договоры.'}
    ownership, choice = row.get('logical_ownership') or {}, row.get('source_correction') or {}
    if ownership and (not choice or ownership.get('resolution_kind') != 'source_correction'
            or ownership.get('decision_id') != choice.get('decision_id')
            or ownership.get('financial_acceptance_required') is not False):
        return {**empty, 'why': 'Принадлежность источников договору требует уточнения.'}
    price_caveat = False
    if choice.get('warning'):
        freshness = choice.get('role_freshness') or {}
        execution, roles = (choice.get('provenance') or {}).get('execution') or {}, choice.get('roles') or {}
        price_caveat = (freshness.get('execution') is True and freshness.get('price') is False
            and choice.get('source_policy') == 'follow_selected_native_v1' and _prior_choice_proven(row)
            and execution.get('raw_id') == roles.get('execution_raw_id')
            and isinstance(roles.get('documents_raw_id'), str)
            and re.fullmatch(r'[a-f0-9]{64}', roles['documents_raw_id']) is not None
            and bool(ownership))
        why = ('Подтверждение источника цены устарело; вес работ в сравнении плана и факта требует проверки.'
               if freshness.get('price') is False else
               'Источник выполнения изменился. Подтвердите актуальный источник факта.'
               if freshness.get('execution') is False else
               'Источники изменились. Подтвердите актуальный выбор источников.')
        if not price_caveat:
            return {**empty, 'why': why}
    control = row.get('schedule_control') or {}
    component = (control.get('components') or {}).get('work') or {}
    if not empty['cut']:
        return {**empty, 'why': 'Дата сравнения с ГПР не подтверждена.'}
    if control.get('schedule_withdrawn') and not control.get('schedule_source'):
        return {**empty, 'withdrawn': True, 'why': control['note']}
    if not component:
        note = control.get('note')
        if isinstance(note, str) and len(note) > 160:
            note = note.removeprefix('Отклонение от плана не рассчитано, потому что нет факта. ')
        return {**empty, 'why': note if isinstance(note, str) and 0 < len(note) <= 160 else
                'Расчёт работ по ГПР недоступен; причина указана в карточке договора.' if note else empty['why']}
    coverage = control.get('coverage') or {}
    sha = ((control.get('gpr_binding') or {}).get('source') or {}).get('sha256')
    if (not isinstance(sha, str) or not re.fullmatch(r'[a-f0-9]{64}', sha)
            or sha != coverage.get('schedule_sha256')
            or (control.get('gpr_reference') or {}).get('anchor_missing') is True):
        return {**empty, 'why': 'Действующий источник ГПР или основание его дат не подтверждены.'}
    source_sha = (control.get('schedule_source') or {}).get('sha256')
    if source_sha is not None and source_sha != sha:
        return {**empty, 'why': 'Источник расчёта работ отличается от действующего ГПР.'}
    calculated, whole, unknown = (coverage.get(key) for key in ('calculated', 'source_works', 'unknown'))
    if (coverage.get('source_known') is not True or type(coverage.get('partial')) is not bool
            or any(type(value) is not int for value in (calculated, whole, unknown))
            or not 0 < calculated <= whole or unknown < 0
            or not coverage['partial'] and (calculated != whole or unknown)):
        return {**empty, 'why': 'Состав сопоставленных работ ГПР не подтверждён.'}
    amount, planned, counted, plan_ratio, fact_ratio = (component.get(key) for key in
        ('amount', 'planned', 'counted', 'plan_share', 'readiness'))
    if counted is None and fact_ratio is None and _ratio(plan_ratio, planned, amount) and 0 <= plan_ratio <= 1:
        note = control.get('note')
        if (isinstance(note, str) and len(note) <= 160
                and note.startswith('Готовность сопоставленных работ не рассчитана:')
                and note in (control.get('data_gaps') or [])):
            return {**empty, 'why': note}
    if (not _ratio(plan_ratio, planned, amount) or not _ratio(fact_ratio, counted, amount)
            or not 0 <= plan_ratio <= 1 or not 0 <= fact_ratio <= 1):
        return {**empty, 'why': 'Нет сопоставимой стоимости работ для плана и факта по ГПР.'}
    partial = bool(coverage['partial'] or calculated < whole or unknown
        or control.get('incomplete') or control.get('preliminary')
        or (control.get('left_out') or {}).get('count') or control.get('data_gaps'))
    return {'state': 'known', 'cut': empty['cut'], 'basis': empty['basis'],
            'plan_ratio': plan_ratio, 'fact_ratio': fact_ratio,
            'deviation_pp': (fact_ratio-plan_ratio)*100,
            'calculated': calculated, 'source_works': whole, 'partial': partial,
            **({'price_caveat': 'Полная цена договора требует сверки. План и факт работ показаны по стоимости сопоставленных работ РДС.'}
               if price_caveat else {})}


def attach(register, cut):
    """Add presentation DTOs only; keep every original financial/legal field."""
    for row in register.get('rows') or []:
        row['register_display'] = {'schema': SCHEMA, 'completion': completion(row, cut), 'finish': finish(row),
                                   'statements': qualified_statements(row, cut), 'gpr_plan_fact': gpr_plan_fact(row, cut)}
    register['display_schema'] = SCHEMA
    return register
