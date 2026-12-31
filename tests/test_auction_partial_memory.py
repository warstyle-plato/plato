"""Regression: partial collection is not proof of disappearance."""
from datetime import datetime, timezone
from pathlib import Path
import subprocess
from auction_search.krt_reconciliation import lot_url_key
from auction_search.krt_tenders import asking_price_mln
from market_search.krt_registry import KrtRegistry
from auction_search.models import AuctionLot, AuctionSource, LotKind, SourceKind

def test_partial_and_out_of_order_keep_links_without_false_refresh(monkeypatch, tmp_path):
    import market_search.krt_registry as module
    now = datetime(2098, 1, 1, tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(module.time, "time", lambda: now)
    reg = KrtRegistry(tmp_path)
    a = {"url":"https://www.roseltorg.ru/procedure/COM123/1","deadline":"2099-01-01","price_rub":100,"price_basis":"current_price_rub"}
    b = {"url":"https://www.roseltorg.ru/procedure/COM456/1","deadline":"2099-01-01","price_rub":50,"price_basis":"current_price_rub"}
    def scan(at, lots, checks={}):
        reg.remember_tender_lots({"site":lots}, {"at":at,"checks":checks,"all_sources":True})
        return {x["url"]:x for x in reg.tender_lots_known()["site"]["lots"]}
    full = scan(now-300, [a,b])
    assert full[b["url"]]["verification_state"] == "verified"
    partial = scan(now-40, [a], {b["url"]:{"state":"unread","reason":"429"}})
    assert partial[b["url"]]["last_verified_at"] == now-300
    assert partial[b["url"]]["last_checked_at"] == now-40
    assert partial[b["url"]]["verification_state"] == "stale"
    assert asking_price_mln(partial.values()) == .0001
    late = scan(now-100, [dict(a,price_rub=1), b])
    assert late == partial
    unknown = scan(now-20,[a],{b["url"]:{"state":"excluded","reason":"срок не назван"}})
    assert b["url"] in unknown
    confirmed = scan(now-10,[a],{b["url"]:{"state":"excluded","confirmed_exclusion":True}})
    assert b["url"] not in confirmed
    scan(now-15,[a,b])
    assert b["url"] not in {x["url"] for x in reg.tender_lots_known()["site"]["lots"]}

def test_known_expired_removed_and_unknown_retained(monkeypatch,tmp_path):
    import market_search.krt_registry as module
    now = datetime(2098,1,1,tzinfo=timezone.utc).timestamp()
    monkeypatch.setattr(module.time,"time",lambda:now)
    reg=KrtRegistry(tmp_path)
    a={"url":"https://www.roseltorg.ru/procedure/COM1/1","deadline":"2097-01-01"}
    b={"url":"https://www.roseltorg.ru/procedure/COM2/1","deadline":""}
    reg.remember_tender_lots({"site":[a,b]})
    reg.remember_tender_lots({}, {"at":now,"checks":{},"all_sources":True})
    assert [l["url"] for l in reg.tender_lots_known()["site"]["lots"]] == [b["url"]]
    assert reg.tender_lots_known()["site"]["lots"][0]["verification_state"]=="unverified"

def test_rights_distinguished_and_alphanumeric_alias():
    assert lot_url_key("https://roseltorg.ru/procedure/COM21102600084") == lot_url_key("https://www.roseltorg.ru/procedure/COM21102600084/1")
    def lot(kind,title,source=SourceKind.ROSELTORG):
        return AuctionLot(source=AuctionSource(source,"https://example.test/1","1","2026-12-23T00:00:00Z","fixture"),
                          lot_kind=kind,title=title,cadastral_numbers=["77:17:0120316:70997"])
    maip=lot(LotKind.LAND_LEASE,"Право заключения договора о реализации масштабного инвестиционного проекта")
    other=lot(LotKind.LAND_LEASE,"Право аренды земельного участка")
    sale=lot(LotKind.LAND_SALE,"Продажа земельного участка")
    copy=lot(LotKind.LAND_LEASE,maip.title,SourceKind.TORGI_GOV)
    assert len({maip.canonical_key,other.canonical_key,sale.canonical_key})==3
    assert copy.canonical_key!=maip.canonical_key

def test_actual_filter_reset_does_not_discover():
    import page_blocks
    source=Path(__file__).resolve().parents[1]/"auction_search"/"ui.py"
    text=source.read_text()
    functions=["lotMatchesKind","landMinSqm","allAuctionLots","areaSelection","landAreaKnown","landAreaUnsure","landInDeal","filter","renderAuctionFilterNote","resetAuctionFilters"]
    js="\n".join(page_blocks.function(n,text) for n in functions)
    script=r"""
const assert=require('node:assert/strict');
const state={lots:Array.from({length:31},(_,i)=>({title:'Контрольный '+i,lot_kind:'land_lease',origin:'city',land_area_sqm:6000,source:{lot_url:'https://example.test/'+i}})),auctionKinds:new Set(),finished:{on:false}};
const ui={search:{value:''},origin:{value:'bankruptcy'},landMinHa:{value:''},auctionFilterNote:{style:{}},auctionFilterSummary:{},auctionFilterReset:{}};
const $=id=>ui[id],lotFamilies=()=>[],renderAreaNote=()=>{},renderFinishedNote=()=>{},renderRows=()=>{},stats=()=>{},loadSheet=()=>{},kindLabel=x=>x,syncAuctionKindBoxes=()=>{},updateAuctionKindLabel=()=>{};
const NO_PARCEL_KINDS=new Set(['equity_stake','other']);
function discover(){throw new Error('reset called external scan')}
filter();assert.equal(state.filtered.length,0);assert.ok(ui.auctionFilterSummary.textContent.includes('Ноль в таблице вызван фильтрами'));
resetAuctionFilters();assert.equal(state.filtered.length,31);
ui.landMinHa.value='1';filter();assert.equal(state.filtered.length,0);assert.ok(ui.auctionFilterSummary.textContent.includes('После площади: 0'));
"""
    done=subprocess.run(["node","-"],input=js+script,text=True,capture_output=True)
    assert done.returncode==0,done.stderr


def test_catalogue_partial_failure_and_terminal(tmp_path):
    from auction_search.catalogue_memory import merge
    t = datetime(2098,1,1,tzinfo=timezone.utc).timestamp()
    def lot(n):
        return {'source':{'lot_url':f'https://example.test/{n}'},'application_deadline':'2099-01-01',
                'status':'APPLICATIONS_SUBMISSION','start_price_rub':100,'main_selection':True}
    a,b=lot('a'),lot('b')
    def save(rows,at,checks={},source='all',noise=False):
        return merge(tmp_path,source,noise,rows,checks,at=at,now=t)
    def lookup(rows):return {r['source']['lot_url']:r for r in rows}
    assert len(save([a,b],t-300))==2
    rows=lookup(save([a],t-40)); old=rows[b['source']['lot_url']]
    assert old['verification_state']=='stale' and old['last_verified_at']==t-300 and not old['main_selection']
    assert old['status']=='Актуальность не подтверждена'
    assert not save(None,t-30,source='ros') and not save(None,t-30,noise=True)
    assert {r['verification_state'] for r in save(None,t-30)}=={'stale'}
    assert {r['verification_state'] for r in save([b],t-35)}=={'stale'}
    assert lookup(save([a],t-20,{b['source']['lot_url']:{'confirmed_exclusion':True}})).keys()=={a['source']['lot_url']}
    assert lookup(save([a,b],t-25)).keys()=={a['source']['lot_url']}


def test_real_krt_post_returns_memory_even_for_empty_request(tmp_path, monkeypatch):
    import time
    from test_a_decision_site_can_be_on_tender import _client, SLUG, TEAM_KEY
    monkeypatch.setenv("MARKET_CABINET_KEY",TEAM_KEY)
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    from market_search.krt_registry import KrtRegistry
    registry=KrtRegistry(tmp_path)
    a={'url':'https://www.roseltorg.ru/procedure/COM1/1','deadline':'2099-01-01','price_rub':1000000}
    b={'url':'https://www.roseltorg.ru/procedure/COM2/1','deadline':'2099-01-01','price_rub':500000}
    now=time.time()
    registry.remember_tender_lots({SLUG:[a,b]},{'at':now-20,'all_sources':True})
    registry.remember_tender_lots({SLUG:[a]},{'at':now-10,'all_sources':True})
    client=_client(tmp_path)
    response=client.post('/auctions/krt/tenders',json={'lots':[]})
    assert response.status_code==200
    d=response.json(); assert d['links_authoritative'] and len(d['by_site'][SLUG])==2
    registry.remember_tender_lots({}, {'at':now,'all_sources':True,'checks':{r['url']:{'confirmed_exclusion':True} for r in [a,b]}})
    d=client.post('/auctions/krt/tenders',json={'lots':[]}).json()
    assert d['by_site'][SLUG]==[] and d['links_authoritative']


def test_actual_krt_ui_uses_authoritative_empty_and_unverified_is_not_live():
    import page_blocks
    from auction_search.krt_tenders import LIVE_LOT_SCRIPT
    source=(Path(__file__).resolve().parents[1]/'auction_search'/'ui.py').read_text()
    js=LIVE_LOT_SCRIPT+'\n'+page_blocks.function('krtLots',source)+'\n'+page_blocks.function('krtLiveLot',source)
    tail='''const assert=require('node:assert/strict');let state={krtTenders:{s:[]},krtTendersAuthoritative:true};
const a={url:'A',deadline:'2099-01-01',deadline_iso:'2099-01-01T10:00:00+03:00'};
const site={slug:'s',tender_lots:[a]};assert.deepEqual(krtLots(site),[]);assert.equal(krtLiveLot(site),null);
state.krtTenders.s=[{...a,verification_state:'unverified'}];assert.equal(krtLiveLot(site),null);
state.krtTenders.s=[{...a,verification_state:'verified',last_verified_at:1},{...a,url:'B',verification_state:'stale',last_verified_at:1}];assert.equal(krtLots(site).length,2);assert.equal(krtLiveLot(site).url,'A');'''
    result=subprocess.run(['node','-'],input=js+tail,text=True,capture_output=True)
    assert result.returncode==0,result.stderr


def test_legacy_and_unknown_deadline_retry_and_distinct_procedures(tmp_path):
    from auction_search.krt_reconciliation import expected_lots
    from auction_search.service import AuctionSearchService
    reg=KrtRegistry(tmp_path)
    a={'url':'https://www.roseltorg.ru/procedure/COM1/1','deadline':'2099-01-01','price_rub':1000000}
    b={'url':'https://www.roseltorg.ru/procedure/COM2/1','deadline':None,'price_rub':1000000}
    reg.remember_tender_lots({'site':[a,b]})
    rows=expected_lots(reg.tender_lots_known())
    assert len(rows)==2 and all(r['last_verified_at'] is None for r in rows)
    assert asking_price_mln(rows) is None
    def obj(r, external):return AuctionLot(source=AuctionSource(SourceKind.ROSELTORG,r['url'],external,'now'),lot_kind=LotKind.LAND_LEASE,title='аренда',cadastral_numbers=['77:17:0120316:70997'])
    assert len(AuctionSearchService._deduplicate([obj(a,'COM1'),obj(b,'COM2')]))==2


def test_real_discover_route_keeps_last_known_on_partial_and_failure(tmp_path, monkeypatch):
    from test_the_collection_is_not_cut_by_the_gateway import _app, TEAM_KEY
    from auction_search import api
    from auction_search.service import AuctionSearchService
    from fastapi.testclient import TestClient
    monkeypatch.setenv('MARKET_CABINET_KEY',TEAM_KEY)
    app=_app(tmp_path,monkeypatch,links={});client=TestClient(app,headers={'X-Market-Key':TEAM_KEY})
    def obj(i):
        return AuctionLot(source=AuctionSource(SourceKind.ROSELTORG,f'https://www.roseltorg.ru/procedure/COM{i}/1',f'COM{i}','now'),
                          lot_kind=LotKind.LAND_LEASE,title='Аренда участка',address='Москва',
                          application_deadline='2099-01-01',land_area_sqm=10000,start_price_rub=100)
    a,b=obj(1),obj(2)
    data=[[a,b],[a],RuntimeError('test gateway')]
    def collect(self,**kwargs):
        result=data.pop(0)
        if isinstance(result,Exception):raise result
        return result
    monkeypatch.setattr(AuctionSearchService,'discover_moscow',collect)
    first=client.get('/auctions/discover').json();assert first['count']==2
    second=client.get('/auctions/discover').json();assert second['count']==1 and second['stale_count']==1
    last=client.get('/auctions/discover');assert last.status_code==200,last.text
    assert last.json()['count']==0 and last.json()['stale_count']==2
    assert all(r['status']=='Актуальность не подтверждена' for r in last.json()['lots'])


def test_price_basis_in_real_table_and_xlsx(tmp_path, monkeypatch):
    import io, page_blocks
    from auction_search.api import _web_table, _xlsx
    from openpyxl import load_workbook
    monkeypatch.setenv('DATA_DIR',str(tmp_path))
    source=(Path(__file__).resolve().parents[1]/'auction_search'/'ui.py').read_text()
    js=page_blocks.function('lotPriceBasis',source)
    tail="console.log(JSON.stringify([{start_price_rub:3600000000},{current_price_rub:2790000000},{start_price_rub:3600000000,verification_state:'stale'}].map(lotPriceBasis)))"
    result=subprocess.run(['node','-'],input=js+tail,text=True,capture_output=True,check=True)
    import json
    bases=json.loads(result.stdout)
    assert bases[0]=='начальная (текущая не подтверждена)' and bases[1]=='текущая по источнику' and bases[2].startswith('Ранее:')
    rows=[{'section':'Торги','name':'Лот','price':price,'price_basis':basis} for price,basis in zip([3600000000,2790000000,3600000000],bases)]
    table=_web_table(rows)
    assert [r['cells']['price_basis']['text'] for r in table['rows']]==bases
    book=load_workbook(io.BytesIO(_xlsx(rows)))
    sheet=book.active; headers=[c.value for c in sheet[1]]; idx=headers.index('Основание цены')+1
    assert [sheet.cell(i,idx).value for i in range(2,5)]==bases


def test_efrsb_exact_alias_not_shared_procedure_prefix():
    from test_efrsb_adapter import _registry_lot,_platform_lot
    from auction_search.service import AuctionSearchService
    copy=_registry_lot('nistp.ru','37014-ОТПП',[])
    a=_platform_lot(SourceKind.NISTP,'37014-1',[])
    b=_platform_lot(SourceKind.NISTP,'37014-2',[])
    assert AuctionSearchService._deduplicate([copy,a,b])==[a,b]
    assert len(AuctionSearchService._deduplicate([copy,b]))==2


def test_open_card_refresh_rebinds_without_touching_inputs_or_iframe(tmp_path, monkeypatch):
    import time, page_blocks, json
    from test_a_decision_site_can_be_on_tender import _client, SLUG, TEAM_KEY
    from auction_search.krt_investment_card import krt_investment_card_page
    monkeypatch.setenv('MARKET_CABINET_KEY',TEAM_KEY)
    monkeypatch.setenv('DATA_DIR',str(tmp_path))
    registry=KrtRegistry(tmp_path);client=_client(tmp_path)
    a={'url':'https://www.roseltorg.ru/procedure/COM1/1','title':'Первый лот','deadline':'2099-01-01','price_rub':1000000000}
    b={'url':'https://www.roseltorg.ru/procedure/COM2/1','title':'Второй лот','deadline':'2099-01-01','price_rub':2000000000}
    now=time.time()
    endpoint='/auctions/krt/'+SLUG+'/tender-lots'
    def snapshot(rows,at,checks={}):
        registry.remember_tender_lots({SLUG:rows},{'at':at,'all_sources':True,'checks':checks})
        answer=client.get(endpoint);assert answer.status_code==200,answer.text
        return answer.json()
    first=snapshot([a,b],now-20)
    second=snapshot([a],now-10)
    third=snapshot([],now,{x['url']:{'confirmed_exclusion':True} for x in [a,b]})
    assert len(first['lots'])==2 and len(second['lots'])==2 and third['lots']==[]
    page=krt_investment_card_page(SLUG)
    funcs=['activeTender','applyCardTenderSnapshot','refreshCardTenders','handleCardTenderMessage','operatorInfo','renovationInfo','renderHero','renderEntry','liveTenderLot']
    script='\n'.join(page_blocks.function(n,page) for n in funcs)
    script+='\n'+'\n'.join(page_blocks.constant(n,page) for n in ['esc','safeUrl','num','fmt','SLUG','TENDER_VIEW'])
    source=(Path(__file__).resolve().parents[1]/'auction_search'/'ui.py').read_text()
    script+='\n'+page_blocks.function('syncSelectedKrtTenders',source)
    tail='''const assert=require('node:assert/strict');
const entries={};function $(id){return entries[id]||(entries[id]={value:'',innerHTML:'',textContent:'',classList:{contains:()=>false}})}
const parent={};const window={parent};const location={origin:'https://developaid.test'};let asked=0;
const received=SNAPSHOTS;let next=0;async function get(url){assert.ok(url.endsWith('/tender-lots'));asked++;return received[next++]}
const project={slug:SLUG,name:'Площадка',tender_lots:received[0].lots};TENDER_VIEW={project,rank:{tender_lots:received[0].lots},requirements:{}};
$('priceTarget').value='777777';let entryWrites=0,frameRequests=0;
const state={selectedKrt:project,krt:[project],krtTendersAuthoritative:true,krtTenders:{[SLUG]:received[0].lots}};
function krtEntryHead(x){entryWrites++;return x.tender_lots.map(v=>v.title).join(',')};function krtTenderBlock(x){return x.tender_lots.map(v=>v.verification_state).join(',')}
$('krtPrototypeFrame').src='unchanged';$('krtPrototypeFrame').contentWindow={postMessage(d,origin){assert.equal(origin,location.origin);assert.equal(d.slug,SLUG);frameRequests++}};
(async()=>{await refreshCardTenders();assert.ok($('entry').innerHTML.includes('Первый лот'));assert.ok($('entry').innerHTML.includes('Второй лот'));
state.krtTenders[SLUG]=received[1].lots;syncSelectedKrtTenders();assert.equal($('krtSelectedTenders').innerHTML,'verified,stale');
handleCardTenderMessage({origin:'https://other.test',source:parent,data:{type:'developaid-krt-tenders-changed',slug:SLUG}});assert.equal(asked,1);
handleCardTenderMessage({origin:location.origin,source:parent,data:{type:'developaid-krt-tenders-changed',slug:SLUG}});await TENDER_REFRESH;assert.ok($('entry').innerHTML.includes('сейчас не проверен'));assert.ok($('entry').innerHTML.includes('Первый лот'));
state.krtTenders[SLUG]=[];syncSelectedKrtTenders();handleCardTenderMessage({origin:location.origin,source:parent,data:{type:'developaid-krt-tenders-changed',slug:SLUG}});await TENDER_REFRESH;
assert.equal($('krtSelectedTenders').innerHTML,'');assert.ok(!$('entry').innerHTML.includes('Первый лот'));assert.ok(!$('flags').innerHTML.includes('Идут торги'));assert.equal($('priceTarget').value,'777777');assert.equal($('krtPrototypeFrame').src,'unchanged');assert.equal(state.selectedKrt,project);assert.equal(frameRequests,2);
})().catch(e=>{console.error(e);process.exit(1)});'''
    tail=tail.replace('SNAPSHOTS',json.dumps([first,second,third],ensure_ascii=False))
    result=subprocess.run(['node','-'],input=script+'\n'+tail,text=True,capture_output=True)
    assert result.returncode==0,result.stderr


def test_efrsb_real_route_preserves_old_observation_and_same_message_siblings(tmp_path, monkeypatch):
    import copy,time
    from test_efrsb_adapter import FakeClient,moscow_routes,adapter_after_harvest
    from test_the_collection_is_not_cut_by_the_gateway import _app, TEAM_KEY
    from auction_search.adapters import efrsb
    from auction_search import api
    from auction_search.lot_notes import LotNotes
    from fastapi.testclient import TestClient
    monkeypatch.setenv('MARKET_CABINET_KEY',TEAM_KEY)
    adapter=adapter_after_harvest(tmp_path,FakeClient(moscow_routes()));adapter.discover_moscow()
    store=efrsb.load_store(adapter.store_path);run=store['runs']['live'];finish=run['finished_at']
    entry=next(v for v in store['biddings'].values() if (v.get('row') or {}).get('number')=='3031-ОТПП-1')
    second=copy.deepcopy(entry['lots'][0]);second['number']=2;second['startPrice']=1230000000;entry['lots'].append(second)
    efrsb.save_store(store,adapter.store_path)
    state=['running'];monkeypatch.setattr(efrsb,'ensure_fresh',lambda *a,**kw:state[0]);monkeypatch.setattr(api,'_discovery_adapters',lambda source:[adapter])
    client=TestClient(_app(tmp_path,monkeypatch,links={}),headers={'X-Market-Key':TEAM_KEY});url='/auctions/discover?source=efrsb'
    def read():
        r=client.get(url);assert r.status_code==200,r.text;return r.json()
    stale=read();assert stale['count']==0 and stale['stale_count']==2
    assert {r['start_price_rub'] for r in stale['lots']}=={3600000000,1230000000}
    assert all(r['last_verified_at']==finish for r in stale['lots'])
    assert LotNotes(tmp_path/'market').lots()=={}
    state[0]='fresh';fresh=read();assert fresh['count']==2 and fresh['stale_count']==0
    assert len({r['source']['external_lot_id'] for r in fresh['lots']})==2
    assert all(r['last_verified_at']==finish for r in fresh['lots'])
    # only second sibling now terminal, same message URL; exact lot tombstone must not remove #1
    entry['lots'][1]['status']={'code':'Finished','name':'Завершено'};run['finished_at']=finish+1;efrsb.save_store(store,adapter.store_path)
    final=read();assert final['count']==1 and final['stale_count']==0
    assert final['lots'][0]['source']['external_lot_id'].endswith('#1')
    assert final['lots'][0]['start_price_rub']==3600000000


def test_efrsb_ingest_exact_selected_sibling_and_fail_closed(tmp_path, monkeypatch):
    import copy
    from test_efrsb_adapter import FakeClient,moscow_routes,adapter_after_harvest,answer,OWNER_LINK
    from test_the_collection_is_not_cut_by_the_gateway import _app, TEAM_KEY
    from auction_search.adapters import efrsb
    from auction_search import api
    from fastapi.testclient import TestClient
    monkeypatch.setenv('MARKET_CABINET_KEY',TEAM_KEY)
    adapter=adapter_after_harvest(tmp_path,FakeClient(moscow_routes()));adapter.discover_moscow()
    store=efrsb.load_store(adapter.store_path)
    entry=next(v for v in store['biddings'].values() if (v.get('row') or {}).get('number')=='3031-ОТПП-1')
    second=copy.deepcopy(entry['lots'][0]);second['number']=2;second['startPrice']=1230000000
    second['tradeObject']='Земельный участок, продажа, Москва, кадастровый номер 77:17:0120316:70997, площадь 10000 кв.м.'
    entry['lots'].append(second);efrsb.save_store(store,adapter.store_path)
    message=answer('message_25074336.json');table=message['content']['messageInfo']['messageContent']['lotTable']
    sibling=copy.deepcopy(table[0]);sibling.update(order=2,startPrice=1230000000,description=second['tradeObject']);table.append(sibling)
    monkeypatch.setattr(efrsb,'Client',lambda **kw:FakeClient({'bankruptcy-messages/5ea9be17-d759-407d-9802-1644c8b27f76':message}))
    monkeypatch.setattr(api,'_adapter_for',lambda url:adapter)
    app=_app(tmp_path,monkeypatch,links={});client=TestClient(app,headers={'X-Market-Key':TEAM_KEY})
    # No live NSPD request in isolated fixture.
    import sys
    for name in ('main_legacy','developaid_core'):
        module=sys.modules.get(name)
        if module and hasattr(module,'_land_lot_context'):
            monkeypatch.setattr(module,'_land_lot_context',lambda cads:{'land_parcels':[{'cadastral_number':'77:17:0120316:70997'}]})
    def ingest(**kw):return client.post('/auctions/ingest',json={'url':OWNER_LINK,'source_platform':'efrsb','enrich_krt_documents':False,**kw})
    selected=ingest(external_lot_id='3031-ОТПП-1#2'); assert selected.status_code==200,selected.text
    d=selected.json(); assert d['lot']['source']['external_lot_id']=='3031-ОТПП-1#2'
    assert d['lot']['start_price_rub']==1230000000 and d['lot']['current_price_rub'] is None
    assert d['developaid_seed']['auction']['start_price_rub']==1230000000
    assert d['project_preset']['sources']['auction_lot_id']=='3031-ОТПП-1#2'
    assert d['project_preset_import']['filled_inputs']=={}
    assert d['project_preset']['auction_import']['price_basis']=='start_price_rub'
    assert d['lot']['lot_kind']==d['screening']['legal_structure']==d['project_preset']['auction_import']['legal_structure']
    for kw in ({},{'external_lot_id':'wrong#2'},{'external_lot_id':'3031-ОТПП-1#3'},{'external_lot_id':'3031-ОТПП-1#2','lot_kind':'krt'}):
        r=ingest(**kw);assert r.status_code==422,(kw,r.text)
        assert 'project_preset' not in r.json()
    direct=ingest(external_lot_id='25074336#2');assert direct.status_code==200 and direct.json()['lot']['start_price_rub']==1230000000


def test_efrsb_shared_old_note_is_not_reused_or_queued(tmp_path, monkeypatch):
    from auction_search import api
    from auction_search.lot_notes import LotNotes, NOTES_SCHEMA_VERSION, SHARED_MESSAGE_NOTE
    from market_search.http import save_json
    from test_efrsb_adapter import OWNER_LINK
    from openpyxl import load_workbook
    import io,time
    monkeypatch.setenv('DATA_DIR',str(tmp_path));notes=LotNotes(tmp_path/'market')
    # Legacy ambiguous record remains archived untouched, but never appears in another row.
    save_json(notes.lots_path,{'schema_version':NOTES_SCHEMA_VERSION,'lots':{OWNER_LINK:{'url':OWNER_LINK,'title':'SECOND','requested_at':int(time.time()),'application_deadline_iso':'2099-01-01T12:00:00+03:00'}}})
    notes.save_note(OWNER_LINK,{'text':'SECOND NOTE 1.23bn','asked_at':int(time.time())})
    rows=[{'section':'Торги','name':f'Lot {i}','url':OWNER_LINK,'source_platform':'efrsb','external_lot_id':f'3031#{i}','price':p} for i,p in [(1,3600000000),(2,1230000000)]]
    assert notes.request(rows)==0 and notes.remember_lots(rows)==0
    assert notes.queue()==[] and notes.note(OWNER_LINK) is None
    assert notes.notes()[OWNER_LINK]['text']=='SECOND NOTE 1.23bn'
    table=api._web_table(rows)
    cells=[r['cells']['plato_comment'] for r in table['rows']]
    assert all(c['text']==SHARED_MESSAGE_NOTE and c['ready'] is False and c['request_available'] is False for c in cells)
    ws=load_workbook(io.BytesIO(api._xlsx(rows))).active
    text=' '.join(str(c.value) for row in ws.iter_rows() for c in row)
    assert 'SECOND NOTE' not in text and SHARED_MESSAGE_NOTE in text


def test_selected_sibling_ui_requests_exact_identity_and_modal_key():
    import page_blocks
    source=(Path(__file__).resolve().parents[1]/'auction_search'/'ui.py').read_text()
    funcs='\n'.join(page_blocks.function(n,source) for n in ['ingest','renderLotModalNote','allAuctionLots','auctionRowKey'])
    tail='''const assert=require('node:assert/strict');
const url='https://fedresurs.ru/bankruptmessages/abc';const first={source:{lot_url:url,platform:'efrsb',external_lot_id:'trade#1'},lot_kind:'land_lease'},second={source:{lot_url:url,platform:'efrsb',external_lot_id:'trade#2'},lot_kind:'land_sale'};
const state={selected:second,lots:[first],finished:{on:true,lots:[second]},sheet:{openUrl:'key2',rows:[{rowKey:'key1',url,lot:first},{rowKey:'key2',url,lot:second}]}};
const b={};const box={querySelector:()=>null};const $=id=>id==='lotModalNote'?box:b;
let sent=null,rendered=null;
async function askJson(path,opt){assert.equal(path,'/auctions/ingest');sent=JSON.parse(opt.body);return {lot:{source:{external_lot_id:sent.external_lot_id},cadastral_numbers:[]}}}
function renderAnalysis(d){rendered=d};function renderEgrn(){};function lotModalNoteHtml(r){return r.lot.source.external_lot_id}
(async()=>{assert.equal(allAuctionLots().length,2);renderLotModalNote();assert.equal(box.innerHTML,'trade#2');await ingest();assert.equal(sent.external_lot_id,'trade#2');assert.equal(sent.source_platform,'efrsb');assert.equal(sent.lot_kind,'land_sale');assert.equal(rendered.lot.source.external_lot_id,'trade#2');})().catch(e=>{console.error(e);process.exit(1)});'''
    r=subprocess.run(['node','-'],input=funcs+'\n'+tail,text=True,capture_output=True)
    assert r.returncode==0,r.stderr


def test_shared_message_identical_siblings_remain_distinct_in_table_and_xlsx(tmp_path, monkeypatch):
    import io, page_blocks, json
    from auction_search import api, export_columns
    from openpyxl import load_workbook
    from test_efrsb_adapter import OWNER_LINK
    monkeypatch.setenv('DATA_DIR',str(tmp_path))
    # Use the actual browser export payload, rather than fabricating a schema
    # which the UI might not submit. Identical non-identity fields on purpose.
    source=(Path(__file__).resolve().parents[1]/'auction_search'/'ui.py').read_text()
    payload_fn=page_blocks.function('exportPayload',source)
    tail='''const state={krtRequirements:{}};function lotPriceBasis(){return 'начальная'};function lotScore(){return {score:1,label:'x'}};function kindLabel(x){return x};function krtRequirementTotals(){return {demolition:{},conditional:{},reconstruction:{},preservation:{}}}
const common={title:'Один лот',cadastral_numbers:['77:17:0120316:70997'],lot_kind:'land_sale',start_price_rub:1230000000};
const rows=['3031-ОТПП-1#1','3031-ОТПП-1#2'].map(external_lot_id=>({...common,source:{platform:'efrsb',lot_url:LINK,external_lot_id}}));console.log(JSON.stringify(exportPayload(rows,'auctions')));'''
    r=subprocess.run(['node','-'],input=payload_fn+'\n'+tail.replace('LINK',json.dumps(OWNER_LINK)),text=True,capture_output=True,check=True)
    rows=json.loads(r.stdout);assert rows[0]['name']==rows[1]['name'] and rows[0]['url']==rows[1]['url']
    ids=['3031-ОТПП-1#1','3031-ОТПП-1#2']
    table=api._web_table(rows)
    assert [r['cells']['source_platform']['text'] for r in table['rows']]==['efrsb','efrsb']
    assert [r['cells']['external_lot_id']['text'] for r in table['rows']]==ids
    assert [r['cells']['url']['href'] for r in table['rows']]==[OWNER_LINK,OWNER_LINK]
    ws=load_workbook(io.BytesIO(api._xlsx(rows))).active;headers=[c.value for c in ws[1]]
    assert headers==[c.title for c in export_columns.AUCTION_COLUMNS]
    assert headers[-3:]==['Источник','Площадка (код)','Идентификатор лота']
    assert [ws.cell(i,len(headers)).value for i in [2,3]]==ids
    assert [ws.cell(i,len(headers)-1).value for i in [2,3]]==['efrsb','efrsb']
    assert [ws.cell(i,len(headers)-2).hyperlink.target for i in [2,3]]==[OWNER_LINK,OWNER_LINK]


def test_actual_load_sheet_uses_same_identity_as_catalogue_and_modal():
    import page_blocks
    source=(Path(__file__).resolve().parents[1]/'auction_search'/'ui.py').read_text()
    names=['auctionRowKey','allAuctionLots','exportPayload','loadSheet','openLotModal','renderLotModalNote']
    funcs='\n'.join(page_blocks.function(n,source) for n in names)
    tail='''const assert=require('node:assert/strict');
const url='https://www.roseltorg.ru/procedure/123/1', src={platform:'roseltorg',external_lot_id:'123-1',lot_url:url};
const active={source:src,title:'Одинаковый лот',lot_kind:'land_lease'},finished={source:src,title:'Одинаковый лот',lot_kind:'land_sale'};
const same={...active};const noId={source:{lot_url:'https://example.test/legacy'}};
const state={lots:[active],finished:{on:true,lots:[same,finished]},sheet:{seq:0,columns:[],rows:[]},krtRequirements:{}};
const slots={};function $(id){return slots[id]||(slots[id]={style:{},classList:{add(){},remove(){}},querySelector:()=>null,appendChild(){},parentNode:{insertBefore(){}}})}
const document={createComment(){return{}},body:{classList:{add(){}}}},history={pushState(){}};
function lotPriceBasis(){return 'начальная'};function lotScore(){return {score:1,label:'x'}};function kindLabel(x){return x};function krtRequirementTotals(){return {demolition:{},conditional:{},reconstruction:{},preservation:{}}}
let sent=null,selected=null;
async function askJson(path,opt){assert.equal(path,'/auctions/table');sent=JSON.parse(opt.body);return {columns:[],rows:sent.rows.map(row=>({url:row.url,cells:{plato_comment:{text:'note:'+row.type}}})),may_request_notes:false}}
function renderSheet(){};function selectLot(l){selected=l};function lotModalNoteHtml(r){return r.cells.plato_comment.text};
(async()=>{assert.equal(auctionRowKey(noId),'https://example.test/legacy');const rows=allAuctionLots();assert.deepEqual(rows,[active,finished]);state.filtered=rows;
 await loadSheet();assert.equal(state.sheet.rows.length,2);assert.notEqual(state.sheet.rows[0].rowKey,state.sheet.rows[1].rowKey);assert.deepEqual(state.sheet.rows.map(r=>r.rowKey),rows.map(auctionRowKey));
 assert.equal(sent.rows[1].external_lot_id,'123-1');assert.equal(sent.rows[1].source_platform,'roseltorg');assert.equal(sent.rows[1].url,url);assert.notEqual(sent.rows[0].type,sent.rows[1].type);
 openLotModal(state.sheet.rows[1]);assert.equal(selected,finished);assert.equal($('lotModalNote').innerHTML,'note:land_sale');
 await loadSheet();renderLotModalNote();assert.equal($('lotModalNote').innerHTML,'note:land_sale');
 openLotModal(state.sheet.rows[0]);assert.equal(selected,active);assert.equal($('lotModalNote').innerHTML,'note:land_lease');
})().catch(e=>{console.error(e);process.exit(1)});'''
    r=subprocess.run(['node','-'],input=funcs+'\n'+tail,text=True,capture_output=True)
    assert r.returncode==0,r.stderr


def test_watchdog_supplies_unverified_lot_to_refresh(tmp_path, monkeypatch, offline_krt_catalogue):
    from urllib.parse import urlsplit
    from fastapi.testclient import TestClient
    from playwright.sync_api import sync_playwright, expect
    from browser import chromium_or_skip
    from test_the_collection_is_not_cut_by_the_gateway import _app, TEAM_KEY
    from auction_search.service import AuctionSearchService

    monkeypatch.setenv("MARKET_CABINET_KEY", TEAM_KEY)
    monkeypatch.setenv("AUCTION_KRT_NOTICES", "0")
    app = _app(tmp_path, monkeypatch, links={})
    client = TestClient(app, headers={"X-Market-Key": TEAM_KEY})
    budgets = []

    def collect(self, *, budget_seconds, **kw):
        budgets.append(budget_seconds)
        return [AuctionLot(source=AuctionSource(SourceKind.ROSELTORG,
                f"https://www.roseltorg.ru/procedure/COM{i}/1", f"COM{i}/1", "now"),
                lot_kind=LotKind.LAND_LEASE, title=f"Аренда участка {i}", address="Москва",
                application_deadline="2099-01-01", land_area_sqm=10000, start_price_rub=100)
                for i in ([1, 2] if len(budgets) == 1 else [1])]

    monkeypatch.setattr(AuctionSearchService, "discover_moscow", collect)
    app.state.krt_tender_links_collect()
    answers = []

    def serve(route):
        path = urlsplit(route.request.url)
        if path.path in ("/auctions", "/auctions/discover"):
            response = client.get(path.path, params=path.query)
            if path.path.endswith("/discover"):
                answers.append(response.json())
            route.fulfill(status=response.status_code, content_type=response.headers["content-type"],
                          body=response.content)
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
            assert budgets == [300, 40]
            result = answers[-1]
            assert (result["count"], result["stale_count"]) == (1, 1)
            assert result["lots"][1]["verification_state"] == "stale"
            assert result["lots"][1]["main_selection"] is False
            expect(page.locator("#sCount")).to_have_text("1")
        finally:
            browser.close()


def test_overlapping_watchdog_supplements_only_missing_unconfirmed_rows(tmp_path):
    from auction_search.catalogue_memory import merge

    a, b, c = [{"url": "https://example.test/" + n} for n in "abc"]
    merge(tmp_path, "all", False, [a], {c["url"]: {"confirmed_exclusion": True}}, at=950, now=950)
    merge(tmp_path, "all", False, [dict(a, title="old"), b, c], {}, at=800, now=990, background=True)
    rows = merge(tmp_path, "all", False, [], {}, at=1000, now=1000)
    assert [(r["url"], r["last_verified_at"]) for r in rows] == [(a["url"], 950), (b["url"], 800)]
    assert all(r["verification_state"] == "stale" and "title" not in r for r in rows)
