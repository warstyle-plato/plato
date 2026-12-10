"""Literal presentation of source-bound, unapplied scan field proposals."""
from __future__ import annotations

import json

from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

import developaid_contract_scan_quotes as quotes
from developaid_contract_scan_table_roles import ROLES

TITLE = 'Скан — поля для проверки'
NOTICE = ('Предложение разбора таблицы скана — не проверено и в расчёт не включено. '
          'Строки источника ещё не подтверждены как работы. Сверьте каждое значение с PDF.')
LABELS = ('№', 'Наименование', 'Ед. изм.', 'Количество', 'Цена: материал',
          'Цена: работа', 'Цена: всего', 'Сумма: материал', 'Сумма: работа', 'Сумма: всего')


def field_text(field):
    """Keep a printed decimal literal; an unknown field never becomes zero."""
    if field.get('state') != 'proposed':
        return '—'
    printed = field.get('printed_decimal')
    if isinstance(printed, str):
        return printed
    value = field.get('value')
    return value if isinstance(value, str) else '—'


def append_review_sheet(book, observations, *, text, problem):
    if not observations:
        return
    sheet = book.create_sheet(TITLE)
    written = getattr(book, '_developaid_scan_review_text_chars', 0)

    def put(row, column, value, note=''):
        nonlocal written
        value, note = text(value), text(note)
        written += len(value) + len(note)
        if written > quotes.MAX_TEXT:
            raise problem('Текст проверки скана превышает допустимый размер.')
        book._developaid_scan_review_text_chars = written
        cell = sheet.cell(row, column, value)
        cell.data_type = 's'
        cell.alignment = Alignment(vertical='top', wrap_text=True)
        if note:
            cell.comment = Comment(note, 'DevelopAid')
        return cell

    labels = ('Исходный файл', 'Страница файла', 'Строка источника', *LABELS, 'Ограничения')
    put(1, 1, NOTICE)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(labels))
    sheet.row_dimensions[1].height = 45
    for column, label in enumerate(labels, 1):
        put(3, column, label).font = Font(bold=True)
    row = 3
    for item in observations:
        source, proposal = item['source'], item['proposal']
        page = proposal['local_page_zero_based'] + 1
        rows = proposal.get('rows') or []
        if not rows:
            row += 1
            put(row, 1, source.get('filename') or source.get('title') or 'Исходный PDF')
            put(row, 2, str(page))
            put(row, 14, 'Поля таблицы не определены. Распознанный текст сохранён отдельно.')
        for number, entry in enumerate(rows, 1):
            row += 1
            put(row, 1, source.get('filename') or source.get('title') or 'Исходный PDF')
            put(row, 2, str(page))
            if entry.get('kind') == 'header_annotation':
                from developaid_contract_scan_table_candidate import annotation_text
                put(row, 3, annotation_text(entry['header_annotation']), json.dumps({
                    'source_sha256':source['sha256'], 'local_page_zero_based':page-1,
                    'global_original_page':None, 'header_annotation':entry['header_annotation'],
                    'word_observation_sha256':proposal['word_observation_sha256'],
                    'geometry_observation_sha256':proposal.get('geometry_observation_sha256')},
                    ensure_ascii=False,allow_nan=False))
            else:
                put(row, 3, str(number)+' · не подтверждена как работа')
            for column, role in enumerate(ROLES, 4):
                field = entry['fields'][role]
                note = {'source_sha256': source['sha256'], 'local_page_zero_based': page-1,
                        'global_original_page': None, 'field_role': role, 'evidence': field,
                        'word_observation_sha256': proposal['word_observation_sha256'],
                        'geometry_observation_sha256': proposal.get('geometry_observation_sha256')}
                put(row, column, field_text(field), json.dumps(note, ensure_ascii=False, allow_nan=False))
            detail = 'Предложение по подписи графы, геометрии и исходным словам; в расчёт не включено.'
            if any(f.get('state') != 'proposed' for f in entry['fields'].values()):
                detail += ' Часть полей не определена.'
            if any(f.get('quality') == 'needs_review' for f in entry['fields'].values()):
                detail += ' Точность распознавания требует проверки.'
            if entry.get('diagnostics'):
                detail += ' Есть арифметические расхождения; напечатанные значения не пересчитаны.'
            put(row, 14, detail)
    for column in range(1, len(labels)+1):
        sheet.column_dimensions[get_column_letter(column)].width = 24 if column != 5 else 70
    sheet.column_dimensions['N'].width = 60
    sheet.freeze_panes = 'D4'
    sheet.auto_filter.ref = 'A3:N'+str(row)
    sheet.print_title_rows = '1:3'
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    return sheet
