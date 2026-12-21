"""Position-ordered RDS presentation of the canonical card, without reading or repricing sources."""
from __future__ import annotations

import datetime as dt
import math
import re
from collections import Counter
from decimal import Decimal

import developaid_contract_plan as plan
from developaid_contract_fact import _money, _printed_unit_pair
from developaid_monitor_statement_union import _unit

LAYOUT = 'rds-plan-fact-v3'
KS_REPORTING_SCHEMA = 'rds-loaded-ks-reporting-v1'
KS_REPORTING_NOTICE = ('Факт по загруженным и прочитанным КС. Если позиция в этих актах не предъявлена, '
    'учтено 0. В КС-6а известный нулевой итог работ показан как учтённый объём 0, отдельно от стоимости материалов. '
    'Нулевая стоимость требует отдельного подтверждённого денежного итога. Отклонение равно учтённому факту минус план. '
    'Это не утверждение о фактическом отсутствии работ на площадке. '
    'Непрочитанный или неоднозначный источник остаётся неизвестным.')
KS_REPORTING_FIELDS = ('fact_quantity', 'fact_quantity_ratio', 'quantity_deviation', 'fact', 'deviation')
SCHEDULE_REPORTING_SCHEMA = 'rds-schedule-reporting-v1'
MONEY_COMPONENTS_SCHEMA = 'rds-money-components-v1'
SCHEDULE_REPORTING_NOTICE = ('Отставание по объёму — разница с днём, когда план достиг учтённого физического объёма. '
    'Дни после срока ГПР считаются отдельно. Если завершение по КС не подтверждено, это календарный срок без '
    'подтверждения закрытия, а не доказанная физическая просрочка. Минимум не является прогнозом даты окончания.')
FIELDS = ('number', 'name', 'unit', 'start', 'finish', 'plan_quantity', 'plan_quantity_ratio',
          'fact_quantity', 'fact_quantity_ratio', 'quantity_deviation', 'planned', 'fact', 'deviation',
          'day_deviation', 'forecast_finish', 'forecast_delay_days')


def _numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def _spreadsheet_fact_sources(sources):
    """Present existing accepted act coordinates; never select or infer inputs."""
    notes, shown = [], 0
    for evidence in sources or []:
        source = evidence.get('source') or {}
        filename, sheet, row = source.get('filename'), source.get('sheet'), source.get('row')
        sha = source.get('file_sha256')
        coordinate = (source.get('cells') or {}).get('quantity')
        if (not isinstance(filename, str) or not filename.lower().endswith(('.xls', '.xlsx'))
                or not isinstance(sheet, str) or not sheet or type(row) is not int or row <= 0
                or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha)
                or source.get('sha256') != sha or not isinstance(coordinate, str)
                or not re.fullmatch(r'[A-Z]+'+str(row), coordinate)):
            continue
        note = 'КС-2: '+filename+'; SHA256: '+sha+'; лист «'+sheet+'», ячейка '+coordinate+'.'
        start, end = evidence.get('start'), evidence.get('end')
        try:
            valid = all(isinstance(day, str) and dt.date.fromisoformat(day).isoformat() == day
                        for day in (start, end)) and start <= end
        except ValueError:
            valid = False
        if valid:
            note += ' Отчётный период: '+start+' — '+end+'.'
            period = source.get('period_source') or {}
            def period_cell(key):
                ref = period.get(key) or {}
                address = (ref.get('cells') or {}).get('value')
                return address if (ref.get('file_sha256') == sha and ref.get('sheet') == sheet
                    and isinstance(address, str) and re.fullmatch(r'[A-Z]+[1-9][0-9]*', address)) else None
            first, last = period_cell('start'), period_cell('finish')
            if first and last:
                note += ' Ячейки отчётного периода: '+first+' — '+last+'.'
        if note not in notes:
            if shown+len(note)+1 > 12000:
                notes.append('Дополнительные источники сохранены в полном происхождении факта в карточке договора.')
                break
            notes.append(note)
            shown += len(note)+1
    return ' '.join(notes)


def _loaded_ks2_scope(fact, estimates):
    """Determine reportable absence from native parsed acts, never from an empty fact cell."""
    evidence = fact.get('act_evidence') or {}
    scope = fact.get('ks_reporting_context') or {}
    if (fact.get('source') != 'ks2' or fact.get('note') or fact.get('unread')
            or scope.get('schema') != 'loaded-ks2-reporting-scope-v1'
            or scope.get('reporting_scope_available') is not True
            or not _numeric(evidence.get('count')) or evidence['count'] <= 0
            or evidence.get('unread_count') != 0):
        return None
    acts = evidence.get('acts') or []
    if (len(acts) != evidence['count'] or any(not _numeric(item.get('positions'))
            or item['positions'] <= 0 for item in acts)):
        return None
    from developaid_contract_fact import match, _code, _printed_model
    reviewed = set()
    for item in [*(fact.get('review') or []), *(scope.get('unread_rows') or [])]:
        if not isinstance(item, dict) or not all(key in item for key in ('number', 'name', 'unit')):
            return None
        identity = match(item, estimates)
        if isinstance(identity, str):
            # This is a conservative exclusion, not a second matcher. Keep every
            # position an unresolved row could refer to unknown; an unrelated
            # extra act row does not hide the reportable absence of all RDS work.
            number, name = _code(item.get('number')), _printed_model(item.get('name'))
            if not number and not name:
                return None
            reviewed.update((e, i) for e, estimate in enumerate(estimates)
                if estimate.get('scope') != 'accepted'
                for i, position in enumerate(estimate.get('positions') or [])
                if (number and _code(position.get('number')) and
                    (number == _code(position.get('number')) or
                     number.startswith(_code(position.get('number'))+'.') or
                     _code(position.get('number')).startswith(number+'.')))
                or (name and _printed_model(position.get('name')) == name))
            continue
        reviewed.add(tuple(identity[:2]))
    return reviewed


def _ks_reporting(row, fact, identity, observed, unread, reviewed, leaf):
    if (reviewed is None or observed is not None or unread or identity in reviewed
            or not leaf
            or row['physical_audit']['state'] != 'source_missing'
            or not _numeric(row.get('contract_quantity')) or row['contract_quantity'] <= 0
            or not row.get('unit')):
        return None
    reason = ('По загруженным и прочитанным КС-2 на '+str(fact.get('cut') or '')+
              ' эта позиция не предъявлена: учтённый объём и стоимость равны 0. '
              'Полнота комплекта актов и физическое выполнение на площадке этим не подтверждаются.')
    values = {'schema': KS_REPORTING_SCHEMA, 'basis': 'loaded_ks2', 'state': 'unreported_zero',
              'fact_quantity': 0.0, 'fact_quantity_ratio': 0.0, 'fact': 0.0,
              'quantity_deviation': -row['plan_quantity'] if _numeric(row.get('plan_quantity')) else None,
              'deviation': -row['planned'] if _numeric(row.get('planned')) else None,
              'physical_quantity_confirmed': False,
              'comments': {field: reason for field in KS_REPORTING_FIELDS}}
    for field, plan_field in (('quantity_deviation', 'plan_quantity'), ('deviation', 'planned')):
        if row.get(plan_field) is None:
            values['comments'][field] = 'План не подтверждён; отклонение от него не рассчитано. '+reason
    return values


def _ks6_reporting_sources(fact, estimates):
    """Index exact native statement identities, retaining conflicts as conflicts."""
    if fact.get('source') != 'ks6a' or fact.get('note'):
        return {}
    from developaid_contract_fact import match, statement_identity
    sources = {}
    for item in fact.get('physical_source_rows') or []:
        identity = match(statement_identity(item), estimates)
        if not isinstance(identity, str):
            sources.setdefault(tuple(identity[:2]), []).append(item)
    return sources


def _number_shift_notes(fact, estimates, cut, linked):
    """Suggest a review only. Never reassign quantities by similar numbering."""
    if (fact.get('source') != 'ks6a' or fact.get('preliminary') or fact.get('note')
            or fact.get('cut') != cut or len(estimates) != 1 or estimates[0].get('scope') != 'full'):
        return {}
    from developaid_contract_fact import statement_identity, match

    def model(item):
        return re.sub(r'(?<=-)[ ]+(?=[а-яa-z])', '', ' '.join((item.get('name') or '').lower().split()))

    positions = estimates[0]['positions']
    items = fact.get('physical_source_rows') or []
    counts = Counter(map(model, positions + list(estimates[0].get('structure') or [])))
    frequency = Counter(map(model, items))
    candidates = {model(x): x for x in items if frequency[model(x)] == 1}
    notes = {}
    for i, pos in enumerate(positions):
        name = model(pos)
        item = candidates.get(name)
        if not item or not name or counts[name] != 1 or (0, i) in linked:
            continue
        source = item.get('source') or {}
        number = str(item.get('position') or '')
        target = str(pos.get('number') or '')
        if (not re.fullmatch(r'\d+(?:\.\d+)+', number) or not re.fullmatch(r'\d+(?:\.\d+)+', target)
                or number.rsplit('.', 1)[0] != target.rsplit('.', 1)[0]
                or number == target or item.get('is_duplicate') or item.get('is_group')
                or item.get('quantity_cut') != cut or item.get('future_periods_excluded') is not False
                or not item.get('unit') or item['unit'] != pos.get('unit')
                or type(source.get('row')) is not int or source['row'] < 1 or not source.get('sheet')):
            continue
        act = statement_identity(item)
        values = (pos.get('quantity'), (pos.get('amount') or {}).get('total'))
        if (not all(_numeric(x) and x > 0 for x in values)
                or act.get('lifetime_plan') != values or not isinstance(match(act, estimates), str)):
            continue
        notes[0, i] = (f"Сверьте нумерацию. РДС № {target}, возможное соответствие в КС-6а № {number} "
                       f"(лист «{source['sheet']}», строка {source['row']}). Название, единица, плановый "
                       "объём и стоимость совпадают. Выполнение не перенесено.")
    return notes


def _ks6_reporting(row, fact, identity, sources, *, group, unread, observed):
    """A source/accounting zero is reportable without becoming physical evidence.

    A zero work quantity establishes neither a zero material amount nor a
    complete historical monetary value. A cash zero needs its own native
    amount witness and never replaces an observed historical valuation.
    """
    audit = row.get('physical_audit') or {}
    witnesses = sources.get(identity) or []
    if (group or unread or row.get('fact_quantity') is not None or len(witnesses) != 1
            or audit.get('state') not in ('known_source_value_unaccepted', 'accounted_zero_physical_unknown')
            or not _numeric(row.get('contract_quantity')) or row['contract_quantity'] <= 0 or not row.get('unit')
            or audit.get('rds_position') != list(identity) or audit.get('estimate_sha256') != row.get('source_sha256')
            or audit.get('cut') != fact.get('cut') or len(audit.get('sources') or []) != 1):
        return None
    item, accepted = witnesses[0], audit['sources'][0]
    source = item.get('source') or {}
    components = fact.get('statement_components') or {}
    references = [reference for reference in components.get('sources') or []
        if all((reference.get('source') or {}).get(key) == source.get(key) for key in
               ('filename', 'sheet', 'snapshot_id', 'file_sha256', 'source_date'))]
    if (components.get('available') is not True or components.get('source') != 'ks6a'
            or components.get('cut') != fact.get('cut') or len(references) != 1
            or source.get('file_sha256') not in (components.get('source_hashes') or [])):
        return None
    reference = references[0]
    snapshot, source_day, cut = _day(item.get('snapshot_date')), _day(source.get('source_date')), _day(fact.get('cut'))
    year = reference.get('period_year')
    annual = (type(year) is int and cut is not None and 2000 <= year <= cut.year
        and type(item.get('period_year')) is int and item['period_year'] == year)
    lifetime = (year is None and item.get('period_year') is None
        and reference.get('period_scope') == item.get('period_scope') == 'construction_lifetime'
        and reference.get('native_lifetime_scope') is True
        and reference.get('monetary_cut_proven') is True
        and reference.get('quantity_cut') == fact.get('cut'))
    reported = item.get('reported_completed_quantity')
    quantity = reported if reported is not None else item.get('completed_quantity')
    if (item.get('is_group') is True or item.get('is_duplicate') is True
            or not snapshot or snapshot != source_day or not cut or snapshot > cut
            or item.get('quantity_cut') != fact.get('cut')
            or item.get('future_periods_excluded') is not False
            or not (annual or lifetime)
            or reference.get('source_date') != item.get('snapshot_date')
            or not _numeric(quantity) or quantity != 0
            or (_unit(item.get('unit')) != _unit(row['unit'])
                and not _printed_unit_pair(item.get('unit'), row['unit']))
            or accepted.get('match_status') != 'linked' or accepted.get('conversion') != '1:1'
            or accepted.get('reported_work_quantity') != 0 or accepted.get('snapshot_date') != item.get('snapshot_date')
            or source != accepted.get('source')
            or not all(isinstance(source.get(key), str) and source[key] for key in
                ('filename', 'sheet', 'snapshot_id', 'file_sha256', 'completed_quantity_cell'))
            or not re.fullmatch('[0-9a-f]{64}', source['file_sha256'])
            or type(source.get('row')) is not int or source['row'] <= 0
            or not re.fullmatch(r'[A-Z]+'+str(source['row']), source['completed_quantity_cell'])):
        return None
    periods = [*(item.get('periods') or []), *(item.get('undated_periods') or [])]
    for period in periods:
        begin, end = _day(period.get('date_start')), _day(period.get('date_end'))
        if ((period.get('date_start') and not begin) or (period.get('date_end') and not end)
                or (begin and end and begin > end) or (end and end > cut)
                or (period.get('quantity') is not None and
                    (not _numeric(period['quantity']) or period['quantity'] != 0))):
            return None
    accounted = audit['state'] == 'accounted_zero_physical_unknown'
    if accounted and (not _numeric(row.get('accounted_work_quantity')) or row['accounted_work_quantity'] != 0
            or not _numeric(audit.get('accounted_work_quantity')) or audit['accounted_work_quantity'] != 0
            or not any('нулевой суммой' in str(value).lower() for value in accepted.get('quantity_bases') or [])):
        return None
    basis = 'ks6_accounted_work_zero' if accounted else 'ks6_cumulative_source_zero'
    reason = ('По прочитанной КС-6а от '+snapshot.isoformat()+' учтённый объём работ равен 0. '+
        ('Ноль учёта выведен из нулевой стоимости работ при положительной цене; физический объём в исходной ячейке не подтверждён. '
         if accounted else 'Накопительный итог работ известен и равен 0; пустые периоды не устанавливают даты производства. ')+
        'Это не подтверждённый физический ноль на площадке. Количество и стоимость материалов учитываются отдельно; '
        'денежный факт по РДС не изменён.')
    values = {'schema': KS_REPORTING_SCHEMA, 'basis': basis, 'state': 'reported_work_zero',
        'fact_quantity': 0.0, 'fact_quantity_ratio': 0.0,
        'quantity_deviation': -row['plan_quantity'] if _numeric(row.get('plan_quantity')) else None,
        'physical_quantity_confirmed': False, 'sources': [source.copy()], 'basis_note': reason,
        'comments': {field: reason for field in ('fact_quantity', 'fact_quantity_ratio', 'quantity_deviation')}}
    if values['quantity_deviation'] is None:
        values['comments']['quantity_deviation'] = 'План не подтверждён; отклонение от него не рассчитано. '+reason
    amount = item.get('reported_completed_amount')
    amount = amount if amount is not None else item.get('completed_amount')
    amount_cell = source.get('completed_amount_cell')
    cash_conflict = any(value.get(field) is not None and
        (not _numeric(value[field]) or value[field] != 0)
        for value in periods for field in ('amount', 'work_amount', 'material_amount'))
    if (observed is None and (row.get('fact') is None or _numeric(row.get('fact')) and row['fact'] == 0)
            and reference.get('financial_complete') is True
            and _numeric(amount) and amount == 0 and 'completed_amount_derivation' in item
            and item['completed_amount_derivation'] in (None, {}) and not cash_conflict
            and isinstance(amount_cell, str) and re.fullmatch(
                r'[A-Z]+'+str(source['row'])+r'(?:\s*\+\s*[A-Z]+'+str(source['row'])+r')*', amount_cell)):
        cash_reason = ('Полная стоимость работ и материалов по этой строке прочитанной КС-6а от '+snapshot.isoformat()+
            ' известна и равна 0; источник: '+source['filename']+', '+source['sheet']+', '+amount_cell+
            '. Ноль подтверждён отдельным денежным итогом, а не выведен из объёма работ. '
            'Это учтённое закрытие по источнику, не оплата и не переоценка исторического факта по РДС.')
        values.update(fact=0.0, deviation=-row['planned'] if _numeric(row.get('planned')) else None,
            cash_zero={'schema': 'ks6-source-cash-zero-v1', 'amount': 0.0, 'source': source.copy(),
                       'basis': 'complete_native_statement_amount', 'note': cash_reason})
        values['comments'].update(fact=cash_reason, deviation=cash_reason)
        values['basis_note'] += ' '+cash_reason
        if values['deviation'] is None:
            values['comments']['deviation'] = 'План не подтверждён; отклонение от него не рассчитано. '+cash_reason
    return values


