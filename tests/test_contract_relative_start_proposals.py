"""OWNED text/JSON/bytes, no native PDF/render/OCR/model or live sources."""
import copy
import hashlib
import io
import json
import os
import re
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

import developaid_contract_relative_start as start
import developaid_contract_documents as documents
import developaid_contract_files as files
import developaid_contract_gpr as gpr
import developaid_contract_estimate_discovery as discovery
import developaid_contract_estimate_composition as composition
import developaid_contract_gpr_export as gpr_export
import developaid_contract_comparison_export as comparison_export
import developaid_contract_pending_export as pending

HANDOVER = '*Срок начала Работ - дата подписания Сторонами Акта передачи Строительной площадки'
PERMIT = '*Срок начала Работ-дата заключения Договора, но не ранее получения ордера на Работы'
BOTH = '*Срок начала Работ-с даты оплаты аванса и подписания Сторонами Акта передачи Строительной площадки.'


def owned(quote=PERMIT):
    raw = b'OWNED opaque source-identity bytes, not a PDF'
    sha = hashlib.sha256(raw).hexdigest()
    record = {'sha256':sha,'reader':18,'filename':'=OWNED <source>','title':'OWNED source',
        'pages':1,'contract':{'number':'OWNED','date':'2026-01-01'},'agreement':None,
        'price':{'existing':'unchanged'},'terms':{},'signature_evidence':{'state':'unknown'},
        'estimates':[],'warnings':[],
        'schedule':{'calendar_basis':'relative','relative_unit':'week','pages':[1],
            'assumption':documents.RELATIVE_ASSUMPTION,'columns':[{'period':1,'label':'1 неделя','start_day':1,'finish_day':7}],
            'lines':[{'code':'1','name':'OWNED work','page':1,'parent':None,'level':1,'start':None,'finish':None,
                      'relative_segments':[{'start_day':1,'finish_day':7,'start_offset':0,'end_offset':7}]}]}}
    layout = discovery.native_coverage(raw,1,[],[],documents.ESTIMATE_READER_VERSION,composition.READER_VERSION)
    record['estimate_layout'] = discovery.bound_layout(record,layout)
    coverage = {k:layout[k] for k in ('source_pdf_sha256','page_count','pages_inspected','coverage','method')}
    patch=start.build(record,start.native_text_operand(['ГПР\n'+quote]),coverage)
    record[start.WITNESS_FIELD]=patch[start.WITNESS_FIELD]
    marker=patch[start.FIELD]
    return raw,record,marker


@pytest.mark.parametrize('quote,op,kinds',[
    (HANDOVER,'event',['signed_site_handover']),
    (BOTH,'all',['paid_advance','signed_site_handover']),
    (PERMIT,'later_of',['contract_conclusion','work_permit_received']),
])
def test_source_expressions_keep_distinct_events_and_never_resolve_dates(quote,op,kinds):
    texts=['not schedule','ГПР\n'+quote+'\nЭДО 01.01.2038']
    value=start.propose(texts,[2]);condition=value['conditions'][0]
    expression=condition['expression']
    assert expression['op']==op
    assert [e['kind'] for e in expression.get('operands',[expression])]==kinds
    assert condition['quote']==quote and condition['source']['page']==2 and condition['source']['text_line']==2
    assert condition['calendar_date'] is None and value['calendar_date'] is None
    assert 'не подставлялись' in condition['reason'] and value['financial_adoption'] is False
    assert texts==['not schedule','ГПР\n'+quote+'\nЭДО 01.01.2038']


@pytest.mark.parametrize('quote',[
    '*Срок начала Работ - не дата оплаты аванса',
    BOTH+' При отсутствии акта начало допускается ранее.',
    '*Срок начала Работ-дата оплаты аванса или подписания акта передачи площадки',
    '*Срок начала Работ-дата подписания акта, кроме отдельных работ',
    '*Срок начала Работ - 01.01.2038',
])
def test_unqualified_conditions_remain_quoted_unknown(quote):
    value=start.propose([quote],[1]);item=value['conditions'][0]
    assert item['state']=='unknown' and item['expression'] is None and item['quote']==quote
    assert 'не распознан однозначно' in item['reason']


