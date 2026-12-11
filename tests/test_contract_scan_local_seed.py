"""Matched local sampling seed, with an independent original global angle gate."""
import hashlib
import math
import time
from unittest import mock

import numpy as np
import pytest

import developaid_contract_scan_geometry as geometry


def owned_mask(family='v', gap=False):
    # Exact recipe from the preserved17d0/8ce95 OWNED counterexample, no source.
    dark=np.zeros((2400,80),bool)
    for y in range(480,2250):dark[y,round(35+.0008*y)]=True
    for y in range(480,2250,16):dark[y,round(35+.0008*y)-2]=True
    if gap:dark[1200,round(35+.0008*1200)]=False
    return dark if family=='v' else dark.T.copy()


def budget():return geometry.Budget(time.monotonic()+3)


@pytest.mark.parametrize('family',['h','v'])
def test_exact_profile_keeps_matched_slope_and_recovers_full_owned_interval(family):
    dark=owned_mask(family);b=budget()
    candidates,reference=geometry._profiles(dark,{'h':0.,'v':0.},b)
    selected=[(origin,slope,span)for axis,origin,slope,span in candidates if axis==family]
    assert len(selected)==1
    origin,seed_slope,span_proposal=selected[0]
    assert span_proposal is None  # This dense full-interval seed needs no window.
    assert origin==pytest.approx(35.0138201682957)
    assert seed_slope==pytest.approx(.0008097149880771353)
    # Default call reproduces9e's slope-loss behavior on the same source pixels.
    lost,reason=geometry._fit_and_support(dark,family,origin,reference[family],0,b)
    assert reason is None and [(s.first,s.stop)for s in lost]==[(480,1876)]
    found,reason=geometry._fit_and_support(dark,family,origin,reference[family],0,b,seed_slope=seed_slope)
    assert reason is None and [(s.first,s.stop)for s in found]==[(480,2250)]
    assert all(s.fit_anchor_rms<=.75 and s.fit_anchor_max<=2 and s.support_distance_max<=1 for s in found)
    assert all(abs(math.degrees(math.atan(s.slope))-math.degrees(math.atan(reference[family])))<=.15 for s in found)
    assert b.work<=2_000_000


def test_observer_passes_matched_seed_without_changing_raw_snapshot_binding():
    pixels=np.where(owned_mask(),0,255).astype(np.uint8)
    digest=hashlib.sha256(memoryview(pixels)).hexdigest()
    page=geometry.Page('a'*64,1,digest,80,2400,300,0)
    proposal={'status':'unaccepted_family_angles_candidate','family_degrees':{'h':0.,'v':0.},'hypothesis_kind':'rigid_rotation'}
    with mock.patch.object(geometry.preview,'propose_from_mask',return_value=proposal):
        result=geometry.observe_raster(pixels,page,operation_deadline=time.monotonic()+3)
    assert [(s['first'],s['stop'])for s in result['strokes']]==[(480,2250)]
    assert result['regions']==[] and result['calculation_eligible'] is False
    assert result['raster_source_binding']['kind']=='private_c_order_uint8_snapshot'
    assert result['raster_source_binding']['raster_sha256']==digest
    assert result['raster_source_binding']['caller_mutable_array_immutability_asserted'] is False
    assert hashlib.sha256(memoryview(pixels)).hexdigest()==digest


def test_locally_fitting_seed_cannot_move_the_original_global_angle_gate():
    dark=np.zeros((1800,80),bool);source_slope=.004
    for y in range(200,1600):dark[y,round(30+source_slope*y)]=True
    locally_fit,reason=geometry._fit_and_support(dark,'v',30,source_slope,0,budget())
    assert reason is None and locally_fit
    evidence={}
    forbidden,reason=geometry._fit_and_support(dark,'v',30,0.,0,budget(),seed_slope=source_slope,evidence=evidence)
    assert forbidden==[] and reason=='full_resolution_angle_residual'
    assert evidence['fits'] and evidence['fits'][0]['RMS']<=.75


@pytest.mark.parametrize('kind',['text','parallel','low_consensus'])
def test_better_sampling_does_not_adopt_glyph_dots_noisy_parallel_tracks_or_decoys(kind):
    dark=np.zeros((1600,80),bool);rows=np.arange(0,1600,16)
    for index,y in enumerate(rows):
        offset=0 if kind=='text' else (-1 if index%2 else 1) if kind=='parallel' else (5 if index>=80 else 0)
        dark[y,round(35+.0008*y)+offset]=True
    evidence={}
    found,reason=geometry._fit_and_support(dark,'v',35,0.,0,budget(),seed_slope=.0008,evidence=evidence)
    assert found==[]
    expected={'text':'fragmented_ink_not_a_rule','parallel':'full_resolution_fit_residual','low_consensus':'insufficient_native_consensus'}
    assert reason==expected[kind]
    if kind=='parallel':assert evidence['excluded_anchor_indices']==[]


def test_real_gap_in_carried_local_seed_remains_two_unjoined_runs():
    dark=owned_mask(gap=True)
    found,reason=geometry._fit_and_support(dark,'v',35,0.,0,budget(),seed_slope=.0008)
    assert reason is None and [(s.first,s.stop)for s in found]==[(480,1200),(1201,2250)]


def test_profile_and_native_fit_keep_the_original_work_cap():
    with mock.patch.object(geometry,'MAX_WORK',1):
        with pytest.raises(geometry.GeometryProblem,match='geometry_work_bound'):
            geometry._profiles(owned_mask(),{'h':0.,'v':0.},budget())
        with pytest.raises(geometry.GeometryProblem,match='geometry_work_bound'):
            geometry._fit_and_support(owned_mask(),'v',35,0.,0,budget(),seed_slope=.0008)
