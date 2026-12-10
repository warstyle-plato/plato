"""Owned arrays/PNG only: local rules require native support, never semantics."""
import copy
import io
import json
import math
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

import developaid_contract_scan_geometry as geometry
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan as scan
import developaid_contract_scan_body_cache as cache
from tests.test_contract_scan_geometry import observed
from tests.test_contract_native_scan_producer import profile, TSV_HEADER


def budget():
    return geometry.Budget(time.monotonic()+10)


def partial_mask(*, gap=False, short=False, curved=False, alias=False):
    dark=np.zeros((600,900),bool)
    # Separate remote ink shares a histogram lobe with a local divider.
    dark[100,100:181]=True
    for x in range(500,560 if short else 851):
        y=100+(round(3*math.sin((x-500)/35)) if curved else 0)
        if not alias:dark[y,x]=True
    if alias:
        xs=np.arange(64,dtype=np.int64)*899//63
        dark[100,xs[(xs>=500)&(xs<=850)]]=True
    if gap:dark[99:102,670:680]=False
    return dark


def fitted_fragments(dark, selected_family='h', angles=None):
    meter=budget();proposals,slopes=geometry._profiles(dark,angles or {'h':0.,'v':0.},meter)
    results=[];evidence=[]
    for i,(family,origin,slope,span) in enumerate(proposals):
        if family!=selected_family or span is None:continue
        item={'source_span_proposal':span}
        found,reason=geometry._fit_and_support(dark,family,origin,slopes[family],i,meter,
            evidence=item,seed_slope=slope,primary_span=span['primary_interval'])
        item['refusal_reason']=reason;evidence.append(item);results.extend(found)
    return results,evidence,meter.work


def test_remote_coincident_ink_does_not_erase_a_local_native_divider():
    dark=partial_mask()
    global_lines,reason=geometry._fit_and_support(dark,'h',100,0,0,budget())
    assert global_lines==[] and reason=='fragmented_ink_not_a_rule'
    lines,evidence,work=fitted_fragments(dark)
    assert [(s.first,s.stop) for s in lines]==[(500,851)]
    assert evidence[0]['source_span_proposal']['rejected_global_support_density'] < .8
    assert all(s.fit_anchor_rms<=.75 and s.fit_anchor_max<=2 for s in lines)
    assert work<=geometry.MAX_WORK
    assert dark[100,100:181].all()  # input was not cleaned or overwritten


@pytest.mark.parametrize('kind',['short','curved','alias'])
def test_fragment_proposals_cannot_turn_text_short_curve_or_sparse_alias_into_rules(kind):
    lines,_,_=fitted_fragments(partial_mask(**{kind:True}))
    assert lines==[]


def test_native_gap_is_never_joined_even_inside_a_local_proposal():
    lines,_,_=fitted_fragments(partial_mask(gap=True))
    assert lines
    assert all(not(s.first<=670 and s.stop>=680) for s in lines)
    for s in lines:
        assert partial_mask(gap=True)[100,s.first:s.stop].all()


def test_identical_source_window_rule_applies_to_vertical_and_skewed_native_fragments():
    vertical,_,_=fitted_fragments(partial_mask().T,selected_family='v')
    assert [(s.family,s.first,s.stop) for s in vertical]==[('v',500,851)]
    dark=np.zeros((600,900),bool);slope=.003
    for first,last in ((100,181),(500,851)):
        for x in range(first,last):dark[100+round(slope*x),x]=True
    lines,_,_=fitted_fragments(dark,angles={'h':math.degrees(math.atan(slope)),'v':0.})
    assert len(lines)==1 and (lines[0].first,lines[0].stop)==(500,851)
    assert abs(lines[0].line_angle_degrees-math.degrees(math.atan(slope)))<=.15


def header_image(*, missing_corner=False):
    image=Image.new('L',(900,600),255);draw=ImageDraw.Draw(image)
    for y in (60,140,220,300,380,460,540):draw.line((50,y,850,y),fill=0)
    for x in (50,250,500,850):draw.line((x,60,x,540),fill=0)
    for x in (625,740):draw.line((x,100,x,540),fill=0)
    draw.line((500,100,850,100),fill=0)
    draw.line((100,100,180,100),fill=0)
    if missing_corner:draw.rectangle((499,59,501,61),fill=255)
    return image


