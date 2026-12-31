from datetime import datetime, timedelta
import json
from pathlib import Path

import pytest

from auction_search import catalogue_memory
from auction_search.adapters import efrsb, vertrades as v
from auction_search.api import _public_lot_dict
from auction_search.preset_mapper import _price_mln
from auction_search.profile_fit import profile_fit

ROOT = Path(__file__).parent / "fixtures" / "efrsb"
PAGE = (ROOT / "vertrades_700876722.html").read_text()
MESSAGE = json.loads((ROOT / "message_25074336.json").read_text())["answer"]
WHEN = datetime.fromisoformat("2026-12-28T23:59:00+03:00")


def lot():
    return efrsb.lots_from_message(MESSAGE, v.MESSAGE, WHEN.isoformat())[0]


@pytest.mark.parametrize("stamp,number,price", [
    ("2026-12-28T23:59:00+03:00", 10, 2790),
    ("2026-12-29T11:59:59+03:00", 10, 2790),
    ("2026-12-29T12:00:00+03:00", 11, 2700),
    ("2027-01-06T12:00:00+03:00", 11, 2700),
    ("2027-01-14T12:00:00+03:00", 12, 2610),
])
def test_published_intervals(monkeypatch, stamp, number, price):
    now = datetime.fromisoformat(stamp)
    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, now))
    obj = v.enrich(lot(), now=now)
    row = _public_lot_dict(obj)
    assert obj.offer_period == number and len(obj.price_schedule) == 19
    assert obj.current_price_rub == price * 1_000_000 and obj.deposit_rub == price * 100_000
    assert obj.start_price_rub == 3_600_000_000 and _price_mln(obj) == price
    assert row["price_basis"] == "current_price_rub"
    assert row["current_period"]["ends_at"] == row["next_period"]["starts_at"]
    assert row["next_period"]["price_rub"] == {10: 2700, 11: 2610, 12: 2520}[number] * 1_000_000
    assert profile_fit(row)["per_sqm"] is None
    old = catalogue_memory.stale(row)
    assert not any(old[k] for k in ("current_price_rub", "next_period", "deposit_rub", "current_period"))
    assert old["price_basis"] == "start_price_rub"
    partial = dict(row, offer_period=None)
    assert catalogue_memory.stale(partial) == old


@pytest.mark.parametrize("old,new", [
    ("10%", "0%"), ("15.03.2027 12:00 ", "27.12.2026 12:00 "),
    ("Прием заявок", "Завершены"), ("25074336", "25074337"),
    ("3031-ОТПП", "3032-ОТПП"), ("№1", "№2"), ("10%", "неизвестно"),
    ("29.12.2026 12:00", "28.12.2026 12:00"), ("3 600 000 000,00", "1,00"),
])
def test_no_quote_if_unconfirmed(monkeypatch, old, new):
    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE.replace(old, new, 1), WHEN))
    obj = v.enrich(lot(), now=WHEN)
    assert _price_mln(obj) is None and obj.offer_period is None


def test_recheck_after_boundary_or_stale_source(monkeypatch):
    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, WHEN))
    assert v.enrich(lot(), now=WHEN + timedelta(minutes=6)).offer_period is None
    edge = datetime.fromisoformat("2026-12-29T09:00:00+00:00")
    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, edge - timedelta(seconds=1)))
    assert v.enrich(lot(), now=edge).offer_period is None
    monkeypatch.setattr(v, "_fetch", lambda _: pytest.fail("unexpected request"))
    obj = lot()
    obj.raw["discovery_observation"] = {"verification_state": "stale"}
    assert v.enrich(obj).offer_period is None
    obj = lot()
    obj.raw["efrsb_lot_number"] = "2"
    assert v.enrich(obj).offer_period is None


def test_catalogue_and_ingest(monkeypatch, tmp_path):
    from test_efrsb_adapter import adapter_after_harvest, FakeClient, moscow_routes

    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, WHEN))
    adapter = adapter_after_harvest(tmp_path, FakeClient(moscow_routes()))
    adapter.now = WHEN
    adapter.discover_moscow()
    obj = adapter.discover_moscow()[0]
    assert obj.offer_period == 10
    monkeypatch.setattr(efrsb.Client, "get", lambda *a, **kw: MESSAGE)
    for key in (None, "25074336#1", "3031-ОТПП-1#1"):
        selected = adapter.fetch_lot(obj.source.lot_url, external_lot_id=key)
        assert selected.offer_period == 10