def test_full_page_selection_and_unknown_conditions_do_not_disappear():
    value=start.propose([HANDOVER,'ГПР без условия',BOTH],[1,2,3])
    assert [p['page'] for p in value['schedule_page_texts']]==[1,2,3]
    assert [c['source']['page'] for c in value['conditions']]==[1,3]
    empty=start.propose(['ГПР\n1 неделя\nЭДО 01.01.2038'],[1])
    assert empty['conditions']==[] and 'не найдено' in empty['reason']
    with pytest.raises(start.ConditionProblem):start.propose([HANDOVER],[True])
    with pytest.raises(start.ConditionProblem):start.propose([HANDOVER],[1,1])
    with pytest.raises(start.ConditionProblem):start.propose(['x'*(start.MAX_TEXT+1)],[1])
    assert start.propose([' '*start.MAX_TEXT],[1])['conditions']==[]


def test_existing_interval_scopes_remain_distinct_without_a_common_origin():
    lines=['Срок начала строительно-монтажных Работ: дата подписания Сторонами Акта приема-передачи строительной площадки',
           'Начало приобретения оборудования и материалов - дата оплаты аванса по Договору']
    value=start.propose(['\n'.join(lines)],[1])
    assert [c['scope'] for c in value['conditions']]==['construction','procurement']
    assert [c['expression']['kind'] for c in value['conditions']]==['signed_site_handover','paid_advance']
    assert all(c['calendar_date'] is None for c in value['conditions'])


@pytest.mark.parametrize('mutation',[
    'source','active_schedule','legal','price','signature','epoch_bool','future_epoch','coverage',
    'page','line','quote','expression','date','adoption','extra','page_digest',
])
def test_changed_protected_source_or_proposal_cannot_be_current(mutation):
    _,record,marker=owned();record[start.FIELD]=marker
    if mutation=='source':record['sha256']='f'*64
    elif mutation=='active_schedule':record['schedule']['lines'][0]['name']='other'
    elif mutation=='legal':record['contract']['date']='2038-01-01'
    elif mutation=='price':record['price']['existing']='other'
    elif mutation=='signature':record['signature_evidence']['state']='accepted'
    elif mutation=='epoch_bool':marker['reader_version']=True
    elif mutation=='future_epoch':marker['reader_version']=start.VERSION+1
    elif mutation=='coverage':marker['coverage']['pages_inspected']=[True]
    elif mutation=='adoption':marker['financial_adoption']=True
    elif mutation=='extra':marker['date']='2038-01-01'
    else:
        condition=marker['proposal']['conditions'][0]
        if mutation=='page':condition['source']['page']=2
        elif mutation=='line':condition['source']['text_line']=False
        elif mutation=='quote':condition['quote']='=changed'
        elif mutation=='expression':condition['expression']={'op':'event','kind':'paid_advance'}
        elif mutation=='date':condition['calendar_date']='2038-01-01'
        elif mutation=='page_digest':condition['source']['page_text_sha256']='f'*64
        marker['proposal_sha256']=gpr._read_hash(marker['proposal'])  # Even a resealed mutation must fail.
    with pytest.raises((start.ConditionProblem,gpr.ReadObservationProblem)):start.current(record)


def test_component_epoch_is_separate_and_old_human_source_intent_is_unchanged():
    _,record,marker=owned();before=copy.deepcopy(record)
    record[start.FIELD]=marker
    assert documents.READER_VERSION==18 and documents.GPR_READER_VERSION==2 and documents.RELATIVE_GPR_READER_VERSION==2
    assert gpr._candidate(record)==gpr._candidate(before)
    assert gpr.read_source_preimage(record)==gpr.read_source_preimage(before)
    history=[{'action':'anchor','source':{'sha256':record['sha256']},'handover_date':'2038-01-01','advance_date':'2037-01-01'}]
    assert gpr.project_records([record],history)[0]['schedule']==gpr.project_records([before],history)[0]['schedule']
    assert marker['proposal']['conditions'][0]['calendar_date'] is None
    removed={**record,'removed_at':'2026-03-01'}
    assert start.current(removed) and start.previews([removed])==[]
    scanned={**record,'scan':{'text':'OWNED'}}
    with pytest.raises(start.ConditionProblem):start.current(scanned)


