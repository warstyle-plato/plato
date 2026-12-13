"""Generated-only primary REPORT checks; no application or user data imports."""
import io
import sys
from pathlib import Path
import zipfile

from lxml import html
from openpyxl.styles import Color, Font, PatternFill
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import developaid_reports_finance_table as table
from reports_report_fixture import report_book, representative_report_book
from test_reports_content_source import finance  # noqa: F401


def cells(model):
    return {cell['cell']: cell for row in model['rows'] for cell in row['cells']}


@pytest.mark.parametrize('name', ['ОТЧЕТ', 'ОТЧЁТ', ' отчет ', 'отче\u0308т'])
def test_unique_primary_report_keeps_title_units_order_merges_and_styles(name):
    model = table.saved_report(report_book(name))
    assert model['state'] == 'ok' and model['sheet'] == name
    source = cells(model)
    assert source['B2']['colspan'] == 7 and source['C2']['covered_by'] == 'B2'
    assert source['F6']['text'] == 'ИТОГО млн.р'
    assert source['G6']['text'] == 'Тыс. руб/кв.м NSA' and source['H6']['text'] == 'Тыс. руб/кв.м GBA'
    assert source['F7']['text'] == '1\u202f250,4' and source['G7']['text'] == '125,0'
    assert source['F16']['text'] == '17,3%' and source['F17']['text'] == '1,45x'
    assert source['B4']['style']['background'] == '#D9D9D9'
    assert source['B9']['style']['font_weight'] == 700
    assert source['B23']['style']['font_style'] == 'italic' and source['B23']['style']['indent'] == 1
    rendered = table.render_report(model); root = html.fragment_fromstring(rendered)
    assert not root.xpath('.//*[@data-source-cell="C2"]')
    assert root.xpath('.//*[@data-source-cell="B2"]')[0].get('colspan') == '7'
    labels = [node.text_content() for node in root.xpath('.//*[@data-source-cell="B4" or @data-source-cell="B20"]')]
    assert labels == ['ФЭП', 'Расшифровка статей']
    assert 'CASHFLOW_ONLY_MARKER' not in rendered


def test_missing_or_ambiguous_report_never_chooses_cashflow_or_first_sheet():
    missing = report_book('Другая таблица')
    assert table.saved_report(missing)['state'] == 'missing'
    ambiguous = report_book(mutate=lambda wb, ws: wb.create_sheet('ОТЧЕТ'))
    assert 'несколько' in table.saved_report(ambiguous)['reason']


def test_clean_representative_demo_keeps_all_right_blocks_and_blank_spacers():
    model = table.saved_report(representative_report_book())
    assert model['state'] == 'ok' and len(model['columns']) == 26 and len(model['merges']) == 6
    assert cells(model)['B2']['text'] == 'ФЭП' and cells(model)['E3']['text'] == 'ИТОГО млн.р'
    assert cells(model)['T3']['rowspan'] == 2 and cells(model)['Y3']['colspan'] == 3
    assert cells(model)['I5']['value'] is None and cells(model)['S5']['value'] is None
    assert 'Учебный показатель' in table.render_report(model)


def test_report_is_independent_of_cashflow_units_headers_and_scenario_order(finance):
    raw = report_book(mutate=lambda wb, ws: wb.remove(wb['cf_1_new']))
    result = finance.saved_model(raw, {})
    assert result['report']['state'] == 'ok' and result['metrics'] == [] and result['summary'] is None
    raw = report_book(mutate=lambda wb, ws: (setattr(ws['I6'], 'value', 'Другой сценарий'), setattr(ws['I7'], 'value', 432.1)))
    model = finance.saved_model(raw, {'budget_composition': {'unit_scale': 1000000, 'unit_evidence': {'state': 'observed'}}})
    assert cells(model['report'])['F7']['text'] == '1\u202f250,4'
    assert cells(model['report'])['I7']['text'] == '432,1'
    assert model['summary'] is None
    rendered = finance.render(model['metrics'], {'label': 'Бюджет', 'value': 'NATIVE'}, primary=model['report'])
    assert 'Другой сценарий' in rendered and 'CASHFLOW_ONLY_MARKER' not in rendered
    assert 'executive-finance-cashflow' not in rendered


def test_source_formula_occupancy_zero_error_hidden_flags_and_blank_style_rows():
    def mutate(wb, ws):
        ws['B1'] = '=1/0'; ws['J30'] = '=1/0'; ws['F23'] = 0; ws['G24'] = '#DIV/0!'
        ws['B18'].fill = PatternFill('solid', fgColor=Color(indexed=22))
        ws['B19'].fill = PatternFill('solid', fgColor=Color(theme=4, tint=.5))
        ws.row_dimensions[19].hidden = True; ws.column_dimensions['J'].hidden = True
    model = table.saved_report(report_book(mutate=mutate)); source = cells(model)
    assert source['B1']['missing_formula'] and source['J30']['missing_formula']
    assert source['F23']['value'] == 0 and source['F23']['text'] == '0,0'
    assert source['G24']['error'] and source['G24']['text'] == '#DIV/0!'
    assert source['B18']['style']['background'] == '#C0C0C0'
    assert source['B19']['style']['background'].startswith('#')
    assert next(row for row in model['rows'] if row['row'] == 19)['hidden_in_source']
    assert next(col for col in model['columns'] if col['column'] == 'J')['hidden_in_source']
    rendered = table.render_report(model)
    assert '=1/0' not in rendered and 'Нет сохранённого значения' in rendered


