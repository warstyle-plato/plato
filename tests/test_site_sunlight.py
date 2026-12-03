"""Preliminary solar screening: geometry, missing data, sources and job boundary."""
from __future__ import annotations

import copy
import json
import math
from datetime import datetime,timezone,timedelta
from pathlib import Path
from concurrent.futures import Future

import pytest

import developaid_site_sunlight as s


def merc(lon=37.6,lat=55.75):
    return s.lonlat_to_mercator(lon,lat)


def payload(**changes):
    x,y=merc();k=math.cos(math.radians(55.75))
    def ring(x0,y0,x1,y1):return [[x+x0/k,y+y0/k],[x+x1/k,y+y0/k],[x+x1/k,y+y1/k],[x+x0/k,y+y1/k]]
    data={'rings_merc':[ring(-20,-20,20,20)],'buildings':[],
          'date':'2026-04-22','timezone_offset_minutes':180,'cadastral_numbers':['77:01:0004021:1']}
    data.update(changes);return data


def building(ident='N1',rings=None,height=20,estimated=False):
    rings=rings or [[[35,-10],[45,-10],[45,10],[35,10]]]
    return {'id':ident,'label':'Соседнее здание','rings':rings,'polygons':s.polygon_topology(rings),
            'height_m':height,'height_source':'fixture height' if height is not None else 'missing',
            'height_estimated':estimated,'levels':None,'proposed':False,'source_url':'https://example.test/record'}


def neighbors(bs=None,**changes):
    d={'source':'Проверочный источник','complete':True,'buildings':[building()] if bs is None else bs,
       'warnings':[],'fetched_at':'2026-04-22T00:00:00Z','sources':[]};d.update(changes);return d


def test_true_sun_position_matches_independent_astral_reference_values():
    # Public Moscow city coordinate, independently evaluated by Astral without
    # refraction. This is not a screenshot/constant copied from our algorithm.
    dt=datetime(2026,4,22,12,tzinfo=timezone(timedelta(hours=3)))
    altitude,azimuth=s.solar_position(55.75,37.6,dt)
    assert altitude==pytest.approx(46.1633746396,abs=.02)
    assert azimuth==pytest.approx(170.052582682,abs=.05)
    # The same instant with another timezone must not rotate the sun.
    assert s.solar_position(55.75,37.6,dt.astimezone(timezone.utc))==(altitude,azimuth)
    with pytest.raises(ValueError):s.solar_position(55.75,37.6,datetime(2026,4,22,12))


def test_shadow_direction_size_and_concave_counterexample():
    r=[[[10,-5],[20,-5],[20,5],[10,5]]]
    assert s.shadow_contains((0,0),r,-20,0)
    assert not s.shadow_contains((-11,0),r,-20,0)
    assert not s.shadow_contains((0,0),r,20,0)
    notch=[[[0,0],[20,0],[20,5],[5,5],[5,20],[0,20]]]
    assert not s.shadow_contains((12,12),notch,-10,0)
    assert s.shadow_contains((-2,12),notch,-10,0)
    # A convex envelope would falsely shade (12,12).
    assert len(s.sweep_parts(notch,-10,0))==8


def test_holes_islands_overlapping_outers_and_area_are_preserved():
    outer=[[0,0],[20,0],[20,20],[0,20]];hole=[[5,5],[15,5],[15,15],[5,15]]
    assert s.compound_area([outer,hole])==300
    assert not s.point_in_rings((10,10),[outer,hole])
    assert not s.shadow_contains((10,10),[outer,hole],0,0)
    assert s.shadow_contains((6,10),[outer,hole],5,0)
    assert not s.shadow_contains((12,10),[outer,hole],5,0)
    island=[[8,8],[12,8],[12,12],[8,12]]
    assert s.compound_area([outer,hole,island])==316
    assert s.point_in_rings((10,10),[outer,hole,island])
    overlap=[[10,0],[30,0],[30,20],[10,20]]
    assert s.compound_area([outer,overlap])==600
    assert s.point_in_rings((15,10),[outer,overlap])
    assert len(s.polygon_topology([outer,overlap]))==2
    assert s.sweep_parts([outer,hole],0,0)[0]==[outer,hole]


def test_mercator_is_converted_to_physical_metres_without_mutating_inputs():
    raw=payload();before=copy.deepcopy(raw);r=s.normalize_request(raw)
    assert r['site']['area_sqm']==pytest.approx(1600,abs=.01)
    assert s.bounds(r['site']['rings'])==pytest.approx((-20,-20,20,20),abs=.001)
    assert raw==before