def test_scoped_ordinary_stage_adds_only_conditions_and_preserves_existing_observation(tmp_path,monkeypatch):
    raw,old,_=owned()
    old[gpr.READ_OBSERVATION]=gpr.observe_read(old,old)
    folder=tmp_path/('b'*64);folder.mkdir();sha=old['sha256']
    (folder/(sha+'.pdf')).write_bytes(raw)  # Opaque OWNED identity stub; no PDF producer or parser is called.
    files._json(folder/(sha+'.json'),old)
    assert files._component_refresh_fields(old)=={start.FIELD}
    parsed=copy.deepcopy(old);parsed.pop(gpr.READ_OBSERVATION)
    parsed['price']={'changed':'must never become active'}
    parsed[start.PARSED_FIELD]=start.native_text_operand(['ГПР\n'+PERMIT])
    calls=[]
    def read(value,*,native_only=False):
        assert value==raw and native_only is True
        calls.append(1);return copy.deepcopy(parsed)
    monkeypatch.setattr(documents,'read',read)
    fresh=files._reread(folder,sha,old,verified_bytes=raw,_stage=True)
    assert calls==[1] and files._stored(folder/(sha+'.json'))==old
    assert {k:v for k,v in fresh.items() if k!=start.FIELD}==old
    assert start.current(fresh) and not files._requires_refresh(fresh)
    assert gpr.read_observation_current(fresh) and fresh[gpr.READ_OBSERVATION]==old[gpr.READ_OBSERVATION]


def test_native_parser_collects_conditions_from_its_existing_texts_without_PDF_calls(monkeypatch):
    raw,record,_=owned(BOTH)
    text='ГРАФИК ПРОИЗВОДСТВА РАБОТ\n'+BOTH
    class Page:
        def get_text(self,*args,**kwargs):
            return {'blocks':[]} if args and args[0]=='rawdict' else [] if args else text
    def relative(page,number,schedule):
        schedule.update(copy.deepcopy({k:v for k,v in record['schedule'].items() if k!='pages'}))
        return True
    monkeypatch.setattr(documents,'_act',lambda *a:None)
    monkeypatch.setattr(documents,'_Grid',lambda *a,**kw:SimpleNamespace(rows=[]))
    monkeypatch.setattr(documents,'_schedule_page',lambda *a:False)
    monkeypatch.setattr(documents,'_relative_page',relative)
    parsed=documents._read([Page()],raw,native_only=True)
    assert parsed[start.PARSED_FIELD]==[text]
    condition=start.propose(parsed[start.PARSED_FIELD],[1])['conditions'][0]
    assert condition['quote']==BOTH and condition['expression']['op']=='all'
    assert parsed['schedule']['lines']==record['schedule']['lines']
    assert 'start_conditions' not in parsed['schedule']
    assert parsed['estimate_layout']['coverage']=='full_native_document'


def test_invalid_new_native_condition_component_has_a_typed_causal_refusal(monkeypatch):
    raw,record,_=owned()
    parsed=copy.deepcopy(record)
    parsed[start.PARSED_FIELD]=[HANDOVER,'Unexpected unbound extra native page']
    monkeypatch.setattr(documents,'read',lambda *a,**kw:copy.deepcopy(parsed))
    with pytest.raises(files.ContractFilesProblem,match='Происхождение'):
        files._record(record['sha256'],'OWNED',raw,'OWNED',native_only=False)


