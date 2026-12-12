"""Generated original-cell/WORD membership and charged range-query checks only."""
import copy
import math
import random
import time

import pytest

import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_roles as roles
from tests.test_scan_caption_guide_unit_candidate import owned, built, reseal_words, reseal_candidate


def budget(limit=roles.MAX_WORK):
    return roles._Budget(time.monotonic()+30,0,limit)


def member(obs,geom,work=None):
    work=work or budget()
    cells=candidate._closed_cells(geom,work)
    return candidate._CellMembership(cells,obs['words'],geom['strokes'],geom['page'],work)


def extra(obs,text,box,confidence=95):
    word=copy.deepcopy(obs['words'][0]);word.update(text=text,box=box,confidence=confidence,
        ocr_identity=[1,99,1,1,1]);obs['words'].append(word);reseal_words(obs)


@pytest.mark.parametrize('confidence',[95,20])
def test_all_same_cell_caption_words_participate_even_unrecognized_or_low_confidence(confidence):
    obs,geom=owned();extra(obs,'чужой',[20,48,65,60],confidence)
    entry=candidate.construct(obs,geom)
    assert entry['proposal']['header_roles']['number']['state']=='unknown'
    assert all('composite_caption' not in a for a in entry['proposal']['header_roles']['number']['observations'])
    assert len(obs['words'])==14


@pytest.mark.parametrize('where',['caption','guide'])
def test_resealed_stored_subset_cannot_omit_an_observed_same_cell_word(where):
    obs,geom,entry,record=built()
    extra(obs,'чужой',[20,48,65,60] if where=='caption' else [160,115,185,128],20)
    entry['word_observation_sha256']=obs['content_sha256']
    entry['proposal']['word_observation_sha256']=obs['content_sha256']
    entry['proposal']['unresolved'].append({'word_id':obs['words'][-1]['id'],'reason':'no_unique_source_row_band'})
    reseal_candidate(entry)
    with pytest.raises(tables.TableProblem,match='complete_cell_words'):
        candidate.validate(entry,record,obs)


@pytest.mark.parametrize('kind',['crossing','alias','invalid_box'])
def test_crossing_nonunique_and_unlocatable_words_never_certify_safe_coverage(kind):
    obs,geom=owned()
    if kind=='crossing':extra(obs,'?', [90,48,110,60],10)
    elif kind=='alias':geom['cells'].append(copy.deepcopy(geom['cells'][0]))
    else:
        obs['words'][0]['box']=None
        with pytest.raises(roles.RoleProblem,match='unknown_word_box'):member(obs,geom)
        return
    index=member(obs,geom)
    assert 0 in index.unsafe and not index.envelope_owned(0)
    assert sum(map(len,index.inventory.values()))<=len(obs['words'])
    entry=candidate.construct(obs,geom)
    assert entry['proposal']['header_roles']['number']['state']=='unknown'


def add_empty_nested_cell(geom):
    sides=[]
    for family,value in [('h',45),('h',60),('v',10),('v',70)]:
        original=next(s for s in geom['strokes'] if s['family']==family)
        stroke=copy.deepcopy(original);stroke.update(intercept=value,hypothesis=len(geom['strokes']))
        stroke['endpoints']=[[0,value],[stroke['stop']-1,value]] if family=='h' else [[value,0],[value,stroke['stop']-1]]
        sides.append(len(geom['strokes']));geom['strokes'].append(stroke)
    quad=[[10,45],[70,45],[70,60],[10,60]]
    cell=copy.deepcopy(geom['cells'][0]);cell.update(side_stroke_indices=sides,native_pixel_quad=quad,
        corner_source_pixel_witnesses=[{'native_intersection':p,'shared_source_pixel':list(p)} for p in quad])
    geom['cells'].append(cell)


