"""Synthetic scan parts share a viewing folder, never a confirmation or a financial source.

The native monitor PAGE and its SHA actions are exercised in the browser. No
source PDF, company, card number or archive path from a private card is used.
"""
from __future__ import annotations

import copy

from tests.contract_card_transport_fixture import partial_display_card

import pytest
from playwright.sync_api import expect

from test_monitor_cumulative_controls import CONTRACT, KEY, browser_page

HEADER = {"number": "Д-01", "date": "2026-01-01"}
BASE = "Договор Д-01 от 01.01.2026"


def scan_part(part, total=27, *, base=BASE, confirmed=False):
    first, last = part * 2 - 1, part * 2
    return {"sha256": f"{part:064x}", "filename": f"{base} — часть {part} из {total} (стр {first}–{last}).pdf",
            "title": "Документ без номера договора и соглашения", "uploaded_at": "2026-01-02T09:00:00Z",
            "pages": 2, "contract": copy.deepcopy(HEADER), "agreement": None, "act": None,
            "estimates": [], "schedule": None, "warnings": [],
            "scan": {"read": {"contract": copy.deepcopy(HEADER), "agreement": None, "act": None},
                     "confirmed_at": "2026-01-02T10:00:00Z" if confirmed else None}}


def synthetic_documents():
    parts = [scan_part(part, confirmed=part <= 3) for part in range(25, 0, -1)]
    for d in parts:
        others = '», «'.join(p["filename"] for p in parts if p is not d)
        d["warnings"] = [d["title"] + ' загружен ещё и файлом «' + others +
                         '». Проверьте, какой из файлов действующий.', "Таблицы по скану не прочитаны."]
    agreements = [{**scan_part(100 + n), "filename": f"Дополнительное соглашение {n}.pdf",
                   "title": f"Дополнительное соглашение № {n}",
                   "agreement": {"number": str(n), "date": f"2026-02-0{n}"}}
                  for n in (1, 2)]
    return [agreements[0], *parts, agreements[1]]


def open_documents(page):
    page.locator("#contractsTab").click()
    page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open').click()
    page.locator('#contractComparison[aria-busy="false"]').wait_for(state="attached")
    page.locator("#contractExecution > summary").click()
    page.locator("#contractDocumentList > summary").click()


def serve_documents(page, documents, calls):
    """Return the public wire shape and make only explicit native file actions change it."""
    current, removed = copy.deepcopy(documents), []
    positions = {d["sha256"]: i for i, d in enumerate(documents)}

    def handle(route):
        body = route.request.post_data_json
        name = route.request.url.rsplit("/", 1)[-1]
        calls.append((name, body))
        assert body["key"] == KEY and body["contract_id"] == CONTRACT
        if name == "document-confirm":
            d = next(d for d in current if d["sha256"] == body["sha256"])
            assert body["kind"] == "contract"
            d["contract"] = {key: body["values"]["contract_" + key] for key in ("number", "date")}
            d["scan"].update(confirmed_at="2026-01-03T10:00:00Z", kind="contract")
        elif name == "document-remove":
            source, target = (removed, current) if body.get("restore") else (current, removed)
            found = next(d for d in source if d["sha256"] == body["sha256"])
            source.remove(found)
            target.append(found)
            current.sort(key=lambda d: positions[d["sha256"]])
        else:
            assert name == "documents"
        route.fulfill(json=partial_display_card({"pending": False, "ok": True, "documents": current, "removed": removed}, expected_contract_id=CONTRACT))

    page.route("**/monitor/contracts/document*", handle)


def open_file(page, sha):
    document = page.locator(f'#contractDocuments [data-document-sha="{sha}"]')
    document.locator(":scope > summary").click()
    document.locator(":scope > .contract-document-level > summary").first.click()
    return document


