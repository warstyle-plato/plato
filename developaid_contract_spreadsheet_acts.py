"""Direct XLS/XLSX KS2 preview with source cells, never a KS6 import.

The bounded native workbook reader supplies saved cell values. Formulas, links
and macros are never run. A label and its value cells establish each header;
filenames, worksheet names and neighbouring workbooks supply no missing data.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import math
from pathlib import PurePosixPath
import re

import developaid_contract_documents as documents
import developaid_monitor_ledgers as ledgers

SCHEMA = 'ks2-spreadsheet-cell-preview-v1'
READER_VERSION = 1
MAX_PREVIEW_BYTES = 512 * 1024  # Bounded source cells for full-length combined acts.


class KS2WorkbookProblem(ValueError):
    pass


def _text(value):
    if value is None or type(value) is bool:
        return ''
    if type(value) is float:
        if not math.isfinite(value):
            return ''
        if value.is_integer():
            return str(int(value))
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return str(value)


def _day(value):
    # A numeric quantity is not an Excel date; the native reader types dates.
    return ledgers._day(value) if isinstance(value, (str, dt.date, dt.datetime)) else None


def _number(value):
    text = _text(value).strip()
    return text if re.fullmatch(r'[\w./-]{1,80}', text) and not _day(value) else None


def _source(filename, sha, sheet, row, **cells):
    return {'filename': filename, 'file_sha256': sha, 'sheet': sheet,
            'row': row, 'cells': cells}


_LABELS = {'номер документа', '№ документа', 'номер акта', 'дата составления', 'дата акта',
           'начало отчетного периода', 'окончание отчетного периода', 'с', 'по'}


def _field(rows, labels, parse, filename, sha, sheet):
    found = []
    for ri, row in enumerate(rows):
        for ci, value in enumerate(row):
            if ledgers._norm(value).rstrip(' :') not in labels:
                continue
            right = next(((ri, j, v) for j, v in enumerate(row[ci+1:], ci+1)
                          if _text(v).strip()), None)
            # Another form label is not this label's value. Standard form
            # values may instead stand directly underneath the same column.
            if right and ledgers._norm(right[2]).rstrip(' :') in _LABELS:
                right = None
            if right is None or parse(right[2]) is None:
                below = next(((j, ci, rows[j][ci]) for j in range(ri+1, min(ri+3, len(rows)))
                              if ci < len(rows[j]) and _text(rows[j][ci]).strip()), None)
                candidate = below if below is not None else right
            else:
                candidate = right
            if candidate is not None:
                r, c, raw = candidate
                found.append((parse(raw), _source(filename, sha, sheet, r+1,
                    value=ledgers._cell(c+1, r+1), label=ledgers._cell(ci+1, ri+1))))
    values = {value for value, _ in found if value is not None}
    if len(values) == 1 and all(value is not None for value, _ in found):
        return next(iter(values)), found[0][1]
    return None, None


def _header_sources(rows, header, columns):
    """Point to printed labels, including the origin of vertical merges."""
    def at(column):
        cells = []
        if column < len(rows[header]) and _text(rows[header][column]).strip():
            cells.append(ledgers._cell(column+1, header+1))
            if (ledgers._norm(rows[header][column]) == 'измерения' and header
                    and column < len(rows[header-1])
                    and ledgers._norm(rows[header-1][column]) == 'единица'):
                cells.insert(0, ledgers._cell(column+1, header))
        else:
            for r0, c0, r1, c1 in getattr(rows, 'header_merges', ()):
                if (c0 == column and r0 < header <= r1 and r1-r0 <= 3
                        and (c0 == c1 or (column == columns['unit'] and c1 == c0+1
                                          and ledgers._norm(rows[r0][c0]) == 'единица измерения'))):
                    cells.append(ledgers._cell(column+1, r0+1))
        return cells
    result = {key: at(columns[column]) for key, column in
              (('order', 'order'), ('number', 'number'), ('unit', 'unit'), ('quantity', 'work'))}
    result['name'] = [cell for col in columns['name'] for cell in at(col)]
    result['money'] = [at(col) for col in columns['money']]
    if columns['material'] is not None:
        result['quantity_material'] = at(columns['material'])
    return result


def _row_source(filename, sha, sheet, row_number, row, columns, formula_map, headers):
    at = lambda col: ledgers._cell(col+1, row_number)
    cells = {'order': at(columns['order']), 'number': at(columns['number']),
             'name': [at(col) for col in columns['name'] if col < len(row) and _text(row[col]).strip()],
             'unit': at(columns['unit']), 'quantity': at(columns['work']),
             'money': [at(col) for col in columns['money']]}
    if columns['material'] is not None:
        cells['quantity_material'] = at(columns['material'])
    source = _source(filename, sha, sheet, row_number, **cells)
    selected = {columns['order'], columns['number'], columns['unit'], columns['work'],
                *columns['name'], *columns['money']}
    if columns['material'] is not None:
        selected.add(columns['material'])
    source['formulas'] = {at(col): formula_map[row_number, col]
                          for col in selected if (row_number, col) in formula_map}
    source['headers'] = headers
    source['uncached_formulas'] = [at(col) for col in sorted(selected)
                                  if col < len(row) and row[col] == ledgers._UNCACHED_FORMULA]
    return source


def _standalone_headers(cells, merges):
    """Recognize two printed KS-2 variants without changing data or PDF layouts."""
    for top, left, bottom, right in merges:
        if top != bottom or top+1 >= min(100, len(cells)) or right-left != 2 or left < 4:
            continue
        title, header = cells[top:top+2]
        if (len(title) <= right or len(header) <= right
                or ledgers._norm(title[left]) != 'выполнено работ'
                or any(title[right+1:])):
            continue
        sub = [ledgers._norm(v) for v in header[left:right+1]]
        if (sub[0] != 'количество' or not sub[1].startswith('цена за единицу,')
                or not sub[2].startswith('стоимость,')):
            continue
        # A two-column unit heading above one column of units. Only ignore
        # the isolated serial-number annotation outside the table.
        wide = (top, left-2, top+1, left-1) in merges
        unit = left-2 if wide else left-1
        if (unit < 3 or ledgers._norm(title[unit]) != 'единица измерения'
                or ledgers._norm(title[unit-1]) != 'наименование работ'
                or ledgers._norm(header[unit-3]) != 'по порядку'):
            continue
        position = ledgers._norm(header[unit-2])
        tail = [ledgers._norm(v) for v in header[right+1:] if v]
        if not wide and position == 'позиции по расчету' and not tail:
            header[unit-2] = 'позиции по смете'
        elif (wide and position == 'позиции по смете' and not any(header[unit:left])
              and tail in ([], ['исправлена нумерация по порядку'])):
            for row in cells[top+2:]:
                if any(row[left-1:left]) or any(row[right+1:]):
                    raise KS2WorkbookProblem('Есть данные вне подтверждённых граф КС-2.')
                # Follow _act_rows through section subtotals to the priced final total.
                label = documents._space(' '.join(row)).lower()
                if (len(row) > right and not documents._space(row[unit-3]).isdigit()
                        and label.startswith(('итого', 'всего')) and 'в том числе' not in label
                        and not documents._SECTION_TOTAL.match(label)
                        and documents._amount(row[right]) is not None):
                    break
            header[unit] = title[unit]
            header[right+1:] = [''] * (len(header)-right-1)


def _split_act_cells(cells, merges):
    """Bound the native material/work columns before the parallel estimate."""
    candidates = []
    for top, title in enumerate(cells[:99]):
        labels = [ledgers._norm(v) for v in title]
        if 'сметный расчет' not in labels or 'кол-во смр' not in labels:
            continue
        left = labels.index('сметный расчет')
        if (top+1 >= len(cells) or left < 11 or labels.count('сметный расчет') != 1
                or (top, left, top, left+6) not in merges
                or labels[left-7:left-5] != ['кол-во материалов', 'кол-во смр']
                or any((top, col, top+1, col) not in merges for col in range(left-7, left))
                or any(cells[top+1][col] != title[col] for col in range(left-7, left))):
            raise KS2WorkbookProblem('Не подтверждена граница акта и сметного расчёта.')
        candidates.append((top, left))
    if not candidates:
        return None
    if len(candidates) != 1:
        raise KS2WorkbookProblem('Несколько таблиц выполнения в листе акта.')
    top, left = candidates[0]
    projected = [row[:left] for row in cells]
    # The PDF layout validator joins the two levels. Count the merged label once.
    projected[top][left-5:left] = [''] * 5
    header, layout = documents._act_layout(projected[:100])
    if (header != top+1 or not layout or layout['material'] != left-7
            or layout['work'] != left-6 or layout['money'] != list(range(left-5, left))):
        raise KS2WorkbookProblem('Не подтверждены графы материалов и СМР до сметы.')
    # A page subtotal would stop the generic row reader before the final act.
    closed = False
    for row in projected[header+1:]:
        label = documents._space(' '.join(row)).lower()
        if label.startswith(('итого', 'всего')) and not documents._SECTION_TOTAL.match(label):
            caption = documents._space(' '.join(row[:left-5])).lower().rstrip(' :')
            if closed or caption not in ('итого по акту', 'всего работ'):
                raise KS2WorkbookProblem('Неоднозначный итог раздельной таблицы акта.')
            closed = True
        elif closed and len(row) > layout['order'] and row[layout['order']].strip().isdigit():
            raise KS2WorkbookProblem('После итога акта найдена ещё одна позиция.')
    return projected


def _current_act_cells(cells, merges):
    """Use only the explicitly merged current-act group before reference columns."""
    matches = []
    for top, left, bottom, right in merges:
        if top != bottom or top+1 >= min(100, len(cells)) or right-left != 2:
            continue
        labels = [ledgers._norm(v) for v in cells[top]]
        if right+1 >= len(labels) or labels[left] != 'выполнено работ':
            continue
        if labels[right+1] not in ('по договору', 'сметный расчет', 'сметный объем'):
            continue
        sub = [ledgers._norm(v) for v in cells[top+1][left:right+1]]
        if (len(sub) != 3 or sub[0] not in ('количество', 'кол-во')
                or not sub[1].startswith('цена за единицу,') or not sub[2].startswith('стоимость,')):
            raise KS2WorkbookProblem('Не подтверждены графы количества, цены и стоимости акта.')
        if labels.count('выполнено работ') != 1:
            raise KS2WorkbookProblem('Несколько групп выполнения в шапке акта.')
        matches.append((top+1, left, right))
    if not matches:
        return cells
    if len(matches) != 1:
        raise KS2WorkbookProblem('Несколько таблиц выполнения в листе акта.')
    header, left, right = matches[0]
    projected = [row[:right+1] for row in cells]
    found, columns = documents._act_layout(projected[:100])
    if (found != header or not columns or columns['work'] != left
            or columns['money'] != [left+1, right] or columns['material'] is not None):
        raise KS2WorkbookProblem('Не подтверждены границы граф выполнения в акте.')
    return projected


def _mark_material_deliveries(act, rows, header, columns, merges):
    """A single quantity can describe a materials-only delivery on a split cost form."""
    money = columns['money']
    if (header < 1 or columns['material'] is not None or len(money) != 4
            or money != list(range(columns['work']+1, columns['work']+5))):
        return
    mp, wp, ma, wa = money
    top = header-1
    qty = columns['work']
    if ((top, qty, header, qty) not in merges or ledgers._norm(rows[top][qty]) != 'количество'
            or (top, mp, top, wp) not in merges or (top, ma, top, wa) not in merges
            or len(rows[header]) <= wa or len(rows[top]) <= ma):
        return
    norm = ledgers._norm
    if (norm(rows[top][mp]) != 'стоимость ед. изм. с ндс, руб.'
            or norm(rows[top][ma]) != 'стоимость всего с ндс, руб.'
            or [norm(rows[header][n]) for n in money] !=
               ['материалы, оборудование, инвентарь, (мтр)', 'смр/пнр'] * 2):
        return
    for pos in act['positions']:
        source = pos['source']
        line = rows[source['row']-1]
        if (len(line) <= wa or any(_text(line[n]).strip() != '-' for n in (wp, wa))
                or source.get('uncached_formulas')
                or any(cell in source.get('formulas', {}) for cell in source['cells']['money'][1::2])
                or pos.get('quantity_basis') != 'work' or not pos.get('quantity')
                or not pos['unit_price'].get('material') or not pos['amount'].get('material')):
            continue
        # Allow a one-kopeck adjustment in the printed material amount.
        if abs(pos['unit_price']['material'] * pos['quantity'] - pos['amount']['material']) <= 0.010001:
            pos['quantity_basis'] = 'material'
            pos['quantity_material'] = pos['quantity']


def _agreement_reference(rows, header):
    """Read a single labelled pair as evidence only, never as a new edition."""
    labels = [(i, j) for i, row in enumerate(rows[:header]) for j, v in enumerate(row)
              if ledgers._norm(v).rstrip(' :') == 'дополнительное соглашение']
    if len(labels) != 1:
        return None
    i, j = labels[0]
    if i + 1 >= header:
        return None
    first, second = rows[i], rows[i + 1]
    if j >= len(second) or ledgers._norm(second[j]).rstrip(' :') != 'дата':
        return None
    columns = [[k for k in range(j + 1, len(row)) if _text(row[k]).strip()]
               for row in (first, second)]
    if len(columns[0]) != 1 or columns[0] != columns[1]:
        return None
    k = columns[0][0]
    if any((r + 1, c) in getattr(rows, 'formulas', {}) for r in (i, i + 1) for c in (j, k)):
        return None
    number, date = _text(first[k]).strip(), _day(second[k])
    if not date or not re.fullmatch(r'[1-9][0-9]{0,8}', number):
        return None
    return {'number': number, 'date': date,
            'cells': {'number': ledgers._cell(k + 1, i + 1), 'date': ledgers._cell(k + 1, i + 2)}}


def _read_act(filename, sha, sheet, rows):
    cells = [[_text(value) for value in row] for row in rows]
    # A vertical merged header is one labelled cell spanning the two header
    # rows. Project only that exact saved merge, never a nearby blank column.
    # Data rows retain their original values and addresses.
    for r0, c0, r1, c1 in getattr(rows, 'header_merges', ()):
        if c0 != c1 or r1 == r0 or r1-r0 > 3 or r1 >= min(100, len(cells)):
            continue
        if c0 >= len(cells[r0]) or not cells[r0][c0]:
            continue
        for ri in range(r0+1, r1+1):
            if c0 < len(cells[ri]) and not cells[ri][c0]:
                cells[ri][c0] = cells[r0][c0]
    if not all(re.search(pattern.pattern, ' '.join(' '.join(row) for row in cells[:100]), re.I)
               for pattern in documents._ACT_FORM):
        return None
    _standalone_headers(cells, getattr(rows, 'header_merges', ()))
    merges = getattr(rows, 'header_merges', ())
    split = _split_act_cells(cells, merges)
    original = cells
    cells = split if split is not None else _current_act_cells(cells, merges)
    header, columns = documents._act_layout(cells[:100])
    # The title precedes the table. A work description mentioning an act does
    # not turn an estimate or cumulative ledger into an acceptance act.
    header_text = ' '.join(' '.join(row) for row in cells[:header if header is not None else 100])
    if not all(re.search(pattern.pattern, header_text, re.I) for pattern in documents._ACT_FORM):
        return None
    if header is None or columns is None:
        raise KS2WorkbookProblem(f'Лист «{sheet}»: не распознаны подписанные графы таблицы КС-2. '
                                 'Объём, единица и стоимость не определены по позиции столбца.')
    metadata = ledgers._metadata(rows, filename, sheet)
    act = {'number': None, 'date': None, 'start': None, 'finish': None, 'total': None,
           'positions': [], 'unread_positions': [], 'table_total': None, 'warnings': [],
           'source': {}}
    top = rows[:header]
    reference = _agreement_reference(rows, header)
    if reference:
        act['agreement_reference'] = reference
    fields = (('number', {'номер документа', '№ документа', 'номер акта'}, _number),
              ('date', {'дата составления', 'дата акта'}, _day),
              ('start', {'начало отчетного периода'}, _day),
              ('finish', {'окончание отчетного периода'}, _day))
    for key, labels, parse in fields:
        act[key], source = _field(top, labels, parse, filename, sha, sheet)
        if source is not None:
            act['source'][key] = source
    period_rows = []
    for ri, row in enumerate(top):
        if any('отчетный период' in ledgers._norm(value) for value in row):
            # Retain original row indices for the period's source cells.
            period_rows = top[:min(ri+4, len(top))]
            for key, label in (('start', 'с'), ('finish', 'по')):
                if act[key] is None:
                    relevant = [[] for _ in range(ri)] + period_rows[ri:]
                    act[key], source = _field(relevant, {label}, _day, filename, sha, sheet)
                    if source is not None:
                        act['source'][key] = source
            break
    state = {'section': None, 'group': None, 'table_total': None, 'heading': None}
    formula_map = getattr(rows, 'formulas', {})
    data = cells[header+1:]
    headers = _header_sources(rows, header, columns)
    sources = [_row_source(filename, sha, sheet, ri+1, rows[ri], columns, formula_map, headers)
               for ri in range(header+1, len(rows))]
    if split is not None:
        for source in sources:
            source['current_act_group'] = ledgers._cell(columns['work']+1, header)
    elif cells is not original:
        # Some acts leave the serial column blank. Use the actual sheet row
        # only as a locator, never as the estimate number or quantity.
        for i, (line, source) in enumerate(zip(data, sources)):
            source['current_act_group'] = ledgers._cell(columns['work']+1, header)
            if len(line) > columns['money'][-1]:
                name = ' '.join(line[n].strip() for n in columns['name']).strip()
                if (line[columns['number']].strip() in ('-', '') and re.match(r'^раздел\s+\d+', name, re.I)
                        and not line[columns['unit']].strip()
                        and all(line[n].strip() in ('', '-', '0', '0.0') for n in (columns['work'], *columns['money']))):
                    # An unnumbered section may carry zero formulas in the act.
                    # Its reference cells must not leak into the section title.
                    line[:] = [name] + [''] * (len(line)-1)
                    continue
            if (len(line) > columns['money'][-1] and not line[columns['order']].strip()
                    and documents._CODE.fullmatch(line[columns['number']].strip())
                    and any(line[n].strip() for n in columns['name'])
                    and any(line[n].strip() for n in (columns['unit'], columns['work'], *columns['money']))):
                # A blank unit and price with zero totals can label a group.
                # Require the next numbered child, just as for printed headings.
                if (not line[columns['unit']].strip() and not line[columns['money'][0]].strip()
                        and documents._amount(line[columns['work']]) == 0
                        and documents._amount(line[columns['money'][-1]]) == 0
                        and i+1 < len(data) and len(data[i+1]) > columns['number']
                        and data[i+1][columns['number']].strip().startswith(line[columns['number']].strip()+'.')
                        and documents._CODE.fullmatch(data[i+1][columns['number']].strip())):
                    continue
                source['row_basis'] = 'worksheet_row'
                line[columns['order']] = str(source['row'])
    documents._act_rows(data, columns, None, act, state, source_rows=sources)
    documents._settle_heading(act, state)
    act['table_total'] = state['table_total']
    _mark_material_deliveries(act, rows, header, columns, merges)
    documents._validate_act_positions(act)
    # In a split act the first number beside the label can be materials alone.
    # _act_rows uses only the validated overall cost column for this layout.
    total, source = (None, None) if split is not None else _field(
        rows, {'итого по акту'}, ledgers._number, filename, sha, sheet)
    act['total'] = total if total is not None else act['table_total']
    if source is not None:
        act['source']['total'] = source
    if act['start'] and act['finish'] and act['start'] > act['finish']:
        act['start'] = act['finish'] = None
        act['warnings'].append('Начало отчётного периода позже окончания; период акта не определён.')
    missing = [key for key in ('number', 'date', 'start', 'finish', 'total') if act[key] is None]
    if missing:
        act['warnings'].append('Не все реквизиты акта прочитаны из подписанных ячеек; проверьте исходный лист.')
    for source in metadata['identity_source'].values():
        source['file_sha256'] = sha
    return {'sheet': sheet, 'contract': {'number': metadata['contract'] or None,
                                       'date': metadata['contract_date']},
            'contractor': metadata['contractor'], 'customer': metadata['customer'],
            'identity_source': metadata['identity_source'],
            'identity_warnings': metadata['identity_warnings'],
            'object_scope': metadata['object_scope'], 'system_scope': metadata['system_scope'],
            'site_scope': metadata['site_scope'], 'act': act}


def _compact_preview(result):
    """Factor repeated provenance only inside one combined-act import."""
    if len(result['acts']) != 1:
        return result
    found = result['acts'][0]
    act = found['act']
    positions = act['positions']
    if len(positions) < 2:
        return result
    fields = ('filename', 'file_sha256', 'sheet', 'headers', 'current_act_group')
    lookup, sources, packed = {}, [], []
    for position in positions:
        src = position.get('source') or {}
        if not src.get('current_act_group') or not all(k in src for k in fields):
            return result
        common = {k: src[k] for k in fields}
        source = {'source': common}
        if 'section' in position:
            source['section'] = position['section']
        key = json.dumps(source, ensure_ascii=False, allow_nan=False, sort_keys=True)
        if key not in lookup:
            lookup[key] = len(sources)
            sources.append(source)
        item = {k: v for k, v in position.items() if k not in ('section', 'source')}
        item['source'] = {k: v for k, v in src.items() if k not in fields}
        packed.append([lookup[key], item])
    if len(sources) == len(positions):
        return result
    return dict(result, acts=[dict(found, act=dict(act, positions=packed, shared_sources=sources))])


def _expand_positions(act):
    from copy import deepcopy
    sources = act.pop('shared_sources', None)
    if sources is None:
        return
    expanded = []
    for index, item in act['positions']:
        position = deepcopy(sources[index])
        position['source'].update(item['source'])
        expanded.append(dict(item, **position))
    act['positions'] = expanded


def read(filename: str, data: bytes) -> dict:
    return _read(filename, data, compact=False)


def _read(filename, data, *, compact):
    if PurePosixPath(filename).suffix.lower() not in {'.xls', '.xlsx'}:
        raise KS2WorkbookProblem('Для прямого предпросмотра КС-2 нужен XLS или XLSX.')
    if type(data) is not bytes or not 0 < len(data) <= ledgers.MAX_FILE_BYTES:
        raise KS2WorkbookProblem('Размер книги КС-2 не подтверждён или превышает допустимый предел.')
    sha = hashlib.sha256(data).hexdigest()
    try:
        sheets = ledgers._read_workbook(filename, data, include_header_merges=True)
        acts = [parsed for sheet, rows in sheets
                if (parsed := _read_act(filename, sha, sheet, rows)) is not None]
    except ledgers.LedgerProblem as exc:
        raise KS2WorkbookProblem(str(exc)) from None
    if not acts:
        raise KS2WorkbookProblem('В ячейках книги не найден акт о приёмке выполненных работ КС-2. '
                                 'КС-3, КС-6 и имя файла не заменяют форму КС-2.')
    if sum(len(item['act']['positions']) + len(item['act']['unread_positions']) for item in acts) > ledgers.MAX_ITEMS:
        raise KS2WorkbookProblem('В предпросмотре КС-2 слишком много позиций; книга не применена.')
    result = {'schema': SCHEMA, 'filename': filename, 'file_sha256': sha, 'acts': acts,
              'preview_only': True, 'financial_acceptance': False,
              'formulas_macros_links_executed': False}
    # Bound the compact UTF-8 preview, keeping every source address and value.
    preview_bytes = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    # Direct preview retains its original shape and byte limit. Only the
    # document adapter can consume this private representation. Bound both
    # sizes before expansion, even for a workbook with enormous repeated text.
    if compact and MAX_PREVIEW_BYTES < len(preview_bytes) <= 2 * MAX_PREVIEW_BYTES:
        result = _compact_preview(result)
        preview_bytes = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    if len(preview_bytes) > MAX_PREVIEW_BYTES:
        raise KS2WorkbookProblem('Предпросмотр КС-2 превышает допустимый размер; книга не применена.')
    return result


def document(filename: str, data: bytes) -> dict:
    """One act per retained document; never flatten several acts into one."""
    preview = _read(filename, data, compact=True)
    if len(preview['acts']) != 1:
        raise KS2WorkbookProblem('В книге несколько актов КС-2. Загрузите каждый акт отдельной книгой; '
                                 'номера и периоды не объединены автоматически.')
    found = preview['acts'][0]
    act = found['act']
    _expand_positions(act)
    warnings = [*found['identity_warnings'], *act.pop('warnings')]
    return {'contract': found['contract'], 'agreement': None, 'act': act,
            'estimates': [], 'schedule': None, 'pages': None,
            'warnings': warnings, 'original_format': PurePosixPath(filename).suffix.lower()[1:],
            'spreadsheet_reader': READER_VERSION,
            'spreadsheet_identity': {key: found[key] for key in
                ('customer', 'contractor', 'identity_source', 'object_scope', 'system_scope', 'site_scope')},
            'spreadsheet_source_sha256': preview['file_sha256']}


def _repeated_contractor(value, expected):
    """The full and abbreviated quoted names must independently match the card."""
    pattern = r'(?:"([^"«»()]+)"|«([^"«»()]+)»)'
    match = re.fullmatch(r'Общество с ограниченной отве(?:т)?ственностью ' + pattern +
                         r' \(ООО ' + pattern + r'\)', value, re.I)
    card = re.fullmatch(r'ООО ' + pattern, expected or '', re.I)
    if not match or not card:
        return False
    name = (card[1] or card[2]).casefold()
    return bool(name.strip() and name == (match[1] or match[2]).casefold() == (match[3] or match[4]).casefold())


def require_identity(record: dict, row: dict) -> None:
    """Folder/filename hints cannot establish the act's contract or parties."""
    import developaid_monitor_contracts as contracts
    header, parties = record.get('contract') or {}, record.get('spreadsheet_identity') or {}
    good = (row and ledgers._day(row.get('contract_date'))
            and header.get('date') == row.get('contract_date')
            and bool(header.get('number'))
            and contracts._contract_number(header['number']) == contracts._contract_number(row.get('contract'))
            and all(parties.get(key) and (
                contracts._party_norm(parties[key]) == contracts._party_norm(row.get(key))
                or (key == 'contractor' and _repeated_contractor(parties[key], row.get(key))))
                    for key in ('customer', 'contractor')))
    if not good:
        raise KS2WorkbookProblem('Номер и дата договора или стороны внутри книги КС-2 не совпали с карточкой. '
                                 'Имя файла и папка не подтверждают принадлежность акта.')


