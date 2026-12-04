"""RSS availability and legacy money share one native cached source pass."""
from __future__ import annotations

import copy
import datetime as dt
import io
import os
from pathlib import Path
import pickle
import sys
import xml.etree.ElementTree as ET
import zipfile

import openpyxl
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900
import pytest

import developaid_actuals as actuals
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts


class SourceOpens:
    """Observe native file opens without replacing a reader/library function."""
    def __init__(self, path):
        self.path = str(path)
        self.active = False
        self.count = 0
        sys.addaudithook(self.observe)

    def observe(self, event, args):
        if self.active and event == 'open' and args[0] == self.path:
            if not args[2] & (os.O_WRONLY | os.O_RDWR):
                self.count += 1

    def __enter__(self):
        self.active = True
        return self

    def __exit__(self, *args):
        self.active = False


def rss_book(path, *, epoch=CALENDAR_WINDOWS_1900, amount=125.5, ambiguous=False):
    wb = openpyxl.Workbook()
    wb.epoch = epoch
    sheet = wb.active
    sheet.title = 'Реестр договоров'
    sheet['A1'], sheet['B1'] = 'Заказчик', 'Synthetic customer'
    if ambiguous:
        sheet['A2'], sheet['B2'] = 'Заказчик', 'Other synthetic customer'
    for column, label in {4: 'Дата договора', 8: 'Сумма договора без НДС',
                          12: 'Выполнено по реестру без НДС', 13: 'Срок договора'}.items():
        sheet.cell(5, column, label)
        sheet.cell(6, column, str(column))
    sheet['T1'] = 'Full-width header retained'
    values = [(0, None), (None, 0), (False, True), ('#DIV/0!', '=1+1'),
              ('=0', '=9'), (amount, '1 250,5')]
    for row, (total, completed) in enumerate(values, 9):
        for column, value in {2: 'Synthetic contractor', 3: f'KS-{row}',
                              4: dt.datetime(2026, 1, 2), 5: 'Synthetic work',
                              6: '1.2.', 7: 'Synthetic article', 8: total,
                              9: 1, 10: 2, 11: 3, 12: completed,
                              13: dt.datetime(2026, 12, 31)}.items():
            sheet.cell(row, column, value)
    sheet['T9'] = dt.timedelta(hours=28, minutes=30)
    sheet['T9'].number_format = '[h]:mm:ss'
    raw = io.BytesIO()
    wb.save(raw)
    with zipfile.ZipFile(raw) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    tree = ET.fromstring(parts['xl/worksheets/sheet1.xml'])
    cells = {cell.get('r'): cell for cell in tree.iter(f'{{{ns}}}c')}
    for coordinate, cache in [('L12', '2'), ('H13', '0')]:
        cells[coordinate].find(f'{{{ns}}}v').text = cache
    parts['xl/worksheets/sheet1.xml'] = ET.tostring(tree)
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, payload in parts.items():
            archive.writestr(name, payload)
    return path


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path)
    monkeypatch.setattr(actuals, '_READ_CACHE', type(actuals._READ_CACHE)())
    monkeypatch.setattr(actuals, 'DISK_CACHE_ROOTS', [lambda: tmp_path])
    folder = monitor._project_dir('Synthetic') / 'estimate'
    folder.mkdir(parents=True)
    return rss_book(folder / '2026-12-01.xlsx')


def test_rss_projection_opens_its_cold_source_once(source):
    with SourceOpens(source) as opened:
        rows, day, _ = contracts._read_rss('Synthetic', '2026-12-02')
    assert day == '2026-12-01' and len(rows) == 6
    assert opened.count == 1


def test_history_cuts_reusing_one_rss_do_not_reopen_its_workbook(source):
    # History calls build(previous_cut, include_history=False). Each such
    # register can select the same latest RSS file; all its native raw evidence
    # must reuse the existing reader's cached defensive copy too.
    with SourceOpens(source) as opened:
        views = [contracts._read_rss('Synthetic', cut)
                 for cut in ('2026-12-01', '2026-12-02', '2026-12-03')]
    assert opened.count == 1
    assert views[0] == views[1] == views[2]