@pytest.mark.parametrize('change',[
    {'rings_merc':[]},{'rings_merc':[[[0,0],[1,1],[2,2]]]},
    {'rings_merc':[[[0,0],[100,100],[0,100],[100,0]]]},
    {'date':'2026-02-30'},{'date':'2026-4-22'},{'date':'2150-01-01'},
    {'timezone_offset_minutes':181},{'timezone_offset_minutes':900},{'timezone_offset_minutes':True},
    {'clear_site':'false'},{'cadastral_numbers':['../../secret']},{'url':'http://localhost'},
    {'boundary_note':'x'*601},{'boundary_source':{'trusted':True}},
    {'rings_merc':[[[float('nan'),1],[2,2],[3,1]]]},
    {'rings_merc':[[[0,0],[100000,0],[100000,100000],[0,100000]]]},
])
def test_bounded_and_unambiguous_request_validation(change):
    with pytest.raises(s.SunlightProblem):s.normalize_request(payload(**change))


def test_proposed_height_and_count_limits():
    ring=payload()['rings_merc'][0]
    good={'id':'P','label':'Корпус','ring_merc':ring,'storeys':8}
    result=s.normalize_request(payload(buildings=[good]))
    assert result['buildings'][0]['height_m']==24
    assert result['buildings'][0]['height_estimated']
    for field,value in [('storeys',0),('height_m',-1),('height_m',float('inf')),('height_m',351)]:
        with pytest.raises(s.SunlightProblem):s.normalize_request(payload(buildings=[{**good,field:value}]))
    with pytest.raises(s.SunlightProblem):s.normalize_request(payload(buildings=[good,good]))
    with pytest.raises(s.SunlightProblem):s.normalize_request(payload(buildings=[good]*101))


def test_unknown_height_is_not_a_displayed_zero_and_empty_data_is_not_permission():
    r=s.normalize_request(payload());out=s.calculate(r,neighbors([building(height=None)],complete=False))
    assert out['quality']['height_missing']==1
    assert not out['quality']['complete']
    assert all(f['site_existing_shadow_pct'] is None for f in out['frames'])
    assert any(f['model_site_existing_shadow_pct']==0 for f in out['frames'])
    assert out['assessment']['status']=='needs_data'
    assert out['assessment']['general_buildability']=='not_assessed'
    assert out['explanation']['author']=='engine'
    empty=s.calculate(r,neighbors([],complete=False))
    assert not empty['quality']['complete']
    assert all(f['site_existing_shadow_pct'] is None for f in empty['frames'])
    assert empty['assessment']['general_buildability']=='not_assessed'
    assert any('расчётных точек' in t for t in empty['assessment']['missing'])


def test_no_automatic_demolition_and_explicit_clear_site_scenario():
    internal=building(rings=[[[0,0],[10,0],[10,10],[0,10]]])
    a=s.calculate(s.normalize_request(payload()),neighbors([internal]))
    b=s.calculate(s.normalize_request(payload(clear_site=True)),neighbors([internal]))
    assert a['quality']['on_site_count']==1 and a['quality']['on_site_excluded']==0
    assert len(a['buildings'])==1
    assert b['quality']['on_site_count']==1 and b['quality']['on_site_excluded']==1
    assert b['buildings']==[]
    assert any('освобождён' in t for t in b['assumptions'])


def test_new_building_changes_shadows_but_never_infers_window_compliance():
    raw=payload();x,y=merc();k=math.cos(math.radians(55.75))
    raw['buildings']=[{'id':'P','label':'Проект','ring_merc':[[x-5/k,y-25/k],[x+5/k,y-25/k],[x+5/k,y-15/k],[x-5/k,y-15/k]],'height_m':60}]
    north=building(rings=[[[-5,30],[5,30],[5,40],[-5,40]]],height=20)
    out=s.calculate(s.normalize_request(raw),neighbors([north]))
    assert any((f['site_added_shadow_pct'] or 0)>0 for f in out['frames'])
    assert any((f['neighbor_added_shadow_count'] or 0)>0 for f in out['frames'])
    assert out['assessment']['status']=='risk_found'
    assert 'пятно соседнего здания' in ' '.join(out['assessment']['findings'])
    assert 'окна требует' in ' '.join(out['assessment']['findings'])
    assert out['assessment']['general_buildability']=='not_assessed'
    assert all(v['building_id']=='project:P' for f in out['frames'] for v in f['proposed_shadows'])


def test_mo_izhs_normative_gap_is_not_replaced_with_global_four_storey_cap():
    raw=payload(cadastral_numbers=['50:12:0010203:4'])
    out=s.calculate(s.normalize_request(raw),neighbors())
    assert any('1.21' in t and 'индивидуальными' in t for t in out['assessment']['missing'])
    assert any('1.21' in q['name'] for q in out['sources'])
    assert out['assessment']['general_buildability']=='not_assessed'


