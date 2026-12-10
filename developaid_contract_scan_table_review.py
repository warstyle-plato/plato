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
UNLABELLED_NOTICE = ('Подписи граф этой страницы не определены. Показаны исходные строки; '
                    'значения ещё не сопоставлены с графами.')
NO_ATTACHED_WORDS = 'К этой строке не привязаны исходные слова.'
SOURCE_WORDS_UNAVAILABLE = 'Исходные слова строк скана не подтверждены. Обновите карточку.'


def unlabelled(item):
    return (item.get('proposal') or {}).get('layout') == 'unlabelled_source_bands'


class SourceWords:
    """One bounded WORD inventory; row references never infer text roles/order."""
    def __init__(self, observations):
        self.pages, self.used, count = {}, 0, 0
        if not isinstance(observations, list) or len(observations) > quotes.MAX_WORDS:
            raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE)
        try:
            for item in observations:
                source, value = item['source']['sha256'], item['quote']
                p = value['provenance']
                page = p['local_page_zero_based']
                if type(page) is not int or page < 0:
                    raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE)
                checked = quotes.validate(value, {'sha256': source, 'pages': page+1, 'scan': {}})
                key = (source, page, checked['content_sha256'])
                if key in self.pages:
                    raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE)
                count += len(checked['words'])
                if count > quotes.MAX_WORDS:
                    raise quotes.QuoteLimit(SOURCE_WORDS_UNAVAILABLE)
                self.pages[key] = (checked['provenance']['frame_sha256'],
                    {word['id']: word for word in checked['words']})
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE) from None

    def row(self, item, row):
        try:
            p = item['proposal']
            key = (item['source']['sha256'], p['local_page_zero_based'], p['word_observation_sha256'])
            frame, words = self.pages[key]
            ids = row['source_word_ids']
            if (not unlabelled(item) or type(p.get('local_page_zero_based')) is not int
                    or p.get('schema') != 'contract-scan-table-role-proposals-v2'
                    or p.get('source_sha256') != key[0] or p.get('frame_sha256') != frame
                    or row.get('kind') != 'source_band_not_confirmed_work'
                    or row.get('financial_adoption') is not False or row.get('calculation_eligible') is not False
                    or not isinstance(ids, list) or len(ids) > quotes.MAX_WORDS
                    or any(type(wid) is not str for wid in ids) or len(ids) != len(set(ids))
                    or row.get('unresolved_word_ids') != ids
                    or set(row['fields']) != set(ROLES)
                    or any(field.get('state') != 'unknown' or field.get('value') is not None
                        or field.get('printed_decimal') is not None for field in row['fields'].values())):
                raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE)
            self.used += len(ids)
            if self.used > quotes.MAX_WORDS:
                raise quotes.QuoteLimit(SOURCE_WORDS_UNAVAILABLE)
            return [words[wid] for wid in ids]
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, RecursionError):
            raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE) from None


def validate_sources(observations, source_quotes):
    """A dedicated capability is unavailable if an unlabelled row loses WORDs."""
    if (not isinstance(observations, list) or len(observations) > quotes.MAX_WORDS
            or any(not isinstance(item, dict) or not isinstance(item.get('proposal'), dict)
                for item in observations)):
        raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE)
    pending = [item for item in observations if unlabelled(item)]
    if any('continuation' in item for item in observations):
        try:
            import developaid_contract_scan_continuation as continuation
            continuation.validate_public(observations, source_quotes)
        except (continuation.r.RoleProblem, KeyError, TypeError, ValueError, IndexError,
                AttributeError, OverflowError, RecursionError):
            raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE) from None
    if not pending:
        return None
    inventory = SourceWords(source_quotes)
    for item in pending:
        rows = item['proposal'].get('rows')
        if not isinstance(rows, list) or len(rows) > 10_000:
            raise quotes.QuoteProblem(SOURCE_WORDS_UNAVAILABLE)
        for row in rows:
            inventory.row(item, row)
    return inventory


def field_text(field):
    """Keep a printed decimal literal; an unknown field never becomes zero."""
    if field.get('state') != 'proposed':
        return '—'
    printed = field.get('printed_decimal')
    if isinstance(printed, str):
        return printed
    value = field.get('value')
    return value if isinstance(value, str) else '—'


