"""Compact optional cache: generated words/geometry only; no source/OCR calls."""
import copy
import hashlib
import io
import json
from unittest.mock import patch

import pytest

import developaid_contract_scan as scan
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_roles as roles
from tests.test_contract_native_scan_producer import profile, TSV_HEADER
from tests.test_scan_table_role_proposals import owned

DENSE_DATA = b'OWNED generated two-page source, not a PDF'
DENSE_SOURCE = hashlib.sha256(DENSE_DATA).hexdigest()

def complete_geometry(grid):
    """Give generated fixtures the same declared fields as the native result."""
    from developaid_contract_scan_geometry import VERSION
    grid.setdefault('schema',VERSION)
    grid.setdefault('state','OBSERVED_RASTER_CANDIDATES_UNACCEPTED')
    grid['page'].setdefault('geometry_version',VERSION)
    grid.setdefault('raster_encoding','png')
    grid.setdefault('proposal',{'schema':'owned-preview','status':'unaccepted_family_angles_candidate'})
    grid.setdefault('rejected_hypotheses',[])
    grid.setdefault('anchor_fit_evidence',[])
    if grid.get('schema') == VERSION:grid.setdefault('source_enclosures',[])
    grid.setdefault('two_family_candidate_model',True)
    grid.setdefault('single_rigid_rotation_asserted',False)
    grid.setdefault('pixel_coordinate_affine',[1,0,0,1,0,0])
    grid.setdefault('color_source_mode','L')
    grid.setdefault('full_resolution_source_mask',{'gray_max':112,'RGB_spread_below':60})
    grid.setdefault('PNG_resolution_metadata_DPI',[300,300])
    grid.setdefault('caller_supplied_DPI',300)
    grid.setdefault('every_stroke_has_contiguous_original_pixel_support',True)
    grid.setdefault('every_stroke_has_8_connected_selected_source_pixels',True)
    grid.setdefault('gaps_interpolated',False)
    grid.setdefault('full_resolution_source_support_checked',True)
    grid.setdefault('original_PDF_affine_reconstructed',False)
    grid.setdefault('OCR_or_color_semantics_inferred',False)
    grid.setdefault('source_frame_unchanged',True)
    grid.setdefault('calculation_eligible',False)
    grid.setdefault('quality_pass',False)
    grid.setdefault('table_or_financial_adoption',False)
    for stroke in grid['strokes']:
        for name,value in [('anchor_samples',8),('fit_anchor_max',0),('fit_anchor_rms',0),
                ('line_angle_degrees',0),('rejected_anchor_samples',0),
                ('support_distance_max',0),('support_distance_rms',0)]:stroke.setdefault(name,value)
    for cell in grid['cells']:
        for name,value in [('region_index',0),('content',None),('merged_cell_meaning',None),
                           ('calculation_eligible',False)]:cell.setdefault(name,value)
    if 'regions' not in grid:
        hs=[i for i,s in enumerate(grid['strokes']) if s['family']=='h']
        vs=[i for i,s in enumerate(grid['strokes']) if s['family']=='v']
        def point(h,v):return [grid['strokes'][v]['intercept'],grid['strokes'][h]['intercept']]
        outline=[point(hs[0],vs[0]),point(hs[0],vs[-1]),point(hs[-1],vs[-1]),point(hs[-1],vs[0])]
        grid['regions']=[{'horizontal_indices':hs,'vertical_indices':vs,
            'stroke_indices':list(range(len(grid['strokes']))),'native_pixel_outline':outline,
            'outline_shared_source_pixels':copy.deepcopy(outline),
            'supported_intersections':[[h,v,{'native_intersection':point(h,v),
                'shared_source_pixel':point(h,v)}] for h in hs for v in vs],
            'closure_origin':'measured_closed_subset','closed_body_core_at_least_2x2_cells':True,
            'body_grid_source_certificate':{'horizontal_indices':hs[:3],'vertical_indices':vs[:3],
                'shared_source_pixel_witnesses':[point(h,v) for h in hs[:3] for v in vs[:3]]}}]
    return grid


