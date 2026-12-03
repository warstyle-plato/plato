"""На телефоне таблицы карточки договора становятся карточками: у каждой графы видна её подпись.

Шапка таблицы на узком экране спрятана, поэтому подпись графы — это `data-label` ячейки,
выведенный через `td::before`. Проверяется отрисованная карточка с расчётом, графиком, связями,
планом, фактом и отклонением, собранная настоящим разбором документов.
"""
from __future__ import annotations

import pytest

import developaid_contract_fact as fact
from tests.test_contract_card_confirms_and_chooses_links import CONTRACT
from tests.test_contract_fact_prices_ks_by_the_edition import REGISTER_ROW, card  # noqa: F401

UNLABELLED = '''() => [...document.querySelectorAll('#contractsDetails .contract-detail table.contract-table')]
    .flatMap(table => [...table.tBodies].flatMap(body => [...body.rows]))
    .flatMap(row => [...row.cells])
    .filter(cell => cell.offsetParent && cell.colSpan === 1 && cell.textContent.trim())
    .filter(cell => !getComputedStyle(cell, '::before').content.replace(/^none$|^normal$|^""$/, ''))
    .map(cell => cell.closest('details').querySelector('summary').textContent + ': ' + cell.textContent.trim().slice(0, 40))'''


def _open_every_table(page):
    page.evaluate("document.querySelectorAll('#contractsDetails details').forEach(d => d.open = true)")


@pytest.mark.parametrize("width", [390, 1440])
def test_every_cell_of_the_card_tables_names_its_column_on_the_phone(card, width):  # noqa: F811
    from playwright.sync_api import expect

    from test_monitor_cumulative_controls import browser_page
    from tests.test_contract_card_confirms_and_chooses_links import _serve
    with browser_page(width) as (page, _, errors):
        _serve(page, [], cut="2026-02-04", acts=fact.acts(REGISTER_ROW))
        page.locator("#contractsTab").click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractExecution > summary').click()
        expect(page.locator("#contractComparison[aria-busy=\"false\"]")).to_be_visible()
        _open_every_table(page)
        tables = page.locator("#contractsDetails .contract-detail table.contract-table")
        assert tables.count() >= 3, "исходный расчёт, график и связи остаются доступны; план/факт объединены"
        expect(page.locator(".contract-comparison")).to_have_count(1)
        if width == 390:
            assert page.evaluate(UNLABELLED) == []
            head = tables.first.locator("thead")
            assert head.evaluate("e => getComputedStyle(e).display") == "none"
        else:
            # На широком экране подписи не дублируют видимую шапку.
            assert tables.first.locator("thead").is_visible()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert errors == []


def test_a_broken_connection_during_upload_says_the_file_may_be_kept(card):  # noqa: F811
    from playwright.sync_api import expect

    from test_monitor_cumulative_controls import browser_page
    from tests.test_contract_card_confirms_and_chooses_links import _serve
    with browser_page(1440) as (page, _, errors):
        _serve(page, [], cut="2026-02-04")
        admissions = []
        def interrupted(route):
            admissions.append(route.request.post_data_json)
            route.abort()
        page.route("**/monitor/contracts/document-upload", interrupted)
        page.locator("#contractsTab").click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractExecution > summary').click()
        expect(page.locator("#contractComparison[aria-busy=\"false\"]")).to_be_visible()
        page.locator("#contractDocumentFile").set_input_files(
            {"name": "ДС5.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.7 synthetic"})
        page.locator("#contractDocumentUpload").click()
        message = page.locator("#contractDocumentsMsg")
        expect(message).to_contain_text("Изменение могло сохраниться. Не отправляйте его повторно.")
        expect(message).to_contain_text("Связь прервалась.")
        expect(message.get_by_role('button', name='Получить результат', exact=True)).to_be_visible()
        expect(message.get_by_role('button', name='Открыть карточку заново', exact=True)).to_be_visible()
        expect(page.locator("#contractDocumentUpload")).to_be_enabled()
        assert len(admissions) == 1
        ticket = admissions[0]['ticket']
        assert page.evaluate('contractDocumentTransfer.ticket') == ticket
        assert page.locator('#contractDocumentFile').evaluate('input=>input.files[0].name') == 'ДС5.pdf'
        page.locator("#contractDocumentUpload").click()
        expect(message).to_contain_text("Получите результат предыдущего действия")
        assert len(admissions) == 1  # An uncertain upload is never admitted twice.
        assert page.evaluate('contractDocumentTransfer.ticket') == ticket
        assert page.locator('#contractDocumentFile').evaluate('input=>input.files[0].name') == 'ДС5.pdf'
        result_reads = []
        def unavailable_result(route):
            result_reads.append((route.request.url, route.request.post_data_json))
            route.fulfill(status=404, json={'detail':'Сборка не найдена.'},
                          headers={'cache-control':'private, no-store'})
        page.card_protocol_fixture.original_route('**/monitor/contracts/card-v1/result-part', unavailable_result)
        message.get_by_role('button', name='Получить результат', exact=True).click()
        page.wait_for_function('contractDocumentTransfer?.busy===false')
        assert len(result_reads) == 1 and result_reads[0][0].endswith('/monitor/contracts/card-v1/result-part')
        assert result_reads[0][1]['ticket'] == ticket and result_reads[0][1]['offset'] == 0
        assert len(admissions) == 1 and page.evaluate('contractDocumentTransfer.ticket') == ticket
        assert page.locator('#contractDocumentFile').evaluate('input=>input.files[0].name') == 'ДС5.pdf'
        expect(message.get_by_role('button', name='Открыть карточку заново', exact=True)).to_be_visible()
        assert not errors


def test_a_file_that_is_no_pdf_is_refused_with_what_to_do(card):  # noqa: F811
    import developaid_contract_files as files
    from tests.test_contract_card_confirms_and_chooses_links import PROJECT, ROW
    with pytest.raises(files.ContractFilesProblem, match="Сохраните документ в PDF заново.*загрузите ещё раз"):
        files.store(PROJECT, ROW, "ДС.pdf", b"not a pdf")
    with pytest.raises(files.ContractFilesProblem, match="Сохраните документ в PDF заново.*загрузите ещё раз"):
        files.store(PROJECT, ROW, "ДС.pdf", b"%PDF-1.7 broken")
