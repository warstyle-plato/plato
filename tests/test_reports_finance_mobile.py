"""Generated DOM checks executing the real responsive presentation functions."""
import json
from pathlib import Path
import sys

from lxml import html
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import developaid_reports_finance_table as report_table
from reports_report_fixture import representative_report_book, report_book

ROOT = Path(__file__).resolve().parents[1]


def _function(name, next_marker):
    source = (ROOT / 'frontend_reports/executive.js').read_text()
    start = source.index('  function ' + name + '(')
    return source[start:source.index(next_marker, start)]


def _browser():
    api = pytest.importorskip('playwright.sync_api')
    import browser_launch
    return api, browser_launch


@pytest.mark.parametrize('width', [320, 390, 1200])
def test_mobile_columns_keep_values_and_primary_fields_and_restore_source_widths(width):
    api, launcher = _browser()
    model = report_table.saved_report(representative_report_book())
    rendered = report_table.render_report(model)
    css = (ROOT / 'frontend_reports/executive.css').read_text()
    with api.sync_playwright() as p:
        browser = launcher.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 844})
        page.set_content('<html class="reports-mode reports-finance"><style>body{margin:0}main{padding:0 12px;box-sizing:border-box}' + css
                         + '</style><body><main class="executive-content">' + rendered + '</main></body></html>')
        page.add_script_tag(content=_function('prepareFinanceTables', '\n  function renderFinanceModel('))
        before = page.locator('[data-source-cell]').evaluate_all('(cells) => cells.map(c => [c.dataset.sourceCell,c.textContent])')
        original_widths = page.locator('col').evaluate_all('(cols) => cols.map(c => c.style.width)')
        page.evaluate('window.view = prepareFinanceTables(document.querySelector("main"))')
        assert page.locator('[data-source-cell]').evaluate_all('(cells) => cells.map(c => [c.dataset.sourceCell,c.textContent])') == before
        assert page.locator('col').evaluate_all('(cols) => cols.map(c => c.style.width)') == original_widths
        if width < 700:
            for coordinate in ('B3', 'E3', 'F3', 'G3'):
                box = page.locator('[data-source-cell="' + coordinate + '"]').bounding_box()
                assert box['x'] >= 0 and box['x'] + box['width'] <= width, (coordinate, box)
            bounds = page.locator('.executive-table-scroll').bounding_box()
            last_primary = page.locator('[data-source-cell="G3"]').bounding_box()
            first_extra = page.locator('[data-source-cell="J3"]').bounding_box()
            assert abs(last_primary['x'] + last_primary['width'] - bounds['x'] - bounds['width']) <= 1
            assert first_extra['x'] >= bounds['x'] + bounds['width'] - 1
            assert page.locator('tr[data-source-row="2"]').bounding_box()['height'] <= 50
        viewport = page.locator('.executive-table-scroll')
        viewport.focus(); page.keyboard.press('ArrowRight')
        assert viewport.evaluate('v => v.scrollWidth > v.clientWidth')
        viewport.evaluate('v => v.scrollLeft = v.scrollWidth')
        last = page.locator('[data-source-cell="AA5"]').bounding_box()
        bounds = viewport.bounding_box()
        assert last['x'] >= bounds['x'] and last['x'] + last['width'] <= bounds['x'] + bounds['width'] + 1
        page.set_viewport_size({'width': 1200, 'height': 844})
        page.evaluate('view.refresh()')
        assert page.locator('.executive-finance-empty-cell:visible').count() > 0
        assert page.locator('[data-finance-original-colspan]').evaluate_all('(cells) => cells.every(c => c.colSpan === Number(c.dataset.financeOriginalColspan))')
        browser.close()