def dense_page(local, bands=30):
    """Independent generated page namespaces, source labels and measured spans."""
    original, grid, body = owned(native=True, nine=True)
    width, height = 1200, 2200
    hs = [110+60*i for i in range(bands+1)]
    vs = [s['intercept'] for s in grid['strokes'] if s['family'] == 'v']
    strokes = []
    for family, positions, stop in [('h', hs, width), ('v', vs, height)]:
        for position in positions:
            endpoints = [[0,position],[stop-1,position]] if family == 'h' else [[position,0],[position,stop-1]]
            strokes.append({'family':family,'intercept':position,'slope':0,'first':0,'stop':stop,
                'endpoints':endpoints,'observed_samples':stop,'hypothesis':len(strokes)})
    cells, intersections = [], []
    for i,y in enumerate(hs):
        for j,x in enumerate(vs):
            intersections.append([i,len(hs)+j,{'native_intersection':[x,y],'shared_source_pixel':[x,y]}])
    for i in range(bands):
        for j in range(len(vs)-1):
            quad = [[vs[j],hs[i]],[vs[j+1],hs[i]],[vs[j+1],hs[i+1]],[vs[j],hs[i+1]]]
            cells.append({'region_index':0,'row_slot':i,'column_slot':j,
                'side_stroke_indices':[i,i+1,len(hs)+j,len(hs)+j+1],
                'native_pixel_quad':quad,'corner_source_pixel_witnesses':[
                    {'native_intersection':p,'shared_source_pixel':list(p)} for p in quad],
                'four_observed_borders':True,'content':None,'merged_cell_meaning':None,
                'calculation_eligible':False})
    frame = hashlib.sha256(('OWNED-frame-'+str(local)).encode()).hexdigest()
    grid.update(strokes=strokes,cells=cells,
        regions=[{'horizontal_indices':list(range(len(hs))),
            'vertical_indices':list(range(len(hs),len(strokes))),
            'stroke_indices':list(range(len(strokes))), 'supported_intersections':intersections,
            'native_pixel_outline':[[0,hs[0]],[vs[-1],hs[0]],[vs[-1],hs[-1]],[0,hs[-1]]],
            'outline_shared_source_pixels':[[0,hs[0]],[vs[-1],hs[0]],[vs[-1],hs[-1]],[0,hs[-1]]],
            'closure_origin':'measured_closed_subset','closed_body_core_at_least_2x2_cells':True,
            'body_grid_source_certificate':{'horizontal_indices':[0,1,2],
                'vertical_indices':list(range(len(hs),len(hs)+3)),
                'shared_source_pixel_witnesses':[[x,y] for y in hs[:3] for x in vs[:3]]}}],
        schema='owned-source-geometry',calculation_eligible=False,quality_pass=False,
        table_or_financial_adoption=False)
    grid['page'].update(page=local+1,raster_sha256=frame,height=height,source_sha256=DENSE_SOURCE)
    grid['raster_source_binding']['raster_sha256']=frame
    grid['anchor_fit_evidence']=[]
    for index,stroke in enumerate(strokes):
        points=[[float(x),float(stroke['intercept'])] for x in range(0,stroke['stop'],16)]
        grid['anchor_fit_evidence'].append({'family':stroke['family'],'hypothesis':index,
            'original_anchor_count':len(points),'required_original_consensus':len(points)*9//10+1,
            'retained_anchor_count':len(points)-1,'excluded_anchor_indices':[0],
            'excluded_anchors_are_unknown':True,'exclusion_stages':['initial_robust_consensus'],
            'source_anchors_primary_secondary':points,'refusal_reason':None,'fits':[],
            'fit_iteration_bound':len(points)})
    headers=[w for w in original['words'] if w not in body.values()]
    words=copy.deepcopy(headers)
    for i in range(bands):
        for role,template in body.items():
            word=copy.deepcopy(template)
            word['box']=[word['box'][0],hs[i]+20,word['box'][2],hs[i]+35]
            word['ocr_identity']=[1,1,1,100+i,len(words)+1]
            if role=='quantity' and i==0:word['text']='0,00'
            if role=='amount.material' and i==0:word['text']='—'
            if role=='name' and i==0:word['text']='=1+1'
            words.append(word)
    lines=[TSV_HEADER]
    for word in words:
        x0,y0,x1,y1=word['box']
        lines.append('\t'.join(map(str,[5,*word['ocr_identity'],x0,y0,x1-x0,y1-y0,
            word['confidence'],word['text']])))
    observation=quotes.from_native_words({'tsv':('\n'.join(lines)+'\n').encode(),
        'source_sha256':DENSE_SOURCE,'frame_sha256':frame,'local_page_zero_based':local,
        'pixels':[width,height],'rotation':0,'dpi':300,'profile':profile(6)})
    complete_geometry(grid)
    proposal=roles.build_pending(observation,grid)
    entry=tables._seal(observation,grid,proposal)
    return observation,grid,proposal,entry