@pytest.mark.parametrize("width", [390, 1440])
def test_25_parts_and_two_agreements_keep_their_own_sha_actions_and_status(width):
    original, calls = synthetic_documents(), []
    with browser_page(width) as (page, _, errors):
        serve_documents(page, original, calls)
        open_documents(page)
        host, series = page.locator("#contractDocuments"), page.locator("[data-scan-series]")
        expect(series).to_have_count(1)
        expect(series.locator(":scope > summary")).to_contain_text("Скан: 25 из 27 частей")
        expect(series.locator(":scope > summary")).to_contain_text("по именам файлов")
        expect(host.locator(":scope > .contract-document")).to_have_count(2)
        expect(host.locator("[data-document-sha]")).to_have_count(27)
        # Native <details> is keyboard operable and opens without sending acceptance requests.
        series.locator(":scope > summary").focus()
        page.keyboard.press("Enter")
        expect(series).to_have_attribute("open", "")
        expect(series).to_contain_text("Шапка подтверждена у 3 файлов. Реквизиты не подтверждены у 22 файлов.")
        assert series.locator("[data-document-sha]").evaluate_all("es=>es.map(e=>e.dataset.documentSha)") == [
            f"{part:064x}" for part in range(1, 26)]
        assert page.evaluate("contractDocumentsState.list.map(d=>d.sha256)") == [d["sha256"] for d in original]
        expect(series.locator("[data-document-sha] > summary").nth(4)).to_contain_text(
            "Часть 5 из 27. Страницы 9–10.")
        assert [name for name, _ in calls] == ["documents"]
        confirmed = open_file(page, f"{1:064x}")
        expect(confirmed.locator(":scope > summary")).to_contain_text("шапка подтверждена")
        expect(confirmed.get_by_role("button", name="Сохранить исправление")).to_be_visible()
        expect(confirmed.get_by_role("button", name="Всё верно, подтвердить")).to_have_count(0)
        proposed = open_file(page, f"{5:064x}")
        expect(proposed.locator(":scope > summary")).to_contain_text("реквизиты не подтверждены")
        expect(proposed.locator("[data-scan-field=contract_number]")).to_have_value("Д-01")
        expect(proposed.locator("label[data-scan-for=contract]").first).to_contain_text(
            "Распознано. Не подтверждено.")
        assert "Документ без номера" not in proposed.locator(":scope > summary").inner_text()
        expect(proposed).to_contain_text("перечисленные файлы показаны как части этой серии")
        expect(proposed).to_contain_text("Таблицы по скану не прочитаны.")
        assert "Проверьте, какой из файлов действующий" not in proposed.inner_text()
        # Save one file through the existing handler. No batch confirmation is introduced.
        proposed.locator("[data-scan-field=contract_date]").fill("2026-01-01")
        expect(proposed.locator("label[data-scan-for=contract]").nth(1)).to_contain_text(
            "Изменено в форме. Ещё не сохранено.")
        proposed.get_by_role("button", name="Всё верно, подтвердить").click()
        expect(proposed.get_by_role("button", name="Сохранить исправление")).to_be_visible()
        assert calls[-1][0] == "document-confirm"
        assert calls[-1][1]["sha256"] == f"{5:064x}"
        assert calls[-1][1]["values"] == {"contract_number": "Д-01", "contract_date": "2026-01-01"}
        expect(series).to_have_attribute("open", "")
        expect(series).to_contain_text("Шапка подтверждена у 4 файлов.")
        page.once("dialog", lambda dialog: dialog.accept())
        proposed.get_by_role("button", name="Убрать из карточки").click()
        expect(series.locator(":scope > summary")).to_contain_text("24 из 27 частей")
        expect(host.locator("[data-document-sha]")).to_have_count(26)
        host.locator(".contract-removed > summary").click()
        host.locator(f'[data-document-restore="{5:064x}"]').click()
        expect(series.locator(":scope > summary")).to_contain_text("25 из 27 частей")
        expect(host.locator("[data-document-sha]")).to_have_count(27)
        # The restored SHA remembers both its own open state and its open fields.
        expect(proposed.get_by_role("button", name="Сохранить исправление")).to_be_visible()
        assert [(name, body.get("sha256"), body.get("restore")) for name, body in calls[1:]] == [
            ("document-confirm", f"{5:064x}", None),
            ("document-remove", f"{5:064x}", None),
            ("document-remove", f"{5:064x}", True)]
        # All values and source identities came from the response, which remains in backend order.
        assert page.evaluate("contractDocumentsState.list.map(d=>d.sha256)") == [d["sha256"] for d in original]
        assert page.locator(".contract-modal-scroll").evaluate("e=>e.scrollWidth<=e.clientWidth+1")
        assert errors == []


