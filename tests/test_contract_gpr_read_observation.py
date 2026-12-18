"""OWNED stored JSON/bytes and parser stubs only; no original PDF/OCR/model."""
import copy
import hashlib
import io
import json
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

import developaid_contract_documents as documents
import developaid_contract_estimate_composition as composition
import developaid_contract_estimate_discovery as discovery
import developaid_contract_files as files
import developaid_contract_gpr as gpr
import developaid_contract_gpr_export as gpr_export
import developaid_contract_comparison_export as comparison_export
import developaid_contract_pending_export as pending_export
import developaid_contract_rds as rds
import developaid_contract_scan as scan
import developaid_contract_parse_refresh as preparation
import developaid_contract_ownership as ownership
from tests.test_contract_relative_gpr_calendar import card, ROW, PROJECT, CUT
from tests.contract_rds_fixtures import native_card
from tests.test_contract_price_reader_provenance import approved_price, current_row, pair


def parser_result(old, raw, *, schedule=True):
    value = copy.deepcopy(old)
    value.pop(gpr.READ_OBSERVATION, None)
    value.update(contract={'number':'OWNED-NEW','date':'2026-02-01'},
        price={'changed':'candidate only'}, terms={'changed':'candidate only'},
        signature_evidence={'state':'visible_only','cryptographically_validated':False})
    if schedule:
        value['schedule']['reader_version'] = documents.GPR_READER_VERSION
        value['schedule']['lines'][0].update(name='=OWNED новая строка <script>',quantity=0,unit=None)
    else:
        value['schedule'] = None
    value['estimate_layout'] = discovery.native_coverage(raw,old['pages'],[],[],
        documents.ESTIMATE_READER_VERSION,composition.READER_VERSION)
    return value


def fixture_stage(card, monkeypatch, *, parsed_schedule=True, stale_schedule=True):
    folder, sha, _ = card
    old = files._stored(folder/(sha+'.json'))
    old['signature_evidence'] = {'state':'unknown','cryptographically_validated':False}
    old['price_reader_provenance'] = {'retained_only':'OWNED exact existing value'}
    old['schedule']['assumption'] = documents.CHART_DATES_ASSUMPTION
    old['schedule']['reader_version'] = 1 if stale_schedule else documents.GPR_READER_VERSION
    old.pop('estimate_layout',None)
    # This fixture deliberately changes the active schedule/source preimage.
    # The unrelated start-condition component is completed at that new OWNED
    # parser boundary, without interpreting a source or accepting dates.
    import developaid_contract_relative_start as relative_start
    prior = old.pop(relative_start.FIELD, None)
    if prior is not None:
        witness = old.pop(relative_start.WITNESS_FIELD)
        old.update(relative_start.build(old, witness['page_texts'], prior['coverage']))
    files._json(folder/(sha+'.json'),old)
    raw = (folder/(sha+'.pdf')).read_bytes()  # Newly OWNED bytes from fixture, not an original.
    parsed = parser_result(old,raw,schedule=parsed_schedule)
    calls = []
    def read(value, *, native_only=False):
        assert value==raw and native_only is True
        calls.append(1)
        return copy.deepcopy(parsed)
    monkeypatch.setattr(documents,'read',read)
    return folder,sha,raw,old,parsed,calls


def test_stale_schedule_is_pending_and_old_active_card_stays_exact(card,monkeypatch):
    folder,sha,raw,old,parsed,calls=fixture_stage(card,monkeypatch)
    with monkeypatch.context() as scoped:
        scoped.setattr(files,'_current',lambda folder,sha:files._stored(folder/(sha+'.json')))
        baseline=files.listing(PROJECT,ROW['id'],CUT)
    before=(folder/(sha+'.json')).read_bytes()
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    assert (folder/(sha+'.json')).read_bytes()==before
    assert gpr._read_bytes(gpr.retained_source(fresh))==gpr._read_bytes(gpr.retained_source(old))
    assert fresh['schedule']==old['schedule'] and fresh['schedule']['reader_version']==1
    assert fresh[gpr.READ_OBSERVATION]['candidate']['schedule']==parsed['schedule']
    assert fresh[gpr.READ_OBSERVATION]['financial_adoption']is False
    assert files._requires_refresh(fresh)is False and calls==[1]
    files._json(folder/(sha+'.json'),fresh)
    after=files.listing(PROJECT,ROW['id'],CUT)
    for key in ('plan','fact','control','comparison','price','terms'):
        assert gpr._read_bytes(baseline.get(key))==gpr._read_bytes(after.get(key))
    for key in ('source','schedule','signature_evidence','pending','activation_candidate_set'):
        assert baseline['gpr'][key]==after['gpr'][key]
    assert len(after['gpr']['read_observations'])==1 and calls==[1] and gpr.events(folder)==[]
    assert gpr.visible_read_observations(after)==after['gpr']['read_observations']


