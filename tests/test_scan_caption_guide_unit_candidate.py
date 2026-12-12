"""Generated WORD/closed-cell evidence only; no source reader or pixel fit."""
import copy
import hashlib
import io
import json

import pytest
from openpyxl import Workbook, load_workbook

import developaid_contract_scan_table_roles as roles
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_review as review


def owned(n=4, *, guide='complete', split=True, shared=False, unit='комплекс', low=False):
    xs=[i*100 for i in range(n+1)]
    if shared:xs.remove(300)
    ys=[10,100,140,200,260];width=n*100+20;height=280
    strokes=[]
    for family,values,stop in [('h',ys,width),('v',xs,height)]:
        for value in values:
            strokes.append({'family':family,'slope':0,'intercept':value,'first':0,'stop':stop,
                'endpoints':[[0,value],[stop-1,value]] if family=='h' else [[value,0],[value,stop-1]],
                'hypothesis':len(strokes),'observed_samples':stop,'anchor_samples':8,
                'rejected_anchor_samples':0,'fit_anchor_max':0,'fit_anchor_rms':0,
                'line_angle_degrees':0,'support_distance_max':0,'support_distance_rms':0})
    cells=[]
    for row in range(4):
        for col in range(len(xs)-1):
            quad=[[xs[col],ys[row]],[xs[col+1],ys[row]],[xs[col+1],ys[row+1]],[xs[col],ys[row+1]]]
            cells.append({'region_index':0,'row_slot':row,'column_slot':col,
                'side_stroke_indices':[row,row+1,5+col,6+col],
                'corner_source_pixel_witnesses':[{'native_intersection':p,'shared_source_pixel':list(p)} for p in quad],
                'native_pixel_quad':quad,'four_observed_borders':True,'content':None,
                'merged_cell_meaning':None,'calculation_eligible':False})
    geom={'schema':'OWNED-measured-geometry','state':'OBSERVED_RASTER_CANDIDATES_UNACCEPTED',
        'page':{'source_sha256':'a'*64,'page':1,'global_original_page':None,'raster_sha256':'b'*64,
                'width':width,'height':height,'rotation':0,'dpi':300,'geometry_version':'OWNED'},
        'strokes':strokes,'cells':cells,'regions':[],'raster_encoding':'png',
        'raster_source_binding':{'kind':'immutable_png_bytes','raster_sha256':'b'*64,
            'snapshot_immutable_during_observation':True,'caller_mutable_array_immutability_asserted':False},
        'proposal':{'schema':'OWNED-preview'},'rejected_hypotheses':[],'anchor_fit_evidence':[],
        'two_family_candidate_model':True,'single_rigid_rotation_asserted':False,
        'pixel_coordinate_affine':[1,0,0,1,0,0],'color_source_mode':'L',
        'full_resolution_source_mask':{'gray_max':112,'RGB_spread_below':60},
        'PNG_resolution_metadata_DPI':[300,300],'caller_supplied_DPI':300,
        'full_resolution_validation':{'charged_geometry_work':10},
        'every_stroke_has_contiguous_original_pixel_support':True,
        'every_stroke_has_8_connected_selected_source_pixels':True,'gaps_interpolated':False,
        'full_resolution_source_support_checked':True,'original_PDF_affine_reconstructed':False,
        'OCR_or_color_semantics_inferred':False,'source_frame_unchanged':True,
        'calculation_eligible':False,'quality_pass':False,'table_or_financial_adoption':False}
    raw=[]
    def word(text,box,block,confidence=95):
        raw.append((text,box,[1,block,1,1,1],confidence))
    word('№' if split else 'п/п',[20,30,45,42],1,84 if low else 95)
    if split:word('п/п',[20,65,55,77],2)
    for role,text in [('name','Наименование работ'),('unit','Ед. изм'),('quantity','Кол-во')]:
        col={'name':1,'unit':2,'quantity':3}[role]
        word(text,[col*100+10,45,col*100+90,60],col+2)
    if guide:
        for col in range(n):
            if guide=='incomplete' and col==0:continue
            word(str(col+1),[col*100+25,115,col*100+55,128],20+col)
    for col,text in enumerate(['1.1','=1+1',unit,'0,00']):
        word(text,[col*100+20,160,col*100+70,180],40+col)
    header='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext'
    lines=[header]
    for text,box,identity,confidence in raw:
        x0,y0,x1,y1=box
        lines.append('\t'.join(map(str,[5,*identity,x0,y0,x1-x0,y1-y0,confidence,text])))
    profile={'engine':'tesseract','engine_version':'tesseract OWNED','engine_sha256':'c'*64,
        'model_sha256':'d'*64,'renderer':'pymupdf','renderer_version':'OWNED','renderer_module_sha256':'e'*64,
        'configuration':{'language':'rus','psm':11,'outputs':['txt','tsv'],'parameter_source':'inline',
            'parameters':{'tessedit_create_txt':'1','tessedit_create_tsv':'1'}},'accuracy_accepted':False}
    profile['profile_sha256']=quotes.digest(profile)
    obs=quotes.from_native_words({'tsv':('\n'.join(lines)+'\n').encode(),'source_sha256':'a'*64,
        'frame_sha256':'b'*64,'local_page_zero_based':0,'pixels':[width,height],'dpi':300,'rotation':0,'profile':profile})
    return obs,geom


