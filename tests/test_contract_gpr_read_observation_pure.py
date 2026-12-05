"""Pure JSON/held-metadata/in-memory sheets; no PDF/PNG/stat/parser/OCR."""
import copy
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from openpyxl import Workbook, load_workbook
import developaid_contract_documents as documents
import developaid_contract_gpr as gpr
import developaid_contract_files as files
import developaid_contract_estimate_discovery as discovery
import developaid_contract_estimate_composition as composition
import developaid_contract_parse_refresh as preparation
import developaid_contract_pending_export as pending
import developaid_contract_comparison_export as export


def values():
    data=b'OWNED identity bytes, not a PDF';sha=hashlib.sha256(data).hexdigest()
    old={'sha256':sha,'filename':'OWNED metadata only','reader':18,'pages':1,'contract':{'number':'OWNED','date':'2026-01-01'},
         'agreement':None,'price':None,'terms':{'removed_at':None},'estimates':[],
         'schedule':{'assumption':documents.CHART_DATES_ASSUMPTION,'reader_version':1,
             'lines':[{'code':'1','name':'OWNED old','quantity':5,'start':'2026-01-01','finish':'2026-01-02','page':1}]}}
    old['estimate_layout']=discovery.bound_layout(old,discovery.native_coverage(data,1,[],[],
        documents.ESTIMATE_READER_VERSION,composition.READER_VERSION))
    parsed=copy.deepcopy(old);parsed['schedule']['reader_version']=2
    parsed['schedule']['lines'][0].update(name='=OWNED <name>',quantity=0,unit=None)
    return old,parsed


@pytest.mark.parametrize('mutation',['source','schedule','legal','signature','provenance','nested_removed',
                                    'bool_epoch','future_epoch','coverage_bool','candidate','missing'])
def test_pure_forgery_cannot_clear_component_debt(mutation):
    old,parsed=values();record={**old,gpr.READ_OBSERVATION:gpr.observe_read(old,parsed)}
    assert files._requires_refresh(record)is False
    if mutation=='source':record['sha256']='f'*64
    elif mutation=='schedule':record['schedule']['lines'][0]['quantity']=False
    elif mutation=='legal':record['contract']['number']='OTHER'
    elif mutation=='signature':record['signature_evidence']=None
    elif mutation=='provenance':record['price_reader_provenance']=None
    elif mutation=='nested_removed':record['terms']['removed_at']=False
    elif mutation=='bool_epoch':record[gpr.READ_OBSERVATION]['reader_version']=True
    elif mutation=='future_epoch':record[gpr.READ_OBSERVATION]['gpr_reader']=3
    elif mutation=='coverage_bool':record[gpr.READ_OBSERVATION]['coverage']['page_count']=True
    elif mutation=='candidate':record[gpr.READ_OBSERVATION]['candidate']['schedule']['lines'][0]['name']='tampered'
    else:record[gpr.READ_OBSERVATION].pop('coverage')
    with pytest.raises(files.ContractFilesProblem):files._requires_refresh(record)


def test_pure_withdrawal_is_eligibility_only_and_proposal_immutable():
    old,parsed=values();marker=gpr.observe_read(old,parsed);frozen=gpr._read_bytes(marker)
    record={**old,gpr.READ_OBSERVATION:marker}
    removed={**record,'removed_at':'2026-01-03T00:00:00+00:00'}
    assert gpr.read_observation_current(removed)and not gpr._usable(removed)
    assert gpr.read_observation_previews([removed])==[]
    assert gpr._read_bytes(removed[gpr.READ_OBSERVATION])==frozen
    assert gpr._read_bytes(gpr.retained_source(record))!=gpr._read_bytes(gpr.retained_source(removed))
    assert gpr.read_source_preimage(record)==gpr.read_source_preimage(removed)
    assert gpr._usable(record)and gpr.read_observation_current(record)