def test_joint_caption_bbox_detects_foreign_empty_cell_between_its_source_words():
    obs,geom,entry,record=built();add_empty_nested_cell(geom)
    index=member(obs,geom)
    header=entry['proposal']['header_roles']['number']['anchor']
    assert all(index.ownership[wid]==0 for wid in header['source_word_ids'])
    assert not index.envelope_owned(0)
    full=tables.digest(geom);entry['geometry_sha256']=full
    entry['geometry']=tables._compact_geometry(geom,full)
    entry['geometry_cache_sha256']=tables.digest(entry['geometry'])
    entry['proposal']['geometry_observation_sha256']=full;reseal_candidate(entry)
    with pytest.raises(tables.TableProblem,match='candidate_composite_owner'):
        candidate.validate(entry,record,obs)


def test_stored_validation_never_calls_global_owner_and_inventory_bbox_expands_once(monkeypatch):
    obs,geom,entry,record=built()
    monkeypatch.setattr(candidate,'_owner',lambda *a,**k:pytest.fail('Stored global owner search'))
    assert candidate.validate(entry,record,obs)==entry
    index=member(obs,geom);assert index.envelope_owned(0)
    before=index.budget.used
    monkeypatch.setattr(roles,'_bbox',lambda *a:pytest.fail('Repeated full inventory expansion'))
    for _ in range(100):assert index.envelope_owned(0)
    assert index.budget.used==before+100


def test_complete_cell_word_inventories_match_small_independent_pair_enumeration():
    obs,geom=owned();extra(obs,'?', [90,48,110,60],10)
    index=member(obs,geom);work=budget();cells=candidate._closed_cells(geom,work)
    expected={cell['index']:[] for cell in cells};unsafe=set()
    for word in obs['words']:
        hits=[cell for cell in cells if candidate._intersects(word['box'],cell,work)]
        if len(hits)!=1:
            unsafe.update(cell['index'] for cell in hits)
        for cell in hits:
            if not candidate._contains(word['box'],cell,geom['strokes']):unsafe.add(cell['index'])
        if len(hits)==1 and candidate._contains(word['box'],hits[0],geom['strokes']):
            expected[hits[0]['index']].append(word['id'])
    assert index.inventory==expected and index.unsafe==unsafe


def test_incomplete_stored_caption_refuses_before_any_envelope_query(monkeypatch):
    obs,geom,entry,record=built();extra(obs,'чужой',[20,48,65,60])
    entry['word_observation_sha256']=obs['content_sha256']
    entry['proposal']['word_observation_sha256']=obs['content_sha256'];reseal_candidate(entry)
    monkeypatch.setattr(candidate._CellMembership,'envelope_owned',lambda *a:pytest.fail('Subset initiated a bbox query'))
    with pytest.raises(tables.TableProblem,match='complete_cell_words'):candidate.validate(entry,record,obs)


def xindex(intervals,work=None):
    # Prevalidated private wrappers isolate the X index from source/pixel APIs.
    cells=[{'index':i,'sides':[4*i+j for j in range(4)],'bounds':[low,0,high,10]}
        for i,(low,high) in enumerate(intervals)]
    result=candidate._CellMembership(cells,[],[],{},work or budget())
    # This helper specifically measures an already built private X query.
    list(result._candidates([-2,0,-1,1]))
    return result


def test_static_x_tree_matches_bruteforce_inclusive_oracle_with_ties_and_nested_intervals():
    rng=random.Random(91)
    intervals=[(0,10),(10,20),(5,15),(5,15),(0,100)]
    intervals += [(low,low+rng.randint(1,30)) for low in (rng.randint(0,150) for _ in range(100))]
    index=xindex(intervals)
    for low,high in [(0,0),(10,10),(-1,0),(20,21),(200,210)]+[(x,x+7) for x in range(-2,160,3)]:
        got=list(index._candidates([low,0,high,1]))
        expected=[i for i,(a,b) in enumerate(intervals) if not (high<a or low>b)]
        assert sorted(got)==expected and len(got)==len(set(got))


@pytest.mark.parametrize('count',[32,128,512])
def test_disjoint_queries_visit_logarithmic_paths_not_all_cells(count):
    index=xindex([(i*4,i*4+2) for i in range(count)])
    for i in range(count):
        before=index.budget.used
        assert list(index._candidates([i*4+1,0,i*4+1,1]))==[i]
        assert index.budget.used-before<=4*math.ceil(math.log2(count))+8


