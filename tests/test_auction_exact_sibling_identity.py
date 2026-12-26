"""The lot, its right and market remain the same through all KRT consumers."""
import json
import subprocess
import time

from auction_search import catalogue_memory, egrn_store, krt_pipeline
from auction_search.krt_reconciliation import expected_lots, lot_identity, reconcile
from auction_search.krt_tenders import asking_price_mln, match
from auction_search.models import AuctionLot, AuctionSource, LotKind, SourceKind
from market_search.krt_registry import KrtRegistry

URL = "https://fedresurs.ru/messages/shared"
SITE = {"slug":"site", "name":"КРТ 77:01:1234567:1", "cadastral_numbers":"77:01:1234567:1"}


def raw(number, price, right="krt"):
    return {"title":"КРТ, право заключения договора", "lot_kind":right,
            "source":{"platform":"efrsb","lot_url":URL,"external_lot_id":f"message#{number}"},
            "cadastral_numbers":["77:01:1234567:1"], "application_deadline":"2099-01-01",
            "current_price_rub":price, "main_selection":True}


def test_shared_message_retains_individual_lots_and_terminal_proof(tmp_path):
    reg=KrtRegistry(tmp_path)
    now=time.time()
    one,two=raw(1,270_000_000),raw(2,340_000_000)
    same_number_other_right=raw(2,500_000_000,"land_sale")
    keys={lot_identity(x) for x in (one,two,same_number_other_right)}
    assert len(keys)==3
    assert keys=={catalogue_memory.identity(x) for x in (one,two,same_number_other_right)}
    def save(rows, at, **extra):
        reg.remember_tender_lots(match(rows,[SITE])["by_site"],{"at":at,"all_sources":True,**extra})
        return reg.tender_lots_known()["site"]["lots"]
    first=save([one,two,same_number_other_right],now-100)
    assert len(first)==3 and asking_price_mln(first)==270
    expected=expected_lots(reg.tender_lots_known())
    assert len(expected)==3
    assert reconcile(expected,[one,two,same_number_other_right],{})["included"]==3
    # A message-level negative cannot silently identify a sibling.
    partial=save([two],now-80,checks={URL:{"confirmed_exclusion":True}})
    assert len(partial)==3 and asking_price_mln(partial)==340
    assert all(x["verification_state"]=="stale" for x in partial if lot_identity(x)!=lot_identity(two))
    result=reconcile(expected,[two],{URL:{"confirmed_exclusion":True}})
    assert result["included"]==1 and sum(x["state"]=="unread" for x in result["rows"])==2
    exact={lot_identity(one):{"confirmed_exclusion":True,"last_observed_at":now-70}}
    result=reconcile(expected,[two],{},identity_checks=exact)
    assert {x["external_lot_id"]:x["state"] for x in result["rows"] if x["lot_kind"]=="krt"}=={"message#1":"excluded","message#2":"included"}
    after=save([two],now-60,identity_checks=exact)
    assert len(after)==2 and lot_identity(one) not in {lot_identity(x) for x in after}
    # A delayed official snapshot cannot resurrect a terminal lot even if the
    # request itself was made later; source observation, not HTTP now, wins.
    delayed=save([dict(one,last_verified_at=now-90),two],now-30)
    assert lot_identity(one) not in {lot_identity(x) for x in delayed}
    assert asking_price_mln(delayed)==340
    # An ambiguous legacy message URL cannot supply a current price.
    old=reg.tender_lots_known()
    reg.remember_tender_lots({"site":[{"url":URL,"deadline":"2099-01-01","price_rub":1,
                            "price_basis":"current_price_rub"}]})
    known=reg.tender_lots_known()["site"]["lots"]
    assert asking_price_mln(known)==340
    assert any(not x.get("external_lot_id") and x["verification_state"]=="unverified" for x in known)


def test_scoped_archive_key_and_pending_requests_do_not_cross(tmp_path):
    import page_blocks
    from auction_search import ui
    a=raw(1,1); b={**a,"source":{"platform":"torgi_gov","external_lot_id":"message#1","lot_url":"https://torgi.gov.ru/lot/1"}}
    c={**a,"lot_kind":"land_sale"}
    keys=[krt_pipeline.store_key(x) for x in (a,b,c)]
    from auction_search.api import _public_lot_dict
    projected=_public_lot_dict(AuctionLot(source=AuctionSource(SourceKind.ROSELTORG,
        "https://www.roseltorg.ru/procedure/123/1","123/1","now"),
        title="Право заключения договора аренды земельного участка для реализации масштабного инвестиционного проекта",lot_kind=LotKind.LAND_LEASE))
    assert projected["egrn_store_key"]=='lot-v2:["roseltorg","123/1","maip"]'
    for row,key in zip((a,b,c),keys): row["egrn_store_key"]=key
    assert len(set(keys))==3 and len({egrn_store.slug(k) for k in keys})==3
    egrn_store.save(tmp_path,"message#1",{"records":[{"cadastral_number":"LEGACY"}]},"old.zip")
    for key in keys:
        assert not egrn_store.load(tmp_path,key)["records"]
    page=ui.auctions_page()
    functions="\n".join(page_blocks.function(n,page) for n in ("egrnKey","loadEgrnStore","uploadEgrn"))
    js=f"""
const assert=require('node:assert/strict');
const state={{selected:null}}, nodes={{}};
function $(id){{return nodes[id]||(nodes[id]={{files:[{{name:'e.zip'}}]}})}}
const needLogin=e=>{{throw e}}, krtWhenExact=()=>'', renderEgrn=()=>{{}};
const pending=[];
function askJson(url,opts){{return new Promise((resolve,reject)=>pending.push({{url,resolve,reject,opts}}))}}
{functions}
let [a,b,c]={json.dumps([a,b,c])};
assert.deepEqual([egrnKey(a),egrnKey(b),egrnKey(c)],{json.dumps(keys)});
assert.equal(egrnKey({json.dumps(projected)}),{json.dumps(projected["egrn_store_key"])});
assert.equal(egrnKey({{...a,egrn_store_key:undefined}}),'');
async function run(){{
 state.selected=a;const aa=loadEgrnStore();
 state.selected=b;const bb=loadEgrnStore();
 pending[1].resolve({{egrn:{{name:'B'}}}});await bb;
 pending[0].resolve({{egrn:{{name:'A'}}}});await aa;
 assert.equal(state.egrnStore.view.name,'B');
 state.selected=a;const ua=uploadEgrn();
 state.selected=b;const ub=uploadEgrn();
 pending[3].resolve({{egrn:{{name:'B upload'}}}});await ub;
 pending[2].resolve({{egrn:{{name:'A upload'}}}});await ua;
 assert.equal(state.egrnStore.view.name,'B upload');
}}
run().catch(e=>{{console.error(e);process.exit(1)}});
"""
    r=subprocess.run(["node","-e",js],capture_output=True,text=True)
    assert r.returncode==0,r.stderr


