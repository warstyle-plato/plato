"""Dedicated transport consumes native full-card outcomes and native exports."""
import base64
import copy
import gzip
import hashlib
import io
import json
import time

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

import main
import developaid_contract_files as files
import developaid_contract_gpr as gpr
import developaid_monitor_contracts as contracts
from tests.test_contract_relative_gpr_calendar import card, ROW, PROJECT, CUT, KEY, complete_source_setup
from tests.test_contract_documents_are_read_from_their_tables import estimate_pdf
from tests.test_contract_logical_ownership import pair


def decoded(client, response):
    assert response.status_code in (200,202), response.text
    ticket=response.json()['ticket']; offset=0; raw=bytearray(); first=None
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        part_response=client.post('/monitor/contracts/card-v1/result-part',json={
            'key':KEY,'session':'synthetic-owner','ticket':ticket,'offset':offset,'accept_gzip':True})
        if part_response.status_code==202:
            time.sleep(.005);continue
        assert part_response.status_code==200,part_response.text
        part=part_response.json()['result_part'];first=first or part
        chunk=base64.b64decode(part['content_base64']);raw.extend(chunk);offset+=len(chunk)
        if offset==part['total_bytes']:
            plain=gzip.decompress(raw) if part['encoding']=='gzip' else bytes(raw)
            assert hashlib.sha256(plain).hexdigest()==first['json_sha256']
            return dict(json.loads(plain),ticket=ticket)
    pytest.fail('Bounded native card result not completed')


@pytest.fixture
def native(card,monkeypatch):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY',KEY)
    monkeypatch.setattr(contracts,'build',lambda *args,**kwargs:{'rows':[copy.deepcopy(ROW)],'cut':CUT})
    client=TestClient(main.app)
    base={'key':KEY,'session':'synthetic-owner','project':PROJECT,'cut':CUT,'contract_id':ROW['id']}
    return client,base,card


def test_native_document_source_anchor_remove_restore_and_closed_exports(native):
    client,base,card=native
    opened=decoded(client,client.post('/monitor/contracts/card-v1/documents',json=base))
    assert opened['ok'] and opened['gpr_export']['available']
    assert opened['gpr']['source']['sha256']==card[1]
    changed=decoded(client,client.post('/monitor/contracts/card-v1/gpr-change',json={**base,
        'source_sha256':card[1],'expected_guard':opened['gpr']['guard'],'action':'anchor',
        'handover_date':'2026-02-02','note':'Synthetic native handover document.'}))
    assert changed['ok'] and changed['gpr']['schedule']['lines'][0]['start']=='2026-02-02'
    assert len(gpr.events(card[0]))==1
    # The acknowledged native event is never replayed by a result-only read.
    for _ in range(2):
        again=client.post('/monitor/contracts/card-v1/result-part',json={'key':KEY,
            'session':'synthetic-owner','ticket':changed['ticket'],'offset':0})
        assert again.status_code==200
    assert len(gpr.events(card[0]))==1
    gpr_body={**base,'ticket':changed['ticket'],'revision':changed['gpr_export']['revision']}
    assert client.post('/monitor/contracts/gpr.xlsx',json=gpr_body).status_code==409
    result=client.post('/monitor/contracts/card-v1/gpr.xlsx',json=gpr_body)
    assert result.status_code==200,result.text
    assert load_workbook(io.BytesIO(result.content)).sheetnames==['ГПР','Выполнение','ГПР — условия начала','Численность подрядчика']
    comparison={**base,'ticket':changed['ticket'],'revision':changed['comparison_export'].get('revision','f'*64),
                'selected_tokens':changed['comparison_export'].get('row_tokens',[])}
    # This fixture has no estimate; native comparison export has the same
    # deliberate unavailable-state refusal as before, not another profile.
    comparison_result=client.post('/monitor/contracts/card-v1/comparison.xlsx',json=comparison)
    assert comparison_result.status_code in (200,409),comparison_result.text
    removed=decoded(client,client.post('/monitor/contracts/card-v1/document-remove',json={**base,'sha256':card[1]}))
    assert removed['ok'] and not removed['documents'] and len(removed['removed'])==1
    restored=decoded(client,client.post('/monitor/contracts/card-v1/document-remove',json={**base,'sha256':card[1],'restore':True}))
    assert restored['ok'] and len(restored['documents'])==1 and not restored['removed']
    stale=client.post('/monitor/contracts/card-v1/result-part',json={'key':KEY,'session':'synthetic-owner',
        'ticket':opened['ticket'],'offset':0})
    assert stale.status_code==409


