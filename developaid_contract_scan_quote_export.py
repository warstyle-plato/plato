"""One literal source-review capability and writer for both native books."""
from __future__ import annotations

import copy
import io

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_observations as scan_tables
import developaid_contract_scan_table_review as scan_table_review
import developaid_contract_scan_rds_review as scan_rds_review

SCHEMA = 'contract-scan-source-review-export-v2'
TITLE = 'Скан — текст'


def bind_snapshot(project, cut, contract_id, result, label, variant):
    """Downloadability is separate from availability of active GPR/RDS."""
    try:
        observations = quotes.visible_previews(result)
    except quotes.QuoteProblem as exc:
        return {'available': False, 'detail': str(exc)}
    if not observations:
        return {'available': False, 'detail': 'Сохранённого распознанного текста скана нет.'}
    state = result.get('gpr') or {}
    if (state.get('project'), state.get('contract_id')) != (project, contract_id) or not quotes._sha(state.get('guard')):
        return {'available': False, 'detail': 'Не подтверждён сохранённый состав источников карточки.'}
    context = {'schema': SCHEMA, 'mode': 'source_review', 'available': True,
        'financial_available': False, 'project': project, 'cut': cut,
        'contract_id': contract_id, 'label': copy.deepcopy(label), 'variant': variant,
        'detail': quotes.NOTICE, 'observations': observations,
        'filename': 'contract-source-review-'+cut+'.xlsx'}
    context['gpr_binding'] = {key: copy.deepcopy(state[key]) for key in
        ('project', 'contract_id', 'documents_raw_id', 'document_source_ids', 'guard', 'source') if key in state}
    try:
        tables = scan_tables.visible_previews(result)
    except scan_tables.TableLimit:
        # A bounded aggregate refusal is not an absent table. Do not silently
        # publish a word-only book as though the full saved table were present.
        return {'available': False, 'reason': 'scan_table_limit',
            'detail': ('Объём сохранённых таблиц скана превышает предел одного просмотра. '
            'Исходные данные сохранены; полный файл проверки пока недоступен.')}
    except scan_tables.TableProblem:
        return {'available': False, 'reason': 'scan_table_validation_unavailable',
            'detail': ('Сохранённые таблицы скана не прошли проверку источника. '
                'Исходные данные сохранены; полный файл проверки пока недоступен.')}
    try:
        scan_table_review.validate_sources(tables, observations)
    except quotes.QuoteProblem:
        return {'available': False, 'reason': 'scan_table_source_words_unavailable',
            'detail': scan_table_review.SOURCE_WORDS_UNAVAILABLE}
    if tables:
        context['scan_table_observations'] = tables
    try:
        context[scan_rds_review.KEY] = scan_rds_review.binding(result)
    except scan_rds_review.pending.CandidateProblem:
        return {'available': False, 'reason': 'scan_rds_pending_validation_unavailable',
                'detail': 'Предложения строк скана или их источник не подтверждены. Откройте карточку заново.'}
    if result.get('source_correction'):
        context['source_correction'] = copy.deepcopy(result['source_correction'])
    try:
        return {**context, 'revision': quotes.digest(context)}
    except quotes.QuoteProblem as exc:
        return {'available': False, 'detail': str(exc)}


def bindings(project, cut, contract_id, result, label):
    return {variant: bind_snapshot(project, cut, contract_id, result, label, variant)
            for variant in ('rds', 'gpr')}


