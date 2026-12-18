"""Actual source-loop logical-unit counters on generated bands; no pixels/readers."""
import ast
import copy
import hashlib
import json
import time
from pathlib import Path

import pytest

import developaid_contract_scan_table_roles as roles
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
from tests.test_scan_caption_guide_unit_candidate import owned


HH_AST_SHA='d6790e7685708a7208d1430712861f6845b58beca73490c96b4cc38611e4a71e'
V_AST_SHA='f9d6e2ff7aa74939d43cb4c01e49d56b3676571b2e43a78e29609d736f83dd14'


def actual_loop():
    module=ast.parse(Path(roles.__file__).read_bytes())
    function=next(n for n in module.body if isinstance(n,ast.FunctionDef) and n.name=='_build_pending')
    loop=next(n for n in ast.walk(function) if isinstance(n,ast.For)
        and isinstance(n.target,ast.Name) and n.target.id=='word'
        and isinstance(n.iter,ast.Name) and n.iter.id=='body')
    return loop


class TraceBudget(roles._Budget):
    def __init__(self,limit=roles.MAX_WORK,previous=0,deadline=None):
        super().__init__(time.monotonic()+30 if deadline is None else deadline,previous,limit)
        self.adds=[]
    def add(self,count=1):
        self.adds.append(count)
        super().add(count)


def strokes():
    def s(family,intercept):
        return {'family':family,'slope':0,'intercept':intercept,'first':0,'stop':100}
    return [s('h',10),s('h',50),s('v',5),s('v',35)]


def execute(stroke_data=None,bands=None,box=None,*,candidate_mode=True,work=None,inside=None,at=None):
    stroke_data=strokes() if stroke_data is None else stroke_data
    bands={(0,1):[(2,3)]*3} if bands is None else bands
    body=[{'id':'generated-word','box':[10,20,30,40] if box is None else box}]
    work=TraceBudget() if work is None else work
    space={'body':body,'bands':bands,'strokes':stroke_data,'budget':work,'_candidate':candidate_mode,
        '_inside':roles._inside if inside is None else inside,'_at':roles._at if at is None else at,
        'allocations':{pair:[] for pair in bands},'result':{'unresolved':[]}}
    # Execute the actual runtime loop, not a copied matcher or charge function.
    exec(compile(ast.Module(body=[actual_loop()],type_ignores=[]),roles.__file__,'exec'),space)
    return space


def test_original_HH_and_V_predicates_have_exact_frozen_e6_AST():
    loop=actual_loop()
    hh=next(n.test for n in ast.walk(loop) if isinstance(n,ast.If)
        and isinstance(n.test,ast.BoolOp) and len(n.test.values)==6)
    vv=next(n.test for n in ast.walk(loop) if isinstance(n,ast.If)
        and isinstance(n.test,ast.Call) and isinstance(n.test.func,ast.Name) and n.test.func.id=='any')
    assert hashlib.sha256(ast.dump(hh,include_attributes=False).encode()).hexdigest()==HH_AST_SHA
    assert hashlib.sha256(ast.dump(vv,include_attributes=False).encode()).hexdigest()==V_AST_SHA


@pytest.mark.parametrize('gate',['top_first','top_stop','bottom_first','bottom_stop','top_equation','bottom_equation'])
def test_each_false_HH_gate_precharges_one_and_never_evaluates_or_reserves_V(gate):
    data=strokes()
    if gate=='top_first':data[0]['first']=11
    elif gate=='top_stop':data[0]['stop']=29
    elif gate=='bottom_first':data[1]['first']=11
    elif gate=='bottom_stop':data[1]['stop']=29
    elif gate=='top_equation':data[0]['intercept']=20
    else:data[1]['intercept']=40
    work=TraceBudget(limit=1)
    def at(s,x):
        assert work.adds==[1] and work.used==1
        return roles._at(s,x)
    result=execute(data,work=work,at=at,inside=lambda *a:pytest.fail('V after false HH'))
    assert work.adds==[1] and work.used==1
    assert result['matching']==[] and result['result']['unresolved']==[
        {'word_id':'generated-word','reason':'no_unique_source_row_band'}]


def test_HH_true_full_V_reserve_refuses_before_first_inside():
    work=TraceBudget(limit=3)
    with pytest.raises(roles.RoleLimit):
        execute(work=work,inside=lambda *a:pytest.fail('V before full precharge'))
    assert work.adds==[1,3] and work.used==4


def test_first_V_success_still_pays_full_original_corridor_count():
    work=TraceBudget(limit=4);calls=[]
    def inside(*args):
        assert work.adds==[1,3] and work.used==4
        calls.append(args);return True
    result=execute(work=work,inside=inside)
    assert len(calls)==1 and len(result['allocations'][0,1])==1
    assert work.used==4 and work.adds==[1,3]


def test_ordinary_default_keeps_full_precharge_before_HH_even_when_HH_is_false():
    data=strokes();data[0]['first']=11;work=TraceBudget(limit=1)
    with pytest.raises(roles.RoleLimit):
        execute(data,candidate_mode=False,work=work,at=lambda *a:pytest.fail('Ordinary H before precharge'),
                inside=lambda *a:pytest.fail('Ordinary V before precharge'))
    assert work.adds==[4] and work.used==4


@pytest.mark.parametrize('candidate_mode',[False,True])
def test_all_HH_true_has_exact_old_charge_prefix_and_cap_refusal(candidate_mode):
    data=strokes()+[{'family':'h','slope':0,'intercept':12,'first':0,'stop':100},
                    {'family':'h','slope':0,'intercept':48,'first':0,'stop':100}]
    bands={(0,1):[(2,3)]*3,(4,5):[(2,3)]*2}
    work=TraceBudget(limit=14,previous=7)
    result=execute(data,bands,work=work,candidate_mode=candidate_mode)
    assert work.used==14 and result['matching']==[(0,1),(4,5)]
    assert result['result']['unresolved'][0]['reason']=='ambiguous_source_row_band'
    refused=TraceBudget(limit=13,previous=7)
    with pytest.raises(roles.RoleLimit):execute(data,bands,work=refused,candidate_mode=candidate_mode)
    assert refused.used==14


