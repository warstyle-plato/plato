"""Installed executive PWA: one login, one snapshot, no editor access or cache."""
from __future__ import annotations

import copy
from io import BytesIO
from urllib.parse import urlparse, parse_qs

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import developaid_reports_access as access
from developaid_reports_pwa import FRONTEND, SECTIONS, app_url

VIEW = 'pwa-viewer-test-password'
USER = 610001


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv('MARKET_CABINET_KEY', 'pwa-market-test-password')
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'pwa-admin-test-password')
    monkeypatch.setenv('DEVELOPAID_REPORTS_DIR', str(tmp_path / 'reports'))
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', 'synthetic-pwa-bot-token')
    monkeypatch.setenv('TELEGRAM_BOT_USERNAME', 'developaid_test_bot')
    import main_registry
    monkeypatch.setattr(main_registry.core,'_PROJECTS_DIR',tmp_path/'projects')
    monkeypatch.setattr(main_registry.core,'_MO_CALC_API_URL','')
    from tests.reports_app_fixture import installed_reports_client
    with installed_reports_client(main_registry.app, main_registry.core, monkeypatch) as viewer:
        yield viewer


def test_installation_metadata_points_to_the_viewer(client):
    response = client.get('/reports/manifest.webmanifest')
    assert response.status_code == 200
    manifest = response.json()
    assert manifest['display'] == 'standalone'
    assert manifest['short_name'] == 'Отчёты'
    assert all('/reports/icons/reports-v1-' in item['src'] for item in manifest['icons'])
    assert manifest['scope'] == '/'
    assert manifest['id'] == manifest['start_url'] == '/reports/'
    assert [item['url'] for item in manifest['shortcuts']] == ['/reports/?section=' + key for key in ('report','gpr','budget','sales','market')]
    for entry in manifest['icons']:
        response = client.get(entry['src'])
        assert response.status_code == 200
        icon = Image.open(BytesIO(response.content))
        assert 'x'.join(map(str, icon.size)) == entry['sizes']
    page = client.get('/reports/')
    assert page.status_code == 200 and 'Войти через Telegram' in page.text
    assert 'id="reportsPassword"' not in page.text
    assert 'name="apple-mobile-web-app-title" content="Отчёты"' in page.text
    touch = '/reports/icons/reports-v1-180.png'
    assert f'rel="apple-touch-icon" sizes="180x180" href="{touch}"' in page.text
    assert Image.open(BytesIO(client.get(touch).content)).size == (180, 180)
    new = client.get('/reports/icons/reports-v1-192.png')
    legacy = client.get('/reports/icons/icon-192.png')
    assert new.content == legacy.content
    assert touch in client.get('/reports/sw.js').text
    for secret in ('pwa-admin-test-password','pwa-market-test-password',VIEW):
        assert secret not in page.text


def test_old_installed_shortcuts_return_to_the_viewer(client):
    for key,path,*_ in SECTIONS:
        response = client.get(app_url(path), follow_redirects=False)
        assert response.status_code == 307
        assert response.headers['location'] == '/reports/?section=' + key
    for path in ('/report','/monitor'):
        assert client.get(path).status_code == 200
    assert client.get('/cabinet/sales').status_code == 401
    assert client.post('/monitor/view',json={'project':'test','cut':'2026-12-05','key':VIEW}).status_code == 403


def test_public_assets_are_strict_and_worker_is_revalidated(client):
    for path in ('/reports/assets/main.py','/reports/icons/main.py'):
        assert client.get(path).status_code == 404
    for name in ('executive.js','executive.css','budget.js','budget.css'):
        assert client.get('/reports/assets/'+name).status_code == 200
    worker = client.get('/reports/sw.js')
    assert worker.status_code == 200 and '__REPORTS_BUILD__' not in worker.text
    assert worker.headers['service-worker-allowed'] == '/'
    assert worker.headers['cache-control'] == 'no-cache'


@pytest.mark.parametrize(('name', 'filename'), [
    ('reports-v1-180.png', 'reports-v1-180.png'),
    ('reports-v1-192.png', 'reports-v1-192.png'),
    ('reports-v1-512.png', 'reports-v1-512.png'),
    ('icon-192.png', 'reports-v1-192.png'),
    ('icon-512.png', 'reports-v1-512.png'),
    ('maskable-512.png', 'reports-v1-512.png'),
])
def test_report_icons_serve_the_fixed_file_for_each_supported_name(client, name, filename):
    response = client.get('/reports/icons/' + name)
    assert response.status_code == 200
    assert response.content == (FRONTEND / 'icons' / filename).read_bytes()
    assert response.headers['content-type'] == 'image/png'
    assert response.headers['cache-control'] == 'no-cache'
    assert response.headers['x-content-type-options'] == 'nosniff'


