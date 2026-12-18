"""Printed day intervals and separately documented starts stay source-qualified."""
import copy
import io
import json

import pytest
import pymupdf

import developaid_contract_documents as documents
import developaid_contract_gpr as gpr
import developaid_contract_gpr_export as export
import developaid_contract_files as files
import developaid_monitor as monitor


def pdf(labels=('1-7','8-14','15-21','22-25'), *, caption=True, footer=True):
    doc=pymupdf.open()
    page=doc.new_page(width=700,height=430)
    page.insert_font(fontname='test',fontfile='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    def text(x,y,value):
        page.insert_text((x,y),value,fontname='test',fontsize=7)
    text(30,25,'Договор подряда № 12-ТСТ от 01.02.2026')
    text(30,45,'График производства работ')
    text(340,72,'Календарные дни с даты начала работ' if caption else 'Периоды отчёта')
    xs=[30,55,330,410,490,570,650]
    for x in xs:
        page.draw_line((x,60 if x in (30,55,330,650) else 82),(x,205))
    for y in (60,105,130,155,180,205):
        page.draw_line((30,y),(650,y))
    page.draw_line((330,82),(650,82))
    text(34,93,'№')
    text(65,93,'Наименование работ')
    for i,label in enumerate(labels):
        text(342+i*80,96,label)
    for y,code,name in [(122,'1','Приобретение оборудования и материалов'),
                        (147,'2','Строительно-монтажные работы'),
                        (172,'2.1','Теплоизоляционные работы')]:
        text(36,y,code)
        text(65,y,name)
    for rect in [(330,105,410,130),(490,105,570,130),(410,130,570,155),(570,155,650,180)]:
        page.draw_rect(pymupdf.Rect(*rect),color=None,fill=(.3,.7,.4))
    text(36,197,'3')
    text(65,197,'Количество ИТР и рабочих на объекте')
    for i,value in enumerate((0,4,7,1)):
        text(355+i*80,197,str(value))
    if footer:
        text(30,230,'Срок начала строительно-монтажных Работ: дата подписания Сторонами Акта приема-передачи строительной площадки')
        text(30,245,'Начало приобретения оборудования и материалов - дата оплаты аванса по Договору')
    # Stray signature lines and dates below the chart are not calendar labels.
    page.draw_line((450,315),(450,390),color=(0,0,1))
    text(60,345,'01.01.2038 31.12.2038')
    return doc.tobytes()


def schedule(raw=None):
    return documents.read(raw or pdf())['schedule']


def projected(s, handover='',advance=''):
    record={'sha256':'a'*64,'reader':18,'contract':{'number':'12-ТСТ','date':'2026-02-01'},
            'agreement':None,'schedule':s,'filename':'Учебный.pdf','title':'Учебный договор',
            'uploaded_at':'2026-02-01T10:00:00+00:00','estimates':[]}
    history=[{'action':'anchor','source':{'sha256':'a'*64},'handover_date':handover,'advance_date':advance}]
    return gpr.project_records([record],history)[0]['schedule']


def test_source_intervals_keep_exact_tail_gap_and_combined_people():
    s=schedule()
    assert s['calendar_basis']=='relative' and s['relative_unit']=='day'
    assert [(c['start_day'],c['finish_day'])for c in s['columns']]==[(1,7),(8,14),(15,21),(22,25)]
    assert [l['code']for l in s['lines']]==['1','2','2.1']
    assert all(l['parent'] is None for l in s['lines']), 'A real bar of the parent is its own operation.'
    assert [(p['start_day'],p['finish_day'])for p in s['lines'][0]['relative_segments']]==[(1,7),(15,21)]
    assert s['lines'][2]['relative_segments'][0]['finish_day']==25, 'Do not round the last interval to28days.'
    assert all(l['start'] is None and l['finish'] is None for l in s['lines'])
    assert s['resources'][0]['category']=='workers_and_itr'
    assert [v['value']for v in s['resources'][0]['values']]==[0,4,7,1]
    assert [c['source']['page']for c in s['start_conditions']]==[1,1]


@pytest.mark.parametrize('labels',[
    ('1-7','9-14','15-21','22-25'), ('1-7','8-14','14-21','22-25'),
    ('1-7','14-8','15-21','22-25'), ('1-7','','15-21','22-25'),
    ('1-7','8-14','15-21',''), ('1-7','8-14','15-21','bad'),
    ('1-7','8-14','15-21','22-9999'), ('8-14','15-21','22-25','26-28'),
])
def test_incomplete_reversed_or_invalid_ranges_never_supply_dates(labels):
    s=schedule(pdf(labels))
    assert s.get('calendar_basis')!='relative'
    assert all(not l.get('start') and not l.get('finish') for l in s['lines'])


def test_unqualified_ranges_are_not_a_relative_schedule():
    assert schedule(pdf(caption=False)).get('calendar_basis')!='relative'


def test_two_candidate_captions_cannot_choose_one_silently():
    doc=pymupdf.open(stream=pdf(),filetype='pdf');page=doc[0]
    page.insert_font(fontname='test',fontfile='/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    page.insert_text((340,55),'Календарные дни с даты начала работ',fontname='test',fontsize=7)
    assert schedule(doc.tobytes()).get('calendar_basis')!='relative'


@pytest.mark.parametrize('handover,advance',[
    ('',''),('2026-02-02',''),('','2026-02-06'),('2026-02-02','2026-02-06'),
])
def test_different_start_triggers_do_not_establish_the_axis_origin(handover,advance):
    s=projected(schedule(),handover,advance)
    assert s['calendar_state']=='origin_unknown'
    procurement,construction,insulation=s['lines']
    assert all(l['start'] is None and l['finish'] is None for l in s['lines'])
    assert all(c['start'] is None and c['finish'] is None for c in s['columns'])
    assert all(v.get('start') is None for r in s['resources']for v in r['values'])
    assert s['anchor']['handover_date']==handover and s['anchor']['advance_date']==advance
    assert 'общий день отсчёта' in s['relative_origin_note']
    view=export.presentation(s,{},'2026-02-12')
    assert view['start'] is None and view['rows'][0]['start'] is None
    assert view['rows'][0]['relative_anchor_source']['kind']=='paid_advance'


def test_absent_start_declarations_cannot_be_filled_from_a_signature_date():
    s=projected(schedule(pdf(footer=False)),'2026-02-02','2026-02-06')
    assert all(l['start'] is None and l['relative_anchor_kind']=='unknown' for l in s['lines'])


def test_reader18_failed_weekly_cache_refreshes_only_schedule(monkeypatch,tmp_path):
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    row={'id':'b'*64,'contract':'12-ТСТ','contract_date':'2026-02-01'}
    raw=pdf()
    stored=files.store('Учебный',row,'Учебный.pdf',raw)
    folder=files._directory('Учебный',row['id']);path=folder/(stored['sha256']+'.json')
    old=files._stored(path)
    old['schedule']={'assumption':documents.WEEKS_ASSUMPTION,'lines':[
        {**l,'bar':None,'start':None,'finish':None}for l in old['schedule']['lines']],
        'warnings':['Сроки старого разбора неизвестны'],'pages':[1]}
    old['terms']={'preserve':'legal-terms'};old['price']={'preserve':'approved-price'}
    old['price_reader_provenance']={'preserve':'exact-witness'}
    # This failed historical weekly producer did not emit the independent
    # V2 native-text component. Do not retain a newer seal on this old setup.
    import developaid_contract_relative_start as relative_start
    old.pop(relative_start.FIELD,None);old.pop(relative_start.WITNESS_FIELD,None)
    files._json(path,old)
    assert files._requires_refresh(old)
    calls=[];native=documents.read
    def observed(data,**kwargs):
        assert kwargs=={'native_only':True}
        calls.append(data);return native(data,**kwargs)
    monkeypatch.setattr(documents,'read',observed)
    fresh=files._current(folder,stored['sha256'])
    assert fresh['reader']==documents.READER_VERSION==18
    assert gpr._read_bytes({k:v for k,v in fresh.items()if k!=gpr.READ_OBSERVATION})==gpr._read_bytes(old)
    observation=fresh[gpr.READ_OBSERVATION];candidate=observation['candidate']['schedule']
    assert candidate['relative_interval_reader_version']==documents.RELATIVE_GPR_READER_VERSION
    assert candidate['columns'][-1]['finish_day']==25 and candidate['relative_origin_required']is True
    assert all(line['start']is None and line['finish']is None for line in candidate['lines'])
    assert observation['state']=='pending_source_review'and observation['financial_adoption']is False
    assert observation['excluded_from_active_calculation']is True
    assert observation['active_schedule_sha256']==gpr._read_hash(gpr.retained_schedule(old))
    assert gpr.read_observation_current(fresh)and not files._requires_refresh(fresh)
    files._current(folder,stored['sha256'])
    assert calls==[raw]and (folder/(stored['sha256']+'.pdf')).read_bytes()==raw


def test_future_relative_reader_refuses_instead_of_downgrading(monkeypatch):
    record={'reader':18,'schedule':schedule()}
    record['schedule']['relative_interval_reader_version']=documents.RELATIVE_GPR_READER_VERSION+1
    before=gpr._read_bytes(record)
    monkeypatch.setattr(documents,'read',lambda *a,**k:pytest.fail('A future cache cannot be reparsed or downgraded.'))
    with pytest.raises(files.ContractFilesProblem,match=r'^Версия сохранённого компонента ГПР не поддерживается\.$'):
        files._requires_refresh(record)
    assert gpr._read_bytes(record)==before


def test_large_signature_comment_is_bounded_and_keeps_a_digest_of_the_full_evidence():
    evidence={'state':'observed','method':'visible_edo_mark','cryptographically_validated':False,
              'observations':[{'page':i,'quote':'Учебная отметка '*40,'sent_mark':True,'approved_mark':True}
                              for i in range(1,72)]}
    before=json.dumps(evidence,ensure_ascii=False,sort_keys=True)
    comment=export._signature_comment(evidence,30000)
    assert len(str(evidence))>32767 and len(comment)<=30000
    assert 'наблюдений: 71' in comment and 'Страницы: 1–71' in comment
    assert gpr.digest(evidence) in comment and 'Криптографическая проверка не проводилась' in comment
    assert json.dumps(evidence,ensure_ascii=False,sort_keys=True)==before
    small={'state':'unknown','cryptographically_validated':False,'observations':[]}
    assert export._signature_comment(small,30000)==str(small)
    # The global text limit remains a refusal for unrelated oversized values.
    import developaid_contract_comparison_export as rds_export
    with pytest.raises(rds_export.ExportProblem):
        rds_export._text('x'*32768)


def test_epoch1_cache_refresh_does_not_depend_on_the_old_display_text(monkeypatch,tmp_path):
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    row={'id':'b'*64,'contract':'12-ТСТ','contract_date':'2026-02-01'}
    raw=pdf();stored=files.store('Учебный',row,'Учебный.pdf',raw)
    folder=files._directory('Учебный',row['id']);path=folder/(stored['sha256']+'.json')
    old=files._stored(path)
    import developaid_contract_relative_start as relative_start
    native_start_witness=relative_start.captured_native_witness(old)
    old['schedule']['assumption']=('В исходном ГПР указаны интервалы календарных дней от начала работ. '
        'Границы прочитаны из шапки и закрашенных ячеек; календарные даты появляются только после указания '
        'подтверждающего документа для соответствующего начала. Условия договора и переносы сроков проверяются отдельно.')
    old['schedule']['relative_interval_reader_version']=1
    old['schedule'].pop('relative_origin_required',None)
    old['schedule'].pop('relative_origin_note',None)
    # Only the interval cache is intentionally old here. Keep the separately
    # completed OWNED native-text component bound to that exact retained setup.
    with pytest.raises(files.ContractFilesProblem):
        files._requires_refresh(old)
    old.pop(relative_start.FIELD);old.pop(relative_start.WITNESS_FIELD)
    old.update(relative_start.build(old,native_start_witness['page_texts'],native_start_witness['coverage']))
    files._json(path,old)
    assert files._requires_refresh(old)
    calls=[];native=documents.read
    def observed(data,**kwargs):
        assert kwargs=={'native_only':True}
        calls.append(data);return native(data,**kwargs)
    monkeypatch.setattr(documents,'read',observed)
    fresh=files._current(folder,stored['sha256'])
    assert gpr._read_bytes({k:v for k,v in fresh.items()if k!=gpr.READ_OBSERVATION})==gpr._read_bytes(old)
    observation=fresh[gpr.READ_OBSERVATION];candidate=observation['candidate']['schedule']
    assert candidate['relative_interval_reader_version']==documents.RELATIVE_GPR_READER_VERSION
    assert candidate['relative_origin_required'] is True
    assert all(line['start']is None and line['finish']is None for line in candidate['lines'])
    assert observation['state']=='pending_source_review'and observation['financial_adoption']is False
    assert observation['excluded_from_active_calculation']is True
    assert observation['active_schedule_sha256']==gpr._read_hash(gpr.retained_schedule(old))
    assert gpr.read_observation_current(fresh)and not files._requires_refresh(fresh)
    files._current(folder,stored['sha256'])
    assert calls==[raw]and (folder/(stored['sha256']+'.pdf')).read_bytes()==raw


@pytest.mark.parametrize('width',[390,1440])
def test_native_page_and_excel_show_source_ranges_and_separate_starts(monkeypatch,tmp_path,width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page
    from tests.test_contract_relative_gpr_calendar import ROW,PROJECT,CUT
    from openpyxl import load_workbook
    import developaid_contract_rds as rds
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    stored=files.store(PROJECT,ROW,'Учебный.pdf',pdf())
    pending=files.listing(PROJECT,ROW['id'],CUT)
    gpr.save(PROJECT,ROW,CUT,stored['sha256'],pending['gpr']['guard'],'activate',
             'Учебная проверенная подпись, страница1','synthetic-owner',counterparty_signed=True)
    def snapshot():
        value=files.listing(PROJECT,ROW['id'],CUT)
        value['rds_comparison']=rds.build(value)
        value['gpr']['overlays']={}
        value['gpr']['presentation']=export.presentation(value['gpr']['schedule'],{},CUT)
        value['gpr_export']=export.bind_snapshot(PROJECT,CUT,ROW['id'],value,ROW)
        return value
    value=snapshot()
    # Native export carries the source triggers without calendar dates.
    book=load_workbook(io.BytesIO(export.workbook(value['gpr_export'],value)))
    source_rows=[row for row in book['ГПР'].iter_rows() if row[0].value in ('1','2','2.1')]
    assert len(source_rows)==3
    assert all(row[2].value is None and row[3].value is None for row in source_rows)
    assert 'дата оплаты аванса' in source_rows[0][1].comment.text
    assert 'общий день отсчёта' in source_rows[0][1].comment.text
    with browser_page(width) as (page,responses,errors):
        responses.data['rows']=[copy.deepcopy(ROW)]
        page.route('**/monitor/contracts/documents',lambda route:route.fulfill(json={'ok':True,'pending':False,'ticket':route.request.post_data_json['ticket'],**snapshot()}))
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{ROW["id"]}"] .contract-open').click()
        page.locator('#contractGpr > summary').click()
        for field in ('contractGprHandover', 'contractGprAdvance', 'contractGprDayOne'):
            page.locator(f'[data-gpr-jump="{field}"]').click()
            expect(page.locator('#'+field)).to_be_focused()
        page.evaluate('(s)=>renderContractGpr({...s,can_edit:false})',value['gpr'])
        expect(page.locator('[data-gpr-jump]')).to_have_count(0)
        page.evaluate('(s)=>renderContractGpr(s)',value['gpr'])
        expect(page.locator('#contractGprAdvance')).to_be_visible()
        expect(page.locator('#contractGprBody')).to_contain_text('1-7')
        expect(page.locator('#contractGprBody')).to_contain_text('22-25')
        expect(page.locator('.contract-gpr-start-condition')).to_have_count(2)
        expect(page.locator('#contractGprBody')).to_contain_text('общий день отсчёта')
        assert page.locator('.contract-gpr-track svg > rect').count()==4
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(tmp_path/f'relative-days-{width}.png'),full_page=True)
        current=snapshot()
        gpr.save(PROJECT,ROW,CUT,stored['sha256'],current['gpr']['guard'],'anchor',
                 'Учебные документы передачи и оплаты','synthetic-owner','2026-02-02','2026-02-06')
        anchored=snapshot()
        page.evaluate('(s)=>renderContractGpr(s)',anchored['gpr'])
        expect(page.locator('#contractGprHandover')).to_have_value('2026-02-02')
        expect(page.locator('#contractGprAdvance')).to_have_value('2026-02-06')
        expect(page.locator('#contractGprBody')).to_contain_text('общий день отсчёта')
        assert all(r['start'] is None for r in anchored['gpr']['presentation']['rows'])
        known_starts_book=load_workbook(io.BytesIO(export.workbook(anchored['gpr_export'],anchored)))
        assert any('Указанная дата: 2026-02-06' in str(row[0].value) for row in known_starts_book['ГПР'].iter_rows())
        assert all(row[2].value is None and row[3].value is None for row in known_starts_book['ГПР'].iter_rows()
                   if row[0].value in ('1','2','2.1'))
        evidence={'state':'observed','method':'visible_edo_mark','cryptographically_validated':False,
                  'observations':[{'page':i,'quote':'Учебная отметка '*40}for i in range(1,72)]}
        anchored['gpr']['signature_evidence']=evidence
        anchored['gpr_export']=export.bind_snapshot(PROJECT,CUT,ROW['id'],anchored,ROW)
        before=copy.deepcopy(anchored)
        large_book=load_workbook(io.BytesIO(export.workbook(anchored['gpr_export'],anchored)))
        assert large_book.sheetnames==['ГПР','Выполнение','ГПР — условия начала','Численность подрядчика']
        comment=large_book['ГПР']['A1'].comment.text
        assert stored['sha256'] in comment and gpr.digest(evidence) in comment and 'наблюдений: 71' in comment
        assert len(comment)<=32767 and anchored==before
        expect(page.locator('#contractGprDayOne')).not_to_be_checked()
        page.locator('#contractGprDayOne').check()
        page.locator('#contractGprAdvance').fill('')
        page.locator('#contractGprReference').fill('Учебный акт передачи')
        page.route('**/monitor/contracts/**/gpr-change',lambda route:route.fulfill(
            json={'ok':True,'pending':False,'ticket':route.request.post_data_json['ticket'],**snapshot()}))
        with page.expect_request('**/monitor/contracts/**/gpr-change',timeout=5000) as request:
            page.locator('#contractGprSave').click()
        sent = request.value.post_data_json
        assert sent['handover_is_day_one'] is True and not sent['advance_date']
        gpr.confirm_day_one(PROJECT,ROW,CUT,stored['sha256'],anchored['gpr']['guard'],
                            sent['note'],'synthetic-owner',sent['handover_date'])
        current = snapshot()
        state = current['gpr']
        assert state['schedule']['calendar_state'] == 'partial'
        assert not state['presentation']['rows'][0]['bars']
        book = load_workbook(io.BytesIO(export.workbook(current['gpr_export'],current)))
        procurement, = [r for r in book['ГПР'].iter_rows()
                        if r[0].value=='1' and r[1].value==state['schedule']['lines'][0]['name']]
        assert not procurement[2].value and not procurement[3].value
        assert not any(cell.fill.patternType for cell in procurement[6:])
        assert state['schedule']['lines'][2]['finish'] == '2026-02-26'
        page.evaluate('(s)=>renderContractGpr(s)',state)
        expect(page.locator('#contractGprDayOne')).to_be_checked()
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        gpr.save(PROJECT,ROW,CUT,stored['sha256'],state['guard'],'anchor',
                 'Учебная отмена','synthetic-owner')
        cleared = snapshot()['gpr']['schedule']
        assert cleared['calendar_state']=='origin_unknown'
        assert all(not line['start'] for line in cleared['lines'])
        assert errors==[]



def test_day_one_choice_separates_procurement_and_never_leaks_to_a_new_edition():
    source = schedule()
    original = copy.deepcopy(source)
    record = dict(sha256='a'*64,reader=18,contract=dict(number='12-ТСТ',date='2026-02-01'),
                  agreement=None,schedule=source,filename='Учебный.pdf',title='Основной договор',
                  uploaded_at='2026-02-01T10:00:00+00:00',estimates=[])
    event = dict(action='anchor',source=dict(sha256='a'*64),handover_date='2026-02-02',
                 advance_date='2026-02-06',handover_is_day_one=True)
    result = gpr.project_records([record],[event])[0]['schedule']
    assert result['calendar_state']=='anchored'
    assert result['lines'][0]['start']=='2026-02-06'
    assert result['columns'][0]['start']=='2026-02-02'
    assert result['lines'][2]['finish']=='2026-02-26'
    other = gpr.project_records([dict(record,sha256='b'*64)],[event])[0]['schedule']
    assert other['calendar_state']=='origin_unknown'
    assert all(not line['start'] for line in other['lines'])
    assert source==original


def test_day_one_only_commits_current_signed_source_and_notifies_after_unlock(monkeypatch, tmp_path):
    import fcntl
    import developaid_reports_cache_events as events
    from tests.test_contract_relative_gpr_calendar import ROW, PROJECT, CUT
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    sha = files.store(PROJECT, ROW, 'Учебный.pdf', pdf())['sha256']
    folder, = files._folders(PROJECT, ROW['id'], None)
    def guard():
        return files.listing(PROJECT, ROW['id'], CUT)['gpr']['guard']
    def confirm(token, date='2026-02-02', actor='synthetic-owner'):
        return gpr.confirm_day_one(PROJECT, ROW, CUT, sha, token, 'Учебная передача', actor, date)
    from tests.test_contract_gpr_preview_export import pending_card
    pending_card((folder, sha, None))
    pending = guard()
    assert files.listing(PROJECT, ROW['id'], CUT)['gpr']['source'] is None
    with pytest.raises(files.ContractFilesProblem):
        confirm(pending)
    assert not gpr.events(folder)
    gpr.save(PROJECT, ROW, CUT, sha, pending, 'activate', 'Учебная подпись', 'synthetic-owner',
             counterparty_signed=True)
    current = guard()
    before = gpr.events(folder)
    seen = []
    def notify(project):
        with (folder/'.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen.append((project, gpr.events(folder)[-1]['handover_is_day_one']))
    monkeypatch.setattr(events, 'notify_source_changed', notify)
    for args in ((pending,), (current, ''), (current, '2026-02-30'), (current, '2026-02-02', '')):
        with pytest.raises(files.ContractFilesProblem):
            confirm(*args)
    for start, advance in [('9999-12-31', ''), ('2026-02-02', '9999-12-31')]:
        with pytest.raises(files.ContractFilesProblem, match='дату'):
            gpr.confirm_day_one(PROJECT, ROW, CUT, sha, current, 'Учебная передача',
                                'synthetic-owner', start, advance)
        assert files.listing(PROJECT, ROW['id'], CUT)['gpr']['guard'] == current
    assert not seen and gpr.events(folder) == before
    confirm(current)
    with pytest.raises(files.ContractFilesProblem):
        confirm(current)
    assert seen == [(PROJECT, True)]
    assert gpr.events(folder)[:-1] == before
