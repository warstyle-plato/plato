"""Provider geometry and retained jobs must belong to the requested territory."""
import copy
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import developaid_site_sunlight as s
import main as wrapper
from tests.test_site_sunlight import payload, neighbors, DeferredExecutor


def record(request, distance=60, cad='50:00:0000000:2'):
    x,y=request['site']['origin_merc'];k=request['site']['meters_per_merc']
    ring=[[x+distance/k,y],[x+(distance+20)/k,y],
          [x+(distance+20)/k,y+20/k],[x+distance/k,y+20/k]]
    return {'cadastral_number':cad,'contour_merc':[ring], 'floors':2,
            'permitted_use':'Для индивидуального жилищного строительства'}


def test_nearby_geometry_is_kept_regardless_of_cadastral_region_and_far_geometry_is_rejected():
    request=s.normalize_request(payload());near=record(request);far=record(request,20000,'77:00:0000000:3')
    before=copy.deepcopy([near,far])
    plots=s.normalize_neighbor_parcels([near,far],request)
    assert [p['cadastral_number'] for p in plots['plots']]==[near['cadastral_number']]
    assert plots['outside_scope_count']==1 and plots['candidates_count']==1
    buildings=s.normalize_nspd([near,far],request['site'])
    assert [p['id'] for p in buildings['buildings']]==['nspd:'+near['cadastral_number']]
    assert any('вне запрошенного окружения' in w for w in buildings['warnings'])
    assert [near,far]==before


def test_full_frame_and_all_point_responses_cannot_keep_a_far_parcel():
    request=s.normalize_request(payload());far=record(request,20000);calls=[]
    result=s.collect_neighbors(request,lambda _:[],lambda _:{'elements':[]},lambda _:[far],
                               lambda lat,lon:calls.append((lat,lon)) or [far])
    data=result['cadastral_neighbors']
    assert len(calls)==8 and data['plots']==[]
    assert data['status']=='unavailable' and data['candidates_count'] is None
    assert data['fetched_at'] is None and data['checked_at']
    assert all(point['records_count']==0 and point['unmatched_count']==1 and point['status']=='error'
               for point in data['samples'])
    assert s.source_cache_ttl(result)==300


def test_own_cadastral_number_cannot_hide_a_wrong_source_location():
    raw=payload();request=s.normalize_request(raw);cad=request['site']['cadastral_numbers'][0]
    wrong=s.normalize_neighbor_parcels([record(request,20000,cad)],request)
    assert wrong['status']=='unavailable' and wrong['candidates_count'] is None
    assert wrong['outside_scope_count']==1 and wrong['own_parcels_excluded']==0
    correct=s.normalize_neighbor_parcels([{'cadastral_number':cad,'contour_merc':raw['rings_merc']}],request)
    assert correct['own_parcels_excluded']==1 and correct['outside_scope_count']==0


def test_rejected_first_duplicate_does_not_hide_a_valid_nearby_record():
    request=s.normalize_request(payload());near=record(request);far=record(request,20000,near['cadastral_number'])
    assert len(s.normalize_neighbor_parcels([far,near],request)['plots'])==1
    assert len(s.normalize_nspd([far,near],request['site'])['buildings'])==1


def test_osm_is_subject_to_the_same_source_frame():
    request=s.normalize_request(payload());far=record(request,20000)['contour_merc'][0]
    geometry=[dict(zip(('lon','lat'),s.mercator_to_lonlat(*p))) for p in far+[far[0]]]
    result=s.normalize_osm({'elements':[{'type':'way','id':7,'geometry':geometry,'tags':{'building':'yes'}}]},request['site'])
    assert not result['buildings']
    assert any('вне запрошенного окружения' in w for w in result['warnings'])


def test_scope_uses_all_site_extents_and_keeps_intersecting_large_polygons():
    raw=payload();raw['rings_merc'].append([[p[0]+1000,p[1]] for p in raw['rings_merc'][0]])
    request=s.normalize_request(raw)
    near_second={'cadastral_number':'77:00:0000000:2','contour_merc':[
        [[p[0]+100,p[1]+50] for p in raw['rings_merc'][1]]],'permitted_use':'Для садоводства'}
    assert s.normalize_neighbor_parcels([near_second],request)['plots']
    x,y=request['site']['origin_merc'];k=request['site']['meters_per_merc']
    enclosing={'cadastral_number':'77:00:0000000:3','contour_merc':[
        [[x-2000/k,y-2000/k],[x+2000/k,y-2000/k],[x+2000/k,y+2000/k],[x-2000/k,y+2000/k]]]}
    assert s.normalize_neighbor_parcels([enclosing],request)['plots']


