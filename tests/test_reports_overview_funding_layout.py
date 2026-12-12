"""Funding rows keep native report values and fit a narrow PWA viewport."""
from lxml import html
import pytest

from developaid_management_report import _schedule_html
from developaid_reports_results import _label_funding_tables
from tests.test_reports_pwa import client, snapshot_app, _sign_in  # noqa: F401


def _schedule():
    return {
        'state': 'ok', 'rss': '2026-10-03', 'unit': 'руб.',
        'sources': {'aug': {'where': 'график', 'file': 'plan.xlsx', 'data_date': '2026-08-13'}},
        'months': [{
            'month': '2026-09-01', 'closed': False, 'fact_at': '2026-10-03',
            'version': 'aug', 'plan': 115000000, 'fact': 92000000, 'gap': -23000000,
            'share': .8, 'outside': 1234567, 'lines': [{
                'code': '2.1', 'work': 'Подготовка площадки и строительные работы',
                'plan': 115000000, 'fact': 92000000, 'notes': ['Длинное примечание по источнику.'],
            }],
        }],
    }


def test_overview_labels_preserve_native_funding_cells():
    rendered = _schedule_html(_schedule())
    root = html.fragment_fromstring(
        '<section data-executive-block="funding">' + rendered + '</section>',
        create_parent='div',
    )
    native = [[cell.text_content() for cell in row.xpath('./td')]
              for row in root.xpath('.//table/tr[td]')]
    _label_funding_tables(root)
    assert len(root.xpath('.//table[@data-executive-funding-table]')) == 2
    assert native == [[cell.text_content() for cell in row.xpath('./td/span[@class="executive-funding-value"]')]
                      for row in root.xpath('.//table/tbody/tr')]
    for table in root.xpath('.//table'):
        headers = [th.text_content() for th in table.xpath('./thead/tr/th')]
        assert headers == [label.text_content() for label in table.xpath(
            './tbody/tr[1]/td/span[@class="executive-funding-label" and @aria-hidden="true"]')]
    assert 'Примечание' in root.text_content()


@pytest.mark.parametrize('finance_link', [False, True])
def test_funding_layout_preserves_the_finance_link_gate(monkeypatch, finance_link):
    import developaid_reports_results as results

    names = {'cover'} | {name for group in results.GROUPS.values() for name in group}
    content = {
        'cover': '<div class="tile"><div class="k">Утверждённый бюджет</div>'
                 '<div class="v">Учебный бюджет</div></div>',
        'funding': _schedule_html(_schedule()),
    }
    source = ''.join(f'<section data-executive-block="{name}">{content.get(name, "")}</section>'
                     for name in sorted(names))
    monkeypatch.setattr(results.report_renderer, 'render_html', lambda report: source)
    monkeypatch.setattr(results.report_renderer, 'tiles', lambda report: [])
    overview = html.fragment_fromstring(
        results.sections({}, finance_link=finance_link)['report']['html'], create_parent='div')
    assert len(overview.xpath('.//table[@data-executive-funding-table]')) == 2
    links = overview.xpath('.//a[@data-executive-finance-open]')
    assert len(links) == int(finance_link)
    if links:
        assert links[0].get('href') == '/reports/?section=budget&detail=finance'


def test_mobile_overview_funding_rows_fit_without_horizontal_scroll(snapshot_app):
    from playwright.sync_api import sync_playwright, expect
    import browser_launch
    from tests.browser import serve

    app, _, built, _ = snapshot_app
    built['funding_schedule'] = _schedule()
    with serve(app, 18766) as base, sync_playwright() as p:
        browser = browser_launch.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 844}, is_mobile=True, has_touch=True)
        _sign_in(page, base, expect)
        tables = page.locator('#reportsContent-report table[data-executive-funding-table]')
        expect(tables).to_have_count(2)
        tables.first.locator('xpath=ancestor::details[1]/summary').click()
        for width in (320, 390):
            page.set_viewport_size({'width': width, 'height': 844})
            expect(tables.first.locator('.executive-funding-label').first).to_be_visible()
            assert tables.first.evaluate('''table => {
                const cells = [...table.querySelectorAll('tbody tr:first-child td')];
                const values = cells.map(cell => cell.querySelector('.executive-funding-value'));
                const box = table.parentElement.getBoundingClientRect();
                return document.documentElement.scrollWidth <= innerWidth && cells.length === 7 &&
                    table.getBoundingClientRect().height < 320 &&
                    values.every(value => {
                      const r = value.getBoundingClientRect();
                      return r.left >= box.left && r.right <= box.right + 1;
                    });
            }''')
        page.set_viewport_size({'width': 1200, 'height': 844})
        expect(tables.first.locator('thead th').first).to_be_visible()
        expect(tables.first.locator('.executive-funding-label').first).to_be_hidden()
        browser.close()