def osm_payload():
    x,y=37.6,55.75
    return {'elements':[{'type':'way','id':7,'tags':{'building':'apartments','building:levels':'6','addr:street':'Улица','addr:housenumber':'1'},
     'geometry':[{'lon':x,'lat':y},{'lon':x+.0001,'lat':y},{'lon':x+.0001,'lat':y+.0001},{'lon':x,'lat':y}]}],
     'osm3s':{'timestamp_osm_base':'2026-01-01T00:00:00Z'}}


def test_osm_height_provenance_and_source_date_survive_normalization():
    site=s.normalize_request(payload())['site'];out=s.normalize_osm(osm_payload(),site)
    assert out['buildings'][0]['height_m']==18
    assert out['buildings'][0]['height_estimated']
    assert out['source_timestamp']=='2026-01-01T00:00:00Z'
    assert not out['complete']
    bad=osm_payload();bad['elements'][0]['tags']['building:levels']='6;7'
    assert s.normalize_osm(bad,site)['buildings'][0]['height_m'] is None
    h=osm_payload();h['elements'][0]['tags'].update(height='21.5 m')
    result=s.normalize_osm(h,site)['buildings'][0]
    assert result['height_m']==21.5 and not result['height_estimated']


def test_osm_relation_members_are_joined_and_missing_geometry_is_not_silent():
    a={'lon':37.6,'lat':55.75};b={'lon':37.601,'lat':55.75};c={'lon':37.601,'lat':55.751};d={'lon':37.6,'lat':55.751}
    o={'elements':[{'type':'relation','id':9,'tags':{'building':'yes','height':'15'},'members':[
       {'type':'way','ref':1,'role':'outer','geometry':[a,b]},
       {'type':'way','ref':2,'role':'outer','geometry':[c,b]},
       {'type':'way','ref':3,'role':'outer','geometry':[c,d,a]}]}]}
    site=s.normalize_request(payload())['site'];out=s.normalize_osm(o,site)
    assert len(out['buildings'])==1 and len(out['buildings'][0]['rings'][0])==4
    o['elements'][0].pop('members')
    out=s.normalize_osm(o,site)
    assert not out['buildings'] and any('контура' in x for x in out['warnings'])


def test_full_site_envelope_is_used_for_source_query_and_fallback_is_labelled():
    raw=payload();raw['rings_merc'].append([[p[0]+1000,p[1]] for p in raw['rings_merc'][0]])
    req=s.normalize_request(raw);calls=[]
    def nspd(bb):calls.append(('nspd',bb));raise RuntimeError('provider unavailable')
    def osm(bb):calls.append(('osm',bb));return osm_payload()
    out=s.collect_neighbors(req,nspd,osm)
    assert [x[0] for x in calls]==['nspd','osm']
    lo,la=s.mercator_to_lonlat(*raw['rings_merc'][-1][-1]);assert calls[0][1][2]>lo
    assert 'резервный' in out['source'] and not out['complete']
    assert any('provider unavailable' in w for w in out['warnings'])
    assert out['source_timestamp']=='2026-01-01T00:00:00Z'


def test_nspd_source_cap_and_provider_outage_are_not_empty_environment():
    site=s.normalize_request(payload())['site'];one={'cadastral_number':'77:01:0004021:2','address':'Дом','contour_merc':payload()['rings_merc'],'floors':'5'}
    out=s.normalize_nspd([one]*50,site)
    assert not out['complete'] and any('предела' in x for x in out['warnings'])
    out=s.collect_neighbors(s.normalize_request(payload()),lambda _:[],lambda _:{'elements':[]})
    assert out['buildings']==[] and not out['complete']
    assert any('отсутствие' in x or 'отсутствия' in x for x in out['warnings'])


class DeferredExecutor:
    def __init__(self):self.calls=[]
    def submit(self,fn,*args):self.calls.append((fn,args));return Future()
    def run(self):fn,args=self.calls.pop(0);fn(*args)


def test_disk_job_deduplicates_across_workers_and_key_is_not_input_hash(tmp_path):
    ex=DeferredExecutor();calls=[];svc=s.Service(tmp_path,lambda r:calls.append(r) or neighbors(),executor=ex)
    admitted=svc.build(payload());assert admitted['status']=='pending'
    other=s.Service(tmp_path,lambda r:pytest.fail('second collector'),executor=ex)
    assert other.build(payload())==admitted
    assert len(ex.calls)==1 and len(admitted['key'])==40
    assert other.poll(admitted['key'])['status']=='pending'
    ex.run();ready=other.poll(admitted['key']);assert ready['status']=='ready'
    assert ready['result']['key']==admitted['key']
    assert len(calls)==1 and 'created_at' not in ready
    for path in tmp_path.glob('*.json'):assert path.stat().st_mode & 0o077==0


