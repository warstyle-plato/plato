"""Pending reader evidence is visible without becoming an active estimate.

OWNED display-only response; no source files, producer, adoption or price writes.
"""
from __future__ import annotations

import copy

import pytest
from playwright.sync_api import expect

from tests.contract_card_transport_fixture import partial_display_card
from test_monitor_cumulative_controls import CONTRACT, browser_page


SHA = "a" * 64


def estimate(name, total):
    return {"pages": [27], "positions": [{
        "number": "1.1", "name": name, "unit": "шт", "quantity": 0,
        "unit_price": {"material": 0, "work": total, "total": None},
        "amount": {"material": 0, "work": total, "total": total},
    }], "structure": [{"before_position": 0, "number": "1", "name": "Группа"}],
        "totals": [{"label": "ИТОГО", "material": 0, "work": total,
                    "amount": total, "checked": True}], "warnings": []}


def pending():
    value = {"state": "pending", "reader_version": 1,
            "source": {"sha256": SHA, "filename": '<img src=x onerror="window.pendingRan=1">.pdf'},
            "position_count": 2, "group_count": 2,
            "estimates": [estimate('<img src=x onerror="window.pendingRan=2">', 17),
                          estimate("Другая распознанная РДС", 23)],
            "warnings": ["Проверить источник"], "financial_adoption": False,
            "excluded_from_active_calculation": True}
    value["estimates"][0]["structure"].append({"before_position": None,
        "number": "9", "name": "Исходная строка", "unit": "шт", "quantity": 0,
        "source_only_unknown": True, "unknown_reason": "Цена не указана"})
    value["estimates"][0]["source_notes"] = [{"page": 27,
        "quote": '<img src=x onerror="window.pendingRan=3"> НДС: исходная строка'}]
    return value


@pytest.mark.parametrize("width", [390, 1440])
def test_pending_source_rows_and_printed_totals_remain_separate_and_readonly(width):
    active = estimate("Прежняя действующая позиция", 5)
    document = {"sha256": SHA, "filename": "Документ.pdf", "title": "Документ",
                "uploaded_at": "2026-01-02T09:00:00Z", "pages": 60,
                "estimates": [active], "warnings": [
                    'Стр. 27: в расчёте договорной стоимости не распознаны графы.',
                    'В договоре упомянут расчёт договорной стоимости, но таблица не найдена.',
                    'Продолжительность ГПР — 79 дней; основание начала не подтверждено.'
                ], "schedule": None}
    discovery, calls = pending(), []
    another_source = {**copy.deepcopy(discovery), "source": {"sha256": "b" * 64,
        "filename": "НЕ ТОТ ИСТОЧНИК.pdf"}}
    before = copy.deepcopy((document, discovery))
    with browser_page(width) as (page, _, errors):
        def reply(route):
            calls.append(route.request.url.rsplit("/", 1)[-1])
            assert calls[-1] == "documents"
            route.fulfill(json=partial_display_card({"ok": True,
                "documents": [document], "estimate_discoveries": [discovery, another_source]},
                expected_contract_id=CONTRACT))
        page.route("**/monitor/contracts/document*", reply)
        page.locator("#contractsTab").click()
        page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
        page.locator('#contractComparison[aria-busy="false"]').wait_for(state="attached")
        page.locator("#contractExecution > summary").click()
        page.locator("#contractDocumentList > summary").click()
        doc = page.locator(f'#contractDocuments [data-document-sha="{SHA}"]')
        doc.locator(":scope > summary").click()
        doc.locator(":scope > .contract-document-level > summary").filter(
            has_text="Новый разбор РДС").click()
        panel = doc.locator('[data-rds-discovery="pending"]')
        expect(panel).to_be_visible()
        expect(panel).to_contain_text("ожидает проверки источника")
        expect(panel).to_contain_text("В действующий расчёт эти данные не включены")
        expect(panel.locator('[data-rds-discovery-row="position"]')).to_have_count(2)
        expect(panel.locator('[data-rds-discovery-row="heading"]')).to_have_count(2)
        unknown = panel.locator('[data-rds-discovery-row="source-only-unknown"]')
        expect(unknown).to_contain_text("Порядок этой записи в источнике не определён")
        expect(unknown.locator("td").nth(3)).to_have_text("0")
        assert unknown.locator("td").all_text_contents()[4:] == ["—"] * 6
        first = panel.locator('[data-rds-discovery-row="position"]').first
        expect(first.locator("td").nth(3)).to_have_text("0")
        expect(first.locator("td").nth(4)).to_have_text("0 ₽")
        expect(first.locator("td").nth(6)).to_have_text("—")
        expect(panel.locator(".contract-rds-discovery-total").nth(0)).to_contain_text("всего 17 ₽")
        expect(panel.locator(".contract-rds-discovery-total").nth(1)).to_contain_text("всего 23 ₽")
        assert "40 ₽" not in panel.inner_text()
        assert "НЕ ТОТ ИСТОЧНИК" not in doc.inner_text()
        assert panel.locator("button, input, select, form, a, img").count() == 0
        expect(panel.locator('.contract-rds-discovery-note')).to_contain_text('НДС: исходная строка')
        expect(panel.locator('.contract-rds-discovery-note')).to_contain_text('стр. 27')
        doc.locator(':scope > .contract-document-level > summary').filter(
            has_text='Условия и реквизиты').click()
        previous = doc.locator('[data-rds-previous-reading="true"]')
        expect(previous.locator(':scope > summary')).to_be_visible()
        expect(previous).to_contain_text('не распознаны графы')
        conditions = previous.locator('..')
        expect(conditions.locator(':scope > ul.contract-warning')).to_contain_text('79 дней')
        assert 'не распознаны графы' not in conditions.locator(':scope > ul.contract-warning').inner_text()
        expect(panel).to_contain_text('<img src=x onerror="window.pendingRan=2">')
        assert page.evaluate("window.pendingRan") is None
        assert page.evaluate("contractDocumentsState.list[0].estimates[0].positions[0].name") == active["positions"][0]["name"]
        # A caller cannot turn an accepted/financial/unspecified item into pending UI.
        for delta in ({"state": "accepted"}, {"financial_adoption": True},
                      {"excluded_from_active_calculation": None}):
            assert page.evaluate("x=>contractEstimateDiscoveryHtml(x)", {**discovery, **delta}) == ""
            html = page.evaluate('x=>contractDocumentSourceWarningsHtml(x.record,null,[x.discovery])',
                {'record': document, 'discovery': {**discovery, **delta}})
            assert 'data-rds-previous-reading' not in html
        empty = page.evaluate('x=>contractEstimateDiscoveryHtml(x)', {**discovery, 'estimates': []})
        assert 'Строки работ пока не прочитаны' in empty and 'РДС распознана' not in empty
        assert page.evaluate("x=>{const before=JSON.stringify(x);contractEstimateDiscoveryHtml(x);return before===JSON.stringify(x)}", discovery)
        assert page.locator(".contract-modal-scroll").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        assert calls == ["documents"] and errors == []
    assert (document, discovery) == before
