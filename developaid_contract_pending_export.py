"""Literal pending RDS source observations, outside every active calculation."""
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

TITLE = 'РДС — прочитано'
MAX_ROWS = 10000
MAX_TEXT = 2 * 1024**2
LABELS = ('Источник PDF', 'Страница PDF', 'Приложение / состав', 'Группа', '№',
          'Прочитанная работа или цитата', 'Ед. изм.', 'Количество',
          'Цена: материалы', 'Цена: работы', 'Цена: всего',
          'Стоимость: материалы', 'Стоимость: работы', 'Стоимость: всего', 'Основание')
NOTICE = ('Прочитано из исходного документа. Ожидает проверки источника. '
          'В действующий расчёт эти данные не включены. Показаны напечатанные значения '
          'без пересчёта по количеству и цене. Пустая ячейка означает неизвестное значение.')

GPR_TITLE = 'ГПР — новый разбор'
START_TITLE = 'ГПР — условия начала'


def append_relative_start_conditions(book, observations, *, text, problem):
    if not observations:
        return
    import json
    import developaid_contract_gpr as gpr
    import developaid_contract_relative_start as relative_start
    try:
        gpr._read_bytes(observations)
        for item in observations:
            relative_start.validate_preview(item)
    except (gpr.ReadObservationProblem, relative_start.ConditionProblem, KeyError, TypeError) as exc:
        raise problem(str(exc)) from None
    sheet = book.create_sheet(START_TITLE)
    sheet.append([relative_start.NOTICE])
    sheet.append(['Источник PDF', 'SHA256 PDF', 'Страница PDF', 'Цитата условия начала',
                  'Прочитанное основание — требует проверки', 'Почему календарная дата не определена'])
    used = len(relative_start.NOTICE)
    for item in observations:
        proposal, source = item['proposal'], item['source']
        for condition in proposal['conditions'] or [None]:
            values = [source.get('filename') or source['sha256'], source['sha256'],
                (condition or {}).get('source',{}).get('page'), (condition or {}).get('quote'),
                relative_start.expression_label((condition or {}).get('expression')),
                (condition or {}).get('reason') or proposal['reason']]
            note = json.dumps({'source_pdf_sha256':source['sha256'], 'proposal_sha256':item['proposal_sha256'],
                'source_witness':(condition or {}).get('source'), 'expression':(condition or {}).get('expression'),
                'calendar_date':None,'financial_adoption':False}, ensure_ascii=False)
            used += sum(len(text(v)) for v in values if isinstance(v,str)) + len(note)
            if used > MAX_TEXT or sheet.max_row >= MAX_ROWS:
                raise problem('Условия начала ГПР превышают предел листа проверки.')
            sheet.append([text(v) if isinstance(v,str) else v for v in values])
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value,str):
                    cell.data_type = 's'
                cell.alignment = Alignment(vertical='top',wrap_text=True)
            sheet.cell(sheet.max_row,4).comment = Comment(note,'DevelopAid')
    for col in range(1,7):
        sheet.column_dimensions[get_column_letter(col)].width = 16 if col == 3 else 55
    sheet.freeze_panes = 'A3'
    sheet.print_title_rows = '1:2'