def test_source_cache_is_reused_after_date_change_but_failed_job_can_retry(tmp_path):
    ex=DeferredExecutor();calls=[];svc=s.Service(tmp_path,lambda r:calls.append(r) or neighbors(),executor=ex)
    one=svc.build(payload());ex.run();two=svc.build(payload(date='2026-04-23'));ex.run()
    assert one['key']!=two['key'] and len(calls)==1
    original=s.calculate
    try:
        s.calculate=lambda *args: (_ for _ in ()).throw(s.SunlightProblem('Проверочный отказ'))
        bad=svc.build(payload(date='2026-04-24'));ex.run();assert svc.poll(bad['key'])['status']=='error'
    finally:s.calculate=original
    again=svc.build(payload(date='2026-04-24'));assert again['key']!=bad['key'];ex.run();assert svc.poll(again['key'])['status']=='ready'


def test_pending_budget_path_traversal_expiry_and_disk_retention(tmp_path):
    ex=DeferredExecutor();now=[1000.];svc=s.Service(tmp_path,lambda r:neighbors(),executor=ex,clock=lambda:now[0])
    keys=[]
    for day in ['2026-04-22','2026-04-23','2026-04-24']:keys.append(svc.build(payload(date=day))['key'])
    with pytest.raises(s.SunlightProblem) as e:svc.build(payload(date='2026-04-25'))
    assert e.value.status==429
    for key in ['../secret','a'*39,'Z'*40,'a'*41]:
        with pytest.raises(s.SunlightProblem):svc.poll(key)
    now[0]+=s.PENDING_TTL+1
    assert svc.poll(keys[0])['status']=='error'
    now[0]+=s.JOB_TTL+1
    with pytest.raises(s.SunlightProblem) as e:svc.poll(keys[1])
    assert e.value.status==404
    while ex.calls:ex.run()  # Drain expired work; no new source I/O is run.
    svc.build(payload(date='2026-04-25'))
    assert len(list(tmp_path.glob('job-*.json')))==1


def test_native_routes_are_bounded_async_and_do_not_consume_financial_access(tmp_path,monkeypatch):
    import main
    from fastapi.testclient import TestClient
    core=main.core;ex=DeferredExecutor();svc=s.Service(tmp_path,lambda r:neighbors(),executor=ex)
    monkeypatch.setattr(core,'_SITE_SUNLIGHT_SERVICE',svc)
    monkeypatch.setattr(core,'_core_api_url',lambda path:'')
    monkeypatch.setattr(core,'require_calc_access',lambda *a,**kw:pytest.fail('shadow screening must not consume paid economics access'))
    client=TestClient(core.app)
    resp=client.post('/site-massing/sunlight/build',json=payload());assert resp.status_code==200
    key=resp.json()['key'];assert resp.json()['status']=='pending';assert resp.headers['cache-control']=='private, no-store'
    assert client.get('/site-massing/sunlight/'+key).json()['status']=='pending'
    ex.run();ready=client.get('/site-massing/sunlight/'+key);assert ready.json()['status']=='ready'
    assert client.post('/site-massing/sunlight/build',content=b'x'*(s.MAX_REQUEST_BYTES+1)).status_code==413
    assert client.post('/site-massing/sunlight/build',json=payload(url='http://localhost')).status_code==400
    assert client.get('/site-massing/sunlight/'+'z'*40).status_code==400


def test_neighbor_parcel_signals_are_cadastral_candidates_not_legal_boundaries():
    req=s.normalize_request(payload());x,y=merc();k=req['site']['meters_per_merc']
    rings=[[[x+50/k,y],[x+70/k,y],[x+70/k,y+20/k],[x+50/k,y+20/k]]]
    def rec(n,vri):return {'cadastral_number':f'77:01:0004021:{n}','contour_merc':rings,'permitted_use':vri}
    own={'cadastral_number':'77:01:0004021:1','contour_merc':payload()['rings_merc'],'permitted_use':'Для ИЖС'}
    data=s.normalize_neighbor_parcels([own,rec(2,'Для индивидуального жилищного строительства'),rec(3,'Для садоводства'),
                                    rec(4,'Личное подсобное хозяйство'),rec(5,'Малоэтажная многоквартирная застройка')],req)
    assert data['own_parcels_excluded']==1 and len(data['plots'])==4
    assert [p['vri_signal'] for p in data['plots']]==['mentions_izhs','mentions_gardening','other_or_unclear','other_or_unclear']
    assert data['candidates_count']==2
    assert any('граница' in text.lower() or 'границ' in text.lower() for text in data['missing'])
    n=neighbors();n['cadastral_neighbors']=data;out=s.calculate(req,n)
    assert out['assessment']['general_buildability']=='not_assessed'
    assert any('не подтверждённая граница' in text for text in out['assessment']['findings'])


