"""Public OWNED scan screenshots from the normal PAGE and native stub producer.

Only fixed synthetic PNGs and a small allowlisted manifest enter scan-synthetic.
No saved source, full card DTO, environment, key, trace or private capture is copied.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit
from tests.test_contract_native_scan_producer import stored_quotes, stored_tables

import pytest

from tests.test_contract_native_scan_producer import native_pages  # noqa: F401
from tests.test_contract_scan_table_producer import table_pages  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / '.ci-ui-review' / 'scan-synthetic'
ORIGIN = 'https://scan-synthetic.invalid'
VIEWPORTS = (390, 1440)
FIRST_LINE = 'Договор подряда № 12-ТСТ от 01.09.2025'
LAST_LINE = 'Последняя строка: учебный исходник окончен, текст ожидает проверки.'
PUBLIC_TEXTS = (
    FIRST_LINE+'\nПервая страница публичного учебного примера.\n'+
    '\n'.join('Учебная строка '+str(i)+': стороны сверяют исходный документ, реквизиты и прочитанный текст.'
              for i in range(1, 13)),
    'Вторая страница публичного учебного примера.\n'+
    '\n'.join('Продолжение '+str(i)+': эти вымышленные строки не являются работами, суммами или расчётом.'
              for i in range(1, 13))+'\n'+LAST_LINE,
)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _fixture_cards(native_pages):
    """Exercise ordinary _record -> scan -> shared TXT/TSV, with OWNED stubs."""
    from tests.test_contract_native_scan_producer import record
    import pdf_ocr

    assert all(pdf_ocr._words(text) >= pdf_ocr.UPRIGHT_WORDS for text in PUBLIC_TEXTS)
    native_pages['texts'] = dict(enumerate(PUBLIC_TEXTS))
    produced = record()
    assert native_pages['calls'] == [(0, 0), (1, 0)] and native_pages['profiles'] == 1
    return _cards_from_produced(produced)


def _cards_from_produced(produced):
    from tests.test_contract_scan_source_quotes import source_card, PROJECT, CUT
    from tests.test_monitor_cumulative_controls import CONTRACT
    import developaid_contract_scan_quote_export as review
    import developaid_contract_scan_table_observations as tables
    import developaid_contract_scan_rds_review as pending_review
    import developaid_contract_scan as scan

    legacy = copy.deepcopy(produced)
    for field in scan.BODY_COMPONENT_FIELDS:
        legacy.pop(field, None)
    legacy['scan_body_refresh'] = dict(raw_id='d'*64, document_sha256=produced['sha256'],
                                       needed=True, can_retry=False)
    ready, old = source_card(produced), source_card(legacy)
    for value in (ready, old):
        value['contract_id'] = CONTRACT
        value['gpr']['contract_id'] = CONTRACT
        value['scan_table_observations'] = tables.visible_previews(value)
        value[pending_review.KEY] = pending_review.prepare(value['documents'])
        value['source_review_export'] = review.bindings(PROJECT, CUT, CONTRACT, value, {})

    assert produced['scan_body']['word_coverage_complete'] is True
    assert produced['scan_body']['coverage_complete'] == (not produced['scan_body']['errors'])
    assert produced['scan_body']['observed_pages'] == [0, 1]
    assert produced['scan_body']['total_pages'] == 2
    assert produced['scan_body']['remaining_unknown_pages'] == 0
    assert produced['scan']['confirmed_at'] is None
    assert legacy['scan'] == produced['scan'] and legacy['contract'] == produced['contract']
    assert legacy['estimates'] == produced['estimates'] == []
    assert legacy['schedule'] is produced['schedule'] is None
    assert legacy['act'] is produced['act'] is None
    for card in (old, ready):
        assert all(card[name]['available'] is False
                   for name in ('gpr_export', 'comparison_export', 'rds_comparison'))
    for meta in ready['source_review_export'].values():
        assert meta['available'] is True and meta['mode'] == 'source_review'
        assert meta['financial_available'] is False
    for quote in stored_quotes(produced):
        assert quote['financial_adoption'] is quote['calculation_eligible'] is False
        assert quote['text_accuracy_accepted'] is quote['header_approval'] is False
    return produced, old, ready


def _typed_fixture_cards(table_pages, monkeypatch):
    """Change one OWNED printed token before the ordinary role algorithm runs."""
    import pdf_ocr
    from tests.test_contract_native_scan_producer import record
    from tests.test_scan_table_role_proposals import owned

    _, _, body = owned(native=True)
    target = body['unit_price.total']
    original = pdf_ocr._recognized_words
    replacements = []
    def with_printed_dash(png, capture):
        result = original(png, capture)
        lines, changed = result['tsv'].decode().splitlines(), 0
        for index in range(1, len(lines)):
            fields = lines[index].split('\t', 11)
            if fields[0] == '5' and list(map(int, fields[1:6])) == target['ocr_identity']:
                x, y, w, h = map(int, fields[6:10])
                assert [x, y, x+w, y+h] == target['box'] and fields[11] == '150'
                fields[11] = '—'
                lines[index] = '\t'.join(fields)
                changed += 1
        assert changed == 1
        replacements.append(changed)
        tsv = ('\n'.join(lines)+'\n').encode()
        return {**result, 'tsv': tsv, 'tsv_sha256': hashlib.sha256(tsv).hexdigest()}
    monkeypatch.setattr(pdf_ocr, '_recognized_words', with_printed_dash)
    produced = record()
    assert replacements == [1, 1] and table_pages['calls'] == [(0, 0), (1, 0)]
    assert len(table_pages['geometry_calls']) == 2
    for local, observation in enumerate(stored_tables(produced)):
        proposal = observation['proposal']
        fields = proposal['rows'][0]['fields']
        assert proposal['local_page_zero_based'] == local and proposal['global_original_page'] is None
        assert proposal['financial_adoption'] is proposal['calculation_eligible'] is False
        assert fields['quantity']['value'] == 2 and fields['quantity']['printed_decimal'] == '2'
        assert fields['amount.total']['value'] == 300 and fields['amount.total']['printed_decimal'] == '300'
        unknown = fields['unit_price.total']
        assert unknown['state'] == 'unknown' and unknown['value'] is unknown['printed_decimal'] is None
        assert unknown['reason'] == 'printed_dash' and unknown['raw_quote'] == '—'
        assert unknown['source_word_ids'] and len(unknown['label_path']) == 2
        assert unknown['label_path'][0]['raw_quote'] == 'Стоимость за ед., с учетом НДС (руб.)'
        assert unknown['label_path'][1]['raw_quote'] == 'ВСЕГО'
        words = {w['id']: w for w in stored_quotes(produced)[local]['words']}
        assert [words[wid]['text'] for wid in unknown['source_word_ids']] == ['—']
        assert all(wid.startswith('p:'+str(local)+':') for wid in unknown['source_word_ids'])
    produced, old, ready = _cards_from_produced(produced)
    assert old['scan_table_observations'] == [] and len(ready['scan_table_observations']) == 2
    return produced, old, ready


def _code_binding():
    def git(value):
        return subprocess.check_output(['/usr/bin/git', 'rev-parse', value], cwd=ROOT,
            env={'PATH': os.defpath, 'LANG': 'C.UTF-8'}, text=True, timeout=5).strip()
    files = {
        'artifact_test_sha256': Path(__file__),
        'native_fixture_sha256': ROOT/'tests/test_contract_native_scan_producer.py',
        'table_fixture_sha256': ROOT/'tests/test_contract_scan_table_producer.py',
        'role_fixture_sha256': ROOT/'tests/test_scan_table_role_proposals.py',
        'page_module_sha256': ROOT/'developaid_monitor_page.py',
    }
    return dict(source_head=git('HEAD'), source_tree=git('HEAD^{tree}'),
                **{name: _sha(path.read_bytes()) for name, path in files.items()},
                public_text_fixture_sha256=_sha(json.dumps(PUBLIC_TEXTS, ensure_ascii=False).encode()))


def _manifest(binding, width, words, screenshots, passed, scenario='quote_only'):
    """Construct from explicit scalars; never accept a card/profile/exception dict."""
    assert set(binding) == {'source_head', 'source_tree', 'artifact_test_sha256',
        'native_fixture_sha256', 'table_fixture_sha256', 'role_fixture_sha256',
        'page_module_sha256', 'public_text_fixture_sha256'}
    assert all(type(value) is str and re.fullmatch(
        r'[a-f0-9]{40}|[a-f0-9]{64}' if name in {'source_head', 'source_tree'} else r'[a-f0-9]{64}', value)
        for name, value in binding.items())
    assert type(width) is int and width in VIEWPORTS and type(words) is int and 0 < words <= 20000
    assert type(passed) is bool
    assert scenario in ('quote_only', 'typed_fields')
    phases = (('before', 'first-line', 'last-line') if scenario == 'quote_only'
              else ('typed-quantity', 'typed-panel', 'typed-unknown-source'))
    allowed = {f'public-synthetic-scan-{width}-{phase}.png'
               for phase in phases}
    assert isinstance(screenshots, list) and len(screenshots) <= 3
    assert len(set(screenshots)) == len(screenshots) and set(screenshots) <= allowed
    result = dict(schema='public-synthetic-scan-ui-v2', fixture='PUBLIC_OWNED_SYNTHETIC_ONLY',
        scenario=scenario,
        **binding, viewport=dict(width=width, height=950),
        coverage=dict(source_pages=2, observed_pages=2, complete=True, words=words),
        checks=dict(status='assertions_passed' if passed else 'incomplete',
            unchanged_header=True, financial_available=False, financial_adoption=False,
            source_review_only=True), screenshots=list(screenshots))
    if scenario == 'typed_fields':
        result['typed_checks'] = dict(quantity='2', amount_total='300', unknown_role='unit_price.total',
            unknown_value='—', unknown_reason='printed_dash', source_pages=[1, 2],
            source_detail_checks_complete=passed)
    return result


def _artifact_path(filename):
    allowed = {f'public-synthetic-scan-{width}-{phase}.png'
               for width in VIEWPORTS for phase in ('before', 'first-line', 'last-line',
                   'typed-quantity', 'typed-panel', 'typed-unknown-source')}
    allowed |= {f'public-synthetic-scan-{width}-{kind}manifest.json'
                for width in VIEWPORTS for kind in ('', 'typed-')}
    assert filename in allowed
    for folder in (OUTPUT.parent, OUTPUT):
        folder.mkdir(exist_ok=True)
        assert not folder.is_symlink() and folder.is_dir()
    path = OUTPUT/filename
    assert not path.is_symlink()
    if path.exists():
        assert path.is_file() and path.stat().st_nlink == 1
    return path


def _readable_line(line):
    """Visible text must fit the viewport AND every clipping/scroll ancestor."""
    from playwright.sync_api import expect
    line.scroll_into_view_if_needed()
    expect(line).to_be_visible()
    geometry = line.evaluate('''element=>{
        const limit={left:0,right:innerWidth,top:0,bottom:innerHeight};
        for(let node=element.parentElement;node;node=node.parentElement){
            const s=getComputedStyle(node),r=node.getBoundingClientRect();
            if(/^(auto|scroll|hidden|clip)$/.test(s.overflowX)){
                limit.left=Math.max(limit.left,r.left+node.clientLeft);
                limit.right=Math.min(limit.right,r.left+node.clientLeft+node.clientWidth);}
            if(/^(auto|scroll|hidden|clip)$/.test(s.overflowY)){
                limit.top=Math.max(limit.top,r.top+node.clientTop);
                limit.bottom=Math.min(limit.bottom,r.top+node.clientTop+node.clientHeight);}
            // A modal lives in the top layer; its DOM ancestors behind it do
            // not clip it. Still check the modal and every scroll box inside.
            if(node.matches('dialog:modal'))break;
        }
        // Native closed details may retain layout rectangles for hidden text.
        // Measure each visible text node; expanded source paragraphs stay covered.
        const walker=document.createTreeWalker(element,NodeFilter.SHOW_TEXT),rects=[];
        let text;while(text=walker.nextNode()){
            if(!text.textContent.trim())continue;let hidden=false;
            for(let node=text.parentElement;node&&node!==element.parentElement;node=node.parentElement){
                if(node.matches('details:not([open])')&&!node.querySelector(':scope > summary')?.contains(text)){
                    hidden=true;break;}}
            if(hidden)continue;const range=document.createRange();range.selectNodeContents(text);
            rects.push(...[...range.getClientRects()].filter(r=>r.width&&r.height)
                .map(r=>({left:r.left,right:r.right,top:r.top,bottom:r.bottom})));}
        return {limit,font:parseFloat(getComputedStyle(element).fontSize),rects};
    }''')
    assert geometry['font'] >= 12 and geometry['rects']
    bound = geometry['limit']
    assert all(bound['left']-1 <= r['left'] < r['right'] <= bound['right']+1
               and bound['top']-1 <= r['top'] < r['bottom'] <= bound['bottom']+1
               for r in geometry['rects']), json.dumps(geometry)


def test_public_scan_fixture_is_two_page_source_review_only(native_pages):
    produced, _, _ = _fixture_cards(native_pages)
    quotes = stored_quotes(produced)
    assert quotes[0]['lines'][0]['recognized_text'] == FIRST_LINE
    assert quotes[-1]['lines'][-1]['recognized_text'] == LAST_LINE
    ids = [word['id'] for quote in quotes for word in quote['words']]
    assert len(ids) == len(set(ids)) and any(w.startswith('p:1:') for w in ids)


def test_public_typed_scan_fixture_uses_ordinary_roles_and_keeps_printed_dash_unknown(table_pages, monkeypatch):
    produced, _, ready = _typed_fixture_cards(table_pages, monkeypatch)
    assert len(ready['scan_table_observations']) == 2
    assert produced['scan']['confirmed_at'] is None and produced['estimates'] == []


def test_public_scan_manifest_has_only_fixed_public_scalars_and_hashes():
    binding = dict(source_head='a'*40, source_tree='b'*40, artifact_test_sha256='c'*64,
        native_fixture_sha256='d'*64, table_fixture_sha256='1'*64, role_fixture_sha256='2'*64,
        page_module_sha256='e'*64, public_text_fixture_sha256='f'*64)
    manifest = _manifest(binding, 390, 200, ['public-synthetic-scan-390-before.png'], False)
    raw = json.dumps(manifest, ensure_ascii=False)
    assert len(raw.encode()) < 4096
    assert not any(marker in raw for marker in ('/workspace', '/tmp/', 'http', 'key', 'session',
        'ticket', 'environment', 'documents', 'scan_source_quotes', 'profile', 'confidence'))
    for defect in ({**binding, 'full_dto': {}}, {**binding, 'source_head': '/private/path'}):
        with pytest.raises(AssertionError):
            _manifest(defect, 390, 200, [], False)
    with pytest.raises(AssertionError):
        _manifest(binding, 390, 200, ['../private.png'], False)
    typed = _manifest(binding, 1440, 44, ['public-synthetic-scan-1440-typed-panel.png'],
                      True, 'typed_fields')
    assert typed['typed_checks']['unknown_reason'] == 'printed_dash'
    assert typed['typed_checks']['source_pages'] == [1, 2]
    assert len(json.dumps(typed).encode()) < 4096


def test_public_scan_ci_uses_the_required_browser_gate_without_launching(monkeypatch):
    from tests import browser
    monkeypatch.setenv('REQUIRE_BROWSER', '1')
    monkeypatch.setattr(browser, 'chromium_path', lambda: None)
    with pytest.raises(pytest.fail.Exception, match='объявлен обязательным'):
        browser.chromium_or_skip()


@pytest.mark.parametrize('scenario', ['quote_only', 'typed_fields'])
@pytest.mark.parametrize('width', VIEWPORTS)
def test_public_synthetic_scan_normal_page_ci_artifacts(native_pages, width, scenario, request, monkeypatch):
    from tests.browser import chromium_or_skip
    chrome = chromium_or_skip()  # REQUIRE_BROWSER makes absence a failure in normal CI.
    from playwright.sync_api import sync_playwright, expect
    from tests.test_monitor_cumulative_controls import Responses, KEY, CONTRACT
    from tests.contract_card_transport_fixture import CardProtocolFixture, partial_display_card
    from developaid_monitor_page import MONITOR_PAGE
    import management_contour
    import plato_question

    produced, old, ready = (_fixture_cards(native_pages) if scenario == 'quote_only'
        else _typed_fixture_cards(request.getfixturevalue('table_pages'), monkeypatch))
    words = {w['id'] for quote in stored_quotes(produced) for w in quote['words']}
    binding, screenshots, passed = _code_binding(), [], False
    manifest_kind = '' if scenario == 'quote_only' else 'typed-'
    manifest_path = _artifact_path(f'public-synthetic-scan-{width}-{manifest_kind}manifest.json')
    html = (MONITOR_PAGE.replace('__DEVELOPAID_CONTOUR_STYLE__', management_contour.STYLE)
        .replace(management_contour.PLACEHOLDER, management_contour.markup('/monitor'))
        .replace(plato_question.PLACEHOLDER, plato_question.SCRIPT))
    responses, errors = Responses(), []
    state = dict(ready=False, calls=[], jobs={})
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=str(chrome), headless=True, args=['--no-sandbox'])
            try:
                context = browser.new_context(viewport=dict(width=width, height=950),
                    service_workers='block', accept_downloads=False)
                def closed_origin(route):
                    url = urlsplit(route.request.url)
                    if (url.scheme, url.netloc) != ('https', 'scan-synthetic.invalid') or url.query:
                        return route.abort('blockedbyclient')
                    if route.request.method == 'GET' and url.path == '/monitor':
                        return route.fulfill(content_type='text/html', body=html)
                    if route.request.method == 'POST' and url.path.startswith('/monitor/'):
                        return responses(route)
                    return route.abort('blockedbyclient')
                context.route('**/*', closed_origin)
                if hasattr(context, 'route_web_socket'):
                    context.route_web_socket('**/*', lambda ws: ws.close())
                page = context.new_page()
                page.set_default_timeout(5000)
                page.add_init_script('localStorage.setItem("plato_projects_key",'+json.dumps(KEY)+');'
                    'localStorage.setItem("monitor_project","Учебный проект");')
                page.card_protocol_fixture = CardProtocolFixture(page)
                def documents(route):
                    value = ready if state['ready'] else old
                    return route.fulfill(json=partial_display_card(value, expected_contract_id=CONTRACT))
                def prepare(route):
                    request = route.request.post_data_json
                    assert request['raw_id'] == 'd'*64 and request['document_sha256'] == produced['sha256']
                    assert request['retry_scan_body'] is False
                    assert not {'header', 'values', 'choices', 'source_policy', 'price', 'contract'} & request.keys()
                    state['calls'].append(request)
                    if request['expected_guard']:
                        assert request['expected_guard'] == 'e'*64
                        state['ready'] = True
                        result = dict(guard='f'*64, remaining=0, processed=1, done=True)
                    else:
                        result = dict(guard='e'*64, remaining=1, processed=0, done=False)
                    state['jobs'][request['ticket']] = result
                    return route.fulfill(status=202, json=dict(ticket=request['ticket'], pending=True))
                def poll(route):
                    result = state['jobs'].get(route.request.post_data_json.get('ticket'))
                    return (route.fulfill(json=dict(ok=True, pending=False, parse_refresh=result))
                            if result else responses(route))
                page.route('**/monitor/contracts/documents', documents)
                page.route('**/monitor/contracts/parse-refresh', prepare)
                page.route('**/monitor/contracts/result', poll)
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(ORIGIN+'/monitor')
                expect(page.locator('#privateArea')).to_be_visible()
                page.locator('#contractsTab').click()
                page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
                page.locator('#contractDocumentList > summary').click()
                doc = page.locator('[data-document-sha="'+produced['sha256']+'"]')
                doc.locator(':scope > summary').click()
                button = doc.locator('[data-scan-body-refresh]')
                expect(button).to_have_text('Прочитать текст скана')
                expect(doc.locator('[data-scan-field=contract_number]')).to_have_value((produced['contract'] or {}).get('number') or '')
                expect(doc.locator('[data-scan-field=contract_date]')).to_have_value((produced['contract'] or {}).get('date') or '')
                expect(doc.locator('[data-document-confirm]')).to_have_text('Всё верно, подтвердить')
                if scenario == 'quote_only':
                    before = f'public-synthetic-scan-{width}-before.png'
                    page.locator('#contractDialog').screenshot(path=str(_artifact_path(before)))
                    screenshots.append(before)
                button.click()
                expect(doc.locator('.contract-scan-body-status')).to_contain_text('Текст получен на 2 из 2 страниц файла.')
                expect(doc.locator('.contract-scan-body-status')).not_to_contain_text('Для остальных страниц')
                if scenario == 'quote_only':
                    expect(doc.locator('.contract-scan-body-status')).to_contain_text('Поля таблицы получены не полностью')
                assert len(state['calls']) == 2
                expect(doc.locator('[data-scan-field=contract_number]')).to_have_value((produced['contract'] or {}).get('number') or '')
                expect(doc.locator('[data-scan-field=contract_date]')).to_have_value((produced['contract'] or {}).get('date') or '')
                expect(doc.locator('[data-document-confirm]')).to_have_text('Всё верно, подтвердить')
                assert page.evaluate('contractGprExport.available===false && contractDocumentsState.comparisonExport.available===false')
                assert page.evaluate("['gpr','rds'].every(k=>{const x=contractDocumentsState.sourceReviewExport[k];return x.available===true&&x.mode==='source_review'&&x.financial_available===false})")
                expect(page.locator('#contractGprDownload')).to_be_enabled()
                quote_parts = doc.locator('.contract-document-level').filter(has=page.locator('[data-scan-source-quotes]'))
                expect(quote_parts).to_have_count(2)
                for part in quote_parts.all():
                    if part.get_attribute('open') is None:
                        part.locator(':scope > summary').click()
                quotes = doc.locator('[data-scan-source-quotes]')
                expect(quotes).to_have_count(2)
                for quote in quotes.all():
                    expect(quote.locator(':scope > .contract-warning')).to_contain_text('В расчёт не включён.')
                assert set(quotes.locator('[data-scan-word-id]').evaluate_all('es=>es.map(e=>e.dataset.scanWordId)')) == words
                assert quotes.locator('[data-scan-word-id]').count() == len(words)
                if scenario == 'quote_only':
                    for phase, line, text in (
                        ('first-line', quotes.first.locator('.contract-scan-quoted-line').first, FIRST_LINE),
                        ('last-line', quotes.last.locator('.contract-scan-quoted-line').last, LAST_LINE)):
                        expect(line).to_have_text(text)
                        _readable_line(line)
                        name = f'public-synthetic-scan-{width}-{phase}.png'
                        page.locator('#contractDialog').screenshot(path=str(_artifact_path(name)))
                        screenshots.append(name)
                else:
                    for part in quote_parts.all():
                        part.locator(':scope > summary').click()
                    _typed_panel_checks(page, doc, produced, width, screenshots)
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth+1')
                assert not errors
                passed = True
            finally:
                browser.close()
    finally:
        manifest_path.write_text(json.dumps(_manifest(binding, width, len(words), screenshots, passed, scenario),
            ensure_ascii=False, indent=2), encoding='utf-8')


def _typed_panel_checks(page, doc, produced, width, screenshots):
    from playwright.sync_api import expect
    parts = doc.locator('.contract-document-level').filter(has=page.locator('[data-scan-table-proposal]'))
    expect(parts).to_have_count(2)
    for local, part in enumerate(parts.all()):
        expect(part.locator(':scope > summary')).to_contain_text('Предложение полей таблицы скана')
        if part.get_attribute('open') is None:
            part.locator(':scope > summary').click()
        panel = part.locator('[data-scan-table-proposal=pending]')
        expect(panel.locator(':scope > p').nth(1)).to_contain_text('Страница файла: '+str(local+1)+'.')
        expect(panel.locator(':scope > .contract-warning')).to_contain_text('В расчёт не включено.')
        row = panel.locator('tbody tr').first
        fields = stored_tables(produced)[local]['proposal']['rows'][0]['fields']
        for label, role, text, phase in (('Количество', 'quantity', '2', 'typed-quantity'),
                                         ('Сумма: всего', 'amount.total', '300', 'typed-panel')):
            cell = row.locator('td[data-label="'+label+'"]')
            assert cell.evaluate('e=>[...e.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE).map(n=>n.textContent).join("")') == text
            _readable_line(cell)
            source = cell.locator(':scope > details')
            source.locator(':scope > summary').click()
            expect(source).to_contain_text('Исходный текст: '+text)
            expect(source).to_contain_text('Подпись графы: '+' → '.join(a['raw_quote'] for a in fields[role]['label_path']))
            expect(source).to_contain_text('Слова источника: '+', '.join(fields[role]['source_word_ids']))
            for line in source.locator(':scope > p').all():
                _readable_line(line)
            if local == 0:
                name = f'public-synthetic-scan-{width}-{phase}.png'
                page.locator('#contractDialog').screenshot(path=str(_artifact_path(name)))
                screenshots.append(name)
            source.locator(':scope > summary').click()
        unknown = row.locator('td[data-label="Цена: всего"]')
        assert unknown.evaluate('e=>e.firstChild.textContent') == '—'
        detail = unknown.locator(':scope > details')
        detail.locator(':scope > summary').click()
        evidence = fields['unit_price.total']
        expect(detail).to_contain_text('Исходный текст: —')
        expect(detail).to_contain_text('Подпись графы: '+' → '.join(a['raw_quote'] for a in evidence['label_path']))
        expect(detail).to_contain_text('Слова источника: '+', '.join(evidence['source_word_ids']))
        for line in detail.locator(':scope > p').all():
            _readable_line(line)
        if local == 0:
            name = f'public-synthetic-scan-{width}-typed-unknown-source.png'
            page.locator('#contractDialog').screenshot(path=str(_artifact_path(name)))
            screenshots.append(name)
