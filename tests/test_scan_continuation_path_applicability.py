"""Generated native fragments only; no real source, renderer or OCR."""
import ast
import copy
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

import developaid_contract_scan_continuation as continuation
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_words


def document(variant='complementary'):
    first,geometry = owned(guide=None)
    second,later = copy.deepcopy(first),copy.deepcopy(geometry)
    second['words'] = [w for w in second['words'] if w['box'][1] > 140]
    top = copy.deepcopy(second['words'])
    for word,text in zip(top,('2.1','OWN top','комплект','1,00')):
        word['text'] = text;word['box'][1] -= 120;word['box'][3] -= 120
    second['words'].extend(top)
    second['provenance'].update(local_page_zero_based=1,frame_sha256='f'*64)
    reseal_words(second)
    later['page'].update(page=2,raster_sha256='f'*64)
    later['raster_source_binding']['raster_sha256'] = 'f'*64
    if variant != 'single':
        lower = len(later['strokes'])
        fragment = copy.deepcopy(later['strokes'][5])
        upper_stop,lower_first = (171,180) if variant == 'partial' else (139,140)
        if variant == 'overlap':upper_stop,lower_first = 280,0
        later['strokes'][5].update(stop=upper_stop,observed_samples=upper_stop,
                                  endpoints=[[0,0],[0,upper_stop-1]])
        fragment.update(first=lower_first,observed_samples=280-lower_first,
                        endpoints=[[0,lower_first],[0,279]])
        later['strokes'].append(fragment)
        cells=[]
        for cell in later['cells']:
            h0,h1,v0,v1=cell['side_stroke_indices']
            if v0==5 and h0==1:
                continue  # The gap has no invented closed cell.
            if v0==5 and h0>=2:
                cell['side_stroke_indices'][2]=lower
            if v0==5 and h0==2 and variant in ('partial','covering_zero'):
                continue
            cells.append(cell)
        later['cells']=cells
        if variant in ('multiple','overlap'):
            original=next(c for c in cells if c['side_stroke_indices'][:2]==[2,3]
                          and c['side_stroke_indices'][2]==lower)
            extra=copy.deepcopy(original)
            if variant=='overlap':extra['side_stroke_indices'][2]=5
            later['cells'].append(extra)
    entries=[candidate.construct(first,geometry),candidate.construct(second,later)]
    return {'sha256':'a'*64,'filename':'OWNED.pdf','pages':2,'scan':{},
            'scan_source_quotes':[first,second],'scan_table_observations':entries}


def visible(record):
    values=tables.previews([record])
    quotes=[{'source':{'sha256':record['sha256']},'quote':q}
            for q in record['scan_source_quotes']]
    continuation.validate_public(values,quotes)
    return values


def row_at(item,pair):
    return next(i for i,row in enumerate(item['proposal']['rows'])
                if row['source_H_stroke_pair']==pair)


def test_complementary_native_fragments_are_row_local_without_merging_global_paths():
    record=document();before=copy.deepcopy(record);items=visible(record)
    item=items[1];relation=item['continuation']
    assert record==before and len(relation['paths'])==2
    assert relation['path_applicability']['schema']==continuation.APPLICABILITY_SCHEMA
    assert relation['path_applicability']['geometry_sha256']==item['geometry_sha256']
    for pair,number,unit,quantity in [([0,1],'2.1','комплект','1.00'),
                                       ([2,3],'1.1','комплекс','0.00')]:
        i=row_at(item,pair);values=relation['rows'][i]
        assert values['number'][0:2]==['proposed',number]
        assert values['unit'][0:2]==['proposed',unit]
        assert values['quantity'][0]=='proposed' and values['quantity'][2]==quantity
        proof=relation['path_applicability']['rows'][i]['number']
        assert len(proof)==1 and len(proof[0])==2
        field=continuation.field(item,i,'number',item['proposal']['rows'][i]['fields']['number'])
        assert field['continuation_path_applicability_ref']==[i,'number']
        assert field['financial_adoption'] is field['role_adopted'] is False
    assert all(relation[k] is False for k in ('financial_adoption','calculation_eligible',
        'header_approval','text_accuracy_accepted','work_identity_confirmed'))


@pytest.mark.parametrize('variant',['covering_zero','partial','multiple','overlap'])
def test_possible_partial_or_ambiguous_paths_still_veto_a_missing_unique_cell(variant):
    record=document(variant);before=copy.deepcopy(record);item=visible(record)[1]
    relation=item['continuation'];i=row_at(item,[2,3])
    assert record==before and len(relation['paths'])==2
    assert relation['rows'][i]['number']==[
        'unknown',None,None,[],None,None,'target_closed_cell_not_unique']
    if variant in ('partial','overlap'):
        assert not (relation.get('path_applicability') or {'rows':[{}]*len(relation['rows'])})['rows'][i].get('number')


