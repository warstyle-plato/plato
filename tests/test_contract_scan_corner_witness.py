"""Corners use existing source pixels, never a rounded model endpoint or union."""
import hashlib
import time

import numpy as np

import developaid_contract_scan_geometry as geometry
from tests.test_contract_scan_geometry import affine_fixture


def budget():return geometry.Budget(time.monotonic()+3)


def stroke(family,hypothesis,intercept,first,stop):
    ends=((first,intercept),(stop-1,intercept))
    if family=='v':ends=tuple((y,x)for x,y in ends)
    return geometry.RasterStroke(family,hypothesis,0.,intercept,first,stop,ends,
        stop-first,0.,0.,0.,0.,10,0,0.)


def test_unchanged_thin_positive_shear_keeps_all120_cells_with_actual_endpoint_witnesses():
    with affine_fixture(.35,.05,line=1)as image:pixels=np.array(image)
    page=geometry.Page('a'*64,1,hashlib.sha256(memoryview(pixels)).hexdigest(),3505,2475,300,0)
    result=geometry.observe_raster(pixels,page,operation_deadline=time.monotonic()+5)
    assert len(result['regions'])==1 and len(result['cells'])==120
    assert all(c['four_observed_borders']for c in result['cells'])
    outside_centres=0
    for cell in result['cells']:
        ht,hb,vl,vr=[result['strokes'][i]for i in cell['side_stroke_indices']]
        for corner,(h,v)in zip(cell['corner_source_pixel_witnesses'],((ht,vl),(ht,vr),(hb,vr),(hb,vl))):
            x,y=corner['shared_source_pixel'];cx,cy=corner['native_intersection']
            assert pixels[y,x]<=112 and h['first']<=x<h['stop'] and v['first']<=y<v['stop']
            assert abs(y-(h['slope']*x+h['intercept']))<=1 and abs(x-(v['slope']*y+v['intercept']))<=1
            outside_centres+=not(h['first']<=round(cx)<h['stop']and v['first']<=round(cy)<v['stop'])
    assert outside_centres>0
    assert result['full_resolution_validation']['charged_geometry_work']<=2_000_000
    assert result['calculation_eligible'] is False


def test_real_native_fits_find_existing_corner_when_rounded_equation_precedes_V_source_span():
    dark=np.zeros((600,900),bool)
    dark[100,45:520]=True;dark[101,520:851]=True
    # The entire existing3x3's row100 must be absent from V's radius1
    # support; otherwise neighboring H ink legitimately starts V at100.
    dark[100,449:452]=False;dark[101,449:452]=True;dark[101:541,450]=True
    hs,why=geometry._fit_and_support(dark,'h',100.4,0.,0,budget())
    assert why is None and len(hs)==1
    vs,why=geometry._fit_and_support(dark,'v',450,0.,1,budget())
    assert why is None and len(vs)==1
    h,v=hs[0],vs[0]
    assert v.first==101
    witness=geometry._intersection(h,v,dark,budget())
    assert witness is not None and witness['shared_source_pixel']==[450,101]
    assert round(witness['native_intersection'][1])<v.first
    assert h.first<=450<h.stop and v.first<=101<v.stop
    found,selected=geometry._sample(dark,'h',np.array([450]),np.array([h.slope*450+h.intercept]),1,budget())
    assert found[0]and int(selected[0])==101
    found,selected=geometry._sample(dark,'v',np.array([101]),np.array([v.slope*101+v.intercept]),1,budget())
    assert found[0]and int(selected[0])==450


def test_pixel_outside_either_original_span_does_not_support_a_corner():
    dark=np.zeros((300,300),bool);dark[101,100]=True
    h=stroke('h',0,100.4,50,151)
    assert geometry._intersection(h,stroke('v',1,100,102,200),dark,budget())is None
    dark[:]=False;dark[101,99]=True
    assert geometry._intersection(stroke('h',0,100.4,100,151),stroke('v',1,99,101,200),dark,budget())is None


def test_existing_search_pixel_outside_either_radius1_corridor_is_still_refused():
    dark=np.zeros((300,300),bool);dark[99,100]=True
    assert geometry._intersection(stroke('h',0,100.4,50,151),stroke('v',1,100,90,200),dark,budget())is None
    dark[:]=False;dark[101,99]=True
    assert geometry._intersection(stroke('h',0,101,50,151),stroke('v',1,100.4,90,200),dark,budget())is None


def test_disjoint_same_hypothesis_fragments_cannot_be_united_into_a_side():
    dark=np.zeros((300,300),bool)
    dark[100,50:100]=True;dark[100,101:151]=True;dark[200,50:151]=True
    dark[100:201,50]=True;dark[100:201,150]=True
    strokes=[stroke('h',0,100,50,100),stroke('h',0,100,101,151),stroke('h',1,200,50,151),
        stroke('v',2,50,100,201),stroke('v',3,150,100,201)]
    cells=geometry._cell_candidates([{'horizontal_indices':[0,1,2],'vertical_indices':[3,4]}],strokes,dark,budget())
    assert len(cells)==1 and cells[0]['four_observed_borders']is False
    assert cells[0]['side_stroke_indices'][0]is None



def test_multiple_overlapping_candidate_fragments_remain_ambiguous_not_joined():
    dark=np.zeros((300,300),bool)
    dark[100,49:152]=True;dark[200,50:151]=True
    dark[100:201,50]=True;dark[100:201,150]=True
    strokes=[stroke('h',0,100,50,151),stroke('h',0,100,49,152),stroke('h',1,200,50,151),
        stroke('v',2,50,100,201),stroke('v',3,150,100,201)]
    cells=geometry._cell_candidates([{'horizontal_indices':[0,1,2],'vertical_indices':[3,4]}],strokes,dark,budget())
    assert len(cells)==1 and cells[0]['four_observed_borders']is False
    assert cells[0]['side_stroke_indices'][0]is None
