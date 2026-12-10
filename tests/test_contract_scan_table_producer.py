"""Ordinary scan producer + same-frame table proposals, with owned OCR stubs."""
import copy
import hashlib
import json
import time
from pathlib import Path

import pytest

import document_processing
import pdf_ocr
import developaid_contract_scan as scan
import developaid_contract_scan_geometry as geometry
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_roles as roles
import developaid_contract_files as files
from tests.test_contract_native_scan_producer import native_pages, profile, record, stored_quotes, stored_tables, TSV_HEADER
from tests.test_scan_table_role_proposals import owned
from tests.test_contract_scan_compact_cache import complete_geometry


@pytest.fixture
def table_pages(native_pages, monkeypatch):
    state = native_pages
    observation, grid, _ = owned(native=True)
    seen = []
    state['source_geometries'] = []
    def recognize(png, capture):
        _, page, turn = png.decode().split(':')
        state['calls'].append((int(page), int(turn)))
        rows = [TSV_HEADER]
        for word in observation['words']:
            x0,y0,x1,y1 = word['box']
            rows.append('\t'.join(map(str,[5,*word['ocr_identity'],x0,y0,x1-x0,y1-y0,
                                            word['confidence'],word['text']])))
        text = 'Договор № 12-ТСТ от 01.09.2025\n'+'работа '*85
        tsv, raw = ('\n'.join(rows)+'\n').encode(), text.encode()
        return {'text':text, '_text_bytes':raw, 'text_sha256':hashlib.sha256(raw).hexdigest(),
            'tsv':tsv, 'tsv_sha256':hashlib.sha256(tsv).hexdigest(), 'frame_sha256':hashlib.sha256(png).hexdigest(),
            'profile':profile(capture['psm'])}
    def measured(png, page, **kwargs):
        seen.append((png, page))
        kwargs['check']()
        value = copy.deepcopy(grid)
        value['page'] = vars(page).copy()
        value['raster_source_binding']['raster_sha256'] = page.raster_sha256
        value.update(schema=geometry.VERSION, state='OBSERVED_RASTER_CANDIDATES_UNACCEPTED',
            calculation_eligible=False, quality_pass=False, table_or_financial_adoption=False)
        complete_geometry(value)
        state['source_geometries'].append(copy.deepcopy(value))
        return value
    monkeypatch.setattr(pdf_ocr, '_recognized_words', recognize)
    monkeypatch.setattr(geometry, 'observe_png', measured)
    state['geometry_calls'] = seen
    return state


def test_ordinary_two_page_producer_passes_selected_same_process_frames_to_geometry_and_roles(table_pages):
    found = record()
    assert table_pages['calls'] == [(0,0),(1,0)]
    assert [x[0] for x in table_pages['geometry_calls']] == [b'OWNED:0:0',b'OWNED:1:0']
    values = stored_tables(found)
    assert scan.BODY_VERSION==6 and scan.TABLE_BODY_VERSION==3 and tables.VERSION==2
    assert len(values) == 2 and scan.body_current(found)
    assert found['scan_body']['coverage_complete'] is True
    assert len({v['word_observation_sha256'] for v in values}) == 2
    for local, value in enumerate(values):
        proposal = value['proposal']
        assert tables.geometry_evidence(value)['page']['page'] == local+1
        assert proposal['local_page_zero_based'] == local and proposal['rows']
        assert proposal['rows'][0]['fields']['quantity']['printed_decimal'] == '2'
        assert proposal['rows'][0]['fields']['amount.total']['printed_decimal'] == '300'
        assert proposal['financial_adoption'] is False and proposal['calculation_eligible'] is False
    assert found['estimates'] == [] and found['schedule'] is None
    encoded = json.dumps(found)
    assert '_frame_png' not in encoded and 'OWNED:0:0' not in encoded
    assert tables.encoded_size({k:found[k] for k in scan.BODY_COMPONENT_FIELDS}) <= scan.MAX_BODY_BYTES