@pytest.mark.parametrize('name', [
    'reports-v1-181.png', 'reports-v1.svg', 'main.py',
    '%2e%2e%2fmain.py', '%2fetc%2fpasswd', '..%5cmain.py',
    '%252e%252e%252fmain.py', 'reports-v1-192.png%00',
])
def test_report_icons_reject_unknown_and_path_like_names(client, name):
    assert client.get('/reports/icons/' + name).status_code == 404


@pytest.fixture
def snapshot_app(client,monkeypatch,tmp_path):
    import main_registry
    import developaid_monitor as monitor
    import developaid_reports_executive as executive
    import developaid_management_report as report
    from tests.test_management_report_budget_articles import _setup,PROJECT
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    monkeypatch.setenv('DATA_DIR',str(tmp_path/'data'))
    built = _setup()
    # Real FM reader and file endpoint run behind the real cookie/session API.
    # This fixture keeps the summary and external market provider synthetic.
    from tests.test_reports_finance import book
    import hashlib, json
    model = book()
    for selected in (PROJECT, 'Второй учебный'):
        path = monitor._project_dir(selected) / 'baseline' / 'finance.xlsx'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(model)
        path.with_name('finance_meta.json').write_text(json.dumps({
            'file_name': 'Учебная финмодель.xlsx', 'taken_at': '2026-10-01',
            'uploaded_at': '2026-10-02T12:00:00+03:00', 'source_sha256': hashlib.sha256(model).hexdigest()}))
    calls=[]
    def build(project, period, date, *, executive_photos=False, cache_failures=None):
        calls.append((project,period,date))
        value=copy.deepcopy(built)
        value.update(project=project,kind=period,end=date)
        value['notes']={'state':'ok','open':[{'topic':'PRIVATE_EXECUTIVE_MARKER_6','text':project,'at':date,'author':'Тест','changed':True}],'closed':[]}
        return value
    original=executive.presentation.sections
    def sections(value):
        result=original(value)
        if value['end']=='2026-10-17':
            result['budget']['html']=result['budget']['html'].replace('>Оплачено</th>','>Факт РСС</th>')
        return result
    monkeypatch.setattr(executive.management,'build',build)
    monkeypatch.setattr(executive.presentation,'sections',sections)
    monkeypatch.setattr(executive,'today',lambda:'2026-10-18')
    monkeypatch.setattr(main_registry.core,'_monitor_report_projects',lambda:{'projects':[{'project':PROJECT},{'project':'Второй учебный'}],'sales_projects':[]})
    class Market:
        def build_report(self,project,**kwargs):
            return {'subject':{'project_id':'1','project_name':project},'retrieved_at':'2026-10-18','blocks':[]}
    monkeypatch.setattr(client.app.state,'market_discovery_service',Market(),raising=False)
    main_registry.core.users_touch(USER,surface='telegram',name='Учебный руководитель')
    granted=client.post('/access/admin/reports',json={
        'key':'pwa-admin-test-password','chat':USER,'allowed':True})
    assert granted.status_code==200
    # The installed cache requires a complete image identity. Set it after
    # generated source setup, before any viewer read, so setup-time refreshes
    # cannot race the renderer/provider stubs installed above.
    monkeypatch.setattr(main_registry.core,'COMMIT','a' * 40)
    return client.app,calls,built,PROJECT


def _load_reports(page, expect, date, *, project=None, blank=True):
    expect(page.locator('#reportsContext')).to_be_visible()
    expect(page.locator('#reportsResults')).to_be_hidden()
    expect(page.locator('#reportsNavigation')).to_be_hidden()
    if blank:
        expect(page.locator('#reportsDate')).to_have_value('2026-10-18')
    chooser = page.locator('#reportsProject')
    if project:
        chooser.select_option(project)
    elif not chooser.input_value():
        chooser.select_option(index=1)
    page.locator('#reportsDate').fill(date)
    page.get_by_role('button',name='Обновить на выбранную дату',exact=True).click()
    expect(page.locator('#reportsResults')).to_be_visible(timeout=20000)
    expect(page.locator('#reportsContext')).to_be_hidden()
    expect(page.locator('#reportsProgressText')).to_have_text('100%')
    expect(page.locator('#reportsNavigation')).to_be_visible()