def reseal_words(obs):
    # Source-free mutations get a truthful generated TSV/profile binding too.
    p=obs['provenance'];lines=['level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext']
    for w in obs['words']:
        x0,y0,x1,y1=w['box']
        lines.append('\t'.join(map(str,[5,*w['ocr_identity'],x0,y0,x1-x0,y1-y0,w['confidence'],w['text']])))
    value=quotes.from_native_words({'tsv':('\n'.join(lines)+'\n').encode(),'profile':p['profile'],
        'source_sha256':p['source_sha256'],'frame_sha256':p['frame_sha256'],
        'local_page_zero_based':p['local_page_zero_based'],'pixels':p['pixels'],'dpi':p['dpi'],'rotation':p['rotation']})
    obs.clear();obs.update(value)


def built(**kwargs):
    obs,geom=owned(**kwargs);entry=candidate.construct(obs,geom)
    record={'sha256':'a'*64,'filename':'OWNED.pdf','pages':1,'scan':{'confirmed_at':None}}
    assert candidate.validate(entry,record,obs)==entry
    return obs,geom,entry,record


def test_composite_same_closed_cell_retains_all_parts_and_minimum_confidence():
    obs,geom,entry,_=built(low=True)
    header=entry['proposal']['header_roles']['number']
    assert header['state']=='unique' and header['anchor']['raw_quote']=='№ п/п'
    anchor=header['anchor'];proof=anchor['composite_caption']
    assert len(proof['constituents'])==2 and anchor['confidence_min']==84
    assert proof['side_stroke_indices']==geom['cells'][proof['geometry_cell_index']]['side_stroke_indices']
    assert {w for p in proof['constituents'] for w in p['source_word_ids']}==set(anchor['source_word_ids'])
    field=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[2,3])['fields']['number']
    assert field['value']=='1.1' and field['quality']=='needs_review'


@pytest.mark.parametrize('n',[4,7])
@pytest.mark.parametrize('guide',['complete','incomplete'])
def test_explicit_adjacent_column_guide_never_becomes_work_values(n,guide):
    obs,geom,entry,_=built(n=n,guide=guide)
    row=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[1,2])
    assert row['kind']=='header_annotation' and row['header_annotation']['state']==guide
    annotation=row['header_annotation']
    assert len(annotation['columns'])==n
    assert [c['ordinal'] for c in annotation['columns']]==([None]+list(range(2,n+1)) if guide=='incomplete' else list(range(1,n+1)))
    assert all(f['value'] is None and f['printed_decimal'] is None and f['state']=='unknown' for f in row['fields'].values())
    assert set(annotation['source_word_ids'])==set(row['source_word_ids'])
    assert 'неполная' in candidate.annotation_text(annotation) if guide=='incomplete' else 'полная' in candidate.annotation_text(annotation)
    data=next(r for r in entry['proposal']['rows'] if r['source_H_stroke_pair']==[2,3])
    assert data['kind']=='source_band_not_confirmed_work' and data['fields']['quantity']['printed_decimal']=='0.00'


@pytest.mark.parametrize('shared',[False,True])
@pytest.mark.parametrize('unit',['комплекс','комплект'])
def test_literal_unit_is_distinct_with_no_quantity_conversion(shared,unit):
    _,_,entry,_=built(shared=shared,unit=unit,guide=None)
    fields=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[2,3])['fields']
    assert fields['unit']['value']==unit and fields['quantity']['printed_decimal']=='0.00'