def test_native_upload_links_and_full_comparison_export(native):
    client,base,card=native
    # This public synthetic PDF reader fixture has a different contract date;
    # use its exact row, preserving the native file's business identity checks.
    ROW_date=ROW['contract_date'];ROW['contract_date']='2025-09-01'
    try:
        uploaded=decoded(client,client.post('/monitor/contracts/card-v1/document-upload',json={**base,
            'filename':'Synthetic estimate.pdf','content_base64':base64.b64encode(estimate_pdf()).decode()}))
        assert uploaded['ok'],uploaded.get('detail')
        source=next(record for record in uploaded['documents'] if record.get('estimates'))
        assert (card[0]/(source['sha256']+'.pdf')).is_file()
        selected=decoded(client,client.post('/monitor/contracts/card-v1/document-links',json={**base,
            'sha256':source['sha256'],'estimate':0,'choices':[{'index':0,'lines':[]}], 'clear':True}))
        assert selected['ok'],selected.get('detail')
        links_before=(card[0]/'links.json').read_bytes()
        assert client.post('/monitor/contracts/card-v1/result-part',json={'key':KEY,'session':'synthetic-owner',
            'ticket':selected['ticket'],'offset':0}).status_code==200
        assert (card[0]/'links.json').read_bytes()==links_before
        meta=selected['comparison_export']; assert meta['available'],meta.get('detail')
        body={**base,'ticket':selected['ticket'],'revision':meta['revision'],'selected_tokens':meta['row_tokens']}
        result=client.post('/monitor/contracts/card-v1/comparison.xlsx',json=body)
        assert result.status_code==200,result.text
        assert load_workbook(io.BytesIO(result.content)).active.max_row>1
        assert client.post('/monitor/contracts/comparison.xlsx',json=body).status_code==409
        assert client.post('/monitor/contracts/card-v1/comparison.xlsx',json={**body,'contract_id':'f'*64}).status_code==409
    finally:
        ROW['contract_date']=ROW_date