def test_layout_only_never_replaces_even_different_parsed_gpr(card,monkeypatch):
    folder,sha,raw,old,parsed,calls=fixture_stage(card,monkeypatch,stale_schedule=False)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    assert fresh['schedule']==old['schedule'] and gpr.READ_OBSERVATION not in fresh
    assert gpr._read_bytes(gpr.retained_source(fresh))==gpr._read_bytes(gpr.retained_source(old))
    assert files._requires_refresh(fresh)is False


@pytest.mark.parametrize('qualified',[True,False])
def test_same_reader_preserves_approved_price_or_existing_numeric_fallback(pair,monkeypatch,qualified):
    folder,sha,raw,old,_,journal_before=approved_price(pair,monkeypatch,18)
    if not qualified:
        old['price']['candidates'][0]['value']=9999  # Existing source conflict; never repaired by parser work.
    old.pop('estimate_layout',None);files._json(folder/(sha+'.json'),old)
    candidate=copy.deepcopy(old);candidate['price']['candidates'][0]['value']=7777
    candidate['estimate_layout']=discovery.native_coverage(raw,old['pages'],[],[],
        documents.ESTIMATE_READER_VERSION,composition.READER_VERSION)
    calls=[]
    def read(value,*,native_only=False):
        assert value==raw and native_only is True
        calls.append(1);return copy.deepcopy(candidate)
    monkeypatch.setattr(documents,'read',read)
    for _ in range(2):
        row=current_row()
        assert row['amount']==2000 and row['source_correction']['role_freshness']['price']is qualified
    kept=files._stored(folder/(sha+'.json'))
    assert gpr._read_bytes(gpr.retained_source(kept))==gpr._read_bytes(gpr.retained_source(old))
    assert calls==[1]
    from tests.test_contract_logical_ownership import PROJECT as PRICE_PROJECT
    import developaid_contract_identity_store as journal
    assert journal.load(PRICE_PROJECT)==journal_before and (folder/(sha+'.pdf')).read_bytes()==raw


def test_unrecognized_new_graph_is_not_empty_or_withdrawal(card,monkeypatch):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch,parsed_schedule=False)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    assert fresh['schedule']==old['schedule'] and fresh[gpr.READ_OBSERVATION]['candidate']['schedule']is None
    assert fresh[gpr.READ_OBSERVATION]['candidate_state']=='not_recognized'
    assert files._requires_refresh(fresh)is False


@pytest.mark.parametrize('field,value', [('reader_version',True),('reader_version',2),('gpr_reader',documents.GPR_READER_VERSION+1),
    ('financial_adoption',0),('candidate_sha256','f'*64),('active_schedule_sha256','e'*64),('coverage',None)])
def test_invalid_observation_never_makes_parser_current(card,monkeypatch,field,value):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    fresh[gpr.READ_OBSERVATION][field]=value
    with pytest.raises(files.ContractFilesProblem):files._requires_refresh(fresh)


def test_conflicting_pending_and_protected_bool_change_refuse(card,monkeypatch):
    folder,sha,raw,old,parsed,_=fixture_stage(card,monkeypatch)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    changed=copy.deepcopy(parsed);changed['schedule']['lines'][0]['name']='different pending'
    with pytest.raises(gpr.ReadObservationProblem):gpr.observe_read(fresh,changed)
    fresh['signature_evidence']['cryptographically_validated']=0
    with pytest.raises(files.ContractFilesProblem):files._requires_refresh(fresh)


