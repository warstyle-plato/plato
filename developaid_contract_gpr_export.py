"""Source-current GPR, accepted RDS performance and applicable workforce workbook."""
from __future__ import annotations

import datetime as dt
import io
import json
import math
import re
from urllib.parse import quote

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.formatting.rule import DataBarRule, FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

import developaid_contract_gpr as gpr
import developaid_contract_relative_start as relative_start
import developaid_contract_comparison_export as rds_export
import developaid_contract_workforce as workforce
import developaid_contract_gpr_reporting as reporting
import developaid_contract_estimate_discovery as estimate_discovery
import developaid_contract_scan_quote_export as scan_quote_export
import developaid_contract_scan_quotes as scan_quotes
import developaid_contract_scan_table_observations as scan_tables
import developaid_contract_scan_table_review as scan_table_review
import developaid_contract_scan_rds_review as scan_rds_review
from developaid_contract_rds import LAYOUT

SCHEMA = 'contract-gpr-performance-xlsx-v15'
PRESENTATION_SCHEMA = 'contract-gpr-known-state-v9'
COLORS = reporting.COLORS
LEGEND = reporting.LEGEND
DRAFT_NOTICE = ('Предпросмотр ГПР: редакция не выбрана для действующего расчёта. '
                'Черновик только для просмотра. Сроки предпросмотра приведены справочно; '
                'план и связи с РДС по ним не принимаются. '
                'Выполнение и численность сохранены по данным карточки и их исходным ограничениям.')


def filename(project, contract, cut, *, draft=False):
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', '_', str(project)+'_'+str(contract)).strip(' ._')[:160]
    return (stem or 'contract')+('_ЧЕРНОВИК' if draft else '')+'_ГПР_выполнение_'+cut+'.xlsx'


def disposition(meta):
    if meta.get('mode') == 'source_review':
        return 'attachment; filename="contract-source-review-'+meta['cut']+'.xlsx"'
    kind = 'draft' if meta.get('draft') else 'performance'
    return 'attachment; filename="contract-gpr-'+kind+'-'+meta['cut']+'.xlsx"; filename*=UTF-8\'\''+quote(meta['filename'], safe='')


def _export_source(project, cut, contract_id, result):
    """Resolve the saved visible preview, without selecting or activating a GPR.

    A preview has to retain its exact native document and latest candidate
    witness. Neither a request parameter nor another pending file can replace it.
    The source policy remains owned by gpr.view/project_records.
    """
    state = result.get('gpr') or {}
    comparison = result.get('rds_comparison') or {}
    if (comparison.get('available') and comparison.get('schedule_withdrawn') and comparison.get('estimate_notice')
            and len(state.get('withdrawal_sources') or []) == 2
            and not any(state.get(k) for k in ('source', 'preview', 'schedule'))
            and all((item['source']['edition'].get('date') or '') > cut for item in state.get('pending') or [])
            and (state.get('project'), state.get('cut'), state.get('contract_id')) == (project, cut, contract_id)
            and re.fullmatch('[0-9a-f]{64}', str(state.get('guard') or ''))):
        return 'withdrawn', None, None, None
    if state.get('source'):
        if not (state.get('schedule') or {}).get('lines'):
            raise rds_export.ExportProblem('У действующего ГПР нет пригодных строк для выгрузки. Откройте карточку заново.')
        return 'active', state['source'], state['schedule'], None
    preview = state.get('preview') or {}
    if not preview:
        raise rds_export.ExportProblem('В карточке нет действующего ГПР или сохранённого предпросмотра для выгрузки.')
    if state.get('schedule') or (state.get('project'), state.get('cut'), state.get('contract_id')) != (project, cut, contract_id):
        raise rds_export.ExportProblem('Предпросмотр не соответствует договору, срезу или состоянию ГПР. Откройте карточку заново.')
    try:
        from developaid_contract_files import awaits_confirmation
        source, schedule = preview['source'], preview['schedule']
        sha = source['sha256']
        if not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{64}', sha) or not schedule.get('lines'):
            raise ValueError
        documents = [record for record in result.get('documents') or [] if record.get('sha256') == sha]
        pending = [record for record in state.get('pending') or [] if record.get('source') == source]
        candidates = state.get('activation_candidate_set') or []
        matches = [candidate for candidate in candidates if candidate.get('source') == source]
        if len(documents) != 1 or len(pending) != 1 or len(matches) != 1:
            raise ValueError
        record, candidate = documents[0], matches[0]
        if (record.get('gpr_status') not in {'pending_signed_confirmation', 'conflicting_edition'}
                or pending[0].get('state') != record.get('gpr_status')
                or record.get('removed_at') or awaits_confirmation(record)
                or gpr.source_key(record) != source or record.get('schedule') != schedule
                or schedule.get('source_identity') != source
                or record.get('_gpr_candidate_witness') != candidate or gpr._candidate(record) != candidate):
            raise ValueError
        if not re.fullmatch(r'[0-9a-f]{64}', state['guard']):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise rds_export.ExportProblem('Точный источник и состав предпросмотра ГПР не подтверждены сохранённой карточкой. Откройте её заново; выбор действующей редакции не выполнялся.') from None
    return 'preview', source, schedule, candidate


def bind_snapshot(project, cut, contract_id, result, label):
    # A corrected card may have a schedule but no comparison label. Reuse
    # only the label already bound to this same schedule and source cut.
    prior = result.get('gpr_export') or {}
    if (not label and result.get('source_correction') and prior.get('available')
            and (prior.get('project'), prior.get('cut'), prior.get('contract_id')) == (project, cut, contract_id)):
        label = prior.get('label') or {}
    state = result.get('gpr') or {}
    try:
        mode, source, schedule, candidate = _export_source(project, cut, contract_id, result)
    except rds_export.ExportProblem as exc:
        return {'available': False, 'detail': str(exc)}
    draft = mode == 'preview'
    context = {'schema': SCHEMA, 'mode': mode, 'draft': draft,
               'project': project, 'cut': cut, 'contract_id': contract_id, 'label': label,
               'filename': filename(project, label.get('contract') or 'contract', cut, draft=draft),
               'gpr_binding': {key: state[key] for key in ('project', 'contract_id', 'documents_raw_id',
                   'document_source_ids', 'guard', 'source', 'withdrawal_sources') if key in state}}
    if notice := rds_export.termination_notice(result, cut):
        context['termination_notice'] = notice
    context['gpr_binding']['source'] = source
    if mode == 'withdrawn':
        context.update(detail=result['rds_comparison']['estimate_notice'])
    if draft:
        context.update(detail=DRAFT_NOTICE, preview_binding={'source': source,
            'schedule_sha256': gpr.digest(schedule), 'candidate': candidate})
    context[scan_rds_review.KEY] = scan_rds_review.binding(result, problem=rds_export.ExportProblem)
    if result.get('source_correction'):
        context['source_correction'] = result['source_correction']
    discoveries = estimate_discovery.visible_previews(result)
    if discoveries:
        context['estimate_discoveries'] = discoveries
    observations = gpr.visible_read_observations(result)
    if observations:
        context['gpr_read_observations'] = observations
    try:
        observations = scan_quotes.visible_previews(result)
    except scan_quotes.QuoteProblem:
        observations = []
    if observations:
        context['scan_source_quotes'] = observations
    try:
        table_observations = scan_tables.visible_previews(result)
    except scan_tables.TableProblem:
        table_observations = []
    try:
        scan_table_review.validate_sources(table_observations, context.get('scan_source_quotes') or [])
    except scan_quotes.QuoteProblem:
        table_observations = []  # Optional review data does not approve or block the active GPR.
    if table_observations:
        context['scan_table_observations'] = table_observations
    conditions = relative_start.visible_previews(result)
    if conditions:
        context['relative_start_conditions'] = conditions
    return {**context, 'available': True, 'revision': gpr.digest({**context, 'gpr': state,
        'rds': result.get('rds_comparison'), 'canonical': {key: result.get(key) for key in
            ('documents', 'plan', 'fact', 'price', 'terms', 'comparison', 'control')}})}