def test_own_parcel_missing_from_cad_metadata_is_excluded_geometrically():
    raw=payload();raw['rings_merc'].append([[p[0]+150,p[1]] for p in raw['rings_merc'][0]])
    req=s.normalize_request(raw)
    record={'cadastral_number':'77:01:0004021:99','contour_merc':[raw['rings_merc'][1]],'permitted_use':'Для садоводства'}
    out=s.normalize_neighbor_parcels([record],req)
    assert out['own_parcels_excluded']==1 and not out['plots']
    assert not out['complete']


def test_exterior_sample_fallback_is_bounded_partial_and_covers_all_site_extents():
    raw=payload();raw['rings_merc'].append([[p[0]+1000,p[1]+1000] for p in raw['rings_merc'][0]])
    req=s.normalize_request(raw);calls=[]
    def land_point(lat,lon):
        calls.append((lat,lon));x,y=s.lonlat_to_mercator(lon,lat);a=5/req['site']['meters_per_merc']
        return [{'kind':'land','cadastral_number':f'77:01:0004021:{len(calls)+10}',
                 'contour_merc':[[[x-a,y-a],[x+a,y-a],[x+a,y+a],[x-a,y+a]]],
                 'permitted_use':'Для индивидуального жилищного строительства'}]
    out=s.collect_neighbors(req,lambda _:[],lambda _:{'elements':[]},
                           lambda _:(_ for _ in ()).throw(RuntimeError('frame failed')),land_point)
    data=out['cadastral_neighbors']
    assert len(calls)==8 and data['status']=='partial' and not data['complete']
    assert data['evidence_mode']=='point_samples'
    assert all(not s.point_in_rings(q['point'],req['site']['rings']) for q in data['samples'])
    assert all(q['status']=='ok' for q in data['samples'])
    assert max(lon for _,lon in calls)>s.mercator_to_lonlat(*raw['rings_merc'][1][1])[0]
    assert data['candidates_count']>0


def test_point_reply_must_contain_the_requested_point_and_errors_are_not_zero_izhs():
    req=s.normalize_request(payload());wrong={'kind':'land','cadastral_number':'77:01:0004021:7',
                 'contour_merc':payload()['rings_merc'],'permitted_use':'Для ИЖС'}
    out=s.collect_neighbors(req,lambda _:[],lambda _:{'elements':[]},lambda _:[],lambda lat,lon:[wrong])
    data=out['cadastral_neighbors'];assert not data['plots'];assert all(q['unmatched_count']==1 for q in data['samples'])
    assert not data['complete'] and data['status']=='unavailable'
    assert data['candidates_count'] is None and data['fetched_at'] is None
    assert all(q['status']=='error' for q in data['samples'])
    out=s.collect_neighbors(req,lambda _:[],lambda _:{'elements':[]},lambda _:[],
                    lambda *a:(_ for _ in ()).throw(RuntimeError('point source failed')))
    data=out['cadastral_neighbors'];assert data['status']=='unavailable' and data['candidates_count'] is None
    assert all(q['status']=='error' for q in data['samples'])


def test_default_nspd_helper_signature_and_fetch_arguments_are_preserved(monkeypatch):
    import main
    core=main.core;calls=[]
    monkeypatch.setattr(core,'_land_cache_get',lambda key:None)
    monkeypatch.setattr(core,'_land_cache_put',lambda *a:None)
    monkeypatch.setattr(core,'_nspd_features',lambda p:p.get('features',[]))
    monkeypatch.setattr(core,'_land_fetch_json',lambda *a,**kw:calls.append((a,kw)) or {'features':[]})
    core._nspd_search_features('test-default')
    assert 'timeout' not in calls[-1][1]
    core._nspd_search_features('test-bounded',timeout=4)
    assert calls[-1][1]['timeout']==4
    # Existing monkeypatches that only accept a query still work by default.
    monkeypatch.setattr(core,'_nspd_search_features',lambda query:[])
    core._nspd_point_features(55.75,37.6)
    assert 'timeout' not in calls[-1][1]
    point_calls=[]
    monkeypatch.setattr(core,'_nspd_search_features',lambda query,**kw:point_calls.append(kw) or [])
    core._nspd_point_features(55.75,37.6,timeout=4)
    assert point_calls[-1]=={'timeout':4} and calls[-1][1]['timeout']==4


