"""XLSX presentation of an already completed, owner-bound contract card.

Source values come from the snapshot; only trusted deviation formulas are added.
No source readers or client-provided amounts/formulas are evaluated.
Row tokens bind a canonical snapshot revision, ordinal and row digest.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter

from developaid_contract_rds import LAYOUT, FIELDS, SCHEDULE_REPORTING_SCHEMA, reporting_row
from developaid_contract_fact import _money
import developaid_contract_estimate_discovery as estimate_discovery
import developaid_contract_pending_export as pending_export
import developaid_contract_gpr as gpr
import developaid_contract_scan_quote_export as scan_quote_export
import developaid_contract_scan_quotes as scan_quotes
import developaid_contract_scan_table_observations as scan_tables
import developaid_contract_scan_table_review as scan_table_review
import developaid_contract_scan_rds_review as scan_rds_review

SCHEMA = "contract-rds-plan-fact-export-v12"
# One column map owns ordering, formulas and widths for all monetary components.
EXPORT_FIELDS = FIELDS[:10] + tuple(component+'_'+field for component in ('work','material','combined')
    for field in ('planned','fact','deviation')) + FIELDS[-3:]
COLUMN_INDEX = {field:index+1 for index,field in enumerate(EXPORT_FIELDS)}
MONEY_FIELDS = {component+'_'+field for component in ('work','material','combined')
    for field in ('planned','fact','deviation')}
COLUMN_LABELS = ('№', 'Работа из РДС', 'Ед. изм.', 'Начало ГПР', 'Конец ГПР', 'План, объём',
    'План, % объёма РДС', 'Факт по КС, объём', 'Факт по КС, % объёма РДС', 'Отклонение, объём',
    'План работ, ₽', 'Факт работ по КС, ₽', 'Отклонение работ, ₽',
    'План материалов, ₽', 'Факт материалов по КС, ₽', 'Отклонение материалов, ₽',
    'План всего, ₽', 'Факт всего по КС, ₽', 'Отклонение всего, ₽',
    'На срез: отставание по объёму / дни после срока ГПР',
    'Окончание: прогноз / факт / причина', 'К сроку ГПР: задержка / нижняя граница, дни')
COLUMN_WIDTHS = (9,58,11,13,13,14,13,14,13,15) + (17,)*9 + (26,30,28)

MAX_ROWS = 10_000
MAX_XLSX_BYTES = 8 * 1024 * 1024
FILTERS = {"all": "Все работы и поставки", "behind": "Отстают от плана", "ahead": "Опережают план",
           "overdue": "Срок прошёл", "done": "Завершены", "unknown": "Нужны данные"}


class ExportProblem(ValueError):
    def __init__(self, detail: str, status: int = 409):
        super().__init__(detail)
        self.status = status


def _canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()


def _sha(value) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def bind_snapshot(project: str, cut: str, contract_id: str, result: dict, label: dict) -> dict:
    """Called by the existing documents worker, after JSON encoding its result."""
    comparison = result.get("rds_comparison")
    if isinstance(comparison, dict) and not comparison.get('available'):
        return {'available': False, 'detail': comparison.get('detail') or 'Для выгрузки нужна действующая РДС.'}
    if not isinstance(comparison, dict) or not isinstance(comparison.get("rows"), list):
        return {"available": False, "detail": "Таблица план-факта ещё не подготовлена. Откройте карточку заново."}
    if comparison.get("cut") != cut or result.get("contract_id") != contract_id:
        return {"available": False, "detail": "Таблица не соответствует договору или срезу. Откройте карточку заново."}
    rows = comparison["rows"]
    if len(rows) > MAX_ROWS:
        return {"available": False, "detail": "Таблица слишком большая для выгрузки в один файл."}
    documents = [{"sha256": d.get("sha256"), "title": d.get("title")}
                 for d in result.get("documents") or []]
    context = {"project": project, "cut": cut, "contract_id": contract_id,
               "label": label, "source_documents": documents}
    discoveries = estimate_discovery.visible_previews(result)
    if discoveries:
        context['estimate_discoveries'] = discoveries
    observations = gpr.visible_read_observations(result)
    if observations:
        context['gpr_read_observations'] = observations
    try:
        observations = scan_quotes.visible_previews(result)
    except scan_quotes.QuoteProblem:
        observations = []  # Optional OCR evidence cannot suppress an active financial book.
    if observations:
        context['scan_source_quotes'] = observations
    try:
        table_observations = scan_tables.visible_previews(result)
    except scan_tables.TableProblem:
        table_observations = []
    try:
        scan_table_review.validate_sources(table_observations, context.get('scan_source_quotes') or [])
    except scan_quotes.QuoteProblem:
        table_observations = []  # An optional appendix cannot suppress the active financial book.
    if table_observations:
        context['scan_table_observations'] = table_observations
    context[scan_rds_review.KEY] = scan_rds_review.binding(result, problem=ExportProblem)
    import developaid_contract_relative_start as relative_start
    conditions = relative_start.visible_previews(result)
    if conditions:
        context['relative_start_conditions'] = conditions
    if result.get("source_correction"):
        context["source_correction"] = result["source_correction"]
    if result.get('gpr'):
        context['gpr_binding'] = {key: result['gpr'][key] for key in
            ('project', 'contract_id', 'documents_raw_id', 'document_source_ids', 'guard', 'source')
            if key in result['gpr']}
    revision = _sha({"schema": SCHEMA, **context, 'rds': comparison,
                     'canonical': {key: result.get(key) for key in ('documents', 'plan', 'fact', 'comparison')}})
    return {"schema": SCHEMA, "layout": LAYOUT, "rows_count": len(rows), "scope": "all_active_rds",
            "available": True, **context, "revision": revision,
            "row_tokens": [_sha([revision, index, _sha(row)]) for index, row in enumerate(rows)]}


def select_snapshot(cached: dict, project: str, cut: str, contract_id: str,
                    revision: str, selected_tokens: list[str]) -> tuple[dict, dict, list[dict]]:
    """Resolve selections only against the saved server DTO; never rebuild it."""
    review = scan_quote_export.select_snapshot(cached, project, cut, contract_id,
        revision, 'rds', ExportProblem)
    if review is not None:
        if selected_tokens:
            raise ExportProblem('Проверка скана не содержит расчётных позиций для выбора.')
        return review, cached.get('rds_comparison') or {}, []
    if cached.get("pending"):
        raise ExportProblem("Карточка ещё готовится. Дождитесь её загрузки.")
    meta = cached.get("comparison_export") or {}
    if cached.get("ok") is not True or not meta.get("available"):
        raise ExportProblem(meta.get("detail") or "Таблица недоступна. Откройте карточку договора заново.")
    if (meta.get("project"), meta.get("cut"), meta.get("contract_id")) != (project, cut, contract_id):
        raise ExportProblem("Карточка относится к другому договору или срезу. Откройте её заново.")
    expected = bind_snapshot(project, cut, contract_id, cached, meta.get("label") or {})
    if meta != expected or revision != meta.get("revision"):
        raise ExportProblem("Версия таблицы изменилась. Откройте карточку заново перед выгрузкой.")
    tokens = meta["row_tokens"]
    chosen = set(selected_tokens)
    if len(chosen) != len(selected_tokens) or not chosen <= set(tokens):
        raise ExportProblem("Выбранные строки не относятся к этой версии таблицы.")
    if selected_tokens != tokens:
        raise ExportProblem("Выгрузка содержит всю действующую РДС. Откройте карточку заново перед выгрузкой.")
    return scan_rds_review.resolve(meta, cached), cached["rds_comparison"], cached["rds_comparison"]["rows"]


def require_current_sources(meta):
    if meta.get('gpr_binding'):
        import developaid_contract_gpr as gpr
        import developaid_contract_files as files
        try:
            gpr.require_current(meta['gpr_binding'], verify_pdf=True)
        except files.ContractFilesProblem as exc:
            raise ExportProblem(str(exc)) from None
    correction = meta.get('source_correction')
    if not correction:
        return
    import developaid_contract_ownership as ownership
    try:
        with ownership.read_scope(meta['project'], meta['cut']) as context:
            context.adopt({'logical_ownership': {'read_guard': correction['input_guard']}})
    except (ownership.OwnershipProblem, KeyError):
        raise ExportProblem('Источники карточки изменились. Откройте её заново перед выгрузкой.') from None


def _text(value) -> str:
    text = "" if value is None else str(value)
    if len(text) > 32767 or ILLEGAL_CHARACTERS_RE.search(text):
        raise ExportProblem("Один из текстов таблицы нельзя безопасно записать в Excel.")
    return text


def _number(value):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ExportProblem("В таблице есть неподтверждённое числовое значение. Обновите карточку.")
    return value


def _date(value):
    if value in (None, ""):
        return None
    try:
        if type(value) is not str or dt.date.fromisoformat(value).isoformat() != value:
            raise ValueError
        return dt.date.fromisoformat(value)
    except ValueError:
        raise ExportProblem("В таблице есть непрочитанная дата. Обновите карточку.") from None


def _percent(value) -> str:
    return "" if value is None else f"{_number(value) * 100:.1f}%"


def _single_source_position_comment(meta, comparison, source, comment):
    """Cite only an exact single native source when no composition was supplied."""
    if 'estimate_composition' in comparison or 'source_document' in source:
        return comment
    sha = source.get('source_sha256')
    if type(sha) is not str or len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
        return comment
    if any(type(source.get(key)) is not int or source[key] < 0 for key in ('estimate', 'index')):
        return comment
    documents = meta.get('source_documents')
    if not isinstance(documents, list):
        return comment
    matches = [item for item in documents if isinstance(item, dict) and item.get('sha256') == sha]
    if len(matches) != 1:
        return comment
    title = matches[0].get('title')
    number = source.get('number')
    if type(title) is not str or not title.strip() or type(number) is not str or not number.strip():
        return comment
    if 'source_title' in source and source['source_title'] != title:
        return comment
    return (comment+' Источник позиции РДС: '+title+'; SHA256: '+sha+
            '; индекс расчёта в PDF '+str(source['estimate'])+
            '; индекс позиции '+str(source['index'])+'; исходный номер позиции '+number+
            '. Номер страницы не передан в данные выгрузки.').strip()


def _source_only_position_comment(meta, heading):
    """Describe an unpriced source item without inventing price or lineage."""
    reason = heading.get('unknown_reason') or 'Отдельная стоимость в источнике не указана.'
    comment = ('Исходная позиция РДС. '+reason+
        ' Количество этой записи не принято за объём родительской работы.')
    cells = heading.get('source_cost_cells')
    if isinstance(cells, list) and len(cells) == 6:
        comment += ' Исходные ячейки цены и стоимости: '+json.dumps(cells, ensure_ascii=False)+'.'
    lineage = heading.get('source_document')
    if not isinstance(lineage, dict):
        lineage = {}
    sha = heading.get('source_sha256')
    documents = meta.get('source_documents')
    matches = ([item for item in documents if isinstance(item, dict) and item.get('sha256') == sha]
               if isinstance(documents, list) else [])
    if (type(sha) is not str or len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha)
            or lineage.get('sha256') != sha or len(matches) != 1):
        return comment+' Источник этой записи в данных выгрузки однозначно не определён; ссылка не подставлена.'
    title = lineage.get('filename') or matches[0].get('title') or ''
    comment += ' Источник позиции РДС: '+str(title)+'; SHA256: '+sha
    page = lineage.get('page')
    comment += '; страница '+(str(page) if type(page) is int and page > 0 else 'не прочитана')
    index = lineage.get('estimate_index')
    comment += '; индекс расчёта в PDF '+(str(index) if type(index) is int and index >= 0 else 'не определён')
    return comment+'; исходный номер позиции '+str(heading.get('number') or 'не прочитан')+'.'


def workbook(meta: dict, comparison: dict, rows: list[dict], *, query: str = "", filter: str = "all") -> bytes:
    """One original RDS position per row; qualifications remain in cell comments."""
    if meta.get('mode') == 'source_review':
        if filter != 'all' or query.strip() or rows:
            raise ExportProblem('Проверка скана не содержит расчётных позиций для фильтрации.')
        return scan_quote_export.workbook(meta, text=_text, problem=ExportProblem, max_bytes=MAX_XLSX_BYTES)
    if filter != 'all' or query.strip() or len(rows) > MAX_ROWS or rows != comparison.get('rows') or \
            meta.get('layout') != LAYOUT or comparison.get('layout') != LAYOUT:
        raise ExportProblem('Excel содержит всю действующую РДС; фильтры таблицы ГПР к нему не применяются.')
    book = Workbook()
    sheet = book.active
    sheet.title = 'РДС — план и факт'
    book.properties.creator = 'DevelopAid'
    source_quantity = any(heading.get('source_only_unknown') is True
                          for heading in comparison.get('headings') or [])
    labels = COLUMN_LABELS + (('Количество по РДС',) if source_quantity else ())
    column_count = len(labels)
    label = meta.get('label') or {}

    def put(row, column, value, comment=''):
        cell = sheet.cell(row, column, _text(value) if isinstance(value, str) else value)
        if isinstance(cell.value, str):
            cell.data_type = 's'
        cell.alignment = Alignment(vertical='top', wrap_text=True)
        cell.font = Font(name='Calibri', size=10)
        if comment:
            cell.comment = Comment(_text(comment), 'DevelopAid')
        return cell

    for row, text in enumerate((
        'РДС: план и факт',
        'Проект: '+meta['project']+' · Договор: '+(label.get('contract') or 'номер не подтверждён')+
            (' · '+label['contractor'] if label.get('contractor') else ''),
        'Дата среза: '+_date(meta['cut']).strftime('%d.%m.%Y')+' · Факт: '+
            {'ks2': 'КС-2', 'ks6a': 'КС-6а'}.get(comparison.get('source'), 'источник не определён')),
        1):
        put(row, 1, text)
        sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=column_count)
    sheet['A1'].font = Font(name='Calibri', size=15, bold=True)
    sheet.row_dimensions[2].height = 30
    sheet['A3'].comment = Comment(_text('\n'.join(filter_none([
        comparison.get('source_note'), comparison.get('confirmation', {}).get('message'),
        (comparison.get('ks_reporting') or {}).get('notice'),
        (comparison.get('schedule_reporting') or {}).get('notice'),
        'Пустая ячейка означает неизвестное значение; подтверждённый ноль записан числом 0.',
        'Файл содержит все позиции действующей РДС и не зависит от фильтров таблицы ГПР.',
        *comparison.get('data_gaps', [])]))), 'DevelopAid')
    for first, last, title in ((1, 3, 'Работы РДС'), (4, 5, 'Сроки из ГПР'),
                               (6, 10, 'Физический объём работ'), (11, 13, 'Работы без материалов'),
                               (14, 16, 'Материалы отдельно'), (17, 19, 'Работы и материалы: полный итог'),
                               (20, 20, 'Отставание на срез'), (21, 22, 'Завершение и срок ГПР')):
        put(5, first, title)
        if first != last:
            sheet.merge_cells(start_row=5, start_column=first, end_row=5, end_column=last)
    if source_quantity:
        put(5, column_count, 'Исходный документ')
    for column, text in enumerate(labels, 1):
        put(6, column, text)
    source_quantity_notice = ('Количество из исходного документа. Само по себе оно не подтверждает выполнение '
                              'и не задаёт план на дату')
    if source_quantity:
        sheet.cell(6, column_count).comment = Comment(source_quantity_notice, 'DevelopAid')
    for row in (5, 6):
        for cell in sheet[row]:
            cell.fill = PatternFill('solid', fgColor='1F4E78')
            cell.font = Font(name='Calibri', size=10, bold=True, color='FFFFFF')
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    sheet.row_dimensions[5].height = 26
    sheet.row_dimensions[6].height = 60
    sheet['B6'].comment = Comment(_text('Действующая РДС: '+comparison.get('estimate_title', '')+
                                      '. Позиции и их порядок сохранены из этой редакции.'), 'DevelopAid')
    date_comment = comparison.get('date_assumption') or 'Даты взяты из отдельной принятой строки ГПР.'
    if comparison.get('legal_deadline'):
        date_comment += ' Срок договора: '+_date(comparison['legal_deadline']).strftime('%d.%m.%Y')+'. Это отдельный юридический срок.'
    for column in (4, 5):
        sheet.cell(6, column).comment = Comment(_text(date_comment), 'DevelopAid')
    plan_comment = comparison.get('plan_assumption') or ''
    if comparison.get('remaining_start'):
        plan_comment += ' Учёт оставшихся работ с '+_date(comparison['remaining_start']).strftime('%d.%m.%Y')+'.'
        if comparison.get('remaining_source'):
            plan_comment += ' Источник: '+comparison['remaining_source']+'.'
    sheet['F6'].comment = Comment(_text(plan_comment), 'DevelopAid')
    sheet['H6'].comment = Comment('Объём работы, учтённый по загруженным КС, в единице РДС. Для отсутствующей позиции прочитанных КС-2 учтено 0; это не подтверждённый физический ноль на площадке. Количество поставленного материала сюда не прибавляется и из стоимости не выводится.', 'DevelopAid')
    for component in ('work','material','combined'):
        sheet.cell(6,COLUMN_INDEX[component+'_planned']).comment = Comment(_text(plan_comment+' План соответствующего компонента стоимости по действующей РДС.'), 'DevelopAid')
    evidence = comparison.get('act_evidence') or {}
    fact_comment = 'Стоимость соответствующего компонента по принятому расчёту РДС. Это не оплаты. '+(comparison.get('fact_assumption') or '')
    if evidence.get('total') is not None:
        fact_comment += ' Итоги загруженных актов по самим документам: '+_money(_number(evidence['total']))+'. Это отдельная сверка, а не факт каждой позиции по РДС.'
    for component,label in (('work','Только работы, без материалов.'),('material','Только материалы, отдельно от монтажа.'),('combined','Полный итог: работы и материалы.')):
        sheet.cell(6,COLUMN_INDEX[component+'_fact']).comment = Comment(_text(label+' '+fact_comment+' Неизвестный компонент не обнуляется и не скрывает известный другой.'), 'DevelopAid')
    sheet.cell(6,COLUMN_INDEX['day_deviation']).comment = Comment('По подтверждённому физическому объёму: отставание минус опережение; плюс — отставание, минус — опережение. '
        'Если такой показатель неизвестен, но срок ГПР прошёл, показаны дни после срока с прямой подписью о неподтверждённом завершении по КС. '
        'Эти дни не подменяют физическое отставание и не являются юридической просрочкой договора.', 'DevelopAid')
    for column in ('G6', 'I6'):
        sheet[column].comment = Comment('100% — полное физическое количество этой позиции РДС. '
            'План и факт делятся каждый на это количество, не на рубли и не друг на друга. '
            'Перевыполнение может быть больше 100%; без положительного количества РДС процент неизвестен.', 'DevelopAid')
    sheet.cell(6,COLUMN_INDEX['forecast_finish']).comment = Comment('Незавершённая работа: условный прогноз существующего расчёта ГПР с сохранением текущего отставания. '
        'Завершённая: фактический конец последнего периода КС. Только отдельная физическая позиция с единственной полной связью ГПР; '
        'без такого источника указана причина неизвестной даты. При нулевом объёме положительный темп и дата не выводятся из плана. '
        'Это не обещанная дата. '+date_comment, 'DevelopAid')
    sheet.cell(6,COLUMN_INDEX['forecast_delay_days']).comment = Comment('Дата в предыдущей графе минус окончание этой позиции по ГПР: плюс — задержка, минус — раньше срока. '
        'Без прогноза после срока может быть показана нижняя граница. Подпись «без подтверждения по КС» означает период после срока без '
        'подтверждённого завершения, а не доказанную физическую просрочку. Нижняя граница не задаёт дату окончания. '
        'Это отдельный показатель от опережения/отставания по объёму и от юридической просрочки договора.', 'DevelopAid')
    headings = {}
    for heading in comparison.get('headings') or []:
        headings.setdefault(heading['before_position'], []).append(heading)
    excel_row = 6
    def write_heading(heading):
        nonlocal excel_row
        excel_row += 1
        put(excel_row, 1, heading.get('number') or '')
        heading_comment = ''
        if heading.get('source_only_unknown') is True:
            heading_comment = _source_only_position_comment(meta, heading)
            put(excel_row, 3, heading.get('unit') or '')
            put(excel_row, column_count, _number(heading.get('quantity')), source_quantity_notice)
        elif heading.get('source_section_unknown') is True:
            heading_comment = 'Исходный заголовок РДС. '+(heading.get('unknown_reason') or
                'Граница раздела не подтверждена; принадлежность следующих работ не определена.')
        elif heading.get('quantity') is not None and heading.get('unit'):
            heading_comment = 'Объём по заголовку РДС: '+format(_number(heading['quantity']), 'g').replace('.', ',')+' '+heading['unit']+'. Объёмы отдельных операций в него не складываются.'
        put(excel_row, 2, heading.get('name') or '', heading_comment)
        from developaid_contract_hierarchy import style_row
        style_row(sheet, excel_row, heading.get('number'), corpus=not heading.get('number'))
    for ordinal, original in enumerate(rows):
        source = reporting_row(original)
        schedule_report = source.get('schedule_reporting') or {}
        if schedule_report.get('schema') != SCHEDULE_REPORTING_SCHEMA:
            schedule_report = {}
        for heading in headings.get(ordinal, []):
            write_heading(heading)
        excel_row += 1
        for column, field in enumerate(EXPORT_FIELDS, 1):
            value = source.get(field)
            measure = schedule_report.get({'day_deviation': 'current', 'forecast_finish': 'finish',
                                           'forecast_delay_days': 'delay'}.get(field)) or {}
            if measure:
                value = measure.get('value') if measure.get('value') is not None else measure.get('text')
            if field in ('start', 'finish') or (field == 'forecast_finish' and not (measure and measure.get('kind') == 'unknown')):
                value = _date(value)
            elif column >= 6 and not (measure and measure.get('kind') == 'unknown'):
                value = _number(value)
            comment = measure.get('basis') or (source.get('comments') or {}).get(field) or ''
            lineage = source.get('source_document') or {}
            if (field == 'name' and (comparison.get('estimate_composition') or {}).get('state') == 'known'
                    and lineage.get('sha256') == source.get('source_sha256') and lineage.get('sha256')):
                comment = (comment+' Источник позиции РДС: '+str(lineage.get('filename') or lineage.get('title') or '')+
                    '; SHA256: '+lineage['sha256']+'; приложение № '+str(lineage.get('annex') or 'не прочитано')+
                    '; страница '+str(lineage['page'] if lineage.get('page') is not None else 'не прочитана')+
                    '; индекс расчёта в PDF '+str(lineage['estimate_index'])+
                    '; исходный номер позиции '+str(lineage.get('position_number') or 'не прочитан')+'.').strip()
            elif field == 'name':
                comment = _single_source_position_comment(meta, comparison, source, comment)
            if column in (4, 5) and value is not None:
                comment = (comment+' '+date_comment).strip()
            cell = put(excel_row, column, value, comment)
            if field in ('start', 'finish', 'forecast_finish'):
                cell.number_format = 'dd.mm.yyyy'
            elif field in MONEY_FIELDS:
                cell.number_format = '#,##0.00;[Red]-#,##0.00;0.00'
            elif field in ('plan_quantity', 'fact_quantity', 'quantity_deviation'):
                cell.number_format = '#,##0.###;[Red]-#,##0.###;0'
            elif field in ('plan_quantity_ratio', 'fact_quantity_ratio'):
                cell.number_format = '0.0%;[Red]-0.0%;0.0%'
            elif field == 'day_deviation':
                cell.number_format = '[Red]+0;-0;0'
                if measure.get('kind') in ('gpr_deadline_elapsed_incomplete', 'gpr_deadline_elapsed_unconfirmed'):
                    suffix = 'объём по КС не завершён' if measure['kind'].endswith('_incomplete') else 'завершение по КС не подтверждено'
                    cell.number_format = '"Срок прошёл "0" дн.; '+suffix+'"'
            elif field == 'forecast_delay_days':
                cell.number_format = '[Red]+0;-0;0'
                if measure.get('kind') in ('ks_quantity_lower_bound', 'ks_closure_lower_bound'):
                    suffix = ' по незакрытому объёму КС' if measure['kind'] == 'ks_quantity_lower_bound' else ' без подтверждения завершения по КС'
                    cell.number_format = '"не менее "0" дн.'+suffix+'"'
            if measure.get('kind') == 'unknown':
                cell.number_format = 'General'
        letters = {field:get_column_letter(column) for field,column in COLUMN_INDEX.items()}
        def difference(actual,planned):
            a,b=letters[actual]+str(excel_row),letters[planned]+str(excel_row)
            return f'=IF(COUNT({b},{a})<2,"",{a}-{b})'
        formulas = {COLUMN_INDEX['quantity_deviation']:difference('fact_quantity','plan_quantity')}
        for component in ('work','material','combined'):
            formulas[COLUMN_INDEX[component+'_deviation']] = difference(component+'_fact',component+'_planned')
        if not schedule_report or schedule_report['delay']['kind'] in ('actual','forecast'):
            finish,deadline=letters['forecast_finish']+str(excel_row),letters['finish']+str(excel_row)
            formulas[COLUMN_INDEX['forecast_delay_days']]=f'=IF(OR({finish}="",{deadline}=""),"",{finish}-{deadline})'
        for column,formula in formulas.items():
            cell=sheet.cell(excel_row,column,formula)
            if column != COLUMN_INDEX['forecast_delay_days']:
                old=cell.comment.text if cell.comment else ''
                cell.comment=Comment('Учтённый факт минус план того же показателя, когда оба числа известны. '+old,'DevelopAid')
        from developaid_contract_hierarchy import style_row
        style_row(sheet, excel_row, source.get('number'))
        sheet.row_dimensions[excel_row].height = min(90, max(60 if schedule_report else 30,
            14*(len(str(source.get('name') or ''))//48+1)))
    # A source-only item may be the last physical row of the RDS. It is not a
    # priced row, so the ordinary priced-position loop never visits its slot.
    for heading in headings.get(len(rows), []):
        write_heading(heading)
    widths = COLUMN_WIDTHS + ((18,) if source_quantity else ())
    for column, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = None
    sheet.auto_filter.ref = f'A6:{get_column_letter(column_count)}{excel_row}'
    sheet.print_title_rows = '5:6'
    sheet.print_options.horizontalCentered = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    statement=comparison.get('statement_summary') or {}
    if statement:
        excel_row+=2
        raw=(statement.get('cash') or {}).get('source') or {}
        put(excel_row,2,'Сверка исходной КС-6а — денежное закрытие, не оплата')
        from developaid_contract_period_stream import describe
        for text in describe(statement.get('source_selection'), _money):
            excel_row+=1
            put(excel_row,2,text)
            sheet.merge_cells(start_row=excel_row,start_column=2,end_row=excel_row,end_column=len(EXPORT_FIELDS))
            sheet.row_dimensions[excel_row].height=48
        for key,label in (('work','Работы по исходной КС-6а'),('material','Материалы по исходной КС-6а'),('total','Всего по исходной КС-6а')):
            excel_row+=1;put(excel_row,2,label)
            put(excel_row,COLUMN_INDEX[{'work':'work_fact','material':'material_fact','total':'combined_fact'}[key]],_number(raw.get(key)),statement.get('date_basis') or '').number_format='#,##0.00'
        excel_row+=1;put(excel_row,2,'База той же ведомости')
        put(excel_row,COLUMN_INDEX['combined_fact'],_number(statement.get('planned')),statement.get('ratio_basis') or '').number_format='#,##0.00'
        put(excel_row,COLUMN_INDEX['combined_deviation'],_number(statement.get('ratio')),statement.get('ratio_unknown_reason') or statement.get('ratio_basis') or '').number_format='0.00%'
        historical=statement.get('historical') or {};current=statement.get('current') or {}
        for label,value,reason in [('Оценка по редакциям периодов',historical.get('total'),historical.get('basis')),
            ('Известная часть исторической оценки',historical.get('known_total'),historical.get('basis')),
            ('Вклад текущей РДС в сопоставленной части',current.get('counted'),current.get('basis'))]:
            excel_row+=1;put(excel_row,2,label);put(excel_row,COLUMN_INDEX['combined_fact'],_number(value),reason or '').number_format='#,##0.00'
        excel_row+=1;put(excel_row,2,'База сопоставленной текущей РДС')
        put(excel_row,COLUMN_INDEX['combined_fact'],_number(current.get('amount')),current.get('basis') or '').number_format='#,##0.00'
        put(excel_row,COLUMN_INDEX['combined_deviation'],_number(current.get('readiness')),'Готовность только сопоставленной части; не доля полной цены договора.').number_format='0.00%'
        excel_row+=1
        note='Данные ведомости: '+', '.join(statement.get('source_dates') or [])+'. '+(statement.get('notice') or '')
        if statement.get('preliminary'):note+=' Даты части актов предварительные, получены из подписания.'
        put(excel_row,2,note);sheet.merge_cells(start_row=excel_row,start_column=2,end_row=excel_row,end_column=len(EXPORT_FIELDS))
        sheet.row_dimensions[excel_row].height=32
    sheet.print_area = f'A1:{get_column_letter(column_count)}{excel_row}'
    sheet.oddFooter.center.text = 'Страница &P из &N'
    pending_export.append_review_sheet(book, meta.get('estimate_discoveries') or [],
        text=_text, number=_number, problem=ExportProblem)
    pending_export.append_gpr_review_sheet(book, meta.get('gpr_read_observations') or [],
        text=_text, number=_number, problem=ExportProblem)
    scan_quote_export.append_scan_review_sheets(book,meta,meta.get('scan_source_quotes') or [],
        text=_text,problem=ExportProblem)
    pending_export.append_relative_start_conditions(book, meta.get('relative_start_conditions') or [],
        text=_text, problem=ExportProblem)
    output = io.BytesIO()
    book.save(output)
    from developaid_contract_builder_plan import cache_builder_formulas
    raw = cache_builder_formulas(output.getvalue(),book)
    if len(raw) > MAX_XLSX_BYTES:
        raise ExportProblem('Файл слишком большой для выгрузки.')
    return raw


def filter_none(values):
    return [value for value in values if value]