def select_snapshot(cached, project, cut, contract_id, revision):
    review = scan_quote_export.select_snapshot(cached, project, cut, contract_id,
        revision, 'gpr', rds_export.ExportProblem)
    if review is not None:
        rds_export.require_current_sources(review)
        return review
    meta = cached.get('gpr_export') or {}
    if cached.get('pending') or cached.get('ok') is not True or not meta.get('available'):
        raise rds_export.ExportProblem(meta.get('detail') or 'Дождитесь загрузки карточки договора.')
    if (meta.get('project'), meta.get('cut'), meta.get('contract_id')) != (project, cut, contract_id):
        raise rds_export.ExportProblem('ГПР относится к другой карточке или срезу. Откройте договор заново.')
    expected = bind_snapshot(project, cut, contract_id, cached, meta.get('label') or {})
    if expected != meta or meta.get('revision') != revision:
        raise rds_export.ExportProblem('Версия ГПР изменилась. Откройте карточку заново перед выгрузкой.')
    rds_export.require_current_sources(meta)
    require_current_workforce(cached, project)
    return scan_rds_review.resolve(meta, cached)


def require_current_workforce(cached, project):
    if not workforce.require_current((cached.get('gpr') or {}).get('workforce') or {}, project):
        raise rds_export.ExportProblem('Данные численности изменились. Откройте карточку заново перед выгрузкой.')


def _month_note(line):
    cells = line.get('month_cells') or []
    if not cells or line.get('date_precision') != 'month':
        return ''
    shown = ', '.join(' '.join(filter(None, (cell['month'], cell.get('label')))) for cell in cells)
    mismatch = ' Проверьте закраску.' if line.get('duration_printed') != len(cells) else ''
    return f"{shown}. По таблице {line.get('duration_printed')} мес.{mismatch}"


def segments(line):
    """Keep disjoint source bars; a legacy envelope is explicitly identified."""
    found = line.get('segments') or []
    if found:
        return found
    if line.get('relative_segments'):
        return line['relative_segments']
    if line.get('start') and line.get('finish'):
        return [{'start': line['start'], 'finish': line['finish']}]
    return []


def timeline(schedule, cut, overlays=None, *, include_day='', headroom_days=0, extra_dates=()):
    view_days = [gpr.day(value) for value in (cut,include_day,*extra_dates) if gpr.day(value)]
    if gpr.day(include_day) and headroom_days:
        view_days.extend((gpr.day(include_day)-dt.timedelta(days=1),
                          gpr.day(include_day)+dt.timedelta(days=headroom_days)))
    relative = schedule.get('calendar_basis') == 'relative'
    anchored = gpr.calendar_origin(schedule) if relative else None
    explicit = relative and schedule.get('start_conditions') is not None
    if explicit and schedule.get('calendar_state') != 'anchored' and not schedule.get('handover_is_day_one'):
        anchored = None
    if relative:
        maximum = max((column['finish_day'] for column in schedule.get('columns') or []), default=0)
        first = gpr.day(anchored)
        origin = first
        if origin:
            dates = [origin, origin+dt.timedelta(days=max(maximum-1, 0))]
            if explicit:
                dates.extend(gpr.day(line.get(key)) for line in schedule.get('lines') or []
                             for key in ('start','finish') if gpr.day(line.get(key)))
            dates.extend(view_days)
            first, last = min(dates), max(dates)
            maximum = (last-first).days+1
        relative_first = (first-origin).days if first and origin else 0
        step = 1 if maximum <= 1096 else max(1, math.ceil(maximum/366))
        return [{'start': (first+dt.timedelta(days=i)).isoformat() if first else None,
                 'finish': (first+dt.timedelta(days=min(i+step, maximum)-1)).isoformat() if first else None,
                 'start_day': relative_first+i+1, 'finish_day': relative_first+min(i+step, maximum),
                 'label': (first+dt.timedelta(days=i)).strftime('%d.%m') if first else str(i+1)}
                for i in range(0, maximum, step)]
    dates = [gpr.day(line.get(key)) for line in schedule.get('lines') or [] for key in ('start', 'finish')]
    dates = [date for date in dates if date]
    if not dates:
        return []
    dates.extend(view_days)
    first, last = min(dates), max(dates)
    step = 1 if (last-first).days < 1096 else max(1, math.ceil(((last-first).days+1)/366))
    return [{'start': (first+dt.timedelta(days=i)).isoformat(),
             'finish': min(first+dt.timedelta(days=i+step-1), last).isoformat(),
             'label': (first+dt.timedelta(days=i)).strftime('%d.%m')}
            for i in range(0, (last-first).days+1, step)]


def occupied(line, tick):
    for part in segments(line):
        if tick.get('start') and part.get('start'):
            if part['start'] <= tick['finish'] and part['finish'] >= tick['start']:
                return True
        elif not tick.get('start') and tick.get('start_day') and part.get('start_day'):
            if part['start_day'] <= tick['finish_day'] and part['finish_day'] >= tick['start_day']:
                return True
    return False


def cell_states(line, ticks, overlay, cut=''):
    """Calendar cells are source plan only; cumulative quantity has no dates."""
    indices = [i for i, tick in enumerate(ticks) if occupied(line, tick)]
    return {i: 'plan' if ticks[i].get('start') and ticks[i]['start'] > cut else 'unknown' for i in indices}


def physical_progress(line, overlay, cut, source_dates=()):
    """A quantity scale at one data cut, never an observed production interval."""
    value = line.get('quantity')
    value = value if isinstance(value, dict) else overlay or {}
    numeric = lambda v: type(v) in (int, float) and math.isfinite(v)
    quantity, total = value.get('fact_quantity'), value.get('contract_quantity')
    fraction = value.get('fraction', value.get('fact_fraction'))
    if (numeric(quantity) and numeric(total) and total > 0 and quantity > total
            and 'fraction' not in value and fraction == 1):
        # The legacy single-position DTO clipped its meter at100%. Keep the
        # actual quantity/ratio visible; only the separate meter is bounded.
        fraction = quantity/total
    if (not numeric(quantity) or quantity < 0 or not numeric(total) or total <= 0
            or not numeric(fraction) or fraction < 0 or not value.get('unit')
            or not math.isclose(fraction, quantity/total, abs_tol=1e-9)):
        return None
    planned = (overlay or {}).get('planned_fraction')
    planned = planned if numeric(planned) and 0 <= planned <= 1 else None
    lag = (overlay or {}).get('lag_days')
    return {'fact_quantity': quantity, 'contract_quantity': total, 'unit': value['unit'],
            'fraction': fraction, 'planned_fraction': planned,
            'delta_pp': (fraction-planned)*100 if planned is not None else None,
            'lag_days': lag if numeric(lag) else None, 'cut': cut,
            'source_dates': list(line.get('source_dates',(overlay or {}).get('source_dates',source_dates))),
            'basis': 'cumulative_quantity_at_cut', 'production_history_available': False}


def progress_text(progress):
    if not progress:
        return 'Физический объём не подтверждён.'
    text = 'Физический объём на срез: '+format(progress['fraction']*100, '.1f')+'%'
    if progress['planned_fraction'] is not None:
        text += '; расчётный план на тот же срез: '+format(progress['planned_fraction']*100, '.1f')+'%'
        text += '; отклонение: '+format(progress['delta_pp'], '+.1f')+' п.п.'
        text += ' (равномерно по интервалам ГПР)'
    if progress['lag_days'] is not None:
        text += '; расчётное отставание: '+format(progress['lag_days'], '.15g')+' дн.'
    return text+'. Даты производства работ не подтверждены.'