def _lifetime_component_zero(item, fact, component):
    """A native literal lifetime component and its dated as-of value agree on zero."""
    value = item.get('reported_lifetime_component_amounts')
    source = item.get('source') or {}
    cut = fact.get('cut')
    if (not isinstance(value,dict) or value.get('schema') != 'ks6-lifetime-source-components-v1'
            or value.get('basis') != 'labelled_lifetime_work_material_columns'
            or item.get('period_year') is not None or item.get('period_scope') != 'construction_lifetime'
            or value.get('period_scope') != item['period_scope'] or value.get('cut') != cut
            or item.get('quantity_cut') != cut or value.get('source') != source
            or not _numeric(value.get(component)) or value[component] != 0
            or not _numeric(value.get(component+'_asof')) or value[component+'_asof'] != 0
            or not _numeric(value.get('total')) or not _numeric(item.get('completed_amount'))
            or not math.isclose(value['total'],item['completed_amount'],rel_tol=0,abs_tol=0.005)):
        return None
    if (all(_numeric(value.get(key)) for key in ('work','material','total'))
            and not math.isclose(value['work']+value['material'],value['total'],rel_tol=0,abs_tol=0.005)):
        return None
    references = [v for v in (fact.get('statement_components') or {}).get('sources') or []
        if all((v.get('source') or {}).get(key) == source.get(key)
               for key in ('filename','sheet','snapshot_id','file_sha256','source_date'))]
    if (len(references) != 1 or references[0].get('period_year') is not None
            or references[0].get('period_scope') != item['period_scope']
            or references[0].get('native_lifetime_scope') is not True
            or references[0].get('monetary_cut_proven') is not True
            or references[0].get('quantity_cut') != cut or references[0].get('financial_complete') is not True):
        return None
    coordinates = [value.get(key+'_cell') for key in ('work','material','total')]
    if (type(source.get('row')) is not int or len(set(str(v) for v in coordinates)) != 3
            or any(not isinstance(v,str) or not re.fullmatch(r'[A-Z]+'+str(source['row']),v) for v in coordinates)
            or coordinates != [source.get('work_amount_cell'),source.get('material_amount_cell'),source.get('completed_amount_cell')]):
        return None
    field = component+'_amount'
    for period in [*(item.get('periods') or []),*(item.get('undated_periods') or [])]:
        if field in (period.get('invalid_fields') or []):
            return None
        amount = period.get(field)
        if amount is not None and (not _numeric(amount) or amount != 0):
            return None
    coordinate = value[component+'_cell']
    reason = ('Нулевой денежный итог '+('работ' if component == 'work' else 'материалов')+
        ' прочитан в отдельной подписанной графе КС-6а с начала строительства: '+source['filename']+
        ', лист '+source['sheet']+', '+coordinate+', источник от '+source['source_date']+
        '. Ноль также подтверждён датированными периодами на срез '+cut+
        '. Это учёт по исходной ведомости, не оплата и не новая оценка исторического факта по ценам текущей РДС.')
    return {'value':0.0,'basis':'lifetime_source_component_zero','note':reason,
            'source':source.copy(),'cell':coordinate}


def _source_component_zero(row, fact, identity, sources, component):
    """An independently labelled component zero, never a split of a combined zero."""
    report = row.get('ks_reporting') or {}
    items = sources.get(identity) or []
    if (report.get('schema') != KS_REPORTING_SCHEMA or report.get('state') != 'reported_work_zero'
            or len(items) != 1 or report.get('sources') != [items[0].get('source')]):
        return None
    item = items[0]
    if item.get('period_scope') == 'construction_lifetime':
        return _lifetime_component_zero(item,fact,component)
    value = item.get('reported_component_amounts') or {}
    if not isinstance(value, dict):
        return None
    provenance = value.get('source') or {}
    source = item.get('source') or {}
    if not isinstance(provenance, dict) or not isinstance(source, dict) or not isinstance(provenance.get('source'), dict):
        return None
    coordinate = value.get(component+'_cell')
    money_reference = source.get('completed_amount_cell')
    if (not all(isinstance(value.get(key+'_cell'), str) for key in ('work','material'))
            or not isinstance(money_reference, str)
            or not re.fullmatch(r'[A-Z]+'+str(source.get('row'))+r'\s*\+\s*[A-Z]+'+str(source.get('row')), money_reference)):
        return None
    amount_cells = set(re.findall(r'[A-Z]+[1-9][0-9]*', money_reference))
    if (value.get('schema') != 'ks6-annual-source-components-v1'
            or value.get('basis') != 'labelled_annual_work_material_columns' or value.get('split') is not True
            or type(value.get('year')) is not int or value['year'] != item.get('period_year')
            or not _numeric(value.get(component)) or value[component] != 0
            or provenance.get('source_date') != source.get('source_date')
            or provenance.get('snapshot_id') != source.get('snapshot_id')
            or provenance.get('file_sha256') != source.get('file_sha256')
            or not all((provenance.get('source') or {}).get(key) == source.get(key)
                       for key in ('filename', 'sheet', 'row'))
            or not isinstance(coordinate, str)
            or not re.fullmatch(r'[A-Z]+'+str(source.get('row')), coordinate)
            or {value.get('work_cell'), value.get('material_cell')} != amount_cells
            or len(amount_cells) != 2
            or coordinate == value.get(('material' if component == 'work' else 'work')+'_cell')):
        return None
    reason = ('Нулевой денежный итог '+('работ' if component == 'work' else 'материалов')+
        ' прочитан в отдельной подписанной графе годовой КС-6а: '+source['filename']+', лист '+source['sheet']+
        ', '+coordinate+', источник от '+source['source_date']+'. Это учёт по исходной ведомости, '
        'не оплата и не новая оценка исторического факта по ценам текущей РДС.')
    return {'value': 0.0, 'basis': 'annual_source_component_zero', 'note': reason,
            'source': source.copy(), 'cell': coordinate}


def _money_components(position, row, observed, share, fact, identity, sources, *, observation_conflict=False):
    """Use the existing plan share and complete native component valuations only."""
    result = {'schema': MONEY_COMPONENTS_SCHEMA}
    report = row.get('ks_reporting') or {}
    for component, label in (('work', 'работ'), ('material', 'материалов')):
        total = (position.get('amount') or {}).get(component)
        planned = total*share if _numeric(total) and _numeric(share) else None
        actual = observed.get(component+'_amount') if observed and not observation_conflict else None
        actual = actual if _numeric(actual) else None
        basis = 'historical_rds_component' if actual is not None else 'unknown'
        note = ('Стоимость '+label+' по редакциям РДС соответствующих периодов КС. '+
                '; '.join((observed or {}).get('priced_editions') or [])) if actual is not None else (
                'Полная стоимость '+label+' по периодам КС не подтверждена. '+
                ' '.join((observed or {}).get('reasons') or []))
        if actual is not None:
            refs = []
            for entry in (observed or {}).get('sources') or []:
                if not isinstance(entry, dict):
                    continue
                source = entry.get('source') or {}
                if not isinstance(source, dict):
                    continue
                if source.get('filename') and source.get('sheet') and source.get('row'):
                    reference_label = str(source['filename'])+', лист '+str(source['sheet'])+', строка '+str(source['row'])
                    if entry.get('start') or entry.get('end'):
                        reference_label += ', период '+str(entry.get('start') or 'начало не указано')+' — '+str(entry.get('end') or 'конец не указан')
                    if reference_label not in refs:
                        refs.append(reference_label)
            if refs:
                note += ' Источники расчёта: '+'; '.join(refs)+'.'
        witness = None
        if observation_conflict:
            note = 'Несколько записей оценки относятся к одной позиции РДС; денежный факт компонента требует сверки.'
        if actual is None and not observed and not observation_conflict:
            witness = _source_component_zero(row, fact, identity, sources, component)
            if witness:
                actual, basis, note = witness['value'], witness['basis'], witness['note']
            elif (report.get('schema') == KS_REPORTING_SCHEMA and report.get('basis') == 'loaded_ks2'
                    and report.get('state') == 'unreported_zero' and report.get('fact') == 0):
                actual, basis = 0.0, 'unreported_loaded_ks2'
                note = 'В прочитанном комплекте КС-2 эта позиция не предъявлена: учтено 0. Это не оплата.'
        delta = actual-planned if actual is not None and planned is not None else None
        plan_note = ('Та же доля плана строки ГПР на дату среза, умноженная на стоимость '+label+
            ' действующей РДС. План и факт показаны в рублях, материалы отделены от работ.')
        if planned is None:
            plan_note = 'План стоимости '+label+' не определён: нет стоимости компонента РДС или принятой датированной связи ГПР.'
        result[component] = {'planned': planned, 'fact': actual, 'deviation': delta, 'basis': basis,
            'comments': {'planned': plan_note, 'fact': note,
                         'deviation': 'Факт стоимости '+label+' минус план этого же компонента. '+
                             ('' if delta is not None else 'План или полный факт компонента не подтверждён. ')},
            **({'source_zero': witness} if witness else {})}
    combined = reporting_row(row)
    result['combined'] = {field: combined.get(field) for field in ('planned', 'fact', 'deviation')}
    result['combined'].update(basis='qualified_combined_rds', comments={field:
        (combined.get('comments') or {}).get(field) or 'Полная стоимость работ и материалов по прежнему расчёту РДС.'
        for field in ('planned', 'fact', 'deviation')})
    return result


def reporting_row(row):
    """The page and workbook consume the same server projection; raw physical data stays intact."""
    view = row.get('ks_reporting')
    result = row
    if isinstance(view, dict) and view.get('schema') == KS_REPORTING_SCHEMA:
        # A reporting zero cannot replace an independently known cash value.
        # Keep the same precedence as the native page before consuming components.
        fields = [key for key in KS_REPORTING_FIELDS if key in view]
        if view.get('basis') != 'loaded_ks2' and any(
                _numeric(row.get(key)) and (not _numeric(view.get(key)) or row[key] != view[key])
                for key in ('fact', 'deviation') if key in view):
            fields = [key for key in fields if key not in ('fact', 'deviation')]
        result = {**row, **{key: view[key] for key in fields},
                  'comments': {**(row.get('comments') or {}), **{
                      key: value for key, value in (view.get('comments') or {}).items() if key in fields}}}
    money = row.get('money_components') or {}
    if not isinstance(money, dict):
        money = {}
    combined = money.get('combined') if isinstance(money.get('combined'), dict) else {}
    conflict = money.get('schema') == MONEY_COMPONENTS_SCHEMA and any(
        _numeric(result.get(key)) and _numeric(combined.get(key)) and result[key] != combined[key]
        for key in ('planned', 'fact', 'deviation'))
    if conflict:
        money = {}
    comments = dict(result.get('comments') or {})
    output = dict(result)
    for component in ('work', 'material', 'combined'):
        value = money.get(component) or {} if money.get('schema') == MONEY_COMPONENTS_SCHEMA else {}
        if not isinstance(value, dict):
            value = {}
        for field in ('planned', 'fact', 'deviation'):
            key = component+'_'+field
            canonical = component == 'combined' and _numeric(result.get(field))
            output[key] = result[field] if canonical else value.get(field) if _numeric(value.get(field)) else None
            comments[key] = ('Раздельная стоимость не соответствует общему итогу позиции. Откройте карточку заново.' if conflict else
                (comments.get(field) if canonical else None) or (value.get('comments') or {}).get(field) or (
                (comments.get(field) or 'Сумма работ и материалов по прежнему расчёту РДС.') if component == 'combined'
                else 'Раздельная стоимость не подготовлена. Откройте карточку заново.'))
    output['comments'] = comments
    return output