def append_review_sheet(book, observations, *, text, problem, source_quotes=None):
    if not observations:
        return
    try:
        inventory = validate_sources(observations, source_quotes)
        if inventory:
            inventory.used = 0
    except quotes.QuoteProblem as exc:
        raise problem(str(exc)) from None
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
        import developaid_contract_scan_continuation as continuation
        relation = item.get('continuation')
        relation_sha = quotes.digest(relation) if relation else None
        page = proposal['local_page_zero_based'] + 1
        rows = proposal.get('rows') or []
        # Header witnesses recur in every field. Keep one lossless catalogue
        # per source page; field comments explicitly reference that catalogue.
        # This shares evidence without spending the text cap on duplicate JSON.
        paths, path_ids = [], {}
        for entry in rows:
            for field in entry['fields'].values():
                path = field.get('label_path')
                if path:
                    key = json.dumps(path,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':'))
                    if key not in path_ids:
                        path_ids[key] = len(paths);paths.append(path)
        catalogue = {'schema':'scan-field-label-path-catalogue-v1','source_sha256':source['sha256'],
            'local_page_zero_based':page-1,'label_paths':paths} if paths else None
        catalogue_sha = quotes.digest(catalogue) if catalogue else None
        basis = {}
        if catalogue:
            basis.update(label_path_catalogue_sha256=catalogue_sha,label_path_catalogue=catalogue)
        if relation:
            basis.update(continuation_sha256=relation_sha,continuation=relation)
        if not rows:
            row += 1
            put(row, 1, source.get('filename') or source.get('title') or 'Исходный PDF')
            put(row, 2, str(page))
            put(row, 14, 'Поля таблицы не определены. Распознанный текст сохранён отдельно.')
        for number, entry in enumerate(rows, 1):
            row += 1
            put(row, 1, source.get('filename') or source.get('title') or 'Исходный PDF',
                json.dumps(basis,ensure_ascii=False,allow_nan=False) if number == 1 and basis else '')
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
                if unlabelled(item):
                    words = inventory.row(item, entry)
                    put(row, 3, ' | '.join(word['text'] for word in words) if words else
                        NO_ATTACHED_WORDS, json.dumps({
                            'source_sha256':source['sha256'], 'local_page_zero_based':page-1,
                            'global_original_page':None, 'source_H_stroke_pair':entry['source_H_stroke_pair'],
                            'source_word_ids':entry['source_word_ids'], 'unresolved_word_ids':entry['unresolved_word_ids'],
                            'words':words, 'order_reason':'source_role_and_order_unconfirmed',
                            'word_observation_sha256':proposal['word_observation_sha256'],
                            'geometry_observation_sha256':proposal.get('geometry_observation_sha256')},
                            ensure_ascii=False,allow_nan=False))
                else:
                    put(row, 3, str(number)+' · не подтверждена как работа')
            for column, role in enumerate(ROLES, 4):
                original_field = entry['fields'][role]
                field = continuation.field(item, number-1, role, original_field)
                note = {'source_sha256': source['sha256'], 'local_page_zero_based': page-1,
                        'global_original_page': None, 'field_role': role, 'evidence': original_field,
                        'word_observation_sha256': proposal['word_observation_sha256'],
                        'geometry_observation_sha256': proposal.get('geometry_observation_sha256')}
                if original_field.get('label_path'):
                    key = json.dumps(original_field['label_path'],ensure_ascii=False,allow_nan=False,
                        sort_keys=True,separators=(',',':'))
                    note['evidence'] = {key:value for key,value in original_field.items() if key != 'label_path'}
                    note.update(evidence_encoding='field-label-path-reference-v1',
                        label_path_reference={'catalogue_sha256':catalogue_sha,'index':path_ids[key]})
                if relation and relation['state'] == 'proposed' and role in relation['rows'][number-1]:
                    note['continuation'] = {'relation_sha256':relation_sha,
                        'field':relation['rows'][number-1][role]}
                put(row, column, field_text(field), json.dumps(note, ensure_ascii=False, allow_nan=False))
            detail = (UNLABELLED_NOTICE+' Порядок слов не подтверждён; показаны отдельные слова через |.'
                if unlabelled(item) else
                'Предложение по подписи графы, геометрии и исходным словам; в расчёт не включено.')
            if (item.get('continuation') or {}).get('state') == 'proposed':
                detail += ' '+continuation.NOTICE
            if any(f.get('state') != 'proposed' for f in entry['fields'].values()):
                detail += ' Часть полей не определена.'
            if any(f.get('quality') == 'needs_review' for f in entry['fields'].values()):
                detail += ' Точность распознавания требует проверки.'
            if any(d.get('reason') == 'printed_product_differs_no_rewrite' for d in entry.get('diagnostics') or []):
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
