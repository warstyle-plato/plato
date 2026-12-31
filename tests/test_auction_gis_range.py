"""Регрессия по наблюдению в DevelopAid. Ответы площадки и НСПД не записаны."""
from urllib.parse import urlsplit

import pytest

from auction_search.adapters.torgi_gov import cadastral_numbers, to_lot

PREFIX = "77:18:0191230:"
NUMBERS = [PREFIX + str(i) for i in range(401, 414)]
TITLE = f"13 земельных участков {PREFIX}401–413, 26 397 м²"


@pytest.mark.parametrize("end", ["–413", " — :413", " - " + PREFIX + "413"])
def test_range_in_gis_fields(end):
    text = f"13 земельных участков {PREFIX}401{end}, 26 397 м²"
    assert cadastral_numbers({"lotName": text}) == NUMBERS
    assert cadastral_numbers({"lotDescription": text, "characteristics": [
        {"code": "cadastralNumberRealty", "characteristicValue": NUMBERS[0]}]}) == NUMBERS
    assert cadastral_numbers({"characteristics": [
        {"code": "cadastralNumberRealty", "characteristicValue": text}]}) == NUMBERS


@pytest.mark.parametrize("end", [
    " – 413 м²", "–413", "–:413:5", "–:0413", "–:413.5", "–:413–415",
    "–:413–:415", "–:399", "–:431", "–:9999999999999999", ", :413", " и 413",
])
def test_ambiguous_or_oversized(end):
    assert cadastral_numbers({"lotName": PREFIX + "401" + end}) == [NUMBERS[0]]


def test_preserve_explicit_numbers_without_guessing():
    for last in ["77:18:0191231:413", PREFIX + "399", PREFIX + "431"]:
        assert cadastral_numbers({"lotName": NUMBERS[0] + " – " + last}) == [NUMBERS[0], last]
    assert cadastral_numbers({"lotName": TITLE.replace("13 земельных", "12 земельных")}) == [NUMBERS[0]]
    assert cadastral_numbers({"lotName": TITLE.replace(", 26 397 м²", " м²")}) == [NUMBERS[0]]
    assert cadastral_numbers({"lotName": TITLE + ", кроме :408"}) == [NUMBERS[0]]
    assert cadastral_numbers({"lotName": PREFIX + "401–:430"}) == [PREFIX + str(i) for i in range(401, 431)]
    extra = [PREFIX + str(i) for i in range(500, 518)]
    assert cadastral_numbers({"lotName": TITLE, "lotDescription": ", ".join(extra)}) == [NUMBERS[0], *extra]


@pytest.mark.parametrize("description", [
    "Без участка :408", "Участок :408 не входит в состав лота", "Без земельного участка :408",
    "За вычетом :408", "Исключить :408", ":408 не в составе лота", ":408 не подлежит продаже",
    ":408 не подлежит реализации",
    "Не подлежат продаже :408 и :409", "Не продаются :408 и :409",
    "За исключением участка :408", "12 земельных участков", "1 земельный участок",
])
def test_conflicting_description_blocks_expansion(description):
    assert cadastral_numbers({"lotName": TITLE, "lotDescription": description}) == [NUMBERS[0]]
    assert cadastral_numbers({"lotName": description + " " + PREFIX + "401–:413"}) == [NUMBERS[0]]


def test_extra_explicit_parcel_conflicts_with_count():
    extra = PREFIX + "420"
    assert cadastral_numbers({"lotName": TITLE, "lotDescription": extra}) == [NUMBERS[0], extra]


def test_refresh_and_open_gis_parcels(tmp_path, monkeypatch, offline_krt_catalogue):
    from browser import chromium_or_skip
    from fastapi.testclient import TestClient
    from playwright.sync_api import sync_playwright, expect
    from test_the_collection_is_not_cut_by_the_gateway import TEAM_KEY, _app
    from auction_search.service import AuctionSearchService

    monkeypatch.setenv("MARKET_CABINET_KEY", TEAM_KEY)
    monkeypatch.setenv("AUCTION_KRT_NOTICES", "0")
    client = TestClient(_app(tmp_path, monkeypatch, links={}), headers={"X-Market-Key": TEAM_KEY})
    card = {"id": "22000034760000002604_1", "lotName": TITLE, "lotDescription": NUMBERS[-1]}
    monkeypatch.setattr(AuctionSearchService, "discover_moscow",
                        lambda self, **kw: [to_lot(card, "2026-12-26T21:10:00Z")])
    requests = []

    def serve(route):
        path = urlsplit(route.request.url)
        if path.path in ("/auctions", "/auctions/discover"):
            response = client.get(path.path, params=path.query)
            route.fulfill(status=response.status_code, content_type=response.headers["content-type"],
                          body=response.content)
        elif path.path == "/auctions/table":
            response = client.post(path.path, json=route.request.post_data_json)
            route.fulfill(status=response.status_code, json=response.json())
        elif path.path == "/land/lot-context":
            numbers = route.request.post_data_json["cadastral_numbers"]
            requests.append(numbers)
            route.fulfill(json={"land_parcels": [
                {"cadastral_number": n, "map_url": "https://nspd.gov.ru/map?test=" + n}
                for n in numbers]})
        else:
            route.fulfill(json={})

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        try:
            page = browser.new_page()
            page.route("**/*", serve)
            page.goto("http://auction.test/auctions")
            page.locator("#refresh").click()
            expect(page.locator("#refresh")).to_be_enabled()
            page.locator("#sheetRows .k-name", has_text=TITLE).click(timeout=5000)
            expect(page.locator("#lotCadastre a")).to_have_count(13)
            assert requests[-1] == NUMBERS
            assert page.locator("#lotCadastre .cad").all_text_contents() == NUMBERS
        finally:
            browser.close()


@pytest.mark.parametrize("text", ["За вычетом " + NUMBERS[7], NUMBERS[7] + " не входит в состав лота",
    NUMBERS[7] + " не в составе лота", "За исключением участка с кадастровым номером " + NUMBERS[7]])
def test_full_excluded_number_is_not_a_fallback_parcel(text):
    assert cadastral_numbers({"lotName": TITLE, "lotDescription": text}) == [NUMBERS[0]]


def test_multiple_explicit_exclusions():
    pair = NUMBERS[7] + " и " + NUMBERS[8]
    for text in ("Исключить " + pair, pair + " не подлежат продаже"):
        assert cadastral_numbers({"lotName": TITLE, "lotDescription": text}) == [NUMBERS[0]]