def _day(value):
    try:
        return dt.date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _schedule_reporting(row, cut, *, full_schedule_link):
    """Qualify calendar exposure separately from physical lag and a dated forecast.

    Absence from read acts may support a credited zero, but never a physical
    completion claim. Its lower bound concerns the elapsed period without KS
    confirmation only; it must not be used as a physical forecast delay.
    """
    day = _day(cut)
    finish = _day(row.get('finish')) if full_schedule_link else None
    elapsed = max(0, (day-finish).days) if day and finish else None
    physical_ratio = row.get('fact_quantity_ratio')
    complete = _numeric(physical_ratio) and physical_ratio >= 1-1e-6
    incomplete = _numeric(physical_ratio) and physical_ratio < 1-1e-6
    completion = 'ks_quantity_complete' if complete else 'ks_quantity_incomplete' if incomplete else 'unconfirmed'
    report = row.get('ks_reporting') or {}
    credited_zero = (report.get('schema') == KS_REPORTING_SCHEMA and report.get('physical_quantity_confirmed') is False
        and report.get('fact_quantity') == 0 and report.get('state') in ('unreported_zero', 'reported_work_zero'))
    audit_reason = (row.get('physical_audit') or {}).get('reason') or 'Физический объём не подтверждён.'
    lag = row.get('day_deviation') if _numeric(row.get('day_deviation')) else None

    def measure(kind, value, text, basis):
        return {'kind': kind, 'value': value, 'text': text, 'basis': basis}

    lag_basis = ('Отставание минус опережение: дни между срезом и днём достижения текущего физического '
        'объёма по плану ГПР. Плюс — отставание, минус — опережение. Это не дни после срока ГПР. '
        'Последний учтённый объём КС сохраняется до среза; это не подтверждение ежедневного производства.')
    calendar_basis = ('От окончания этой позиции по ГПР до среза: '+str(row.get('finish') or '')+' → '+str(cut)+
        '. Юридический срок договора не подставляется. ')
    if lag is not None:
        current = measure('physical_plan_day_deviation', lag,
            ('Отставание по объёму: ' if lag > 0 else 'Опережение по объёму: ' if lag < 0 else 'По объёму: ')+
            format(abs(lag), 'g')+' дн.', lag_basis)
    elif elapsed and not complete:
        current = measure('gpr_deadline_elapsed_incomplete' if incomplete else 'gpr_deadline_elapsed_unconfirmed',
            elapsed, 'Срок прошёл '+str(elapsed)+' дн.; '+
            ('объём по КС не завершён' if incomplete else 'завершение по КС не подтверждено'),
            calendar_basis+('Принятый физический объём меньше полного объёма РДС.' if incomplete else
                'Физическое завершение неизвестно. '+('Учтённый ноль по загруженным КС не означает отсутствие работ.'
                    if credited_zero else audit_reason)))
    else:
        current = measure('unknown', None, 'Отставание по объёму не определено',
            (row.get('comments') or {}).get('day_deviation') or audit_reason)
        if finish and day and not complete:
            current['text'] = ('Срок ГПР сегодня' if day == finish else 'Срок ГПР ещё не наступил')+\
                '; завершение по КС не подтверждено'
            current['basis'] += ' '+calendar_basis

    value = row.get('forecast_finish')
    kind = 'actual' if row.get('forecast_kind') == 'actual' else 'forecast'
    if _day(value):
        date_text = _day(value).strftime('%d.%m.%Y')
        ending = measure(kind, value, ('Факт: ' if kind == 'actual' else 'Прогноз: ')+date_text,
            (row.get('comments') or {}).get('forecast_finish') or '')
    else:
        zero = credited_zero or row.get('fact_quantity') == 0
        reason = ('Нет подтверждённого положительного темпа; при нулевом учтённом объёме дата '
            'завершения из плана не выводится.' if zero else
            (row.get('comments') or {}).get('forecast_finish') or audit_reason)
        if not incomplete and not complete:
            reason += ' '+audit_reason
        ending = measure('unknown', None,
            'Прогноз даты не определён: нет подтверждённого темпа' if zero else
            'Дата завершения не определена', reason)

    point_delay = row.get('forecast_delay_days')
    if ending['value'] and _numeric(point_delay):
        delay = measure('actual' if kind == 'actual' else 'forecast', point_delay,
            ('Задержка факта: ' if kind == 'actual' else 'Задержка прогноза: ')+format(point_delay, 'g')+' дн.',
            (row.get('comments') or {}).get('forecast_delay_days') or '')
    elif elapsed and not complete:
        delay = measure('ks_quantity_lower_bound' if incomplete else 'ks_closure_lower_bound', elapsed,
            'Не менее '+str(elapsed)+' дн.'+(' по незакрытому объёму КС' if incomplete else
                ' без подтверждения завершения по КС'), calendar_basis+
            ('Учтённый по КС объём меньше полного объёма РДС; подтверждения полного завершения по КС нет. '
                'Это нижняя граница периода после срока без полного закрытия по КС, а не доказанная физическая просрочка. '
                'Последний учтённый объём сохраняется до среза без подтверждения новых работ; дата окончания не определена.'
             if incomplete else 'Нижняя граница периода после срока без подтверждения завершения по КС. '
                'Она не доказывает физическую просрочку и не задаёт дату будущего окончания.'))
    else:
        delay = measure('unknown', None, 'Задержка к сроку ГПР не определена',
            'Нет подтверждённой даты завершения или прогноза; будущий плановый срок не является просрочкой.')
    return {'schema': SCHEDULE_REPORTING_SCHEMA, 'cut': cut,
            'gpr_finish': finish.isoformat() if finish else None,
            'gpr_deadline_elapsed_days': elapsed, 'earned_plan_day_deviation': lag,
            'completion_state': completion, 'credited_zero': credited_zero,
            'current': current, 'finish': ending, 'delay': delay}


def _month_preview(gpr, documents, document, current):
    """Take a single draft from the same agreement edition for display only."""
    preview = gpr.get('preview') or {}
    pending = gpr.get('pending') or []
    source = preview.get('source') or {}
    schedule = preview.get('schedule') or {}
    if (gpr.get('source') or gpr.get('schedule') or current.get('schedule_sha256')
            or current.get('estimate_composition') or len(pending) != 1
            or pending[0].get('state') != 'pending_signed_confirmation' or pending[0].get('choice_required')
            or source != pending[0].get('source') or source != schedule.get('source_identity')
            or schedule.get('calendar_basis') != 'month_review'):
        return
    record = documents.get(source.get('sha256')) or {}
    agreement = document.get('agreement') or {}
    contract = document.get('contract') or {}
    if (record.get('removed_at') or document.get('removed_at') or document.get('schedule_withdrawal')
            or gpr.get('withdrawal_review') or not contract.get('number') or not contract.get('date') or not agreement.get('number')
            or not agreement.get('date') or contract != source.get('contract')
            or record.get('contract') != contract or record.get('agreement') != agreement
            or source.get('edition') != dict(agreement, kind='agreement') or record.get('schedule') != schedule):
        return
    return schedule


def _month_quantities(audit, total):
    events = audit.get('accepted_events') or []
    if audit.get('state') != 'confirmed_quantity' or not events or not _numeric(total):
        return {}
    seen, amounts = set(), {}
    for event in events:
        start, end = _day(event.get('start')), _day(event.get('end'))
        value, key = event.get('work_quantity'), event.get('id')
        if (not key or key in seen or event.get('date_basis') != 'reported_period'
                or event.get('quantity_kind') != 'increment' or event.get('preliminary')
                or not start or not end or start > end or (start.year, start.month) != (end.year, end.month)
                or not _numeric(value) or value <= 0):
            return {}
        seen.add(key)
        amounts.setdefault(end.isoformat()[:7], []).append(value)
    result = {m: math.fsum(amounts[m]) for m in sorted(amounts)}
    return result if math.isclose(math.fsum(result.values()), total, rel_tol=0, abs_tol=1e-8) else {}


def _month_scope(position, schedule, estimate, volumes, detail):
    if not schedule or estimate.get('scope') != 'full' or not estimate.get('annex') or estimate.get('edition') != {k:schedule['source_identity']['edition'][k]
                                                   for k in ('number', 'date')}:
        return
    group = position.get('group') or {}
    code = group.get('number') if isinstance(group, dict) else None
    if not code or not str(position.get('number')).startswith(str(code)+'.'):
        return
    matches = [line for line in schedule.get('lines') or [] if line.get('code') == code]
    if len(matches) != 1:
        return
    line = matches[0]
    cells = line.get('month_cells') or []
    months = [c.get('month') for c in cells]
    if (not cells or not group.get('name') or group['name'] != line.get('name')
            or line.get('date_precision') != 'month' or line.get('corrected') or line.get('parent')
            or any(m not in schedule.get('month_columns', []) or not _day(str(m)+'-01') for m in months)
            or months != sorted(set(months))):
        return
    labels = [str(c.get('label') or '').strip().lower() for c in cells]
    if any(labels):
        action = (position.get('name') or '').lower().split(' ', 1)[0]
        if action not in ('монтаж', 'демонтаж') or labels.count(action) != 1:
            return
        months = [months[labels.index(action)]]
    detail.update(volumes=volumes, annex=estimate['annex'], code=code, months=months)
    label = action.capitalize() if any(labels) else 'Общий период группы'
    note = (f"РДС, приложение № {estimate['annex']}. Черновик ГПР, строка {code} «{line['name']}». "
            f"{label} по отметкам графика — {', '.join(months)}. ")
    if len(cells) != line.get('duration_printed'):
        note += f"В строке указано {line['duration_printed']} мес., отмечено {len(cells)}. "
    if volumes:
        reported = sorted(volumes)
        note += 'Месяцы учёта объёма по КС: '+', '.join(reported)+'. '
        outside = [m for m in reported if m not in months]
        if outside:
            note += ('В КС за '+', '.join(outside)+' учтён объём вне отметок ГПР. '
                     'Месяц учёта сам по себе не доказывает отставание. ')
    return note+'Точные даты позиции не установлены.'


def _pile_groups(positions, schedule, counts, nonleaf):
    """Compare piece counts only when the printed marks partition a building unambiguously."""
    if schedule.get('unfit') or schedule.get('repeats'):
        return []
    work = 'Вдавливание свай '
    mark = r'С(\d{2,4})(\.\d+-(?:Св\.)?\d+)'
    def pieces(n):
        return _numeric(n) and n > 0 and n == int(n)

    by_building, operations, blocked = {}, {}, set()
    for index, position in enumerate(positions):
        name = position.get('name') or ''
        if not name.startswith(work):
            continue
        group = (position.get('group') or {}).get('name') or ''
        building = re.fullmatch(r'Вдавливание свай\. Корпус №?\s*(\d+)', group)
        if not building:
            return []
        key = building[1]
        match = re.match(work + '(' + mark + r') (ГОСТ \d+-\d{4})(?:,|$)', name)
        if (not match or position.get('unit') != 'шт' or not pieces(position.get('quantity'))
                or not position.get('number') or (0, index) in nonleaf):
            blocked.add(key)
            continue
        by_building.setdefault(key, []).append((index, match[1], match[4]))
    for line in schedule.get('lines') or []:
        name = line.get('name') or ''
        if not name.startswith(work):
            continue
        building = re.fullmatch(r'Вдавливание свай Корпус *№?\s*(\d+)', line.get('section') or '')
        if not building:
            return []
        key = building[1]
        match = re.match(work + r'(.+?) (ГОСТ \d+-\d{4}),? в т\.ч ', name)
        daily = line.get('daily_plan')
        if (not match or line.get('unit') not in ('шт', 'шт.') or counts[line['code']] != 1
                or not pieces(line.get('quantity')) or not isinstance(daily, dict) or not daily
                or not all(map(pieces, daily.values())) or sum(daily.values()) != line['quantity']):
            blocked.add(key)
            continue
        marks = match[1].split(', ')
        if '…' in match[1]:
            span = re.fullmatch(mark + '…' + mark, match[1])
            if not span or span[2] != span[4] or not 0 < int(span[3])-int(span[1]) <= 200 or (
                    int(span[3])-int(span[1])) % 10:
                blocked.add(key)
                continue
            marks = [f'С{n}{span[2]}' for n in range(int(span[1]), int(span[3])+1, 10)]
        if any(not re.fullmatch(mark, m) for m in marks) or len(set(marks)) != len(marks):
            blocked.add(key)
            continue
        operations.setdefault(key, []).append((line, match[1], {(m, match[2]) for m in marks}))

    groups_out = []
    for key, items in by_building.items():
        groups = operations.get(key, [])
        expected = Counter(m for _, _, marks in groups for m in marks)
        numbers = [positions[i]['number'] for i, _, _ in items]
        if (key in blocked or len(set(numbers)) != len(numbers)
                or expected != Counter({(m, standard) for _, m, standard in items})):
            continue
        for line, label, marks in groups:
            ids = [i for i, m, standard in items if (m, standard) in marks]
            groups_out.append((key, label, line, ids))
    return groups_out


def _pile_balance(groups, rows, schedule, cut):
    # Compare the entire installation scope without allocating plan days to individual marks.
    if not groups:
        return
    expected = {i for i, row in enumerate(rows) if (row.get('name') or '').casefold().startswith('вдавливание свай ')}
    codes = [line['code'] for line in schedule['lines']
             if (line.get('name') or '').casefold().startswith('вдавливание свай ')]
    if (Counter(i for _, _, _, ids in groups for i in ids) != Counter(expected)
            or Counter(line['code'] for _, _, line, _ in groups) != Counter(codes)):
        return
    plan, actual = Counter(), Counter()
    cells, sources, details = set(), set(), []
    for building, marks, line, ids in groups:
        daily = line['daily_plan']
        if (min(daily) != line.get('start') or max(daily) != line.get('finish')
                or not all(_day(d) and _day(d).isoformat() == d for d in daily)):
            return
        for date, qty in daily.items():
            if date <= cut:
                plan[date[:7]] += int(qty)
        numbers, quantity, fact = [], 0, 0
        for index in ids:
            row = rows[index]
            proof = row.get('physical_audit') or {}
            events = proof.get('accepted_events') or []
            if (proof.get('state') not in ('confirmed_quantity', 'confirmed_zero') or not events
                    or not _numeric(row.get('fact_quantity')) or row['fact_quantity'] < 0
                    or not _numeric(row.get('contract_quantity')) or row['contract_quantity'] <= 0
                    or row['contract_quantity'] % 1 or row.get('unit') != 'шт'):
                return
            net = 0
            for event in events:
                src = event.get('source') or {}
                ref = (src.get('file_sha256'), src.get('sheet'), src.get('quantity_cell'))
                value = event.get('work_quantity')
                begin, end = _day(event.get('start')), _day(event.get('end'))
                if (not all(ref) or ref in cells or not re.fullmatch(r"[a-f0-9]{64}", ref[0]) or not _numeric(value) or value % 1
                        or event.get('quantity_kind') != 'increment' or event.get('preliminary') is not False
                        or event.get('date_basis') != 'reported_period'
                        or event.get('physical_quantity_basis') != 'explicit_quantity'
                        or not begin or not end or begin > end or end.isoformat() > cut):
                    return
                cells.add(ref)
                sources.add(ref[:2])
                actual[end.isoformat()[:7]] += int(value)
                net += int(value)
            if net != row['fact_quantity']:
                return
            numbers.append(row['number'])
            quantity += int(row['contract_quantity'])
            fact += net
        details.append(dict(building=building, marks=marks, code=line['code'], numbers=', '.join(numbers),
                            quantity=quantity, scheduled=int(line['quantity']), fact=fact))
    if len(sources) != 1:
        return
    buildings = {}
    for group in details:
        totals = buildings.setdefault(group['building'], dict(
            building=group['building'], scheduled=0, quantity=0, fact=0, planned=0, differences=0))
        for key in ('scheduled', 'quantity', 'fact'):
            totals[key] += group[key]
        totals['differences'] += int(group['quantity'] != group['scheduled'])
    for building, _, line, _ in groups:
        buildings[building]['planned'] += sum(
            int(qty) for date, qty in line['daily_plan'].items() if date <= cut)
    return dict(groups=details, buildings=list(buildings.values()), scheduled=sum(g['scheduled'] for g in details),
                quantity=sum(g['quantity'] for g in details), fact=sum(actual.values()),
                planned=sum(plan.values()), cut=cut,
                months=[dict(month=m, plan=plan.get(m), fact=actual.get(m)) for m in sorted(plan.keys() | actual.keys())],
                note='Вдавливание без поставки и пробных свай. КС учтены по окончанию периода. '
                     'Прочерк означает отсутствие записи. Разница с планом не доказывает просрочку.')