def dense_record():
    pages=[dense_page(i) for i in range(2)]
    capture={'errors':[],'pages':[],'orientation_decisions':[]}
    for i,(observation,_,_,_) in enumerate(pages):
        p=observation['provenance']
        capture['pages'].append({'source_sha256':DENSE_SOURCE,'local_page_zero_based':i,'source_page_count':2})
        capture['orientation_decisions'].append({'source_sha256':DENSE_SOURCE,'local_page_zero_based':i,
            'rotation':0,'frame_sha256':p['frame_sha256'],'tsv_sha256':p['tsv_sha256'],
            'text_sha256':hashlib.sha256(b'OWNED').hexdigest(),'profile_sha256':p['profile']['profile_sha256'],
            'score':95,'state':'quality_supported','reason':'quality_gate_alternatives_not_tested',
            'alternatives_tested':False,'margin':None,'accuracy_accepted':False,
            'financial_adoption':False,'header_approval':False})
    # Frozen BODY5 fixture: its psm6/table2 raw representation remains readable
    # after the epoch6 producer changes. No current producer is impersonated.
    observations=[page[0] for page in pages]
    entries=[page[3] for page in pages]
    component={'scan_source_quotes':observations,'scan_table_observations':entries,
        'scan_body':{'reader_version':5,'table_reader_version':2,'source_sha256':DENSE_SOURCE,
            'total_pages':2,'page_limit':3,'attempted_pages':[0,1],'observed_pages':[0,1],
            'configuration':{'dpi':300,'psm':6,'max_pages':3,'upright':True},
            'table_observations':[{'page':i,'content_sha256':v['content_sha256']} for i,v in enumerate(entries)],
            'observations':[{'page':i,'content_sha256':v['content_sha256'],
                'profile_sha256':v['provenance']['profile']['profile_sha256']} for i,v in enumerate(observations)],
            'orientation_decisions':capture['orientation_decisions'],'orientation_unresolved_pages':[],
            'coverage_complete':True,'word_coverage_complete':True,'remaining_unknown_pages':0,
            'state':'complete','errors':[],'financial_adoption':False,'header_approval':False}}
    record={'sha256':DENSE_SOURCE,'filename':'OWNED.pdf','pages':2,'scan':{'confirmed_at':None},
        'estimates':[],'schedule':None,'act':None,**component}
    return record,pages


def legacy_entry(observation,geometry,proposal):
    entry={'schema':tables.SCHEMA,'reader_version':1,
        'source_sha256':observation['provenance']['source_sha256'],
        'local_page_zero_based':observation['provenance']['local_page_zero_based'],
        'global_original_page':None,'frame_sha256':observation['provenance']['frame_sha256'],
        'word_observation_sha256':observation['content_sha256'],
        'geometry_sha256':tables.digest(geometry),'proposal_sha256':tables.digest(proposal),
        'geometry':geometry,'proposal':proposal,'financial_adoption':False,
        'calculation_eligible':False,'header_approval':False,'text_accuracy_accepted':False}
    return {**entry,'content_sha256':tables.digest(entry)}