def test_ordinary_generation_and_globals_unchanged_before_and_after_candidate():
    obs,geom=owned();before=roles.build_pending(obs,geom);sealed=tables._seal(obs,geom,before)
    objects=(roles.UNIT,roles.SCHEMA,roles.NUMBER,roles.QUALITY)
    candidate.construct(obs,geom)
    assert roles._canonical(roles.build_pending(obs,geom))==roles._canonical(before)
    assert tables._canonical(tables._seal(obs,geom,before))==tables._canonical(sealed)
    assert objects==(roles.UNIT,roles.SCHEMA,roles.NUMBER,roles.QUALITY)
    assert before['schema']==roles.SCHEMA and sealed['reader_version']==2
    assert before['header_roles']['number']['state']=='unknown'
    entry=candidate.construct(obs,geom)
    with pytest.raises(tables.TableProblem):tables.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)


@pytest.mark.parametrize('variant',['rds','gpr'])
def test_common_pure_source_review_writer_preserves_annotation_and_literal_fields(variant):
    from developaid_contract_comparison_export import _text
    obs,geom,entry,record=built(guide='incomplete')
    item=candidate.preview(entry,record,obs)
    book=Workbook();book.remove(book.active)
    sheet=review.append_review_sheet(book,[item],text=_text,problem=ValueError)
    annotation_cells=[c for row in sheet for c in row if isinstance(c.value,str) and c.value.startswith('Разметка граф')]
    assert len(annotation_cells)==1 and 'неполная' in annotation_cells[0].value
    note=json.loads(annotation_cells[0].comment.text)
    assert note['header_annotation']['columns'][0]['ordinal'] is None
    assert any(c.value=='0.00' for row in sheet for c in row)
    assert all(c.data_type!='f' for row in sheet for c in row)
    stream=io.BytesIO();book.save(stream);reread=load_workbook(io.BytesIO(stream.getvalue()))
    assert reread.active[annotation_cells[0].coordinate].value==annotation_cells[0].value
    assert variant in ('rds','gpr') # Both native variants use exactly this shared writer.


@pytest.mark.parametrize('kind',['different_cell','identical','different_role','crossing','partial'])
def test_caption_incompatible_or_without_one_unique_closed_cell_is_not_coalesced(kind):
    obs,geom=owned()
    part=next(w for w in obs['words'] if w['text']=='п/п')
    if kind=='different_cell':part['box'][1:4:2]=[115,128]
    elif kind=='identical':part['text']='№'
    elif kind=='different_role':part['text']='Ед. изм'
    elif kind=='crossing':part['box']=[90,65,130,77]
    else:geom['cells'][0]['four_observed_borders']=False
    reseal_words(obs)
    entry=candidate.construct(obs,geom)
    assert all('composite_caption' not in a for a in entry['proposal']['header_roles']['number']['observations'])
    assert quotes.digest(obs)==quotes.digest(copy.deepcopy(obs))


def test_header_below_source_band_does_not_enable_earlier_work_number():
    obs,geom=owned(guide=None)
    for w in obs['words']:
        # Keep a complete caption in its own later measured cell. Sharing
        # the work-number cell would correctly fail whole-caption coverage.
        if w['text']=='№':w['box'][1:4:2]=[205,215]
        elif w['text']=='п/п':w['box'][1:4:2]=[242,255]
    reseal_words(obs);entry=candidate.construct(obs,geom)
    field=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[2,3])['fields']['number']
    assert field['state']=='unknown' and field['value'] is None and field['reason']=='header_not_above_source_band'


@pytest.mark.parametrize('kind',['partial','reversed','duplicate','missing_cell','extra_word','later_band'])
def test_non_guides_keep_literals_and_never_gain_annotation_status(kind):
    obs,geom=owned()
    run=[w for w in obs['words'] if 110<w['box'][1]<130]
    if kind=='partial':run[1]['text']='—'
    elif kind=='reversed':run[0]['text'],run[1]['text']='2','1'
    elif kind=='duplicate':run[1]['text']='3'
    elif kind=='missing_cell':geom['cells'].pop(5)
    elif kind=='extra_word':
        extra=copy.deepcopy(run[1]);extra['text']='extra';extra['box']=[160,115,185,128]
        extra['ocr_identity']=[1,99,1,1,1];obs['words'].append(extra)
    else:
        for w in run:w['box'][1]+=100;w['box'][3]+=100
    reseal_words(obs);original=quotes._canonical(obs);entry=candidate.construct(obs,geom)
    assert not any(row['kind']=='header_annotation' for row in entry['proposal']['rows'])
    assert quotes._canonical(obs)==original
    assert all(row['calculation_eligible'] is False for row in entry['proposal']['rows'])


