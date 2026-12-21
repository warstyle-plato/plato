"""The real readonly renderer in OWNED Chromium, no application requests."""
import re
import pytest
from playwright.sync_api import sync_playwright
from developaid_monitor_page import MONITOR_PAGE
from tests.browser import chromium_or_skip


@pytest.mark.parametrize('width',[390,1400])
def test_pending_gpr_is_literal_readonly_and_zero_is_not_unknown(width):
    esc=re.search(r'^const esc=.*$',MONITOR_PAGE,re.M).group()
    function='function contractGprReadObservationsHtml'+MONITOR_PAGE.split(
        'function contractGprReadObservationsHtml',1)[1].split('function renderContractGpr',1)[0]
    item={'schema':'contract-gpr-read-observation-v1','state':'pending_source_review',
        'financial_adoption':False,'excluded_from_active_calculation':True,
        'source_pdf_sha256':'a'*64,'source':{'sha256':'a'*64,'filename':'<script>OWNED</script>'},
        'candidate':{'schedule':{'lines':[{'page':1,'code':'1','name':'<img src=x onerror=alert(1)>',
            'quantity':0,'unit':None,'start':None,'finish':None}]}}}
    executable=str(chromium_or_skip())
    with sync_playwright()as pw:
        browser=pw.chromium.launch(executable_path=executable,headless=True,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':width,'height':800})
        page.route('**/*',lambda route:route.abort())
        page.set_content('<main id="owned"></main>')
        page.add_script_tag(content=esc+'\n'+function)
        page.evaluate('(item)=>document.querySelector("main").innerHTML=contractGprReadObservationsHtml([item])',item)
        page.locator('summary').click()
        assert 'ожидает проверки'in page.locator('summary').inner_text()
        archived=page.evaluate('item=>contractGprReadObservationsHtml([item],true)',item)
        assert 'для справки' in archived and 'ожидает проверки' not in archived
        assert 'Действующий график' not in archived and 'не включены в план' in archived
        cells=page.locator('tbody td').all_inner_texts()
        assert cells==['1','1','<img src=x onerror=alert(1)>','—','0','—','—']
        assert page.locator('main script,main img,main button,main input').count()==0
        item['candidate']['schedule']['lines'] += [
            {'page':2,'code':'2','name':'От передачи площадки','relative_segments':[
                {'start_day':1,'finish_day':3},{'start_day':7,'finish_day':7},
                {'start_day':8,'finish_day':6}]},
            {'page':2,'code':'3','name':'Календарный срок','section':'Корпус <b>1</b>','start':'2026-03-01','finish':'2026-03-07'},
        ]
        page.evaluate('(item)=>document.querySelector("main").innerHTML=contractGprReadObservationsHtml([item])',item)
        page.locator('summary').click()
        assert page.locator('thead th').all_inner_texts()[-1]=='Относительные дни'
        assert page.locator('tbody tr').nth(1).locator('td').all_inner_texts()[-3:]==['—','—','1–3, 7']
        assert page.locator('tbody tr').nth(2).locator('td').all_inner_texts()[-3:]==['2026-03-01','2026-03-07','—']
        assert page.locator('tbody tr').nth(2).locator('td').nth(2).inner_text()=='Корпус <b>1</b>'
        assert page.locator('tbody b').count()==0
        item['financial_adoption']=True
        assert page.evaluate('(item)=>contractGprReadObservationsHtml([item])',item)==''
        browser.close()
