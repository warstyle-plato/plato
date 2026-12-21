"""Read-only review of a ruled calendar annex, independent of plan approval."""
from collections import Counter
import datetime as dt
import io
import re
import subprocess

import numpy as np
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from PIL import Image

from developaid_contract_weekly_scan_audit import _lines, _timeout


def _read(crops, deadline, *, centered=False):
    # Align TSV words by cell. A blank date must not shift later rows.
    tallest = max(c.shape[0] for c in crops)
    height = max(95, tallest+4) if centered else 110
    width = max(c.shape[1] for c in crops)
    if height > 110 or width > 2000 or (not centered and tallest > 95) or any(not c.size for c in crops):
        raise ValueError
    canvas = Image.new('L', (width+24, height*len(crops)), 255)
    for i, crop in enumerate(crops):
        offset = (height-crop.shape[0])//2 if centered else 10
        canvas.paste(Image.fromarray(crop), (12, i*height+offset))
    stream = io.BytesIO()
    canvas.save(stream, format='PNG')
    proc = subprocess.run(['tesseract', 'stdin', 'stdout', '-l', 'rus', '--psm', '6',
                           '-c', 'tessedit_create_tsv=1'], input=stream.getvalue(),
                          stdout=subprocess.PIPE, check=True, timeout=_timeout(25, deadline))
    words = [[] for _ in crops]
    for line in proc.stdout.decode().splitlines()[1:]:
        parts = line.split('\t')
        if len(parts) == 12 and parts[0] == '5':
            y, h = int(parts[7]), int(parts[9])
            if not (0 <= y < y+h <= canvas.height and y//height == (y+h-1)//height):
                raise ValueError
            words[y//height].append(parts[-1])
    return [' '.join(row).strip() for row in words]


def _grid(pdf, page, pages, deadline):
    import pymupdf
    with pymupdf.open(stream=pdf, filetype='pdf') as doc:
        if len(doc) != pages or not 1 <= page <= pages:
            raise ValueError
        sheet = doc[page-1]
        if not (450 <= sheet.rect.width <= 720 and 600 <= sheet.rect.height <= 960):
            raise ValueError
        pix = sheet.get_pixmap(matrix=pymupdf.Matrix(300/72, 300/72), colorspace=pymupdf.csGRAY)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    xs = _lines((a < 140).mean(axis=0), .25)
    ys = _lines((a < 140).mean(axis=1), .63)
    if (len(xs) != 6 or not 4 <= len(ys) <= 70 or min(np.diff(xs)) < 60
            or min(np.diff(ys)) < 28 or ys[0] < 86):
        raise ValueError
    mid = (xs[0]+xs[-1])//2
    title, start, end = _read([a[ys[0]-85:ys[0]-6, mid-550:mid+550],
                               *[a[ys[0]+8:ys[1]-9, xs[i]+10:xs[i+1]-10] for i in (2, 3)]], deadline)
    if ('график производства работ' not in title.lower() or not start.lower().startswith('дата начала')
            or not end.lower().startswith('дата завершения')):
        raise ValueError
    return _columns(a, xs, ys, deadline)


def _columns(a, xs, ys, deadline):
    # Narrow numeric glyphs lose their dots in grey scans. Keep greyscale
    # and both edges for names, especially the second printed line.
    columns = []
    for i, margin in enumerate((12, 6, 16, 16)):
        crops = []
        for y, z in zip(ys[1:], ys[2:]):
            if i < 2:
                inset = 7 if i == 0 else 5
                crop = a[y+inset:z-inset, xs[i]+margin:xs[i+1]-margin]
                if i == 0:
                    crop = np.where(crop > 160, 255, 0).astype(np.uint8)
            else:
                crop = a[y+8:z-8, xs[i]+margin:xs[i+1]-12]
            crops.append(crop)
        columns.append(_read(crops, deadline, centered=i < 2))
    return list(zip(*columns, strict=True))


def _code(text):
    # Only a final separator can be OCR punctuation. Never rewrite a digit
    # or insert missing internal separators.
    match = re.fullmatch(r'(\d+(?:\.\d+)*)(?:[.,])?', text)
    return match[1] if match else ''


def _name(text):
    return ' '.join(text.lower().replace('ё', 'е').split())


def _review(grid, rows):
    counts = Counter(_code(r[0]) for r in grid)
    by_code = Counter(_code(r['number']) for r in rows)
    names = Counter(_name(r[1]) for r in grid)
    by_name = {}
    for row in rows:
        by_name.setdefault(_name(row['name']), []).append(row['number'])
    for index, (code, name, start, end) in enumerate(grid, 1):
        key = _code(code)
        matches = [r for r in rows if key and _code(r['number']) == key]
        try:
            days = [dt.datetime.strptime(v, '%d.%m.%Y').date() for v in (start, end)]
            valid = days[0] <= days[1] and [d.strftime('%d.%m.%Y') for d in days] == [start, end]
        except ValueError:
            valid = False
        target = ''
        if not valid:
            status = 'Проверьте даты по скану'
        elif not key or counts[key] != 1 or by_code[key] > 1:
            status = 'Номер не прочитан или повторяется'
        elif not matches:
            status = 'Нет номера в действующей РДС'
        elif not name or _name(name) != _name(matches[0]['name']):
            status = 'Название отличается. Сверьте номер и работу'
        else:
            target = matches[0]['name']
            status = 'Совпали номер и название. Проверьте даты'
        # An alternative by title is a question, not a match. Keep the
        # exact-match column empty on every code collision or mismatch.
        candidates = by_name.get(_name(name), [])
        if valid and not target and len(name) >= 15 and len(candidates) == names[_name(name)] == 1:
            status += f'. Сверьте с № {candidates[0]} по названию'
        yield index, code, name, start, end, target, status


def audit(card, pdf, sha, page, deadline):
    chart, = [d for d in card['documents'] if d['sha256'] == sha]
    grid = _grid(pdf, page, chart['pages'], deadline)
    book = Workbook()
    sheet = book.active
    sheet.title = 'Сверка дат'
    for i, label in enumerate(['Предварительная сверка. Сроки и выполнение в карточке не меняются.',
                               f"Скан: {chart['filename']} · стр. {page}",
                               'Скан SHA256: '+sha, 'РДС SHA256: '+card['rds_comparison']['estimate_sha256']], 1):
        sheet.merge_cells(start_row=i, end_row=i, start_column=1, end_column=7)
        sheet.cell(i, 1, label)
    sheet.append(['Строка', '№ по скану', 'Название по скану', 'Начало', 'Окончание',
                  'Совпадение в действующей РДС', 'Что проверить'])
    for cell in sheet[5]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='194557')
    for row in _review(grid, card['rds_comparison']['rows']):
        sheet.append(row)
        for cell in sheet[sheet.max_row][1:]:
            cell.data_type = 's'
    for i, width in enumerate((10, 15, 65, 16, 16, 65, 50), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    from openpyxl.styles import Alignment
    for row in sheet.iter_rows(min_row=6):
        sheet.row_dimensions[row[0].row].height = 65
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical='top')
    sheet.freeze_panes = 'C6'
    sheet.auto_filter.ref = f'A5:G{sheet.max_row}'
    return book