def progress_cell_text(progress):
    """Compact visible metrics; full assumptions remain in the cell comment."""
    if not progress:
        return 'План / факт не сопоставлены.'
    fact = format(progress['fraction']*100,'.1f')+'%'
    if progress['planned_fraction'] is None:
        return 'Факт '+fact+'; расчётный план не подтверждён.'
    text = 'Расч. план '+format(progress['planned_fraction']*100,'.1f')+'% · факт '+fact
    delta = progress['delta_pp']
    text += '\n'+('Недобор ' if delta < 0 else 'Выше плана ' if delta > 0 else 'Отклонение ')+format(abs(delta),'.1f')+' п.п.'
    if progress['lag_days']:
        text += ' · расч. '+format(progress['lag_days'],'.15g')+' дн.'
    return text


def deadline_status(line, progress, cut):
    finish, date = gpr.day(line.get('finish')), gpr.day(cut)
    if not finish or not date:
        return None
    if progress and progress['fraction'] >= 1:
        return {'state':'quantity_complete_date_unknown',
                'text':'Объём достиг 100%; фактическая дата завершения не подтверждена.',
                'actual_finish': None}
    if finish >= date:
        return ({'state':'not_due','text':'Срок по ГПР на дату среза ещё не прошёл.'}
                if progress and progress['planned_fraction'] is not None else None)
    days = (date-finish).days
    if not progress:
        return {'state':'overdue_unclosed', 'days_after_planned_finish':days,
                'text':'Срок истёк; физфакт не подтверждён. '+str(days)+' кал. дн. после срока ГПР. Это календарный риск незакрытия КС, а не подтверждённый нулевой объём.'}
    observed_dates = [gpr.day(value) for value in progress.get('source_dates') or []]
    if gpr.day(progress.get('last_confirmed_at')):
        observed_dates.append(gpr.day(progress['last_confirmed_at']))
    observed_dates = [value for value in observed_dates if value and value <= date]
    if progress['planned_fraction'] is None:
        return {'state':'deadline_comparison_unconfirmed','days_after_planned_finish':days,
                'text':'Плановый срок прошёл; сопоставление известного объёма с этим сроком не подтверждено.'}
    remaining = max(progress['contract_quantity']-progress['fact_quantity'],0)
    fraction = max(1-progress['fraction'],0)
    return {'state':'overdue_incomplete','days_after_planned_finish':days,
            'remaining_quantity':remaining,'remaining_fraction':fraction,'unit':progress['unit'],
            'observed_at':max(observed_dates).isoformat() if observed_dates else None,
            'text':'Просрочено по ГПР. Последний источник: '+(max(observed_dates).isoformat() if observed_dates else 'дата не подтверждена')+'; незакрытый остаток '+
                   format(remaining,'.15g')+' '+progress['unit']+' ('+format(fraction*100,'.1f')+
                   '%). На дату среза срок ГПР прошёл '+str(days)+' дн. назад; '
                   'нового подтверждения выполнения после этой даты источника нет.'}


def ordered_positions(positions, cut=''):
    """Keep known nonzero work visible; never reorder the original RDS table."""
    def rank(line):
        progress = physical_progress(line,line.get('physical'),cut)
        status = deadline_status(line,progress,cut) or {}
        positive = bool(progress and progress['fact_quantity'] > 0)
        if status.get('state') == 'overdue_incomplete':
            return 0 if positive else 1
        if positive:
            return 2
        if status.get('state') == 'overdue_unknown':
            return 3
        return 4 if progress else 5
    sections = list(dict.fromkeys(line.get('section') or '' for line in positions))
    return sorted(positions,key=lambda line:(sections.index(line.get('section') or ''),rank(line)))


def statement_projection(comparison):
    if comparison.get('source') != 'ks6a':
        return None
    summary = comparison.get('statement_summary') or {}
    source = (summary.get('cash') or {}).get('source') or {}
    if not source:
        return None
    keys = ('total', 'work', 'material', 'known_total', 'known_work', 'known_material')
    def values(part):
        return {key: part.get(key) if type(part.get(key)) in (int, float) and math.isfinite(part[key]) else None
                for key in keys}
    return {'source_dates': summary.get('source_dates') or [], 'kind': comparison.get('source'),
            **({'source_selection': summary['source_selection']} if summary.get('source_selection') else {}),
            **values(source), 'cut': comparison.get('cut'),
            **{key: values((summary.get('cash') or {}).get(key) or {}) for key in ('current', 'after_cut', 'undated')}}


def statement_text(statement):
    """Describe source totals separately from the amount attributable to the cut."""
    def money(value):
        return (format(value/1e6, '.1f').replace('.', ',')+' млн ₽' if abs(value) >= 1e6
                else format(value, ',.2f').replace(',', ' ').replace('.', ',')+' ₽')
    def amount(part, key):
        if part.get(key) is not None:
            return money(part[key])
        known = part.get('known_'+key)
        return 'известная часть '+money(known)+'; полный итог не подтверждён' if known is not None else 'не подтверждено'
    lines = ['Всего в исходной КС-6а: '+amount(statement, 'total'),
             'Работы: '+amount(statement, 'work')+' · материалы: '+amount(statement, 'material')+'.']
    from developaid_contract_period_stream import describe
    lines.extend(describe(statement.get('source_selection'), money))
    if any(statement[key].get('total') != 0 for key in ('after_cut', 'undated')):
        lines.append('В учёте на срез: '+amount(statement['current'], 'total')+
            '; позже среза: '+amount(statement['after_cut'], 'total')+
            '; без подтверждённой даты: '+amount(statement['undated'], 'total')+'.')
    return lines