def test_field_sources_do_not_call_card_fallbacks_or_unknown_proposals_recognition():
    documents = [scan_part(n) for n in range(1, 5)]
    for d in documents:
        d["filename"] = d["sha256"] + ".pdf"  # Deliberately unrelated files, not a series.
    documents[1]["scan"]["read"]["contract"] = None  # Existing field supplied from the current card.
    documents[2]["scan"].pop("read")  # Old record: its field origin is unknown.
    documents[3]["scan"]["confirmed_at"] = "2026-01-02T10:00:00Z"
    with browser_page(390) as (page, _, errors):
        calls = []
        serve_documents(page, documents, calls)
        open_documents(page)
        expected = ["Распознано. Не подтверждено.", "Подставлено из карточки. Не подтверждено.",
                    "Предложено для проверки. Не подтверждено.", "Подтверждено."]
        for d, source in zip(documents, expected):
            document = open_file(page, d["sha256"])
            expect(document.locator("label[data-scan-for=contract]").first).to_contain_text(source)
        assert [name for name, _ in calls] == ["documents"] and errors == []


def test_ambiguous_parts_stay_separate_and_no_file_disappears():
    """Render native PAGE for every counterexample; compare DOM identities, not helper copies."""
    a, b = scan_part(1, 2), scan_part(2, 2)
    cases = []
    duplicate = copy.deepcopy(b)
    duplicate["filename"] = a["filename"]
    cases.append(([a, duplicate], "Номер части повторяется"))
    dates = copy.deepcopy(b)
    dates["contract"]["date"] = "2026-01-03"
    cases.append(([a, dates], "Реквизиты договора в частях различаются"))
    numbered = copy.deepcopy(b)
    numbered["contract"]["number"] = "Д-02"
    cases.append(([a, numbered], "Реквизиты договора в частях различаются"))
    overlap = copy.deepcopy(b)
    overlap["filename"] = overlap["filename"].replace("3–4", "2–3")
    cases.append(([a, overlap], "Порядок страниц"))
    wrong_total = copy.deepcopy(b)
    wrong_total["filename"] = wrong_total["filename"].replace("из 2", "из 3")
    cases.append(([a, wrong_total], "разное общее число частей"))
    wrong_pages = copy.deepcopy(b)
    wrong_pages["pages"] = 1
    cases.append(([a, wrong_pages], "Число страниц файла расходится"))
    malformed = copy.deepcopy(b)
    malformed["filename"] = f"{BASE} — часть 2 из 2 (стр не указаны).pdf"
    cases.append(([a, malformed], "номер части или страницы в имени файла не распознаны"))
    empty = [scan_part(n, 2, base="") for n in (1, 2)]
    cases.append((empty, "Название серии"))
    # The names cannot silently replace the candidate's actual contract/date either.
    mismatch = [scan_part(n, 2, base="Договор Д-02 от 01.01.2026") for n in (1, 2)]
    cases.append((mismatch, "Реквизиты части расходятся с названием серии"))
    with browser_page(1440) as (page, _, errors):
        serve_documents(page, [], [])
        open_documents(page)
        for documents, reason in cases:
            page.evaluate("ds=>renderContractDocuments(document.getElementById('contractDocuments'),ds)", documents)
            host = page.locator("#contractDocuments")
            expect(host.locator("[data-scan-series]")).to_have_count(0)
            assert host.locator("[data-document-sha]").evaluate_all("es=>es.map(e=>e.dataset.documentSha)") == [
                d["sha256"] for d in documents]
            for document in host.locator(".contract-document").all():
                document.locator(":scope > summary").click()
                expect(document.locator(".contract-series-reason")).to_contain_text(reason)
            page.evaluate("document.getElementById('contractDocuments').replaceChildren()")
        assert errors == []


