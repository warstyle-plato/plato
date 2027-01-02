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
    risk = compact.xpath(".//section[@data-gpr-block='forecast']/p[contains(., '17.05.2029')]")
    assert len(risk) == 1 and 'Поздний риск отдельных работ' in risk[0].text_content()
    assert compact.xpath(".//section[@data-gpr-block='forecast']/p[contains(., 'Прогноз РНВ: не определён')]")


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


def test_gantt_uses_exact_modeled_corpus_dates_and_separate_individual_risk():
    value = fixture()
    weighted = value['gantt']['readiness']['weighted_construction_forecast']
    weighted['groups'] = [
        dict(object='Корпус 1', group='Благоустройство', weight=10, fact=.30, finish='2028-04-21'),
        dict(object='Корпус 1', group='ВИС', weight=20, fact=.70, finish='2027-11-30'),
        dict(object='Корпус 2', group='Фасады', weight=18, fact=.9, finish='2027-12-01'),
        dict(object='Корпус 3', group='Монолит', weight=9, fact=1., finish=None),
        dict(object='Похожий корпус 1', group='ВИС', weight=3, fact=.5, finish='2028-03-01'),
    ]
    doc = html.fragment_fromstring(report._gantt_html(value), create_parent='div')
    rows = {r.get('data-corpus'): r for r in doc.xpath(".//article[@data-corpus]")}
    assert rows['Корпус 1'].get('data-corpus-forecast') == '2028-04-21'
    assert rows['Корпус 1'].get('data-corpus-tail-risk') == '2029-05-17'
    assert rows['Корпус 1'].xpath(".//span[@class='rg-forecast']/@data-finish") == ['2028-04-21']
    assert rows['Корпус 1'].xpath(".//i[@class='rg-risk-marker']/@data-date") == ['2029-05-17']
    assert rows['Корпус 2'].get('data-corpus-forecast') == '2027-12-01'
    assert rows['Корпус 3'].get('data-corpus-forecast') == ''
    assert 'Учтённые работы выполнены' in rows['Корпус 3'].text_content()
    assert rows['ПАРКИНГ'].get('data-corpus-forecast') == ''
    assert 'Вне взвешенного сценария' in rows['ПАРКИНГ'].text_content()
    assert not rows['ПАРКИНГ'].xpath(".//span[@class='rg-forecast']")
    assert 'не сопоставлена однозначно' in doc.text_content()
    assert set(doc.xpath(".//i[@class='rg-project-line']/@data-date")) == {'2028-04-21'}
    # Missing/inconsistent dates must not fall back to the individual risk.
    weighted['groups'][0]['finish'] = None
    doc = html.fragment_fromstring(report._gantt_html(value), create_parent='div')
    row = doc.xpath(".//article[@data-corpus='Корпус 1']")[0]
    assert row.get('data-corpus-forecast') == ''
    assert not row.xpath(".//span[@class='rg-forecast']")
    assert row.xpath(".//i[@class='rg-risk-marker']/@data-date") == ['2029-05-17']


