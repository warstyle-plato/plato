"""Offline cross-check of a single scanned weekly chart and a saved card. No plan writes."""
import io
import base64
import hashlib
import re
import subprocess
import time

import numpy as np
from PIL import Image
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter
from developaid_contract_comparison_export import _text, _date


def _lines(score, threshold):
    ids = np.flatnonzero(score > threshold)
    return [int(group[score[group].argmax()]) for group in
            np.split(ids, np.flatnonzero(np.diff(ids) > 1) + 1) if len(group)]


def _timeout(seconds, deadline):
    if deadline is None:
        return seconds
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return min(seconds, remaining)


def _ocr(crops, alternate=False, deadline=None):
    # One line per source cell. A missing OCR line must never shift its neighbours.
    tile, height = 620, 80
    canvas = Image.new('L', (tile, height * len(crops)), 255)
    for i, crop in enumerate(crops):
        if alternate:
            crop = crop[:, 5:-5]
            ink = np.flatnonzero((crop < 155).sum(1) > 5)
            if ink.size:
                crop = crop[ink.min():ink.max()+1]
        im = Image.fromarray(crop)
        im.thumbnail((tile-20, height-20))
        canvas.paste(im, (10, i*height + (height-im.height)//2))
    stream = io.BytesIO()
    canvas.save(stream, format='PNG')
    proc = subprocess.run(['tesseract', 'stdin', 'stdout', '-l', 'eng' if alternate else 'rus', '--psm', '6',
                           '-c', 'tessedit_create_tsv=1'],
                          input=stream.getvalue(), stdout=subprocess.PIPE, check=True, timeout=_timeout(30, deadline))
    texts = [''] * len(crops)
    for line in proc.stdout.decode().splitlines()[1:]:
        parts = line.split('\t')
        if len(parts) == 12 and parts[0] == '5':
            y, h = int(parts[7]), int(parts[9])
            if y // height == (y+h-1) // height and y // height < len(crops):
                texts[y // height] += parts[-1]
    return texts


def _single(crop, ratio, deadline=None):
    image = Image.fromarray(crop)
    stream = io.BytesIO()
    image.resize((int(image.width*ratio), int(image.height*ratio))).save(stream, format='PNG')
    proc = subprocess.run(['tesseract', 'stdin', 'stdout', '-l', 'rus', '--psm', '7'],
                          input=stream.getvalue(), stdout=subprocess.PIPE, check=True, timeout=_timeout(5, deadline))
    return proc.stdout.decode().strip()


def _code(text):
    if re.fullmatch(r'[0-9]+(?:\.[0-9]+)+\.?', text):
        return text.rstrip('.')


def _weekly_table(page, deadline=None):
    """A4 weekly chart with vertical Monday labels, code and duration columns."""
    import datetime as dt
    import pymupdf
    if not 810 <= max(page.rect.width, page.rect.height) <= 870:
        return
    pix = page.get_pixmap(matrix=pymupdf.Matrix(4, 4), colorspace=pymupdf.csGRAY)
    raw = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    a = np.rot90(raw, -1) if pix.height > pix.width else raw
    mask = a < 150
    borders = _lines(mask.mean(0), .28)
    if len(borders) < 10:
        return
    left, code_end, unit, qty, first = borders[:5]
    last = borders[-1]
    if not (80 < code_end-left < 150 and unit-code_end > 500 and
            40 < qty-unit < 80 and 55 < first-qty < 95):
        return
    step = np.median(np.diff(borders[-6:]))
    if not 42 <= step <= 58:
        return
    count = round((last-first)/step)
    if not 10 <= count <= 60:
        return
    xs = np.rint(np.linspace(first, last, count+1)).astype(int)
    if any(abs(x-y) > 4 for x,y in zip(xs[-6:], borders[-6:])):
        return
    ys = _lines((a[:,left+8:code_end-8] < 160).mean(1), .55)
    if len(ys) < 7 or not 130 <= ys[1]-ys[0] <= 155 or not 24 <= ys[2]-ys[1] <= 32:
        return
    weeks = []
    for l, r in zip(xs, xs[1:]):
        token = np.rot90(a[ys[1]-83:ys[1]+1,l+6:r-6], -1)
        label = _single(token, 2, deadline)
        if not re.fullmatch(r'[0-9]{2}\.[0-9]{2}\.[0-9]{2}', label) or label != _single(token, 3, deadline):
            return
        try:
            day = dt.datetime.strptime(label, '%d.%m.%y').date()
        except ValueError:
            return
        if day.weekday() or (weeks and day-weeks[-1] != dt.timedelta(days=7)):
            return
        weeks.append(day)
    bands = []
    for top,bottom in zip(ys[2:],ys[3:]):
        if not 22 <= bottom-top <= 120:
            break
        bands.append((top,bottom))
    if not 4 <= len(bands) <= 75:
        return

    def column(x, end, inset):
        cells = []
        for top,bottom in bands:
            crop = a[top+inset:bottom-3,x:end]
            im = Image.fromarray(crop)
            cells.append(np.pad(np.asarray(im.resize((im.width*2, im.height*2))),
                                ((3,3),(8,8)), constant_values=255))
        return _ocr(cells, True, deadline)

    codes = column(left+6, code_end-6, 4)
    durations = column(qty+5, first-5, 7)
    rows = []
    seen = set()
    for (top,bottom), label, duration in zip(bands, codes, durations):
        if not label and not duration:
            continue
        code = _code(label)
        if not code or code in seen or not re.fullmatch('[1-9][0-9]{0,2}', duration):
            return
        seen.add(code)
        patches = [a[(top+bottom)//2-1:(top+bottom)//2+8, x-8:x+9]
                   for x in (xs[:-1]+xs[1:])//2]
        # A merged mobilisation note has no internal weekly rules.
        skip = 0
        for y in (top, bottom):
            rules = [(a[y-1:y+8,l+5:r-5] < 160).mean(1).max() > .8
                     for l,r in zip(xs[:5],xs[1:])]
            if rules == [False]*4 + [True]:
                skip = 4
        marked = _weekly_marks(patches[skip:], int(duration))
        if marked:
            marked = [i+skip for i in marked]
        if not marked:
            return
        strip = Image.fromarray(a[top-2:bottom+10, left:last+3])
        strip.thumbnail((1420,130))
        buf = io.BytesIO()
        strip.convert('L').point(lambda v: 255 if v > 175 else 0, mode='1').save(buf, format='PNG')
        rows.append(dict(index=len(rows)+1, code=code, days=int(duration),
                         start=weeks[marked[0]].isoformat(), finish=weeks[marked[-1]].isoformat(),
                         image=base64.b64encode(buf.getvalue()).decode()))
    if rows and sum(len(r['image']) for r in rows) < 420000:
        return dict(kind='calendar', rows=rows)


def _weekly_marks(patches, days):
    """Only a single uninterrupted bar of the printed duration can be a range."""
    marked = []
    for i, patch in enumerate(patches):
        values = np.sort(patch, axis=None)
        if len(values) != 153:
            return
        if values[-16] <= 180:
            marked.append(i)
        elif values[15] < 225:
            return
    if (marked and len(marked)*7 == days and marked[-1]-marked[0]+1 == len(marked)):
        return marked



def _source_scope(row, estimate):
    """Only show a heading bound to the exact exported position."""
    if not estimate or not row.get('source_sha256') or row['source_sha256'] != estimate.get('sha256'):
        return None, None
    e, i = row.get('estimate'), row.get('index')
    tables = estimate.get('estimates') or []
    if type(e) is not int or not 0 <= e < len(tables):
        return None, None
    positions = tables[e].get('positions') or []
    if type(i) is not int or not 0 <= i < len(positions):
        return None, None
    position = positions[i]
    if any(not row.get(k) or row[k] != position.get(k) for k in ('number', 'name', 'unit')):
        return None, None
    group = position.get('group') or {}
    name = group.get('name') if group.get('number') == row['number'].rpartition('.')[0] else None
    return position.get('section'), name


def _weekly_code_review(book, scan, rows, estimate=None):
    """Compare literal codes in the exported selection only. Never assign a date."""
    if not scan or not rows:
        return
    by_code = {}
    scan_row = 3
    for page in scan['pages']:
        for line in page['rows']:
            code = line.get('code')
            if not code or not line.get('days'):
                return
            scan_row += 1
            by_code.setdefault(code, []).append((page['page'], line, scan_row))
    if not by_code:
        return
    sheet = book.create_sheet('Сверка РДС с неделями')
    sheet.freeze_panes = 'C4'
    sheet.merge_cells('A1:I1')
    sheet['A1'] = 'Черновик. Сравнение только по номерам. Проверьте состав работ по изображению на листе «ГПР — скан».'
    sheet.merge_cells('A2:I2')
    sheet['A2'] = 'Указаны понедельники первой и последней недель. Они не задают сроки позиции и не участвуют в расчёте.'
    sheet.append(['№ РДС', 'Работа по РДС', 'Ед.', 'Объём РДС', 'Код ГПР', 'Стр. скана',
                  'Первая неделя', 'Последняя неделя', 'Что проверить', 'Раздел РДС', 'Группа РДС', 'Строка ГПР из скана'])
    for j, width in enumerate((13, 61, 10, 14, 14, 12, 16, 16, 42, 42, 34, 30), 1):
        sheet.column_dimensions[get_column_letter(j)].width = width
    for row in rows:
        section, group = _source_scope(row, estimate)
        number = str(row.get('number') or '').strip()
        parent = number.rpartition('.')[0]
        codes = [k for k in (number, parent) if k in by_code] if re.fullmatch(r'[0-9]+(?:\.[0-9]+)+', number) else []
        matches = [item for k in codes for item in by_code[k]]
        code = page_no = start = end = None
        if len(matches) == 1:
            page_no, line, target = matches[0]
            code = line['code']
            start, end = _date(line['start']), _date(line['finish'])
            note = ('Совпал номер. Совпадает ли работа?' if code == number else
                    'Совпал номер раздела. Включена ли позиция в эту работу?')
        elif matches:
            note = 'Несколько совпадений. Уточните строку графика.'
        else:
            note = 'Код позиции или её раздела не найден. Укажите строку ГПР.'
        if code == parent and code and group and 'Т3 и Т4' in group:
            note = 'В РДС объединены Т3 и Т4. В строке ГПР указаны обе системы? Если только Т3, уточните срок Т4.'
        elif code and section and not group:
            note = 'Группа РДС не подтверждена. Сверьте работу и систему по скану.'
        sheet.append([number, row.get('name'), row.get('unit'), row.get('contract_quantity'),
                      code, page_no, start, end, note, section, group, None])
        if code and 'ГПР — скан' in book.sheetnames:
            from openpyxl.worksheet.hyperlink import Hyperlink
            link = sheet.cell(sheet.max_row, 12, f'ГПР {code} · открыть строку скана')
            link.hyperlink = Hyperlink(ref=link.coordinate, location=f"'ГПР — скан'!D{target}")
            link.font = Font(color='185B94', underline='single')
        i = sheet.max_row
        sheet.row_dimensions[i].height = min(405, max(78, 16*(2+len(str(row.get('name') or ''))//48)))
        for cell in sheet[i]:
            if isinstance(cell.value, str):
                cell.value = _text(cell.value)
                cell.data_type = 's'
            if cell.column in (7, 8):
                cell.number_format = 'dd.mm.yyyy'
            cell.alignment = Alignment(wrap_text=True, vertical='center')
            cell.fill = PatternFill('solid', fgColor='FFF0C9' if code is None else 'EDF5FA' if i%2 else 'FFFFFF')
    for i in (1, 2, 3):
        sheet.row_dimensions[i].height = 36
        for cell in sheet[i]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='173551' if i < 3 else '186B67')
            cell.alignment = Alignment(wrap_text=True, vertical='center')
    sheet.auto_filter.ref = f'A3:L{sheet.max_row}'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = '1:3'


def _scan_sheet(book, scan):
    import base64
    from openpyxl.drawing.image import Image
    page = book.create_sheet('ГПР — скан', 0)
    page.merge_cells('A1:D1')
    page['A1'] = 'ЧЕРНОВИК ГПР. Даты распознаны по скану. Привязка к РДС и сроки работ не подтверждены.'
    page['A1'].font = Font(bold=True, color='994400')
    page.merge_cells('A2:D2')
    page['A2'] = _text(scan['filename'])
    page['A2'].data_type = 's'
    page['A2'].comment = Comment(scan['sha256'], 'DevelopAid')
    weekly = any(r.get('days') for e in scan['pages'] for r in e['rows'])
    if weekly:
        page['A1'] = 'Черновик ГПР. Для недельных строк указаны понедельники первой и последней отмеченных недель. Сроки не утверждены.'
        page.append(['Стр. / код или строка','Начало / неделя','Конец / неделя','Исходная строка графика'])
    else:
        page.append(['Стр. / строка','Начало','Окончание','Исходная строка с разделами и номерами работ'])
    for c,w in zip('ABCD',(16,16,16,150)):
        page.column_dimensions[c].width = w
    if weekly:
        page.column_dimensions['A'].width = 24
    page.freeze_panes = 'D4'
    for entry in scan['pages']:
        for row in entry['rows']:
            page.append([str(entry['page'])+' / '+(str(row['code'])+' · нед.' if row.get('days') else str(row['index'])),_date(row['start']),_date(row['finish'])])
            n = page.max_row
            for col in 'BC':
                page[col+str(n)].number_format = 'dd.mm.yyyy'
            image = Image(io.BytesIO(base64.b64decode(row['image'],validate=True)))
            image.height = 1000*image.height/image.width
            image.width = 1000
            page.row_dimensions[n].height = max(31, image.height*.75+4)
            page.add_image(image, 'D'+str(n))


def audit(card, pdf, *, deadline=None):
    """Only an exact retained single-page original against one identified amended estimate."""
    import pymupdf
    comparison = card.get('rds_comparison') or {}
    if not comparison.get('available') or not comparison.get('rows'):
        raise ValueError('Нет действующей РДС.')
    documents = card['documents']
    sha = hashlib.sha256(pdf).hexdigest()
    charts = [d for d in documents if d.get('sha256') == sha]
    estimates = [d for d in documents if d.get('sha256') == comparison.get('estimate_sha256')]
    if len(charts) != 1 or len(estimates) != 1:
        raise ValueError('Не удалось подтвердить документы карточки.')
    chart, estimate = charts[0], estimates[0]
    contract = chart.get('contract') or {}
    if (not contract.get('number') or not contract.get('date') or contract != estimate.get('contract')
            or (chart.get('scan') or {}).get('card_number_found') is not True or chart.get('agreement')
            or not estimate.get('estimates') or not (estimate.get('agreement') or {}).get('date')):
        raise ValueError('Проверьте основной договор и редакцию РДС.')
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        table = _weekly_table(doc[0], deadline) if len(doc) == 1 else None
    if not table:
        raise ValueError('Не подтверждены недельная шкала, коды или длительность.')
    scan = dict(filename=chart['filename'], sha256=sha, pages=[dict(page=1, rows=table['rows'])])
    book = Workbook()
    book.remove(book.active)
    _scan_sheet(book, scan)
    _weekly_code_review(book, scan, comparison['rows'], estimate)
    sheet = book.worksheets[-1]
    sheet['A1'] = 'Сверка по номерам. ГПР из договора и РДС по ДС от ' + estimate['agreement']['date'] + '. Проверьте корпус, систему и состав работ на листе «ГПР — скан».'
    sheet['A1'].comment = Comment(comparison['estimate_sha256'], 'DevelopAid')
    _review_questions(book, sheet)
    book.active = sheet
    return book


def _review_questions(book, detail):
    """Group related checks without treating a code as a confirmed match."""
    from openpyxl.worksheet.hyperlink import Hyperlink
    groups = {}
    for i, row in enumerate(detail.iter_rows(min_row=4, values_only=True), 4):
        number, _, _, _, code, _, first, last, note, section, group, _ = row
        parent = str(number or '').rpartition('.')[0]
        key = (section, group, code, first, last, note, parent if parent and section else i)
        groups.setdefault(key, []).append((i, number, row[1]))
    sheet = book.create_sheet('Вопросы ПТО')
    sheet.freeze_panes = 'B4'
    sheet.merge_cells('A1:G1')
    sheet['A1'] = 'Сверка по номерам. Состав этапа проверьте по скану. Даты обозначают начало первой и последней недель.'
    sheet.merge_cells('A2:G2')
    sheet['A2'] = 'Нажмите на номера РДС, чтобы открыть первую позицию. Запишите ответ в жёлтой ячейке. Ответы не изменяют график в Мониторе.'
    sheet.append(['Позиции РДС', 'Раздел и группа РДС', 'Код ГПР', 'Первая неделя',
                  'Последняя неделя', 'Что проверить', 'Ответ ПТО'])
    for col, width in enumerate((27, 39, 13, 16, 16, 43, 32), 1):
        sheet.column_dimensions[get_column_letter(col)].width = width
    for (section, group, code, first, last, note, _), positions in groups.items():
        # Bound the size of a group so the entire list remains visible.
        for offset in range(0, len(positions), 12):
            part = positions[offset:offset+12]
            numbers = ', '.join(str(n or '—') for _, n, _ in part)
            scope = '\n'.join(x for x in (section, group) if x)
            if not group and len(part) == 1:
                scope = '\n'.join(filter(None, (scope, part[0][2])))
            question = note
            if code and group and 'Т3 и Т4' in group:
                question = f'Включает ли этап {code} обе системы Т3 и Т4? Если нет, укажите отдельный этап и недели для Т4.'
            elif code:
                question = (f'Какие позиции входят в этап {code} в указанные недели? '
                            'Для остальных укажите этап и недели.')
            elif not first and not last:
                question = 'Укажите лист, код этапа и недели для этих позиций. Если этапа нет, отметьте это в ответе.'
            sheet.append([numbers, scope, code, first, last, question, None])
            i = sheet.max_row
            cell = sheet.cell(i, 1)
            cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{detail.title}'!A{part[0][0]}")
            cell.font = Font(color='185B94', underline='single')
            sheet.row_dimensions[i].height = min(405, max(96, 17*(2+max(len(numbers)//19, len(scope)//31))))
            for cell in sheet[i]:
                if isinstance(cell.value, str):
                    cell.value = _text(cell.value)
                    cell.data_type = 's'
                if cell.column in (4, 5):
                    cell.number_format = 'dd.mm.yyyy'
                cell.alignment = Alignment(wrap_text=True, vertical='center')
                cell.fill = PatternFill('solid', fgColor='FFF0C9' if cell.column == 7 else
                                        'EDF5FA' if i % 2 else 'FFFFFF')
    for i in (1, 2, 3):
        sheet.row_dimensions[i].height = 36
        for cell in sheet[i]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='173551' if i < 3 else '186B67')
            cell.alignment = Alignment(wrap_text=True, vertical='center')
    sheet.auto_filter.ref = f'A3:G{sheet.max_row}'
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_setup.orientation = 'landscape'
    sheet.page_setup.fitToWidth = 1
    sheet.page_setup.fitToHeight = 0
    sheet.print_title_rows = '1:3'