def test_legacy_media_query_list_updates_columns_and_removes_its_listeners():
    api, launcher = _browser()
    with api.sync_playwright() as p:
        browser = launcher.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        # Empty merged cells cross a spacer column, so the media callback must
        # restore their original span when the viewport becomes wide.
        page.set_content('''<main><table class="executive-approved-report">
          <colgroup><col data-source-column="A"><col data-source-column="B"><col data-source-column="C"></colgroup>
          <tr><td data-source-cell="A1" colspan="3"></td></tr>
          <tr><td data-source-cell="A2">Показатель</td><td data-source-cell="B2"></td><td data-source-cell="C2">10</td></tr>
          </table></main>''')
        page.evaluate("""() => {
          const nativeMatchMedia = window.matchMedia.bind(window);
          window.legacyMedia = {listeners: new Set(), changes: 0};
          window.matchMedia = query => {
            const native = nativeMatchMedia(query), handlers = new Map();
            return {get matches() { return native.matches; },
              addListener(callback) {
                const handler = event => { legacyMedia.changes++; callback(event); };
                handlers.set(callback, handler); legacyMedia.listeners.add(callback);
                native.addEventListener('change', handler);
              },
              removeListener(callback) {
                native.removeEventListener('change', handlers.get(callback));
                handlers.delete(callback); legacyMedia.listeners.delete(callback);
              }};
          };
        }""")
        page.add_script_tag(content=_function('prepareFinanceTables', '\n  function renderFinanceModel('))
        page.evaluate('window.view = prepareFinanceTables(document.querySelector("main"))')
        assert page.evaluate('legacyMedia.listeners.size') > 0
        spans = page.locator('[data-finance-original-colspan]')
        assert spans.evaluate_all('(cells) => cells.some(c => c.colSpan < Number(c.dataset.financeOriginalColspan))')
        page.set_viewport_size({'width': 1200, 'height': 844})
        page.wait_for_function('legacyMedia.changes > 0')
        assert spans.evaluate_all('(cells) => cells.every(c => c.colSpan === Number(c.dataset.financeOriginalColspan))')
        page.evaluate('view.cleanup()')
        assert page.evaluate('legacyMedia.listeners.size') == 0
        browser.close()


def test_formatted_hidden_zero_and_nonempty_merged_spans_are_never_empty_columns():
    def mutate(wb, ws):
        ws['A28'] = 0; ws['A28'].number_format = '0.0;0.0;""'
        ws.merge_cells('J28:L28'); ws['J28'] = 'Объединённое примечание'
    model = report_table.saved_report(report_book(mutate=mutate))
    assert model['state'] == 'ok'
    cells = {cell['cell']: cell for row in model['rows'] for cell in row['cells']}
    assert type(cells['A28']['value']) is int and cells['A28']['value'] == 0 and cells['A28']['text'] == ''
    assert all(cell['value'] is None for coordinate, cell in cells.items()
               if coordinate.rstrip('0123456789') == 'A' and coordinate != 'A28')
    assert cells['J28']['colspan'] == 3
    assert cells['K28']['covered_by'] == cells['L28']['covered_by'] == 'J28'
    assert all(cell['value'] is None and not cell.get('text') and not cell.get('formula')
               for coordinate, cell in cells.items() if coordinate.rstrip('0123456789') == 'I')
    api, launcher = _browser()
    with api.sync_playwright() as p:
        browser = launcher.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        page.set_content('<main>' + report_table.render_report(model) + '</main>')
        page.add_script_tag(content=_function('prepareFinanceTables', '\n  function renderFinanceModel('))
        page.evaluate('prepareFinanceTables(document.querySelector("main"))')
        for column in ('A', 'J', 'K', 'L'):
            assert not page.locator('col[data-source-column="' + column + '"]').evaluate('c => c.classList.contains("executive-finance-empty-column")')
        assert page.locator('col[data-source-column="I"]').evaluate('c => c.classList.contains("executive-finance-empty-column")')
        assert page.locator('[data-source-cell="J28"]').get_attribute('colspan') == '3'
        browser.close()


def comparison_book():
    import io
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(representative_report_book()))
    sheet = book['ОТЧЁТ']
    sheet['B4'] = 'Длинное название статьи строительных расходов'
    sheet['C3'], sheet['D3'], sheet['H3'] = 'Бюджет млн ₽', 'Отклонение млн ₽', 'Отклонение %'
    sheet['C4'], sheet['D4'], sheet['H4'] = 1200, 50.4, .042
    sheet['H4'].number_format = '0.0%'
    out = io.BytesIO()
    book.save(out)
    book.close()
    return out.getvalue()


