"""One exact lot: initial/unknown quote is not verified current economics."""
import json
import subprocess
import time

from auction_search.krt_tenders import asking_price_mln, lot_price, match, public_tender_lots
from market_search.krt_registry import KrtRegistry


def test_fresh_initial_quote_survives_without_becoming_current_price(tmp_path):
    reg = KrtRegistry(tmp_path)
    site = {"slug":"site", "name":"КРТ 77:01:1234567:1", "cadastral_numbers":"77:01:1234567:1"}
    raw = {"title":"КРТ, право заключения договора","lot_kind":"krt", "cadastral_numbers":["77:01:1234567:1"],
           "source":{"platform":"efrsb","lot_url":"https://example.test/lot/1","external_lot_id":"1"},
           "application_deadline":"2099-01-01","start_price_rub":3_600_000_000}
    def observed(row, stamp):
        reg.remember_tender_lots(match([row],[site])["by_site"], {"at":stamp,"all_sources":True})
        return public_tender_lots(reg.tender_lots_known()["site"]["lots"])
    now = time.time()
    initial = observed(raw, now-30)
    assert len(initial)==1 and initial[0]["verification_state"]=="verified"
    assert initial[0]["price_rub"]==3_600_000_000 and initial[0]["price_basis"]=="start_price_rub"
    assert asking_price_mln(initial) is None
    current = observed(dict(raw,current_price_rub=2_790_000_000),now-20)
    assert current[0]["price_basis"]=="current_price_rub"
    assert asking_price_mln(current)==2790
    reg.remember_tender_lots({}, {"at":now-10,"all_sources":True,"checks":{}})
    stale = public_tender_lots(reg.tender_lots_known()["site"]["lots"])
    assert len(stale)==1 and stale[0]["verification_state"]=="stale"
    assert stale[0]["price_rub"]==2_790_000_000 and asking_price_mln(stale) is None

    from auction_search import ui
    import page_blocks
    functions = page_blocks.function("krtAskingPrice",ui.auctions_page())
    fn = f"const krtLots=x=>x;\n{functions}\nconsole.log(JSON.stringify({json.dumps([initial,current,stale])}.map(krtAskingPrice)))"
    r = subprocess.run(["node","-e",fn],capture_output=True,text=True)
    assert r.returncode==0,r.stderr
    answer = json.loads(r.stdout)
    assert answer[0] is None and answer[1]["mln"]==2790 and answer[2] is None


def test_adapters_aliased_start_and_unspecified_gis_do_not_qualify():
    for platform in ("roseltorg","nistp","etp_gpb","etp_rf","sberbank_ast"):
        assert lot_price({"source":{"platform":platform},"start_price_rub":1,
                          "current_price_rub":1})==(1,"start_price_rub")
    assert lot_price({"source":{"platform":"torgi_gov"},"current_price_rub":1})==(1,"unspecified")
    assert lot_price({"source":{"platform":"lot_online"},"start_price_rub":1,
        "current_price_rub":1,"provenance":{"current_price_rub":{"raw_value":"1"}}})==(1,"current_price_rub")
    assert lot_price({"start_price_rub":200,"current_price_rub":"bad"})==(None,"unspecified")
    assert asking_price_mln([{"price_rub":1,"verification_state":"verified",
                              "last_verified_at":1,"deadline":"2099-01-01"}]) is None


def test_malformed_snapshot_fails_closed_without_rewriting_base_model():
    from auction_search.krt_tenders import current_priced_view, saved_current_price
    assert saved_current_price({"site":[]}, "site") is None
    assert saved_current_price({"site":{"lots":{}}}, "site") is None
    old = {"project_llcr_x":1.1,"at_asking_price":{"exact_price_mln":10**500}}
    assert current_priced_view(old,1)["at_asking_price"] is None
    assert old["at_asking_price"]["exact_price_mln"] == 10**500