@pytest.mark.parametrize('kind',['name','quantity','unknown_unit','extra_shared_numeric'])
def test_complex_spelling_does_not_steal_another_column_or_ambiguous_quantity(kind):
    obs,geom=owned(guide=None,shared=kind=='extra_shared_numeric',unit='шт')
    data=[w for w in obs['words'] if w['box'][1]==160]
    if kind=='name':data[1]['text']='комплекс'
    elif kind=='quantity':data[3]['text']='комплекс'
    elif kind=='unknown_unit':data[2]['text']='неизвестно'
    else:
        data[2]['text']='комплекс';data[3]['text']='2'
        extra=copy.deepcopy(data[3]);extra['text']='3';extra['box']=[375,160,390,180]
        extra['ocr_identity'][4]=2;obs['words'].append(extra)
    reseal_words(obs);entry=candidate.construct(obs,geom)
    fields=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[2,3])['fields']
    if kind=='name':assert fields['name']['value']=='комплекс' and fields['unit']['value']=='шт'
    elif kind=='quantity':assert fields['quantity']['value'] is None and fields['unit']['value']=='шт'
    else:assert fields['unit']['value'] is None
    if kind=='extra_shared_numeric':assert fields['quantity']['value'] is None


@pytest.mark.parametrize('literal',['—','–','-','?','+','*','I','O',':'])
def test_digit_free_marks_are_not_corrected_joined_or_turned_into_zero(literal):
    obs,geom=owned(guide=None)
    next(w for w in obs['words'] if w['text']=='0,00')['text']=literal
    reseal_words(obs);entry=candidate.construct(obs,geom)
    field=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[2,3])['fields']['quantity']
    assert field['value'] is field['printed_decimal'] is None and field['raw_quote']==literal
    assert roles._numeric(literal) is None


def reseal_candidate(entry):
    proposal=entry['proposal']
    if 'content_sha256' in proposal:
        proposal['content_sha256']=tables.digest({k:v for k,v in proposal.items() if k!='content_sha256'})
    entry['proposal_sha256']=tables.digest(proposal)
    entry['content_sha256']=tables.digest({k:v for k,v in entry.items() if k!='content_sha256'})


def every_composite(value,fn):
    if isinstance(value,dict):
        if 'composite_caption' in value:fn(value['composite_caption'])
        for child in value.values():every_composite(child,fn)
    elif isinstance(value,list):
        for child in value:every_composite(child,fn)


@pytest.mark.parametrize('kind',['cell_bool','cell_outside','wrong_cell','side_bool','corner_foreign','frame','parts_overlap','word_foreign','native_bool'])
def test_resealed_composite_references_are_strict_source_bound(kind):
    obs,geom,entry,record=built()
    def mutation(proof):
        if kind=='cell_bool':proof['geometry_cell_index']=False
        elif kind=='cell_outside':proof['geometry_cell_index']=len(geom['cells'])
        elif kind=='wrong_cell':proof['geometry_cell_index']=4
        elif kind=='side_bool':proof['side_stroke_indices'][0]=False
        elif kind=='corner_foreign':proof['corner_source_pixel_witnesses'][0]['shared_source_pixel']=[1,1]
        elif kind=='frame':proof['frame_sha256']='f'*64
        elif kind=='parts_overlap':proof['constituents'][1]['source_word_ids']=proof['constituents'][0]['source_word_ids'][:]
        elif kind=='word_foreign':proof['constituents'][0]['source_word_ids']=['p:0:w:9999']
        else:proof['constituents'][0]['native_line_identities'][0][0]=True
    every_composite(entry['proposal'],mutation);reseal_candidate(entry)
    with pytest.raises(tables.TableProblem):candidate.validate(entry,record,obs)


@pytest.mark.parametrize('kind',['cell_bool','cell_outside','HH_bool','VV_bool','ordinal_bool','missing_first_invented','foreign_word','different_band'])
def test_resealed_annotation_refs_cannot_invent_ordinals_or_borrow_a_band(kind):
    obs,geom,entry,record=built(guide='incomplete')
    row=next(row for row in entry['proposal']['rows'] if row['kind']=='header_annotation');ann=row['header_annotation']
    if kind=='cell_bool':ann['columns'][0]['geometry_cell_index']=False
    elif kind=='cell_outside':ann['columns'][0]['geometry_cell_index']=len(geom['cells'])
    elif kind=='HH_bool':ann['source_H_stroke_pair'][0]=True
    elif kind=='VV_bool':ann['columns'][0]['source_V_stroke_pair'][0]=False
    elif kind=='ordinal_bool':ann['columns'][1]['ordinal']=True
    elif kind=='missing_first_invented':ann['columns'][0]['ordinal']=1
    elif kind=='foreign_word':ann['columns'][1]['source_word_ids']=['p:0:w:9999']
    else:ann['source_H_stroke_pair']=[2,3]
    reseal_candidate(entry)
    with pytest.raises(tables.TableProblem):candidate.validate(entry,record,obs)