def test_ordinary_listing_exposes_validated_quote_without_changing_financial_inputs(tmp_path,monkeypatch):
    import developaid_monitor as monitor
    raw,old,marker=owned()
    project,contract,cut='OWNED relative conditions','c'*64,'2026-03-05'
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    folder=files._directory(project,contract);folder.mkdir(parents=True,exist_ok=True)
    sha=old['sha256'];(folder/(sha+'.pdf')).write_bytes(raw)
    files._json(folder/(sha+'.json'),old)
    with monkeypatch.context() as scoped:
        scoped.setattr(files,'_current',lambda folder,sha:files._stored(folder/(sha+'.json')))
        before=files.listing(project,contract,cut)
    fresh={**old,start.FIELD:marker};files._json(folder/(sha+'.json'),fresh)
    monkeypatch.setattr(documents,'read',lambda *a,**kw:pytest.fail('A current condition component cannot reread a source.'))
    after=files.listing(project,contract,cut)
    for key in ('plan','fact','control','comparison','price','terms'):
        assert gpr._read_bytes(before.get(key))==gpr._read_bytes(after.get(key))
    for key in ('schedule','source','pending','activation_candidate_set','history'):
        assert before['gpr'].get(key)==after['gpr'].get(key)
    assert after['gpr']['start_condition_observations']==start.visible_previews(after)
    assert after['gpr']['start_condition_observations'][0]['proposal']['conditions'][0]['quote']==PERMIT
    assert gpr.events(folder)==[]


def test_same_validated_conditions_reach_both_existing_python_workbooks():
    from tests.contract_rds_fixtures import native_card,PROJECT,CUT
    _,record,marker=owned();record[start.FIELD]=marker
    cached=native_card();cached['documents'].append(record)
    cached['gpr']={'start_condition_observations':start.previews([record])}
    meta=comparison_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    assert meta['relative_start_conditions']==cached['gpr']['start_condition_observations']
    rds=load_workbook(io.BytesIO(comparison_export.workbook(meta,cached['rds_comparison'],cached['rds_comparison']['rows'])))
    # Existing GPR formatter delegates to the same ordinary comparison writer.
    schedule=gpr.project_records([record],[])[0]['schedule']
    source=gpr.source_key(record)
    cached['gpr'].update(project=PROJECT,cut=CUT,contract_id=cached['contract_id'],source=source,
        schedule=schedule,guard='a'*64,presentation=gpr_export.presentation(schedule,{},CUT))
    cached['comparison_export']=meta
    gmeta=gpr_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    assert gmeta['available'] and gmeta['relative_start_conditions']==meta['relative_start_conditions']
    book=load_workbook(io.BytesIO(gpr_export.workbook(gmeta,cached)))
    for wb in (book,rds):
        sheet=wb[pending.START_TITLE]
        assert sheet.cell(3,4).value==PERMIT and sheet.cell(3,3).value==1
        assert 'ордера' in sheet.cell(3,5).value and 'не определены' in sheet.cell(3,6).value
        assert sheet.cell(3,1).data_type=='s' and sheet.cell(3,1).value.startswith('=OWNED')
        assert '"financial_adoption": false' in sheet.cell(3,4).comment.text
        assert all(cell.data_type!='f' for row in sheet for cell in row)
    before=meta['revision'];cached['gpr']['start_condition_observations'][0]['proposal']['conditions'][0]['quote']='forged'
    with pytest.raises(start.ConditionProblem):comparison_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    assert meta['revision']==before


def test_actual_PAGE_renderer_is_readonly_literal_and_retains_unknown_reason():
    from developaid_monitor_page import MONITOR_PAGE
    from tests import page_blocks
    assert not os.environ.get('DEVELOPAID_ADMIN_KEY') and not os.environ.get('ADMIN_KEY')
    _,record,marker=owned('*Срок начала Работ - <img src=x onerror=alert(1)>')
    record[start.FIELD]=marker
    items=start.previews([record])
    assert 'contractRelativeStartConditionsHtml(state.start_condition_observations)' in MONITOR_PAGE
    html,_=page_blocks.run('const items='+json.dumps(items)+';',
        'console.log(contractRelativeStartConditionsHtml(items));',page=MONITOR_PAGE)
    assert 'не распознан однозначно' in html and 'стр. 1' in html and 'Действующий ГПР' in html
    assert '&lt;img' in html and '<img' not in html and '<input' not in html and '<button' not in html


