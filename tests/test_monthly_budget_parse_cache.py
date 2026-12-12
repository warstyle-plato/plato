"""Native budget results stay complete while repeated month reads reuse parsing."""
from __future__ import annotations

import concurrent.futures
import datetime as dt
from decimal import Decimal
import io
import json
import threading
import zipfile

import openpyxl
import pytest

import developaid_monthly_budget as monthly
import developaid_monthly_budget_cache as cache


@pytest.fixture(autouse=True)
def empty_cache():
    clear = monthly.read_budget.cache_clear
    clear()
    yield
    clear()


def workbook(month=1, amount=100):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = 'П-Ф'
    names = ('Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
             'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь')
    sheet.cell(1, 1, 'План-факт БДДС')
    sheet.cell(4, 5, f'{names[month-1]} 2026')
    sheet.cell(5, 5, 'ПЛАН')
    sheet.cell(5, 6, 'ФАКТ')
    for row, name in enumerate(monthly._BUDGET_ROWS.values(), 6):
        sheet.cell(row, 1, name)
        sheet.cell(row, 5, -amount * (100 if row == 6 else 10))
        sheet.cell(row, 6, -amount * (90 if row == 6 else 8))
    output = io.BytesIO()
    book.save(output)
    book.close()
    return output.getvalue()


def observe_workbooks(monkeypatch):
    native = openpyxl.load_workbook
    calls = []
    def load(*args, **kwargs):
        calls.append(1)
        return native(*args, **kwargs)
    monkeypatch.setattr(openpyxl, 'load_workbook', load)
    return calls


def test_native_parser_complete_dto_round_trips_and_returns_independent_values(monkeypatch):
    raw = workbook()
    expected = monthly.read_budget.__wrapped__(raw)
    calls = observe_workbooks(monkeypatch)
    first = monthly.read_budget(raw)
    assert first == expected
    first['months']['2026-01-01']['construction_with_service']['plan'] = 999
    first['articles_missing'].append('changed by another reader')
    assert monthly.read_budget(bytes(bytearray(raw))) == expected
    assert monthly.read_budget(raw) == expected
    assert len(calls) == 1


def test_all_twelve_month_selections_and_values_match_without_repeated_xlsx_parses(monkeypatch, tmp_path):
    files = []
    for month in range(1, 13):
        path = tmp_path / f'2026-{month:02}-01_2026-{month:02}_2026-{month:02}.xlsx'
        path.write_bytes(workbook(month, month))
        files.insert(0, path)
    monkeypatch.setattr(monthly, '_budget_files', lambda project, cut: files)
    monkeypatch.setattr(monthly.actuals, 'read_payments', lambda path: {'rows': []})
    calls = observe_workbooks(monkeypatch)
    cached = monthly._trend('Учебный проект', tmp_path / 'rss.xlsx', dt.date(2026, 12, 12))
    assert len(calls) == 12
    calls.clear()
    assert monthly._trend('Учебный проект', tmp_path / 'rss.xlsx', dt.date(2026, 12, 12)) == cached
    assert not calls
    monkeypatch.setattr(monthly, 'read_budget', monthly.read_budget.__wrapped__)
    calls.clear()
    uncached = monthly._trend('Учебный проект', tmp_path / 'rss.xlsx', dt.date(2026, 12, 12))
    assert cached == uncached
    assert len(cached) == 12
    assert len(calls) == 78
    assert [point['month'] for point in cached] == [f'2026-{m:02}-01' for m in range(1, 13)]
    assert all(point['fact']['construction'] is None for point in cached)


def test_same_source_path_with_changed_bytes_is_read_again(monkeypatch, tmp_path):
    path = tmp_path / 'budget.xlsx'
    path.write_bytes(workbook(amount=100))
    before = monthly.read_budget(path.read_bytes())
    calls = observe_workbooks(monkeypatch)
    path.write_bytes(workbook(amount=101))
    after = monthly.read_budget(path.read_bytes())
    assert after != before
    assert len(calls) == 1


