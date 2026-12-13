"""Generated-only checks of the PWA presentation, without loading the app/data."""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import types
import zipfile

from lxml import html
import openpyxl
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _module(monkeypatch, filename, stubs):
    for name, value in stubs.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**value))
    spec = importlib.util.spec_from_file_location('generated_' + filename[:-3], ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def finance(monkeypatch):
    class Problem(Exception):
        def __init__(self, status, detail, **kwargs):
            self.status, self.detail, self.code = status, detail, kwargs.get('code')
    return _module(monkeypatch, 'developaid_reports_finance.py', {
        'developaid_finance_allocations': {'source_lock': lambda project: contextlib.nullcontext()},
        'developaid_management_report': {'_rub': lambda value: str(value), 'tiles': lambda report: [
            {'label': 'Утверждённый бюджет', 'value': 'NATIVE_BUDGET', 'note': 'NATIVE_SCOPE'}]},
        'developaid_management_report_jobs': {'JobProblem': Problem, 'SOURCE_CHANGED_DETAIL': 'changed', 'MISSING': 'missing'},
        'developaid_monitor': {'_day': lambda value: datetime.date.fromisoformat(value) if value else None},
        'developaid_monitor_dashboard': {'FINANCE_MODEL_SHEET': 'cf_1_new'},
    })


def _book(*, ambiguous=False):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = 'cf_1_new'
    ws['B2'] = 'Все суммы в тыс. руб.'
    for col, value in [('I', 'ИТОГО'), ('J', 'ФАКТ'), ('K', 'ПЛАН'), ('Q', 'Примечание')]:
        ws[col + '6'] = value
    ws['M5'] = 'факт'; ws['N5'] = 'план'
    ws['M6'] = datetime.datetime(2026, 9, 1); ws['N6'] = datetime.datetime(2026, 10, 1)
    for index, label in enumerate(['Поступления проекта', 'Все расходы', 'Строка без кода', 'ЧИСТАЯ ПРИБЫЛЬ'], 7):
        ws.cell(index, 3, '2.1' if index == 8 else None); ws.cell(index, 4, label)
        ws.cell(index, 9, -15.25); ws.cell(index, 10, 0); ws.cell(index, 11, 80)
        ws.cell(index, 13, 7); ws.cell(index, 14, '=SUM(I7:K7)')
    ws['E9'] = .1725; ws['E9'].number_format = '0.00%'
    ws['N9'] = '#DIV/0!'; ws['Q9'] = '<script>uploaded()</script>'
    ws['D100'] = 'Последняя строка'; ws['I100'] = 123456.75
    scenario = wb.create_sheet('ОТЧЕТ'); scenario['A1'] = 'Неподтверждённый сценарий'; scenario['B1'] = 999999
    if ambiguous: ws['L6'] = 'ИТОГО'
    out = io.BytesIO(); wb.save(out); wb.close(); return out.getvalue()


def _cashflow(finance, raw, baseline):
    return finance.saved_model(raw, baseline, include_cashflow=True)


def _baseline(scale=1000.):
    return {'known': True, 'kind': 'finmodel', 'budget_composition': {
        'unit_scale': scale, 'unit_evidence': {'state': 'observed'}}}


def test_full_saved_table_keeps_rows_all_periods_source_units_and_missing_cache(finance, monkeypatch):
    calls = []; original = finance.load_workbook
    def load(*args, **kwargs):
        calls.append(kwargs); return original(*args, **kwargs)
    monkeypatch.setattr(finance, 'load_workbook', load)
    model = _cashflow(finance, _book(), _baseline())
    assert calls == [{'read_only': True, 'data_only': True}, {'read_only': True, 'data_only': False}]
    summary = model['summary']
    assert summary['unit'] == 'тыс. руб.'
    assert [row['row'] for row in summary['rows']] == [7, 8, 9, 10, 100]
    assert {'ИТОГО', 'ФАКТ', 'ПЛАН', 'факт · 01.09.2026', 'план · 01.10.2026'} <= {
        col['label'] for col in summary['columns']}
    rendered = finance.render(model['metrics'], {'label': 'Бюджет', 'value': 'NATIVE_BUDGET'}, summary)
    root = html.fragment_fromstring(rendered, create_parent='div')
    assert root.xpath('.//td[@data-source-cell="I7"]')[0].text == '-15,25'
    assert root.xpath('.//td[@data-source-cell="J7"]')[0].text == '0'
    assert root.xpath('.//td[@data-source-cell="N7"]')[0].text == '—'
    assert root.xpath('.//td[@data-source-cell="E9"]')[0].text == '17,25%'
    assert root.xpath('.//td[@data-source-cell="N9"]')[0].text == '#DIV/0!'
    assert root.xpath('.//td[@data-source-cell="I100"]')[0].text == '123456,75'
    assert not root.xpath('.//script') and '<script>uploaded()</script>' in root.text_content()
    assert '999999' not in root.text_content()
    assert 'NATIVE_BUDGET' in root.text_content() and 'B2' in root.text_content()
    assert next(m for m in model['metrics'] if m['key'] == 'profit')['value'] == -15250
    assert not root.xpath('.//details[@class="executive-topic executive-finance-highlights"]/@open')


@pytest.mark.parametrize('change', ['header', 'unit', 'scale', 'sheet', 'bounds'])
def test_full_table_refuses_ambiguous_or_unproven_sources(finance, monkeypatch, change):
    baseline = _baseline(); raw = _book(ambiguous=change == 'header')
    if change == 'unit': baseline['budget_composition']['unit_evidence']['state'] = 'ambiguous'
    if change == 'scale': baseline['budget_composition']['unit_scale'] = 17
    if change == 'sheet': monkeypatch.setattr(finance, 'SHEET', 'ОТЧЕТ')
    if change == 'bounds': monkeypatch.setattr(finance, 'MAX_ROWS', 90)
    assert _cashflow(finance, raw, baseline)['metrics'] == []
    assert _cashflow(finance, raw, baseline)['summary'] is None


def test_uncached_formula_only_rows_columns_and_preamble_are_preserved(finance):
    wb = openpyxl.load_workbook(io.BytesIO(_book()))
    ws = wb['cf_1_new']
    for cell in ('A1', 'I20', 'Z7'):
        ws[cell] = '=1/0'
    out = io.BytesIO(); wb.save(out); wb.close(); raw = out.getvalue()
    digest = hashlib.sha256(raw).hexdigest()
    summary = _cashflow(finance, raw, _baseline())['summary']
    assert 20 in [row['row'] for row in summary['rows']]
    assert 'Z' in [col['column'] for col in summary['columns']]
    cells = {cell['cell']: cell for row in summary['rows'] for cell in row['cells']}
    for coordinate in ('I20', 'Z7', 'N7'):
        assert cells[coordinate]['text'] == '—' and cells[coordinate]['missing_formula']
    assert not cells['J7']['missing_formula'] and cells['J7']['text'] == '0'
    assert next(item for item in summary['preamble'] if item['cell'] == 'A1')['missing_formula']
    rendered = finance._summary_html(summary)
    assert '=1/0' not in rendered and 'Формула без сохранённого результата.' in rendered
    assert 'A1: —' in html.fragment_fromstring(rendered).text_content()
    assert hashlib.sha256(raw).hexdigest() == digest


def test_formula_presence_never_replaces_a_saved_result_with_evaluation(finance):
    wb = openpyxl.load_workbook(io.BytesIO(_book())); wb['cf_1_new']['I20'] = '=1/0'
    uncached = io.BytesIO(); wb.save(uncached); wb.close()
    # A generated cached value deliberately disagrees with the formula. The
    # source view may establish occupancy only; it must not evaluate or replace it.
    cached = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(uncached.getvalue())) as original, zipfile.ZipFile(cached, 'w') as changed:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == 'xl/worksheets/sheet1.xml':
                before = b'<c r="I20"><f>1/0</f><v></v></c>'
                assert before in data
                data = data.replace(before, b'<c r="I20"><f>1/0</f><v>42</v></c>')
            changed.writestr(item, data)
    summary = _cashflow(finance, cached.getvalue(), _baseline())['summary']
    cell = next(cell for row in summary['rows'] for cell in row['cells'] if cell['cell'] == 'I20')
    assert cell['text'] == '42' and not cell['missing_formula']