@pytest.mark.parametrize('width',[390,1440])
def test_actual_PAGE_condition_panel_is_readable_in_owned_browser(width):
    from playwright.sync_api import sync_playwright
    from tests.browser import chromium_or_skip
    from developaid_monitor_page import MONITOR_PAGE
    from tests import page_blocks
    _,record,marker=owned(BOTH);record[start.FIELD]=marker
    esc=page_blocks.constant('esc',MONITOR_PAGE)
    renderer=page_blocks.function('contractRelativeStartConditionsHtml',MONITOR_PAGE)
    styles=re.search(r'<style>(.*?)</style>',MONITOR_PAGE,re.S).group(1)
    executable=str(chromium_or_skip())
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=executable,headless=True,args=['--no-sandbox'])
        page=browser.new_page(viewport={'width':width,'height':800})
        page.route('**/*',lambda route:route.abort())
        page.set_content('<style>'+styles+'</style><main id="owned"></main>')
        page.add_script_tag(content=esc+'\n'+renderer)
        page.evaluate('(items)=>document.querySelector("main").innerHTML=contractRelativeStartConditionsHtml(items)',start.previews([record]))
        page.locator('summary').click()
        assert page.locator('.contract-gpr-start-condition-proposal').is_visible()
        assert BOTH in page.locator('main').inner_text()
        assert 'Все условия должны наступить' in page.locator('main').inner_text()
        assert page.locator('main input, main button, main img').count()==0
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        browser.close()


def reseal_countercase(marker,case):
    proposal=marker['proposal'];condition=proposal['conditions'][0]
    if case=='line_outside_page':
        condition['source']['text_line']=999999
    elif case=='replace_quote_and_expression':
        condition.update(start._condition(HANDOVER),quote=HANDOVER)
        condition['source']['quote_sha256']=start._hash_text(HANDOVER)
    elif case=='delete_all_conditions':
        proposal['conditions']=[]
        proposal['reason']=start.propose(['no printed start condition'],[1])['reason']
    elif case=='replace_both_page_digests':
        proposal['schedule_page_texts'][0]['text_sha256']='f'*64
        condition['source']['page_text_sha256']='f'*64
    marker['proposal_sha256']=gpr._read_hash(proposal)


@pytest.mark.parametrize('case',['line_outside_page','replace_quote_and_expression',
                               'delete_all_conditions','replace_both_page_digests'])
def test_guard_resealed_proposals_refuse_current_both_binders_and_both_real_writers(case):
    from tests.contract_rds_fixtures import native_card,PROJECT,CUT
    _,record,marker=owned();record[start.FIELD]=marker
    cached=native_card();cached['documents'].append(record)
    schedule=gpr.project_records([record],[])[0]['schedule']
    cached['gpr']={'start_condition_observations':start.previews([record]),'project':PROJECT,'cut':CUT,
        'contract_id':cached['contract_id'],'source':gpr.source_key(record),'schedule':schedule,
        'guard':'a'*64,'presentation':gpr_export.presentation(schedule,{},CUT)}
    rmeta=comparison_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    cached['comparison_export']=rmeta
    gmeta=gpr_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    before=(gpr._read_hash(gpr.read_source_preimage(record)),gpr._read_hash(gpr.retained_schedule(record)))
    reseal_countercase(record[start.FIELD],case)
    reseal_countercase(cached['gpr']['start_condition_observations'][0],case)
    assert before==(gpr._read_hash(gpr.read_source_preimage(record)),gpr._read_hash(gpr.retained_schedule(record)))
    with pytest.raises(start.ConditionProblem):start.current(record)
    with pytest.raises(start.ConditionProblem):comparison_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    with pytest.raises(start.ConditionProblem):gpr_export.bind_snapshot(PROJECT,CUT,cached['contract_id'],cached,{})
    for meta in (rmeta,gmeta):
        reseal_countercase(meta['relative_start_conditions'][0],case)
    with pytest.raises(comparison_export.ExportProblem):
        comparison_export.workbook(rmeta,cached['rds_comparison'],cached['rds_comparison']['rows'])
    with pytest.raises(comparison_export.ExportProblem):gpr_export.workbook(gmeta,cached)


