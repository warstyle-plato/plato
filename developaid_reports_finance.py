"""A source-bound view of saved FM results, never a workbook calculator."""
from __future__ import annotations

import hashlib
import datetime
from html import escape
import io
import json
import math
import re

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

import developaid_finance_allocations as allocations
import developaid_management_report as report_renderer
import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
import developaid_monitor_dashboard as dashboard
import developaid_reports_finance_table as report_table

SHEET = dashboard.FINANCE_MODEL_SHEET
MAX_SOURCE_BYTES = 32 * 1024 * 1024
MAX_ROWS, MAX_COLUMNS = 2000, 256
KPI = (
    ('receipts', 'ИТОГО ПОСТУПЛЕНИЯ ПРОЕКТА', 'Поступления проекта', 'money'),
    ('profit', 'ЧИСТАЯ ПРИБЫЛЬ', 'Чистая прибыль', 'money'),
    ('npv_project', 'NPV проекта', 'NPV проекта', 'money'),
    ('npv_equity', 'NPV FCFE', 'NPV капитала собственника · FCFE', 'money'),
    ('irr_project', 'IRR (проекта)', 'Доходность проекта · IRR', 'percent'),
    ('irr_equity', 'IRR FCFE', 'Доходность капитала собственника · IRR FCFE', 'percent'),
)


def _norm(value):
    return re.sub(r'\s+', ' ', str(value or '').casefold().replace('ё', 'е')).strip()


def _number(value):
    try:
        return float(value) if type(value) in (int, float) and math.isfinite(value) else None
    except OverflowError:
        return None


