"""Unknown floor scope stays visible alongside an otherwise unique link."""
import copy
import json

import pytest

from developaid_monitor_page import MONITOR_PAGE
from tests import page_blocks

DIAGNOSTIC = ('В одном документе этажи не указаны. Совпадение полного состава этажей '
              'не подтверждено. <img src=x onerror="window.untrustedRan=true">')


def links_fixture():
    position = {'index': 0, 'key': 'synthetic', 'number': '1.1', 'name': 'Монтаж',
                'unit': 'м²', 'amount': 100, 'section': 'Корпус 1',
                'scope_diagnostic': DIAGNOSTIC, 'assumption': '',
                'lines': [{'code': '1.1', 'name': 'Монтаж', 'start': '2026-03-01',
                           'finish': '2026-03-09', 'share': 1}]}
    return {'positions': [{**copy.deepcopy(position), 'status': 'proposed'},
                          {**copy.deepcopy(position), 'index': 1, 'key': 'synthetic2',
                           'number': '1.2', 'status': 'confirmed', 'chosen': True}],
            'lines_without_positions': []}


def test_native_link_renderer_keeps_unknown_scope_text_and_escapes_it():
    data = links_fixture()
    output = page_blocks.run_json(
        'const data=' + json.dumps(data) + ';const before=JSON.stringify(data);',
        'console.log(JSON.stringify({html:contractLinksHtml(data,"b".repeat(64),0),'
        'unchanged:before===JSON.stringify(data)}))', page=MONITOR_PAGE)
    assert output['unchanged']
    assert output['html'].count('contract-scope-diagnostic') == 2
    assert 'Совпадение полного состава этажей не подтверждено.' in output['html']
    assert '&lt;img' in output['html'] and '<img' not in output['html']
    assert 'Предложенные связи' in output['html'] and 'Подтверждённые связи' in output['html']


@pytest.mark.parametrize('width', [390, 1440])
def test_scope_diagnostic_is_visible_in_real_proposed_and_confirmed_link_groups(width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT

    with browser_page(width) as (browser, _, errors):
        browser.locator('#contractsTab').click()
        browser.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        expect(browser.locator('#contractDocumentsMsg')).to_contain_text(
            'Документы этого договора ещё не загружены.')
        browser.evaluate('''data => {
            document.getElementById('contractCardSummary').innerHTML =
                contractLinksHtml(data, 'b'.repeat(64), 0);
        }''', links_fixture())
        for state in ('proposed', 'confirmed'):
            group = browser.locator('.contract-links-' + state)
            group.locator('summary').click()
            note = group.locator('.contract-scope-diagnostic')
            expect(note).to_have_text(DIAGNOSTIC)
            expect(note).to_be_visible()
            expect(group.locator('img')).to_have_count(0)
        assert not browser.evaluate('Boolean(window.untrustedRan)')
        assert not errors