def test_broadphase_is_charged_before_other_axis_filter_or_sat(monkeypatch):
    index=xindex([(0,10)]*100)
    class Trap(dict):
        def __getitem__(self,key):pytest.fail('AABB/SAT read before incidence precharge')
    index.cells={i:Trap() for i in index.cells}
    index.budget.limit=index.budget.used+2
    with pytest.raises(roles.RoleLimit):next(index._hits([2,20,3,21]))
    monkeypatch.setattr(candidate,'_intersects',lambda *a:pytest.fail('SAT for disjoint cells'))
    index=xindex([(0,10)]*100);before=index.budget.used
    assert list(index._hits([2,20,3,21]))==[]
    assert index.budget.used-before>=6*100


def x_only_hits(self,box):
    """Prior broadphase oracle; native SAT and containment are unchanged."""
    for index in self._candidates(box):
        self.budget.add(4);cell=self.cells[index];bounds=cell['bounds']
        if box[3]<bounds[1] or box[1]>bounds[3]:continue
        if candidate._intersects(box,cell,self.budget):yield index


def membership_snapshot(value):
    envelopes={i:value.envelope_owned(i) for i in value.cells}
    return (value.contacts,value.inventory,value.ownership,value.unsafe,envelopes)


@pytest.mark.parametrize('shared',[False,True])
def test_y_pruning_preserves_all_contacts_inventory_ambiguity_and_envelopes(monkeypatch,shared):
    obs,geom=owned(shared=shared)
    rng=random.Random(148)
    for i in range(100):
        x,y=rng.randint(0,390),rng.randint(0,255)
        obs['words'].append({'id':f'OWNED:{i}','box':[x,y,x+20,y+20]})
    # Exact border/corner contacts, crossing multiple cells, and alias cells.
    obs['words'] += [{'id':f'edge:{i}','box':box} for i,box in enumerate(
        [[99,99,101,101],[0,10,10,20],[95,150,205,180],[5,5,410,270]])]
    duplicate=copy.deepcopy(geom['cells'][0]);geom['cells'].append(duplicate)
    current=member(obs,geom)
    with monkeypatch.context() as patches:
        patches.setattr(candidate._CellMembership,'_hits',x_only_hits)
        prior=member(obs,geom)
        expected=membership_snapshot(prior)
    assert membership_snapshot(current)==expected


def test_y_interval_query_matches_inclusive_oracle_and_prunes_other_rows():
    cells=[{'index':i,'sides':[4*i+j for j in range(4)],
            'bounds':[0,i*4,10,i*4+2]} for i in range(256)]
    index=candidate._CellMembership(cells,[],[],{},budget())
    for low,high in [(0,0),(2,4),(-1,0),(100,117),(2000,2100)]:
        got=list(index._range_candidates([0,low,1,high],index.y_tree,1))
        assert sorted(got)==[c['index'] for c in cells
            if not(high<c['bounds'][1] or low>c['bounds'][3])]
    before=index.budget.used
    assert list(index._range_candidates([0,401,1,401],index.y_tree,1))==[100]
    assert index.budget.used-before<=4*math.ceil(math.log2(len(cells)))+8


