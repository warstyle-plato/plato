"""Read one bounded, itemised KC2 sheet. Never turn a KC3 summary into work."""
from contextlib import closing
import datetime as dt
import hashlib
import io
import math
import re

import openpyxl

import developaid_monitor_ledgers as ledgers
from developaid_monitor_contracts import _party_norm


def _require(ok):
    if not ok:
        raise ValueError('КС-2 Excel требует сверки. Проверьте форму, стороны, договор, период и итоги позиций.')


def _text(value):
    return ' '.join(str(value if value is not None else '').split())


def _money(value):
    _require(type(value) in (float, int) and math.isfinite(value) and abs(value) < 1e15)
    return value


def _day(value):
    _require(isinstance(value, dt.datetime) and value.time() == dt.time())
    return value.date().isoformat()


def _party(header, footer, expected):
    # The printed abbreviation and the legal name must also match the signature line.
    header = _text(header).replace('«', '"').replace('»', '"')
    footer = _text(footer).replace('«', '"').replace('»', '"')
    match = re.match(r'(?:Общество с ограниченной отве(?:т)?ственностью "([^"]+)" \()?'
                     r'(ООО "([^"]+)")(?:\))?(?=,| Адрес|$)', header, re.I)
    _require(match and (not match[1] or match[1] == match[3]) and _party_norm(match[2]) == _party_norm(expected))
    _require(header.count('"') == (4 if match[1] else 2))
    _require(footer.casefold() in ('директор '+match[2].casefold(), 'генеральный директор '+match[2].casefold()))
    return match[2]


def has_kc2_sheet(raw, filename):
    """Select the strict reader by workbook structure, never by file prefix."""
    if not filename.lower().endswith('.xlsx') or not raw.startswith(b'PK'):
        return False
    try:
        ledgers._xlsx_bounds(raw)
        with closing(openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)) as book:
            return 'KC2' in book.sheetnames
    except Exception as exc:
        raise ValueError('Не удалось проверить состав листов КС-2.') from exc


def read(raw, row, filename, uploaded_at):
    import developaid_contract_files as files
    import developaid_contract_documents as documents
    _require(filename.lower().endswith('.xlsx') and raw.startswith(b'PK') and len(raw) <= 5*1024*1024)
    try:
        _require(ledgers._xlsx_bounds(raw) <= 2000)
        with closing(openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)) as book:
            _require(book.sheetnames in (['KC2'], ['KC2', 'KC3']))
            sheet = book['KC2']
            _require(sheet.sheet_state == 'visible' and 7 <= sheet.max_column <= 30 and sheet.max_row <= 2000)
            rows = [None, *sheet.iter_rows(values_only=True)]
    except Exception as exc:
        raise ValueError('Не удалось проверить книгу с листом KC2. Сверьте формат и состав листов.') from exc
    _require(len(rows) > 30)
    extended = (_text(rows[19][4]) == 'Дополнительное соглашение' and _text(rows[20][4]) == 'дата'
                and _text(rows[23][3]) == '№ документа' and _text(rows[23][5]) == 'Отчетный период'
                and _text(rows[24][5]) == 'с' and _text(rows[24][6]) == 'по')
    header = 25 if extended else 23
    table = 29 if extended else 26
    _require(_text(rows[1][6]) == 'Унифицированная форма № КС-2'
             and _text(rows[15][4]) == 'Договор' and _text(rows[16][4]) == 'дата'
             and _text(rows[header][0]) == 'АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ'
             and _text(rows[table][2]) == 'Наименование работ' and _text(rows[table+1][1]) == 'позиции по смете'
             and _text(rows[table+1][4]) == 'количество' and _text(rows[table+1][6]).startswith('стоимость, руб.'))
    contract = dict(number=_text(rows[15][6]), date=_day(rows[16][6]))
    _require(contract['number'] and row.get('contract_date') == contract['date']
             and not files._same_contract(contract, row))
    number = _text(rows[header][3])
    date, start, finish = map(_day, rows[header][4:7])
    _require(re.fullmatch(r'[1-9][0-9]{0,5}', number) and contract['date'] <= start <= finish <= date)
    totals = [i for i in range(table+2, len(rows)) if _text(rows[i][0]).startswith('ИТОГО')]
    _require(len(totals) == 1)
    end = totals[0]
    _require(_text(rows[end][0]) in ('ИТОГО с учетом НДС, руб.', 'ИТОГО по Акту'))
    parties = {}
    for index, label, role in [(6, 'Генподрядчик:', 'customer'), (8, 'Подрядчик:', 'contractor')]:
        indices = [i for i in range(1, len(rows)) if _text(rows[i][0]) == label]
        _require(len(indices) == 2 and indices[0] == index and indices[1] > end)
        parties[role] = _party(rows[index][2], rows[indices[1]][2], row.get(role))
    _require(_party_norm(parties['customer']) != _party_norm(parties['contractor']))
    positions, seen, group = [], set(), None
    for i in range(table+2, end):
        ordinal, code, name, unit, qty, price, amount = rows[i][:7]
        if all(x is None for x in rows[i][:6]) and amount in (None, 0):
            continue
        code, name, unit = map(_text, (code, name, unit))
        if extended:
            code = code.removesuffix('.')
        _require(name and re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', code))
        if not unit and qty is None and price is None and amount is None:
            group = name
            continue
        _require(unit and code not in seen and type(ordinal) is int and ordinal > 0)
        seen.add(code)
        _require(abs(_money(qty)*_money(price)-_money(amount)) < .005)
        positions.append(dict(row=ordinal, number=code, name=name, unit=unit, quantity=qty,
                              quantity_basis='work', quantity_material=None, section=None, group=group,
                              page=None, sheet='KC2', sheet_row=i,
                              unit_price=dict(material=None, work=None, total=price),
                              amount=dict(material=None, work=None, total=amount)))
    total = _money(rows[end][6])
    _require(positions and abs(math.fsum(p['amount']['total'] for p in positions)-total) < .005)
    act = dict(number=number, date=date, start=start, finish=finish, total=total, table_total=total,
               positions=positions, unread_positions=[])
    return dict(sha256=hashlib.sha256(raw).hexdigest(), filename=filename, uploaded_at=uploaded_at,
                reader=documents.READER_VERSION, contract=contract, agreement=None, act=act,
                estimates=[], schedule=None, warnings=[], pages=0, act_workbook=dict(sheet='KC2', parties=parties))