@pytest.mark.parametrize('kill_act_consumer', [False, True])
def test_spreadsheet_act_survives_native_card_delivery_and_both_exports(native, monkeypatch, kill_act_consumer):
    from tests.test_contract_spreadsheet_ks2 import workbook
    import datetime as dt
    import developaid_contract_acts as acts
    import developaid_contract_comparison_export as comparison_export
    from openpyxl import load_workbook
    client, base, card = native
    monkeypatch.setitem(ROW, 'contract_date', '2025-09-01')
    monkeypatch.setitem(ROW, 'customer', 'ООО Учебный заказчик')
    # Finish this OWNED synthetic GPR producer with the same contract identity
    # as the drawn RDS before opening any card or exercising a source guard.
    from tests.test_contract_relative_gpr_calendar import record as completed_gpr_fixture
    source_sha, source = completed_gpr_fixture(card[0])
    assert source_sha == card[1]
    source['schedule'] = {'pages': [1], 'calendar_basis': 'calendar', 'columns': [],
        'lines': [{'code': '1', 'name': 'Разработка грунта экскаватором',
                   'start': '2026-02-02', 'finish': '2026-02-22', 'parent': None, 'page': 1}],
        'resources': [], 'warnings': [], 'corrections': []}
    complete_source_setup(source)
    files._json(card[0]/(source_sha+'.json'), source)
    estimate = decoded(client, client.post('/monitor/contracts/card-v1/document-upload', json={**base,
        'filename': 'Synthetic estimate.pdf', 'content_base64': base64.b64encode(estimate_pdf()).decode()}))
    assert estimate['ok'], estimate.get('detail')
    estimate_source = next(item for item in estimate['documents'] if item.get('estimates'))
    linked = decoded(client, client.post('/monitor/contracts/card-v1/document-links', json={**base,
        'sha256': estimate_source['sha256'], 'estimate': 0, 'choices': [{'index': 0, 'lines': ['1']}]}))
    assert linked['ok'], linked.get('detail')
    before_position = next(item for item in linked['rds_comparison']['rows'] if item['number'] == '1.1')
    assert before_position['fact_quantity'] != 2
    protected = {path.name: path.read_bytes() for path in card[0].iterdir() if path.is_file()}
    book = load_workbook(io.BytesIO(workbook(contractor=ROW['contractor'],
        contract_date=ROW['contract_date'], row=ROW)))
    for address, value in {'E8': dt.datetime(2026, 2, 11), 'F8': dt.datetime(2026, 2, 2),
        'G8': dt.datetime(2026, 2, 10), 'B13': '1.1', 'C13': 'Разработка грунта экскаватором',
        'D13': 'м3', 'F13': 500, 'G13': 1000, 'G14': 1000}.items():
        book.active[address] = value
    out = io.BytesIO(); book.save(out); raw = out.getvalue()
    if kill_act_consumer:
        original = acts.accumulated
        def ignored_act(*args, **kwargs):
            return {**original(*args, **kwargs), 'positions': []}
        monkeypatch.setattr(acts, 'accumulated', ignored_act)
    uploaded = decoded(client, client.post('/monitor/contracts/card-v1/document-upload', json={**base,
        'filename': 'Synthetic act.xlsx', 'content_base64': base64.b64encode(raw).decode()}))
    assert uploaded['ok'], uploaded.get('detail')
    record, = [item for item in uploaded['documents'] if item.get('original_format') == 'xlsx']
    assert record['act']['positions'][0]['source']['cells']['quantity'] == 'E13'
    assert (card[0]/(record['sha256']+'.xlsx')).read_bytes() == raw
    assert all((card[0]/name).read_bytes() == content for name, content in protected.items())
    opened = decoded(client, client.post('/monitor/contracts/card-v1/documents', json=base))
    assert opened['ok'] and any(item.get('sha256') == record['sha256'] for item in opened['documents'])
    def contribution(quantity, comment):
        assert quantity == 2
        assert all(part in comment for part in (record['sha256'], 'лист «Акт»', 'E13',
            '2026-02-02', '2026-02-10', 'Ячейки отчётного периода: F8 — G8'))
    position = next(item for item in opened['rds_comparison']['rows'] if item['number'] == '1.1')
    if kill_act_consumer:
        with pytest.raises(AssertionError):
            contribution(position['fact_quantity'], position['comments'].get('fact_quantity', ''))
    else:
        assert opened['fact']['source'] == 'ks2'
        assert opened['rds_comparison']['remaining_start'] == '2026-02-01'
        assert position['start'] == '2026-02-02' and position['finish'] == '2026-02-22'
        observed, = opened['fact']['rds_positions']
        evidence, = observed['sources']
        assert observed['work_quantity'] == 2 and observed['work_amount'] == 1000
        assert (evidence['start'], evidence['end']) == ('2026-02-02', '2026-02-10')
        assert evidence['source']['file_sha256'] == evidence['source']['sha256'] == record['sha256']
        assert evidence['source']['sheet'] == 'Акт' and evidence['source']['cells']['quantity'] == 'E13'
        assert evidence['source']['period_source']['start']['cells']['value'] == 'F8'
        contribution(position['fact_quantity'], position['comments']['fact_quantity'])
    for kind, key in (('gpr', 'gpr_export'), ('comparison', 'comparison_export')):
        meta = opened[key]
        assert meta['available'], meta.get('detail')
        body = {**base, 'ticket': opened['ticket'], 'revision': meta['revision']}
        if kind == 'comparison':
            body['selected_tokens'] = meta['row_tokens']
        response = client.post('/monitor/contracts/card-v1/'+kind+'.xlsx', json=body)
        assert response.status_code == 200, response.text
        exported = load_workbook(io.BytesIO(response.content))
        sheet = exported['Выполнение'] if kind == 'gpr' else exported.active
        number, = [row for row in range(7, sheet.max_row+1)
                   if sheet.cell(row, 1).value == '1.1' and sheet.cell(row, 2).value == position['name']]
        cell = sheet.cell(number, comparison_export.COLUMN_INDEX['fact_quantity'])
        if kill_act_consumer:
            with pytest.raises(AssertionError):
                contribution(cell.value, cell.comment.text if cell.comment else '')
        else:
            contribution(cell.value, cell.comment.text)
            assert sheet.cell(number, comparison_export.COLUMN_INDEX['work_fact']).value == 1000
    assert all((card[0]/name).read_bytes() == content for name, content in protected.items())