def presentation(schedule, overlays, cut, positions=(), *, statement=None, source_dates=(), _ticks=None, _include_day='', _headroom_days=0):
    """Geometry shared by the native popup and the export's source commentary."""
    positions = ordered_positions(positions,cut)
    source_dates = source_dates or (statement or {}).get('source_dates') or []
    position_overlays = {line['code']: line['physical'] for line in positions if line.get('physical')}
    ticks = _ticks if _ticks is not None else timeline(schedule, cut, include_day=_include_day,headroom_days=_headroom_days)
    first = gpr.day(ticks[0].get('start')) if ticks else None
    last = gpr.day(ticks[-1].get('finish')) if ticks else None
    length = ((last-first).days+1) if first and last else max((tick.get('finish_day', 0) for tick in ticks), default=0)
    rows = []
    for line in schedule.get('lines') or []:
        parts = []
        for part in segments(line):
            if first and schedule.get('handover_is_day_one') and not part.get('start'):
                continue
            if first and part.get('start'):
                begin, end = (gpr.day(part['start'])-first).days, (gpr.day(part['finish'])-first).days+1
            else:
                begin, end = part.get('start_offset', (part.get('start_day') or 1)-1), part.get('end_offset', part.get('finish_day') or 0)
            if schedule.get('calendar_basis') == 'relative' and 'start_offset' in part and not line.get('relative_anchor_kind'):
                begin, end = part['start_offset'], part['end_offset']
                anchor = gpr.day(gpr.calendar_origin(schedule))
                if first and anchor:
                    begin, end = begin+(anchor-first).days, end+(anchor-first).days
            if end > begin:
                parts.append((begin, end))
        overlay = overlays.get(line['code'])
        progress = physical_progress(line,overlay,cut,source_dates)
        model = reporting.project({**{key:overlay[key] for key in ('reporting_events','reporting_plan_start')
                                      if overlay and key in overlay},**line},progress,parts,
                                  first.isoformat() if first else None,cut)
        if progress and model.get('last_confirmed_at'):
            progress = {**progress,'last_confirmed_at':model['last_confirmed_at'],'age_days':model['age_days']}
        bars = []
        boundary = (gpr.day(cut)-first).days+1 if first and gpr.day(cut) else None
        for begin, end in parts:
            split = min(end, max(begin, boundary)) if boundary is not None else begin
            if split > begin:
                bars.append({'start': begin, 'end': split, 'state': 'unknown'})
            if end > split:
                bars.append({'start': split, 'end': end, 'state': 'plan'})
        rows.append({'code': line['code'], 'name': line['name'], 'start': line.get('start'),
                     'finish': line.get('finish'), 'relative_segments': line.get('relative_segments'),
                     **({'month_note': _month_note(line)} if line.get('month_cells') else {}),
                     'duration_printed': line.get('duration_printed'), 'relative_unit': line.get('relative_unit'),
                     'relative_anchor_kind':line.get('relative_anchor_kind'),
                     'relative_anchor_source':line.get('relative_anchor_source'),
                     'page': line.get('page'), 'bars': bars, 'physical': overlay,
                     'progress': progress, 'deadline_status': deadline_status(line,progress,cut),
                     'reporting': model,
                     **{key: line[key] for key in ('number', 'section', 'position_key', 'gpr_code', 'quantity', 'note', 'physical_audit') if key in line}})
    projected = (presentation({**schedule, 'lines': positions}, position_overlays, cut, source_dates=source_dates, _ticks=ticks)['rows']
                 if positions else [])
    forecasts=[row['reporting'].get('forecast') for row in rows+projected]
    endpoints=[f['finish'] for f in forecasts if f]
    if _ticks is None and endpoints and (not last or max(endpoints)>last.isoformat()):
        expanded=timeline(schedule,cut,include_day=_include_day,headroom_days=_headroom_days,extra_dates=endpoints)
        return presentation(schedule,overlays,cut,positions,statement=statement,source_dates=source_dates,_ticks=expanded)
    return {'schema': PRESENTATION_SCHEMA, 'ticks': ticks, 'length': length, 'start': first.isoformat() if first else None,
            'cut': cut, 'cut_offset': (gpr.day(cut)-first).days if first and gpr.day(cut) else None,
            'rows': rows, 'positions': projected, 'statement': statement,
            'legend': LEGEND, 'colors': COLORS}


def _edition_label(source):
    edition = source.get('edition') or {}
    if not isinstance(edition, dict):
        return 'редакция по исходному документу'
    label = 'ДС' if edition.get('kind') == 'agreement' else 'договор'
    if edition.get('number'):
        label += ' № '+str(edition['number'])
    if gpr.day(edition.get('date')):
        label += ' от '+gpr.day(edition['date']).strftime('%d.%m.%Y')
    return label


def fact_source_dates(comparison):
    summary = comparison.get('statement_summary') or {}
    dates = [gpr.day(value) for value in summary.get('source_dates') or []]
    if not any(dates):
        dates = [gpr.day(act.get('date')) for act in (comparison.get('act_evidence') or {}).get('acts') or []]
    return sorted({value.isoformat() for value in dates if value})


def company_workforce_rows(projection):
    """The PAGE and workbook consume the same server-side company projection."""
    return projection.get('company_rows') if isinstance(projection.get('company_rows'),list) else workforce.company_rows(projection)


def write_company_workforce(book,projection, *, sheet=None, required=False):
    rows = company_workforce_rows(projection)
    if not rows and projection.get('report_input_status') == 'not_loaded':
        rows = [{'date':None,'workers':None,'itr':None,'candidates':[],
                 'reason':projection.get('report_status_note') or workforce.REPORTS_NOT_LOADED}]
    if not rows and required:
        rows = [{'date': None, 'workers': None, 'itr': None, 'candidates': [],
                 'reason': projection.get('reason') or projection.get('report_status_note')
                     or 'Нет сопоставимых данных численности по этому договору.'}]
    if not rows:
        return None
    offset = sheet.max_row + 2 if sheet is not None else 0
    sheet = sheet if sheet is not None else book.create_sheet('Численность подрядчика')
    title = 'Численность подрядчика · '+str(projection.get('contractor') or '')
    scope = 'Записи о подрядчике из отчётов, без распределения по договорам. По нескольким договорам повторно не суммировать. План и отклонение не подтверждены; отсутствие не означает ноль.'
    for index,text in enumerate((title,scope),offset+1):
        cell = sheet.cell(index,1,rds_export._text(text));cell.data_type='s'
        sheet.merge_cells(start_row=index,start_column=1,end_row=index,end_column=8)
        sheet.row_dimensions[index].height=42
    headers=('Дата','План рабочих','Рабочие подрядчика','Отклонение','План ИТР','ИТР подрядчика','Отклонение','Основание / пределы')
    for column,text in enumerate(headers,1):
        cell=sheet.cell(offset+4,column,text);cell.fill=PatternFill('solid',fgColor='1F4E78')
        cell.font=Font(name='Calibri',size=10,bold=True,color='FFFFFF')
    for index,item in enumerate(rows,offset+5):
        annotations = [a for a in projection.get('plan_annotations') or [] if
            gpr.day(item.get('date')) and gpr.day(a.get('start')) and gpr.day(a.get('finish')) and a['start'] <= item['date'] <= a['finish']]
        reason = item['reason']
        if annotations:
            reason += ' В ГПР на эту дату: '+', '.join(dict.fromkeys(a['literal'] for a in annotations))+'. Это подписи отдельных операций; рабочие и ИТР не разделены, бригады не суммируются.'
        elif projection.get('plan_annotations') and gpr.day(item.get('date')):
            reason += ' На эту дату в исходном ГПР нет подписи численности; прежние диапазоны не перенесены.'
        edition = (projection.get('plan_source') or {}).get('edition') or {}
        if edition.get('date') and gpr.day(item.get('date')) and item['date'] < edition['date']:
            reason += ' Дата предшествует текущей редакции ГПР; её историческое действие не подтверждено.'
        values=(gpr.day(item['date']),None,item['workers'],None,None,item['itr'],None,reason)
        for column,value in enumerate(values,1):
            cell=sheet.cell(index,column,rds_export._text(value) if isinstance(value,str) else value)
            if isinstance(value,str):cell.data_type='s'
        sheet.cell(index,1).number_format='dd.mm.yyyy'
        for target,planned,actual in (('D','B','C'),('G','E','F')):
            sheet[target+str(index)]='=IF(COUNT('+planned+str(index)+':'+actual+str(index)+')=2,'+actual+str(index)+'-'+planned+str(index)+',"")'
        sheet.cell(index,8).comment=Comment(json.dumps({'scope':'contractor_unallocated','contract_fact':False,
            'plan':None,'delta':None,'date':item['date'],'candidates':item['candidates'],
            'plan_annotations':annotations,'plan_source':projection.get('plan_source')},ensure_ascii=False),'DevelopAid')
        sheet.row_dimensions[index].height=62
    for cells in sheet:
        for cell in cells:
            cell.alignment=Alignment(wrap_text=True,vertical='top')
            if cell.row not in (5,offset+4):cell.font=Font(name='Calibri',size=10)
    for column,width in zip('ABCDEFGH',(14,15,18,15,13,17,15,66)):
        sheet.column_dimensions[column].width=width
    if offset == 0:
        sheet.auto_filter.ref='A4:H'+str(sheet.max_row)
    annotations = projection.get('plan_annotations') or []
    if annotations:
        sheet.append([])
        sheet.append(['Подписи численности в исходном ГПР — по операциям, не общий план рабочих / ИТР'])
        sheet.merge_cells(start_row=sheet.max_row,start_column=1,end_row=sheet.max_row,end_column=8)
        sheet.row_dimensions[sheet.max_row].height=36
        sheet.append(['Операция','Работа','С','По','Как напечатано','Категория','Область','Источник'])
        for annotation in annotations:
            source = annotation.get('source') or {}
            values = (annotation.get('operation'),annotation.get('name'),gpr.day(annotation.get('start')),
                gpr.day(annotation.get('finish')),annotation.get('literal'),'Люди; рабочие / ИТР не разделены',
                'Одна операция и период. Возможная общая бригада; не суммировать.',
                'ГПР SHA '+str(source.get('sha256') or 'не указан')+' · стр. '+str(source.get('page') or '—')+
                ' · строка '+str(source.get('row') or '—')+' · столбец '+str(source.get('column') or '—'))
            sheet.append(list(values))
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value,str):cell.data_type='s'
                cell.alignment=Alignment(wrap_text=True,vertical='top');cell.font=Font(name='Calibri',size=10)
            for column in (3,4):sheet.cell(sheet.max_row,column).number_format='dd.mm.yyyy'
            sheet.cell(sheet.max_row,8).comment=Comment(json.dumps(annotation,ensure_ascii=False),'DevelopAid')
            sheet.row_dimensions[sheet.max_row].height=72
    sheet.freeze_panes=None
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_setup.orientation='landscape';sheet.page_setup.fitToWidth=1;sheet.page_setup.fitToHeight=0
    return sheet


