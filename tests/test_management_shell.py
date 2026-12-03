"""The same native workspace chrome fits every host, including wide monitors."""

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect

from tests.test_monitor_canonical_navigation import without_scripts
from tests.browser import chromium_or_skip

PRIMARY = {
    '/monitor': 'Монитор проекта', '/report': 'Сводка руководству',
    '/cabinet/sales': 'Отчёт о продажах', '/cabinet/market': 'Отчёт о рынке',
    '/auctions': 'Торги · Москва', '/statistics': 'Себестоимость: свод источников',
}
COMPACT = {'/cabinet/price-hint': (None, '/cabinet/market'),
           '/auctions/krt-card/example': ('title', '/auctions'),
           '/krt/site/example': ('pageTitle', '/auctions')}


@pytest.mark.parametrize('width', [390, 1440, 1920])
def test_native_workspace_headers_share_geometry_without_widening_business_content(monkeypatch, width):
    import main_registry
    monkeypatch.setenv('MARKET_CABINET_KEY', 'synthetic-header-key')
    client = TestClient(main_registry.app)
    client.post('/cabinet/login', content='key=synthetic-header-key',
                headers={'Content-Type': 'application/x-www-form-urlencoded'}, follow_redirects=False)
    paths = [*PRIMARY, '/cabinet', *COMPACT, '/gpr-preview']
    pages = {}
    for path in paths:
        response = client.get(path)
        assert response.status_code == 200, path
        pages[path] = without_scripts(response.text)
    logo = client.get('/guide/assets/logo.webp')
    assert logo.status_code == 200
    gutter = 14 if width <= 640 else 22
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()), args=['--no-sandbox'])
        try:
            page = browser.new_page(viewport={'width': width, 'height': 1000})
            from urllib.parse import urlsplit
            def respond(route):
                path = urlsplit(route.request.url).path
                if path in pages:
                    route.fulfill(content_type='text/html', body=pages[path])
                elif path == '/guide/assets/logo.webp':
                    route.fulfill(content_type='image/webp', body=logo.content)
                else:
                    route.abort('blockedbyclient')
            page.route('**/*', respond)
            nav_reference = None
            for path in paths:
                page.goto('http://stand.local' + path)
                header = page.locator('body > .management-page-header')
                expect(header).to_have_count(1)
                metrics = header.evaluate('e=>{const r=e.getBoundingClientRect(),s=getComputedStyle(e);return {x:r.x,width:r.width,padding:s.paddingLeft,font:s.fontFamily,line:s.lineHeight}}')
                assert metrics['x'] == 0 and metrics['width'] == width, (path, metrics)
                assert metrics['padding'] == str(gutter) + 'px'
                expect(header.locator('img')).to_have_attribute('src', '/guide/assets/logo.webp')
                assert header.locator('img').bounding_box()['height'] == 26
                assert header.locator('h1').evaluate('e=>getComputedStyle(e).fontSize') == '17px'
                expect(page.locator('h1')).to_have_count(1)
                if path in PRIMARY:
                    expect(header.locator('h1')).to_have_text(PRIMARY[path])
                    nav = page.locator('nav.contour')
                    expect(nav).to_be_visible()
                    box = nav.bounding_box()
                    assert box['x'] == gutter and box['width'] == width - 2*gutter, (path, box)
                    typography = nav.evaluate('e=>{const s=getComputedStyle(e);return [s.fontFamily,s.fontSize,s.lineHeight]}')
                    nav_reference = nav_reference or typography
                    assert typography == nav_reference
                    assert box['y'] >= header.bounding_box()['height']
                    expect(nav.locator('[aria-current=page]')).to_have_count(1)
                    assert nav.locator('a').count() == 7
                elif path in COMPACT:
                    expect(page.locator('nav.contour')).to_have_count(0)
                    title_id, back = COMPACT[path]
                    expect(header.locator('.management-back')).to_have_attribute('href', back)
                    expect(header.locator('.management-back')).to_have_attribute('target', '_top')
                    if title_id:
                        expect(header.locator('#'+title_id)).to_have_count(1)
                elif path == '/cabinet':
                    expect(page.locator('nav.contour')).to_have_count(0)
                    expect(page.locator('.room')).to_have_count(3)
                    expect(page.locator('h1,h2').filter(has_text='Кабинет DevelopAid')).to_have_count(1)
                if width == 1920:
                    business = {'/cabinet/sales': ('main',1080), '/cabinet/market': ('main',1080),
                                '/auctions': ('.shell',1540), '/statistics': ('.wrap',1600)}.get(path)
                    if business:
                        assert page.locator(business[0]).first.bounding_box()['width'] <= business[1]
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth+1'), path
                page.emulate_media(media='print')
                expect(page.locator('.management-brand')).to_be_hidden()
                expect(page.locator('.management-nav-shell')).to_be_hidden()
                if path in COMPACT or path in ('/statistics','/auctions'):
                    expect(header.locator('h1')).to_be_visible()
                else:
                    expect(header).to_be_hidden()
                page.emulate_media(media='screen')
        finally:
            browser.close()