@pytest.mark.parametrize('value,fmt,text,kind', [
    (17.25, '0.00"%"', '17,25%', 'literal'),
    (17.25, r'0.00\%', '17,25%', 'literal'),
    (.1725, '0.00%', '17,25%', 'percent'),
    (-.1725, '0.00%;0.00;0.00', '-0,1725', 'number'),
    (-.1725, '0.00;[Red]0.00%;0.00', '-17,25%', 'percent'),
    (-17.25, r'0.00%;0.00\%;0.00', '-17,25%', 'literal'),
    (0, '0.00;0.00;0.00%', '0%', 'percent'),
    (.1725, '0.00%;[$%]0.00', '17,25%', 'percent'),
    (17.25, '[$%-419]0.00', '17,25', 'unknown'),
    (17.25, '[>=10]0.00%;0.00', '17,25', 'unknown'),
    (17.25, '0.00";%"', '17,25%', 'literal'),
    (17.25, '0.00%%', '17,25', 'unknown'),
])
def test_percent_format_uses_only_active_unescaped_numeric_tokens(finance, value, fmt, text, kind):
    cell = types.SimpleNamespace(value=value, number_format=fmt)
    assert finance._percent_format(fmt, value) == kind
    assert finance._saved_text(cell) == text


@pytest.mark.parametrize('fmt', ['0.00"%"', r'0.00\%', '[>=10]0.00%;0.00', '[$%-419]0.00'])
def test_unproven_percent_formats_do_not_admit_kpi_units(finance, fmt):
    wb = openpyxl.load_workbook(io.BytesIO(_book())); ws = wb['cf_1_new']
    ws['D11'] = 'IRR (проекта)'; ws['I11'] = 17.25; ws['I11'].number_format = fmt
    out = io.BytesIO(); wb.save(out); wb.close()
    model = _cashflow(finance, out.getvalue(), _baseline())
    metric = next(item for item in model['metrics'] if item['key'] == 'irr_project')
    assert metric['value'] is None and 'единица' in metric['reason']
    cell = next(cell for row in model['summary']['rows'] for cell in row['cells'] if cell['cell'] == 'I11')
    if finance._percent_format(fmt, 17.25) == 'unknown':
        assert cell['format_note'] and 'показано сохранённое число' in finance._summary_html(model['summary'])