@pytest.mark.parametrize('value,fmt,text,note', [
    (17.25, '0.00"%"', '17,25%', False), (17.25, r'0.00\%', '17,25%', False),
    (.1725, '0.00%', '17,25%', False), (-1234.5, '#,##0.0;(#,##0.0)', '(1\u202f234,5)', False),
    (0, '0.00;0.00;"-"', '-', False), (12.3456, '0.0#', '12,35', False),
    (12345678, '0.0,," млн"', '12,3 млн', False),
    (17.25, '[>=10]0.00%;0.00', '17,25', True), (17.25, '0.00E+00', '17,25', True),
])
def test_report_display_format_never_uses_global_cashflow_scale(value, fmt, text, note):
    result = table.format_saved(value, fmt)
    assert result['text'] == text and bool(result['note']) == note


@pytest.mark.parametrize('fmt', ['[Color12]0.0', '[DBNum1]0.0', '[Unknown]0.0', '[$%-419]0.0', '[$RUB-FFFF]0.0'])
def test_unknown_bracket_controls_keep_qualified_saved_number(fmt):
    result = table.format_saved(12.345, fmt)
    assert result['text'] == '12,345' and result['note'] == table.FORMAT_NOTE


@pytest.mark.parametrize('fmt,text,color', [('[Red]0.0', '12,3', '#FF0000'),
    ('[$₽-419]0.0', '₽12,3', None), ('[$-409]0.0', '12,3', None), ('0.00"%"', '12,35%', None)])
def test_explicit_supported_brackets_and_literal_formats_remain_supported(fmt, text, color):
    result = table.format_saved(12.345, fmt)
    assert result['text'] == text and result['note'] == '' and result.get('color') == color


def test_default_model_never_parses_formula_view_or_builds_full_cashflow(finance, monkeypatch):
    def forbidden(*args): raise AssertionError('The primary REPORT does not need a full cashflow view')
    monkeypatch.setattr(finance, '_formula_presence', forbidden)
    monkeypatch.setattr(finance, '_saved_summary', forbidden)
    result = finance.saved_model(report_book(), {'budget_composition': {'unit_scale': 1000, 'unit_evidence': {'state': 'observed'}}})
    assert result['report']['state'] == 'ok' and result['summary'] is None
    assert next(item for item in result['metrics'] if item['key'] == 'profit')['value'] == 250000000


@pytest.mark.parametrize('limit', ['rows', 'columns', 'xml'])
def test_report_source_limits_are_explicit_missing(monkeypatch, limit):
    if limit == 'xml': monkeypatch.setattr(table, 'MAX_XML_BYTES', 100)
    else: monkeypatch.setattr(table, 'MAX_ROWS' if limit == 'rows' else 'MAX_COLUMNS', 10 if limit == 'rows' else 5)
    assert table.saved_report(report_book())['state'] == 'missing'


def test_report_xml_entities_are_rejected_without_resolution():
    raw = report_book(); output = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as original, zipfile.ZipFile(output, 'w') as changed:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == 'xl/worksheets/sheet1.xml':
                data = b'<!DOCTYPE worksheet [<!ENTITY x SYSTEM "file:///does-not-exist">]>' + data
            changed.writestr(item, data)
    assert table.saved_report(output.getvalue())['state'] == 'missing'


def test_styled_empty_cells_outside_value_extrema_and_clipped_columns_survive():
    def mutate(wb, ws):
        ws['K40'].fill = PatternFill('solid', fgColor='FFAABBCC')
        dimension = ws.column_dimensions['G']; dimension.min = 7; dimension.max = 256
        dimension.width = 23; dimension.hidden = True
    model = table.saved_report(report_book(mutate=mutate))
    assert model['state'] == 'ok' and model['bounds']['max_row'] == 40
    assert cells(model)['K40']['style']['background'] == '#AABBCC'
    column = next(col for col in model['columns'] if col['column'] == 'G')
    assert column['width'] == 23 and column['hidden_in_source']


@pytest.mark.parametrize('ranges', [('J30:J30', 'J30:J30'), ('J30:K30', 'K30:L30'), ('J30:L31', 'K31:K31')])
def test_overlapping_merge_geometry_never_hides_source_cells(ranges):
    raw = report_book(); output = io.BytesIO()
    from lxml import etree
    with zipfile.ZipFile(io.BytesIO(raw)) as original, zipfile.ZipFile(output, 'w') as changed:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == 'xl/worksheets/sheet1.xml':
                root = etree.fromstring(data)
                parent = root.find('{' + table.MAIN + '}mergeCells')
                for ref in ranges: etree.SubElement(parent, '{' + table.MAIN + '}mergeCell', ref=ref)
                data = etree.tostring(root)
            changed.writestr(item, data)
    assert table.saved_report(output.getvalue())['state'] == 'missing'