def test_source_selection_and_missing_files_are_rechecked_before_cache_lookup(monkeypatch, tmp_path):
    older, newer = tmp_path / '2026-01-01.xlsx', tmp_path / '2026-01-02.xlsx'
    older.write_bytes(workbook(amount=100))
    newer.write_bytes(workbook(amount=200))
    eligible = [older]
    selections = []
    def files(project, cut):
        selections.append((project, cut))
        return eligible
    monkeypatch.setattr(monthly, '_budget_files', files)
    calls = observe_workbooks(monkeypatch)
    first = monthly._plan('Учебный проект', '2026-01-01', '2026-01-10')
    eligible[:] = [newer, older]
    second = monthly._plan('Учебный проект', '2026-01-01', '2026-01-11')
    assert second['plan'] != first['plan']
    eligible[:] = [older]
    assert monthly._plan('Учебный проект', '2026-01-01', '2026-01-10') == first
    assert len(calls) == 2
    assert selections == [('Учебный проект', cut) for cut in ('2026-01-10', '2026-01-11', '2026-01-10')]
    older.unlink()
    with pytest.raises(FileNotFoundError):
        monthly._plan('Учебный проект', '2026-01-01', '2026-01-10')


def test_failed_native_parse_is_never_cached(monkeypatch):
    calls = observe_workbooks(monkeypatch)
    for _ in range(2):
        with pytest.raises(zipfile.BadZipFile):
            monthly.read_budget(b'not a workbook')
    assert len(calls) == 2


def test_concurrent_reads_parse_once_and_return_independent_results():
    entered, finish = threading.Event(), threading.Event()
    calls = []
    @cache.cached
    def parse(raw):
        calls.append(raw)
        entered.set()
        assert finish.wait(5)
        return {'months': [{'plan': 12.5, 'fact': None}]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(parse, b'same current workbook') for _ in range(4)]
        assert entered.wait(5)
        finish.set()
        values = [future.result(timeout=5) for future in futures]
    assert len(calls) == 1
    assert all(value == values[0] for value in values)
    values[0]['months'][0]['plan'] = -1
    assert all(value['months'][0]['plan'] == 12.5 for value in values[1:])


def test_lru_entry_bound(monkeypatch):
    monkeypatch.setattr(cache, 'MAX_ENTRIES', 2)
    calls = []
    @cache.cached
    def parse(raw):
        calls.append(raw)
        return {'source': raw.decode()}
    for raw in (b'a', b'b', b'a', b'c', b'b'):
        assert parse(raw) == {'source': raw.decode()}
    assert calls == [b'a', b'b', b'c', b'b']


def test_retained_byte_bound_and_oversized_results_do_not_change_output(monkeypatch):
    calls = []
    @cache.cached
    def parse(raw):
        calls.append(raw)
        return {'value': raw.decode()}
    size = len(json.dumps({'value': 'a'}, separators=(',', ':')).encode())
    monkeypatch.setattr(cache, 'MAX_BYTES', size)
    for raw in (b'a', b'b', b'a', b'larger', b'larger'):
        assert parse(raw) == {'value': raw.decode()}
    assert calls == [b'a', b'b', b'a', b'larger', b'larger']


@pytest.mark.parametrize('value', [
    Decimal('1.25'), dt.date(2026, 12, 12), (1, 2), {1: 'integer key'},
    float('nan'), float('inf'), float('-inf'),
])
def test_non_json_or_nonfinite_types_are_returned_unchanged_without_caching(value):
    calls = []
    @cache.cached
    def parse(raw):
        calls.append(raw)
        return {'value': value}
    assert parse(b'content')['value'] is value
    assert parse(b'content')['value'] is value
    assert calls == [b'content', b'content']


def test_mutable_input_is_not_used_as_a_content_key():
    calls = []
    @cache.cached
    def parse(raw):
        calls.append(bytes(raw))
        return {'value': bytes(raw).decode()}
    raw = bytearray(b'a')
    assert parse(raw) == {'value': 'a'}
    raw[0] = ord('b')
    assert parse(raw) == {'value': 'b'}
    assert calls == [b'a', b'b']