def test_native_scan_header_confirmation_full_ack(native):
    client,base,card=native
    # A source record of the existing synthetic graph is made an unconfirmed
    # scan fixture; native confirm_scan owns all header write semantics.
    source=files._stored(card[0]/(card[1]+'.json'))
    source['scan']={'read':{'contract':source['contract']},'confirmed_at':None,'page':1}
    complete_source_setup(source)
    files._json(card[0]/(card[1]+'.json'),source)
    before=files._stored(card[0]/(card[1]+'.json'))
    confirmed=decoded(client,client.post('/monitor/contracts/card-v1/document-confirm',json={**base,
        'sha256':card[1],'kind':'contract','values':{'contract_number':ROW['contract'],'contract_date':ROW['contract_date']}}))
    assert confirmed['ok'],confirmed.get('detail')
    after=files._stored(card[0]/(card[1]+'.json'))
    assert before['scan']['confirmed_at'] is None and after['scan']['confirmed_at']
    saved=(card[0]/(card[1]+'.json')).read_bytes()
    assert client.post('/monitor/contracts/card-v1/result-part',json={'key':KEY,'session':'synthetic-owner',
        'ticket':confirmed['ticket'],'offset':0}).status_code==200
    assert (card[0]/(card[1]+'.json')).read_bytes()==saved


def test_operational_retained_card_rejects_non_document_role_metadata_change(pair,monkeypatch):
    from tests.test_contract_source_correction import confirm,PROJECT as P,CUT as C
    import developaid_contract_identity_store as journal
    confirm(pair)
    register=contracts.build(P,C,include_history=False);row,=register['rows'];selected=row['source_correction']
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY',KEY)
    client=TestClient(main.app)
    body={'key':KEY,'session':'synthetic-owner','project':P,'cut':C,'contract_id':row['id'],
        'view':'operational','logical_contract_id':row['id'],'correction_id':selected['decision_id'],
        'correction_guard':selected['read_guard']}
    import contextlib
    import developaid_contract_document_delivery as delivery
    diagnostics=[];original_scope=delivery.current_scope
    @contextlib.contextmanager
    def observed_scope(seal,value):
        try:
            with original_scope(seal,value):yield
        except Exception as exc:
            import traceback
            diagnostics.append((type(exc).__name__,str(exc),traceback.format_exc()))
            raise
    monkeypatch.setattr(delivery,'current_scope',observed_scope)
    response=client.post('/monitor/contracts/card-v1/documents',json=body)
    try:
        opened=decoded(client,response)
    except AssertionError:
        pytest.fail(repr(diagnostics))
    assert opened['ok'] and opened['source_correction']['roles']['documents_raw_id']==pair['new']
    # The document owner is still absent. A different selected member's binding
    # metadata changes without any journal/header change: only native adoption
    # of the full retained input_guard can reject this stale operational card.
    head=journal.load(P)['head'];folder=files._directory(P,pair['old']);folder.mkdir(parents=True,exist_ok=True)
    files._json(folder/'links.json',{'version':1,'choices':{'synthetic-role-metadata':None}})
    assert journal.load(P)['head']==head
    response=client.post('/monitor/contracts/card-v1/result-part',json={
        'key':KEY,'session':'synthetic-owner','ticket':opened['ticket'],'offset':0})
    assert response.status_code==409 and response.headers['x-monitor-job-error']=='source_changed'