def test_monitor_weighted_corpus_projection_exact_objects():
    from pathlib import Path
    import subprocess
    js = (Path(__file__).parents[1] / 'developaid_monitor_page.py').read_text()
    helper = 'function weightedCorpusProjection(w,roots){' + js.split('function weightedCorpusProjection(w,roots){',1)[1].split('function renderGantt(v){',1)[0]
    harness = """
const assert=require('node:assert/strict');
const allNodes=(ns,out=[])=>{for(const n of ns){out.push(n);allNodes(n.children||[],out)}return out};
const toDate=x=>typeof x==='string'&&/^\\d{4}-\\d{2}-\\d{2}$/.test(x);
const roots=[{key:'one',children:[{level:'task',object:'Корпус 1'}]},{key:'two',children:[{level:'task',object:'Корпус 2'}]}];
const w={cut:'2026-12-24',finish:'2028-04-22',groups:[{object:'Корпус 1',weight:10,fact:.5,finish:'2028-04-22'},{object:'Корпус 1',weight:5,fact:.9,finish:'2027-12-01'},{object:'Корпус 2',weight:5,fact:1,finish:null},{object:'К1',weight:5,fact:.5,finish:'2028-04-22'}]};
let p=weightedCorpusProjection(w,roots);assert.deepEqual(p.dates.get('one'),{finish:'2028-04-22',complete:false});assert.deepEqual(p.dates.get('two'),{finish:null,complete:true});assert.equal(p.unassigned,true);
w.groups[0].finish=null;p=weightedCorpusProjection(w,roots);assert.equal(p.dates.has('one'),false);
w.groups[0].finish='2028-04-22';roots.push({key:'ambiguous',children:[{level:'task',object:'Корпус 1'}]});p=weightedCorpusProjection(w,roots);assert.equal(p.dates.has('one'),false);assert.equal(p.dates.has('ambiguous'),false);
"""
    result = subprocess.run(['node','-'],input=helper+harness,text=True,capture_output=True)
    assert result.returncode==0,result.stderr


def test_malformed_weighted_group_list_fails_closed():
    from developaid_gpr_work_forecast import executive_summary
    for bad in (12, [None], {'object': 'Корпус 1'}):
        v = fixture()
        w = v['gantt']['readiness']['weighted_construction_forecast']
        w['groups'] = bad
        model = report._report_gpr_compact(v)
        raw = model['summary']
        result = executive_summary(raw)
        assert not result.get('executive_weighted')
        assert result['finish'] == '2029-05-17'
        assert 'Гант по корпусам' in report._gantt_html(v)


def test_malformed_weighted_dto_fails_closed():
    from developaid_gpr_work_forecast import executive_summary
    for bad in (12, [None], 'bad'):
        v = fixture()
        v['gantt']['readiness']['weighted_construction_forecast'] = bad
        model = report._report_gpr_compact(v)
        raw = model['summary']
        result = executive_summary(raw)
        assert not result.get('executive_weighted')
        assert result['finish'] == '2029-05-17'
        assert 'Гант по корпусам' in report._gantt_html(v)


def _fixture_with_stalled():
    value = fixture()
    value['schedule'] = dict(value.get('schedule') or {})
    value['schedule']['stalled'] = [
        dict(name='Демонтаж учебного крана', reason='Срок по плану прошёл, процент в ГПР не рос'),
        dict(name='Учебная кровля', reason='Нет подтверждённого темпа'),
    ]
    return value


def test_weighted_stalled_risk_stays_compact_and_the_print_content_is_preserved():
    value = _fixture_with_stalled()
    body = report._gantt_html(value)
    rendered = html.fragment_fromstring(body, create_parent='div')
    block = rendered.xpath(".//section[@data-gpr-block='forecast']")[0]
    screen = block.xpath("./p[@class='rg-stalled rg-stalled-screen']")[0]
    paper = block.xpath("./p[@class='rg-stalled rg-stalled-print']")[0]
    assert 'Демонтаж учебного крана' in screen.text_content() and 'процент в ГПР' in screen.text_content()
    assert 'Работ без прогноза: 2' in screen.text_content()
    assert 'Учебная кровля' not in screen.text_content()
    assert 'Демонтаж учебного крана' in paper.text_content() and 'Учебная кровля' in paper.text_content()
    assert block.xpath("./details[contains(@class,'rg-stalled-screen') and not(@open)]")
    assert block.xpath("./p[contains(., 'Прогноз РНВ: не определён')]")
    assert '21.04.2028' in block.xpath('./strong')[0].text_content()
    assert block.xpath("./p[contains(., '17.05.2029')]")
    assert block.xpath("./p[contains(., '97,9%')]")