def test_interrupted_response_keeps_efrsb_lot(monkeypatch):
    from http.client import IncompleteRead

    def interrupted(_):
        raise IncompleteRead(b"partial")

    monkeypatch.setattr(v, "_fetch", interrupted)
    obj = v.enrich(lot(), now=WHEN)
    assert obj.start_price_rub == 3_600_000_000 and obj.current_price_rub is None


def test_tab_expires_quote_at_boundary_and_after_five_minutes(monkeypatch):
    import page_blocks
    import subprocess

    source = (ROOT.parents[2] / "auction_search/ui.py").read_text()
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    js = "\n".join(page_blocks.function(name, source) for name in (
        "moscowFormat", "expireOffer", "lotPriceBasis"))
    for observed, delay in [(WHEN, 300000), (datetime.fromisoformat("2026-12-29T11:59:59+03:00"), 1000)]:
        monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, observed))
        row = _public_lot_dict(v.enrich(lot(), now=observed))
        program = js + "\nconst l=" + json.dumps(row) + ";const end=" + str(int(observed.timestamp()*1000)+delay) + """
        expireOffer(l,end-1);
        const before=lotPriceBasis(l);
        expireOffer(l,end);
        console.log(JSON.stringify([before,lotPriceBasis(l),l.current_price_rub,l.next_period]));
        """
        before, after, price, following = json.loads(subprocess.check_output(["node","-"], input=program, text=True))
        assert "период №10" in before and "При продолжении" in before
        assert "29.12.2026, 12:00:00 МСК" in before and "14.01.2027, 12:00:00 МСК" in before
        assert "не подтверждена" in after and price is None and following is None


def test_successful_refresh_invalidates_open_detail(monkeypatch):
    import page_blocks
    import subprocess

    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, WHEN))
    row = _public_lot_dict(v.enrich(lot(), now=WHEN))
    source = (ROOT.parents[2] / "auction_search/ui.py").read_text()
    js = "\n".join(page_blocks.function(name, source) for name in (
        "discover", "checkOfferTimes", "moscowFormat", "expireOffer", "lotPriceBasis"))
    program = js + "\nconst selected=" + json.dumps(row) + """
    Date.now=()=>Date.parse(selected.current_period.provenance.fetched_at);
    const state={selected,lots:[selected],finished:{on:false}},dom={};
    const $=id=>dom[id]??={style:{}},fmtMoney=String;
    const renderKrtReconciliation=()=>{},renderCoverage=()=>{},filter=()=>{},loadKrtTenders=()=>{};
    const askJson=async()=>({lots:[{source:selected.source,verification_state:'stale'}]});
    discover().then(()=>console.log(JSON.stringify([state.lots.length,selected.current_price_rub,
       $('offerBasis').textContent,$('offerMoney').textContent])));
    """
    count, price, basis, money = json.loads(subprocess.check_output(
        ["node", "-"], input=program, text=True, timeout=5))
    assert count == 1 and price is None and "не подтверждена" in basis and money == "3600000000"


def test_offer_link_in_rendered_detail(monkeypatch):
    from browser import chromium_or_skip
    from playwright.sync_api import sync_playwright, expect
    from auction_search.ui import auctions_page

    monkeypatch.setattr(v, "_fetch", lambda _: (PAGE, WHEN))
    row = _public_lot_dict(v.enrich(lot(), now=WHEN))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        try:
            page = browser.new_page()
            html = auctions_page()
            page.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html")
                       if route.request.resource_type == "document" else route.fulfill(json={}))
            page.goto("http://auction.test/auctions")
            page.evaluate("row => selectLot(row)", row)
            link = page.locator("#side a", has_text="Вердиктъ")
            expect(link).to_have_attribute("href", v.URL)
            expect(link).to_have_attribute("target", "_blank")
            expect(link).to_have_attribute("rel", "noopener noreferrer")
            page.evaluate("row => selectLot(row)", catalogue_memory.stale(row))
            expect(link).to_have_count(0)
        finally:
            browser.close()
