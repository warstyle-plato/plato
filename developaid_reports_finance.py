"""A source-bound view of saved FM results, never a workbook calculator."""
from __future__ import annotations

import hashlib
from html import escape
import io
import json
import math
import re

from openpyxl import load_workbook

import developaid_finance_allocations as allocations
import developaid_management_report as report_renderer
import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
import developaid_monitor_dashboard as dashboard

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


def saved_metrics(raw: bytes, baseline: dict) -> list[dict]:
    """Use explicit cf_1_new labels and its unique TOTAL column, data_only.

    Monetary units come from the native baseline's proven unit evidence. Rows
    in ОТЧЕТ are deliberately not used: its scenario columns have no unique
    approved scenario identity. Missing cached formulas remain missing.
    """
    comp = baseline.get('budget_composition') or {}
    units = comp.get('unit_evidence') or {}
    scale = comp.get('unit_scale') if units.get('state') == 'observed' else None
    if scale not in (1., 1000., 1000000.):
        return []
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        if SHEET not in book.sheetnames:
            return []
        sheet = book[SHEET]
        if sheet.max_row > MAX_ROWS or sheet.max_column > MAX_COLUMNS:
            return []
        grid = list(sheet.iter_rows())
        headers = []
        for index, row in enumerate(grid):
            labels = [_norm(c.value) for c in row]
            if {'итого', 'факт', 'план'} <= set(labels):
                if any(labels.count(label) != 1 for label in ('итого', 'факт', 'план')):
                    return []
                headers.append((index, labels.index('итого')))
        if len(headers) != 1:
            return []
        header, total = headers[0]
        metrics = []
        for key, source_label, label, kind in KPI:
            rows = [r for r in grid[header + 1:] if len(r) > 3 and _norm(r[3].value) == _norm(source_label)]
            cell = rows[0][total] if len(rows) == 1 and len(rows[0]) > total else None
            value = _number(cell.value) if cell is not None else None
            percentage_unconfirmed = kind == 'percent' and cell is not None and '%' not in cell.number_format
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
        return metrics
    finally:
        book.close()


def _card(label, value, note='', key=''):
    return ('<div class="executive-finance-metric" data-finance-metric="' + escape(key, quote=True) + '">'
            '<p class="executive-eyebrow">' + escape(label) + '</p><p class="executive-finance-value">'
            + escape(value) + '</p><p class="executive-finance-note">' + escape(note) + '</p></div>')


def render(metrics, budget):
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
    return ('<p class="executive-finance-intro">Экономика проекта по загруженной финмодели. '
            'Это плановые итоги модели; фактическое исполнение — в бюджете и продажах.</p>'
            '<div class="executive-finance-grid">' + cards + '</div>'
            + ('<details class="executive-topic executive-finance-efficiency"><summary>Эффективность модели</summary>'
               '<p>NPV и IRR приведены по допущениям исходной книги. Проект и капитал собственника '
               'показаны отдельно. Ставки дисконтирования — в файле модели.</p>'
               '<div class="executive-finance-grid">' + details + '</div></details>' if details else '')
            + ('' if metrics else '<p class="missing">Сводные итоги не распознаны однозначно. Они доступны в исходном файле.</p>'))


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
    return {'state': 'ok', 'html': render(saved_metrics(raw, baseline), budget),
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