@pytest.mark.parametrize('case',['missing_empty_page','whole_text_changed','duplicate_schedule_page',
                               'omit_selected_page','omit_one_condition','future_witness_epoch',
                               'duplicate_condition','reverse_conditions','insert_condition','wrong_member_line'])
def test_full_native_witness_and_complete_selected_pages_are_checked(case):
    _,record,_=owned()
    record.pop(start.WITNESS_FIELD)
    record['pages']=3;record['schedule']['pages']=[1,3]
    record['schedule']['lines'][0]['page']=1
    coverage={'source_pdf_sha256':record['sha256'],'page_count':3,'pages_inspected':[1,2,3],
              'coverage':'full_native_document','method':'native_text_and_rules'}
    texts=[PERMIT,'',BOTH]
    record.update(start.build(record,texts,coverage));witness=record[start.WITNESS_FIELD];marker=record[start.FIELD]
    assert start.current(record) and witness['page_texts']==texts and len(marker['proposal']['conditions'])==2
    if case=='missing_empty_page':witness['page_texts'].pop(1)
    elif case=='whole_text_changed':witness['page_texts'][0]=HANDOVER
    elif case=='duplicate_schedule_page':witness['schedule_pages']=[1,1]
    elif case=='omit_selected_page':
        marker['proposal']=start.propose(texts,[1])
    elif case=='omit_one_condition':
        marker['proposal']['conditions'].pop()
    elif case=='duplicate_condition':
        marker['proposal']['conditions'].append(copy.deepcopy(marker['proposal']['conditions'][-1]))
    elif case=='reverse_conditions':
        marker['proposal']['conditions'].reverse()
    elif case=='insert_condition':
        inserted=copy.deepcopy(marker['proposal']['conditions'][-1]);inserted['source']['text_line']=2
        marker['proposal']['conditions'].append(inserted)
    elif case=='wrong_member_line':
        marker['proposal']['conditions'][0]['source']['text_line']=2
    elif case=='future_witness_epoch':witness['reader_version']=2
    marker['proposal_sha256']=gpr._read_hash(marker['proposal'])
    with pytest.raises(start.ConditionProblem):start.current(record)


def test_legacy_v1_remains_historical_and_never_qualifies_as_v2():
    _,record,marker=owned()
    witness=record.pop(start.WITNESS_FIELD)
    legacy={'schema':'contract-relative-start-condition-observation-v1','reader_version':1,
            'proposal':{'unverified':'OWNED preserved legacy preimage'}}
    record[start.LEGACY_FIELD]=legacy
    before=gpr._read_bytes(record);intent=gpr._candidate(record)
    assert not start.current(record) and start.previews([record])==[]
    assert start.FIELD in files._component_refresh_fields(record)
    parsed=copy.deepcopy(record);parsed.update(start.build(parsed,witness['page_texts'],marker['coverage']))
    patch=start.observe(record,parsed);fresh={**record,**patch}
    assert start.current(fresh) and gpr._read_bytes(record)==before
    assert fresh[start.LEGACY_FIELD]==legacy and gpr._candidate(fresh)==intent