def _base_weekly_schedule(card, estimate_sha, *, discovery=None):
    """Match two original annexes within the same base contract, without activating either."""
    state = card.get('gpr') or {}
    preview = state.get('preview') or {}
    pending = state.get('pending') or []
    source = preview.get('source') or {}
    schedule = preview.get('schedule') or {}
    contract = source.get('contract') or {}
    if (state.get('withdrawal_review') or state.get('withdrawal_sources') or (card.get('estimate_discoveries') or []) != ([discovery] if discovery else [])
            or schedule.get('relative_unit') != 'week' or schedule.get('calendar_basis') != 'relative'
            or state.get('schedule') or state.get('source') or preview.get('activation_hold')
            or len(pending) != 1 or pending[0].get('state') != 'pending_signed_confirmation'
            or pending[0].get('choice_required') or pending[0].get('source') != source
            or source != schedule.get('source_identity') or not contract.get('number') or not contract.get('date')
            or source.get('edition') != dict(contract, kind='contract')
            or schedule.get('calendar_state') != 'relative' or schedule.get('anchor') or schedule.get('repeats')):
        return {}
    for sha in {estimate_sha, source.get('sha256')}:
        docs = [x for x in card.get('documents') or [] if x.get('sha256') == sha and not x.get('removed_at')]
        if (not sha or len(docs) != 1 or docs[0].get('contract') != contract or docs[0].get('agreement')
                or sha == source['sha256'] and docs[0].get('schedule') != schedule):
            return {}
    lines = schedule.get('lines') or []
    if any(x.get('start') or x.get('finish') or x.get('relative_unit') != 'week' for x in lines):
        return {}
    return schedule


def _separate_weekly_reviews(card, estimate_sha, estimate, *, discovery=None):
    if estimate.get('scope') != 'full' or estimate.get('edition'):
        return {}
    schedule = _base_weekly_schedule(card, estimate_sha, discovery=discovery)
    if not schedule or schedule['source_identity']['sha256'] == estimate_sha:
        return {}
    positions = estimate.get('positions') or []
    counts = Counter(x.get('code') for x in schedule['lines'])
    numbers = Counter(x.get('number') for x in positions)
    facts = (card.get('fact') or {}).get('physical_source_rows') or []
    ks = {x.get('position'): x for x in facts}
    if not facts or len(ks) != len(facts) or len(positions) != len(facts):
        return {}
    result = {}
    for index, position in enumerate(positions):
        number = position.get('number')
        fact = ks.get(number)
        if (not number or not fact or fact.get('is_duplicate') or fact.get('is_group') or numbers[number] != 1
                or any(not position.get(k) or position[k] != fact.get(k) for k in ('name','unit'))
                or not _numeric(position.get('quantity')) or not _numeric(fact.get('plan_quantity'))
                or not math.isclose(position['quantity'], fact['plan_quantity'], rel_tol=0, abs_tol=1e-6)):
            continue
        review = _weekly_electrical_review(position, schedule, counts)
        if review and discovery:
            # Group titles alone cannot resolve a building or a separate section.
            line = next(x for x in schedule['lines'] if x.get('code') == review[1]['code'])
            if any(x.get('section') or x.get('building') or x.get('corpus')
                   for x in (position, fact, line, position.get('group') or {})):
                continue
        if review:
            result[index] = 'Предварительный ГПР из отдельного приложения. '+review[0]
    return result


def _pending_annex_notes(card):
    """Show original section bars beside a pending estimate, never as active dates."""
    from developaid_contract_estimate_discovery import visible_previews

    plan_data, fact, chart = (card.get(key) or {} for key in ('plan', 'fact', 'gpr'))
    cut = plan_data.get('cut')
    if (not cut or plan_data.get('editions') or fact.get('source') != 'ks6a' or fact.get('preliminary')
            or fact.get('cut') != cut or chart.get('cut') != cut or chart.get('read_observations')
            or len(card.get('estimate_discoveries') or []) != 1
            or any(d.get('estimates') or d.get('schedule_withdrawal') for d in card.get('documents') or [])):
        return {}
    previews = visible_previews(card)
    if len(previews) != 1 or len(previews[0].get('estimates') or []) != 1:
        return {}
    item = previews[0]
    estimate = item['estimates'][0]
    if (any(x.get('source_only_unknown') for x in estimate.get('structure') or [])
            or any(x.get('quantity_cut') != cut or (x.get('period_source_selection') or {}).get('state') == 'unknown'
                   for x in fact.get('physical_source_rows') or [])):
        return {}
    sha = item['source']['sha256']
    notes = _separate_weekly_reviews(card, sha, estimate, discovery=item)
    return {estimate['positions'][i]['number']: text for i, text in notes.items()}


def _platform_scope_review(position, schedule, positions):
    """Show installation and inspection separately from shaft handover and commissioning."""
    number = re.fullmatch(r'([1-9]\d*)\.1', position.get('number') or '')
    if (not number or position.get('unit') not in ('комплекс', 'комплект')
            or position.get('quantity') != 1
            or not (position.get('name') or '').startswith(
                'Устройством шахты из сэндвич панелей, монтаж, пуско-наладочных работ, '
                'полного технического освидетельствования платформы подъемной для МГН')
            or sum('платформы подъемной' in (p.get('name') or '').lower() for p in positions) != 1):
        return []
    group = number[1]
    unfit = schedule.get('unfit') or {}
    if not isinstance(unfit, dict) or any(not re.match(r'^\d+\.', k) or k.startswith(group + '.') for k in unfit):
        return []
    lines = schedule.get('lines') or []
    commissioning = 'Подписание акта ввода платформы в эксплуатацию и Акта о завершении работ'
    if sum('ввода платформы' in (l.get('name') or '').lower() for l in lines) != 1:
        return []
    result = []
    for suffix, title in (
            ('1', 'Подготовка и передача лифтовой шахты'),
            ('7', commissioning),
            ('5', 'Монтаж оборудования'),
            ('6', 'Выполнение пуско-наладочных работ, полного технического освидетельствования '
                  'инженерным центром из реестра Ростехнадзора')):
        code = group + '.' + suffix
        found = [l for l in lines if l.get('code') == code or l.get('printed') == code
                 or (l.get('parent') == group and l.get('name') == title)]
        if len(found) != 1:
            return []
        line = found[0]
        if (line.get('code') != code or line.get('printed', code) != code or line.get('parent') != group
                or line.get('name') != title or line.get('section') and 'платформ' not in line['section'].lower()):
            return []
        if suffix in ('1', '7'):
            continue
        if (not _day(line.get('start')) or not _day(line.get('finish')) or line['start'] > line['finish']
                or line.get('bar') != dict(start=line['start'], finish=line['finish'])
                or line.get('date_precision') != 'chart_marks' or line.get('corrected')
                or (line.get('segments') and line['segments'] != [line.get('bar')])):
            return []
        result.append(dict(code=code, name=title, start=line['start'], finish=line['finish'],
                           share=None, status='scope_review', platform_review=True))
    return result


def _lift_scope_review(position, schedule):
    """Show distinct installation milestones without allocating a composite price."""
    number = re.fullmatch(r'(\d+)(?:\.1)?', position.get('number') or '')
    lift = re.match(r'Монтаж, пуско-наладочных работ, полного технического освидетельствования и '
                    r'получение декларации соответствия пассажирского лифта (\(Л(\d+)\.\d+\) в Корпусе \2):',
                    position.get('name') or '')
    if not number or not lift or position.get('unit') not in ('комплекс', 'комплект'):
        return []
    group, label = number[1], lift[1]
    # An unrelated repeated row must not hide valid bars in other sections.
    unfit = schedule.get('unfit') or {}
    if not isinstance(unfit, dict) or any(not re.match(r'^\d+\.', key) for key in unfit):
        return []
    result = []
    lines = schedule.get('lines') or []
    conflicts = {key for key in unfit if key.startswith(group + '.')}
    partial = position['number'] == group
    if partial:
        # A bare group number is usable for review only when the duplicate
        # installation code is explicit and the other milestones name this lift.
        install = group + '.5'
        repeat = install + ', повтор'
        duplicates = [l for l in lines if l.get('printed', l.get('code')) == install]
        if (conflicts != {repeat} or len(duplicates) != 2
                or not any(l.get('code') == repeat and l.get('parent') == group
                           and (l.get('name') or '').startswith('Монтаж оборудования ')
                           and not any(l.get(k) for k in ('start','finish','bar','segments')) for l in duplicates)
                or not any(l.get('code') == install and l.get('parent') == group
                           and (l.get('name') or '').endswith('лифт ' + label) for l in duplicates)):
            return []
    elif conflicts:
        return []
    for suffix, prefix in (
            ('5', r'Сборка каркаса кабины в шахте, монтаж направля?ющих противовесов лифт'),
            ('6.1', r'Пуск лифта в режиме "Ревизия"\s*лифт'),
            ('6.2', 'Выполнение пуско-наладочных работ лифта'),
            ('7', 'Выполнение полного технического освидетельствования и получение декларации соответствия лифта')):
        if partial and suffix == '5':
            continue
        code = group + '.' + suffix
        targets = [x for x in lines if x.get('code') == code or x.get('printed') == code
                   or re.fullmatch(prefix + ' ' + re.escape(label), x.get('name') or '')]
        if len(targets) != 1:
            return []
        line = targets[0]
        if (line.get('code') != code or line.get('printed', code) != code
                or not re.fullmatch(prefix + ' ' + re.escape(label), line.get('name') or '')
                or line.get('section') and line['section'] != f'{group}. Монтаж пассажирского лифта {label}:'
                or not _day(line.get('start')) or not _day(line.get('finish')) or line['start'] > line['finish']
                or line.get('bar') != {'start': line['start'], 'finish': line['finish']}
                or line.get('corrected') or (line.get('segments') and line['segments'] != [line.get('bar')])):
            return []
        if (line.get('date_precision') != 'chart_marks'
                        or line.get('parent') != (group + '.6' if suffix.startswith('6.') else group)):
            return []
        result.append(dict(code=code, share=None, status='scope_review', name=line['name'],
                           start=line['start'], finish=line['finish'], lift=label,
                           **({'installation_conflict': group + '.5'} if partial else {})))
    return result


def _operation_question(position, steps, schedule):
    number = position['number']
    first = steps[0]
    if first.get('platform_review'):
        return (f"ГПР {number} — подготовка и передача шахты. Когда по плану строят саму шахту "
                "из сэндвич-панелей? Укажите начало и окончание. Как распределить 100% позиции "
                f"РДС {number} между устройством шахты, монтажом и пусконаладкой с освидетельствованием?")
    conflict = first.get('installation_conflict')
    if conflict:
        line = next(x for x in schedule['lines'] if x.get('code') == conflict)
        start, finish = _day(line.get('start')), _day(line.get('finish'))
        period = ''
        if (start and finish and start <= finish and not line.get('corrected')
                and line.get('date_precision') == 'chart_marks'
                and line.get('bar') == dict(start=line['start'], finish=line['finish'])
                and line.get('segments') in (None, [], [line['bar']])
                and line['name'].startswith('Сборка каркаса кабины в шахте,')):
            period = f" Для сборки каркаса указано {start:%d.%m.%Y}–{finish:%d.%m.%Y}."
        return (f"Лифт {first['lift']}. В ГПР две строки {conflict}.{period} "
                "Когда по плану начинается и заканчивается монтаж оборудования целиком? "
                "Укажите даты или пункт исправленного графика.")
    codes = ', '.join(op['code'] for op in steps)
    return (f"Как распределить 100% позиции РДС {number} по операциям ГПР {codes}? "
            "Укажите долю каждой операции в процентах.")


def _duct_review(position, schedule, preview):
    """Show both occupied intervals without inferring the route of a duct."""
    section = re.fullmatch(r'Раздел (\d+)\. Монтаж системы вентиляции и противодымной защиты\. Корпус (\d+)',
                           position.get('section') or '')
    if (not section or not (position.get('name') or '').startswith('Воздуховоды из оцинкованной стали ')
            or position.get('unit') != 'пог. м' or schedule.get('unfit') or schedule.get('repeats')
            or not re.fullmatch(section[1] + r'\.\d+\.\d+', position.get('number') or '')):
        return []
    parent, building = section.groups()
    title = f'{parent}. Монтаж систем вентиляции и противодымной защиты в Корпусе {building}:'
    result = []
    lines = schedule.get('lines') or []
    for route in ('вертикали', 'кровля'):
        name = f'Прокладка воздуховодов в изоляции ({route})'
        found = [x for x in lines if x.get('parent') == parent and x.get('name') == name]
        if len(found) != 1:
            return []
        line = found[0]
        code = line['code']
        if (not re.fullmatch(parent + r'\.\d+', code) or line.get('printed', code) != code
                or sum(x.get('printed', x.get('code')) == code for x in lines) != 1
                or line.get('corrected') or not _day(line.get('start')) or not _day(line.get('finish'))
                or line['start'] > line['finish'] or (line.get('segments') and line['segments'] != [line.get('bar')])
                or line.get('bar') != {'start':line['start'], 'finish':line['finish']}):
            return []
        if not line.get('section'):
            # Older reads lack headings. Use only a heading from the same PDF
            # when the active row, page and both dates agree independently.
            matches = [x for x in preview if x.get('code') == code]
            if (not line.get('page') or len(matches) != 1 or matches[0].get('section') != title
                    or any(matches[0].get(k) != line.get(k) for k in ('name','parent','page','start','finish','bar'))):
                return []
        elif line['section'] != title:
            return []
        result.append(dict(code=code, name=name, start=line['start'], finish=line['finish'],
                           share=None, status='scope_review', duct_route=route))
    return result


def _balance_unit(value, unit):
    if unit != 'смен':
        return 'шт.' if unit == 'шт' else unit
    if value % 1:
        return 'смены'
    if 11 <= value % 100 <= 14:
        return 'смен'
    if value % 10 == 1:
        return 'смена'
    return 'смены' if 2 <= value % 10 <= 4 else 'смен'


