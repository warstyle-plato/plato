"""Pure owned angle metadata only: no raster, PDF, OCR or source assets."""
import copy
import math
import time

import pytest

import developaid_contract_scan_geometry as geometry


def classify(h, v, preview='rigid_rotation', *, budget=None):
    return geometry._native_family_classification({'h': h, 'v': v},
        preview_hypothesis=preview,
        budget=budget or geometry.Budget(time.monotonic()+2))


def test_native_two_family_candidate_does_not_inherit_the_coarse_rigid_guess():
    source={'h':[.05,.14], 'v':[-.02,0.]}
    before=copy.deepcopy(source)
    result=geometry._native_family_classification(source,preview_hypothesis='rigid_rotation',
        budget=geometry.Budget(time.monotonic()+2))
    assert result['preview_hypothesis_kind']=='rigid_rotation'
    assert result['native_hypothesis_kind']=='bounded_two_family_shear'
    assert result['fitted_families']['h']['range']==pytest.approx(.09)
    assert result['fitted_families']['v']['range']==pytest.approx(.02)
    assert result['combined_angle_range_degrees']==pytest.approx(.16)
    assert result['family_mean_difference_degrees']==pytest.approx(.105)
    assert result['per_family_range_limit_degrees']==geometry.ANGLE_RESIDUAL==.15
    assert result['combined_two_family_range_limit_degrees']==.5
    assert source==before
    assert all(result[key] is False for key in ('source_strokes_refitted',
        'single_rigid_rotation_asserted','calculation_eligible','quality_pass',
        'table_or_financial_adoption'))


@pytest.mark.parametrize('preview',['rigid_rotation','bounded_two_family_shear'])
def test_coherent_rigid_measurements_keep_their_unchanged_strict_range(preview):
    result=classify([0.,.1],[.05,.15],preview)
    assert result['native_hypothesis_kind']=='rigid_rotation'
    assert result['combined_angle_range_degrees']==.15


@pytest.mark.parametrize('preview',['rigid_rotation','bounded_two_family_shear'])
def test_each_family_still_requires_the_existing_native_scatter_limit(preview):
    with pytest.raises(geometry.GeometryProblem,match='full_resolution_family_angle_disagreement'):
        classify([0.,.150000001],[.05],preview)


def test_existing_whole_two_family_envelope_is_not_relaxed_to_only_mean_difference():
    # Means differ by less than .5 but the actual fitted envelope exceeds .5.
    with pytest.raises(geometry.GeometryProblem,match='full_resolution_family_shear_outside_model'):
        classify([.375,.5],[-.125,0.],'bounded_two_family_shear')


def test_exact_two_family_boundary_is_allowed_and_any_excess_is_refused():
    assert classify([.5],[0.])['native_hypothesis_kind']=='bounded_two_family_shear'
    with pytest.raises(geometry.GeometryProblem,match='full_resolution_family_shear_outside_model'):
        classify([.500000001],[0.])


@pytest.mark.parametrize('h,v', [([],[]),([0.],[]),([],[0.])])
def test_absent_family_is_explicitly_incomplete_and_never_zeros(h,v):
    result=classify(h,v)
    assert result['native_hypothesis_kind']=='incomplete_native_families'
    assert result['family_mean_difference_degrees'] is None
    for family,values in (('h',h),('v',v)):
        if not values:
            assert result['fitted_families'][family]=={
                'count':0,'minimum':None,'maximum':None,'range':None,'mean':None}


@pytest.mark.parametrize('value', [True, math.nan, math.inf, -math.inf, '0', None, 10**400])
def test_nonfinite_or_nonliteral_angle_cannot_be_a_native_family(value):
    with pytest.raises(geometry.GeometryProblem,match='native_family_angle_outside_preview_model'):
        classify([value],[0.])


def test_count_bound_is_shared_by_the_two_families():
    with pytest.raises(geometry.GeometryProblem,match='rule_bound'):
        classify([0.]*256,[0.]*257)