def test_alias_corridors_in_one_HH_pair_remain_one_band_with_no_duplicate_discount():
    for mode in (False,True):
        work=TraceBudget();result=execute(bands={(0,1):[(2,3)]*7},candidate_mode=mode,work=work)
        assert result['matching']==[(0,1)] and len(result['allocations'][0,1])==1
        assert result['result']['unresolved']==[] and work.used==8


@pytest.mark.parametrize('slope',[-0.001,0,0.001])
def test_all_original_matching_HH_sets_match_ordinary_across_slants_touches_and_overlap(slope):
    data=strokes()+[{'family':'h','slope':-slope,'intercept':12,'first':0,'stop':100},
                    {'family':'h','slope':slope,'intercept':48,'first':0,'stop':100}]
    data[0]['slope']=slope;data[1]['slope']=-slope
    data[2]['slope']=slope;data[3]['slope']=-slope
    bands={(0,1):[(2,3)]*2,(4,5):[(2,3)]}
    for box in ([10,20,30,40],[10,10,30,40],[10,10.03,30,40],[10,12.03,30,47.97],
                [5,20,30,40],[10,20,35,40],[10,20,30,50],[10,0,30,9]):
        ordinary=execute(data,bands,box,candidate_mode=False)
        proposed=execute(data,bands,box,candidate_mode=True)
        assert proposed['matching']==ordinary['matching']
        assert proposed['allocations']==ordinary['allocations']
        assert proposed['result']==ordinary['result']
        assert proposed['budget'].used<=ordinary['budget'].used


def test_HH_boundary_native_stop_is_inclusive_but_equation_touch_is_not():
    data=strokes();data[0]['stop']=data[1]['stop']=30
    assert execute(data)['matching']==[(0,1)]
    assert execute(data,box=[10,10,30,40])['matching']==[]
    assert execute(data,box=[10,20,30,50])['matching']==[]


def test_previous_geometry_credit_and_expired_deadline_cannot_reset():
    work=TraceBudget(limit=8,previous=7)
    data=strokes();data[0]['first']=11
    assert execute(data,work=work)['matching']==[] and work.used==8
    expired=TraceBudget(previous=7,deadline=time.monotonic()-1)
    with pytest.raises(roles.RoleLimit):
        execute(data,work=expired,at=lambda *a:pytest.fail('H after expired budget'))
    assert expired.used==8


@pytest.mark.parametrize('failure',['geometry_prefix','deadline'])
def test_full_candidate_retains_geometry_prefix_and_deadline_before_anchor_work(failure,monkeypatch):
    obs,geom=owned()
    kwargs={}
    if failure=='geometry_prefix':geom['full_resolution_validation']['charged_geometry_work']=roles.MAX_WORK
    else:kwargs['deadline']=time.monotonic()-1
    monkeypatch.setattr(roles,'_anchors',lambda *a:pytest.fail('Anchors after exhausted prior budget'))
    with pytest.raises(roles.RoleLimit):candidate.construct(obs,geom,**kwargs)


def test_adaptive_axis_precharges_its_exact_cost_before_reading_cell_bounds():
    class Unread(list):
        def __iter__(self):pytest.fail('Cell bounds read before axis precharge')
    work=TraceBudget(limit=16)
    with pytest.raises(roles.RoleLimit):candidate._membership_axis(Unread([None,None]),work)
    assert work.adds==[17] and work.used==17


@pytest.mark.parametrize('kwargs,expected,old_work',[
    ({},'96199989669a2a9d47e9fe099157184bd3327dae37aee4294956c8975c2c790c',4881),
    ({'shared':True,'guide':None},'77aad6a644a8942747cb622a9d38cbf36f190318e9029731750f309634a2b29b',3753),
    ({'guide':'incomplete','low':True},'c4ce28a8f4c521bc6e3d5d95c65f245dc9be9b2f473ff09fb5420205978cc664',4758),
    ({'split':False,'guide':None,'unit':'комплект'},'df7fb2e586176f882f269616ff9812b99a3868fc5a00e182a3cb2afac833ca4c',3418)])
def test_full_candidate_source_semantics_equal_frozen_e6_generated_goldens(kwargs,expected,old_work,monkeypatch):
    obs,geom=owned(**kwargs);axis_work=[]
    original=candidate._membership_axis
    def measured(cells,budget):
        before=budget.used;axis=original(cells,budget)
        axis_work.append((budget,budget.used-before,len(cells)))
        return axis
    with monkeypatch.context() as patch:
        patch.setattr(candidate,'_membership_axis',measured)
        entry=candidate.construct(obs,geom)
    assert len(axis_work)==1
    native,added_axis_work,cell_count=axis_work[0]
    assert added_axis_work==8*cell_count+1
    assert native.used==entry['proposal']['charged_work']  # No credit/refund.
    assert candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)==entry
    # e6 predates the necessary geometry-only adaptive-axis selection. Keep
    # its old ceiling for the remaining work, not for a now-different pipeline.
    # The new bounded pass is still fully charged against the unchanged2M cap.
    assert native.used-added_axis_work<=old_work
    value=copy.deepcopy(entry);value.pop('content_sha256');value.pop('proposal_sha256')
    value['proposal'].pop('charged_work');value['proposal'].pop('content_sha256',None)
    assert tables.digest(value)==expected