def _metadata_digest(meta):
    return hashlib.sha256(json.dumps(meta, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode()).hexdigest()


def source_pin(project):
    """The FM unit declaration can change while the XLSX bytes stay equal."""
    with allocations.source_lock(project):
        path = dashboard._finance_file(project)
        digest = (hashlib.sha256(path.read_bytes()).hexdigest()
                  if path.is_file() and path.stat().st_size <= MAX_SOURCE_BYTES else None)
        return {'source_sha256': digest, 'metadata_sha256': _metadata_digest(monitor.finance_baseline_meta(project))}


def saved_model(raw: bytes, baseline: dict, *, include_cashflow=False) -> dict:
    """Read the source REPORT and saved KPI without a hidden full-cashflow DOM.

    REPORT keeps every source column without choosing a scenario or applying
    the cashflow's monetary scale. KPI units still require the native baseline.
    The optional full cashflow is for explicit source inspection only.
    """
    comp = baseline.get('budget_composition') or {}
    units = comp.get('unit_evidence') or {}
    scale = comp.get('unit_scale') if units.get('state') == 'observed' else None
    empty = {'metrics': [], 'summary': None, 'report': report_table._missing('Исходная финмодель недоступна.')}
    if len(raw) > MAX_SOURCE_BYTES:
        return empty
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        primary = report_table.saved_report(raw, book=book)
        empty['report'] = primary
        if scale not in (1., 1000., 1000000.):
            return empty
        if SHEET not in book.sheetnames:
            return empty
        sheet = book[SHEET]
        if (type(sheet.max_row) is not int or type(sheet.max_column) is not int
                or not 1 <= sheet.max_row <= MAX_ROWS or not 1 <= sheet.max_column <= MAX_COLUMNS):
            return empty
        grid = list(sheet.iter_rows(max_row=sheet.max_row, max_col=sheet.max_column))
        headers = []
        for index, row in enumerate(grid):
            labels = [_norm(c.value) for c in row]
            if {'итого', 'факт', 'план'} <= set(labels):
                if any(labels.count(label) != 1 for label in ('итого', 'факт', 'план')):
                    return empty
                headers.append((index, labels.index('итого')))
        if len(headers) != 1:
            return empty
        header, total = headers[0]
        metrics = []
        for key, source_label, label, kind in KPI:
            rows = [r for r in grid[header + 1:] if len(r) > 3 and _norm(r[3].value) == _norm(source_label)]
            cell = rows[0][total] if len(rows) == 1 and len(rows[0]) > total else None
            value = _number(cell.value) if cell is not None else None
            percentage_unconfirmed = (kind == 'percent' and cell is not None
                                      and _percent_format(cell.number_format, cell.value) != 'percent')
            if percentage_unconfirmed:
                value = None  # A bare number does not establish a percentage unit.
            if kind == 'money' and value is not None:
                value = _number(value * scale)
            metrics.append({'key': key, 'label': label, 'kind': kind,
                            'value': value,
                            'cell': getattr(cell, 'coordinate', None),
                            'source_label': source_label,
                            'reason': ('В модели несколько строк с таким итогом.' if len(rows) > 1 else
                                       'Процентная единица показателя в модели не подтверждена.' if percentage_unconfirmed else
                                       'Значение не сохранено в загруженной модели.') if value is None else ''})
        summary = None
        if include_cashflow:
            formulas = _formula_presence(raw)
            if formulas is None:
                return empty
            summary = _saved_summary(grid, header, scale, formulas)
        return {'metrics': metrics, 'summary': summary, 'report': primary}
    finally:
        book.close()


def saved_metrics(raw: bytes, baseline: dict) -> list[dict]:
    return saved_model(raw, baseline)['metrics']


def _formula_presence(raw):
    """Keep only coordinates, never formula text, from the same immutable bytes."""
    source = load_workbook(io.BytesIO(raw), read_only=True, data_only=False)
    try:
        if SHEET not in source.sheetnames:
            return None
        sheet = source[SHEET]
        if (type(sheet.max_row) is not int or type(sheet.max_column) is not int
                or not 1 <= sheet.max_row <= MAX_ROWS or not 1 <= sheet.max_column <= MAX_COLUMNS):
            return None
        return {(r, c) for r, row in enumerate(sheet.iter_rows(max_row=sheet.max_row, max_col=sheet.max_column))
                for c, cell in enumerate(row) if getattr(cell, 'data_type', None) == 'f'}
    finally:
        source.close()


def _percent_format(number_format, value):
    """Identify the active numeric section without interpreting literal units.

    Conditional sections and unusual percent controls remain qualified source
    numbers. Quoted/escaped characters and locale/currency brackets never turn
    a number into a percentage. This is not a general Excel format renderer.
    """
    sections = [{'percent': 0, 'literal': 0, 'uncertain': False, 'conditional': False}]
    quoted = False
    fmt, i = str(number_format or ''), 0
    while i < len(fmt):
        char, section = fmt[i], sections[-1]
        if char == '\\':
            if i + 1 == len(fmt):
                return 'unknown'
            section['literal'] += int(fmt[i + 1] == '%')
            i += 2
            continue
        if char == '"':
            quoted = not quoted
        elif quoted:
            section['literal'] += int(char == '%')
        elif char == '[':
            end = fmt.find(']', i + 1)
            if end < 0:
                return 'unknown'
            content = fmt[i + 1:end]
            section['conditional'] |= bool(re.match(r'\s*[<>=]', content))
            section['uncertain'] |= '%' in content
            i = end
        elif char == ']':
            return 'unknown'
        elif char in '_*':
            if i + 1 == len(fmt):
                return 'unknown'
            section['uncertain'] |= fmt[i + 1] == '%'
            i += 1
        elif char == ';':
            sections.append({'percent': 0, 'literal': 0, 'uncertain': False, 'conditional': False})
        elif char == '%':
            section['percent'] += 1
        i += 1
    if quoted or len(sections) > 4 or any(s['conditional'] for s in sections[:3]):
        return 'unknown'
    number = _number(value)
    if number is None and len(sections) > 1:
        return 'unknown'
    index = (1 if number is not None and number < 0 and len(sections) >= 2 else
             2 if number == 0 and len(sections) >= 3 else 0)
    selected = sections[index]
    if selected['uncertain']:
        return 'unknown'
    if selected['percent'] == 1 and not selected['literal']:
        return 'percent'
    if selected['literal'] == 1 and not selected['percent']:
        return 'literal'
    return 'unknown' if selected['percent'] or selected['literal'] else 'number'


def _saved_text(cell):
    """Format a saved cell, without inferring the financial meaning of a row."""
    value = cell.value
    if value is None or value == '':
        return '—'
    if isinstance(value, datetime.datetime) and value.time() != datetime.time():
        return value.strftime('%d.%m.%Y %H:%M:%S') + (f'.{value.microsecond:06d}'.rstrip('0') if value.microsecond else '')
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.strftime('%d.%m.%Y')
    if isinstance(value, bool):
        return 'Да' if value else 'Нет'
    if type(value) in (int, float):
        number = _number(value)
        if number is None:
            return 'Нет данных'
        kind = _percent_format(cell.number_format, value)
        if kind == 'percent':
            return f'{number * 100:.12g}%'.replace('.', ',')
        return str(value).removesuffix('.0').replace('.', ',') + ('%' if kind == 'literal' else '')
    return str(value)


def _saved_summary(grid, header, scale, formulas):
    # Keep every populated column and every labelled/populated source row. No
    # expense-code filter, scenario selection, subtotal or financial arithmetic.
    columns = [index for index in range(len(grid[header]))
               if any(index < len(row) and (row[index].value is not None or (r, index) in formulas)
                      for r, row in enumerate(grid) if r >= max(0, header - 1))]
    headings = []
    for index in columns:
        cell = grid[header][index]
        label = _saved_text(cell) if cell.value is not None else 'Колонка ' + get_column_letter(index + 1)
        previous = grid[header - 1][index] if header else None
        if previous is not None and _norm(previous.value) in {'факт', 'план'}:
            label = str(previous.value) + ' · ' + label
        headings.append({'label': label, 'column': get_column_letter(index + 1),
                         'cell': get_column_letter(index + 1) + str(header + 1)})
    rows = []
    for row_number, row in enumerate(grid[header + 1:], header + 2):
        if not any(cell.value is not None or (row_number - 1, index) in formulas
                   for index, cell in enumerate(row)):
            continue
        rows.append({'row': row_number, 'cells': [
            {'cell': get_column_letter(index + 1) + str(row_number), 'text': _saved_text(row[index]),
             'missing': row[index].value is None,
             'missing_formula': row[index].value in (None, '') and (row_number - 1, index) in formulas,
             'format_note': ('Единица из формата ячейки не подтверждена; показано сохранённое число.'
                             if _number(row[index].value) is not None
                             and _percent_format(row[index].number_format, row[index].value) == 'unknown' else ''),
             'error': getattr(row[index], 'data_type', None) == 'e'} for index in columns]})
    preamble = [{'cell': get_column_letter(c + 1) + str(r + 1), 'text': _saved_text(cell),
                 'missing_formula': cell.value in (None, '') and (r, c) in formulas}
                for r, row in enumerate(grid[:header]) for c, cell in enumerate(row)
                if cell.value is not None or (r, c) in formulas]
    return {'sheet': SHEET, 'unit': {1.: 'руб.', 1000.: 'тыс. руб.', 1000000.: 'млн руб.'}[scale],
            'columns': headings, 'rows': rows, 'preamble': preamble}


def _summary_html(summary):
    if not summary:
        return '<p class="missing">Полная таблица финмодели не распознана однозначно. Она доступна в исходном файле.</p>'
    out = ['<section class="executive-finance-summary"><h3>Полная сводная таблица финмодели</h3>',
           '<p class="note">Лист ' + escape(summary['sheet']) + '. Денежные суммы — ' + escape(summary['unit'])
           + ', как в исходной модели. Проценты и даты сохраняют единицы своих ячеек. '
           'Показаны сохранённые значения; формулы не пересчитываются. '
           '«—» означает отсутствие сохранённого значения, а не ноль. '
           'Ячейки с формулой без сохранённого результата остаются в таблице и отмечены отдельно.</p>']
    if summary['preamble']:
        out.append('<details class="executive-topic"><summary>Заголовки и примечания исходного листа</summary><ul>')
        out.extend('<li>' + escape(item['cell']) + ': ' + escape(item['text'])
                   + (' · Формула без сохранённого результата.' if item['missing_formula'] else '') + '</li>'
                   for item in summary['preamble'])
        out.append('</ul></details>')
    out.append('<div class="executive-table-scroll" tabindex="0" role="region" '
               'aria-label="Полная сводная таблица финмодели, прокрутка по горизонтали">'
               '<table class="executive-finance-table"><caption>Все строки и периоды листа '
               + escape(summary['sheet']) + '</caption><thead><tr><th scope="col">Строка</th>')
    out.extend('<th scope="col" data-source-cell="' + escape(col['cell'], quote=True) + '">'
               + escape(col['label']) + '<small>' + escape(col['column']) + '</small></th>' for col in summary['columns'])
    out.append('</tr></thead><tbody>')
    for row in summary['rows']:
        out.append('<tr data-source-row="' + str(row['row']) + '"><th scope="row">' + str(row['row']) + '</th>')
        for cell in row['cells']:
            reason = ('Формула без сохранённого результата.' if cell['missing_formula'] else
                      'В исходной ячейке нет сохранённого значения.' if cell['missing'] else
                      'В исходной ячейке сохранена ошибка Excel.' if cell['error'] else '')
            out.append('<td data-source-cell="' + escape(cell['cell'], quote=True) + '"'
                       + (' title="' + escape(reason, quote=True) + '"' if reason else '') + '>'
                       + escape(cell['text'])
                       + ('<small class="executive-finance-cell-note">Формула без сохранённого результата.</small>' if cell['missing_formula'] else '')
                       + ('<small class="executive-finance-cell-note">' + escape(cell['format_note']) + '</small>' if cell['format_note'] else '') + '</td>')
        out.append('</tr>')
    out.append('</tbody></table></div></section>')
    return ''.join(out)


def _card(label, value, note='', key=''):
    return ('<div class="executive-finance-metric" data-finance-metric="' + escape(key, quote=True) + '">'
            '<p class="executive-eyebrow">' + escape(label) + '</p><p class="executive-finance-value">'
            + escape(value) + '</p><p class="executive-finance-note">' + escape(note) + '</p></div>')


def render(metrics, budget, summary=None, primary=None):
    cards = _card(budget['label'], budget['value'], budget.get('note', ''), 'budget')
    details = ''
    for metric in metrics:
        value = metric['value']
        text = ('Нет данных' if value is None else report_renderer._rub(value)
                if metric['kind'] == 'money' else f'{value * 100:.1f}%'.replace('.', ','))
        note = metric['reason']
        if not note:
            note = ('За весь горизонт модели. Плановый итог, не фактические продажи.' if metric['key'] == 'receipts' else
                    'Сохранённый итог модели, с учётом её допущений.')
        card = _card(metric['label'], text, note, metric['key'])
        if metric['key'] in {'receipts', 'profit'}: cards += card
        else: details += card
    return (report_table.render_report(primary or report_table._missing('Основной свод финмодели недоступен.'))
            + ('<details class="executive-topic executive-finance-cashflow"><summary>Денежный поток · '
               + escape(SHEET) + '</summary>' + _summary_html(summary) + '</details>' if summary else '')
            + '<details class="executive-topic executive-finance-highlights"><summary>Ключевые итоги модели</summary>'
            '<div class="executive-finance-grid">' + cards + '</div>'
            + ('<details class="executive-topic executive-finance-efficiency"><summary>Эффективность модели</summary>'
               '<p>NPV и IRR приведены по допущениям исходной книги. Проект и капитал собственника '
               'показаны отдельно. Ставки дисконтирования — в файле модели.</p>'
               '<div class="executive-finance-grid">' + details + '</div></details>' if details else '')
            + ('' if metrics else '<p class="missing">Сводные итоги не распознаны однозначно. Они доступны в исходном файле.</p>')
            + '</details>')


def missing(detail):
    return {'state': 'missing', 'html': '<p class="missing">' + escape(detail) + '</p>',
            'source': {}, 'download_available': False}


def _capture(project, expected_sha, cut):
    with allocations.source_lock(project):
        path = dashboard._finance_file(project)
        if not path.is_file() or path.stat().st_size > MAX_SOURCE_BYTES:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        raw = path.read_bytes()
        meta = monitor.finance_baseline_meta(project)
        digest = hashlib.sha256(raw).hexdigest()
        if digest != expected_sha or (meta.get('source_sha256') and meta['source_sha256'] != digest):
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        day = monitor._day(meta.get('taken_at'))
        if day is not None and day.isoformat() > cut:
            raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
        return raw, {'file': str(meta.get('file_name') or 'finance.xlsx'),
                     'data_date': day.isoformat() if day else None,
                     'uploaded_at': meta.get('uploaded_at'), 'source_sha256': digest,
                     'metadata_sha256': _metadata_digest(meta)}


def snapshot(project, cut, report, *, expected_pin=None):
    before = source_pin(project) if expected_pin is None else expected_pin
    baseline = dashboard._finance_for_cut(project, cut)
    if not baseline.get('known') or baseline.get('kind') != 'finmodel':
        if baseline.get('raw_saved_baseline'):
            return missing('Загруженная версия финмодели позже выбранной даты. '
                           'Её итоги не подтверждают историческое состояние проекта.')
        if baseline.get('unit_evidence'):
            return missing('Денежные единицы финмодели не подтверждены. Её суммы пока нельзя показать однозначно.')
        return missing('Свод утверждённой финмодели выбранного проекта сейчас недоступен.')
    digest = (baseline.get('budget_composition') or {}).get('source_sha256')
    if not isinstance(digest, str) or not re.fullmatch('[a-f0-9]{64}', digest):
        return missing('Не удалось подтвердить версию загруженной финмодели.')
    report_digest = (((report.get('funding') or {}).get('limit') or {}).get('budget_composition') or {}).get('source_sha256')
    if report_digest and report_digest != digest:
        raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
    report_comp = (((report.get('funding') or {}).get('limit') or {}).get('budget_composition') or {})
    comp = baseline.get('budget_composition') or {}
    if report_digest and any(report_comp.get(k) != comp.get(k) for k in ('unit_scale', 'unit_evidence')):
        raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
    raw, source = _capture(project, digest, cut)
    if {key: source[key] for key in before} != before:
        raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
    budget = next(c for c in report_renderer.tiles(report) if c['label'] == 'Утверждённый бюджет')
    model = saved_model(raw, baseline)
    return {'state': 'ok', 'html': render(model['metrics'], budget, primary=model['report']),
            'source': source, 'download_available': True}


def file_for_result(result):
    model = result.get('finance_model') or {}
    if result.get('pending') or not model.get('download_available'):
        raise jobs.JobProblem(404, jobs.MISSING)
    source = model.get('source') or {}
    raw, current = _capture(result['project'], source.get('source_sha256'), result['date'])
    if current != source:
        raise jobs.JobProblem(409, jobs.SOURCE_CHANGED_DETAIL, code='source_changed')
    return raw