@pytest.mark.parametrize('epoch', [CALENDAR_WINDOWS_1900, CALENDAR_MAC_1904])
def test_optional_source_rows_keep_native_types_and_legacy_shape(source, epoch):
    rss_book(source, epoch=epoch)
    native = list(actuals._sheet(source, actuals._CONTRACTS_SHEET))
    legacy = actuals.read_contracts(source)
    rich = actuals.read_contracts(source, _with_source_rows=True)
    raw = rich.pop('_source_rows')
    assert pickle.dumps(rich) == pickle.dumps(legacy)
    assert list(legacy) == ['rows', 'amount', 'paid', 'advances', 'outstanding', 'completed']
    assert pickle.dumps(raw) == pickle.dumps(native)
    assert raw[0][19] == 'Full-width header retained'
    assert raw[8][3] == dt.datetime(2026, 1, 2)
    assert raw[8][19] == dt.timedelta(hours=28, minutes=30)
    assert raw[8][7] == 0 and type(raw[8][7]) is int
    assert raw[9][7] is None and raw[10][7] is False and raw[10][11] is True
    assert raw[11][7] == '#DIV/0!' and raw[11][11] == 2
    assert raw[12][7] == 0 and raw[12][11] is None
    rows, _, notes = contracts._read_rss('Synthetic', '2026-12-02')
    assert [row['amount'] for row in rows] == [0, None, None, None, 0, 125.5]
    assert [row['completed'] for row in rows] == [None, 0, None, 2, None, 1250.5]
    assert all(row['contract_date'] == '2026-01-02' and row['deadline'] == '2026-12-31'
               and row['amount_basis'] == 'without_vat' for row in rows)
    assert not notes


def test_source_payload_cold_ram_and_disk_hits_are_defensive_copies(source):
    with SourceOpens(source) as opened:
        first = actuals.read_contracts(source, _with_source_rows=True)
    expected = copy.deepcopy(first)
    assert opened.count == 1
    first['rows'][0]['amount'] = -999
    first['_source_rows'][0] = ('mutated',)
    with SourceOpens(source) as opened:
        second = actuals.read_contracts(source, _with_source_rows=True)
    assert opened.count == 0 and second == expected
    second['_source_rows'].clear()
    actuals._READ_CACHE.clear()
    with SourceOpens(source) as opened:
        third = actuals.read_contracts(source, _with_source_rows=True)
    assert opened.count == 0 and third == expected
    # Default callers use a distinct existing cache key and retain their shape.
    assert '_source_rows' not in actuals.read_contracts(source)


def test_changed_source_and_distinct_path_cannot_reuse_raw_rows(source):
    before = actuals.read_contracts(source, _with_source_rows=True)
    rss_book(source, amount=225.5)
    info = source.stat()
    os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000))
    with SourceOpens(source) as opened:
        after = actuals.read_contracts(source, _with_source_rows=True)
    assert opened.count == 1
    assert before['_source_rows'][13][7] == 125.5 and after['_source_rows'][13][7] == 225.5
    other = source.with_name('2026-12-02.xlsx')
    other.write_bytes(source.read_bytes())
    os.utime(other, ns=(source.stat().st_atime_ns, source.stat().st_mtime_ns))
    with SourceOpens(other) as opened:
        assert actuals.read_contracts(other, _with_source_rows=True) == after
    assert opened.count == 1


def test_full_header_conflict_and_row_provenance_remain_explicit(source):
    rss_book(source, ambiguous=True)
    rows, _, notes = contracts._read_rss('Synthetic', '2026-12-02')
    assert all(row['customer'] == '' and row['customer_conflict'] for row in rows)
    assert any('разные заказчики' in note for note in notes)
    assert [row['source']['row'] for row in rows] == list(range(9, 15))
    assert rows[0]['source']['amount_header'] == '    Сумма договора без НДС 8  '
    assert rows[0]['source']['completed_cell'] == 'L9'