def test_old_single_path_proposals_and_literals_need_no_applicability_metadata():
    record=document('single');before=copy.deepcopy(record);item=visible(record)[1]
    relation=item['continuation'];i=row_at(item,[2,3])
    assert record==before and len(relation['paths'])==1
    assert 'path_applicability' not in relation
    assert relation['rows'][i]['quantity'][2]=='0.00'
    assert relation['rows'][i]['unit'][1]=='комплекс'
    field=continuation.field(item,i,'quantity',item['proposal']['rows'][i]['fields']['quantity'])
    assert field['value']==0 and field['printed_decimal']=='0.00'
    assert 'continuation_path_applicability_ref' not in field


def test_normalized_owned_worklist_retains_applicability_refs_and_source_literals():
    import developaid_contract_scan_rds_candidates as pending
    import developaid_contract_scan_body_cache as cache
    record=document()
    expected=visible(record)[1]['continuation']
    marker={'reader_version':cache.VERSION,'financial_adoption':False,'header_approval':False,
            'source_sha256':record['sha256'],'total_pages':record['pages']}
    record={**record,**cache.component(marker,cache.pack(list(zip(
        record['scan_source_quotes'],record['scan_table_observations']))))}
    before=copy.deepcopy(record)
    value=pending.propose_normalized(record)
    reader=pending.Reader(value,record)
    assert reader.page(1)['continuation']==expected and record==before
    assert all(value[key] is False for key in pending.FLAGS)
    found=[]
    for group in ('positions','source_bands'):
        for i in range(len(value[group])):
            row=reader.row(group,i)
            if row['source']['local_page_zero_based']==1 and row['source']['source_H_stroke_pair']==[2,3]:
                found.append(row)
    assert len(found)==1
    assert found[0]['fields']['quantity']['printed_decimal']=='0.00'
    assert found[0]['fields']['unit']['value']=='комплекс'
    assert found[0]['fields']['number']['continuation_path_applicability_ref'][1]=='number'


def budget(previous=0):
    return continuation.r._Budget(time.monotonic()+30,previous,2_000_000)


def support_geometry(first=0,stop=30,x=0):
    return {'page':{'width':100,'height':30},'strokes':[
        {'family':'h','slope':0,'intercept':10,'first':0,'stop':100},
        {'family':'h','slope':0,'intercept':20,'first':0,'stop':100},
        {'family':'v','slope':0,'intercept':x,'first':first,'stop':stop}]}


@pytest.mark.parametrize('first,stop',[(0,5),(25,30)])
def test_only_a_native_fragment_wholly_outside_the_band_is_excluded(first,stop):
    geometry=support_geometry(first,stop)
    assert continuation._outside_band([0,1],[2],geometry,budget(),{})==2


@pytest.mark.parametrize('first,stop',[(0,15),(15,30),(12,18),(0,30)])
def test_partial_inside_and_covering_native_spans_remain_possible(first,stop):
    geometry=support_geometry(first,stop)
    assert continuation._outside_band([0,1],[2],geometry,budget(),{}) is None


@pytest.mark.parametrize('x',[-.6,0,50,99.6])
@pytest.mark.parametrize('slopes',[(0,0),(.002,-.001)])
def test_native_same3x3_observed_corner_is_never_replaced_by_fitted_H_centre(x,slopes):
    geometry=support_geometry(x=x);h,v=geometry['strokes'][0],geometry['strokes'][2]
    h['slope']=geometry['strokes'][1]['slope']=slopes[0];v['slope']=slopes[1]
    # Exact native function, compiled only on an OWN tiny Boolean-mask oracle.
    source=Path(__file__).parents[1]/'developaid_contract_scan_geometry.py'
    tree=ast.parse(source.read_text());fn=next(n for n in tree.body
        if isinstance(n,ast.FunctionDef) and n.name=='_intersection')
    radius=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='SUPPORT_RADIUS' for t in n.targets))
    assert radius==1
    namespace={'SUPPORT_RADIUS':radius}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),str(source),'exec'),namespace)
    class Mask:
        shape=(30,100)
        def __getitem__(self,pair):
            yy,xx=pair
            return yy==10 and xx==max(0,min(99,round(x)))
    work=budget();native=SimpleNamespace(charge=work.add)
    hit=namespace['_intersection'](SimpleNamespace(**h),SimpleNamespace(**v),Mask(),native)
    assert hit is not None
    assert continuation._corner_y_bounds(h,v,geometry['page'],work) is not None
    assert continuation._outside_band([0,1],[2],geometry,work,{}) is None


def test_existing_work_budget_is_not_reset_by_support_memoization():
    work=budget(1_999_999)
    with pytest.raises(continuation.r.RoleLimit,match='work_limit'):
        continuation._outside_band([0,1],[2],support_geometry(),work,{})
    assert work.used>work.limit==2_000_000


def test_expired_existing_deadline_refuses_before_support_cache_allocation():
    work=continuation.r._Budget(time.monotonic()-1,0,2_000_000);cache={}
    with pytest.raises(continuation.r.RoleLimit,match='work_limit'):
        continuation._outside_band([0,1],[2],support_geometry(),work,cache)
    assert cache=={}