@pytest.mark.parametrize('width', [320, 360, 390, 430])
def test_compact_full_shell_reaches_table_and_keeps_source_back_excel_controls(width):
    api, launcher = _browser()
    document = html.fromstring((ROOT / 'frontend_reports/executive.html').read_text())
    for node in document.xpath('//script|//link'): node.getparent().remove(node)
    style = html.Element('style'); style.text = (ROOT / 'frontend_reports/executive.css').read_text()
    document.find('head').append(style)
    for identifier in ('reportsWorkspace', 'reportsResults', 'reportsSectionHeading', 'reportsNavigation'):
        document.get_element_by_id(identifier).attrib.pop('hidden', None)
    document.get_element_by_id('reportsBoot').set('hidden', '')
    html_source = html.tostring(document, encoding='unicode')
    model = {'state': 'ok', 'html': report_table.render_report(report_table.saved_report(comparison_book())),
             'source': {'file': 'Учебная финмодель.xlsx', 'data_date': '2026-12-01'}, 'download_available': True}
    code = ('const $ = id => document.getElementById(id); const sections = new Map(["report","gpr","budget","sales","market"].map(k => [k,[k,k]]));'
            'let section="budget",financeView=true,bundle={},activeRequest;let financePresentation={refresh(){},cleanup(){}};'
            + _function('selectSection', '\n  function cancelFinanceDownload(')
            + _function('sourceDate', '\n  function prepareFinanceTables(')
            + _function('prepareFinanceTables', '\n  function renderFinanceModel(')
            + _function('renderFinanceModel', "\n  $('reportsFinanceBack').addEventListener")
            + '$("reportsProject").append(new Option("Учебный проект","Учебный проект"));'
            + 'renderFinanceModel(' + json.dumps(model, ensure_ascii=False) + ');selectSection("budget",{finance:true});')
    with api.sync_playwright() as p:
        browser = launcher.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 844})
        page.set_content(html_source); page.add_script_tag(content=code)
        table = page.locator('.executive-finance-primary .executive-table-scroll')
        compact = page.locator('.finance-mobile-summary')
        api.expect(compact).to_be_visible()
        api.expect(table).to_be_hidden()
        assert compact.bounding_box()['y'] <= 300
        assert compact.evaluate('(v) => v.scrollWidth <= v.clientWidth && v.getBoundingClientRect().right <= innerWidth')
        assert compact.locator('.finance-mobile-line').count() == 12
        assert 'Длинное название' in compact.inner_text()
        assert 'кв.м' not in compact.inner_text() and 'ТЭП' not in compact.inner_text()
        first = compact.locator('.finance-mobile-line').nth(1)
        for coordinate in ('E4', 'C4', 'D4', 'H4'):
            value = table.locator(f'[data-source-cell="{coordinate}"]').text_content()
            assert value and value in first.text_content()
        assert compact.locator('span,strong').evaluate_all(
            '(items) => items.every(n => n.scrollWidth <= n.clientWidth && n.getBoundingClientRect().right <= innerWidth)')
        compact.locator('button').click()
        api.expect(table).to_be_visible()
        assert 'Расшифровка статей' in table.inner_text()
        for selector in ('#reportsFinanceBack', '#reportsFinanceDownload', '.executive-finance-source-details > summary'):
            api.expect(page.locator(selector)).to_be_visible()
            assert page.locator(selector).bounding_box()['y'] < table.bounding_box()['y']
        page.locator('.executive-finance-source-details > summary').focus(); page.keyboard.press('Enter')
        api.expect(page.locator('#reportsFinanceSource')).to_be_visible()
        compact.locator('button').click()
        api.expect(table).to_be_hidden()
        page.set_viewport_size({'width': 1200, 'height': 850})
        api.expect(table).to_be_visible()
        api.expect(compact).to_be_hidden()
        browser.close()