def test_overlapping_bounding_box_is_not_enough_when_the_query_is_in_a_gap_or_hole():
    request=s.normalize_request(payload());x,y=request['site']['origin_merc'];k=request['site']['meters_per_merc']
    def merc_ring(points):return [[x+a/k,y+b/k] for a,b in points]
    surrounding=[[-2000,-2000],[2000,-2000],[2000,2000],[-2000,2000]]
    hole=[[-1000,-1000],[1000,-1000],[1000,1000],[-1000,1000]]
    gap=[[-1000,-1000],[1000,-1000],[1000,1000],[800,1000],[800,-800],[-800,-800],[-800,1000],[-1000,1000]]
    assert not s._in_source_scope([merc_ring(gap)],request['site'])
    assert not s._in_source_scope([merc_ring(surrounding),merc_ring(hole)],request['site'])
    assert s._in_source_scope([merc_ring(surrounding)],request['site'])


def test_wms_query_has_unambiguous_mercator_axes(monkeypatch):
    core=wrapper.core;seen=[];requested=(37.5,55.7,37.6,55.8)
    monkeypatch.setattr(core,'_land_fetch_json',lambda url,**kwargs:seen.append(url) or {})
    core._site_sunlight_nspd_layer(requested,36048)
    query=parse_qs(urlsplit(seen[0]).query)
    assert query['CRS']==['EPSG:3857'] and query['VERSION']==['1.3.0']
    assert list(map(float,query['BBOX'][0].split(',')))==pytest.approx(
        (*s.lonlat_to_mercator(37.5,55.7),*s.lonlat_to_mercator(37.6,55.8)))
    assert query['QUERY_LAYERS']==['36048'] and query['FEATURE_COUNT']==['501']


def test_old_schema_job_is_not_served_and_is_not_deleted(tmp_path):
    service=s.Service(tmp_path,lambda _:neighbors(),executor=DeferredExecutor(),clock=lambda:1000)
    key='a'*40;path=tmp_path/('job-'+key+'.json')
    service._write(path,{'key':key,'schema':'site-sunlight-v1','status':'ready','created_at':999,
                         'cache_until':2000,'result':{'old_unchecked_source':True}})
    before=path.read_bytes()
    with pytest.raises(s.SunlightProblem) as failure:service.poll(key)
    assert failure.value.status==404 and path.read_bytes()==before


def test_source_reuse_requires_the_current_scope_binding(tmp_path):
    now=[1000.];calls=[];executor=DeferredExecutor()
    service=s.Service(tmp_path,lambda req:calls.append(req) or neighbors(),executor=executor,clock=lambda:now[0])
    first=service.build(payload());executor.run()
    source_path=next(tmp_path.glob('source-*.json'));source=json.loads(source_path.read_text())
    assert source['_scope_key']==source_path.stem.removeprefix('source-')
    source['_scope_key']='wrong-scope';source_path.write_text(json.dumps(source))
    second=service.build(payload(date='2026-04-23'));executor.run()
    assert first['key']!=second['key'] and len(calls)==2
    assert json.loads(source_path.read_text())['_scope_key']!='wrong-scope'


def test_cache_does_not_confuse_translated_sites_or_different_cadasters(tmp_path):
    executor=DeferredExecutor();calls=[]
    service=s.Service(tmp_path,lambda req:calls.append(req) or neighbors(),executor=executor)
    a=payload();b=copy.deepcopy(a);b['rings_merc']=[[[x+20000,y+20000] for x,y in ring] for ring in a['rings_merc']]
    c=copy.deepcopy(a);c['cadastral_numbers']=['50:00:0000000:8']
    keys=[]
    for data in (a,b,c):keys.append(service.build(data)['key']);executor.run()
    assert len(set(keys))==3 and len(calls)==3 and len(list(tmp_path.glob('source-*.json')))==3