def test_native_render_routes_forward_both_admission_and_poll_to_same_core(monkeypatch):
    import main
    from fastapi.testclient import TestClient
    core=main.core;calls=[];key='a'*40
    monkeypatch.setattr(core,'_core_api_url',lambda path:'https://core.example.test'+path)
    monkeypatch.setattr(core,'_core_post',lambda url,data,timeout:calls.append(('POST',url,data,timeout)) or {'key':key,'status':'pending'})
    monkeypatch.setattr(core,'_land_fetch_json',lambda url,**kw:calls.append(('GET',url,kw)) or {'key':key,'status':'pending'})
    monkeypatch.setattr(core,'_site_sunlight_service',lambda:pytest.fail('Render must not create a local duplicate store'))
    client=TestClient(core.app)
    assert client.post('/site-massing/sunlight/build',json=payload()).json()['key']==key
    assert client.get('/site-massing/sunlight/'+key).json()['status']=='pending'
    assert calls[0][1]=='https://core.example.test/site-massing/sunlight/build'
    assert calls[1][1]=='https://core.example.test/site-massing/sunlight/'+key
    assert calls[0][3]==15 and calls[1][2]['timeout']==15


def test_nspd_source_link_preserves_real_selected_card_and_rejects_injected_url():
    req=s.normalize_request(payload());source={'cadastral_number':'77:01:0004021:9','contour_merc':payload()['rings_merc'],'floors':'5',
        'map_url':'https://nspd.gov.ru/map?thematic=PKK&coordinate_x=4180000&coordinate_y=7500000&selectedCard=9%2C36368%2C77%3A01%3A0004021%3A9'}
    out=s.normalize_nspd([source],req['site'])
    assert out['buildings'][0]['source_url']==source['map_url']
    source['map_url']='javascript:alert(1)';source['nspd_id']='9';source['nspd_layer']='36368'
    link=s.normalize_nspd([source],req['site'])['buildings'][0]['source_url']
    assert link.startswith('https://nspd.gov.ru/map?') and 'selectedCard=' in link and 'coordinate_x=' in link


def test_incomplete_layout_is_machine_readable_and_not_a_whole_project_verdict():
    out=s.calculate(s.normalize_request(payload(layout_buildings_count=2,layout_unplaced_count=1)),neighbors())
    assert out['layout']=={'buildings_count':2,'provided_count':0,'unplaced_count':1,'missing_geometry_count':2}
    assert any('не учтены в тенях' in text for text in out['assessment']['missing'])
    assert out['assessment']['general_buildability']=='not_assessed'
    assert all(f['site_with_project_shadow_pct'] is None and f['site_added_shadow_pct'] is None and f['neighbor_added_shadow_count'] is None for f in out['frames'])
    for change in [{'layout_buildings_count':False},{'layout_unplaced_count':1.5},{'layout_buildings_count':1001}]:
        with pytest.raises(s.SunlightProblem):s.normalize_request(payload(**change))


def test_unavailable_building_counts_are_null_not_zero_missing():
    out=s.calculate(s.normalize_request(payload()),neighbors([],complete=False))
    assert out['quality']['status']=='unavailable'
    assert all(out['quality'][k] is None for k in ('objects_count','height_known','height_estimated','height_missing'))
    assert all(f['site_existing_shadow_pct'] is None for f in out['frames'])


def test_executor_queue_remains_bounded_even_when_pending_tickets_expire(tmp_path):
    ex=DeferredExecutor();now=[1000.];svc=s.Service(tmp_path,lambda r:neighbors(),executor=ex,clock=lambda:now[0])
    for day in ['2026-04-22','2026-04-23','2026-04-24']:svc.build(payload(date=day))
    now[0]+=s.PENDING_TTL+1
    with pytest.raises(s.SunlightProblem) as e:svc.build(payload(date='2026-04-25'))
    assert e.value.status==429 and len(ex.calls)==3
    ex.run()  # Expired queued task does not run source I/O, and frees one slot.
    svc.build(payload(date='2026-04-25'));assert len(ex.calls)==3


def test_unavailable_cadastral_component_can_refresh_after_five_minutes(tmp_path):
    ex=DeferredExecutor();now=[1000.];calls=[]
    def collect(req):
        calls.append(req);n=neighbors();n['cadastral_neighbors']={'status':'unavailable','complete':False,'plots':[],'missing':[]};return n
    svc=s.Service(tmp_path,collect,executor=ex,clock=lambda:now[0])
    one=svc.build(payload());ex.run();now[0]+=301;two=svc.build(payload());ex.run()
    assert one['key']!=two['key'] and len(calls)==2