def test_dense_two_page_cache_fits_unchanged_cap_and_keeps_all_typed_lineage(monkeypatch):
    record,pages=dense_record()
    before=copy.deepcopy(record)
    full=[legacy_entry(*p[:3]) for p in pages]
    # A plain serializer measures the old oversized representation; production
    # bounds are not raised to serialize it as a valid optional component.
    plain=lambda v:len(json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())
    assert plain({'scan_body':record['scan_body'],'scan_source_quotes':record['scan_source_quotes'],
        'scan_table_observations':full})>scan.MAX_BODY_BYTES
    assert tables.encoded_size({k:record[k] for k in scan.BODY_COMPONENT_FIELDS})<scan.MAX_BODY_BYTES
    assert scan._legacy_body_current(record) and not scan.body_current(record)
    assert record['scan_body']['coverage_complete'] is True
    previous=copy.deepcopy(record);previous['scan_body']['reader_version']=4
    assert not scan.body_current(previous)
    monkeypatch.setattr(roles,'build_pending',lambda *a,**k:pytest.fail('No role recomputation in projection'))
    visible=tables.previews([record])
    assert len(visible)==2 and record==before
    for i,(observation,geometry,proposal,entry) in enumerate(pages):
        assert entry['geometry_sha256']==tables.digest(geometry)==proposal['geometry_observation_sha256']
        assert entry['geometry_cache_sha256']==tables.digest(entry['geometry'])
        projected=tables.geometry_evidence(entry)
        for key in ('page','strokes','cells','regions','raster_source_binding'):
            assert projected[key]==geometry[key]
        assert entry['proposal']==proposal and visible[i]['proposal']==proposal
        assert proposal['rows'][0]['fields']['quantity']['printed_decimal']=='0.00'
        assert proposal['rows'][0]['fields']['quantity']['value']==0
        assert proposal['rows'][0]['fields']['amount.material']['value'] is None
        assert proposal['rows'][0]['fields']['unit_price.total']['value'] is None
        for original,summary in zip(geometry['anchor_fit_evidence'],projected['anchor_fit_evidence']):
            assert summary['excluded_source_anchors_primary_secondary']==[[0,original['source_anchors_primary_secondary'][0]]]
            assert 'source_anchors_primary_secondary' not in summary
        assert all(w['id'].startswith('p:'+str(i)+':') for w in observation['words'])


@pytest.mark.parametrize('variant',['rds','gpr'])
def test_both_literal_books_keep_same_values_comments_and_words_as_full_cache(variant):
    from openpyxl import load_workbook
    import developaid_contract_comparison_export as rds
    import developaid_contract_gpr_export as gpr
    import developaid_contract_scan_quote_export as review
    from tests.test_contract_scan_source_quotes import source_card
    record,pages=dense_record()
    full_record=copy.deepcopy(record)
    full_record['scan_table_observations']=[legacy_entry(*p[:3]) for p in pages]
    outputs=[]
    for value in (record,full_record):
        cached=source_card(value)
        assert cached['comparison_export']['available'] is cached['gpr_export']['available'] is False
        meta=cached['source_review_export'][variant]
        assert meta['available'] is True and meta['financial_available'] is False
        data=gpr.workbook(meta,cached) if variant=='gpr' else rds.workbook(meta,cached['rds_comparison'],[])
        book=load_workbook(io.BytesIO(data),data_only=False)
        outputs.append([(sheet.title,[(c.coordinate,c.value,c.data_type,c.comment.text if c.comment else None)
            for row in sheet for c in row if c.value is not None]) for sheet in book])
        assert all(c.data_type!='f' for sheet in book for row in sheet for c in row)
    assert outputs[0]==outputs[1]


@pytest.mark.parametrize('kind',['bool','forward','negative','missing','unreferenced','key_bool','keys_duplicate'])
def test_bad_compact_reference_is_refused_before_expansion(kind,monkeypatch):
    data={'key_sets':[['x']],'nodes':[[None,[1]], [0,[[0]]]],'root':1}
    if kind=='bool':data['nodes'][1][1][0]=[False]
    elif kind=='forward':data['nodes'][1][1][0]=[1]
    elif kind=='negative':data['nodes'][1][1][0]=[-1]
    elif kind=='missing':data['nodes'][1][1][0]=[5]
    elif kind=='unreferenced':data['nodes'][1][1][0]=0
    elif kind=='key_bool':data['nodes'][1][0]=False
    else:data['key_sets'][0]=['x','x'];data['nodes'][1][1].append(0)
    with pytest.raises(tables.TableProblem):tables._expand_geometry(data,'a'*64)