def _unlinked_quantity(row, cut):
    """Uncredited quantities in the current full RDS, never a site inspection or a due date."""
    audit = row.get('physical_audit') or {}
    binding = audit.get('gpr_binding') or {}
    total, credited = row.get('contract_quantity'), row.get('fact_quantity')
    if (row.get('start') or row.get('finish')
            or row.get('unit') not in ('шт', 'шт.', 'м', 'пог. м', 'м2', 'м²', 'м3', 'м³', 'т', 'смен')
            or not all(_numeric(q) for q in (total, credited))
            or not 0 < credited < total or audit.get('cut') != cut
            or audit.get('state') != 'confirmed_quantity' or audit.get('conversion') != '1:1'
            or audit.get('rds_quantity') != total or audit.get('rds_unit') != row['unit']
            or audit.get('accepted_work_quantity') != credited or audit.get('accounted_work_quantity') != credited
            or audit.get('rds_position') != [row['estimate'], row['index']]
            or not row.get('number') or audit.get('rds_number') != row['number']
            or not row.get('source_sha256') or audit.get('estimate_sha256') != row['source_sha256']
            or binding.get('status') != 'review' or binding.get('lines') or binding.get('carry')
            or binding.get('fix') or binding.get('chosen')):
        return None
    planned, actual = Decimal(str(total)), Decimal(str(credited))
    if row['unit'] in ('шт', 'шт.'):
        if not all(float(q).is_integer() for q in (total, credited)):
            return None
        return int(planned - actual)
    # Match the comparison screen's three decimal places without rounding away small balances.
    if any(q.normalize().as_tuple().exponent < -3 for q in (planned, actual)):
        return None
    return float(planned - actual)


def _duct_questions(rows, candidates, cut):
    """Group only accepted, unsplit KS quantities. Never infer a route from an act date."""
    counts = Counter(row['number'] for row in rows)
    groups = {}
    for row in rows:
        number = row['number']
        if counts[number] != 1 or number not in candidates:
            continue
        audit = row.get('physical_audit') or {}
        quantity = row.get('fact_quantity')
        if (row.get('start') or row.get('finish') or row.get('unit') != 'пог. м'
                or not _numeric(quantity) or quantity <= 0 or audit.get('cut') != cut
                or audit.get('state') != 'confirmed_quantity'
                or audit.get('accepted_work_quantity') != quantity
                or audit.get('accounted_work_quantity') != quantity):
            continue
        building, routes = candidates[number]
        key = (building, tuple((r['code'], r['start'], r['finish']) for r in routes))
        group = groups.setdefault(key, dict(building=building, routes=routes, positions=[]))
        group['positions'].append(dict(number=number, quantity=quantity, name=row['name']))
    for group in groups.values():
        group['quantity'] = math.fsum(p['quantity'] for p in group['positions'])
    return list(groups.values())


def _weekly_electrical_review(position, schedule, counts):
    """Compare printed scope and bar only. Never allocate a group plan to its members."""
    if schedule.get('calendar_basis') != 'relative' or schedule.get('relative_unit') != 'week':
        return None

    def title(value):
        text = ' '.join((value or '').lower().split())
        text = re.sub(r'(?<=\d) +кв\b', 'кв', text)
        return text.replace('монтаж кабельных линий ', 'монтаж кл ')

    group = title((position.get('group') or {}).get('name'))
    if group == 'монтаж электрооборудования':
        # Match installation itself, never ancillary foundations, fencing or grounding.
        work = title(position.get('name'))
        model = re.fullmatch(r'монтаж (ктпн-(\d+)-\d+/\d+,\d+|крун-\d+кв)(?: (\d+) ква с силовым трансформатором)?', work)
        assembly = re.fullmatch(r'монтаж сборок (шв|ивру)-(?:р-)?\d+(?:…\d+)?(?: \([^()]+\)| распределительные)* с заземлением', work)
        if model and (not model[3] or model[2] == model[3]):
            prefix, token = 'монтаж оборудования ', model[1]
        elif assembly:
            prefix, token = 'монтаж сборок ', assembly[1]
        else:
            return None
        names = set()
        for candidate in schedule.get('lines') or []:
            text = title(candidate.get('name'))
            if text.startswith(prefix):
                members = re.split(r', +| и ', text[len(prefix):])
                if members.count(token) == 1:
                    names.add(text)
    elif group in {'монтаж кл 6кв', 'монтаж кл 0,4кв', 'разработка траншеи под кл 6кв/0,4кв',
                   'пуско-наладочные работы'}:
        names = {group}
    else:
        return None
    matches = [line for line in schedule.get('lines') or [] if title(line.get('name')) in names]
    if len(matches) != 1:
        return None
    return _weekly_span_review(matches[0], schedule, counts)


def _weekly_span_review(line, schedule, counts):
    spans = line.get('relative_segments') or []
    code = line.get('code')
    duration = line.get('duration_printed')
    if (not code or line.get('corrected') or counts[code] != 1 or len(spans) != 1 or line.get('parent')
            or not _numeric(duration) or not 0 < duration < 1000):
        return None
    begin, end = (spans[0].get(k) for k in ('start_offset', 'end_offset'))
    if not all(_numeric(v) for v in (begin, end)) or not 0 <= begin < end:
        return None
    first, last = math.floor(begin/7)+1, math.ceil(end/7)
    if last > len(schedule.get('columns') or []):
        return None
    tail = ' (последняя неделя закрашена частично)' if end % 7 else ''
    conflict = ' Длительность и полоса расходятся.' if abs(end-begin-duration*7) > .5 else ''
    note = (f"Для сверки с ГПР № {code} «{line['name']}». По графе длительности — {duration:g} нед. "
            f"Полоса охватывает недели {first}–{last}{tail}.{conflict} "
            "Срок отдельной позиции и распределение объёма не подтверждены.")
    section = dict(code=code, title=line['name'], first=first, last=last, page=line.get('page'),
                   unit='week', duration=duration, partial=bool(end % 7), conflict=bool(conflict))
    return note, section


def _completion_differences(card, rows, cut):
    """A final act is a review reference, never a quantity, date or status override."""
    control = card.get('control') or {}
    act = control.get('completion_review') or {}
    fact = card.get('fact') or {}
    if (not act or control.get('termination') or control.get('performed_positions')
            or fact.get('source') != 'ks6a' or fact.get('cut') != cut or fact.get('preliminary') or fact.get('note')
            or not _day(act.get('date')) or not _day(act.get('approved')) or not act['date'] <= act['approved'] <= cut
            or not act.get('note') or not act.get('source')
            or len([d for d in card.get('documents') or [] if d.get('sha256') == act['source']
                    and not d.get('removed_at')]) != 1):
        return None
    differences = []
    for row in rows:
        q, done = row.get('contract_quantity'), row.get('fact_quantity')
        if not _numeric(q) or q <= 0 or not row.get('unit'):
            return None
        if done is None:
            reason = 'Нет подтверждённого объёма по периодам'
        elif not _numeric(done):
            return None
        elif math.isclose(q, done, abs_tol=1e-6, rel_tol=0):
            continue
        else:
            reason = 'В КС меньше' if done < q else 'В КС больше'
        differences.append(dict(number=row['number'], name=row['name'], unit=row['unit'],
                                quantity=q, completed=done, reason=reason))
    if not differences:
        return None
    return dict(source=act['source'], note=act['note'], rows=differences,
                unknown=sum(r['completed'] is None for r in differences))


def _earlier_chart_notice(card, current, document, cut):
    """Explain a retained base preview alongside an amended remaining-work estimate."""
    state = card.get('gpr') or {}
    preview = state.get('preview') or {}
    source = preview.get('source') or {}
    schedule = preview.get('schedule') or {}
    contract = source.get('contract') or {}
    edition = document.get('agreement') or {}
    pending = state.get('pending') or []
    estimates = document.get('estimates') or []
    if (current.get('schedule_sha256') or current.get('estimate_composition') or document.get('schedule_withdrawal')
            or state.get('source') or state.get('schedule') or state.get('withdrawal_sources')
            or state.get('withdrawal_review') or state.get('read_observations') or preview.get('activation_hold')
            or len(pending) != 1 or pending[0].get('source') != source or pending[0].get('choice_required')
            or pending[0].get('state') != 'pending_signed_confirmation'
            or not source.get('sha256') or source != schedule.get('source_identity')
            or not contract.get('number') or document.get('contract') != contract
            or source.get('edition') != dict(contract, kind='contract')
            or not edition.get('number') or not _day(edition.get('date')) or not _day(contract.get('date'))
            or not contract['date'] < edition['date'] == current.get('date') <= cut
            or current.get('estimate_sha256') != document.get('sha256') or not document.get('sha256')
            or len(estimates) != 1 or estimates[0].get('scope') != 'remaining' or estimates[0].get('edition') != edition
            or not estimates[0].get('positions') or not schedule.get('lines')):
        return None
    docs = [d for d in card.get('documents') or [] if d.get('sha256') == source['sha256'] and not d.get('removed_at')]
    if (len(docs) != 1 or docs[0].get('agreement') or docs[0].get('contract') != contract
            or docs[0].get('schedule') != schedule):
        return None
    return (f"ГПР из договора от {_day(contract['date']):%d.%m.%Y} доступен для сверки. "
            f"РДС на завершение работ обновлена по ДС № {edition['number']} от {_day(edition['date']):%d.%m.%Y}. "
            "График для этих работ не выбран. Сверьте состав и сроки с приложениями к ДС.")


def _statement_cells(row, start, cut, matches):
    """Require one complete, dated and traceable set of work cells."""
    if len(matches) != 1:
        return None
    item, = matches
    ref = item.get('source') or {}
    if (item.get('position') != row['number'] or item.get('name') != row['name']
            or item.get('unit') != row['unit'] or item.get('quantity_cut') != cut
            or item.get('is_duplicate') or item.get('is_group') or item.get('undated_periods')
            or item.get('future_periods_excluded') or item.get('period_year') is not None
            or not _day(item.get('snapshot_date')) or item['snapshot_date'] != ref.get('source_date')
            or not start.isoformat() <= item['snapshot_date'] <= cut
            or not ref.get('sheet') or not ref.get('snapshot_id') or type(ref.get('row')) is not int or ref['row'] <= 0
            or not re.fullmatch('[0-9a-f]{64}', str(ref.get('file_sha256')))
            or not _numeric(item.get('completed_quantity'))):
        return None
    events, cells, previous = [], set(), None
    for p in item.get('periods') or []:
        begin, end = _day(p.get('date_start')), _day(p.get('date_end'))
        src = p.get('source') or {}
        cell = src.get('quantity_cell')
        if (not begin or not end or begin > end or previous and begin <= previous or end > _day(cut)
                or any(src.get(k) != ref[k] for k in ('sheet','file_sha256','snapshot_id','row','source_date'))
                or not isinstance(cell, str) or not re.fullmatch(r'[A-Z]{1,3}'+str(ref['row']), cell) or cell in cells
                or p.get('material_quantity') is not None):
            return None
        previous = end
        cells.add(cell)
        q = p.get('quantity')
        if q is None:
            continue
        if not _numeric(q) or q <= 0:
            return None
        events.append((q, end, cell))
    return events


def _remaining_period_note(row, fact, estimate, start, cut, matches):
    """Explain a cumulative total without assigning earlier work to the remaining scope."""
    audit = row.get('physical_audit') or {}
    if (estimate.get('scope') != 'remaining' or fact.get('source') != 'ks6a'
            or fact.get('cut') != cut or fact.get('preliminary') or fact.get('note')
            or row.get('ks_reporting') or not all(row.get(k) for k in ('number','name','unit'))
            or audit.get('state') not in ('confirmed_quantity', 'known_source_value_unaccepted')):
        return None
    events = _statement_cells(row, start, cut, matches)
    if not events:
        return None
    item, = matches
    total = item['completed_quantity']
    if (item.get('reported_completed_quantity') not in (None, total)
            or not math.isclose(math.fsum(q for q, _, _ in events), total, abs_tol=1e-6, rel_tol=0)):
        return None
    earlier = [(q, cell) for q, end, cell in events if end < start]
    current = [(q, end.isoformat(), cell) for q, end, cell in events if end >= start]
    if not earlier:
        return None
    accepted = [(e.get('work_quantity'), e.get('end'), (e.get('source') or {}).get('quantity_cell'))
                for e in audit.get('accepted_events') or []]
    if accepted != current:
        return None
    quantity = row.get('fact_quantity')
    if current:
        if (audit['state'] != 'confirmed_quantity' or not _numeric(quantity)
                or not math.isclose(math.fsum(q for q, _, _ in current), quantity, abs_tol=1e-6, rel_tol=0)):
            return None
    elif quantity is not None or audit['state'] != 'known_source_value_unaccepted':
        return None

    def show(value):
        return f"{value:.6f}".rstrip('0').rstrip('.').replace('.', ',') + ' ' + row['unit']

    before = math.fsum(q for q, _ in earlier)
    cells = ', '.join(cell for _, cell in earlier)
    detail = (f"В КС-6а всего {show(total)}. Из них {show(before)} за периоды, завершённые до "
              f"{start:%d.%m.%Y} (лист «{item['source']['sheet']}», {cells}). "
              "Эти объёмы исключены из расчёта по РДС на остаток.")
    return detail + (f" По остатку учтено {show(quantity)}." if current else
                     " Выполнение по остатку не подтверждено.")


def _prior_period_review(row, fact, estimate, start, cut, matches):
    """One matching historical cell is evidence for review only, never current completion."""
    if (not start or estimate.get('scope') != 'remaining' or (estimate.get('edition') or {}).get('date') != start.isoformat()
            or fact.get('source') != 'ks6a' or fact.get('cut') != cut or fact.get('preliminary') or fact.get('note')
            or row.get('fact_quantity') is not None or row.get('ks_reporting')
            or (row.get('physical_audit') or {}).get('state') != 'known_source_value_unaccepted'
            or not row.get('number') or not row.get('unit') or not row.get('name')
            or not _numeric(row.get('contract_quantity')) or row['contract_quantity'] <= 0):
        return None
    events = _statement_cells(row, start, cut, matches)
    if not events or events[-1][1] >= start:
        return None
    item, = matches
    ref = item['source']
    if item['completed_quantity'] != item.get('plan_quantity'):
        return None
    if (events[-1][0] != row['contract_quantity']
            or not math.isclose(math.fsum(x[0] for x in events), item['completed_quantity'], abs_tol=1e-6, rel_tol=0)
            or sum(x[0] == row['contract_quantity'] for x in events) != 1):
        return None
    q, end, cell = events[-1]
    quantity = format(q, ',').replace(',', ' ').replace('.', ',')
    return (f"КС-6а до новой РДС · {quantity} {row['unit']} за период по {end:%d.%m.%Y} "
            f"(лист «{ref['sheet']}», {cell}). Объём совпадает с позицией РДС от {start:%d.%m.%Y}. "
            "Проверьте, входит ли он в эту редакцию. В расчёт выполнения по ней не включён.")