def append_gpr_review_sheet(book, observations, *, text, number, problem, withdrawn=False):
    """The pending parser interpretation is never the active workbook schedule."""
    if not observations:
        return
    import json
    import developaid_contract_gpr as gpr
    try:
        gpr._read_bytes(observations)
    except gpr.ReadObservationProblem as exc:
        raise problem(str(exc)) from None
    count = sum(max(1, len((o['candidate']['schedule'] or {}).get('lines') or [])) for o in observations)
    if count > MAX_ROWS:
        raise problem('Новый разбор ГПР превышает предел листа проверки.')
    labels = ('Источник PDF', 'Страница PDF', '№', 'Работа из нового разбора', 'Ед. изм.',
              'Количество', 'Граница начала по разбору', 'Граница окончания по разбору', 'Исходные интервалы', 'Основание',
              'Раздел ГПР')
    notice = ('Прежний ГПР исключён. Строки приведены для справки. ' if withdrawn else
              'Новый разбор ожидает проверки. ')
    notice += 'Эти строки не включены в план, факт и прогноз. Пропуск означает неизвестное значение.'
    used = len(notice)+sum(map(len, labels))
    if used > MAX_TEXT:
        raise problem('Текст нового ГПР превышает предел листа проверки.')
    sheet = book.create_sheet(GPR_TITLE)
    sheet.append([notice])
    sheet.append(list(labels))
    for observation in observations:
        source = observation['source']
        schedule = observation['candidate']['schedule'] or {}
        for line in schedule.get('lines') or [None]:
            note = 'Ожидает проверки источника; не принят в расчёт'
            if schedule.get('assumption'):
                note += '. Основа границ: '+str(schedule['assumption'])
            values = [source.get('filename') or source['sha256'], (line or {}).get('page'),
                (line or {}).get('code'), (line or {}).get('name') if line is not None else
                'Новый разбор не распознал прежний ГПР. Действующий график сохранён.',
                (line or {}).get('unit'), number((line or {}).get('quantity')),
                (line or {}).get('start'), (line or {}).get('finish'),
                json.dumps({k: line[k] for k in ('segments', 'relative_segments', 'duration_printed', 'date_precision', 'dates_from')
                    if k in line}, ensure_ascii=False) if line is not None else None, note, (line or {}).get("section")]
            comment = json.dumps({'source_pdf_sha256': source['sha256'],
                'active_schedule_sha256': observation['active_schedule_sha256'],
                'candidate_sha256': observation['candidate_sha256'], 'financial_adoption': False}, ensure_ascii=False)
            used += sum(len(text(v)) for v in values if isinstance(v, str))+len(comment)
            if used > MAX_TEXT:
                raise problem('Текст нового ГПР превышает предел листа проверки.')
            sheet.append([text(v) if isinstance(v, str) else v for v in values])
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
                cell.alignment = Alignment(vertical='top', wrap_text=True)
            sheet.cell(sheet.max_row, 1).comment = Comment(comment, 'DevelopAid')
    for col in range(1, len(labels)+1):
        sheet.column_dimensions[get_column_letter(col)].width = 48 if col in (1, 4, 9, 10, 11) else 18
    sheet.freeze_panes = 'A3'
    sheet.print_title_rows = '1:2'