def test_previous_transport_and_geometry_epoch_is_stale_without_touching_active_fields(table_pages):
    current = record()
    assert scan.body_current(current)
    previous = copy.deepcopy(current)
    previous['scan_body']['reader_version'] = 4
    assert not scan.body_current(previous)
    assert files._requires_selected_refresh(previous, True)
    assert not files._requires_selected_refresh(current, True)
    assert {k:v for k,v in current.items() if k not in scan.BODY_COMPONENT_FIELDS} == {
        k:v for k,v in previous.items() if k not in scan.BODY_COMPONENT_FIELDS}


def test_selected_upright_frame_and_word_boxes_share_the_same_page_binding(table_pages):
    old = pdf_ocr._recognized_words
    # Coherent weak native evidence in the wrong turns; exactly the same three candidates.
    def rotated(png,capture):
        value = old(png,capture)
        if not png.endswith(b':90'):
            value['text']='мало'
            value['_text_bytes']=b'\xd0\xbc\xd0\xb0\xd0\xbb\xd0\xbe'
            value['text_sha256']=hashlib.sha256(value['_text_bytes']).hexdigest()
            lines=value['tsv'].decode().splitlines()
            for i in range(1,len(lines)):
                fields=lines[i].split('\t',11);fields[10]='20';lines[i]='\t'.join(fields)
            value['tsv']=('\n'.join(lines)+'\n').encode()
            value['tsv_sha256']=hashlib.sha256(value['tsv']).hexdigest()
        return value
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pdf_ocr,'_recognized_words',rotated)
        found = {'sha256': hashlib.sha256(b'%PDF-OWNED').hexdigest(), 'pages': 2,
            'scan': {'confirmed_at': None}, **scan.read_body(b'%PDF-OWNED',2)}
    assert all(p.rotation==90 and png.endswith(b':90') for png,p in table_pages['geometry_calls'])
    assert all(tables.geometry_evidence(v)['page']['rotation']==90 for v in stored_tables(found))


@pytest.mark.parametrize('change', ['page','frame'])
def test_mismatched_geometry_is_explicit_unknown_without_any_typed_rows(table_pages, monkeypatch, change):
    original = geometry.observe_png
    def mismatched(*args, **kwargs):
        value=original(*args,**kwargs)
        value['page']['page' if change=='page' else 'raster_sha256'] = 99 if change=='page' else 'f'*64
        return value
    monkeypatch.setattr(geometry,'observe_png',mismatched)
    found=record()
    for value in stored_tables(found):
        assert value['geometry'] is None
        assert value['proposal']['rows']==[] and value['proposal']['reason']=='source_roles_unavailable'
    assert scan.body_current(found) and not found['estimates']


def test_ambiguous_or_missing_geometry_keeps_quote_and_unknown_roles_terminal(native_pages):
    found=record()
    assert stored_quotes(found) and scan.body_current(found)
    assert all(v['proposal']['rows']==[] and v['geometry'] is None for v in stored_tables(found))


@pytest.mark.parametrize('failure',[geometry.GeometryProblem('geometry_work_bound'),
    document_processing.Cancelled('OWNED'), document_processing.Expired()])
def test_geometry_resource_cancel_deadline_never_publish_partial_body(table_pages, monkeypatch, failure):
    def fail(*args,**kwargs):raise failure
    monkeypatch.setattr(geometry,'observe_png',fail)
    expected=pdf_ocr.BoundExceeded if isinstance(failure,geometry.GeometryProblem) else type(failure)
    with pytest.raises(expected):record()


def test_shared_body_limit_cannot_be_bypassed_by_adding_geometry(table_pages, monkeypatch):
    monkeypatch.setattr(scan,'MAX_BODY_BYTES',100)
    with pytest.raises(pdf_ocr.BoundExceeded):record()