def test_witness_limits_are_checked_before_serialization_or_operand_copy(monkeypatch):
    def forbidden(*args,**kwargs):pytest.fail('Witness serialized before its bounds were checked')
    with monkeypatch.context() as scoped:
        scoped.setattr(start.json,'dumps',forbidden)
        with pytest.raises(start.ConditionProblem):start.native_text_operand(['x'*start.MAX_WITNESS_BYTES])
        value=None
        for _ in range(34):value=[value]
        with pytest.raises(start.ConditionProblem):start._witness_bytes(value)
        with pytest.raises(start.ConditionProblem):start._witness_bytes([None]*100001)
    raw,record,_=owned();record.pop(start.WITNESS_FIELD)
    record['extra_retained']='x'*(4*1024**2)
    layout=record['estimate_layout'];coverage={k:layout[k] for k in
        ('source_pdf_sha256','page_count','pages_inspected','coverage','method')}
    with pytest.raises(gpr.ReadObservationProblem):start.build(record,[PERMIT],coverage)


@pytest.mark.parametrize('name',[
    'test_reader18_failed_weekly_cache_refreshes_only_schedule',
    'test_epoch1_cache_refresh_does_not_depend_on_the_old_display_text',
])
def test_existing_day_cache_bodies_with_owned_native_metadata_adapter(name,monkeypatch,tmp_path):
    """Replay the original test assertions without PDF creation or decoding."""
    import tests.test_contract_relative_day_intervals as day
    raw=b'OWNED opaque source identity for exact day-cache test body; not a PDF'
    quote='Срок начала строительно-монтажных Работ: дата подписания Сторонами Акта приема-передачи строительной площадки'
    def native(data,*,native_only=False):
        assert data==raw
        _,value,_=owned(quote)
        value['sha256']=hashlib.sha256(raw).hexdigest()
        value.pop(start.WITNESS_FIELD)
        schedule=value['schedule']
        schedule.update(relative_unit='day',relative_interval_reader_version=documents.RELATIVE_GPR_READER_VERSION,
            relative_origin_required=True,relative_origin_note=documents.RELATIVE_ORIGIN_NOTE,
            assumption=documents.RELATIVE_INTERVAL_ASSUMPTION,
            columns=[{'period':i+1,'label':f'{first}-{last}','start_day':first,'finish_day':last}
                     for i,(first,last) in enumerate([(1,7),(8,14),(15,21),(22,25)])])
        value['estimate_layout']=discovery.native_coverage(raw,1,[],[],
            documents.ESTIMATE_READER_VERSION,composition.READER_VERSION)
        value[start.PARSED_FIELD]=start.native_text_operand(['ГПР\n'+quote])
        return value
    def store(project,row,filename,data):
        assert data==raw
        sha=hashlib.sha256(raw).hexdigest();folder=files._directory(project,row['id'])
        folder.mkdir(parents=True,exist_ok=True)
        value=files._record(sha,filename,raw,'OWNED',native_only=True)
        assert start.current(value)
        files._json(folder/(sha+'.json'),value)
        (folder/(sha+'.pdf')).write_bytes(raw)  # Opaque identity stub only.
        return {'sha256':sha}
    monkeypatch.setattr(day,'pdf',lambda:raw)
    monkeypatch.setattr(documents,'read',native)
    monkeypatch.setattr(files,'store',store)
    getattr(day,name)(monkeypatch,tmp_path)


@pytest.mark.parametrize('setup',['resources','calendar','pending','contract','scan'])
def test_shared_owned_source_setups_complete_their_own_component_without_weakening_runtime(setup):
    from tests.test_contract_relative_gpr_calendar import complete_source_setup
    _,record,marker=owned();record[start.FIELD]=marker
    if setup=='resources':record['schedule']['resources']=[]
    elif setup=='calendar':record['schedule']['calendar_basis']='calendar'
    elif setup=='pending':record['gpr_pending']=True
    elif setup=='contract':record['contract']['number']='OWNED-PEER'
    else:record['scan']={'read':{},'confirmed_at':None}
    with pytest.raises(start.ConditionProblem):start.current(record)
    complete_source_setup(record)  # Deliberate fixture setup; no native-text guard is being bypassed.
    if setup in {'calendar','scan'}:
        assert not start.current(record) and not start.eligible(record)
        assert start.FIELD not in record and start.WITNESS_FIELD not in record
    else:
        assert start.current(record)