def test_different_series_remain_distinct_and_all_untrusted_names_are_escaped():
    marker = '<img src=x onerror="window.scanNameRan=true">'
    first = [scan_part(n, 2) for n in (1, 2)]
    second = [scan_part(n + 2, 4, base=BASE + " " + marker) for n in (1, 2)]
    foreign = scan_part(7, 27, base="Договор Д-02 от 03.01.2026")
    foreign["contract"] = {"number": "Д-02", "date": "2026-01-03"}
    foreign["scan"]["read"]["contract"] = copy.deepcopy(foreign["contract"])
    documents = [*first, *second, foreign]
    with browser_page(390) as (page, _, errors):
        calls = []
        serve_documents(page, documents, calls)
        open_documents(page)
        groups = page.locator("[data-scan-series]")
        expect(groups).to_have_count(2)
        expect(groups.nth(0).locator(":scope > summary")).to_contain_text("2 из 2 частей")
        expect(groups.nth(1).locator(":scope > summary")).to_contain_text("2 из 4 частей")
        expect(page.locator("#contractDocuments > .contract-document")).to_have_count(1)
        for group in groups.all():
            group.locator(":scope > summary").click()
        expect(page.locator("#contractDocuments [data-document-sha]")).to_have_count(5)
        assert page.locator("#contractDocuments img").count() == 0
        assert page.evaluate("window.scanNameRan") is None
        assert [name for name, _ in calls] == ["documents"] and errors == []


def test_a_series_keeps_possible_duplicates_outside_its_parts_visible():
    documents = [scan_part(n, 2) for n in (1, 2)]
    documents[0]["warnings"] = [documents[0]["title"] + ' загружен ещё и файлом «' +
                                documents[1]["filename"] + '», «Отдельный исходник.pdf».' +
                                ' Проверьте, какой из файлов действующий.', "Проверьте дату по документу."]
    with browser_page(1440) as (page, _, errors):
        serve_documents(page, documents, [])
        open_documents(page)
        page.locator("[data-scan-series] > summary").click()
        document = open_file(page, documents[0]["sha256"])
        expect(document).to_contain_text("возможные повторы: «Отдельный исходник.pdf»")
        expect(document).to_contain_text("Действующая редакция этим не выбирается.")
        expect(document).to_contain_text("Проверьте дату по документу.")
        assert errors == []


@pytest.mark.parametrize("width", [390, 1440])
def test_original_pdf_series_can_include_proposed_agreements_without_reclassifying_them(width):
    documents = [scan_part(n, confirmed=n in (1, 5, 16)) for n in range(27, 0, -1)]
    for d in documents:
        part = int(d["sha256"], 16)
        if part in (2, 3):
            d["agreement"] = {"number": "б/н", "date": None}
        if part in (4, 8, 11):
            d["contract"] = None
            d["scan"]["read"]["contract"] = None
    calls = []
    with browser_page(width) as (page, _, errors):
        serve_documents(page, documents, calls)
        open_documents(page)
        series = page.locator("[data-scan-series]")
        expect(series).to_have_count(1)
        expect(series.locator(":scope > summary")).to_contain_text("27 из 27 частей")
        series.locator(":scope > summary").click()
        expect(series).to_contain_text("У частей указаны разные виды документов, включая предложения распознавания.")
        expect(series).to_contain_text("Шапка подтверждена у 3 файлов. Реквизиты не подтверждены у 24 файлов.")
        for part in (2, 3):
            document = open_file(page, f"{part:064x}")
            expect(document.locator(":scope > summary")).to_contain_text("Скан дополнительного соглашения № б/н")
            expect(document.locator("[data-scan-kind]")).to_have_value("agreement")
            expect(document.locator("[data-scan-field=agreement_date]")).to_have_value("")
            expect(document.get_by_role("button", name="Всё верно, подтвердить")).to_be_visible()
        assert page.evaluate("contractDocumentsState.list") == documents
        assert [name for name, body in calls] == ["documents"] and errors == []