def test_projection_is_pure_bound_and_does_not_recompute_roles_or_geometry(table_pages, monkeypatch):
    found=record(); saved=copy.deepcopy(found)
    monkeypatch.setattr(roles,'build_pending',lambda *a,**k:pytest.fail('No role algorithm in consumers'))
    monkeypatch.setattr(geometry,'observe_png',lambda *a,**k:pytest.fail('No pixels in consumers'))
    monkeypatch.setattr(pdf_ocr,'_word_profile',lambda:pytest.fail('No runtime/profile discovery'))
    visible=tables.visible_previews({'documents':[found]})
    assert len(visible)==2 and found==saved and scan.body_current(found)
    assert all(v['source']['sha256']==found['sha256'] for v in visible)
    visible[0]['proposal']['rows'].clear()
    assert found==saved


@pytest.mark.parametrize('kind',['source','page','frame','word','geometry','proposal','adoption'])
def test_stored_tampering_is_rejected_and_component_is_stale(table_pages, kind):
    found=record();value=stored_tables(found)[0]
    if kind=='source':value['source_sha256']='e'*64
    elif kind=='page':value['local_page_zero_based']=1
    elif kind=='frame':value['frame_sha256']='e'*64
    elif kind=='word':value['word_observation_sha256']='e'*64
    elif kind=='geometry':
        measured=copy.deepcopy(table_pages['source_geometries'][0]);measured['page']['page']=2
        value['geometry_sha256']=tables.digest(measured)
        value['geometry']=tables._compact_geometry(measured,value['geometry_sha256'])
    elif kind=='proposal':value['proposal']['source_sha256']='e'*64
    else:value['proposal']['rows'][0]['fields']['quantity']['financial_adoption']=True
    # Hashes alone cannot excuse a foreign source/page or an adoption flag.
    if value['geometry'] is not None:value['geometry_cache_sha256']=tables.digest(value['geometry'])
    value['proposal_sha256']=tables.digest(value['proposal'])
    value['content_sha256']=tables.digest({k:v for k,v in value.items() if k!='content_sha256'})
    import developaid_contract_scan_body_cache as cache
    import developaid_contract_scan_table_candidate as candidate
    pairs=list(cache.page_views(found))
    with pytest.raises(tables.TableProblem):candidate.validate(value,found,pairs[0][0])
    pairs[0]=(pairs[0][0],value)
    try:
        changed=cache.pack(pairs)
    except cache.CacheProblem:
        # Foreign source/page roots are rejected before a new component exists.
        assert scan.body_current(found)
        return
    found['scan_body']['body_cache']=changed
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)


def test_duplicate_or_removed_sources_do_not_become_visible(table_pages):
    found=record()
    with pytest.raises(tables.TableProblem):tables.previews([found,copy.deepcopy(found)])
    found['removed_at']='2026-01-01'
    assert tables.previews([found])==[]


def test_body_only_CAS_keeps_all_old_header_financial_and_source_metadata(table_pages,tmp_path,monkeypatch):
    data=b'%PDF-OWNED';sha=hashlib.sha256(data).hexdigest();folder=tmp_path/('d'*64);folder.mkdir()
    old={'sha256':sha,'pages':2,'filename':'OWNED.pdf','reader':18,
        'scan':{'read':{'contract':{'number':'accepted'}},'confirmed_at':'2026-01-01','text':'retained'},
        'price':{'amount':123},'terms':{'manual':True},'signature':{'source':'old'},
        'act':{'number':'retained'},'estimates':[{'retained':True}],'schedule':{'retained':True}}
    path=folder/(sha+'.json');files._json(path,old);before=path.read_bytes()
    import developaid_contract_ownership as ownership
    monkeypatch.setattr(ownership,'require_unpinned_refresh',lambda *_:None)
    fresh=files._reread(folder,sha,old,data,expected_metadata_sha256=hashlib.sha256(before).hexdigest())
    assert {k:v for k,v in fresh.items() if k not in scan.BODY_COMPONENT_FIELDS}==old
    assert stored_tables(fresh) and scan.body_current(fresh)
    monkeypatch.setattr(scan,'read_body',lambda *a: {'price':{'amount':0}})
    with pytest.raises(files.ContractFilesProblem):files._reread(folder,sha,old,data)
    assert files._stored(path)==fresh


