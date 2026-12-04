"""Readonly destination labels come only from the current raw contract roster."""
import pytest


@pytest.mark.parametrize('width', [390, 1440])
def test_current_raw_candidate_labels_are_escaped_bounded_and_request_free(width, tmp_path):
    from playwright.sync_api import expect
    from test_monitor_cumulative_controls import browser_page

    ids = [str(i) * 64 for i in range(1, 7)]
    raw = [{'id': value, 'contractor': 'Исходный подрядчик ' + str(i),
            'contract': 'Д-' + str(i), 'contract_date': '2026-02-01',
            'source_date': '2026-11-01'} for i, value in enumerate(ids, 1)]
    raw[0]['contractor'] = '<img src=x onerror="window.candidateInjected=true">'
    raw[1]['contract'] = 'Н' * 150  # Must wrap rather than widening the mobile viewport.
    unknown = 'f' * 64
    ambiguous = {'state': 'ambiguous', 'candidate_ids': ids, 'candidate_ids_count': 9,
                 'relevance_ids': ids, 'relevance_ids_count': 9,
                 'excluded_ids': ids, 'excluded_ids_count': 9, 'reason': 'Неоднозначный договор.'}
    conflict = {'state': 'conflict', 'candidate_ids': [], 'candidate_ids_count': 0,
                'relevance_ids': [ids[0], unknown], 'relevance_ids_count': 2,
                'excluded_ids': [ids[0], unknown], 'excluded_ids_count': 2,
                'reason': 'Реквизиты противоречат договору.'}
    value = {'advance': {'payment_candidates': [
        {'amount': 100, 'purpose': 'Аванс', 'match': ambiguous,
         'source': {'filename': 'synthetic.xlsx', 'sheet': 'Реестр платежей', 'row': 10}},
        {'amount': 55, 'purpose': 'Оплата', 'match': conflict,
         'source': {'filename': 'synthetic.xlsx', 'sheet': 'Реестр платежей', 'row': 11}}]}}
    with browser_page(width) as (page, _, errors):
        requests = []
        page.on('request', lambda request: requests.append((request.method, request.url)))
        page.evaluate("a=>{contractRegister={cut:'2026-11-18',rows:[{id:a.raw[0].id,contractor:'НЕ ТА АКТИВНАЯ ПОДПИСЬ',contract:'WRONG'}],raw_source_rows:a.raw};const box=document.createElement('div');box.id='candidate-refs-proof';box.innerHTML=contractPaymentSourcesHtml(a.value);document.body.appendChild(box)}", {'raw': raw, 'value': value})
        host = page.locator('#candidate-refs-proof')
        groups = host.locator('.contract-payment-candidate-refs')
        expect(groups).to_have_count(2)
        expect(groups.nth(0)).to_contain_text('Возможные договоры')
        expect(groups.nth(0).locator('li')).to_have_count(5)
        expect(groups.nth(0)).to_contain_text('Ещё договоров: 4')  # Corresponding9, not 9+9+9.
        expect(groups.nth(0)).to_contain_text('Исходный подрядчик 3 · Д-3 · от 01.02.2026')
        expect(groups.nth(0)).to_contain_text('источник от 01.11.2026')
        expect(host).not_to_contain_text('НЕ ТА АКТИВНАЯ ПОДПИСЬ')
        expect(groups.nth(1)).to_contain_text('Договоры для проверки реквизитов')
        expect(groups.nth(1)).to_contain_text('Карточка не найдена в текущем реестре')
        expect(groups.nth(1).locator('li')).to_have_count(2)
        expect(groups.nth(1)).not_to_contain_text('Ещё договоров')
        expect(host).to_contain_text('F10, J10')
        assert host.locator('img,button,a').count() == 0
        assert page.evaluate('window.candidateInjected!==true')
        host.scroll_into_view_if_needed()
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not [x for x in requests if x[0] == 'POST']
        host.screenshot(path=str(tmp_path / f'candidate-human-refs-{width}.png'))
        # A fresh render must use the new current roster, never cached labels.
        page.evaluate("a=>{contractRegister={cut:'2026-11-18',rows:[],raw_rows:[{id:a.id,contractor:'Новое текущее имя',contract:'НОВЫЙ-1',contract_date:null}]};$('candidate-refs-proof').innerHTML=contractPaymentSourcesHtml(a.value)}", {'id': ids[0], 'value': value})
        expect(host).to_contain_text('Новое текущее имя · НОВЫЙ-1 · дата договора не установлена')
        expect(host).not_to_contain_text('Исходный подрядчик 3')
        assert not errors and not [x for x in requests if x[0] == 'POST']
