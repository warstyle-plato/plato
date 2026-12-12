"""Stored source-boundary references only; generated OCR/geometry stubs."""
import copy
import hashlib

import pytest

import developaid_contract_scan as scan
import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_table_observations as tables
from tests.test_contract_native_scan_producer import native_pages, record
from tests.test_contract_scan_table_producer import table_pages


def decoded_pages(found):
    assert scan.body_current(found)
    assert found['scan_table_observations'] == []
    pages = list(cache.page_views(found))
    assert len(pages) == 2 and pages[0][1]['reader_version'] == 3
    return pages


def reseal(found, state, pages, geometry=None):
    observation, value = pages[0]
    proposal = value['proposal']
    if value['geometry'] is not None:
        geometry = copy.deepcopy(state['source_geometries'][0]) if geometry is None else geometry
        proposal['geometry_observation_sha256'] = tables.digest(geometry)
    if 'content_sha256' in proposal:
        proposal['content_sha256'] = tables.digest({k:v for k,v in proposal.items() if k!='content_sha256'})
    # Seal the changed proposal against its actual WORD/geometry witness, then
    # store it through the same codec that ordinary BODY6 consumers unpack.
    changed = tables._seal(observation, geometry, proposal, _generation=value['reader_version'])
    pages[0] = (observation, changed)
    found['scan_body']['body_cache'] = cache.pack(pages)
    found['scan_body']['table_observations'][0]['content_sha256'] = changed['content_sha256']


@pytest.mark.parametrize('kind',['field_H','field_V','header_V'])
def test_resealed_dangling_field_or_header_boundary_is_refused(table_pages,kind):
    found=record();pages=decoded_pages(found);value=pages[0][1]
    field=value['proposal']['rows'][0]['fields']['quantity'];n=len(tables.geometry_evidence(value)['strokes'])
    if kind=='field_H':field['source_H_stroke_pair']=[n+100,n+101]
    elif kind=='field_V':field['source_V_stroke_pair']=[n+100,n+101]
    else:field['label_path'][0]['side_stroke_indices']=[n+100,n+101]
    reseal(found,table_pages,pages)
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)


@pytest.mark.parametrize('kind',['H_bool','H_duplicate','H_wrong_family','H_other_row',
    'V_bool','V_duplicate','V_wrong_family','V_other_header','V_reversed','header_path_other',
    'row_reversed','cell_duplicate','stroke_bool','stroke_outside','corner_bool'])
def test_typed_ordered_same_geometry_lineage_cannot_be_resealed_away(table_pages,kind):
    found=record();pages=decoded_pages(found);value=pages[0][1];geo=copy.deepcopy(table_pages['source_geometries'][0]);proposal=value['proposal']
    row=proposal['rows'][0];field=row['fields']['quantity'];hs=[i for i,s in enumerate(geo['strokes'])if s['family']=='h']
    vs=[i for i,s in enumerate(geo['strokes'])if s['family']=='v']
    if kind=='H_bool':field['source_H_stroke_pair']=[False,hs[1]]
    elif kind=='H_duplicate':field['source_H_stroke_pair']=[hs[0],hs[0]]
    elif kind=='H_wrong_family':field['source_H_stroke_pair']=vs[:2]
    elif kind=='H_other_row':field['source_H_stroke_pair']=hs[1:3]
    elif kind=='V_bool':field['source_V_stroke_pair']=[True,vs[1]]
    elif kind=='V_duplicate':field['source_V_stroke_pair']=[vs[0],vs[0]]
    elif kind=='V_wrong_family':field['source_V_stroke_pair']=hs[:2]
    elif kind=='V_other_header':field['source_V_stroke_pair']=vs[:2]
    elif kind=='V_reversed':field['source_V_stroke_pair'].reverse()
    elif kind=='header_path_other':field['label_path'][0]['side_stroke_indices']=vs[:2]
    elif kind=='row_reversed':row['source_H_stroke_pair'].reverse()
    elif kind=='cell_duplicate':geo['cells'][0]['side_stroke_indices'][1]=geo['cells'][0]['side_stroke_indices'][0]
    elif kind=='stroke_bool':geo['strokes'][0]['first']=False
    elif kind=='stroke_outside':geo['strokes'][vs[0]]['stop']=geo['page']['height']+1
    else:geo['cells'][0]['corner_source_pixel_witnesses'][0]['shared_source_pixel'][0]=False
    reseal(found,table_pages,pages,geo)
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)


@pytest.mark.parametrize('kind',['parent_dangling','header_reversed','source_crossing'])
def test_coherently_resealed_header_and_parent_still_require_real_ordered_boundaries(table_pages,kind):
    found=record();pages=decoded_pages(found);value=pages[0][1];geo=copy.deepcopy(table_pages['source_geometries'][0]);proposal=value['proposal']
    role='amount.material' if kind=='parent_dangling' else 'quantity'
    header=proposal['header_roles'][role]
    if kind=='parent_dangling':
        for node in [header['anchor'],*header['observations']]:
            node['parent']['side_stroke_indices']=[len(geo['strokes'])+1,len(geo['strokes'])+2]
        for row in proposal['rows']:row['fields'][role]['label_path'][0]['side_stroke_indices']=header['anchor']['parent']['side_stroke_indices']
    elif kind=='header_reversed':
        reversed_pair=list(reversed(header['anchor']['side_stroke_indices']))
        for node in [header['anchor'],*header['observations']]:node['side_stroke_indices']=list(reversed_pair)
        for row in proposal['rows']:
            row['fields'][role]['source_V_stroke_pair']=header['anchor']['side_stroke_indices']
            row['fields'][role]['label_path'][0]['side_stroke_indices']=header['anchor']['side_stroke_indices']
    else:
        left,right=header['anchor']['side_stroke_indices']
        geo['strokes'][left]['slope']=2
    reseal(found,table_pages,pages,geo)
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)