def test_two_tier_source_parent_is_a_separate_four_corner_certificate():
    with header_image() as image:result=observed(image)
    assert result['schema']==geometry.VERSION=='native-source-geometry-v2'
    assert len(result['source_enclosures'])==1
    parent=result['source_enclosures'][0]
    assert parent['native_pixel_quad']==[[500.,60.],[850.,60.],[850.,100.],[500.,100.]]
    assert len(parent['attached_cell_indices'])==3
    assert all(result['cells'][i]['four_observed_borders'] for i in parent['attached_cell_indices'])
    assert parent['side_stroke_indices'] not in [c['side_stroke_indices'] for c in result['cells']]
    assert all(c['merged_cell_meaning'] is None for c in result['cells'])
    assert not result['quality_pass'] and not result['table_or_financial_adoption']
    assert result['full_resolution_validation']['charged_geometry_work'] <= geometry.MAX_WORK


def test_missing_parent_corner_is_unknown_and_never_inferred_from_equations():
    with header_image(missing_corner=True) as image:result=observed(image)
    assert result['source_enclosures']==[]


def sealed_header():
    with header_image() as image:measured=json.loads(json.dumps(observed(image),allow_nan=False))
    frame=measured['page']['raster_sha256']
    tsv=(TSV_HEADER+'\n5\t1\t1\t1\t1\t1\t530\t75\t150\t12\t95\tParent caption\n'
        '5\t1\t2\t1\t1\t1\t530\t115\t50\t12\t95\tматериалы\n')
    quote=quotes.from_native_words({'tsv':tsv.encode(),'source_sha256':'a'*64,
        'frame_sha256':frame,'local_page_zero_based':0,'pixels':[900,600],
        'dpi':300,'rotation':90,'profile':profile()})
    entry=candidate.construct(quote,measured)
    record={'sha256':'a'*64,'pages':1,'filename':'OWNED.pdf','scan':{}}
    return quote,measured,entry,record


def test_source_topology_roundtrips_without_creating_parent_word_owners_or_money_headers():
    quote,measured,entry,record=sealed_header()
    context={};candidate.validate(entry,record,quote,_evidence=context)
    restored=tables.geometry_evidence(entry)
    assert restored['source_enclosures']==measured['source_enclosures']
    assert context['membership'].ownership[quote['words'][0]['id']] is None
    assert all(entry['proposal']['header_roles'][r]['state']=='unknown'
        for r in tables.ROLES if '.' in r)


def current_record(quote,entry):
    p=quote['provenance']
    decision={k:p[k] for k in ('source_sha256','local_page_zero_based','rotation','frame_sha256','tsv_sha256')}
    decision.update(profile_sha256=p['profile']['profile_sha256'],text_sha256='e'*64,
        score=95,state='quality_supported',reason='quality_gate_alternatives_not_tested',
        alternatives_tested=False,margin=None,accuracy_accepted=False,financial_adoption=False,header_approval=False)
    marker={'reader_version':6,'table_reader_version':3,'geometry_producer_version':geometry.VERSION,
        'source_sha256':'a'*64,'total_pages':1,'page_limit':3,'attempted_pages':[0],'observed_pages':[0],
        'configuration':{'dpi':300,'psm':11,'max_pages':3,'upright':True},
        'observations':[{'page':0,'content_sha256':quote['content_sha256'],
            'profile_sha256':p['profile']['profile_sha256']}],
        'table_observations':[{'page':0,'content_sha256':entry['content_sha256']}],
        'orientation_decisions':[decision],'orientation_unresolved_pages':[],
        'word_coverage_complete':True,'coverage_complete':True,'remaining_unknown_pages':0,
        'state':'complete','errors':[],'financial_adoption':False,'header_approval':False}
    return {'sha256':'a'*64,'pages':1,'scan':{},**cache.component(marker,cache.pack([(quote,entry)]))}


def test_geometry_epoch_is_narrow_and_cannot_relabel_an_old_table_as_new():
    quote,measured,entry,_=sealed_header()
    fresh=current_record(quote,entry)
    assert scan.body_current(fresh)
    assert fresh['scan_body']['reader_version']==cache.VERSION==6
    assert fresh['scan_body']['table_reader_version']==candidate.GENERATION==3
    missing=copy.deepcopy(fresh);missing['scan_body'].pop('geometry_producer_version')
    assert not scan.body_current(missing)
    old=copy.deepcopy(measured);old['schema']='native-source-geometry-v1'
    old['page']['geometry_version']=old['schema'];old.pop('source_enclosures')
    for evidence in old['anchor_fit_evidence']:evidence.pop('source_span_proposal',None)
    old_entry=candidate.construct(quote,old)
    assert candidate.validate(old_entry,{'sha256':'a'*64,'pages':1,'scan':{}},quote)==old_entry
    relabelled=current_record(quote,old_entry)
    assert not scan.body_current(relabelled)
    # Legacy evidence remains accessible verbatim; only currentness changes.
    assert tables.geometry_evidence(old_entry)['schema']=='native-source-geometry-v1'


