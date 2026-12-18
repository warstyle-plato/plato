"""Generated rich-text appearance checks; saved financial cells stay unchanged."""
import copy
import hashlib
import io
from pathlib import Path
import sys
import zipfile

from lxml import etree, html
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.styles import Font
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import developaid_reports_finance_table as table
from reports_report_fixture import report_book, representative_report_book


def cells(model): return {cell['cell']: cell for row in model['rows'] for cell in row['cells']}


def _rich_book():
    def mutate(wb, ws):
        ws['B2'].font = Font(size=14, bold=True, color='FF112233')
        ws['B2'] = CellRichText(TextBlock(InlineFont(color='FFC00000'), 'Учебный проект'),
                                TextBlock(InlineFont(b=False, i=True, sz=12), ' · сохранённая модель'))
    raw = report_book(mutate=mutate); output = io.BytesIO()
    # openpyxl omits a false bold flag when writing. Add the explicit source
    # override so this fixture also checks inheritance versus <b val="0"/>.
    with zipfile.ZipFile(io.BytesIO(raw)) as original, zipfile.ZipFile(output, 'w') as changed:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == 'xl/worksheets/sheet1.xml':
                root = etree.fromstring(data)
                properties = root.find('.//{' + table.MAIN + '}c[@r="B2"]/{' + table.MAIN + '}is/{' + table.MAIN + '}r[2]/{' + table.MAIN + '}rPr')
                etree.SubElement(properties, '{' + table.MAIN + '}b', val='0')
                data = etree.tostring(root)
            changed.writestr(item, data)
    return output.getvalue()


def _shared_version(raw):
    output = io.BytesIO(); strings = None
    with zipfile.ZipFile(io.BytesIO(raw)) as original, zipfile.ZipFile(output, 'w') as changed:
        for item in original.infolist():
            data = original.read(item)
            if item.filename == 'xl/worksheets/sheet1.xml':
                root = etree.fromstring(data); cell = root.find('.//{' + table.MAIN + '}c[@r="B2"]')
                inline = cell.find('{' + table.MAIN + '}is')
                strings = etree.Element('{' + table.MAIN + '}sst', count='1', uniqueCount='1')
                shared = etree.SubElement(strings, '{' + table.MAIN + '}si')
                for child in inline: shared.append(copy.deepcopy(child))
                cell.remove(inline); cell.set('t', 's'); etree.SubElement(cell, '{' + table.MAIN + '}v').text = '0'
                data = etree.tostring(root)
            elif item.filename == 'xl/_rels/workbook.xml.rels':
                root = etree.fromstring(data)
                etree.SubElement(root, '{' + table.PKG + '}Relationship', Id='richSource', Type=table.REL + '/sharedStrings', Target='sharedStrings.xml')
                data = etree.tostring(root)
            elif item.filename == '[Content_Types].xml':
                root = etree.fromstring(data)
                etree.SubElement(root, '{http://schemas.openxmlformats.org/package/2006/content-types}Override',
                                 PartName='/xl/sharedStrings.xml', ContentType='application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml')
                data = etree.tostring(root)
            changed.writestr(item, data)
        changed.writestr('xl/sharedStrings.xml', etree.tostring(strings))
    return output.getvalue()


@pytest.mark.parametrize('storage', ['inline', 'shared'])
def test_source_order_color_and_run_overrides_inherit_cell_font(storage):
    raw = _rich_book(); raw = _shared_version(raw) if storage == 'shared' else raw
    before = hashlib.sha256(raw).hexdigest()
    model = table.saved_report(raw); cell = cells(model)['B2']; runs = cell['rich_text_runs']
    assert model['state'] == 'ok' and len(runs) == 2
    assert ''.join(run['text'] for run in runs) == cell['value'] == cell['text']
    assert runs[0]['style'] == {'font_weight': 700, 'font_style': 'normal', 'font_size_pt': 14, 'color': '#C00000'}
    assert runs[1]['style'] == {'font_weight': 400, 'font_style': 'italic', 'font_size_pt': 12, 'color': '#112233'}
    node = html.fragment_fromstring(table.render_report(model))
    spans = node.xpath('.//*[@data-source-cell="B2"]/span[@data-source-rich-run]')
    assert [span.text_content() for span in spans] == [run['text'] for run in runs]
    assert 'color:#C00000' in spans[0].get('style') and 'font-weight:400' in spans[1].get('style')
    assert hashlib.sha256(raw).hexdigest() == before
    assert cells(model)['F7']['value'] == 1250.4 and cells(model)['F7']['number_format'] == '#,##0.0;(#,##0.0);"-"'


def test_no_run_fallback_and_clean_demo_red_title():
    plain = table.saved_report(report_book())
    assert cells(plain)['B2']['rich_text_runs'] == []
    assert not html.fragment_fromstring(table.render_report(plain)).xpath('.//*[@data-source-cell="B2"]/span')
    demo = table.saved_report(representative_report_book())
    assert len(cells(demo)['B1']['rich_text_runs']) == 2
    assert cells(demo)['B1']['rich_text_runs'][0]['style']['color'] == '#C00000'


def test_run_text_is_escaped_linebreaks_preserved_and_no_links_or_execution():
    def mutate(wb, ws):
        ws['B2'] = CellRichText(TextBlock(InlineFont(color='FF008000'), '<script>notExecuted()</script>\n'),
                                TextBlock(InlineFont(i=True), '<img src=x onerror=run()> & source'))
    model = table.saved_report(report_book(mutate=mutate)); rendered = table.render_report(model)
    node = html.fragment_fromstring(rendered)
    assert not node.xpath('.//script|.//img|.//a|.//*[@onerror]')
    target = node.xpath('.//*[@data-source-cell="B2"]')[0]
    assert len(target.xpath('.//br')) == 1 and '<script>notExecuted()</script>' in target.text_content()
    assert cells(model)['F7']['text'] == '1\u202f250,4'


@pytest.mark.parametrize('color', [dict(indexed=10), dict(theme=4, tint=.5)])
def test_run_palette_and_theme_tint_use_existing_color_resolution(color):
    def mutate(wb, ws):
        from openpyxl.styles.colors import Color
        ws['B2'] = CellRichText(TextBlock(InlineFont(color=Color(**color)), 'Цвет из источника'),
                                TextBlock(InlineFont(), ' · обычный текст'))
    model = table.saved_report(report_book(mutate=mutate))
    assert cells(model)['B2']['rich_text_runs'][0]['style']['color'].startswith('#')
    if 'indexed' in color: assert cells(model)['B2']['rich_text_runs'][0]['style']['color'] == '#FF0000'


def test_rich_text_invariance_keeps_source_geometry_and_all_other_saved_cells():
    plain = table.saved_report(report_book()); rich = table.saved_report(_rich_book())
    assert plain['bounds'] == rich['bounds'] and plain['merges'] == rich['merges'] and plain['columns'] == rich['columns']
    before, after = cells(plain), cells(rich)
    for coordinate in before:
        if coordinate == 'B2': continue
        for key in ('value', 'text', 'number_format', 'style', 'style_id', 'formula', 'missing_formula', 'error', 'rowspan', 'colspan', 'covered_by'):
            assert before[coordinate].get(key) == after[coordinate].get(key), (coordinate, key)