@pytest.mark.parametrize('exception',[ValueError('OWNED parse failure'),documents.EstimateLayoutLimit('OWNED limit',2,1)])
def test_parser_failure_does_not_publish_empty_or_current(card,monkeypatch,exception):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch)
    before=(folder/(sha+'.json')).read_bytes()
    def fail(*a,**k):raise exception
    monkeypatch.setattr(documents,'read',fail)
    with pytest.raises(files.ContractFilesProblem):files._reread(folder,sha,old,verified_bytes=raw)
    assert (folder/(sha+'.json')).read_bytes()==before


def test_native_only_refuses_before_scan_but_default_upload_preserved(monkeypatch):
    import pymupdf
    class NoText:
        page_count=1
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def __iter__(self):return iter([SimpleNamespace(get_text=lambda:'')])
    monkeypatch.setattr(pymupdf,'open',lambda **kwargs:NoText())
    calls=[]
    monkeypatch.setattr(scan,'read',lambda *a:calls.append(1)or{'OWNED':'normal scan path'})
    with pytest.raises(ValueError,match='OCR не запускалось'):documents.read(b'OWNED-not-decoded',native_only=True)
    assert calls==[]
    assert documents.read(b'OWNED-not-decoded')=={'OWNED':'normal scan path'}and calls==[1]


def test_plan_descriptors_reuse_exact_held_metadata_only(card,monkeypatch):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch)
    body=json.dumps(old).encode();pin=hashlib.sha256(body).hexdigest();pair=(ROW['id'],'f'*64)
    document={'document_sha256':sha,'metadata':{'sha256':pin}}
    inventory={'cards':[{'raw_id':ROW['id'],'documents':[document]}]}
    reads=[]
    class Held:
        def inventory(self):return self
        def read(self,path):reads.append(path);return body
    monkeypatch.setattr(preparation.identity,'metadata_inventory',lambda *a,**k:inventory)
    context=SimpleNamespace(head='e'*64,active_events={pair:{'action':'correct_sources','payload':{
        'roles':{'price_raw_id':ROW['id']},'price_document_evidence':{'document_sha256':sha}}}})
    guard,stale,_,details=preparation._plan(PROJECT,CUT,context,[(pair,True,'correction')],Held(),{'OWNED':'context'})
    assert len(reads)==len(stale)==1 and len(guard)==64
    descriptor,=details['documents']
    assert descriptor['metadata_sha256']==pin and descriptor['reader']==18
    assert descriptor['refresh_kind']=='components' and descriptor['approved_price_priority']is True
    assert descriptor['components']==['estimate_layout','schedule']
    assert details['counts']=={'total':1,'global':0,'components':{'estimate_layout':1,'schedule':1},
                              'recognized_not_pending_schedules':1}
    assert 'OWNED-NEW'not in json.dumps(details) and 'quote'not in json.dumps(details)


def test_whole_metadata_limit_before_stage_or_publish(card,monkeypatch):
    folder,sha,raw,old,parsed,_=fixture_stage(card,monkeypatch)
    old['retained_diagnostic']='x'*(3*1024*1024)
    files._json(folder/(sha+'.json'),old);before=(folder/(sha+'.json')).read_bytes()
    parsed['schedule']['lines'][0]['name']='y'*(1536*1024)
    monkeypatch.setattr(documents,'read',lambda *a,**k:copy.deepcopy(parsed))
    with pytest.raises(files.ContractFilesProblem,match='4 МиБ'):
        files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    assert (folder/(sha+'.json')).read_bytes()==before


@pytest.mark.parametrize('changed', ['pdf','metadata'])
def test_source_hash_and_publication_CAS_remain_strict(card,monkeypatch,changed):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch)
    before=(folder/(sha+'.json')).read_bytes()
    if changed=='pdf':
        with pytest.raises(files.ContractFilesProblem):files._reread(folder,sha,old,verified_bytes=raw+b'changed')
    else:
        with pytest.raises(files.ContractFilesProblem):
            files._reread(folder,sha,old,verified_bytes=raw,expected_metadata_sha256='0'*64)
    assert (folder/(sha+'.json')).read_bytes()==before