@pytest.mark.parametrize('kind',['source','page','frame','cell_bool','cell_outside','corner_missing'])
def test_constructor_rejects_foreign_binding_and_bad_measured_cell_refs(kind):
    obs,geom=owned()
    if kind=='source':geom['page']['source_sha256']='f'*64
    elif kind=='page':geom['page']['page']=2
    elif kind=='frame':geom['page']['raster_sha256']='f'*64
    elif kind=='cell_bool':geom['cells'][0]['side_stroke_indices'][0]=False
    elif kind=='cell_outside':geom['cells'][0]['side_stroke_indices'][0]=len(geom['strokes'])
    else:geom['cells'][0]['corner_source_pixel_witnesses'][0]=None
    with pytest.raises((roles.RoleProblem,tables.TableProblem)):candidate.construct(obs,geom)


def test_existing_resource_caps_refuse_before_matching_or_copy(monkeypatch):
    obs,geom=owned()
    monkeypatch.setattr(candidate,'_coalesce',lambda *a,**k:pytest.fail('Matching after exhausted work'))
    with pytest.raises(roles.RoleLimit):candidate.construct(obs,geom,max_work=11)
    class Trap(list):
        def __iter__(self):raise AssertionError('Oversized input traversed')
    malformed=copy.deepcopy(obs);malformed['words']=Trap([None]*20_001)
    with pytest.raises(tables.TableLimit):candidate.construct(malformed,geom)


@pytest.mark.parametrize('kwargs,proposal_sha,entry_sha',[
    ({},'2ca2839a88d7603101e24917a6cab19bd68af5e46c903a53bb5c696d0bb3a67f','e2264d445d8c732f4561b8f2580c1d81266a263deb8a227783761cd907b7ec98'),
    ({'shared':True,'guide':None},'c05ef30f45c1a4a3e39eda38612fcacec37edeccdf4af75f56084a53065c5c2f','a4a14b81e71cf4eaa6632b9d0e069400e3040dc2a90dc5b91a701e4adcbee768'),
    ({'unit':'комплект','guide':'incomplete'},'5735dbdd83031876fceb9e658cce61ed6917cb22c521ae8ebbea54b285cec18d','e8b42a8e8787b9d18fb562723b9a5d4c807415ef7dd0dd85af0e230a091e8940'),
    ({'split':False,'low':True},'2dabcf87616800a938a00946a1825e9e96d83db0acf7d1a6d44d7b46966505e7','50df07815efbe2328600605ba5161730af4043b4632b20749416029d5aa128d6')])
def test_frozen_e348_generated_legacy_byte_goldens(kwargs,proposal_sha,entry_sha):
    # Generated from unmodified e348 roles/tables, not from the new candidate.
    obs,geom=owned(**kwargs)
    for phase in ('before','after'):
        proposal=roles.build_pending(obs,geom);entry=tables._seal(obs,geom,proposal)
        assert tables.digest(proposal)==proposal_sha and tables.digest(entry)==entry_sha
        if phase=='before':candidate.construct(obs,geom)


def test_legacy_full_v1_stays_readable_without_upgrade_and_full_hash_is_not_cache_hash():
    obs,geom=owned();record={'sha256':'a'*64,'pages':1,'scan':{}}
    proposal=roles.build_pending(obs,geom);entry=tables._seal(obs,geom,proposal)
    assert entry['geometry_sha256']!=entry['geometry_cache_sha256']
    old={k:v for k,v in entry.items() if k not in ('geometry_evidence_encoding','geometry_cache_sha256')}
    old.update(reader_version=1,geometry=copy.deepcopy(geom))
    old['content_sha256']=tables.digest({k:v for k,v in old.items() if k!='content_sha256'})
    assert tables.validate(old,record,obs)==old
    assert tables.validate(entry,record,obs)==entry and tables.VERSION==2
    assert candidate.construct(obs,geom)['reader_version']==3