def append_review_sheet(book, discoveries, *, text, number, problem):
    if not discoveries:
        return
    estimates = [estimate for item in discoveries for estimate in item.get('estimates') or []]
    rows = sum(len(e.get(key) or []) for e in estimates
               for key in ('positions', 'structure', 'totals', 'source_notes', 'warnings')) + len(estimates)
    if rows > MAX_ROWS:
        raise problem('Прочитанная РДС слишком большая для одного листа проверки.')
    pending, characters, visited = [discoveries], 0, 0
    while pending:
        value = pending.pop()
        visited += 1
        if isinstance(value, str):
            characters += len(text(value))
        elif isinstance(value, dict):
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
        if characters > MAX_TEXT or visited > MAX_ROWS * 100:
            raise problem('Текст прочитанной РДС слишком большой для одного листа проверки.')
    sheet = book.create_sheet(TITLE)
    written_text = 0

    def put(row, col, value, note=''):
        nonlocal written_text
        value = text(value) if isinstance(value, str) else value
        note = text(note) if note else ''
        written_text += (len(value) if isinstance(value, str) else 0) + len(note)
        if written_text > MAX_TEXT:
            raise problem('Текст листа проверки РДС слишком большой для одного файла.')
        cell = sheet.cell(row, col, value)
        if isinstance(cell.value, str):
            cell.data_type = 's'
        cell.alignment = Alignment(vertical='top', wrap_text=True)
        if col >= 8 and col <= 14:
            cell.number_format = '#,##0.00'
        if note:
            cell.comment = Comment(note, 'DevelopAid')
        return cell

    put(1, 1, NOTICE)
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(LABELS))
    sheet.row_dimensions[1].height = 48
    for col, label in enumerate(LABELS, 1):
        cell = put(3, col, label)
        cell.fill = PatternFill('solid', fgColor='44546A')
        cell.font = Font(name='Calibri', bold=True, color='FFFFFF')
    sheet.row_dimensions[3].height = 35
    row = 3
    for discovery in discoveries:
        source = discovery['source']
        filename = source.get('filename') or source.get('title') or 'Исходный PDF'
        for index, estimate in enumerate(discovery.get('estimates') or [], 1):
            annex = str(estimate.get('annex') or 'не указано')
            scope = {'additional': 'дополнительные работы по ДС', 'full': 'полный состав', 'remaining': 'на завершение',
                     'accepted': 'на выполненные и принятые работы по документу'}.get(estimate.get('scope'), 'состав не определён')
            caption = 'Приложение '+annex+' · '+scope+' · таблица '+str(index)
            row += 1
            put(row, 1, filename, 'SHA-256 исходника: '+source['sha256'])
            put(row, 2, ', '.join(map(str, estimate.get('pages') or [])))
            put(row, 3, caption)
            put(row, 6, 'Отдельный прочитанный расчёт; с другими таблицами не суммируется.')
            put(row, 15, 'Ожидает проверки источника')
            headings = {}
            orphan = []
            positions = estimate.get('positions') or []
            for heading in estimate.get('structure') or []:
                at = heading.get('before_position')
                if type(at) is int and 0 <= at <= len(positions):
                    headings.setdefault(at, []).append(heading)
                else:
                    orphan.append(heading)

            def observed(item, heading=False, orphaned=False):
                nonlocal row
                row += 1
                group = item.get('group') or {}
                values = [filename, item.get('page'), caption,
                    ' '.join(filter(None, [str(group.get('number') or ''), group.get('name') or ''])),
                    item.get('number') or '', item.get('name') or '', item.get('unit'), number(item.get('quantity'))]
                values += ([None]*6 if heading else [number((item.get(key) or {}).get(part))
                    for key in ('unit_price', 'amount') for part in ('material', 'work', 'total')])
                values.append('Порядок записи в источнике не определён' if orphaned else
                    'Исходная строка; стоимость не определена' if item.get('source_only_unknown') else
                    'Заголовок источника' if heading else 'Прочитано; в расчёт не включено')
                for col, value in enumerate(values, 1):
                    put(row, col, value)

            for ordinal, position in enumerate(positions):
                for heading in headings.get(ordinal, []):
                    observed(heading, True)
                observed(position)
            for heading in headings.get(len(positions), []):
                observed(heading, True)
            for heading in orphan:
                observed(heading, True, True)
            for total in estimate.get('totals') or []:
                row += 1
                for col, value in ((1, filename), (2, total.get('page')), (3, caption),
                    (6, total.get('label') or 'Напечатанный итог'),
                    (12, number(total.get('material'))), (13, number(total.get('work'))),
                    (14, number(total.get('amount'))), (15, 'Напечатанный итог этой таблицы; не принят в расчёт')):
                    put(row, col, value, total.get('reason') or '')
            for note in estimate.get('source_notes') or []:
                row += 1
                for col, value in ((1, filename), (2, note.get('page')), (3, caption),
                    (6, note.get('quote') or ''), (15, 'Цитата документа; в расчёт не включена')):
                    put(row, col, value)
            for warning in estimate.get('warnings') or []:
                row += 1
                put(row, 1, filename)
                put(row, 6, warning)
                put(row, 15, 'Примечание разбора источника')
    for col in range(1, len(LABELS)+1):
        sheet.column_dimensions[get_column_letter(col)].width = 45 if col in (1, 6, 15) else 18
    sheet.freeze_panes = 'A4'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = '1:3'
    sheet.print_area = 'A1:O'+str(row)
