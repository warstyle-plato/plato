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
MAX_PREVIEW_BYTES = 256 * 1024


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
                if c0 == c1 == column and r0 < header <= r1 and r1-r0 <= 3:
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
    documents._act_rows(data, columns, None, act, state, source_rows=sources)
    documents._settle_heading(act, state)
    act['table_total'] = state['table_total']
    documents._validate_act_positions(act)
    total, source = _field(rows, {'итого по акту'}, ledgers._number, filename, sha, sheet)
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


def read(filename: str, data: bytes) -> dict:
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
    if len(json.dumps(result, ensure_ascii=False, allow_nan=False).encode()) > MAX_PREVIEW_BYTES:
        raise KS2WorkbookProblem('Предпросмотр КС-2 превышает допустимый размер; книга не применена.')
    return result


def document(filename: str, data: bytes) -> dict:
    """One act per retained document; never flatten several acts into one."""
    preview = read(filename, data)
    if len(preview['acts']) != 1:
        raise KS2WorkbookProblem('В книге несколько актов КС-2. Загрузите каждый акт отдельной книгой; '
                                 'номера и периоды не объединены автоматически.')
    found = preview['acts'][0]
    act = found['act']
    warnings = [*found['identity_warnings'], *act.pop('warnings')]
    return {'contract': found['contract'], 'agreement': None, 'act': act,
            'estimates': [], 'schedule': None, 'pages': None,
            'warnings': warnings, 'original_format': PurePosixPath(filename).suffix.lower()[1:],
            'spreadsheet_reader': READER_VERSION,
            'spreadsheet_identity': {key: found[key] for key in
                ('customer', 'contractor', 'identity_source', 'object_scope', 'system_scope', 'site_scope')},
            'spreadsheet_source_sha256': preview['file_sha256']}


def require_identity(record: dict, row: dict) -> None:
    """Folder/filename hints cannot establish the act's contract or parties."""
    import developaid_monitor_contracts as contracts
    header, parties = record.get('contract') or {}, record.get('spreadsheet_identity') or {}
    good = (row and ledgers._day(row.get('contract_date'))
            and header.get('date') == row.get('contract_date')
            and bool(header.get('number'))
            and contracts._contract_number(header['number']) == contracts._contract_number(row.get('contract'))
            and all(parties.get(key) and contracts._party_norm(parties[key]) == contracts._party_norm(row.get(key))
                    for key in ('customer', 'contractor')))
    if not good:
        raise KS2WorkbookProblem('Номер и дата договора или стороны внутри книги КС-2 не совпали с карточкой. '
                                 'Имя файла и папка не подтверждают принадлежность акта.')