def distant_cost_row(record):
    """Early combined sheets could bind current volumes to a later block."""
    if (record.get('original_format') not in ('xls', 'xlsx') or record.get('act_workbook')
            or record.get('spreadsheet_reader') != 1):
        return None
    for pos in (record.get('act') or {}).get('positions', []):
        src = pos.get('source') or {}
        cells = src.get('cells') or {}
        row = src.get('row')
        if (src.get('current_act_group') or type(row) is not int or row < 1
                or not cells.get('quantity_material') or not isinstance(cells.get('money'), list)
                or len(cells['money']) != 3):
            continue
        quantity = re.fullmatch(r'([A-Z]{1,3})[1-9]\d*', str(cells.get('quantity')))
        if quantity:
            col = 0
            for char in quantity[1]:
                col = col * 26 + ord(char) - 64
            if cells['money'][0] != ledgers._cell(col + 1, row):
                return pos
    return None


def compare_retained_cost(record, raw):
    """Read-only, no change to the act, money, matching or historical cuts."""
    if not raw or hashlib.sha256(raw).hexdigest() != record['sha256'] or (
            record.get('spreadsheet_source_sha256') != record['sha256']):
        return None
    fresh = document(record['filename'], raw)
    before, after = record['act'], fresh['act']
    if (any(fresh.get(k) != record.get(k) for k in ('contract', 'spreadsheet_identity', 'original_format'))
            or any(before.get(k) != after.get(k) for k in ('number', 'date', 'start', 'finish'))
            or len(before['positions']) != len(after['positions'])):
        return None
    for a, b in zip(before['positions'], after['positions']):
        if (any(a.get(k) != b.get(k) for k in ('number', 'name', 'unit', 'quantity', 'quantity_material'))
                or any(a['source'].get(k) != b['source'].get(k) for k in ('sheet', 'row', 'file_sha256'))
                or not b['source'].get('current_act_group')):
            return None
    if fresh.get('warnings') or before.get('unread_positions'):
        return None
    total, candidate = before.get('total'), after.get('total')
    if (type(total) not in (float, int) or type(candidate) not in (float, int)
            or total == candidate or candidate != after.get('table_total') or after.get('unread_positions')):
        return None
    for old, new in zip(before['positions'], after['positions']):
        left, right = (p['amount']['total'] for p in (old, new))
        if (type(left) in (int, float) and type(right) in (int, float)
                and round(left, 2) != round(right, 2)
                and distant_cost_row({**record, 'act': {'positions': [old]}})):
            old_cell, new_cell = (p['source']['cells']['money'][-1] for p in (old, new))
            break
    else:
        return None

    def rub(n):
        return f'{n:,.2f}'.replace(',', ' ').replace('.', ',') + ' ₽'
    return (f'Проверьте сумму КС-2. Сохранено {rub(total)}, по графам текущего акта {rub(candidate)}. '
            f'Сравните в оригинале ячейки {old_cell} и {new_cell} в одной строке. Сохранённый акт не изменён.')