def test_capture_discards_private_frames_even_after_exception():
    capture=None
    with pytest.raises(document_processing.Cancelled):
        with pdf_ocr.capture_words() as capture:
            capture['pages'].append({'_frame_png':b'OWNED-TRANSIENT'})
            raise document_processing.Cancelled('OWNED')
    assert capture['pages']==[{}]


def test_same_native_process_uses_fixed_inline_output_parameters(monkeypatch,tmp_path):
    profile_value={'public':profile(6),'engine_path':'OWNED_ENGINE','tessdata_dir':'OWNED_DATA'}
    calls=[]
    def run(argv,**kwargs):
        calls.append(argv);base=Path(argv[2]);base.with_suffix('.txt').write_bytes(b'OWNED')
        base.with_suffix('.tsv').write_bytes(b'OWNED-TSV')
    monkeypatch.setattr(pdf_ocr,'_limited_run',run)
    result=pdf_ocr._recognized_words(b'OWNED-FRAME',{'profile':profile_value})
    assert len(calls)==1 and calls[0][-4:]==['-c','tessedit_create_txt=1','-c','tessedit_create_tsv=1']
    assert 'txt' not in calls[0] and 'tsv' not in calls[0]
    assert result['tsv']==b'OWNED-TSV' and result['frame_sha256']==hashlib.sha256(b'OWNED-FRAME').hexdigest()


def test_runtime_profile_pins_inline_recipe_without_config_files(monkeypatch,tmp_path):
    engine=tmp_path/'owned-engine';engine.write_bytes(b'OWNED-NOT-EXECUTED')
    data=tmp_path/'owned-data';data.mkdir()  # No configs directory and no model bytes.
    assets=[]
    monkeypatch.setattr(pdf_ocr.shutil,'which',lambda *_:str(engine))
    def asset(path,maximum,pins=None):
        assets.append(str(path))
        return hashlib.sha256(str(path).encode()).hexdigest()
    def run(argv,**kwargs):
        target=kwargs['stdout_path']
        target.write_text('List of available languages in "'+str(data)+'" (1):\nrus\n'
            if '--list-langs' in argv else 'tesseract OWNED\n')
    monkeypatch.setattr(pdf_ocr,'_asset_digest',asset)
    monkeypatch.setattr(pdf_ocr,'_limited_run',run)
    monkeypatch.delenv('TESSDATA_PREFIX',raising=False)
    got=pdf_ocr._word_profile()['public']
    assert got['configuration']=={'language':'rus','psm':6,'outputs':['txt','tsv'],
        'parameter_source':'inline','parameters':{'tessedit_create_txt':'1','tessedit_create_tsv':'1'}}
    assert len(assets)==3 and not any('/configs/' in path for path in assets)
    assert any(path.endswith('/rus.traineddata') for path in assets)
    assert got['profile_sha256']==tables.digest({k:v for k,v in got.items() if k!='profile_sha256'})
    # The normal observation accepts the exact recorded inline profile, not a
    # filename/config-file claim reconstructed later by a consumer.
    import developaid_contract_scan_quotes as quotes
    tsv=(TSV_HEADER+'\n5\t1\t1\t1\t1\t1\t10\t10\t20\t20\t95\t0,00\n').encode()
    quote=quotes.from_native_words({'tsv':tsv,'profile':got,'source_sha256':'a'*64,
        'frame_sha256':'b'*64,'local_page_zero_based':0,'dpi':300,'pixels':[900,600],'rotation':0})
    assert quote['words'][0]['text']=='0,00' and quote['provenance']['profile']==got



def test_corrupt_optional_word_quote_has_declared_table_refusal(table_pages):
    found=record()
    found['scan_body']['body_cache']['content_sha256']='0'*64
    with pytest.raises(tables.TableProblem):tables.previews([found])
    assert not scan.body_current(found)


def test_optional_table_structure_limit_precedes_large_list_iteration():
    class Trap(list):
        def __iter__(self):raise AssertionError('list traversed before cardinality bound')
    with pytest.raises(tables.TableLimit):tables.digest(Trap([None]*20_001))