def test_ordinary_table_producer_consumes_the_owned_frame_and_keeps_source_topology():
    quote,_,_,record=sealed_header()
    with header_image() as image:
        buffer=io.BytesIO();image.save(buffer,format='PNG',dpi=(300,300))
    entry=tables.produce(quote,buffer.getvalue(),deadline=time.monotonic()+10,
        check=lambda:None,generation=3)
    assert candidate.validate(entry,record,quote)==entry
    assert len(tables.geometry_evidence(entry)['source_enclosures'])==1
    assert scan.body_current(current_record(quote,entry))


@pytest.mark.parametrize('kind',['missing_child','foreign_corner','crossing_sides','duplicate_child','invalid_side'])
def test_resealed_forged_source_topology_is_rejected(kind):
    quote,measured,_,record=sealed_header();forged=copy.deepcopy(measured)
    parent=forged['source_enclosures'][0]
    if kind=='missing_child':parent['attached_cell_indices'][0]=len(forged['cells'])
    elif kind=='foreign_corner':parent['corner_source_pixel_witnesses'][0]['shared_source_pixel']=[10,10]
    elif kind=='crossing_sides':parent['side_stroke_indices'][:2]=parent['side_stroke_indices'][:2][::-1]
    elif kind=='invalid_side':parent['side_stroke_indices'][0]=[]
    else:parent['attached_cell_indices'][1]=parent['attached_cell_indices'][0]
    entry=candidate.construct(quote,forged)
    with pytest.raises(tables.TableProblem):candidate.validate(entry,record,quote)


@pytest.mark.parametrize('kind',['equation_corner_displaced','span_declares_other_interval',
    'certificate_duplicated','valid_window_but_disjoint_stroke','anchor_outside_declared_span',
    'stroke_outside_declared_span','same_hypothesis_wrong_family'])
def test_v2_source_certificate_cannot_be_resealed_with_inconsistent_witnesses(kind):
    quote,measured,_,record=sealed_header();changed=copy.deepcopy(measured)
    parent=changed['source_enclosures'][0]
    local=next(a for a in changed['anchor_fit_evidence'] if 'source_span_proposal' in a)
    if kind=='equation_corner_displaced':
        parent['native_pixel_quad'][0]=[450.,50.]
        parent['corner_source_pixel_witnesses'][0]['native_intersection']=[450.,50.]
    elif kind=='certificate_duplicated':
        duplicate=copy.deepcopy(parent);duplicate['attached_cell_indices'].reverse()
        changed['source_enclosures'].append(duplicate)
    elif kind=='span_declares_other_interval':
        local['source_span_proposal']['primary_interval']=[0,10]
        local['source_span_proposal']['sparse_support_interval']=[0,9]
    elif kind=='valid_window_but_disjoint_stroke':
        primary=[i*899//63 for i in range(64)]
        local['source_span_proposal']['primary_interval']=[0,primary[11]+1]
        local['source_span_proposal']['sparse_support_interval']=[0,primary[10]+1]
    elif kind=='anchor_outside_declared_span':
        local['source_anchors_primary_secondary'][0][0]=local['source_span_proposal']['primary_interval'][0]-1
    elif kind=='stroke_outside_declared_span':
        stroke=next(s for s in changed['strokes'] if s['hypothesis']==local['hypothesis'])
        stroke['first']=local['source_span_proposal']['primary_interval'][0]-1
    else:local['family']='v'
    with pytest.raises(tables.TableProblem):
        entry=candidate.construct(quote,changed)
        candidate.validate(entry,record,quote)


def test_shared_corner_witness_uses_original_three_by_three_and_corridors_not_exact_rounding():
    quote,measured,_,record=sealed_header();changed=copy.deepcopy(measured)
    # This is another actual ink pixel on the OWN top source line and inside
    # both unchanged radius1 corridors, not the equation centre itself.
    changed['source_enclosures'][0]['corner_source_pixel_witnesses'][0]['shared_source_pixel']=[501,60]
    entry=candidate.construct(quote,changed)
    assert candidate.validate(entry,record,quote)==entry