def _fact_source_label(comparison):
    label = {'ks6a': 'КС-6а', 'ks2': 'КС-2'}.get(comparison.get('source'), 'не определён')
    dates = [gpr.day(value) for value in fact_source_dates(comparison)]
    dates = [value for value in dates if value]
    return label+(' · '+max(dates).strftime('%d.%m.%Y') if dates else '')


def _signature_comment(evidence, budget):
    """An Excel presentation budget never changes the complete source evidence."""
    full=str(evidence or {})
    if len(full)<=budget or not isinstance(evidence,dict) or not isinstance(evidence.get('observations'),list):
        return full
    observations=evidence['observations']
    pages=sorted({x['page'] for x in observations if isinstance(x,dict) and type(x.get('page')) is int and x['page']>0})
    ranges=[]
    for page in pages:
        if ranges and page==ranges[-1][1]+1:
            ranges[-1][1]=page
        else:
            ranges.append([page,page])
    shown=', '.join(str(a) if a==b else str(a)+'–'+str(b) for a,b in ranges[:32]) or 'не определены'
    if len(ranges)>32:
        shown+='; ещё диапазонов: '+str(len(ranges)-32)+'; полный список сохранён в программе'
    summary=('Краткое представление отметок: '+str(evidence.get('state') or 'не определено')+
        '; метод: '+str(evidence.get('method') or 'не определён')+
        '; наблюдений: '+str(len(observations))+'; страниц с отметками: '+str(len(pages))+'.\nСтраницы: '+shown+
        '.\nSHA256 полного неизменённого разбора отметок: '+gpr.digest(evidence)+
        '.\nПолные отметки сохранены в программе и исходном PDF. '+
        ('Криптографическая проверка не проводилась.' if evidence.get('cryptographically_validated') is False else
         'Экспорт не выполняет криптографическую проверку; исходный признак проверки: '+str(evidence.get('cryptographically_validated'))+'.'))
    if len(summary)>budget:
        raise rds_export.ExportProblem('Краткое описание отметок подписи превышает предел комментария Excel.')
    return summary