def select_snapshot(cached, project, cut, contract_id, revision, variant, problem):
    """An exact native route revision selects this explicitly typed capability."""
    meta = (cached.get('source_review_export') or {}).get(variant) or {}
    if meta.get('revision') != revision:
        return None
    expected = bind_snapshot(project, cut, contract_id, cached, meta.get('label') or {}, variant)
    if (cached.get('pending') or cached.get('ok') is not True or meta != expected
            or meta.get('available') is not True or meta.get('mode') != 'source_review'
            or meta.get('financial_available') is not False):
        raise problem('Распознанный текст или его исходник изменился. Откройте карточку заново.')
    return scan_rds_review.resolve(meta, cached)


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
        cell.data_type = 's'  # OCR is always literal text, including =,+,-,@ prefixes.
        cell.alignment = Alignment(vertical='top', wrap_text=True)
        if note:
            cell.comment = Comment(note, 'DevelopAid')
        return cell
    put(1, 1, quotes.NOTICE)
    put(2, 1, quotes.MODEL_NOTICE)
    put(3, 1, 'Номер страницы указан внутри загруженного файла. Страница общего исходного документа не установлена. '
        'Диапазон страниц в имени файла не использован. Строки распознавания не являются позициями расчёта.')
    for row_index in (1, 2, 3):
        sheet.merge_cells(start_row=row_index, start_column=1, end_row=row_index, end_column=4)
        sheet.row_dimensions[row_index].height = 30
    labels = ('Исходный файл', 'Страница файла', 'Распознанный текст — не проверен', 'Ограничения')
    for column, label in enumerate(labels, 1):
        put(4, column, label).font = Font(bold=True)
    row, total_words = 4, 0
    for observation in observations:
        source, quote = observation['source'], observation['quote']
        p, amap = quote['provenance'], {a['word_id']: a for a in quote['assignments']}
        fragments = {f['cell_id']: f for f in quote['cell_fragments']}
        words = {w['id']: w for w in quote['words']}
        first = True
        for line in quote['lines']:
            row += 1
            ids = line['source_word_ids']
            total_words += len(ids)
            if total_words > quotes.MAX_WORDS:
                raise problem('Слишком много слов для проверки скана.')
            conflicts = {amap[wid].get('cell_id'): fragments[amap[wid]['cell_id']]['order_reason']
                for wid in ids if amap[wid].get('cell_id') in fragments
                and fragments[amap[wid]['cell_id']].get('order_reason')}
            unknown = line['order_reason'] is not None or bool(conflicts)
            content = (' | '.join(words[wid]['text'] for wid in ids) if unknown
                       else line['recognized_text'])
            limitations = []
            if unknown:
                limitations.append('Порядок не определён. Показаны отдельные исходные слова через |.')
            else:
                limitations.append('Порядок слов — по метаданным распознавания; текст не проверен.')
            count = sum(amap[wid].get('cell_id') is None for wid in ids)
            if count:
                limitations.append('Не сопоставлено с ячейками: '+str(count)+' слов. Они сохранены в тексте.')
            audit = {'native_line_identity': line['native_line_identity'],
                'original_word_ids': ids, 'candidate_word_ids': line['ordered_word_ids'],
                'order_reason': line['order_reason'], 'cell_order_limitations': conflicts,
                'words': [words[wid] for wid in ids], 'assignments': [amap[wid] for wid in ids]}
            source_note = ''
            if first:
                source_note = ('Номер страницы общего исходного документа не установлен. '
                    'Диапазон страниц в имени файла не использован.\n'+
                    '\n'.join(key+': '+str(value) for key, value in p.items())+
                    '\nreader_result_sha256: '+str(quote['reader_result_sha256'])+
                    '\nordering_result_sha256: '+str(quote['ordering_result_sha256'])+
                    '\nlaunch_evidence: '+quote['launch_evidence'])
                first = False
            put(row, 1, source.get('filename') or source.get('title') or 'Исходный PDF', source_note)
            put(row, 2, str(p['local_page_zero_based']+1))
            import json
            put(row, 3, content, json.dumps(audit, ensure_ascii=False, allow_nan=False))
            put(row, 4, ' '.join(limitations))
    for column, width in enumerate((38, 14, 100, 50), 1):
        sheet.column_dimensions[get_column_letter(column)].width = width
    sheet.freeze_panes = 'A5'
    sheet.auto_filter.ref = 'A4:D'+str(row)
    sheet.print_title_rows = '1:4'
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    return sheet


def workbook(meta, *, text, problem, max_bytes):
    if (meta.get('schema') != SCHEMA or meta.get('mode') != 'source_review'
            or meta.get('financial_available') is not False or not meta.get('observations')):
        raise problem('Режим проверки распознанного текста не подтверждён.')
    book = Workbook()
    book.remove(book.active)
    book.properties.title = 'Распознанный текст скана — проверка источника'
    book.properties.creator = 'DevelopAid'
    append_review_sheet(book, meta['observations'], text=text, problem=problem)
    scan_table_review.append_review_sheet(book, meta.get('scan_table_observations') or [],
        text=text, problem=problem, source_quotes=meta['observations'])
    scan_rds_review.append_sheet(book, meta, text=text, problem=problem)
    output = io.BytesIO()
    book.save(output)
    raw = output.getvalue()
    if len(raw) > max_bytes:
        raise problem('Файл проверки скана превышает допустимый размер.')
    return raw
