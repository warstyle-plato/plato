import json
import datetime as dt
import pytest
from market_search import sales_store, secondary_sales, cabinet
from test_the_bot_reads_the_sales_chat import _Bot, core
from test_the_cabinet_takes_the_project_file import client

PAIR = dict(primary='Север',secondary='Юг',aliases=['Юг Парк'],chat_id=-100777)


def setup_pair(monkeypatch, tmp_path):
    import developaid_monitor as monitor
    import developaid_management_report as management
    bot = _Bot(monkeypatch, tmp_path)
    monkeypatch.setenv('DEVELOPAID_SALES_PAIR',json.dumps(PAIR))
    monitor._project_dir('Север')
    where = sales_store.default_dir()
    sales_store.save(where,'Север',{'salesroom':{'messages':[]}},'test')
    management.link_sales('Север','Север','test')
    bot.authorize('Север')
    return bot, where


def send(bot,title,lot=''):
    text = ('Отчёт за 11.10.2026 г. '+title+'\nЦО за день - 2 Встречи за день - 3 '
            'Брокер-тур за день - 0 Брокер-туры за месяц - 7 Текущих броней: '+('1 - квартира № '+lot+', 40 кв.м.' if lot else '0 Отдельно квартира № 99'))
    bot.send(text,int(dt.datetime(2026,10,11,14,tzinfo=dt.timezone.utc).timestamp()))


def test_two_projects_one_grant(monkeypatch,tmp_path,client):
    bot, where = setup_pair(monkeypatch,tmp_path)
    def read(name):
        res = client.get('/cabinet/sales/summary',params={'project':name})
        assert res.status_code==200
        return res.json()
    with pytest.raises(core.HTTPException) as denied:
        core.monitor_site_chat_authorize(core.SiteChatAccessRequest(chat_id=bot.chat['id'],project='Север',
            key='synthetic-test-owner-key',secondary_sales='Третий'))
    assert denied.value.status_code==403
    send(bot,'ЮГ')
    assert read('Юг')['daily'] is None
    core.monitor_site_chat_authorize(core.SiteChatAccessRequest(chat_id=bot.chat['id'],project='Север',
        key='synthetic-test-owner-key',secondary_sales='Юг'))
    send(bot,'Север','12')
    before=sales_store.load(where,'Север')
    assert len(before['sources']['salesroom']['data']['messages'])==1
    send(bot,'ЮГ')
    other=read('Юг Парк')
    assert other['project']=='Юг' and other['daily']['bookings']==0
    assert other['daily']['month']=={'broker_tours':7}
    assert other['daily']['meetings']==3 and other['daily']['broker_tours']==0
    assert [x['project'] for x in other['known']]==['Север','Юг']
    assert not sales_store.load(where,'Юг')['sources']
    for title in ('ЮГ','Север / Юг','','Незнакомый'):
        send(bot,title)
    assert sales_store.load(where,'Север')==before
    def count():
        return len(sales_store.load(secondary_sales.directory(),'Юг')['sources']['salesroom']['data']['messages'])
    assert count()==1 and not bot.said
    bot.chat['id']-=1
    bot.authorize('Север')
    send(bot,'Юг','77')
    assert count()==1 and not bot.said
    bot.chat['id']+=1
    bot.authorize('Север')
    send(bot,'Юг','77')
    assert count()==1
    monkeypatch.setattr(cabinet,'authorised',lambda request:False)
    monkeypatch.setattr(cabinet,'demo_access',lambda request:dict(demo=True,allowed=True))
    assert [x['project'] for x in read('Север')['known']]==['Север']
    assert client.get('/cabinet/sales/summary',params={'project':'Юг'}).status_code==403


def test_no_duplicate_and_default_off(client,monkeypatch):
    where=sales_store.default_dir()
    sales_store.save(where,'Север',{'salesroom':{'messages':[]}},'test')
    def names():
        return [x['project'] for x in client.get('/cabinet/sales/summary').json()['known']]
    monkeypatch.delenv('DEVELOPAID_SALES_PAIR',raising=False)
    assert names()==['Север']
    monkeypatch.setenv('DEVELOPAID_SALES_PAIR',json.dumps(PAIR))
    assert names()==['Север','Юг']
    sales_store.save(where,'Юг-Парк',{'salesroom':{'messages':[]}},'test')
    assert set(names())=={'Север','Юг-Парк'}
    assert not secondary_sales.available(PAIR)


@pytest.mark.parametrize('damage', ['foreign_project', 'missing_project', 'broken_json'])
def test_inbound_report_preserves_a_source_that_reading_refuses(client, monkeypatch, tmp_path, damage):
    bot, where = setup_pair(monkeypatch, tmp_path)
    core.monitor_site_chat_authorize(core.SiteChatAccessRequest(
        chat_id=bot.chat['id'], project=PAIR['primary'],
        key='synthetic-test-owner-key', secondary_sales=PAIR['secondary']))
    isolated = secondary_sales.directory()
    saved = sales_store.save(isolated, PAIR['secondary'],
                             {'ledger': {'identity': 'unconfirmed-project'}}, 'test')
    path = sales_store._path(isolated, PAIR['secondary'])
    if damage == 'foreign_project':
        saved['project'] = 'Другой проект'
    elif damage == 'missing_project':
        saved.pop('project')
    path.write_text('{' if damage == 'broken_json' else json.dumps(saved), encoding='utf-8')
    before = path.read_bytes()
    primary = sales_store._path(where, PAIR['primary']).read_bytes()
    assert client.get('/cabinet/sales/summary', params={'project': PAIR['secondary']}).status_code == 409
    send(bot, PAIR['secondary'], '88')
    assert path.read_bytes() == before
    assert sales_store._path(where, PAIR['primary']).read_bytes() == primary
    assert client.get('/cabinet/sales/summary', params={'project': PAIR['secondary']}).status_code == 409
    assert not bot.said


def test_switch_real_sales_screen(client, monkeypatch, tmp_path):
    import main_registry
    from browser import chromium_or_skip, serve
    from playwright.sync_api import expect, sync_playwright
    bot, where = setup_pair(monkeypatch,tmp_path)
    core.monitor_site_chat_authorize(core.SiteChatAccessRequest(chat_id=bot.chat['id'],project='Север',
        key='synthetic-test-owner-key',secondary_sales='Юг'))
    send(bot,'ЮГ')
    with serve(main_registry.app, 18854) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        try:
            page = browser.new_page(viewport={'width':390,'height':844})
            errors=[]
            page.on('pageerror',lambda error:errors.append(str(error)))
            page.request.post(base+'/cabinet/login',form={'key':'cabinet-probe-key'})
            page.goto(base+'/cabinet/sales')
            picker=page.locator('#salesProject')
            expect(picker).to_have_value('Север')
            picker.select_option('Юг')
            expect(page.locator('#salesDaily')).to_contain_text('Встречи')
            expect(page.locator('#salesDaily')).to_contain_text('Нет данных')
            expect(page.locator('#cf')).to_be_disabled()
            picker.select_option('Север')
            expect(page.locator('#salesDaily')).to_have_count(0)
            expect(page.locator('#cf')).to_be_enabled()
            assert not errors
        finally:
            browser.close()