def _sign_in(page,base,expect):
    import main_registry
    page.goto(base+'/reports/')
    expect(page.locator('#reportsLogin')).to_be_visible()
    page.get_by_role('button',name='Войти через Telegram',exact=True).click()
    expect(page.locator('#reportsTelegramLink')).to_be_visible()
    code=parse_qs(urlparse(page.locator('#reportsTelegramLink').get_attribute('href')).query)['start'][0].removeprefix('login_')
    response=page.request.post(base+'/auth/telegram/confirm',data={
        'code':code,'chat_id':USER,'name':'Учебный руководитель',
        'sign':main_registry.core._web_login_sign(code,USER)})
    assert response.status==200
    page.get_by_role('button',name='Я подтвердил',exact=True).click()
    _load_reports(page, expect, '2026-10-18')
    expect(page.locator('#reportsPassword')).to_have_count(0)
    assert not page.evaluate('localStorage.length || sessionStorage.length')


def test_mobile_viewer_preloads_all_sections_once_and_keeps_budget_source(snapshot_app):
    import developaid_management_report as report
    from playwright.sync_api import sync_playwright,expect
    import browser_launch
    from tests.browser import serve
    app,calls,built,project=snapshot_app
    native=report.render_html(built)
    with serve(app,18748) as base,sync_playwright() as p:
        browser=browser_launch.launch(p,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':390,'height':844})
        _sign_in(page,base,expect)
        assert calls==[(project,'week','2026-10-18')]
        expect(page.locator('#reportsDate')).to_have_value('2026-10-18')
        expect(page.locator('#reportsContent-report #block-sales')).to_have_count(0)
        expect(page.locator('#reportsContent-report #block-build')).to_have_count(0)
        for forbidden in ('#notesCard','#legalFiles','#mergeCard','#photoCard','form[action="/cabinet/login"]'):
            expect(page.locator(forbidden)).to_have_count(0)
        for name in ('ГПР','Бюджет','Продажи','Рынок','Обзор'):
            page.get_by_role('navigation',name='Разделы отчётов').get_by_role('link',name=name,exact=True).click()
        assert len(calls)==1
        page.get_by_role('link',name='Бюджет',exact=True).click()
        expect(page.get_by_role('tab',name='Обзор',exact=True)).to_have_attribute('aria-selected','true')
        native_cells=page.evaluate('(s)=>Array.from(new DOMParser().parseFromString(s,"text/html").querySelectorAll("table.articles td"),n=>n.textContent)',native)
        assert page.locator('#reportBox table.articles td').all_text_contents()==native_cells
        total=page.locator('#reportBox tr[data-budget-total="true"]')
        expect(page.locator('[data-budget-metric="plan"]')).to_have_text(total.locator('td').nth(2).text_content().strip())
        expect(page.locator('[data-budget-metric="fact"]')).to_have_text(total.locator('td').nth(3).text_content().strip())
        native_svg=page.evaluate('(s)=>Array.from(new DOMParser().parseFromString(s,"text/html").querySelectorAll("[data-budget-panel=months] svg.chart"),n=>n.outerHTML)',native)
        page.get_by_role('tab',name='По месяцам',exact=True).click()
        assert page.locator('[data-budget-panel=months] svg.chart').evaluate_all('(nodes)=>nodes.map(n=>n.outerHTML)')==native_svg
        assert native_svg
        page.get_by_role('tab',name='Статьи',exact=True).click()
        search=page.get_by_role('searchbox',name='Найти статью бюджета')
        search.fill('Проектные')
        article=page.locator('.budget-row-open').filter(has_text='Проектные').first
        article.focus(); page.keyboard.press('Enter')
        expect(page.get_by_role('dialog')).to_be_visible()
        expect(page.get_by_role('dialog')).to_contain_text('Коды РСС')
        page.keyboard.press('Escape')
        expect(page.get_by_role('dialog')).to_have_count(0)
        search.fill('')
        page.get_by_role('button',name='Остатки',exact=True).click()
        expect(page.locator('#reportBox td[data-budget-field=remaining]').first).to_be_visible()
        page.get_by_role('button',name='Все столбцы',exact=True).click()
        assert page.locator('#reportBox table.articles td').all_text_contents()==native_cells
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button',name='Сменить параметры',exact=True).click()
        _load_reports(page, expect, '2026-10-17', blank=False)
        page.get_by_role('link',name='Бюджет',exact=True).click()
        expect(page.locator('#reportBox .budget-filter-status')).to_have_text('У этой таблицы другой состав столбцов. Показан полный вид исходного отчёта.',timeout=20000)
        page.get_by_role('tab',name='Статьи',exact=True).click()
        expect(page.get_by_text('У этой таблицы другой состав столбцов. Показан полный вид исходного отчёта.')).to_be_visible(timeout=20000)
        assert page.locator('#reportBox table.articles td').all_text_contents()==native_cells
        page.get_by_role('button',name='Сменить параметры',exact=True).click()
        expect(page.locator('#reportsSectionHeading')).to_be_hidden()
        _load_reports(page, expect, '2026-10-17', project='Второй учебный', blank=False)
        expect(page.locator('#reportsProject')).to_have_value('Второй учебный')
        assert len(calls)==3
        page.get_by_role('link',name='Рынок',exact=True).click()
        frame=page.frame_locator('iframe[data-market-snapshot]')
        expect(frame.locator('#out')).to_contain_text('Второй учебный')
        expect(frame.locator('#out')).to_contain_text('Сроки ввода и стадии конкурентов')
        expect(page.locator('iframe[data-market-snapshot]')).to_have_attribute('sandbox','allow-scripts')
        expect(page.locator('#reportsDate')).to_be_hidden()
        expect(page.locator('#reportsPeriod')).to_be_hidden()
        expect(page.locator('#reportsProjectSelection')).to_be_hidden()
        expect(page.locator('#reportsProjectName')).to_have_text('Второй учебный')
        page.reload()
        expect(page.locator('#reportsProject')).to_have_value('Второй учебный')
        _load_reports(page, expect, '2026-10-18')
        expect(page.locator('#reportsProjectName')).to_have_text('Второй учебный')
        expect(page.locator('#reportsDate')).to_have_value('2026-10-18')
        assert len(calls)==4 and calls[-1][0]=='Второй учебный'
        assert not page.evaluate('localStorage.length || sessionStorage.length')
        page.get_by_role('button',name='Выйти',exact=True).click()
        expect(page.locator('#reportsLogin')).to_be_visible()
        expect(page.locator('#reportsResults')).to_be_hidden()
        expect(page.locator('#reportsResults')).not_to_contain_text('PRIVATE_EXECUTIVE_MARKER_6')
        expect(page.locator('#reportsProjectName')).to_be_empty()
        assert page.request.get(base+'/reports/api/session').status==401
        browser.close()


@pytest.mark.parametrize('width', [320, 390, 768, 1440])
def test_complete_native_cover_and_local_table_scroll_in_every_section(snapshot_app, monkeypatch, tmp_path, width):
    import developaid_management_report as report
    import developaid_reports_executive as executive
    import browser_launch
    from playwright.sync_api import sync_playwright, expect
    from tests.test_reports_admin_ui import _https
    app, calls, built, project = snapshot_app
    native = report.render_html(built)
    expected_cells = ['Учебная колонка ' + str(i) for i in range(8)] + ['УЧЕБНЫЕ_ДАННЫЕ_' + str(i) for i in range(8)]
    def wide_table(key):
        return ('<table class="rg-matrix" data-wide-section="' + key +
                '" style="width:1600px;min-width:1600px"><thead><tr>' +
                ''.join('<th>' + value + '</th>' for value in expected_cells[:8]) +
                '</tr></thead><tbody><tr>' + ''.join('<td>' + value + '</td>' for value in expected_cells[8:]) +
                '</tr></tbody></table>')
    original_sections = executive.presentation.sections
    def sections(value):
        result = original_sections(value)
        for key in result:
            result[key]['html'] += wide_table(key)
        return result
    original_market = executive.presentation.market
    monkeypatch.setattr(executive.presentation, 'sections', sections)
    monkeypatch.setattr(executive.presentation, 'market', lambda value: original_market(value) + wide_table('market'))
    with _https(app, tmp_path) as base, sync_playwright() as pw:
        browser = browser_launch.launch(pw, args=['--no-sandbox', '--ignore-certificate-errors'])
        page = browser.new_page(viewport={'width': width, 'height': 900}, ignore_https_errors=True, locale='ru-RU')
        _sign_in(page, base, expect)
        expected_cover = page.evaluate('''source => Array.from(new DOMParser().parseFromString(source, 'text/html')
            .querySelectorAll('[data-executive-block="cover"] .tile'), tile => ({
                text: tile.textContent, tone: tile.className}))''', native)
        actual_cover = page.locator('#reportsContent-report [data-executive-block="cover"] .tile').evaluate_all(
            'tiles => tiles.map(tile => ({text: tile.textContent, tone: tile.className}))')
        assert actual_cover == expected_cover and len(actual_cover) > 3
        for key in ('report', 'gpr', 'budget', 'sales', 'market'):
            page.locator('#reportsNavigation a[data-section="' + key + '"]').click()
            page.locator('#reportsPanel-' + key + ' details').evaluate_all('nodes => nodes.forEach(node => node.open = true)')
            table = page.locator('[data-wide-section="' + key + '"]')
            expect(table).to_be_visible()
            assert table.locator('th,td').all_text_contents() == expected_cells
            measured = table.evaluate('''table => {
                const viewport = table.parentElement;
                const bounds = viewport.getBoundingClientRect();
                viewport.scrollLeft = viewport.scrollWidth;
                return {local: viewport.classList.contains('executive-table-scroll'),
                    scrolls: viewport.scrollLeft > 0, whole: bounds.left >= 0 && bounds.right <= innerWidth + 1,
                    pageFits: document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1,
                    noPagePan: scrollX === 0};
            }''')
            assert all(measured.values()), {'width': width, 'section': key, **measured}
        page.locator('#reportsNavigation a[data-section="report"]').click()
        page.locator('#reportsContent-report [data-executive-finance-open]').click()
        expect(page.locator('#reportsFinanceModel')).to_be_visible()
        assert len(calls) == 1
        browser.close()


def test_worker_never_stores_authenticated_results_and_offline_forgets_them(snapshot_app):
    from playwright.sync_api import sync_playwright,expect
    import browser_launch
    from tests.browser import serve
    app,*_=snapshot_app
    with serve(app,18746) as base,sync_playwright() as p:
        browser=browser_launch.launch(p,args=['--no-sandbox'])
        context=browser.new_context(viewport={'width':390,'height':844})
        page=context.new_page();_sign_in(page,base,expect)
        page.evaluate('navigator.serviceWorker.ready')
        page.wait_for_function('navigator.serviceWorker.controller !== null')
        page.evaluate("fetch('/reports/?password=credential-shaped-test')")
        entries=page.evaluate('''async()=>{const out=[];for(const name of await caches.keys()){if(!name.startsWith('developaid-reports-'))continue;const c=await caches.open(name);for(const r of await c.keys())out.push({url:r.url,text:await(await c.match(r)).text()});}return out;}''')
        assert entries
        assert all(urlparse(e['url']).path.startswith('/reports/') and not urlparse(e['url']).query for e in entries)
        assert not any('/api/' in e['url'] or 'PRIVATE_EXECUTIVE_MARKER_6' in e['text'] or VIEW in e['text'] for e in entries)
        context.set_offline(True)
        page.goto(base+'/reports/')
        expect(page.locator('#reportsLogin')).to_be_visible()
        expect(page.locator('#reportsResults')).to_be_hidden()
        expect(page.locator('#reportsConnection')).to_contain_text('Нет подключения')
        expect(page.locator('#reportsResults')).not_to_contain_text('PRIVATE_EXECUTIVE_MARKER_6')
        browser.close()


def test_finance_tile_opens_preloaded_native_model_and_owned_excel(snapshot_app):
    import hashlib
    from pathlib import Path
    from playwright.sync_api import sync_playwright,expect
    import browser_launch
    import developaid_monitor as monitor
    from tests.browser import serve
    app,calls,_,project=snapshot_app
    original=(monitor._project_dir(project)/'baseline'/'finance.xlsx').read_bytes()
    with serve(app,18765) as base,sync_playwright() as p:
        browser=browser_launch.launch(p,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':320,'height':750})
        _sign_in(page,base,expect)
        requests=[]
        page.on('request',lambda r:requests.append(r.url) if '/reports/api/' in r.url else None)
        page.get_by_role('link',name='Бюджет',exact=True).click()
        tile=page.locator('#reportBox [data-executive-finance-open]')
        expect(tile).to_have_count(1)
        tile.focus();page.keyboard.press('Enter')
        expect(page.locator('#reportsFinanceModel')).to_be_visible()
        expect(page.locator('#reportsSectionTitle')).to_have_text('Утверждённая финмодель')
        expect(page.locator('#reportsFinanceContent [data-finance-metric=profit]')).to_contain_text('−15 250 ₽')
        expect(page.locator('#reportsFinanceSource')).to_contain_text('01.10.2026')
        expect(page.locator('#reportsNavigation a')).to_have_count(5)
        efficiency=page.get_by_text('Эффективность модели',exact=True)
        expect(efficiency).to_be_hidden()
        page.locator('#reportsFinanceContent .executive-finance-highlights > summary').focus()
        page.keyboard.press('Enter')
        expect(efficiency).to_be_visible()
        efficiency.click()
        expect(page.locator('[data-finance-metric=irr_equity]')).to_contain_text('17,2%')
        assert not requests and len(calls)==1
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.get_by_role('button',name='К бюджету',exact=True).click()
        expect(tile).to_be_focused()
        page.go_back()
        expect(page.locator('#reportsFinanceModel')).to_be_visible()
        assert not requests
        with page.expect_download() as downloaded:
            page.get_by_role('button',name='Открыть исходный файл Excel',exact=True).click()
        download=downloaded.value
        assert download.suggested_filename=='Учебная финмодель.xlsx'
        assert hashlib.sha256(Path(download.path()).read_bytes()).digest()==hashlib.sha256(original).digest()
        assert len(requests)==1 and requests[0].endswith('/reports/api/finance/file')
        assert not page.evaluate('localStorage.length || sessionStorage.length')
        page.get_by_role('button',name='Выйти',exact=True).click()
        expect(page.locator('#reportsLogin')).to_be_visible()
        expect(page.locator('#reportsFinanceContent')).to_be_empty()
        expect(page.locator('#reportsFinanceSource')).to_be_empty()
        browser.close()


def test_platon_button_uses_ready_snapshot_once_and_clears_with_context(snapshot_app,monkeypatch):
    from playwright.sync_api import sync_playwright,expect
    import browser_launch
    from tests.browser import serve
    from tests.test_reports_commentary import stub_model
    app,*_=snapshot_app
    model_calls=stub_model(monkeypatch)
    with serve(app,18766) as base,sync_playwright() as p:
        browser=browser_launch.launch(p,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':320,'height':750})
        _sign_in(page,base,expect)
        expect(page.locator('#reportsCommentary')).to_be_hidden()
        assert not model_calls
        page.get_by_role('button',name='Комментарий Платона',exact=True).click()
        expect(page.locator('#reportsCommentaryItems')).to_be_visible(timeout=15000)
        expect(page.locator('#reportsCommentaryItems h3')).to_have_text('Проверить обеспечение финансирования')
        expect(page.locator('#reportsCommentaryMeta')).to_contain_text('срез 18.10.2026')
        expect(page.locator('#reportsCommentaryItems .executive-commentary-action')).to_contain_text('Попросите команду подтвердить источник покрытия.')
        page.locator('#reportsCommentaryItems a').filter(has_text='Бюджет').click()
        expect(page.locator('#reportsPanel-budget')).to_be_visible()
        page.get_by_role('button',name='Комментарий Платона',exact=True).click()
        assert len(model_calls)==1
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        assert not page.evaluate('localStorage.length || sessionStorage.length')
        page.get_by_role('button',name='Сменить параметры',exact=True).click()
        _load_reports(page, expect, '2026-10-17', blank=False)
        expect(page.locator('#reportsCommentary')).to_be_hidden()
        expect(page.locator('#reportsCommentaryItems')).to_be_empty()
        expect(page.locator('#reportsResults')).to_be_visible(timeout=20000)
        assert len(model_calls)==1
        page.get_by_role('button',name='Выйти',exact=True).click()
        expect(page.locator('#reportsLogin')).to_be_visible()
        expect(page.locator('#reportsCommentaryItems')).to_be_empty()
        browser.close()


def test_telegram_account_waits_for_admin_checkbox_and_revocation_clears_open_app(snapshot_app):
    import main_registry
    from playwright.sync_api import sync_playwright,expect
    import browser_launch
    from tests.browser import serve
    app,calls,*_=snapshot_app
    access.set_account_permission(USER,False,by=0)
    with serve(app,18767) as base,sync_playwright() as p:
        browser=browser_launch.launch(p,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':390,'height':844})
        page.goto(base+'/reports/')
        page.get_by_role('button',name='Войти через Telegram',exact=True).click()
        expect(page.locator('#reportsTelegramLink')).to_be_visible()
        code=parse_qs(urlparse(page.locator('#reportsTelegramLink').get_attribute('href')).query)['start'][0].removeprefix('login_')
        assert page.request.post(base+'/auth/telegram/confirm',data={
            'code':code,'chat_id':USER,'name':'Учебный руководитель',
            'sign':main_registry.core._web_login_sign(code,USER)}).status==200
        page.get_by_role('button',name='Я подтвердил',exact=True).click()
        expect(page.locator('#reportsAccessPending')).to_be_visible()
        expect(page.locator('#reportsProject option')).to_have_count(0)
        assert not calls
        granted=page.request.post(base+'/access/admin/reports',data={
            'key':'pwa-admin-test-password','chat':USER,'allowed':True})
        assert granted.status==200
        page.get_by_role('button',name='Проверить доступ',exact=True).click()
        _load_reports(page, expect, '2026-10-18')
        assert len(calls)==1
        assert page.request.post(base+'/access/admin/reports',data={
            'key':'pwa-admin-test-password','chat':USER,'allowed':False}).status==200
        page.evaluate('window.dispatchEvent(new Event("focus"))')
        expect(page.locator('#reportsLogin')).to_be_visible()
        expect(page.locator('#reportsResults')).to_be_hidden()
        expect(page.locator('#reportsProject option')).to_have_count(0)
        expect(page.locator('#reportsFinanceContent')).to_be_empty()
        expect(page.locator('#reportsCommentaryItems')).to_be_empty()
        assert not page.evaluate('localStorage.length || sessionStorage.length')
        browser.close()


def test_mobile_pending_snapshot_can_be_cancelled_and_times_out(snapshot_app):
    from playwright.sync_api import sync_playwright, expect
    import browser_launch
    from tests.browser import serve

    app, _, _, _ = snapshot_app
    with serve(app, 18764) as base, sync_playwright() as p:
        browser = browser_launch.launch(p, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 390, 'height': 844})
        _sign_in(page, base, expect)
        page.get_by_role('button', name='Сменить параметры', exact=True).click()
        page.route('**/reports/api/refresh', lambda route: route.fulfill(
            status=202, json={'pending': True, 'ticket': 'test-ticket'}))
        page.route('**/reports/api/result', lambda route: route.fulfill(
            status=202, json={'pending': True, 'ticket': 'test-ticket'}))

        page.get_by_role('button', name='Обновить на выбранную дату', exact=True).click()
        expect(page.locator('#reportsProgressText')).to_have_text('Сервер готовит новую версию')
        page.get_by_role('button', name='Вернуться к параметрам', exact=True).click()
        expect(page.locator('#reportsContext')).to_be_visible()
        expect(page.locator('#reportsLoading')).to_be_hidden()
        expect(page.locator('#reportsNavigation')).to_be_hidden()

        page.clock.install()
        page.get_by_role('button', name='Обновить на выбранную дату', exact=True).click()
        expect(page.locator('#reportsProgressText')).to_have_text('Сервер готовит новую версию')
        page.clock.fast_forward(120001)
        expect(page.locator('#reportsLoadingMessage')).to_have_text(
            'Новая версия ещё готовится на сервере. Сохранённый отчёт можно открыть, не дожидаясь обновления.')
        expect(page.locator('#reportsFailure')).to_be_hidden()
        expect(page.locator('#reportsCancelLoading')).to_be_visible()
        page.clock.fast_forward(480000)
        expect(page.locator('#reportsFailureMessage')).to_contain_text('за десять минут')
        expect(page.locator('#reportsContext')).to_be_visible()
        expect(page.locator('#reportsLoading')).to_be_hidden()
        expect(page.locator('#reportsNavigation')).to_be_hidden()
        browser.close()