@pytest.mark.parametrize('restore', ['native_remove','native_reupload'])
def test_native_remove_restore_under_pin_never_reparses_or_rewrites_observation(card,monkeypatch,restore):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    files._json(folder/(sha+'.json'),fresh)
    marker=gpr._read_bytes(fresh[gpr.READ_OBSERVATION])
    context=ownership.ReadContext(PROJECT,CUT);pair=(ROW['id'],'f'*64)
    context.pairs[ROW['id']]=pair;context.binding_pins[pair]='a'*64
    token=ownership._CONTEXT.set(context)
    monkeypatch.setattr(documents,'read',lambda *a,**k:pytest.fail('Removal cannot reparse a pinned document.'))
    try:
        removed=files.remove(PROJECT,ROW['id'],sha,cut=CUT)
        assert removed['gpr']['source']is None and removed['gpr']['read_observations']==[]
        assert gpr._read_bytes(files._stored(folder/(sha+'.json'))[gpr.READ_OBSERVATION])==marker
        if restore=='native_remove':
            restored=files.remove(PROJECT,ROW['id'],sha,restore=True,cut=CUT)
        else:
            assert files._store_core(PROJECT,ROW,'OWNED reupload.pdf',raw)['restored']is True
            restored=files.listing(PROJECT,ROW['id'],CUT)
        assert restored['gpr']['source']['sha256']==sha and len(restored['gpr']['read_observations'])==1
        assert gpr._read_bytes(files._stored(folder/(sha+'.json'))[gpr.READ_OBSERVATION])==marker
    finally:ownership._CONTEXT.reset(token)


def test_concurrent_removal_CAS_and_nested_removed_values_stay_protected(card,monkeypatch):
    folder,sha,raw,old,parsed,_=fixture_stage(card,monkeypatch)
    metadata=hashlib.sha256((folder/(sha+'.json')).read_bytes()).hexdigest()
    def concurrent(*a,**k):
        files._json(folder/(sha+'.json'),{**old,'removed_at':'2026-02-12T12:00:00+00:00'})
        return copy.deepcopy(parsed)
    monkeypatch.setattr(documents,'read',concurrent)
    with pytest.raises(files.ContractFilesProblem,match='изменились'):
        files._reread(folder,sha,old,verified_bytes=raw,expected_metadata_sha256=metadata)
    assert files._stored(folder/(sha+'.json'))['removed_at']=='2026-02-12T12:00:00+00:00'
    marker=gpr.observe_read(old,parsed)
    altered={**old,gpr.READ_OBSERVATION:marker,'terms':{'removed_at':None}}
    with pytest.raises(gpr.ReadObservationProblem):gpr.read_observation_current(altered)


def test_callback_cannot_rebase_the_saved_protected_preimage(card,monkeypatch):
    folder,sha,raw,old,parsed,_=fixture_stage(card,monkeypatch,stale_schedule=False)
    before=(folder/(sha+'.json')).read_bytes()
    def changed(*a,**k):
        old['signature_evidence']['cryptographically_validated']=0
        return copy.deepcopy(parsed)
    monkeypatch.setattr(documents,'read',changed)
    with pytest.raises(files.ContractFilesProblem,match='Действующий источник'):
        files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    assert (folder/(sha+'.json')).read_bytes()==before