def test_point_fallback_does_not_mistake_a_building_only_search_for_no_land(monkeypatch):
    import main
    core=main.core;calls=[]
    monkeypatch.setattr(core,'_nspd_search_features',lambda query,**kw:[{'kind':'building'}])
    monkeypatch.setattr(core,'_nspd_point_features',lambda *a,**kw:pytest.fail('sunlight must preserve errors without the legacy swallowing helper'))
    monkeypatch.setattr(core,'_normalize_nspd_feature',lambda feature:feature)
    monkeypatch.setattr(core,'_site_sunlight_nspd_layer',lambda bounds,layer,**kw:calls.append((bounds,layer,kw)) or [{'kind':'land'}])
    assert core._site_sunlight_land_point(55.75,37.6)==[{'kind':'land'}]
    assert calls[0][1:]==(36048,{'timeout':4})


def test_admission_does_not_decode_all_retained_large_results(tmp_path):
    ex=DeferredExecutor();svc=s.Service(tmp_path,lambda r:neighbors(),executor=ex)
    old=tmp_path/('job-'+'b'*40+'.json')
    svc._write(old,{'key':'b'*40,'status':'ready','created_at':svc.clock(),'result':{'irrelevant_large_data':'x'*100000}})
    read=svc._read
    def guarded(path):
        if path==old:pytest.fail('admission decoded a retained full result instead of its small metadata')
        return read(path)
    svc._read=guarded
    assert svc.build(payload())['status']=='pending'


def test_source_recovery_is_visible_after_honest_cooldown_without_force(tmp_path):
    ex=DeferredExecutor();now=[1000.];recovered=[False];calls=[]
    def collect(req):
        calls.append(req)
        if recovered[0]:
            result=neighbors();result['cadastral_neighbors']={'status':'ready','complete':True,'plots':[],'missing':[]};return result
        result=neighbors([],complete=False);result['cadastral_neighbors']={'status':'unavailable','complete':False,'plots':[],'missing':[]};return result
    svc=s.Service(tmp_path,collect,executor=ex,clock=lambda:now[0])
    one=svc.build(payload());ex.run();ready=svc.poll(one['key'])
    assert ready['result']['quality']['status']=='unavailable'
    assert ready['cache']['source_refresh_at']=='1970-01-01T00:21:40+00:00'
    recovered[0]=True;now[0]+=100
    same=svc.build(payload());assert same['key']==one['key'] and same['cache']['reused'] and len(calls)==1
    now[0]+=201;new=svc.build(payload());ex.run();fresh=svc.poll(new['key'])
    assert new['key']!=one['key'] and len(calls)==2
    assert fresh['result']['quality']['status']=='ready'


def test_new_date_cannot_keep_a_source_alive_beyond_its_own_expiry(tmp_path):
    ex=DeferredExecutor();now=[1000.];calls=[]
    svc=s.Service(tmp_path,lambda r:calls.append(r) or neighbors(),executor=ex,clock=lambda:now[0])
    one=svc.build(payload());ex.run();now[0]+=s.SOURCE_TTL-100
    two=svc.build(payload(date='2026-04-23'));ex.run();ready=svc.poll(two['key'])
    assert len(calls)==1
    assert ready['cache']['result_expires_at']==ready['cache']['source_refresh_at']
    now[0]+=101;three=svc.build(payload(date='2026-04-23'));ex.run()
    assert three['key']!=two['key'] and len(calls)==2


def test_failed_source_attempt_is_checked_time_not_a_fabricated_observation_date():
    req=s.normalize_request(payload())
    def fail(*a):raise RuntimeError('source unavailable')
    source=s.collect_neighbors(req,fail,fail,fail,fail)
    assert source['fetched_at'] is None and source['checked_at']
    assert source['cadastral_neighbors']['fetched_at'] is None
    assert source['cadastral_neighbors']['checked_at']
    out=s.calculate(req,source)
    assert out['quality']['fetched_at'] is None and out['quality']['checked_at']


def test_one_plausible_wms_record_cannot_prove_extent_or_skip_fallbacks():
    req=s.normalize_request(payload());x,y=merc();k=req['site']['meters_per_merc']
    outer=[[[x+50/k,y],[x+70/k,y],[x+70/k,y+20/k],[x+50/k,y+20/k]]]
    one={'cadastral_number':'77:01:0004021:9','contour_merc':outer,'floors':'6',
         'kind':'land','permitted_use':'Производственная деятельность'}
    assert s.normalize_nspd([one],req['site'])['complete'] is False
    assert s.normalize_neighbor_parcels([one],req)['complete'] is False
    assert s.normalize_neighbor_parcels([one],req)['status']=='partial'
    calls=[];locations={(round(p['latitude'],9),round(p['longitude'],9)):p['index'] for p in s.exterior_samples(req)}
    def osm(bb):calls.append('osm');return osm_payload()
    def point(lat,lon):
        i=locations[(round(lat,9),round(lon,9))];calls.append(('point',i));px,py=s.lonlat_to_mercator(lon,lat);a=3/k
        return [{'kind':'land','cadastral_number':f'77:01:0004021:{100+i}',
                 'contour_merc':[[[px-a,py-a],[px+a,py-a],[px+a,py+a],[px-a,py+a]]],
                 'permitted_use':'Для садоводства' if i==6 else 'Производственная деятельность'}]
    out=s.collect_neighbors(req,lambda bb:[one],osm,lambda bb:[one],point)
    assert 'osm' in calls
    assert len([c for c in calls if isinstance(c,tuple)])==8
    cad=out['cadastral_neighbors']
    assert cad['status']=='partial' and cad['complete'] is False
    assert any(p['vri_signal']=='mentions_gardening' for p in cad['plots'])
    # The initial WMS observation was plausible and below its response cap,
    # but a control point supplied a different relevant parcel.
    assert len(cad['plots'])>1