def _pending_weekly_review(card):
    """Compare one embedded amendment with its statement. Never produce active links."""
    state, fact = card.get('gpr') or {}, card.get('fact') or {}
    cut = (card.get('plan') or {}).get('cut')
    if (not cut or fact.get('source') != 'ks6a' or fact.get('preliminary') or fact.get('cut') != cut
            or state.get('withdrawal_sources') or state.get('withdrawal_review')):
        return []
    observations = state.get('read_observations') or []
    eligible = [o for o in observations if (o.get('candidate', {}).get('schedule') or {}).get('relative_unit') == 'week']
    if len(eligible) != 1:
        return []
    obs, = eligible
    sha = obs.get('source_pdf_sha256')
    candidates = [x for x in card.get('estimate_discoveries') or [] if x.get('source', {}).get('sha256') == sha]
    if (not sha or obs.get('source', {}).get('sha256') != sha or len(candidates) != 1
            or obs.get('state') != 'pending_source_review' or candidates[0].get('state') != 'pending'
            or any(o.get('financial_adoption') is not False or o.get('excluded_from_active_calculation') is not True
                   for o in (obs, candidates[0]))):
        return []
    estimates = candidates[0].get('estimates') or []
    source = obs['candidate']
    schedule = source['schedule']
    docs = [d for d in card.get('documents') or [] if d.get('sha256') == sha and not d.get('removed_at')]
    if (len(docs) != 1 or not source.get('contract') or docs[0].get('contract') != source['contract']
            or docs[0].get('agreement') != source.get('agreement') or docs[0].get('schedule')
            or docs[0].get('estimates') or docs[0].get('schedule_withdrawal')):
        return []
    if (len(estimates) != 1 or estimates[0].get('scope') != 'full' or not source.get('agreement')
            or estimates[0].get('edition') != source['agreement'] or schedule.get('calendar_basis') != 'relative'
            or schedule.get('anchor') or schedule.get('repeats')):
        return []
    positions = estimates[0].get('positions') or []
    facts = fact.get('physical_source_rows') or []
    ks = {x.get('position'): x for x in facts}
    if (not positions or len(positions) != len(facts) or len(ks) != len(facts)
            or len({p.get('number') for p in positions}) != len(positions)):
        return []

    def title(row):
        return re.sub(r'(?<=\d) +мм\b', 'мм', ' '.join((row.get('name') or '').casefold().split()).replace('( ', '('))

    lines = schedule.get('lines') or []
    codes = Counter(l.get('code') for l in lines)
    names = Counter(title(l) for l in lines)
    requested = Counter(title(p) for p in positions)
    unique = {title(l): i for i, l in enumerate(lines) if names[title(l)] == requested[title(l)] == 1}
    reviews = [_weekly_span_review(l, schedule, codes) if l.get('page') and l.get('relative_unit') == 'week'
               and not l.get('start') and not l.get('finish') else None for l in lines]
    reference = state.get('weekly_material_reference') or {}
    start = _day(reference.get('day'))
    if (not start or not source['agreement'].get('number') or not reference.get('page')
            or reference.get('sha256') != sha or schedule.get('pages') != [reference.get('page')]
            or state.get('cut') != cut or not _day(cut) or start > _day(cut)
            or not _day(source['agreement'].get('date')) or _day(source['agreement']['date']) > _day(cut)
            or not _day(source['contract'].get('date')) or start < _day(source['contract']['date'])
            or any(line.get('page') != reference.get('page') for line in lines)):
        start = None
    rows = []
    for i, pos in enumerate(positions):
        number, key = pos.get('number'), title(pos)
        f = ks.get(number)
        if (not number or not key or not f or f.get('is_duplicate') or f.get('is_group') or key != title(f)
                or not pos.get('unit') or pos['unit'] != f.get('unit') or not _numeric(pos.get('quantity'))
                or not _numeric(f.get('plan_quantity')) or pos['quantity'] != f['plan_quantity']
                or not f.get('snapshot_date') or f['snapshot_date'] > cut):
            return []
        j = unique.get(key)
        note = 'Совпало название работы.'
        if (j is None and names[key] == requested[key] == 2 and i+1 < len(positions)
                and re.fullmatch(r'устройство песчаного основания t=\d+мм под укладку дорожных плит', key)
                and pos['unit'] == 'м2' and (pos.get('group') or {}).get('number')):
            slab = positions[i+1]
            k = unique.get(title(slab))
            if (k and slab.get('number') and slab.get('group') == pos['group'] and re.match(r'укладка дорожных плит (паг-|пдп )', title(slab))
                    and title(lines[k-1]) == key and lines[k-1].get('page') == lines[k].get('page')
                    and lines[k-1].get('relative_segments') == lines[k].get('relative_segments')
                    and reviews[k] and not reviews[k][1]['conflict']):
                j = k-1
                note = f"Проверьте по следующей позиции {slab['number']}. У плит и основания совпадают недели."
        part = reviews[j][1] if j is not None and reviews[j] else None
        if part and any(x.get('section') or x.get('building') or x.get('corpus')
                        for x in (pos, f, lines[j], pos.get('group') or {})):
            part = None
        if not part:
            note = 'Нет однозначного совпадения с ГПР. Сверьте описание работы.'
        elif part['conflict']:
            note = f"Указано {part['duration']:g} нед. Длительность расходится с полосой ГПР."
        if start and part:
            basis = (f"ДС № {source['agreement']['number']}, стр. {reference['page']}. "
                     f"Передача материала по ГПР {start:%d.%m.%Y}. ")
            if not part['conflict'] and not part['partial'] and part['last'] <= 520:
                span = lines[j]['relative_segments'][0]
                if span['start_offset'] % 7 == 0 and start.year < 9990:
                    first = start + dt.timedelta(days=span['start_offset'])
                    last = start + dt.timedelta(days=span['end_offset']-1)
                    basis += f"По полосе {first:%d.%m.%Y}–{last:%d.%m.%Y}. "
            note = basis + note
        value = f.get('completed_quantity')
        rows.append(dict(number=number, work=pos['name'], unit=pos['unit'], quantity=pos['quantity'],
                         completed=value if _numeric(value) else None, snapshot=f['snapshot_date'],
                         code=part['code'] if part else None, weeks=f"{part['first']}–{part['last']}" if part else None,
                         note=note, filename=obs['source'].get('filename')))
    if start and any(row['code'] for row in rows):
        rows[0]['start_notice'] = (
            f"В ГПР по ДС № {source['agreement']['number']} на стр. {reference['page']} начало "
            f"{start:%d.%m.%Y} связано с передачей материала. Сроки по полосам ориентировочные. "
            "Условия других редакций к этим строкам не применены.")
    return rows


def _later_scan_notice(listed, document, cut):
    """Unread tables only justify a review, never a change to the effective plan."""
    contract = document.get('contract') or {}
    agreement = document.get('agreement') or {}
    base = _day(agreement.get('date') if agreement else contract.get('date'))
    limitation = listed.get('scan_table_limitation') or {}
    if (not base or not contract.get('number') or not _day(contract.get('date'))
            or limitation.get('code') != 'TABLES_NOT_READ'):
        return
    unread = {s['sha256'] for s in limitation.get('sources') or [] if s.get('sha256')}
    candidates = []
    for item in listed.get('documents') or []:
        scan = item.get('scan') or {}
        amendment = item.get('agreement') or {}
        day = _day(amendment.get('date'))
        if (item.get('sha256') in unread and item.get('contract') == contract
                and not item.get('removed_at') and not item.get('estimates')
                and scan.get('card_number_found') and scan.get('kind') in (None, 'agreement')
                and day and base < day <= cut):
            candidates.append((day, str(amendment.get('number') or '')))
    if candidates:
        day, number = max(candidates)
        source = 'ДС №' + str(agreement['number']) if agreement.get('number') else (
            'ДС' if agreement else 'договора')
        label = 'ДС №' + number if number else 'ДС'
        return (f'Показана РДС из {source} от {base:%d.%m.%Y}. '
                f'В скане {label} от {day:%d.%m.%Y} таблицы не прочитаны. Проверьте, изменились ли объёмы.')


def _calendar_description(text):
    # Allow wrapping at a hyphen and punctuation after a dimension, never strip signs.
    return re.sub(r'(?<=мм)\.(?= )', '', re.sub(r'(?<=[а-яА-Яa-zA-Z0-9]-) +', '', text or '')).strip()


def _pending_calendar_notes(card, document, current, *, windows=None):
    """Offer source checks only. A newly read attachment never supplies active plan dates."""
    state = card.get('gpr') or {}
    pending = state.get('read_observations') or []
    if (len(pending) != 1 or current.get('schedule_sha256') or current.get('start')
            or current.get('estimate_composition') or current.get('estimate_sha256') != document.get('sha256')
            or len(document.get('estimates') or []) != 1
            or any(state.get(k) for k in ('history','pending','source','preview','schedule','withdrawal_review'))
            or any(d.get('schedule_withdrawal') or d.get('agreement') or d.get('schedule')
                   for d in card.get('documents') or [])):
        return {}
    import developaid_contract_gpr as gpr
    import developaid_contract_schedule_links as links
    try:
        observation, = gpr.visible_read_observations(card)
    except (ValueError, KeyError, TypeError, gpr.ReadObservationProblem):
        return {}
    candidate = observation.get('candidate') or {}
    contract = document.get('contract') or {}
    sources = [d for d in card['documents'] if d.get('sha256') == observation.get('source_pdf_sha256')]
    estimate, = document['estimates']
    schedule = candidate.get('schedule') or {}
    if (len(sources) != 1 or sources[0].get('sha256') == document.get('sha256')
            or sources[0].get('removed_at') or not contract.get('number') or not contract.get('date')
            or sources[0].get('contract') != contract or candidate.get('contract') != contract
            or candidate.get('agreement') or estimate.get('scope') != 'full' or estimate.get('edition')
            or observation.get('candidate_state') != 'recognized'
            or observation.get('state') != 'pending_source_review'
            or observation.get('excluded_from_active_calculation') is not True
            or observation.get('financial_adoption') is not False
            or not schedule.get('lines') or schedule.get('corrections') or schedule.get('repeats')
            or schedule.get('warnings') or schedule.get('calendar_basis')):
        return {}
    lines, sections = {}, {}
    section = None
    for line in schedule['lines']:
        code = line.get('code')
        if not code or not line.get('name'):
            return {}
        if '.' not in code:
            section = line['name']
        lines[code] = line
        sections[code] = section
    positions = estimate.get('positions') or []
    if len(lines) != len(schedule['lines']) or len({p['number'] for p in positions}) != len(positions):
        return {}
    parents = {code.rpartition('.')[0] for code in lines}
    for item in positions:
        parents.add(item['number'].rpartition('.')[0])
    notes = {}
    for link in links.propose(estimate, schedule)['positions']:
        index = link['index']
        position = positions[index]
        line = lines.get(position['number'])
        group = position.get('group') or {}
        if (not line or not line.get('unit') or not position.get('unit')
                or position.get('is_group') or position.get('group_row') or line.get('is_group')
                or position.get('kind') in {'group', 'heading', 'section'}
                or position['number'] in parents or not line.get('parent')
                or position['number'].rpartition('.')[0] != line['parent']
                or not position.get('section') or sections[position['number']] != position['section']
                or group and (group.get('number') != line.get('parent')
                              or group.get('name') != lines.get(line.get('parent'), {}).get('name'))
                or not line.get('page')
                or line['unit'] != position['unit'] and not _printed_unit_pair(line['unit'], position['unit'])
                or not _numeric(position.get('quantity')) or line.get('quantity') != position['quantity']
                or line.get('corrected') or line.get('segments')
                or line.get('dates_from') != {'start':'cells', 'finish':'cells'}):
            continue
        start, finish = _day(line.get('start')), _day(line.get('finish'))
        if not start or not finish or finish < start:
            continue
        name, chart_name = map(_calendar_description, (position.get('name'), line['name']))
        if (link.get('kit_review') and link.get('reason') and chart_name
                and name.startswith(chart_name) and re.match(r'\s+[-–—]\s+', name[len(chart_name):])):
            notes[index] = ('ГПР на проверке. ' + link['reason'], 'kit_review')
        elif (link.get('status') == 'proposed' and len(link['lines']) == 1
                and name and name == chart_name
                and link['lines'][0]['code'] == line['code'] and link['lines'][0]['share'] == 1):
            if windows is not None:
                windows[index] = dict(start=start.isoformat(), finish=finish.isoformat(), page=line['page'])
            notes[index] = (f"ГПР на проверке. Строка {line['code']}, стр. {line['page']}, "
                            f"{start:%d.%m.%Y}–{finish:%d.%m.%Y}. Срок не включён в расчёт.",
                            'calendar_review')
    return notes


def _act_volume_review(listed, current, document, cut):
    """Read-only quantities per active act. Never substitute them for a blocked source."""
    from developaid_contract_fact import from_acts, _combined_act_match, _code
    fact = listed.get('fact') or {}
    performed = listed.get('performed') or {}
    evidence = performed.get('evidence') or {}
    if (fact.get('source') or not fact.get('source_incomplete') or not fact.get('note')
            or fact.get('cut') != cut or performed.get('cut') != cut
            or not evidence or evidence != fact.get('act_evidence') or performed.get('preliminary')
            or evidence.get('unread_count') != 0 or performed.get('excluded')
            or current.get('estimate_composition') or current.get('estimate_sha256') != document.get('sha256')
            or not current.get('date')):
        return None
    acts = {}
    for a in evidence.get('acts') or []:
        sha = a.get('sha256')
        if (not sha or sha in acts or not a.get('number') or not a.get('start') or not a.get('finish')
                or a.get('preliminary') or a.get('warnings') or a.get('unread_positions')
                or not current['date'] <= a['start'] <= a['finish'] <= cut):
            return None
        acts[sha] = dict(number=a['number'], start=a['start'], finish=a['finish'], items=[])
    if not acts or len(acts) != evidence.get('count'):
        return None
    by_number = {}
    for e, estimate in enumerate(document['estimates']):
        if estimate.get('scope') != 'accepted':
            for i, position in enumerate(estimate.get('positions') or []):
                by_number.setdefault(_code(position.get('number')), []).append((e, i))
    sources = set()
    for entry in from_acts(performed):
        source = entry.get('source') or {}
        sha = source.get('sha256')
        act = acts.get(sha)
        cell = (source.get('cells') or {}).get('quantity')
        if (not act or not source.get('current_act_group') or not source.get('sheet')
                or not isinstance(cell, str) or not re.fullmatch(r'[A-Z]+[1-9][0-9]*', cell)
                or re.search(r'[0-9]+$', cell).group() != str(source.get('row'))
                or source.get('file_sha256') != sha or source.get('uncached_formulas')
                or entry.get('start') != act['start'] or entry.get('end') != act['finish']):
            return None
        group = re.fullmatch(r'([A-Z]+)([1-9][0-9]{0,6})', str(source['current_act_group']))
        if (not group or cell != group[1] + str(source['row'])
                or (source.get('headers') or {}).get('quantity') != [group[1]+str(int(group[2])+1)]
                or int(group[2])+1 >= int(source['row'])):
            return None
        locator = (sha, source['sheet'], cell)
        if locator in sources:
            return None
        sources.add(locator)
        if entry.get('basis') != 'work' or not _numeric(entry.get('quantity')) or entry['quantity'] <= 0:
            continue
        matched = _combined_act_match(entry, document['estimates'], by_number.get(_code(entry['number']), ()))
        act['items'].append(dict(number=entry['number'], name=entry['name'], unit=entry['unit'],
            quantity=entry['quantity'], sheet=source['sheet'], cell=cell, section=entry.get('act_section'),
            review=matched if isinstance(matched, str) else ''))
    return [a for a in acts.values() if a['items']] or None