def test_tiny_reference_dag_cannot_amplify_materialized_tree():
    nodes=[[None,['literal']]]
    for i in range(20):nodes.append([None,[[i],[i]]])
    value={'key_sets':[],'nodes':nodes,'root':len(nodes)-1}
    with pytest.raises(tables.TableLimit,match='expansion'):tables._expand_geometry(value,'a'*64)


@pytest.mark.parametrize('key',['full_computational_result_reconstructed','successful_anchor_arrays_retained'])
def test_compact_presence_constants_do_not_treat_integer_zero_as_false(key):
    _,_,_,entry=dense_page(0,bands=2)
    packed=entry['geometry']
    for key_index,names in enumerate(packed['key_sets']):
        if key in names:
            node=next(n for n in packed['nodes'] if n[0]==key_index)
            node[1][names.index(key)]=0
            break
    else:pytest.fail('Declared projection constants missing')
    with pytest.raises(tables.TableProblem,match='full_commitment'):
        tables._expand_geometry(packed,entry['geometry_sha256'])


def test_exact_json_types_are_not_collapsed_and_refused_anchors_remain_unknown():
    _,geometry,_,_=dense_page(0,bands=2)
    geometry['proposal']['values']=[None,0,0.0,False,-0.0]
    geometry['anchor_fit_evidence']=[{'family':'h','hypothesis':0,'refusal_reason':'source_consensus',
        'source_anchors_primary_secondary':[[1.0,2.0]],'excluded_anchor_indices':[0]}]
    sha=tables.digest(geometry)
    result=tables._expand_geometry(tables._compact_geometry(geometry,sha),sha)
    assert json.dumps(result['proposal']['values'])==json.dumps(geometry['proposal']['values'])
    assert result['anchor_fit_evidence']==geometry['anchor_fit_evidence']


@pytest.mark.parametrize('kind',['source','frame','word','full','cache','proposal','bool_version'])
def test_resealed_compact_entry_still_requires_bound_source_and_both_commitments(kind):
    observation,geometry,proposal,entry=dense_page(0,bands=2)
    record={'sha256':DENSE_SOURCE,'filename':'OWNED.pdf','pages':2,'scan':{'confirmed_at':None}}
    if kind=='source':entry['source_sha256']='f'*64
    elif kind=='frame':entry['frame_sha256']='f'*64
    elif kind=='word':entry['word_observation_sha256']='f'*64
    elif kind=='full':entry['geometry_sha256']='f'*64
    elif kind=='cache':entry['geometry_cache_sha256']='f'*64
    elif kind=='proposal':entry['proposal']['rows'][0]['fields']['quantity']['source_H_stroke_pair']=[False,2]
    else:entry['reader_version']=True
    entry['proposal_sha256']=tables.digest(entry['proposal'])
    entry['content_sha256']=tables.digest({k:v for k,v in entry.items() if k!='content_sha256'})
    with pytest.raises(tables.TableProblem):tables.validate(entry,record,observation)


def test_old_full_format_is_read_as_version_one_without_silent_upgrade():
    observation,geometry,proposal,_=dense_page(0,bands=2)
    entry=legacy_entry(observation,geometry,proposal)
    record={'sha256':DENSE_SOURCE,'filename':'OWNED.pdf','pages':2,'scan':{'confirmed_at':None},
        'scan_source_quotes':[observation],'scan_table_observations':[entry]}
    before=copy.deepcopy(record)
    assert tables.previews([record])[0]['geometry_evidence_encoding']=='full-v1'
    assert record==before and record['scan_table_observations'][0]['reader_version']==1
    assert not scan.body_current(record)


@pytest.mark.parametrize('kind',['unknown','missing','missing_anchor','unknown_anchor'])
def test_new_or_missing_geometry_fields_are_not_silently_projected(kind):
    _,geometry,_,_=dense_page(0,bands=2)
    if kind=='unknown':geometry['future_source_witness']={'must_not_disappear':True}
    elif kind=='missing':geometry.pop('source_frame_unchanged')
    elif kind=='missing_anchor':geometry['anchor_fit_evidence'][0].pop('excluded_anchor_indices')
    else:geometry['anchor_fit_evidence'][0]['future_source_witness']='x'
    with pytest.raises(tables.TableProblem):tables._compact_geometry(geometry,tables.digest(geometry))