def test_source_lock_waiter_rejects_expired_unavailable_component(tmp_path,monkeypatch):
    ex=DeferredExecutor();now=[1000.]
    initial=neighbors([],complete=False);initial['cadastral_neighbors']={'status':'unavailable','complete':False,'plots':[],'missing':[]}
    svc=s.Service(tmp_path,lambda req:initial,executor=ex,clock=lambda:now[0])
    one=svc.build(payload());ex.run();assert svc.poll(one['key'])['result']['quality']['status']=='unavailable'
    source_path=next(tmp_path.glob('source-*.json'));lock=source_path.with_suffix('.lock');lock.touch()
    scope_key=json.loads(source_path.read_text())['_scope_key']
    now[0]+=301;two=svc.build(payload(date='2026-04-23'));slept=[]
    def finish_other_worker(seconds):
        slept.append(seconds);fresh=neighbors();fresh['cadastral_neighbors']={'status':'ready','complete':True,'plots':[],'missing':[]}
        fresh['_cached_at']=now[0];fresh['_scope_key']=scope_key;svc._write(source_path,fresh);lock.unlink(missing_ok=True)
    monkeypatch.setattr(s.time,'sleep',finish_other_worker)
    ex.run();ready=svc.poll(two['key'])
    assert slept  # The stale unavailable record must not short-circuit waiting.
    assert ready['result']['quality']['status']=='ready'
    assert ready['result']['quality']['objects_count']==1


def test_native_point_adapter_propagates_outage_instead_of_ok_empty(monkeypatch):
    import main
    from fastapi import HTTPException
    core=main.core
    def fail_search(*a,**kw):raise HTTPException(503,'coordinate search unavailable')
    def fail_land(*a,**kw):raise HTTPException(503,'land WMS unavailable')
    monkeypatch.setattr(core,'_nspd_search_features',fail_search)
    monkeypatch.setattr(core,'_site_sunlight_nspd_layer',fail_land)
    monkeypatch.setattr(core,'_land_fetch_json',fail_land)  # Legacy baseline fallback also fails.
    with pytest.raises(HTTPException):core._site_sunlight_land_point(55.75,37.6)
    out=s.collect_neighbors(s.normalize_request(payload()),lambda _:[],lambda _:{'elements':[]},
                            lambda _:[],core._site_sunlight_land_point)
    cad=out['cadastral_neighbors']
    assert all(q['status']=='error' for q in cad['samples'])
    assert cad['status']=='unavailable' and cad['candidates_count'] is None
    assert cad['fetched_at'] is None and cad['checked_at']


def test_native_point_adapter_keeps_successful_empty_distinct_from_error(monkeypatch):
    import main
    from fastapi import HTTPException
    core=main.core;calls=[]
    monkeypatch.setattr(core,'_nspd_search_features',lambda *a,**kw:[])
    monkeypatch.setattr(core,'_site_sunlight_nspd_layer',lambda bounds,layer,**kw:calls.append((layer,kw)) or [])
    assert core._site_sunlight_land_point(55.75,37.6)==[]
    assert calls[-1]==(36048,{'timeout':4})
    out=s.collect_neighbors(s.normalize_request(payload()),lambda _:[],lambda _:{'elements':[]},
                            lambda _:[],core._site_sunlight_land_point)
    cad=out['cadastral_neighbors']
    assert all(q['status']=='ok' and q['records_count']==0 for q in cad['samples'])
    assert cad['status']=='partial' and cad['candidates_count']==0 and not cad['complete']
    assert cad['fetched_at']  # An actual successful query, still not inventory completeness.
    def search_error(*a,**kw):raise HTTPException(503,'search failed')
    monkeypatch.setattr(core,'_nspd_search_features',search_error)
    assert core._site_sunlight_land_point(55.75,37.6)==[]  # Successful WMS empty is preserved.