def test_valid_lineage_remains_pure_and_keeps_same_proposed_source_values(table_pages,monkeypatch):
    found=record();before=copy.deepcopy(found)
    reseal(found,table_pages,decoded_pages(found))
    import developaid_contract_scan_geometry as geometry
    import developaid_contract_scan_table_roles as roles
    monkeypatch.setattr(geometry,'observe_png',lambda *a,**k:pytest.fail('No geometry recomputation'))
    monkeypatch.setattr(roles,'build_pending',lambda *a,**k:pytest.fail('No role recomputation'))
    shown=tables.previews([found]);assert len(shown)==2 and scan.body_current(found)
    assert shown[0]['proposal']['rows'][0]['fields']['quantity']['printed_decimal']=='2'
    assert found==before


def test_legitimate_missing_header_stays_unknown_without_an_invented_pair(table_pages,monkeypatch):
    import pdf_ocr
    old=pdf_ocr._recognized_words
    def missing(*args,**kwargs):
        value=old(*args,**kwargs);value['tsv']=value['tsv'].replace('Кол-во'.encode(),'Неоднозначно'.encode())
        value['tsv_sha256']=hashlib.sha256(value['tsv']).hexdigest()
        return value
    monkeypatch.setattr(pdf_ocr,'_recognized_words',missing)
    found=record();shown=tables.previews([found]);assert scan.body_current(found)
    field=shown[0]['proposal']['rows'][0]['fields']['quantity']
    assert field['state']=='unknown' and field['value'] is None and field['source_V_stroke_pair'] is None



@pytest.mark.parametrize('kind',['row_none','missing_fields','missing_role','unknown_role','field_none',
    'missing_scalar','bad_state','bool_value','huge_value','numeric_array','decimal_array',
    'unknown_with_zero','row_adopted','wrong_schema','missing_header_anchor'])
def test_malformed_optional_row_or_scalar_is_a_declared_refusal(table_pages,kind):
    found=record();pages=decoded_pages(found);value=pages[0][1];proposal=value['proposal']
    row=proposal['rows'][0];field=row['fields']['quantity']
    if kind=='row_none':proposal['rows'][0]=None
    elif kind=='missing_fields':row.pop('fields')
    elif kind=='missing_role':row['fields'].pop('quantity')
    elif kind=='unknown_role':row['fields']['other']=row['fields'].pop('quantity')
    elif kind=='field_none':row['fields']['quantity']=None
    elif kind=='missing_scalar':field.pop('value')
    elif kind=='bad_state':field['state']='accepted'
    elif kind=='bool_value':field['value']=True
    elif kind=='huge_value':field['value']=10**16
    elif kind=='numeric_array':field['value']=[2]
    elif kind=='decimal_array':field['printed_decimal']=[2]
    elif kind=='unknown_with_zero':field.update(state='unknown',value=0,reason='no_recognized_words')
    elif kind=='row_adopted':row['financial_adoption']=True
    elif kind=='wrong_schema':proposal['schema']='foreign-roles'
    else:proposal['header_roles']['quantity'].pop('anchor')
    reseal(found,table_pages,pages)
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)



@pytest.mark.parametrize('value',[float('nan'),float('inf'),-float('inf'),10**400])
def test_nonfinite_or_overflowing_optional_scalar_is_typed_refusal(table_pages,value):
    found=record();pages=decoded_pages(found)
    field=pages[0][1]['proposal']['rows'][0]['fields']['quantity']
    if type(value) is float:
        # Nonfinite JSON cannot pass the ordinary encoder. Corrupt only the
        # selected scalar of an otherwise normally packed OWN stored component
        # so the consumer still exercises its normal unpack/refusal boundary.
        sentinel='OWNED_NONFINITE_QUANTITY_SCALAR'
        field['value']=sentinel
        reseal(found,table_pages,pages)
        nodes=found['scan_body']['body_cache']['nodes']
        indices=[i for i,node in enumerate(nodes) if node == sentinel]
        assert len(indices)==1
        nodes[indices[0]]=value
        with pytest.raises(cache.CacheProblem,match='body_cache_scalar'):
            list(cache.page_views(found))
    else:
        field['value']=value
        found['scan_body']['body_cache']=cache.pack(pages)
        # This finite JSON integer reaches the original table scalar guard.
        assert list(cache.page_views(found))[0][1]['proposal']['rows'][0]['fields']['quantity']['value']==value
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)


def test_header_parent_requires_full_literal_quote_even_without_body_rows(table_pages):
    found=record();pages=decoded_pages(found);value=pages[0][1];proposal=value['proposal']
    parent=proposal['header_roles']['amount.material']['anchor']['parent']
    parent.pop('raw_quote')
    proposal['rows']=[]
    reseal(found,table_pages,pages)
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)
