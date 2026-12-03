"""One metadata load must retain native cached/formula worksheet semantics."""
from __future__ import annotations

import datetime as dt
import gc
import hashlib
import io
from types import SimpleNamespace
import xml.etree.ElementTree as ET
import zipfile

import openpyxl
from openpyxl.styles import Font
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, to_excel
import pytest

import developaid_monitor_ledgers as ledgers


NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'


def typed_book(epoch):
    wb = openpyxl.Workbook()
    wb.epoch = epoch
    wb.active.title = 'Before'
    wb.active['A1'] = 'Before'
    sheet = wb.create_sheet(' Работы ')
    sheet.append(['№ п/п', 'Наименование работ', 'Ед. изм.'])
    sheet.merge_cells('B2:C2')
    sheet['B2'] = 'Раздел'
    sheet['B2'].font = Font(bold=True)
    sheet.append([1, 'Монтаж', 'м2', dt.datetime(2026, 1, 2, 6),
                  dt.timedelta(hours=32, minutes=30), True, '#DIV/0!',
                  '=1+1', '=1-1', '=4*2', '=D3', '=E3', '=H3',
                  'Shared text', '=TRUE()', '=1/0', '="Saved"', '=0', 60])
    sheet['D3'].number_format = sheet['K3'].number_format = 'yyyy-mm-dd hh:mm'
    sheet['E3'].number_format = sheet['L3'].number_format = '[h]:mm:ss'
    sheet['H3'].number_format = '0.000'
    sheet['R3'].number_format = sheet['S3'].number_format = 'yyyy-mm-dd'
    sheet['M4'] = '=H4'
    sheet['B5'] = 'ИТОГО'
    sheet['H5'] = 2
    sheet['H5'].number_format = '0.00'
    wb.create_sheet('After')['A1'] = 'After'
    wb['After'].sheet_state = 'hidden'
    raw = io.BytesIO()
    wb.save(raw)
    with zipfile.ZipFile(raw) as source:
        parts = {name: source.read(name) for name in source.namelist()}
    root = ET.fromstring(parts['xl/worksheets/sheet2.xml'])
    cells = {cell.get('r'): cell for cell in root.iter(f'{{{NS}}}c')}
    for coordinate, value, data_type in [
            ('H3', '2', 'n'), ('I3', '0', 'n'),
            ('K3', str(to_excel(dt.datetime(2026, 1, 2, 6), epoch)), 'n'),
            ('L3', str(32.5 / 24), 'n'), ('M3', '2', 'n'),
            ('O3', '1', 'b'), ('P3', '#DIV/0!', 'e'),
            ('Q3', 'Saved', 'str'), ('R3', '0', 'n'), ('M4', '3', 'n')]:
        cell = cells[coordinate]
        cell.set('t', data_type)
        cell.find(f'{{{NS}}}v').text = value
    cells['M3'].find(f'{{{NS}}}f').attrib.update(t='shared', si='0', ref='M3:M4')
    follower = cells['M4'].find(f'{{{NS}}}f')
    follower.attrib.update(t='shared', si='0')
    follower.text = None
    shared = cells['N3']
    shared.set('t', 's')
    for child in list(shared):
        shared.remove(child)
    ET.SubElement(shared, f'{{{NS}}}v').text = '0'
    parts['xl/worksheets/sheet2.xml'] = ET.tostring(root)
    parts['xl/sharedStrings.xml'] = (
        f'<sst xmlns="{NS}" count="1" uniqueCount="1"><si><t>Shared text</t></si></sst>'
    ).encode()
    content_ns = 'http://schemas.openxmlformats.org/package/2006/content-types'
    content = ET.fromstring(parts['[Content_Types].xml'])
    ET.SubElement(content, f'{{{content_ns}}}Override',
                  PartName='/xl/sharedStrings.xml',
                  ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml')
    parts['[Content_Types].xml'] = ET.tostring(content)
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as target:
        for name, payload in parts.items():
            target.writestr(name, payload)
    return out.getvalue()


def source_streams(monkeypatch, data):
    streams = []

    def bytes_io(value):
        stream = io.BytesIO(value)
        if value == data:
            streams.append(stream)
        return stream

    # Replace only the product's local stream dependency. The io module and
    # openpyxl functions/classes remain native and unmodified.
    monkeypatch.setattr(ledgers, 'io', SimpleNamespace(BytesIO=bytes_io))
    return streams


def assert_source_handles_closed(streams):
    # ZipFile does not own caller-provided BytesIO.close(). Check the archive
    # and XML member handles themselves, including any retained by a traceback.
    for handle in gc.get_objects():
        if isinstance(handle, zipfile.ZipFile) and handle.fp in streams:
            pytest.fail('Source ZIP archive remains open')
        if isinstance(handle, zipfile.ZipExtFile):
            source = getattr(getattr(handle, '_fileobj', None), '_file', None)
            if source in streams:
                assert handle.closed


def test_metadata_has_one_loader_and_all_source_streams_close(monkeypatch):
    data = typed_book(CALENDAR_WINDOWS_1900)
    streams = source_streams(monkeypatch, data)
    result = ledgers._read_workbook('Native.xlsx', data)
    assert [name for name, _ in result] == ['Before', ' Работы ', 'After']
    # One guarded ZIP inventory, followed by one native openpyxl load. A second
    # formula-mode load would reopen the entire source and parse styles again.
    assert len(streams) == 2
    assert_source_handles_closed(streams)


@pytest.mark.parametrize('epoch', [CALENDAR_WINDOWS_1900, CALENDAR_MAC_1904])
def test_cached_formula_types_styles_merges_and_shared_formulas(epoch):
    data = typed_book(epoch)
    digest = hashlib.sha256(data).hexdigest()
    budget = {'text_bytes': 0}
    [(name, rows)] = ledgers._read_workbook('Native.xlsx', data, budget,
                                          sheet_names={'работы'})
    assert name == ' Работы '
    assert rows[2] == [1, 'Монтаж', 'м2', dt.datetime(2026, 1, 2, 6),
                       dt.timedelta(hours=32, minutes=30), True, '#DIV/0!',
                       2, 0, ledgers._UNCACHED_FORMULA,
                       dt.datetime(2026, 1, 2, 6), dt.timedelta(hours=32, minutes=30),
                       2, 'Shared text', True, '#DIV/0!', 'Saved', dt.time(0),
                       dt.datetime(1900, 2, 28) if epoch == CALENDAR_WINDOWS_1900
                       else dt.datetime(1904, 3, 1)]
    assert type(rows[2][5]) is bool and type(rows[2][8]) is int
    assert rows[3][12] == 3
    assert rows.formulas == {(3, 7): '=1+1', (3, 8): '=1-1', (3, 9): '=4*2',
                             (3, 10): '=D3', (3, 11): '=E3', (3, 12): '=H3',
                             (3, 14): '=TRUE()', (3, 15): '=1/0',
                             (3, 16): '="Saved"', (3, 17): '=0', (4, 12): '=H4'}
    assert rows.header_merges == [(1, 1, 1, 2)]
    assert rows.bold_text_cells == {(2, 1)}
    assert rows.money_precision[7] == {'numeric_cells': 1, 'unknown_formats': 0,
                                       'decimal_places': 3}
    assert rows.footer_precision[5][7] == 2
    formula_bytes = sum(len(value.encode('utf-8')) for value in rows.formulas.values())
    value_bytes = sum(len(value.encode('utf-8')) for row in rows for value in row
                      if isinstance(value, str))
    assert budget == {'text_bytes': formula_bytes + value_bytes}
    assert hashlib.sha256(data).hexdigest() == digest


def test_source_streams_close_when_formula_budget_rejects(monkeypatch):
    data = typed_book(CALENDAR_WINDOWS_1900)
    streams = source_streams(monkeypatch, data)
    # The third row's formula pass exceeds the common budget before values
    # are retained. Both independent worksheet streams must release the owner.
    budget = {'text_bytes': 0, 'max_materialized_cells': 40}
    with pytest.raises(ledgers.LedgerProblem, match='общий предел ячеек') as error:
        ledgers._read_workbook('Native.xlsx', data, budget, sheet_names={'работы'})
    assert budget['cell_limit_reached'] is True
    assert error.value.__traceback__ is not None
    assert_source_handles_closed(streams)