def test_stored_candidate_validation_never_runs_role_or_geometry_parsing(monkeypatch):
    obs,geom,entry,record=built()
    def denied(*a,**k):pytest.fail('Stored validation parsed roles or geometry')
    monkeypatch.setattr(roles,'_numeric',denied);monkeypatch.setattr(roles,'_label',denied)
    monkeypatch.setattr(roles,'_build_pending',denied);monkeypatch.setattr(candidate,'_coalesce',denied)
    monkeypatch.setattr(candidate,'_guide_annotations',denied)
    assert candidate.validate(entry,record,obs)==entry


def test_resealed_composite_cannot_drop_its_closed_cell_witness():
    obs,geom,entry,record=built()
    def remove(value):
        if isinstance(value,dict):
            value.pop('composite_caption',None)
            for child in value.values():remove(child)
        elif isinstance(value,list):
            for child in value:remove(child)
    remove(entry['proposal']);reseal_candidate(entry)
    with pytest.raises(tables.TableProblem,match='missing_closed_cell_witness'):
        candidate.validate(entry,record,obs)


def test_literal_unresolved_first_and_real_work_equal_to_ordinal_are_not_invented():
    obs,geom=owned();next(w for w in obs['words'] if w['text']=='1')['text']='?'
    next(w for w in obs['words'] if w['text']=='0,00')['text']='4'
    reseal_words(obs);entry=candidate.construct(obs,geom)
    annotation=next(r for r in entry['proposal']['rows'] if r['kind']=='header_annotation')['header_annotation']
    assert annotation['state']=='incomplete' and annotation['columns'][0]['raw_quote']=='?'
    assert annotation['columns'][0]['ordinal'] is None
    data=next(r for r in entry['proposal']['rows'] if r['source_H_stroke_pair']==[2,3])
    assert data['kind']=='source_band_not_confirmed_work' and data['fields']['quantity']['printed_decimal']=='4'


def test_complex_and_komplekt_in_two_source_bands_keep_distinct_literals_and_quantities():
    obs,geom=owned(guide=None,unit='комплекс')
    data=[w for w in obs['words'] if w['box'][1]==160]
    for index,(word,text) in enumerate(zip(data,['1.2','Другая работа','комплект','2'])):
        new=copy.deepcopy(word);new['text']=text;new['box'][1]+=60;new['box'][3]+=60
        new['ocr_identity']=[1,80+index,1,1,1];obs['words'].append(new)
    reseal_words(obs);entry=candidate.construct(obs,geom)
    rows={tuple(row['source_H_stroke_pair']):row['fields'] for row in entry['proposal']['rows']}
    assert rows[2,3]['unit']['value']=='комплекс' and rows[3,4]['unit']['value']=='комплект'
    assert rows[2,3]['quantity']['printed_decimal']=='0.00' and rows[3,4]['quantity']['printed_decimal']=='2'


@pytest.mark.parametrize('kind',['word_duplicate','depth','cycle','text','columns'])
def test_preflight_rejects_malformed_or_excessive_generated_input(kind,monkeypatch):
    obs,geom=owned()
    if kind=='word_duplicate':obs['words'].append(copy.deepcopy(obs['words'][0]))
    elif kind in ('depth','cycle'):
        nested=[];geom['proposal']['extra']=nested
        for _ in range(34):child=[];nested.append(child);nested=child
        if kind=='cycle':nested.append(geom)
    elif kind=='text':geom['proposal']['extra']='x'*(tables.MAX_BYTES+1)
    else:geom['strokes']*=52
    monkeypatch.setattr(candidate,'_coalesce',lambda *a,**k:pytest.fail('Matching malformed input'))
    with pytest.raises((roles.RoleProblem,tables.TableProblem)):candidate.construct(obs,geom)


def test_shared_writer_actual_text_comment_budget_has_an_exact_boundary(monkeypatch):
    from developaid_contract_comparison_export import _text
    obs,geom,entry,record=built(guide='incomplete');item=candidate.preview(entry,record,obs)
    def make():
        book=Workbook();book.remove(book.active)
        review.append_review_sheet(book,[item],text=_text,problem=ValueError)
        return book
    book=make();used=book._developaid_scan_review_text_chars
    monkeypatch.setattr(quotes,'MAX_TEXT',used);assert make()._developaid_scan_review_text_chars==used
    monkeypatch.setattr(quotes,'MAX_TEXT',used-1)
    with pytest.raises(ValueError):make()