def _write_daily_plan(book, schedule):
    """Keep the original day values even when the timeline uses multi-day ticks."""
    lines = [line for line in schedule['lines'] if 'daily_plan' in line]
    if not lines:
        return
    dates = {day for line in lines for day in line['daily_plan']}
    if not dates:
        return
    parsed = [gpr.day(day) for day in dates]
    if None in parsed:
        raise rds_export.ExportProblem('Не удалось проверить даты дневного плана ГПР.')
    first = min(parsed)
    count = (max(parsed)-first).days + 1
    if count > 1096 or count * len(lines) > 500000:
        raise rds_export.ExportProblem('Слишком много дневных значений ГПР для одной выгрузки.')
    sheet = book.create_sheet('План по дням')
    sheet.sheet_view.showGridLines = False
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=5)
    sheet['A1'] = 'ГПР · Плановые объёмы по дням из PDF. Пустая ячейка означает отсутствие записи.'
    sheet['A1'].font = Font(bold=True, color='154563')
    sheet.row_dimensions[1].height = 24
    labels = ['Строка ГПР', 'Раздел', 'Работа', 'Ед.', 'Объём ГПР']
    for i, width in enumerate((20, 32, 66, 12, 16), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    for i in range(count):
        labels.append(first + dt.timedelta(days=i))
        sheet.column_dimensions[get_column_letter(len(labels))].width = 15
    for column, label in enumerate(labels, 1):
        cell = sheet.cell(2, column, label)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='175B71')
        if column > 5:
            cell.number_format = 'dd.mm.yyyy'
    for row, line in enumerate(lines, 3):
        for col, key in enumerate(('code', 'section', 'name', 'unit'), 1):
            cell = sheet.cell(row, col, rds_export._text(line.get(key)))
            cell.data_type = 's'
            cell.alignment = Alignment(wrap_text=True, vertical='top')
        sheet.row_dimensions[row].height = min(408, 32 + 15*(len(line['name'])//55))
        sheet.cell(row, 5, rds_export._number(line.get('quantity')))
        for day, value in line['daily_plan'].items():
            if value is not None:
                cell = sheet.cell(row, 6 + (gpr.day(day)-first).days, rds_export._number(value))
                cell.fill = PatternFill('solid', fgColor='D7F0EF')
    sheet.auto_filter.ref = f'A2:E{len(lines)+2}'


def workbook(meta, cached):
    if meta.get('mode') == 'source_review':
        return scan_quote_export.workbook(meta, text=rds_export._text,
            problem=rds_export.ExportProblem, max_bytes=rds_export.MAX_XLSX_BYTES)
    state = cached['gpr']
    if meta.get('mode') == 'withdrawn':
        comparison = cached['rds_comparison']
        binding = cached.get('comparison_export') or {}
        if (not comparison.get('schedule_withdrawn') or comparison.get('estimate_notice') != meta.get('detail')
                or not binding.get('available') or state.get('source') or state.get('schedule')):
            raise rds_export.ExportProblem('Обновите карточку для проверки редакции РДС.')
        book = load_workbook(io.BytesIO(rds_export.workbook(binding, comparison, comparison['rows'])))
        book['РДС — план и факт'].title = 'Выполнение'
        sheet = book.create_sheet('ГПР исключён', 0)
        sheet.column_dimensions['A'].width = 95
        sheet['A1'] = '\n'.join(filter(None, [meta['detail'], meta.get('termination_notice')]))
        sheet['A1'].alignment = Alignment(wrap_text=True)
        sheet.row_dimensions[1].height = 65
        personnel = state.get('workforce') or {}
        tab = workforce.write_sheet(book, personnel)
        if tab is not None:
            tab.title = 'Численность подрядчика'
        write_company_workforce(book, personnel, sheet=tab, required=True)
        return _serialize(book)
    draft = meta.get('mode') == 'preview' and meta.get('draft') is True
    if draft:
        mode, source, schedule, candidate = _export_source(meta['project'], meta['cut'], meta['contract_id'], cached)
        if mode != 'preview' or meta.get('preview_binding') != {
                'source': source, 'schedule_sha256': gpr.digest(schedule), 'candidate': candidate}:
            raise rds_export.ExportProblem('Версия предпросмотра изменилась. Откройте карточку заново перед выгрузкой.')
        # Local render context only. The saved gpr.source/schedule, RDS plan,
        # links, physical facts and workforce remain exactly as in the card.
        state = {**state, 'source': source, 'schedule': schedule, 'overlays': {}}
    comparison = cached.get('rds_comparison') or {}
    rows = comparison.get('rows') or [] if comparison.get('available') else []
    source_meta = cached.get('comparison_export')
    documents = cached.get('documents')
    bound_sources = ([{'sha256': item.get('sha256'), 'title': item.get('title')} for item in documents]
                     if isinstance(documents, list) and all(isinstance(item, dict) for item in documents) else None)
    source_documents = None
    if (isinstance(source_meta, dict) and source_meta.get('schema') == rds_export.SCHEMA
            and source_meta.get('available') is True and bound_sources is not None
            and source_meta.get('source_documents') == bound_sources
            and all(source_meta.get(key) == meta.get(key) for key in ('project', 'cut', 'contract_id'))):
        source_documents = source_meta['source_documents']
    # Local formatter context only; the captured DTO and its bindings stay intact.
    base = rds_export.workbook({**meta, 'layout': LAYOUT, 'source_documents': source_documents},
                              {**comparison, 'layout': LAYOUT, 'rows': rows}, rows)
    book = load_workbook(io.BytesIO(base))
    book.active.title = 'Выполнение'
    if not comparison.get('available'):
        book.active['A4'] = comparison.get('detail') or 'РДС или пригодные данные выполнения не определены.'
    sheet = book.create_sheet('ГПР', 0)
    schedule, overlays = state['schedule'], state.get('overlays') or {}
    positions = ordered_positions(gpr.position_projections(cached, comparison, {} if draft else schedule),meta['cut'])
    display = presentation(schedule, overlays, meta['cut'], positions,
                           source_dates=fact_source_dates(comparison),
                           _include_day=dt.date.today().isoformat(),_headroom_days=14)
    ticks = display['ticks']
    views = {line['code']:line for line in display['rows']+display['positions']}
    if len(ticks) > 1096 or len(schedule['lines'])+len(positions) > 10000:
        raise rds_export.ExportProblem('ГПР слишком большой для одной выгрузки. Проверьте диапазон исходного графика.')
    label = meta.get('label') or {}
    source = state['source']
    def put(row, column, value):
        cell = sheet.cell(row, column, rds_export._text(value) if isinstance(value, str) else value)
        if isinstance(cell.value, str):
            cell.data_type = 's'
        cell.font = Font(name='Calibri', size=10)
        cell.alignment = Alignment(vertical='top', wrap_text=True)
        return cell
    text_rows = ['ГПР · '+(label.get('contract') or 'Договор')+' · '+(label.get('contractor') or ''),
        'Проект: '+meta['project']+' · Редакция ГПР: '+_edition_label(source),
        'Срез: '+gpr.day(meta['cut']).strftime('%d.%m.%Y')+' · Источник выполнения: '+_fact_source_label(comparison),
        reporting.SHORT_LEGEND]
    if meta.get('termination_notice'):
        text_rows.insert(3, meta['termination_notice'])
    if state.get('withdrawal_review'):
        text_rows.insert(3, state['withdrawal_review']['note'])
    if draft and comparison.get('earlier_chart_notice'):
        text_rows.insert(3, comparison['earlier_chart_notice'])
    statement = statement_projection(comparison)
    if statement:
        text_rows[3:3] = ['\n'.join(statement_text(statement))]
    if positions:
        known = sum(line.get('quantity') is not None for line in positions)
        text_rows.append('Объём известен по '+str(known)+' из '+str(len(positions))+
                         ' позиций РДС. Сначала показаны операции с ненулевым выполнением; исходный ГПР — ниже.')
    if schedule.get('assumption'):
        text_rows.append('Основа календарных дат ГПР: '+schedule['assumption'])
    if schedule.get('relative_origin_note'):
        text_rows.append(schedule['relative_origin_note'])
    for condition in schedule.get('start_conditions') or []:
        value=(schedule.get('anchor') or {}).get(condition['field'])
        text_rows.append('Основание начала: '+condition['quote']+' · ГПР, стр. '+str(condition['source']['page'])+
                         '. Указанная дата: '+(value or 'не подтверждена')+'.')
    text_rows.append('Последний известный объём сохраняется до следующего подтверждения и среза; сравнение с планом — на каждый день. Это не даты производства работ.')
    text_rows.append('Сегодня — оранжевая линия; дата среза — чёрная. При совпадении показана одна линия.')
    end_column = max(7, len(ticks)+6)
    for row, text in enumerate(text_rows, 1):
        put(row, 1, text)
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=6)
        sheet.row_dimensions[row].height = (max(42, 6+14*sum(max(1, math.ceil(len(line)/110))
            for line in statement_text(statement))) if statement and row == 4 else
            max(30,14*(1+math.ceil(len(text)/110))))
    source_comment=('Источник SHA256: '+source['sha256']+'\nРедакция: '+str(source['edition'])+
                    '\nОснование начала: '+str(schedule.get('anchor') or {})+'\nПодписание: ')
    sheet['A1'].comment = Comment(rds_export._text(source_comment+
        _signature_comment(state.get('signature_evidence'),32767-len(source_comment))), 'DevelopAid')
    if statement:
        sheet['A4'].comment = Comment(rds_export._text(str(statement)+
            '\nЭто сумма исходного снимка КС-6а, не оплата и не историческая оценка РДС.'), 'DevelopAid')
    today_row = len(text_rows)+1
    today = sheet.cell(today_row, 1)
    cut_day = gpr.day(meta['cut'])
    cut_formula = 'DATE('+str(cut_day.year)+','+str(cut_day.month)+','+str(cut_day.day)+')'
    today.value = '=IF(TODAY()='+cut_formula+',"Сегодня и срез: "&TEXT(TODAY(),"dd.mm.yyyy"),"Сегодня: "&TEXT(TODAY(),"dd.mm.yyyy")&" · срез: '+cut_day.strftime('%d.%m.%Y')+'")'
    if ticks and ticks[0].get('start') and ticks[-1].get('finish'):
        def clock_date(value):
            date = gpr.day(value)
            return 'DATE('+str(date.year)+','+str(date.month)+','+str(date.day)+')'
        today.value += '&IF(OR(TODAY()<'+clock_date(ticks[0]['start'])+',TODAY()>'+clock_date(ticks[-1]['finish'])+')," — вне диапазона календаря; обновите выгрузку","")'
    today.alignment = Alignment(wrap_text=True, vertical='top')
    sheet.merge_cells(start_row=today_row, start_column=1, end_row=today_row, end_column=6)
    sheet.row_dimensions[today_row].height = 30
    header = today_row+2
    for column, text in enumerate(('№', 'Работа / ресурс', 'Начало по плану', 'Окончание по плану',
                                  'Физический объём · 0–100%', 'План / отклонение на срез · источник'), 1):
        put(header, column, text)
    for index, tick in enumerate(ticks, 7):
        put(header, index, tick['label'])
        sheet.column_dimensions[get_column_letter(index)].width = 3.5
    for column in range(1, end_column+1):
        cell = sheet.cell(header, column)
        cell.fill = PatternFill('solid', fgColor='1F4E78')
        cell.font = Font(color='FFFFFF', bold=True, size=9)
    def identity(line,track):
        unlinked_preview_position = draft and line.get('position_key') is not None
        return {'track':track,'position_key':line.get('position_key'),'code':line['code'],
                'source_gpr_code':None if unlinked_preview_position else line.get('gpr_code') or line['code'],
                'section':line.get('section'), 'gpr_sha256':None if unlinked_preview_position else source['sha256']}
    def status_note(row,status):
        if not status:
            return
        cell = sheet.cell(row,6)
        text = status['text']
        if status['state'] == 'overdue_incomplete':
            text = 'Просрочка '+str(status['days_after_planned_finish'])+' дн. · остаток '+format(status['remaining_quantity'],'.15g')+' '+status['unit']+' ('+format(status['remaining_fraction']*100,'.1f')+'%)'
        elif status['state'] == 'overdue_unclosed':
            text = 'Срок истёк; физфакт не подтверждён. '+str(status['days_after_planned_finish'])+' дн. после срока.'
        elif status['state'] == 'deadline_comparison_unconfirmed':
            text = 'Срок прошёл; связь объёма с этим сроком не подтверждена.'
        elif status['state'] == 'not_due':
            text = 'Срок ещё не прошёл.'
        cell.value = str(cell.value or '')+'\n'+text
        if status['state'] in {'overdue_incomplete','overdue_unclosed'}:
            sheet.cell(row,2).font = Font(name='Calibri',size=10,bold=True,color=COLORS['overdue'])
        elif status['state'] in {'overdue_unknown','deadline_comparison_unconfirmed','deadline_passed_unconfirmed'}:
            sheet.cell(row,2).font = Font(name='Calibri',size=10,color='9C6500')
    def write_reporting(row,line):
        view = views[line['code']]
        model = view.get('reporting')
        if not model:
            return
        sheet.cell(row,2).comment.text += '\n'+json.dumps({'reporting':model},ensure_ascii=False)
        for index,bar in reporting.cell_states(model,ticks).items():
            cell = put(row,index+7,'')
            cell.fill = PatternFill('solid',fgColor=COLORS[bar['state']])
            if bar['state']=='overdue_unclosed':
                cell.fill = PatternFill('lightDown',fgColor=COLORS['overdue'],bgColor='FFF2F2')
                cell.border=Border(top=Side(style='thin',color=COLORS['overdue']),bottom=Side(style='thin',color=COLORS['overdue']))
                cell.comment=Comment('Срок истёк; физфакт не подтверждён. Красная штриховка — календарный риск, а не подтверждённый нулевой объём.\n'+json.dumps({
                    **identity(line,'overdue_without_ks_closure'),**bar},ensure_ascii=False),'DevelopAid')
                continue
            checkpoint = next((item for item in model['checkpoints'] if item['date']==bar['report_date']),model['current'])
            title = {'fact':'Известный объём покрывает план','warning':'Известный объём отстаёт от плана',
                     'overdue':'Не завершено после срока ГПР',
                     'closure_unconfirmed':'После срока нет свежего подтверждения завершения'}[bar['state']]
            if bar['range_kind'].startswith('retrospective_'):
                cell.fill = PatternFill('lightDown',fgColor=COLORS[bar['state']],bgColor='FFFFFF')
                title = ('Ретроспективная оценка периода после окончания ГПР по подтверждению от '+bar['report_date']+'. '
                    if bar['range_kind']=='retrospective_overdue_assessment' else
                    'Ретроспективная оценка планового участка по первому отчёту; начало работ не установлено. ')+title
            cell.comment = Comment(title+' · состояние '+bar['state_start']+' — '+bar['state_finish']+
                ' · сравнение на '+str(bar.get('comparison_date') or bar['state_finish'])+
                ' · план '+format(bar['planned_fraction_start']*100,'.1f')+' → '+format(bar['planned_fraction_finish']*100,'.1f')+
                '% · факт '+format(bar['fact_fraction']*100,'.1f')+'% по данным от '+bar['report_date']+'; не даты производства'+'\n'+json.dumps({
                **identity(line,'report_state'),**bar,'checkpoint':checkpoint,'not_actual_dates':True},ensure_ascii=False),'DevelopAid')
            if bar['range_kind'] in {'checkpoint','source_snapshot'}:
                cell.value = '●'
                cell.alignment = Alignment(horizontal='center',vertical='center')
        forecast=model.get('forecast')
        if forecast:
            sheet.cell(row,6).value += '\nПрогноз остатка: '+forecast['finish']+' · '+str(forecast['days'])+' дн.'
            sheet.cell(row,6).comment=Comment(reporting.forecast_text(forecast),'DevelopAid')
            sheet.row_dimensions[row].height=max(sheet.row_dimensions[row].height or 78,110)
            forecast_columns=[]
            for index,tick in enumerate(ticks):
                if tick.get('start') and forecast['start']<=tick['start'] and tick['finish']<=forecast['finish']:
                    forecast_columns.append(index+7)
                    cell=put(row,index+7,'')
                    cell.fill=PatternFill('solid',fgColor=COLORS['forecast'])
                    cell.border=Border(top=Side(style='thin',color=COLORS['overdue']),bottom=Side(style='thin',color=COLORS['overdue']))
                    cell.comment=Comment(reporting.forecast_text(forecast)+'\n'+json.dumps({
                        **identity(line,'forecast'),**forecast},ensure_ascii=False),'DevelopAid')
            if forecast_columns:
                cell=sheet.cell(row,forecast_columns[0])
                cell.value=format(forecast['remaining_fraction']*100,'.1f')+'% → '+forecast['finish']
                cell.alignment=Alignment(horizontal='left',vertical='center',wrap_text=False)
                endpoint=sheet.cell(row,forecast_columns[-1])
                endpoint.border=Border(right=Side(style='medium',color='1F4E78'),top=endpoint.border.top,bottom=endpoint.border.bottom)
            lines=sum(max(1,math.ceil(len(value)/30)) for value in str(sheet.cell(row,6).value or '').splitlines())
            sheet.row_dimensions[row].height=max(sheet.row_dimensions[row].height or 110,min(240,lines*13+8))

    def write_positions(row):
        put(row, 2, 'Физический факт по позициям РДС — отдельно от общего процента конструкции')
        sheet.row_dimensions[row].height = 34
        row += 1
        from developaid_contract_hierarchy import style_row
        section = None
        for line in positions:
            if line.get('section') != section:
                section = line.get('section')
                put(row,2,section or 'Корпус не определён')
                sheet.merge_cells(start_row=row,start_column=2,end_row=row,end_column=6)
                style_row(sheet,row,corpus=True,through=6)
                row += 1
            quantity = line.get('quantity')
            progress = physical_progress(line, line.get('physical'), meta['cut'], fact_source_dates(comparison))
            text = (format(quantity['fact_quantity'], '.15g')+' / '+format(quantity['contract_quantity'], '.15g')+
                    ' '+quantity['unit']+' · '+format(quantity['fraction']*100, '.1f')+'%') if quantity else (line.get('physical_audit') or {}).get('reason') or 'Нет сопоставленного объёма'
            for column, value in enumerate((line['number'], line['name']+'\nИсходный план · Факт: '+text, line.get('start'), line.get('finish'),
                progress['fraction'] if progress else text,
                progress_cell_text(progress)+'\nПодтверждение: '+str(views[line['code']]['reporting'].get('last_confirmed_at') or 'нет')+
                ' · возраст '+str(views[line['code']]['reporting'].get('age_days') if views[line['code']]['reporting'].get('age_days') is not None else '—')+' дн.'), 1):
                put(row, column, value)
            if progress:
                sheet.cell(row, 5).number_format = '0.0%'
                sheet.conditional_formatting.add('E'+str(row), DataBarRule(start_type='num', start_value=0,
                    end_type='num', end_value=1, color=COLORS['fact'], showValue=True))
            sheet.cell(row, 5).comment = Comment(rds_export._text(line['note']+'\n'+progress_text(progress)+
                '\nНакопленный объём не задаёт календарный интервал. Шкала E: 0–100%.'), 'DevelopAid')
            sheet.cell(row,2).comment = Comment(json.dumps(identity(line,'source_plan'),ensure_ascii=False),'DevelopAid')
            status_note(row,views[line['code']].get('deadline_status'))
            for column in range(7, end_column+1):
                sheet.cell(row, column).border = Border(bottom=Side(style='thin', color='DCE6F1'))
            for index, state_name in cell_states(line, ticks, line.get('physical'), meta['cut']).items():
                put(row, index+7, '').fill = PatternFill('solid', fgColor=COLORS[state_name])
            style_row(sheet,row,line.get('number'),through=6)
            sheet.row_dimensions[row].height = min(300,max(78,14*(math.ceil(len(line['name'])/50)+math.ceil(len(text)/50)+3)))
            write_reporting(row,line)
            row += 1
        return row
    row = write_positions(header+1) if positions else header+1
    if positions:
        put(row, 2, "Исходный ГПР — строки и интервалы документа")
        row += 1
    source_first_row = row
    row = source_first_row
    for line in schedule['lines']:
        overlay = overlays.get(line['code'])
        progress = physical_progress(line, overlay, meta['cut'], fact_source_dates(comparison))
        for column, value in enumerate((line['code'], line['name'] + ('\n' + _month_note(line) if line.get('month_cells') else ''), line.get('start'), line.get('finish'),
                 progress['fraction'] if progress else 'Общий % не рассчитан; операции выше' if positions else 'не подтверждён',
                 progress_cell_text(progress)+'\nГПР, стр. '+str(line.get('page') or '—')), 1):
            put(row, column, value)
        if progress:
            sheet.cell(row, 5).number_format = '0.0%'
            sheet.conditional_formatting.add('E'+str(row), DataBarRule(start_type='num', start_value=0,
                end_type='num', end_value=1, color=COLORS['fact'], showValue=True))
        for column in range(7, end_column+1):
            sheet.cell(row, column).border = Border(bottom=Side(style='thin', color='DCE6F1'))
        for index, state_name in cell_states(line, ticks, overlay, meta['cut']).items():
            put(row, index+7, '').fill = PatternFill('solid', fgColor=COLORS[state_name])
        sheet.cell(row, 2).comment = Comment(rds_export._text(str(segments(line))+
            ('\nДлительность, напечатанная в ГПР: '+str(line['duration_printed'])+' '+('мес.' if line.get('month_cells') else str(line.get('relative_unit')))
             if line.get('duration_printed') is not None else '')+
            ('\n'+progress_text(progress) if progress else '\nПригодного отдельного физического показателя нет.')), 'DevelopAid')
        sheet.cell(row,2).comment.text += '\n'+json.dumps(identity(line,'source_plan'),ensure_ascii=False)
        if line.get('relative_anchor_source'):
            condition=line['relative_anchor_source']
            sheet.cell(row,2).comment.text += '\nОснование начала: '+condition['quote']+'; ГПР, стр. '+str(condition['source']['page'])
            if schedule.get('relative_origin_note'):
                sheet.cell(row,2).comment.text += '\n'+schedule['relative_origin_note']
            elif not line.get('start'):
                sheet.cell(row,2).comment.text += '\nСоответствующая дата начала не подтверждена; календарные даты не рассчитаны.'
        status_note(row,views[line['code']].get('deadline_status'))
        write_reporting(row,line)
        row += 1
    row += 2
    for resource in schedule.get('resources') or []:
        put(row, 2, resource['name'])
        put(row, 6, 'Категория: '+resource['category']+'; повторённые строки не суммируются.')
        columns = {column['period']: column for column in schedule.get('columns') or []}
        for value in resource.get('values') or []:
            period = columns.get(value['period']) or {}
            for index, tick in enumerate(ticks, 7):
                matches = (period.get('start_day') and tick.get('start_day') and
                           period['start_day'] <= tick['start_day'] <= period['finish_day'])
                matches = matches or (value.get('start') and tick.get('start') and
                                      tick['start'] <= value['start'] <= tick['finish'])
                if matches:
                    number = value.get('value')
                    put(row, index, str(number['min'])+'–'+str(number['max']) if isinstance(number, dict) else number)
        row += 1
    # TODAY is intentionally dynamic in Excel. Calendar colors remain source
    # plan; date markers are borders, never percentages stretched over dates.
    last_calendar_row = row
    for index, tick in enumerate(ticks, 7):
        if not tick.get('start') or not tick.get('finish'):
            continue
        column = get_column_letter(index)
        area = column+str(header)+':'+column+str(last_calendar_row)
        first_day, last_day = gpr.day(tick['start']), gpr.day(tick['finish'])
        def date_formula(value):
            return 'DATE('+str(value.year)+','+str(value.month)+','+str(value.day)+')'
        sheet.conditional_formatting.add(area, FormulaRule(formula=['AND(TODAY()>='+date_formula(first_day)+
            ',TODAY()<='+date_formula(last_day)+')'], border=Border(left=Side(style='medium', color='D97706'))))
        if tick['start'] <= meta['cut'] <= tick['finish']:
            for marker_row in range(header, last_calendar_row+1):
                cell = sheet.cell(marker_row, min(index+1,end_column))
                cell.border = Border(left=Side(style='medium', color='111111'),top=cell.border.top,right=cell.border.right,bottom=cell.border.bottom)
    row += 2
    details = [LEGEND, schedule.get('assumption') or 'Календарные даты из исходного ГПР.',
        (state.get('workforce') or {}).get('reason') or (state.get('workforce') or {}).get('note')
            or (state.get('staffing') or {}).get('note') or 'Сопоставление численности требует одинакового состава работ.',
        'Видимые отметки ЭДО и подтверждение оператора не являются криптографической проверкой подписи.']
    for condition in state.get('conditions') or []:
        details.append(condition['quote']+' '+condition['note']+
                       (' Расчётный ориентир: '+condition['reference_finish'] if condition.get('reference_finish') else
                        ' Все условия начала работ не подтверждены.'))
    for detail in details:
        put(row+1, 1, detail)
        sheet.merge_cells(start_row=row+1, start_column=1, end_row=row+1, end_column=6)
        sheet.row_dimensions[row+1].height = 44
        row += 1
    personnel = state.get('workforce') or {}
    personnel_sheet = workforce.write_sheet(book, personnel)
    if personnel_sheet is not None:
        personnel_sheet.title = 'Численность подрядчика'
    write_company_workforce(book, personnel, sheet=personnel_sheet, required=True)
    _write_daily_plan(book, schedule)
    for page in book:
        if draft:
            title = page['A1']
            title.value = DRAFT_NOTICE+'\n'+str(title.value or '')
            title.data_type = 's'
            title.font = Font(name='Calibri', size=11, bold=True, color='9C6500')
            title.fill = PatternFill('solid', fgColor='FFF2CC')
            title.alignment = Alignment(vertical='top', wrap_text=True)
            page.row_dimensions[1].height = max(page.row_dimensions[1].height or 0, 105)
            note = json.dumps({'export_mode': 'preview', 'view_only': True,
                'preview_binding': meta['preview_binding'], 'active_gpr_source': cached['gpr'].get('source')}, ensure_ascii=False)
            title.comment = Comment((title.comment.text+'\n' if title.comment else '')+note, 'DevelopAid')
        page.freeze_panes = None
        page.sheet_view.topLeftCell = 'A1'
    book.active = 0
    sheet.column_dimensions['A'].width = 9
    sheet.column_dimensions['B'].width = 55
    for column in ('C', 'D', 'E'):
        sheet.column_dimensions[column].width = 18
    sheet.column_dimensions['F'].width = 30
    sheet.sheet_view.zoomScale = 80
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    return _serialize(book)


def _serialize(book):
    output = io.BytesIO()
    book.save(output)
    from developaid_contract_builder_plan import cache_builder_formulas
    raw = cache_builder_formulas(output.getvalue(),book)
    if len(raw) > rds_export.MAX_XLSX_BYTES:
        raise rds_export.ExportProblem('Excel ГПР превысил допустимый размер.')
    return raw