def _water_questions(rows, bindings, estimates, schedule, reread=None):
    """Group existing partial-system reviews without assigning dates or shares."""
    from developaid_contract_schedule_links import _water_scope_review
    groups = {}
    for row in rows:
        if row.get('start') or row.get('finish') or not (row.get('fact_quantity') or 0) > 0:
            continue
        key = row['estimate'], row['index']
        link = bindings.get(key) or {}
        candidates = link.get('source_candidates') or []
        if (link.get('status') != 'review' or len(candidates) != 1
                or candidates[0].get('partial_system') != 'Т3'
                or any(link.get(k) for k in ('carry', 'lines', 'fix', 'suggested', 'chosen'))):
            continue
        estimate = estimates[key[0]]
        position = estimate['positions'][key[1]]
        if (position.get('number') != link.get('number') or position.get('name') != link.get('name')
                or _water_scope_review(position, schedule) != candidates):
            continue
        op = candidates[0]
        section = position['section'].rstrip(' -')
        if reread is not None and _water_scope_review(position, reread) != candidates:
            continue
        if not any(line.get('code') == op['code'] and (line.get('section') or '').rstrip(' -') == section
                   for line in (reread if reread is not None else schedule).get('lines') or []):
            continue
        area = section.rsplit('. ', 1)[-1]
        group = groups.setdefault((area, op['code']), dict(area=area, operation=op, items=[]))
        group['items'].append(dict(number=row['number'], name=row['name'], annex=estimate.get('annex')))
    return list(groups.values())