def test_saved_timestamp_keeps_nonzero_time(finance):
    cell = types.SimpleNamespace(value=datetime.datetime(2026, 12, 13, 14, 15, 16, 123000))
    assert finance._saved_text(cell) == '13.12.2026 14:15:16.123'


def test_snapshot_table_keeps_source_pin_and_never_uses_changed_version(finance, monkeypatch, tmp_path):
    raw = _book(); path = tmp_path / 'generated.xlsx'; path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest(); baseline = _baseline()
    baseline['budget_composition']['source_sha256'] = digest
    meta = {'file_name': 'generated.xlsx', 'taken_at': '2026-10-01', 'source_sha256': digest}
    monkeypatch.setattr(finance.dashboard, '_finance_file', lambda project: path, raising=False)
    monkeypatch.setattr(finance.dashboard, '_finance_for_cut', lambda *args: baseline, raising=False)
    monkeypatch.setattr(finance.monitor, 'finance_baseline_meta', lambda project: meta, raising=False)
    pin = finance.source_pin('generated')
    result = finance.snapshot('generated', '2026-12-13', {}, expected_pin=pin)
    assert result['source']['source_sha256'] == digest and 'data-source-sheet="ОТЧЕТ"' in result['html']
    meta['money_unit'] = {'unit': 'млн руб.'}
    with pytest.raises(finance.jobs.JobProblem):
        finance.snapshot('generated', '2026-12-13', {}, expected_pin=pin)
    meta.pop('money_unit'); path.write_bytes(_book(ambiguous=True))
    with pytest.raises(finance.jobs.JobProblem):
        finance.snapshot('generated', '2026-12-13', {}, expected_pin=pin)


@pytest.fixture
def presentation(monkeypatch):
    return _module(monkeypatch, 'developaid_reports_results.py', {
        'developaid_management_report': {'_tiles_html': lambda cards: '', 'tiles': lambda report: [],
                                       'LEGAL_EMPTY': 'EMPTY_LEGAL', 'LEGAL_UNCHECKED': 'UNCHECKED_LEGAL'},
    })


def _overview(presentation, monkeypatch, count=12):
    figures = ''.join(f'<figure class="photo"><img src="data:image/png;base64,iVBORw0KGgo=" '
                      f'alt="Снимок {i}"><figcaption>Фото {i}</figcaption></figure>' for i in range(count))
    funding = ('<h2>Финансирование</h2><section class="admin-expenses-cash"><h3>Административные расходы</h3>'
               '<p>AHR_CASH</p><details><summary>Состав оплат</summary><p>AHR_ALL_ROWS</p></details></section>'
               '<p>NEED_BANK_OWN_GAP</p><table class="schedule"><tr><th>Источник</th><th>Сумма</th></tr>'
               '<tr><td>Банк</td><td>115000000</td></tr></table><h4>АХР в составе бюджета</h4>'
               '<table><tr><td>AHR_MODEL_ROWS</td></tr></table><p>AHR_SOURCE_NOTE</p><p>OWN_FUNDS_NOTE</p>')
    blocks = {'cover'} | {name for group in presentation.GROUPS.values() for name in group}
    original = ''.join(f'<section data-executive-block="{name}">'
                       + (f'<h3>Фото</h3><div class="photos">{figures}</div>' if name == 'photos' else
                          funding if name == 'funding' else '') + '</section>' for name in sorted(blocks))
    monkeypatch.setattr(presentation.report_renderer, 'render_html', lambda report: original, raising=False)
    report = {'funding': {'limit': {'reconciliation': {'admin_expenses': {'rows': [{'label': 'AHR'}]}}}}}
    result = presentation.sections(report)['report']['html']
    return original, result


