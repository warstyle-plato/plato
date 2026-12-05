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
        cells=page.locator('tbody td').all_inner_texts()
        assert cells==['1','1','<img src=x onerror=alert(1)>','—','0','—','—']
        assert page.locator('main script,main img,main button,main input').count()==0
        item['financial_adoption']=True
        assert page.evaluate('(item)=>contractGprReadObservationsHtml([item])',item)==''
        browser.close()