def build(listed: dict) -> dict:
    current = next((item for item in listed.get('plan', {}).get('editions', []) if item.get('in_force')), None)
    unavailable = {'layout': LAYOUT, 'available': False, 'rows': [],
                   'detail': 'Для выгрузки нужна действующая РДС с подтверждённым источником.'}
    if not current or not current.get('estimate_sha256'):
        if review := _pending_weekly_review(listed):
            unavailable['weekly_review'] = review
        elif notes := _pending_annex_notes(listed):
            unavailable['pending_annex_notes'] = notes
        return unavailable
    documents = {item['sha256']: item for item in listed.get('documents', [])}
    import developaid_contract_estimate_composition as composition
    document = composition.document(current, documents)
    if not document or not document.get('estimates'):
        return {**unavailable, 'detail':(current.get('estimate_composition') or {}).get('reason') or unavailable['detail']}
    cut = listed['plan']['cut']
    day = dt.date.fromisoformat(cut)
    start = dt.date.fromisoformat(current['start']) if current.get('start') else None
    fact = listed.get('fact') or {}
    if 'rds_positions' not in fact or 'position_links' not in current:
        return {**unavailable, 'detail': 'Откройте карточку заново, чтобы подготовить таблицу по позициям РДС.'}
    source_shas = {index:composition.source(estimate,document['sha256'])
                   for index,estimate in enumerate(document['estimates'])}
    observations = {(item['estimate'], item['index']): item for item in fact['rds_positions']
                    if item.get('estimate_sha256') == source_shas.get(item['estimate'])}
    observation_counts = Counter((item['estimate'], item['index']) for item in fact['rds_positions']
                                 if item.get('estimate_sha256') == source_shas.get(item['estimate']))
    unread = {(item['estimate'], item['index']): item for item in fact.get('rds_unread') or []
              if item.get('estimate_sha256') == source_shas.get(item['estimate'])}
    bindings = {(item['estimate'], item['index']): item for item in current['position_links']}
    reviewed = _loaded_ks2_scope(fact, document['estimates'])
    ks6_sources = _ks6_reporting_sources(fact, document['estimates'])
    number_notes = _number_shift_notes(fact, document['estimates'], cut, ks6_sources)
    from developaid_contract_fact import _code
    nonleaf = {(e, i) for e, estimate in enumerate(document['estimates'])
               for i, position in enumerate(estimate.get('positions') or [])
               if position.get('is_group') is True or position.get('group_row') is True
               or position.get('kind') in {'group', 'heading', 'section'}
               or (_code(position.get('number')) and any(
                   _code(other.get('number')).startswith(_code(position['number'])+'.')
                   for other in estimate.get('positions') or []))}
    schedule = (documents.get(current.get('schedule_sha256')) or {}).get('schedule') or {}
    previews = [o for o in (listed.get('gpr') or {}).get('read_observations') or []
                if current.get('schedule_sha256') and o.get('source_pdf_sha256') == current['schedule_sha256']
                and o.get('candidate_state') == 'recognized' and o.get('state') == 'pending_source_review']
    preview_lines = (((previews[0].get('candidate') or {}).get('schedule') or {}).get('lines') or []) if len(previews) == 1 else []
    source_codes = Counter(line['code'] for line in schedule.get('lines') or [])
    scheduled = {line['code']: line for line in schedule.get('lines') or []}
    usage = Counter(line['code'] for item in current['position_links'] if item['status'] in ('confirmed', 'proposed')
                    for line in item.get('lines') or [] if line.get('share'))
    control_codes = Counter(line['code'] for line in listed.get('control', {}).get('lines') or [])
    controls = {line['code']: line for line in listed.get('control', {}).get('lines') or []}
    from developaid_contract_physical_audit import prepare
    audit_position = prepare({**current, 'estimates':document['estimates']}, fact, cut)
    from developaid_contract_schedule_links import NO_SCHEDULE_REASON
    review_windows = {}
    calendar_notes = _pending_calendar_notes(listed, document, current, windows=review_windows)
    earlier_chart = _earlier_chart_notice(listed, current, document, cut)
    monthly = _month_preview(listed.get('gpr') or {}, documents, document, current)
    rows, headings = [], []
    duct_candidates = {}
    for estimate_index, estimate in enumerate(document['estimates']):
        if estimate.get('scope') == 'accepted':
            continue
        week_notes = {}
        if (not current.get('schedule_sha256') and not current.get('estimate_composition')
                and len(document['estimates']) == 1 and not document.get('schedule_withdrawal')
                and fact.get('source') == 'ks6a' and not fact.get('preliminary') and fact.get('cut') == cut):
            week_notes = _separate_weekly_reviews(listed, source_shas[estimate_index], estimate)
        offset = len(rows)
        for heading in estimate.get('structure') or []:
            presented = {**heading, 'before_position': offset+heading['before_position']}
            if heading.get('source_only_unknown') is True:
                # Presentation lineage only: this is not a priced position, a
                # parent quantity, a physical fact or another source decision.
                lineage = estimate.get('source_document') or {
                    'sha256': source_shas[estimate_index],
                    'filename': document.get('filename') or document.get('title'),
                    'annex': estimate.get('annex'), 'estimate_index': estimate_index}
                presented.update(source_sha256=source_shas[estimate_index],
                    source_document={**lineage, 'page': heading.get('page'),
                                     'position_number': heading.get('number')})
            headings.append(presented)
        for index, position in enumerate(estimate.get('positions') or []):
            identity = (estimate_index, index)
            binding, observed = bindings.get(identity), observations.get(identity)
            comments = {}
            row = {field: None for field in FIELDS}
            row.update(number=position.get('number'), name=position.get('name'), unit=position.get('unit'),
                       estimate=estimate_index, index=index, source_sha256=source_shas[estimate_index], comments=comments,
                       contract_quantity=position.get('quantity'))
            if (binding or {}).get('scope_diagnostic'):
                # The same unknown scope is visible beside the link and in
                # the exported position's source comment; amounts stay intact.
                comments['name'] = binding['scope_diagnostic']
            if estimate.get('source_document'):
                row['source_estimate_index'] = estimate['source_document']['estimate_index']
                row['source_document'] = {**estimate['source_document'],
                    'page':position.get('page'), 'position_number':position.get('number')}
            targets = binding.get('lines') or [] if binding and binding.get('status') in ('confirmed', 'proposed') else []
            money_share = None
            if targets and all(target['code'] in scheduled and scheduled[target['code']].get('start') and
                               scheduled[target['code']].get('finish') for target in targets):
                share = sum(target['share']*plan.done(scheduled[target['code']], day, start) for target in targets)
                money_share = share
                row['plan_quantity'] = position['quantity']*share if position.get('quantity') is not None else None
                whole = (position.get('amount') or {}).get('total')
                row['planned'] = whole*share if whole is not None else None
                if len(targets) == 1:
                    source_line = scheduled[targets[0]['code']]
                    row.update(start=source_line['start'], finish=source_line['finish'])
                    if binding.get('section_match') and binding.get('assumption'):
                        comments['start'] = comments['finish'] = binding['assumption']
                else:
                    note = 'Позиция распределена между несколькими строками ГПР: единый срок не указан.'
                    if binding.get('floor_range') and not binding.get('chosen'):
                        stages = [scheduled[t['code']] for t in targets]
                        row['operation_review'] = [{k: s[k] for k in ('code', 'name', 'start', 'finish')} for s in stages]
                        row['operation_note'] = ('Проверьте распределение по этажам. ' if binding['status'] == 'proposed' else '') + (binding.get('assumption') or '')
                        windows = [f"{s['code']} {s['name']} ({_day(s['start']):%d.%m.%Y}–{_day(s['finish']):%d.%m.%Y})"
                                   for s in stages]
                        note += ' ' + '. '.join(windows) + '. ' + (binding.get('assumption') or '')
                        if binding.get('carry'):
                            note += ' ' + binding['carry']
                    comments['start'] = comments['finish'] = note
            else:
                reason = (binding or {}).get('reason') or 'Нет принятой связи этой позиции с датированной строкой ГПР.'
                if (earlier_chart and binding and binding.get('status') == 'review'
                        and not any(binding.get(k) for k in ('carry', 'lines', 'fix', 'suggested'))
                        and reason == NO_SCHEDULE_REASON):
                    reason = earlier_chart
                elif (identity not in nonleaf and index in calendar_notes and not targets and reason == NO_SCHEDULE_REASON
                      and binding.get('status') == 'review'
                      and not any(binding.get(k) for k in ('carry','fix','lines','suggested'))):
                    reason, flag = calendar_notes[index]
                    row[flag] = True
                    if flag == 'calendar_review' and index in review_windows:
                        row['review_window'] = review_windows[index]
                elif index in week_notes and not targets and not (binding or {}).get('fix'):
                    reason = week_notes[index]
                elif (identity not in nonleaf and binding and binding.get('status') == 'review'
                      and not any(binding.get(k) for k in ('carry', 'lines', 'fix', 'suggested'))
                      and not start and not document.get('schedule_withdrawal')
                      and not (listed.get('gpr') or {}).get('withdrawal_review')
                      and (routes := _duct_review(position, schedule, preview_lines))):
                    duct_candidates[position['number']] = (position['section'].split()[-1], routes)
                    windows = [f"{op['duct_route']} (ГПР {op['code']}) "
                               f"{_day(op['start']):%d.%m.%Y}–{_day(op['finish']):%d.%m.%Y}" for op in routes]
                    reason = (f"Позиция {position['number']}. Сколько погонных метров относится к каждому участку? "
                              + ', '.join(windows) + '. Срок позиции до распределения объёма не определён.')
                elif (identity not in nonleaf and binding and binding.get('status') == 'review'
                      and not any(binding.get(k) for k in ('carry', 'lines', 'fix', 'suggested'))
                      and not start and not document.get('schedule_withdrawal')
                      and not (listed.get('gpr') or {}).get('withdrawal_review')
                      and (steps := _lift_scope_review(position, schedule)
                           or _platform_scope_review(position, schedule, estimate['positions']))):
                    windows = [f"{op['code']} {op['name']} — {_day(op['start']):%d.%m.%Y}–{_day(op['finish']):%d.%m.%Y}"
                               for op in steps]
                    row['operation_note'] = _operation_question(position, steps, schedule)
                    reason = row['operation_note'] + ' ' + '. '.join(windows)
                    row['operation_review'] = steps
                if (binding and binding.get('kit_review') and reason == binding.get('reason')
                        and not document.get('schedule_withdrawal')
                        and not (listed.get('gpr') or {}).get('withdrawal_review')):
                    row['kit_review'] = True
                for field in ('start', 'finish', 'plan_quantity', 'planned'):
                    comments[field] = reason
            if row['plan_quantity'] is None:
                comments.setdefault('plan_quantity', 'Количество этой позиции в РДС не подтверждено; объём из стоимости не выводится.')
            if row['planned'] is None:
                comments.setdefault('planned', 'Стоимость этой позиции в РДС не подтверждена.')
            if observed:
                if observed.get('work_observed'):
                    row['fact_quantity'] = observed.get('work_quantity')
                else:
                    comments['fact_quantity'] = 'Подтверждена поставка материалов; выполненный объём работ не указан.'
                row['fact'] = observed.get('amount')
                pricing = 'Факт по ценам РДС периода выполнения: ' + '; '.join(observed.get('priced_editions') or []) + '.'
                comments['fact'] = pricing if observed.get('priced_editions') else ''
                if row['fact'] is None:
                    comments['fact'] += ' Полная стоимость работ и поставки неизвестна. ' + ' '.join(observed.get('reasons') or [])
                    if observed.get('known_amount') is not None and (observed['known_amount'] or not observed.get('unpriced_prior_period')):
                        comments['fact'] += ' Известная часть по РДС: '+_money(observed['known_amount'])+'; это не полный факт.'
                if row['fact_quantity'] is None:
                    comments.setdefault('fact_quantity', 'Объём работ не подтверждён в выбранном источнике. ' +
                                        ' '.join(observed.get('reasons') or []))
            else:
                if fact.get('source') == 'ks2':
                    reason = 'Позиция не найдена в загруженных КС-2; отсутствие не подтверждает нулевое выполнение.'
                elif fact.get('source') == 'ks6a':
                    reason = 'Для этой позиции нет подтверждённого объёма в выбранной КС-6а.'
                else:
                    reason = fact.get('note') or 'Источник выполнения не подтверждён.'
                if unread.get(identity):
                    reason += ' '+unread[identity]['reason']
                    if unread[identity].get('work_zero_proved') is True:
                        row['fact_quantity'] = 0.0
                comments['fact_quantity'] = comments['fact'] = reason
                if row['fact_quantity'] == 0:
                    comments['fact_quantity'] = 'Нулевой объём выполненной работы подтверждён отдельной записью КС-6а; поставка не подтверждает монтаж.'
                    comments['fact'] = 'Полная стоимость работ и поставки не подтверждена. '+unread[identity]['reason']
            row['physical_audit'] = audit_position(position, identity, observed, binding)
            if fact.get('source') == 'ks2' and _numeric(row['fact_quantity']):
                source_note = _spreadsheet_fact_sources(row['physical_audit']['accepted_sources'])
                if source_note:
                    comments['fact_quantity'] = (comments.get('fact_quantity', '')+' '+source_note).strip()
            if row['physical_audit']['state'] == 'accounted_zero_physical_unknown':
                row['accounted_work_quantity'] = row['fact_quantity']
                row['fact_quantity'] = None
                comments['fact_quantity'] = row['physical_audit']['reason']
            for output, actual, planned in (('quantity_deviation', 'fact_quantity', 'plan_quantity'),
                                           ('deviation', 'fact', 'planned')):
                if row[planned] is not None and row[actual] is not None:
                    row[output] = row[actual]-row[planned]
                else:
                    comments[output] = 'Отклонение не рассчитано: план или факт не подтверждены.'
            quantity = row['contract_quantity']
            positive_base = type(quantity) in (int, float) and math.isfinite(quantity) and quantity > 0
            for output, field in (('plan_quantity_ratio', 'plan_quantity'), ('fact_quantity_ratio', 'fact_quantity')):
                value = row[field]
                if positive_base and type(value) in (int, float) and math.isfinite(value):
                    row[output] = value/quantity
                    comments[output] = ('100% — полное количество этой позиции по РДС: '+
                        format(quantity, '.15g').replace('.', ',')+' '+str(row['unit'] or '')+
                        '. Доля рассчитана по физическому объёму работ, без количества поставки и без стоимости.')
                else:
                    comments[output] = (comments.get(field) or 'Физический объём не подтверждён.') if positive_base else \
                        'Процент не рассчитан: полное количество позиции РДС не подтверждено или не положительно.'
            canonical, individual = None, False
            if len(targets) == 1:
                code = targets[0]['code']
                control = controls.get(code) or {}
                operations = [part for part in (control.get('operations') or {}).get('lines', [])
                              if part.get('position_key') == (binding or {}).get('key') and
                              (part.get('source') or {}).get('sha256') == row['source_sha256']]
                if len(operations) == 1:
                    canonical, individual = operations[0], True
                elif usage[code] == 1:
                    canonical = control
                    individual = not control.get('operations')
                individual = individual and source_codes[code] == control_codes[code] == 1
            # Both individual day measures need attributable physical evidence.
            volume = (canonical or {}).get('volume') or {}
            share = targets[0].get('share') if len(targets) == 1 else None
            physical_known = (individual and canonical and canonical.get('state') not in (None, 'unknown') and positive_base and
                type(row['fact_quantity']) in (int, float) and math.isfinite(row['fact_quantity']) and type(share) in (int, float) and share == 1 and
                type(volume.get('quantity')) in (int, float) and math.isfinite(volume['quantity']) and
                abs(volume['quantity']-quantity) <= 1e-6 and
                _unit(volume.get('unit')) == _unit(row['unit']) and
                type(volume.get('fact')) in (int, float) and math.isfinite(volume['fact']) and
                abs(volume['fact']-row['fact_quantity']) <= 1e-6)
            if physical_known and canonical.get('lag_days') is not None and canonical.get('ahead_days') is not None:
                row['day_deviation'] = canonical['lag_days']-canonical['ahead_days']
            else:
                comments['day_deviation'] = 'Нет отдельного физического показателя для этой позиции с единственной полной связью ГПР и подтверждённым объёмом выполнения.'
            finish = (canonical.get('finished') if canonical.get('state') == 'done' else
                      canonical.get('forecast_finish')) if physical_known else None
            if finish and row['finish']:
                row['forecast_finish'] = finish
                row['forecast_delay_days'] = (dt.date.fromisoformat(finish)-dt.date.fromisoformat(row['finish'])).days
                row['forecast_kind'] = 'actual' if canonical.get('state') == 'done' else 'forecast'
                reason = ('Фактическое завершение по концу последнего принятого периода КС.' if row['forecast_kind'] == 'actual' else
                          'Условный прогноз действующего расчёта ГПР: текущее отставание сохраняется до конца; '
                          'работа на плане или впереди заканчивается по графику. Это допущение, не обещанная дата.')
                if schedule.get('assumption'):
                    reason += ' '+schedule['assumption']
                comments['forecast_finish'] = reason
                comments['forecast_delay_days'] = reason+' Разница с окончанием этой строки ГПР: плюс — позже, минус — раньше. Юридический срок договора сюда не подставляется.'
            else:
                reason = 'Нет отдельного физического прогноза для этой позиции с единственной полной связью ГПР и подтверждённым объёмом выполнения.'
                comments['forecast_finish'] = comments['forecast_delay_days'] = reason
            import developaid_contract_gpr_reporting as reporting
            if row.get('finish') and row['finish']<cut and (row['fact_quantity_ratio'] is None or not reporting.quantity_reached(row['fact_quantity_ratio'])):
                row['forecast_finish']=row['forecast_delay_days']=None
                comments['forecast_finish']=comments['forecast_delay_days']='Для прогноза незакрытого остатка нужны сопоставимый физический объём и темп.'
            if (physical_known and row.get('unit') and type(row.get('day_deviation')) in (int,float) and math.isfinite(row['day_deviation'])
                    and row['fact_quantity'] is not None and row['fact_quantity']>0 and positive_base
                    and len(targets)==1 and targets[0].get('share')==1 and row.get('finish') and row['finish']<cut):
                source_line=scheduled[targets[0]['code']]
                intervals=plan.links.dated_segments(source_line) or [(dt.date.fromisoformat(source_line['start']),dt.date.fromisoformat(source_line['finish']))]
                origin=min(a for a,b in intervals)
                physical_line={**source_line,'reporting_events':(observed or {}).get('reporting_events') or [],'reporting_plan_start':current.get('start')}
                source_dates=[(value.get('source') or {}).get('source_date') if fact.get('source')=='ks6a' else value.get('end') for value in (observed or {}).get('sources') or []]
                progress={'fact_quantity':row['fact_quantity'],'contract_quantity':quantity,'unit':row['unit'],
                    'fraction':row['fact_quantity_ratio'],'planned_fraction':row['plan_quantity_ratio'],
                    'delta_pp':(row['fact_quantity_ratio']-row['plan_quantity_ratio'])*100,
                    'source_dates':sorted({value for value in source_dates if value and value<=cut})}
                model=reporting.project(physical_line,progress,[((a-origin).days,(b-origin).days+1) for a,b in intervals],origin.isoformat(),cut)
                forecast=model.get('forecast')
                if forecast:
                    row['forecast_finish']=forecast['finish']
                    row['forecast_delay_days']=(dt.date.fromisoformat(forecast['finish'])-dt.date.fromisoformat(row['finish'])).days
                    row['forecast_kind']='physical_remaining_forecast'
                    comments['forecast_finish']=comments['forecast_delay_days']=reporting.forecast_text(forecast)
            if row['fact_quantity'] == 0:
                # A zero volume can establish physical lag when evidenced, but
                # it cannot establish a positive pace or a point finish date.
                row['forecast_finish'] = row['forecast_delay_days'] = None
                row.pop('forecast_kind', None)
                comments['forecast_finish'] = comments['forecast_delay_days'] = \
                    'Прогноз даты не определён: нет подтверждённого положительного темпа выполнения.'
            if row['fact_quantity'] is None:
                comments['fact_quantity'] = row['physical_audit']['reason']
                if (identity in number_notes and identity not in nonleaf and identity not in unread
                        and not observed and row['physical_audit']['state'] in ('source_missing', 'known_value_unlinked')):
                    comments['fact_quantity'] = number_notes[identity]
            report = _ks_reporting(row, fact, identity, observed, unread.get(identity), reviewed, identity not in nonleaf)
            if report is None:
                report = _ks6_reporting(row, fact, identity, ks6_sources,
                    group=(position.get('is_group') is True or position.get('group_row') is True
                           or position.get('kind') in {'group', 'heading', 'section'}),
                    unread=unread.get(identity), observed=observed)
            if report is not None:
                row['ks_reporting'] = report
            row['money_components'] = _money_components(position, row, observed, money_share, fact, identity, ks6_sources,
                observation_conflict=observation_counts[identity] > 1)
            row['schedule_reporting'] = _schedule_reporting(row, cut, full_schedule_link=(
                len(targets) == 1 and targets[0].get('share') == 1 and source_codes[targets[0]['code']] == 1))
            if (monthly and binding and binding.get('status') == 'review' and not binding.get('lines')
                    and not binding.get('chosen') and not binding.get('fix') and identity not in nonleaf
                    and not row.get('start') and not row.get('finish')):
                detail = {}
                volumes = (_month_quantities(row.get('physical_audit') or {}, row.get('fact_quantity'))
                           if fact.get('source') == 'ks6a' else {})
                note = _month_scope(position, monthly, estimate, volumes, detail)
                if note:
                    row['month_check'] = detail
                    row['month_review'] = comments['start'] = comments['finish'] = note
            if (start and len(document['estimates']) == 1 and not position.get('is_group')
                    and not position.get('group_row') and position.get('kind') not in {'heading','section','group'}
                    and (note := _prior_period_review(row, fact, estimate, start, cut, ks6_sources.get(identity, ()))
                         or _remaining_period_note(row, fact, estimate, start, cut, ks6_sources.get(identity, ())))):
                if identity in nonleaf:
                    note += ' Есть вложенные позиции. Не суммируйте их с этой строкой без сверки.'
                row['prior_period_note'] = comments['fact_quantity'] = note
            if (identity not in nonleaf and not start and current.get('schedule_sha256') and schedule.get('lines')
                    and estimate.get('scope') == 'full' and not document.get('schedule_withdrawal')
                    and not (listed.get('gpr') or {}).get('withdrawal_review')
                    and fact.get('source') == 'ks6a' and not fact.get('preliminary') and not fact.get('note')
                    and fact.get('cut') == cut and (balance := _unlinked_quantity(row, cut))):
                row['unlinked_quantity'] = balance
                row['unlinked_unit'] = _balance_unit(balance, row['unit'])
                def display(q):
                    return f"{q:.3f}".rstrip('0').rstrip('.').replace('.', ',') + ' ' + _balance_unit(q, row['unit'])
                message = (f"По РДС {display(row['contract_quantity'])}, по КС-6а учтено {display(row['fact_quantity'])}. "
                           f"Остаток по КС-6а — {display(balance)}. Срок по ГПР не определён.")
                for field in ('start', 'finish'):
                    comments[field] = (message + ' ' + comments.get(field, '')).strip()
            rows.append(row)
    gpr = listed.get('gpr') or {}
    water = []
    if (fact.get('source') in ('ks2', 'ks6a') and fact.get('cut') == cut and not fact.get('preliminary')
            and current.get('schedule_sha256') and current['schedule_sha256'] == (gpr.get('source') or {}).get('sha256')
            and gpr.get('cut') == cut and not gpr.get('withdrawal_review') and not document.get('schedule_withdrawal')
            and not gpr.get('preview') and len(previews) <= 1):
        reread = ((previews[0].get('candidate') or {}).get('schedule') or {}) if previews else None
        water = _water_questions(rows, bindings, document['estimates'], schedule, reread)
    ducts = (_duct_questions(rows, duct_candidates, cut)
             if duct_candidates and fact.get('source') == 'ks6a' and fact.get('cut') == cut
             and not fact.get('preliminary') and not fact.get('note') else [])
    piles = None
    if (fact.get('source') == 'ks6a' and not fact.get('note') and not start
            and not document.get('schedule_withdrawal') and not (listed.get('gpr') or {}).get('withdrawal_review')
            and current.get('schedule_sha256') == document['sha256']
            and len(document['estimates']) == 1 and document['estimates'][0].get('scope') == 'full'):
        positions = document['estimates'][0].get('positions') or []
        if len(positions) == len(rows) and all(row['index'] == i for i, row in enumerate(rows)):
            groups = _pile_groups(positions, schedule, source_codes, nonleaf)
            piles = _pile_balance(groups, rows, schedule, cut)
    act_review = _act_volume_review(listed, current, document, cut)
    completion = _completion_differences(listed, rows, cut)
    later_scan = _later_scan_notice(listed, document, day)
    return {'layout': LAYOUT, 'available': True, 'cut': cut, 'rows': rows, 'headings': headings,
            **({'later_scan_notice': later_scan} if later_scan else {}),
            **({'act_volume_review': act_review} if act_review else {}),
            **({'completion_review': completion} if completion else {}),
            **({'earlier_chart_notice': earlier_chart, 'estimate_notice': earlier_chart} if earlier_chart else {}),
            **({'water_questions': water} if water else {}),
            **({'duct_questions': ducts} if ducts else {}),
            **({'pile_balance': piles} if piles else {}),
            **({'schedule_withdrawn': True, 'estimate_notice': document['schedule_withdrawal']['note']}
               if document.get('schedule_withdrawal') and not current.get('schedule_sha256') else {}),
            **({'estimate_notice': listed['gpr']['withdrawal_review']['note']}
               if (listed.get('gpr') or {}).get('withdrawal_review') else {}),
            'estimate_title': document.get('title') or '', 'estimate_sha256': document['sha256'],
            **({'estimate_composition':current['estimate_composition']} if current.get('estimate_composition') else {}),
            'source': fact.get('source'), 'source_note': fact.get('source_note') or '',
            'ks_reporting': {'schema': KS_REPORTING_SCHEMA, 'notice': KS_REPORTING_NOTICE},
            'money_components': {'schema': MONEY_COMPONENTS_SCHEMA,
                'notice': 'Стоимость работ показана отдельно от материалов. Неизвестная стоимость одного компонента не скрывает известный другой; общий итог сохраняет прежние основания.'},
            'schedule_reporting': {'schema': SCHEDULE_REPORTING_SCHEMA, 'notice': SCHEDULE_REPORTING_NOTICE},
            'date_assumption': schedule.get('assumption') or '',
            'plan_assumption': listed['plan'].get('assumption') or '',
            'remaining_start': current.get('start'),
            'remaining_source': (current.get('start_source') or {}).get('title'),
            'fact_assumption': fact.get('assumption') or '',
            'statement_summary': listed.get('control',{}).get('statement_summary'),
            'confirmation': fact.get('confirmation') or {}, 'act_evidence': fact.get('act_evidence') or {},
            'data_gaps': listed.get('control', {}).get('data_gaps') or [],
            'legal_deadline': (listed.get('terms') or {}).get('deadline'),
            'coverage': listed.get('comparison', {}).get('coverage') or {}}