def test_pure_pending_none_never_becomes_empty_active_or_activation_candidate():
    old,parsed=values();parsed['schedule']=None
    record={**old,gpr.READ_OBSERVATION:gpr.observe_read(old,parsed)}
    assert record['schedule']==old['schedule']and gpr.accepted(record,[])
    assert gpr._candidate(record)==gpr._candidate(old)
    assert gpr.counted([record])[0]['schedule']==old['schedule']
    assert record[gpr.READ_OBSERVATION]['candidate']['schedule']is None
    assert files._requires_refresh(record)is False


def test_pure_plan_reads_held_JSON_once_and_guard_binds_observation_epoch(monkeypatch):
    old,_=values();raw=json.dumps(old).encode();sha=old['sha256'];rid='b'*64;pair=(rid,'c'*64)
    reads=[]
    class Held:
        def inventory(self):return self
        def read(self,path):reads.append(path);return raw
    inventory={'cards':[{'raw_id':rid,'documents':[{'document_sha256':sha,
        'metadata':{'sha256':hashlib.sha256(raw).hexdigest()}}]}]}
    monkeypatch.setattr(preparation.identity,'metadata_inventory',lambda *a,**k:inventory)
    monkeypatch.setattr(preparation.identity,'_safe_path',lambda *parts:Path('/OWNED_METADATA').joinpath(*parts[1:]))
    monkeypatch.setattr(preparation.store,'project_scope',lambda project:'d'*64)
    ctx=SimpleNamespace(head='e'*64,active_events={})
    before,stale,_,details=preparation._plan('OWNED','2026-01-03',ctx,[(pair,True)],Held(),{})
    assert len(reads)==len(stale)==1 and details['counts']['total']==1
    assert details['documents'][0]['components']==['schedule']
    monkeypatch.setattr(gpr,'READ_VERSION',2)
    after,_,_,_=preparation._plan('OWNED','2026-01-03',ctx,[(pair,True)],Held(),{})
    assert before!=after and len(reads)==2


def test_pure_literal_sheet_retains_zero_unknown_basis_and_no_formula():
    old,parsed=values();record={**old,gpr.READ_OBSERVATION:gpr.observe_read(old,parsed)}
    observations=gpr.read_observation_previews([record])
    book=Workbook();pending.append_gpr_review_sheet(book,observations,text=export._text,number=export._number,problem=export.ExportProblem)
    raw=io.BytesIO();book.save(raw);sheet=load_workbook(io.BytesIO(raw.getvalue()))[pending.GPR_TITLE]
    assert sheet.cell(3,4).value=='=OWNED <name>'and sheet.cell(3,4).data_type=='s'
    assert sheet.cell(3,6).value==0 and sheet.cell(3,5).value is None
    assert 'Основа границ'in sheet.cell(3,10).value
    assert all(c.data_type!='f'for row in sheet for c in row)


@pytest.mark.parametrize('value',[True,2.0,3])
def test_pure_bad_active_epoch_never_becomes_read_current(value):
    old,parsed=values();old['schedule']['reader_version']=value
    with pytest.raises(files.ContractFilesProblem):files._requires_refresh(old)
    with pytest.raises(gpr.ReadObservationProblem):gpr.observe_read(old,parsed)


def test_pure_false_projection_and_header_text_overflow_refuse(monkeypatch):
    with pytest.raises(gpr.ReadObservationProblem):gpr.visible_read_observations({'documents':[],'gpr':{'read_observations':False}})
    old,parsed=values();record={**old,gpr.READ_OBSERVATION:gpr.observe_read(old,parsed)}
    book=Workbook();monkeypatch.setattr(pending,'MAX_TEXT',1)
    with pytest.raises(export.ExportProblem):pending.append_gpr_review_sheet(book,gpr.read_observation_previews([record]),text=export._text,number=export._number,problem=export.ExportProblem)
    assert pending.GPR_TITLE not in book.sheetnames