@pytest.mark.parametrize('columns,rows,axis',[(400,2,0),(2,400,1)])
def test_primary_axis_handles_both_generated_wide_and_tall_grids(columns,rows,axis):
    width,height=columns*10,rows*10
    strokes=[{'family':'h','first':0,'stop':width+1,'slope':0,'intercept':y*10}
             for y in range(rows+1)]
    base=len(strokes)
    strokes += [{'family':'v','first':0,'stop':height+1,'slope':0,'intercept':x*10}
                for x in range(columns+1)]
    cells=[];words=[]
    for y in range(rows):
        for x in range(columns):
            left,top=x*10,y*10;right,bottom=left+10,top+10;i=len(cells)
            cells.append({'index':i,'sides':[y,y+1,base+x,base+x+1],
                'quad':[[left,top],[right,top],[right,bottom],[left,bottom]],
                'bounds':[left,top,right,bottom]})
            words.append({'id':f'OWNED:{i}','box':[left+2,top+2,right-2,bottom-2]})
    work=budget()
    actual=candidate._CellMembership(cells,words,strokes,{'width':width,'height':height},work)
    assert actual.primary_axis==axis and actual._ready=={axis}
    assert not actual.unsafe and len(actual.ownership)==800
    for i in range(800):
        assert actual.contacts[i]==actual.inventory[i]==[f'OWNED:{i}']
        assert actual.ownership[f'OWNED:{i}']==i and actual.envelope_owned(i)
    assert work.used<roles.MAX_WORK and actual._ready=={axis}


@pytest.mark.parametrize('shared',[False,True])
def test_y_query_preserves_whole_generated_candidate_and_validator(monkeypatch,shared):
    obs,geom=owned(shared=shared)
    current=candidate.construct(obs,geom)
    record={'sha256':'a'*64,'pages':1,'scan':{}}
    assert candidate.validate(current,record,obs)==current
    with monkeypatch.context() as patches:
        patches.setattr(candidate._CellMembership,'_hits',x_only_hits)
        prior=candidate.construct(obs,geom)
        assert candidate.validate(current,record,obs)==current
    # The real work count changes; its three enclosing seals necessarily do
    # too. Every semantic/source field and every other metadata field is exact.
    for entry in (current,prior):
        del entry['content_sha256'],entry['proposal_sha256']
        del entry['proposal']['charged_work'],entry['proposal']['content_sha256']
    assert current==prior


def test_pending_whole_encoded_owned_record_keeps_all_fields_flags_and_old_intent():
    import developaid_contract_scan_body_cache as cache
    import developaid_contract_scan_rds_candidates as pending
    obs,geom,entry,record=built()
    record.update(estimates=[{'OWNED_active':True}],schedule={'OWNED_choice':True})
    legacy={**record,'scan_source_quotes':[obs],'scan_table_observations':[entry]}
    marker={'reader_version':cache.VERSION,'financial_adoption':False,'header_approval':False,
            'source_sha256':record['sha256'],'total_pages':1}
    encoded={**record,**cache.component(marker,cache.pack([(obs,entry)]))}
    before=copy.deepcopy(encoded)
    actual=pending.propose(encoded);expected=pending.propose(legacy)
    assert encoded==before
    assert all(actual[key] is False for key in pending.FLAGS)
    assert actual['conservation']['source_band_count']==len(entry['proposal']['rows'])
    assert actual['source']['page_coverage_complete'] is True
    for value in (actual,expected):
        del value['charged_work'],value['content_sha256']
    assert actual==expected


def test_preappend_charge_prevents_partial_word_inventory(monkeypatch):
    obs,geom=owned();obs['words']=obs['words'][:1]
    class FailAppend(roles._Budget):
        ready=False
        def add(self,count=1):
            if self.ready and count==2:raise roles.RoleLimit('owned_preappend')
            super().add(count)
    work=FailAppend(time.monotonic()+30,0,roles.MAX_WORK)
    original=candidate._CellMembership._hits
    def hits(self,box):
        yield from original(self,box)
        self.budget.ready=True
    monkeypatch.setattr(candidate._CellMembership,'_hits',hits)
    instance=object.__new__(candidate._CellMembership)
    with pytest.raises(roles.RoleLimit,match='owned_preappend'):
        instance.__init__(candidate._closed_cells(geom,work),obs['words'],geom['strokes'],geom['page'],work)
    assert sum(map(len,instance.inventory.values()))==0


def test_overcap_index_count_refuses_before_traversal_or_storage():
    class Trap(list):
        def __iter__(self):pytest.fail('Oversized cells traversed')
    with pytest.raises(roles.RoleProblem,match='membership_count'):
        candidate._CellMembership(Trap([None]*10_001),[],[],{},budget())