@pytest.mark.parametrize('angles,preview', [
    ({'h':[]},'rigid_rotation'),
    ({'h':(), 'v':[]},'rigid_rotation'),
    ({'h':[], 'v':[]},'future_perspective'),
])
def test_only_the_existing_explicit_two_family_inputs_are_recognized(angles,preview):
    with pytest.raises(geometry.GeometryProblem,match='native_family_classification_input'):
        geometry._native_family_classification(angles,preview_hypothesis=preview,
            budget=geometry.Budget(time.monotonic()+2))


def test_existing_deadline_and_work_budget_still_refuse_before_a_result():
    with pytest.raises(geometry.GeometryProblem,match='page_or_operation_deadline'):
        classify([0.],[0.],budget=geometry.Budget(time.monotonic()-1))
    budget=geometry.Budget(time.monotonic()+2);budget.work=geometry.MAX_WORK
    with pytest.raises(geometry.GeometryProblem,match='geometry_work_bound'):
        classify([0.],[0.],budget=budget)


@pytest.mark.parametrize('span_proposal',[None,{
    'primary_interval':[0,2],'sparse_support_interval':[0,2],
    'rejected_global_support_density':.5}])
def test_owned_mocked_native_seam_uses_actual_families_and_keeps_preview_literal(monkeypatch,span_proposal):
    # Every raster/profile/fit/cell owner is mocked. This proves composition,
    # not source-pixel support or a successful observed source table.
    proposal={'status':'unaccepted_family_angles_candidate','hypothesis_kind':'rigid_rotation',
              'family_degrees':{'h':0.,'v':0.}}
    before=copy.deepcopy(proposal)
    angles=[('h',.05),('h',.14),('v',-.02),('v',0.)]
    strokes=[geometry.RasterStroke(family,index,0.,1.,0,2,((0.,1.),(1.,1.)),
        2,0.,0.,0.,0.,2,0,angle) for index,(family,angle) in enumerate(angles)]
    monkeypatch.setattr(geometry.preview,'propose_from_mask',lambda *a,**k:proposal)
    span_before=copy.deepcopy(span_proposal)
    monkeypatch.setattr(geometry,'_profiles',lambda *a:([(s.family,0.,0.,span_proposal) for s in strokes],{'h':0.,'v':0.}))
    def fitted(dark,family,origin,slope,index,budget,**kw):
        assert kw['seed_slope']==0.
        assert kw['primary_span']==(None if span_proposal is None else span_proposal['primary_interval'])
        return [strokes[index]],None
    monkeypatch.setattr(geometry,'_fit_and_support',fitted)
    passed=[]
    def components(found,*args,**kw):
        assert kw=={'junctions':[]}
        passed.extend(found)
        return []
    monkeypatch.setattr(geometry,'_components',components)
    monkeypatch.setattr(geometry,'_cell_candidates',lambda *args:[])
    monkeypatch.setattr(geometry,'_source_enclosures',lambda *args:[])
    page=geometry.Page('a'*64,1,'b'*64,2,2,300,0)
    result=geometry._observe_mask(object(),page,geometry.Budget(time.monotonic()+2),
        source_mode='L',encoding='png',png_dpi=None)
    assert passed==strokes
    assert proposal==before and result['proposal']==before
    assert span_proposal==span_before
    assert all(e.get('source_span_proposal')==span_proposal for e in result['anchor_fit_evidence'])
    assert result['full_resolution_validation']['native_family_classification'][
        'native_hypothesis_kind']=='bounded_two_family_shear'
    assert result['regions']==result['cells']==[]
    assert result['state']=='REFUSED_NO_SUPPORTED_TABLE'
    assert all(result[key] is False for key in ('quality_pass','calculation_eligible',
        'table_or_financial_adoption','original_PDF_affine_reconstructed','gaps_interpolated'))
