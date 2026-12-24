from lxml import html
import developaid_management_report as report
from test_gpr_exec_independent_mo import fixture


def test_separate_rnv_and_tail_and_collapsed_method():
    value = fixture()
    items = report.tiles(value)
    tiles = {t['gpr_role']: t for t in items if t.get('gpr_role')}
    assert tiles['forecast']['value'] == '21.04.2028'
    assert tiles['tail_risk']['value'] == '17.05.2029'
    assert tiles['rnv']['value'] == 'нет данных'
    assert '17.05.2029' not in tiles['forecast']['note']
    assert '97,9%' in tiles['forecast']['note']
    assert '88,0%' in tiles['forecast']['note']
    assert '60,0%' in tiles['forecast']['note']
    assert 'Диагностика' not in tiles['forecast']['note']
    assert 'Диагностика' not in tiles['forecast']['details']
    assert 'Дату ввода нужно оценить отдельно' in tiles['forecast']['details']
    rendered = html.fragment_fromstring(report._tiles_html(items),create_parent='div')
    primary = rendered.xpath(".//*[@data-gpr-role='forecast']")[0]
    assert primary.xpath('.//details[not(@open)]/summary')[0].text == 'ⓘ Пояснение'
    assert not primary.xpath('./div[@class="n"]')[0].text_content().count('17.05.2029')
    assert rendered.xpath(".//*[@data-gpr-role='rnv']/div[@class='v']")[0].text_content() == 'нет данных'
    compact = html.fragment_fromstring(report._gantt_html(value),create_parent='div')
    assert compact.xpath(".//section[@data-gpr-block='forecast']/details[not(@open)]")
    assert not compact.xpath(".//section[@data-gpr-block='forecast']/p[contains(., '17.05.2029')]")


def test_pwa_both_sections_keep_the_same_compact_dates_and_help():
    import developaid_reports_results as results
    value = fixture()
    views = results.sections(value)
    for section in ('report', 'gpr'):
        rendered = html.fragment_fromstring(views[section]['html'], create_parent='div')
        primary = rendered.xpath(".//*[@data-gpr-role='forecast']")[0]
        assert primary.xpath('./div[@class="v"]')[0].text == '21.04.2028'
        assert len(primary.xpath('./div[@class="n"]')[0].text) < 180
        help_box = primary.xpath('./details[not(@open)]')[0]
        assert 'Дату ввода нужно оценить отдельно' in help_box.text_content()
        assert 'Диагностика' not in help_box.text_content()
        assert rendered.xpath(".//*[@data-gpr-role='rnv']/div[@class='v']")[0].text == 'нет данных'
        assert rendered.xpath(".//*[@data-gpr-role='tail_risk']/div[@class='v']")[0].text == '17.05.2029'