@pytest.mark.parametrize('count', [0, 1, 3, 4, 12, 42])
def test_period_photo_preview_keeps_every_original_figure(presentation, monkeypatch, count):
    original, rendered = _overview(presentation, monkeypatch, count)
    root = html.fragment_fromstring(rendered, create_parent='div')
    section = root.xpath('.//section[@data-executive-block="photos"]')[0]
    assert len(section.xpath('./div[@class="photos"]/figure')) == min(count, 3)
    assert len(section.xpath('.//figure')) == count
    assert [n.get('alt') for n in section.xpath('.//img')] == [f'Снимок {i}' for i in range(count)]
    details = section.xpath('./details')
    assert len(details) == int(count > 3)
    if details:
        assert details[0].xpath('./summary')[0].text == 'Все фотографии'
        assert details[0].get('open') is None
    assert original.count('<figure') == count and 'executive-photos-all' not in original


def test_funding_leads_with_native_summary_and_preserves_every_ahr_detail(presentation, monkeypatch):
    original, rendered = _overview(presentation, monkeypatch)
    root = html.fragment_fromstring(rendered, create_parent='div')
    funding = root.xpath('.//section[@data-executive-block="funding"]')[0]
    assert funding[0].text == 'NEED_BANK_OWN_GAP'
    detail = funding.xpath('./details[@class="executive-topic executive-funding-admin"]')[0]
    assert detail.get('open') is None and funding[-1] is detail
    assert detail.xpath('./summary')[0].text == 'Административные расходы'
    for marker in ('AHR_CASH', 'AHR_ALL_ROWS', 'AHR_MODEL_ROWS', 'AHR_SOURCE_NOTE'):
        assert marker in detail.text_content() and rendered.count(marker) == original.count(marker) == 1
    assert '115000000' in funding.text_content() and 'OWN_FUNDS_NOTE' in funding.text_content()
    assert not funding.xpath('./section[@class="admin-expenses-cash"]')


@pytest.mark.parametrize('width', [320, 390, 1200])
def test_generated_mobile_render_keeps_table_scroll_and_collapsed_content(finance, presentation, monkeypatch, width):
    browser_api = pytest.importorskip('playwright.sync_api')
    import browser_launch
    from reports_report_fixture import report_book
    model = finance.saved_model(report_book(), _baseline())
    _, overview = _overview(presentation, monkeypatch)
    content = finance.render(model['metrics'], {'label': 'Бюджет', 'value': 'NATIVE'}, primary=model['report'])
    css = (ROOT / 'frontend_reports/executive.css').read_text()
    document = ('<!doctype html><html class="reports-mode"><meta name="viewport" '
                'content="width=device-width, initial-scale=1"><style>body{margin:0}main{min-width:0;width:100%}'
                + css + '</style><body><main class="executive-content">' + content + overview + '</main></body></html>')
    with browser_api.sync_playwright() as p:
        browser = browser_launch.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 844})
        page.set_content(document)
        funding = page.locator('[data-executive-block="funding"]')
        funding.locator('xpath=parent::details/summary').focus()
        page.keyboard.press('Enter')
        browser_api.expect(funding.locator(':scope > p').first).to_be_visible()
        photos = page.locator('.executive-photos-all')
        admin = page.locator('.executive-funding-admin')
        browser_api.expect(photos.locator('figure').first).to_be_hidden()
        browser_api.expect(admin.locator('section')).to_be_hidden()
        assert page.locator('[data-executive-block="photos"] > .photos > figure:visible').count() == 3
        result = page.locator('.executive-finance-primary .executive-table-scroll').evaluate(
            """region => {
              region.focus(); region.scrollLeft = 100;
              return {screenFits: document.documentElement.scrollWidth <= innerWidth,
                tableContained: region.clientWidth <= innerWidth, tableWide: region.scrollWidth > region.clientWidth,
                tableFocusable: document.activeElement === region, tableScrolls: region.scrollLeft > 0};
            }""")
        assert all(result[key] for key in ('screenFits', 'tableContained', 'tableFocusable')), result
        if width <= 390: assert result['tableWide'] and result['tableScrolls'], result
        photos.locator('summary').focus(); page.keyboard.press('Enter')
        assert photos.locator('figure:visible').count() == 9
        admin.locator('summary').first.focus(); page.keyboard.press('Enter')
        browser_api.expect(admin.locator('section')).to_be_visible()
        browser.close()