def test_only_confirmed_current_quote_prefills_existing_model():
    from auction_search.preset_mapper import build_project_preset
    from auction_search.developaid_mapper import build_developaid_seed
    def lot(platform, initial=None, current=None, stale=False):
        return AuctionLot(source=AuctionSource(platform,"https://example.test/1","1","now"),
            title="КРТ",lot_kind=LotKind.KRT,start_price_rub=initial,current_price_rub=current,
            raw={"discovery_observation":{"verification_state":"stale"}} if stale else {})
    for unqualified in (lot(SourceKind.EFRSB,360_000_000),lot(SourceKind.TORGI_GOV,None,360_000_000),
            lot(SourceKind.ROSELTORG,360_000_000,360_000_000),lot(SourceKind.LOT_ONLINE,None,270_000_000,True)):
        preset=build_project_preset(unqualified)
        assert not preset["auction_import"]["filled_inputs"]
        assert preset["economics"]["purchase_price_mln"]=="TBD"
        assert not preset["economics"]["origins"]
        assert any("Текущая цена входа не подтверждена" in item for item in preset["open_items"])
    confirmed=build_project_preset(lot(SourceKind.LOT_ONLINE,360_000_000,270_000_000))
    assert confirmed["auction_import"]["filled_inputs"]=={"purchase_price_mln":270}
    assert build_developaid_seed(lot(SourceKind.TORGI_GOV,None,360_000_000))["auction"]["current_price_rub"] is None
    assert build_developaid_seed(lot(SourceKind.LOT_ONLINE,None,270_000_000,True))["auction"]["current_price_rub"] is None

def test_notice_fetch_from_shared_url_cannot_attach_sibling(tmp_path):
    one,two=raw(1,270_000_000),raw(2,340_000_000)
    fetched=AuctionLot(source=AuctionSource(SourceKind.EFRSB,URL,"message#2","now"),
                       title=two["title"],lot_kind=LotKind.KRT)
    result=krt_pipeline.read_notices(match([one],[SITE])["by_site"],
                                    fetch_lot=lambda url: fetched,store_dir=tmp_path)
    assert result["unsupported"]==1 and result["read"]==0
    assert not egrn_store.load(tmp_path,krt_pipeline.store_key(one))["records"]

def test_auction_preset_apply_requires_explicit_manual_price():
    from fastapi.testclient import TestClient
    from main import app
    from auction_search.preset_mapper import build_project_preset
    lot=AuctionLot(source=AuctionSource(SourceKind.EFRSB,URL,"message#1","now"),
                   title="КРТ",lot_kind=LotKind.KRT,start_price_rub=360_000_000)
    preset=build_project_preset(lot)
    client=TestClient(app)
    req={"preset":preset,"inputs":{"purchase_price_mln":987.65},"tep":{}}
    preview=client.post("/api/project-presets/import",json={**req,"mode":"preview"})
    assert preview.status_code==200,preview.text
    data=preview.json()
    assert data["auction_manual_price_required"] and "purchase_price_mln" not in data["inputs"]
    assert any(n["input_key"]=="purchase_price_mln" and n["input_unit"]=="млн ₽" and n["origin"]=="tbd" for n in data["notes"])
    for value in (None,0,-1,True,"270"):
        response=client.post("/api/project-presets/import",json={**req,"mode":"apply","filled":{"purchase_price_mln":value}})
        assert response.status_code==400,response.text
    good=client.post("/api/project-presets/import",json={**req,"mode":"apply","filled":{"purchase_price_mln":270}})
    assert good.status_code==200,good.text
    assert good.json()["applied_inputs"]["purchase_price_mln"]==270
    lot.current_price_rub=250_000_000
    confirmed=client.post("/api/project-presets/import",json={**req,"preset":build_project_preset(lot),"mode":"apply"})
    assert confirmed.status_code==200,confirmed.text
    assert confirmed.json()["applied_inputs"]["purchase_price_mln"]==250