def test_pending_appendix_same_in_both_native_formatters_without_availability_change(card,monkeypatch):
    folder,sha,raw,old,_,_=fixture_stage(card,monkeypatch)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    files._json(folder/(sha+'.json'),fresh)
    listed={'ok':True,'pending':False,**files.listing(PROJECT,ROW['id'],CUT)}
    listed['rds_comparison']=rds.build(listed)
    unavailable=comparison_export.bind_snapshot(PROJECT,CUT,ROW['id'],listed,ROW)
    assert unavailable['available']is False
    listed['gpr_export']=gpr_export.bind_snapshot(PROJECT,CUT,ROW['id'],listed,ROW)
    assert listed['gpr_export']['available']
    gpr_book=load_workbook(io.BytesIO(gpr_export.workbook(listed['gpr_export'],listed)))
    other=native_card();other['documents'].append(fresh)
    other['gpr']={'read_observations':gpr.read_observation_previews([fresh])}
    import developaid_contract_relative_start as relative_start
    other['gpr']['start_condition_observations']=relative_start.previews([fresh])
    other['comparison_export']=comparison_export.bind_snapshot('Учебный проект',other['rds_comparison']['cut'],other['contract_id'],other,{})
    meta=other['comparison_export']
    rds_book=load_workbook(io.BytesIO(comparison_export.workbook(meta,other['rds_comparison'],other['rds_comparison']['rows'])))
    for book in (gpr_book,rds_book):
        assert book.sheetnames.count(pending_export.GPR_TITLE)==1
        sheet=book[pending_export.GPR_TITLE]
        assert sheet.cell(3,4).value=='=OWNED новая строка <script>' and sheet.cell(3,4).data_type=='s'
        assert sheet.cell(3,6).value==0 and sheet.cell(3,5).value is None
        assert '"financial_adoption": false'in sheet.cell(3,1).comment.text
        assert all(c.data_type!='f'for row in sheet for c in row)
    before=meta['revision'];other['gpr']['read_observations'][0]['candidate_sha256']='d'*64
    with pytest.raises((gpr.ReadObservationProblem,comparison_export.ExportProblem)):
        comparison_export.select_snapshot(other,'Учебный проект',other['rds_comparison']['cut'],other['contract_id'],before,[])


def test_unread_standalone_schedule_only_requests_review(card, monkeypatch):
    folder, sha, raw, old, parsed, calls = fixture_stage(card, monkeypatch)
    old.update(schedule=None, estimates=[], warnings=[documents.MISSING_SCHEDULE])
    import developaid_contract_relative_start as relative_start
    old.pop(relative_start.FIELD, None)
    old.pop(relative_start.WITNESS_FIELD, None)
    for name in ('contract.pdf', 'groupGPR.pdf'):
        assert 'schedule' not in files._component_refresh_fields(dict(old, filename=name))
    for name in ('02_GPR_attachment.pdf', 'ГПР.pdf'):
        assert 'schedule' in files._component_refresh_fields(dict(old, filename=name))
    old['filename'] = 'ГПР.pdf'
    files._json(folder/(sha+'.json'), old)
    import main
    import developaid_monitor_contracts as contracts
    monkeypatch.setattr(contracts, 'build', lambda *a, **kw: {'rows':[copy.deepcopy(ROW)], 'cut':CUT})
    for _ in range(2):
        result = main.core._monitor_cumulative_execute('documents',
            dict(project=PROJECT, contract_id=ROW['id'], cut=CUT))
        assert result['ok'], result.get('detail')
        assert not result['gpr']['source']
        assert len(result['gpr']['read_observations']) == 1
        fresh = files._stored(folder/(sha+'.json'))
        assert fresh['schedule'] is None and not files._requires_refresh(fresh)
        assert fresh['price_reader_provenance'] == old['price_reader_provenance']
        assert gpr.events(folder) == [] and calls == [1]


@pytest.mark.parametrize('operation, observation, expected', [
    ('documents', False, 1), ('documents', True, 2), ('document-upload', True, 1),
])
def test_one_retry_only_for_observation_reads(monkeypatch, operation, observation, expected):
    import main
    calls = []

    def conflict(*args):
        calls.append(args[0])
        return {'ok': False, 'status': 409}

    monkeypatch.setattr(main.core, '_monitor_cumulative_execute_scoped', conflict)
    monkeypatch.setattr(files, 'observation_revision', lambda: len(calls) if observation else 0)
    result = main.core._monitor_cumulative_execute(operation, {'project': PROJECT})
    assert result == {'ok': False, 'status': 409}
    assert calls == [operation] * expected