def test_weighted_stalled_risk_visible_on_desktop_mobile_and_real_pdf():
    import io
    from browser import chromium_or_skip
    from playwright.sync_api import sync_playwright
    from pypdf import PdfReader
    value = _fixture_with_stalled()
    body = report._gantt_html(value)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        try:
            page = browser.new_page()
            page.set_content('<meta charset="utf-8"><style>'+report.REPORT_STYLE+'</style>'+body)
            block = page.locator('[data-gpr-block=forecast]')
            screen = block.locator('p.rg-stalled-screen')
            paper = block.locator('p.rg-stalled-print')
            for width in (390, 1440):
                page.set_viewport_size(dict(width=width, height=1000))
                assert screen.is_visible() and not paper.is_visible()
                assert block.locator('.rg-project-date').inner_text() == '21.04.2028'
                assert block.locator('p:has-text("Поздний риск отдельных работ")').is_visible()
                assert block.locator('p:has-text("Прогноз РНВ: не определён")').is_visible()
                assert block.locator('p:has-text("97,9%")').first.is_visible()
                assert block.locator('details[open]').count() == 0
                assert block.evaluate('e=>e.scrollWidth<=e.clientWidth+1')
            page.emulate_media(media='print')
            assert paper.is_visible() and not screen.is_visible()
            text=' '.join(' '.join((p.extract_text() or '').split()) for p in PdfReader(io.BytesIO(page.pdf(format='A4', print_background=True))).pages)
            assert all(x in text for x in ('21.04.2028', '17.05.2029', 'Прогноз РНВ: не определён', '97,9%', 'Демонтаж учебного крана', 'Учебная кровля', 'процент в ГПР'))
            assert text.count('Демонтаж учебного крана') == 1
        finally:
            browser.close()


def test_owner_target_is_never_used_as_the_permit_forecast():
    value = fixture()
    source = value['gantt'].setdefault('dependency_timeline', {})
    gap = 'Без оценки окончания 2 строительных работ: двери и отделка.'
    source['rnv'] = dict(state='partial', owner_rnv={'date': '2027-09-30'},
                         approved='2027-09-30', indicative_forecast='2029-05-17', reasons=[gap])
    tiles = {t['gpr_role']: t for t in report.tiles(value) if t.get('gpr_role')}
    assert tiles['rnv']['value'] == 'Срок не определён'
    assert 'План ввода — 30.09.2027' in tiles['rnv']['note']
    assert gap in tiles['rnv']['note']
    assert '17.05.2029' not in tiles['rnv']['note']
    assert '88,0% проекта' in tiles['forecast']['note']
    assert '97,9% готовности' in tiles['forecast']['note']
    assert 'Это не процент выполнения' in tiles['forecast']['details']
    source['rnv'].update(state='complete', forecast='2027-10-12')
    permit = next(t for t in report.tiles(value) if t.get('gpr_role') == 'rnv')
    assert permit['value'] == '12.10.2027'
    assert gap not in permit['note']


def test_long_forecast_explanation_is_reachable_on_small_screens():
    from browser import chromium_or_skip
    from playwright.sync_api import sync_playwright
    tiles = report.tiles(fixture())
    forecast = next(t for t in tiles if t.get('gpr_role') == 'forecast')
    forecast['details'] = 'Группа работ. ' * 200
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        try:
            page = browser.new_page(has_touch=True)
            page.set_content('<style>'+report.REPORT_STYLE+'</style>'+report._tiles_html(tiles))
            box = page.locator('[data-gpr-role="forecast"] .gpr-explain')
            box.locator('summary').tap()
            for width, height in ((360, 700), (390, 844), (1366, 768)):
                page.set_viewport_size(dict(width=width, height=height))
                assert box.locator('p').evaluate("""p=>{
                    const r=p.getBoundingClientRect();
                    p.scrollTop=p.scrollHeight;
                    return r.top>=0 && r.bottom<=innerHeight && p.scrollTop>0 &&
                           p.scrollTop+p.clientHeight>=p.scrollHeight-1;
                }""")
        finally:
            browser.close()
