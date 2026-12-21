"""Labelled lifetime tables retain native cells, temporal scope and unknowns."""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import io
import zipfile

import openpyxl
import pytest

import developaid_contract_detail_history as history
import developaid_contract_register_display as display
import developaid_monitor_contracts as contracts
import developaid_monitor_ledger_lifetime as lifetime
import developaid_monitor_ledgers as ledgers
from developaid_monitor_statement_union import statement_union

ARCHIVE_READER = contracts._archive


def workbook(*, split=False, changes=None, footer_difference=0, periods=None, multi=False):
    """An anonymized source-shaped fixture; left current act differs from plan."""
    w = openpyxl.Workbook()
    s = w.active
    s.title = 'Ведомость'
    for row in [ ['Генподрядчик', None, 'ООО «Заказчик»'],
                 ['Подрядчик', None, 'ООО «Подрядчик»'],
                 ['Договор', 'А-1'], ['Дата', dt.date(2025, 1, 1)], [] ]:
        s.append(row)
    headers = {3: 'Наименование работ и затрат', 4: 'Ед. изм.', 8: 'Сметный расчет'}
    first, second = periods or ('Выполнение №1 (01.12.2025 - 31.12.2025)',
                                'Выполнение №2 (01.01.2026 - 31.01.2026)')
    if split:
        headers.update({15:first,20:second,25:'Выполнено с начала строительства',30:'Осталось выполнить'})
        sub = {8:'Количество',9:'Цена материалов',10:'Цена СМР',11:'Цена всего',
               12:'Стоимость материалов, руб. без НДС',13:'Стоимость СМР, руб. без НДС',14:'Стоимость всего, руб. без НДС'}
        for start in (15,20,25):
            sub.update({start:'Количество материалов',start+1:'Количество СМР',
                        start+2:'Стоимость материалов, руб. без НДС',start+3:'Стоимость СМР, руб. без НДС',
                        start+4:'Стоимость всего, руб. без НДС'})
        values={8:10,9:60,10:40,11:100,12:600,13:400,14:1000,
                15:8,16:2,17:100,18:100,19:200,20:10,21:3,22:150,23:150,24:300,
                25:18,26:5,27:250,28:250,29:500}
        plan_money,completed_money=14,29
    elif multi:
        headers.update({19:first,21:second,23:'Выполнено с начала строительства',25:'Осталось выполнить'})
        sub={8:'Количество РДС №1',9:'Количество РДС №2',10:'Количество РДС №3',11:'Количество',
             12:'Цена материалов',13:'Цена СМР',14:'Цена всего',
             15:'Стоимость РДС №1',16:'Стоимость РДС №2',17:'Стоимость РДС №3',18:'Стоимость всего, руб. без НДС'}
        for start in (19,21,23):sub.update({start:'Количество',start+1:'Стоимость всего, руб. без НДС'})
        values={8:1,9:2,10:7,11:10,12:60,13:40,14:100,15:100,16:200,17:700,18:1000,
                19:2,20:200,21:3,22:300,23:5,24:500}
        plan_money,completed_money=18,24
    else:
        headers.update({13:first,15:second,17:'Выполнено с начала строительства',19:'Осталось выполнить'})
        sub={8:'Количество',9:'Цена материалов',10:'Цена СМР',11:'Цена всего',12:'Стоимость всего, руб. без НДС'}
        for start in (13,15,17):sub.update({start:'Количество',start+1:'Стоимость всего, руб. без НДС'})
        values={8:10,9:60,10:40,11:100,12:1000,13:2,14:200,15:3,16:300,17:5,18:500}
        plan_money,completed_money=12,18
    for col,text in headers.items():s.cell(6,col,text)
    for col,text in sub.items():s.cell(7,col,text)
    s.cell(8,1,1);s.cell(8,2,'1.1');s.cell(8,3,'Монтаж стены');s.cell(8,4,'м2')
    # This current-act block must never become plan, quantity or money.
    for col,value in {5:999,6:999,7:999999,**values}.items():s.cell(8,col,value)
    s.cell(9,1,'Всего работ:')
    s.cell(9,plan_money,1000);s.cell(9,completed_money,500+footer_difference)
    for row in s:
        for cell in row:
            if isinstance(cell.value,(int,float)):cell.number_format='#,##0.00'
    for address,value in (changes or {}).items():s[address]=value
    out=io.BytesIO();w.save(out)
    return out.getvalue()


def archive(payload, name='Источник.xlsx'):
    result=io.BytesIO()
    with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED)as z:z.writestr(name,payload)
    return result.getvalue()


def parsed(**kwargs):
    payload=workbook(**kwargs)
    result=ledgers.parse_archive(archive(payload),'Импорт.zip')
    ledger,=result['ledgers']
    ledger.update(archive_snapshot_id='snapshot-1',source_date='2026-02-01')
    return ledger,payload


def physical(ledger,cut='2026-02-01'):
    return [contracts._physical(item,ledger,cut)for item in ledger['items']]


def test_source_plan_and_cross_year_periods_are_not_left_current_act_or_annualized():
    ledger,payload=parsed()
    item,=ledger['items']
    assert lifetime.valid_scope(ledger)
    assert ledger['period_year'] is None and ledger['period_scope']==lifetime.SCOPE
    assert ledger['file_sha256']==hashlib.sha256(payload).hexdigest()
    assert ledger['scope_proof']['file_sha256']==ledger['file_sha256']
    assert item['plan_quantity']==10 and item['planned_amount']==1000
    assert item['completed_quantity']==5 and item['completed_amount']==500
    assert item['source']['plan_quantity_cell']=='H8' and item['source']['planned_amount_cell']=='L8'
    assert item['source']['completed_quantity_cell']=='Q8' and item['source']['completed_amount_cell']=='R8'
    assert [(p['date_start'],p['date_end'],p['quantity'],p['amount'])for p in item['periods']]==[
        ('2025-12-01','2025-12-31',2,200),('2026-01-01','2026-01-31',3,300)]
    assert 'reported_component_amounts' not in item  # Annual witness cannot certify lifetime totals.
    assert ledger['footer_evidence'][1]['state']=='exact'
    view,=physical(ledger)
    assert view['completed_quantity']==5 and view['completed_amount']==500
    assert view['completion_ratio']==.5 and view['period_scope']==lifetime.SCOPE
    assert 'scope_proof' not in view


def test_material_delivery_and_installation_quantities_and_money_keep_separate_cells():
    ledger,_=parsed(split=True)
    item,=ledger['items'];view,=physical(ledger)
    assert (item['completed_quantity'],item['material_quantity'])==(5,18)
    assert item['source']['completed_quantity_cell']=='Z8' and item['source']['material_quantity_cell']=='Y8'
    assert (item['completed_work_amount'],item['completed_material_amount'],item['completed_amount'])==(250,250,500)
    assert item['planned_cost_split'] and (item['planned_work_amount'],item['planned_material_amount'])==(400,600)
    assert item['planned_cost_method']=='labelled_subtotals'
    assert view['completed_quantity']==5 and view['material_quantity']==18
    assert view['amount_split'] and view['completed_work_amount']==250 and view['completed_material_amount']==250
    early,=physical(ledger,'2025-12-31')
    assert (early['completed_quantity'],early['material_quantity'],early['completed_amount'])==(2,8,200)
    assert (early['completed_work_amount'],early['completed_material_amount'])==(100,100)


def test_whole_rds_columns_require_labels_and_reconcile_subdivisions():
    ledger,_=parsed(multi=True)
    item,=ledger['items']
    assert item['plan_quantity']==10 and item['planned_amount']==1000
    assert item['source']['plan_quantity_cell']=='K8' and item['source']['planned_amount_cell']=='R8'
    assert item['planned_cost_method']=='quantity_times_labelled_unit_price'
    assert item['planned_work_amount']==400 and item['planned_material_amount']==600
    for changes in ({'K8':11},{'R8':1001},{'K7':'Количество РДС №4'}):
        with pytest.raises(ledgers.LedgerProblem):parsed(multi=True,changes=changes)


@pytest.mark.parametrize('bad',[False,True,'bad','=0','#DIV/0!'])
@pytest.mark.parametrize('address,field',[('M8','completed_quantity'),('N8','completed_amount')])
def test_invalid_or_uncached_period_values_cannot_become_zero_even_with_numeric_cumulative_zero(bad,address,field):
    ledger,_=parsed(changes={'M8':0,'N8':0,'O8':0,'P8':0,'Q8':0,'R8':0,'R9':0,address:bad})
    view,=physical(ledger)
    assert not ledger['source_complete']
    assert view[field] is None
    assert ledger['items'][0]['periods'][0]['invalid_fields']


def test_literal_blanks_are_preserved_and_are_not_global_ks6_zero_policy():
    ledger,_=parsed(changes={'M8':None,'N8':None,'Q8':None,'R8':None,'R9':None})
    item,=ledger['items'];view,=physical(ledger)
    assert item['completed_quantity'] is item['completed_amount'] is None
    assert item['periods'][0]['quantity'] is item['periods'][0]['amount'] is None
    assert view['completed_quantity'] is view['completed_amount'] is None
    assert not ledger['source_complete']


@pytest.mark.parametrize('closed',[False,True])
def test_open_or_unfilled_placeholder_is_not_given_an_end_or_execution_date(closed):
    label='Выполнение №2 ()'if closed else'Выполнение №2 (01.01.2026 - )'
    ledger,_=parsed(periods=('Выполнение №1 (01.12.2025 - 31.12.2025)',label),
                    changes={'O8':None,'P8':None,'Q8':2,'R8':200,'R9':200})
    second=ledger['items'][0]['periods'][1]
    assert second['date_end'] is None
    assert second['date_start']==(None if closed else'2026-01-01')
    view,=physical(ledger)
    assert view['completed_quantity']==2 and view['completed_amount']==200
    nonzero,_=parsed(periods=('Выполнение №1 (01.12.2025 - 31.12.2025)',label))
    view,=physical(nonzero)
    assert view['completed_quantity'] is view['completed_amount'] is None


@pytest.mark.parametrize('cut,quantity,amount',[
    ('2025-11-30',0,0),('2025-12-15',None,None),('2025-12-31',2,200),
    ('2026-01-15',None,None),('2026-01-31',5,500)])
def test_future_or_straddling_periods_are_not_used_as_current_fact(cut,quantity,amount):
    ledger,_=parsed();view,=physical(ledger,cut)
    assert view['completed_quantity']==quantity and view['completed_amount']==amount
    assert view['quantity_cut']==cut


def test_ambiguous_headers_or_overlapping_ranges_fail_closed():
    for changes in ({'O6':'Выполнение №2 (30.12.2025 - 31.01.2026)'},
                    {'O6':'Выполнение №2 (31.01.2026)'},{'H6':'По договору'},
                    {'S6':None,'S7':'Количество','T7':'Стоимость всего'}):
        with pytest.raises(ledgers.LedgerProblem):parsed(changes=changes)
    for offset in (10,60):
        payload=workbook();w=openpyxl.load_workbook(io.BytesIO(payload));s=w.active
        for row in (6,7):
            for cell in list(s[row]):s.cell(row+offset,cell.column,cell.value)
        out=io.BytesIO();w.save(out)
        with pytest.raises(ledgers.LedgerProblem,match='несколько'):ledgers.parse_archive(archive(out.getvalue()),'Импорт.zip')


@pytest.mark.parametrize('change',[{'period_scope':None},{'source_profile':'unknown'},
    {'scope_proof':{}},{'file_sha256':'a'*64},{'scope_proof':{'plan_header':[]}}])
def test_none_year_needs_explicit_byte_bound_native_scope(change):
    ledger,_=parsed();ledger.update(change)
    assert not lifetime.valid_scope(ledger)
    view,=physical(ledger)
    assert view['completed_quantity'] is view['completed_amount'] is None


def test_footer_preserves_native_rounding_difference_and_rejects_beyond_source_precision_bound():
    ledger,_=parsed(footer_difference=.002)
    evidence=ledger['footer_evidence'][1]
    assert evidence['state']=='rounding_difference' and evidence['rounding_bound']==.01
    assert evidence['declared']==500.002 and evidence['derived_rows_total']==500
    assert ledger['financial_source_complete'] and ledger['warnings']
    bad,_=parsed(footer_difference=.02)
    assert bad['footer_evidence'][1]['state']=='different'
    assert not bad['financial_source_complete'] and not bad['source_complete']
    assert bad['items'][0]['completed_amount']==500  # Never rewrite source or replace row proof with footer.


def test_lifetime_versions_compose_by_period_without_double_counting_and_unknown_year_stays_unknown():
    old,_=parsed(changes={'O8':0,'P8':0,'Q8':2,'R8':200,'R9':200})
    old.update(source_date='2026-01-01',archive_snapshot_id='old')
    new,_=parsed();new.update(source_date='2026-02-01',archive_snapshot_id='new')
    sources=[(old,physical(old)),(new,physical(new))]
    before=copy.deepcopy(sources)
    result=history.compose(sources,'2026-02-01');item,=result['items']
    assert item['detail_history_state']=='known'
    assert (item['completed_quantity'],item['completed_amount'],item['planned_amount'])==(5,500,1000)
    assert len(item['history_sources'])==2 and len(item['periods'])==2
    assert sources==before
    unqualified=copy.deepcopy(sources)
    unqualified[0][0].pop('scope_proof')
    result=history.compose(unqualified,'2026-02-01')
    assert all(v['completed_amount']is None for v in result['items']if v['detail_history_state']=='unknown')
    assert result['warnings']


def test_annual_and_lifetime_same_work_are_never_added_or_arbitrarily_replaced():
    ledger,_=parsed();views=physical(ledger)
    annual=copy.deepcopy(ledger);annual.pop('period_scope');annual.pop('scope_proof');annual.pop('source_profile')
    annual.update(period_year=2026,file_sha256='a'*64,archive_snapshot_id='annual')
    annual_views=copy.deepcopy(views)
    for view in annual_views:view.pop('period_scope');view['period_year']=2026
    result=history.compose([(ledger,views),(annual,annual_views)],'2026-02-01')
    assert len(result['items'])==2
    assert all(v['detail_history_state']=='unknown'and v['completed_amount']is None for v in result['items'])
    assert any('Годовой и накопительный'in warning for warning in result['warnings'])
    assert statement_union({'reported_performance_sources':[{'period_year':None,'period_scope':lifetime.SCOPE}]})['state']=='unknown'


@pytest.fixture
def context(monkeypatch,tmp_path):
    import developaid_monitor as monitor
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path)
    monkeypatch.setattr(contracts,'_read_rss',lambda *_:([],None,[]))
    monkeypatch.setattr(contracts,'_archive',lambda *_:None)
    return monkeypatch


def register(context,cut='2026-02-01',**kwargs):
    result=ledgers.parse_archive(archive(workbook(**kwargs)),'Импорт.zip')
    result.update(taken_at=cut,snapshot_id='snapshot-1')
    context.setattr(contracts,'_archive',lambda *_:result)
    row,=contracts.build('Пример',cut,include_history=False)['rows']
    return row


@pytest.mark.parametrize('cut,expected',[
    ('2025-11-30',0),('2025-12-15',None),('2025-12-31',200),
    ('2026-01-15',None),('2026-02-01',500)])
def test_register_monetary_reference_uses_the_same_qualified_cut_as_physical(context,cut,expected):
    row=register(context,cut)
    reference,=row['reported_performance_sources']
    assert reference['completed']==expected
    assert reference['monetary_cut_proven']==(expected is not None)
    assert reference['quantity_cut']==cut and reference['period_year']is None
    assert reference['period_scope']==lifetime.SCOPE
    assert reference['source']['file_sha256'] and reference['source']['snapshot_id']
    result=display.completion(row,cut)
    if expected is not None:
        assert result['ratio']==expected/1000 and result['planned']==1000 and result['completed']==expected
        assert result['source_years']==[] and 'с начала строительства'in result['basis_label']
    else:
        assert result['ratio']is None


@pytest.mark.parametrize('change',[{'monetary_cut_proven':False},{'quantity_cut':'2026-01-01'},
    {'financial_complete':False},{'native_lifetime_scope':False},{'source_date':'2027-01-01'},
    {'monetary_comparable':False},{'completion_ratio':.6}])
def test_register_lifetime_fallback_rejects_missing_stale_or_conflicting_proof(context,change):
    row=register(context)
    reference,=row['reported_performance_sources']
    reference.update(change)
    # Full-contract calculation is unavailable in this fixture; only qualified source fallback can supply a ratio.
    assert row['completion_ratio']is None
    assert display.completion(row,'2026-02-01')['ratio']is None


def test_lifetime_source_copy_is_one_statement_and_mixed_annual_source_is_not_added(context):
    context.setattr(contracts,'_archive',ARCHIVE_READER)
    for day,name in [('2026-02-01','Первый.xlsx'),('2026-02-02','Переименованный.xlsx')]:
        ledgers.store_archive('Пример',archive(workbook(),name),day)
    row,=contracts.build('Пример','2026-02-02',include_history=False)['rows']
    assert len(row['reported_performance_sources'])==1
    assert len(row['reported_performance_sources'][0]['source_copies'])==1
    assert row['detail_history']['state']=='known'
    assert row['physical_items'][0]['completed_amount']==500
    assert display.completion(row,'2026-02-02')['ratio']==.5
    assert len(row['sources'])==2
    annual=copy.deepcopy(row['reported_performance_sources'][0]);annual['period_year']=2026
    annual.pop('period_scope');annual.pop('native_lifetime_scope')
    row['reported_performance_sources'].append(annual)
    result=display.completion(row,'2026-02-02')
    assert result['ratio']is None and 'пересекаются'in result['why']


def test_native_header_colons_preserve_party_scope_cells_and_conflicts():
    ledger,_=parsed(changes={'A1':'Генподрядчик:','A2':'Подрядчик:',
                            'A5':'Объект:','C5':'Корпус 1'})
    assert ledger['customer']=='ООО «Заказчик»'and ledger['contractor']=='ООО «Подрядчик»'
    assert ledger['object_scope']=='Корпус 1'
    assert ledger['identity_source']['customer']['cell']=='C1'
    assert ledger['identity_source']['contractor']['label']=='Подрядчик:'
    assert ledger['identity_source']['contractor']['label_cell']=='A2'
    conflict,_=parsed(changes={'A1':'Генподрядчик:','A2':'Подрядчик:',
        'A5':'Подрядчик:','C5':'ООО «Другой подрядчик»'})
    assert conflict['contractor']==''and conflict['identity_warnings']
    assert len(conflict['party_evidence']['contractor'])==2


def test_annual_and_lifetime_same_archive_preserve_observations_and_withhold_aggregate(context):
    from test_monitor_cumulative_ledgers import book as annual_book
    w=openpyxl.load_workbook(io.BytesIO(annual_book()));s=w.active
    s['B3']='А-1';s['B4']=dt.date(2025,1,1)
    # Match the semantic work and explicit plan, without altering temporal source scope.
    s['B9']='1.1';s['C9']='Монтаж стены';s['D9']='м2'
    out=io.BytesIO();w.save(out)
    blob=io.BytesIO()
    with zipfile.ZipFile(blob,'w')as z:
        z.writestr('annual.xlsx',out.getvalue());z.writestr('lifetime.xlsx',workbook())
    result=ledgers.parse_archive(blob.getvalue(),'Импорт.zip')
    result.update(taken_at='2026-02-01',snapshot_id='same-archive')
    context.setattr(contracts,'_archive',lambda *_:result)
    row,=contracts.build('Пример','2026-02-01',include_history=False)['rows']
    assert row['detail_history']['state']=='unknown'
    assert row['completed']is None and display.completion(row,'2026-02-01')['ratio']is None
    assert len(row['reported_performance_sources'])==2
    overlap=[v for v in row['physical_items']if v['position']=='1.1']
    assert len(overlap)==2 and all(v['completed_amount']is None for v in overlap)
    assert all(v['history_sources']for v in overlap)


def test_helper_fingerprint_is_part_of_verified_archive_cache_identity():
    from pathlib import Path
    expected=hashlib.sha256((ledgers.archive_cache.fingerprint(Path(ledgers.__file__))
        +ledgers.archive_cache.fingerprint(Path(lifetime.__file__))).encode()).hexdigest()
    assert ledgers._archive_cache_key('a'*64,'source.zip')[-1]==expected


def test_xls_typed_cells_keep_date_and_do_not_turn_error_or_boolean_into_money(monkeypatch):
    from types import SimpleNamespace
    import xlrd
    native=[(xlrd.XL_CELL_DATE,46000),(xlrd.XL_CELL_ERROR,7),(xlrd.XL_CELL_BOOLEAN,0),
            (xlrd.XL_CELL_NUMBER,46000)]
    sheet=SimpleNamespace(name='Источник',nrows=1,ncols=len(native),
        cell=lambda r,c:SimpleNamespace(ctype=native[c][0],value=native[c][1]))
    book=SimpleNamespace(nsheets=1,datemode=0,sheet_by_index=lambda _:sheet,
        unload_sheet=lambda _:None,release_resources=lambda:None)
    monkeypatch.setattr(xlrd,'open_workbook',lambda **_:book)
    (_,rows),=ledgers._read_workbook('native.xls',b'fake')
    date,error,boolean,numeric=rows[0]
    assert isinstance(date,dt.datetime)
    assert error=='#DIV/0!'and boolean is False and numeric==46000
    assert ledgers._number(error)is ledgers._number(boolean)is None


def test_changed_work_names_cannot_prove_annual_and_lifetime_cash_disjointness():
    ledger,_=parsed();views=physical(ledger)
    annual=copy.deepcopy(ledger);annual.pop('period_scope');annual.pop('scope_proof');annual.pop('source_profile')
    annual.update(period_year=2026,file_sha256='a'*64,archive_snapshot_id='annual')
    annual_views=copy.deepcopy(views)
    for view in annual_views:
        view.pop('period_scope');view.update(period_year=2026,position='2.2',name='Стена другой подписи')
    result=history.compose([(ledger,views),(annual,annual_views)],'2026-02-01')
    assert len(result['items'])==2
    assert all(v['detail_history_state']=='unknown'and v['completed_amount']is None for v in result['items'])
    parts={};dated=[]
    assert contracts._cumulative_money(result['items'],[],parts,dated)[0]is None
    assert parts=={'works':None,'materials':None,'split':False}and dated==[]


def native_card_from_row(row,cut='2026-02-01',*,contract_id='c'*64):
    import developaid_contract_fact as fact
    from tests.test_contract_rds_projection import card,edition
    current=edition(date='2025-01-01')
    estimate=current['estimates'][0];position=estimate['positions'][0]
    position.update(number='1.1',name='Монтаж стены',unit='м2',quantity=10,
        unit_price={'work':40,'material':60,'total':100},amount={'work':400,'material':600,'total':1000})
    estimate['links']['positions'][0].update(key=__import__('developaid_contract_schedule_links').position_key(position),
        quantity=10,amount=1000,work_amount=400,material_amount=600)
    current['schedule']['lines'][0].update(name='Монтаж стены')
    result=card([current],fact.acts(row),cut=cut,contract_id=contract_id)
    return result


def test_lifetime_native_zero_survives_card_rds_and_full_excel_without_annual_witness(context):
    import developaid_contract_rds as rds
    import developaid_contract_comparison_export as export
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    row=register(context,split=True,changes=changes)
    native=native_card_from_row(row)
    original=copy.deepcopy(native)
    value,=native['rds_comparison']['rows'];shown=rds.reporting_row(value)
    assert shown['fact_quantity']==0 and shown['fact_quantity_ratio']==0
    assert shown['fact']==0 and shown['deviation']==-shown['planned']
    assert shown['work_fact']==shown['material_fact']==0
    assert shown['work_deviation']==-shown['work_planned']
    assert shown['material_deviation']==-shown['material_planned']
    assert native['fact']['physical_source_rows'][0]['period_scope']==lifetime.SCOPE
    assert native['fact']['statement_components']['sources'][0]['native_lifetime_scope']is True
    assert 'reported_component_amounts'not in native['fact']['physical_source_rows'][0]
    meta=export.bind_snapshot('Пример','2026-02-01','c'*64,native,{'contract':'А-1'})
    blob=export.workbook(meta,native['rds_comparison'],native['rds_comparison']['rows'])
    sheet=openpyxl.load_workbook(io.BytesIO(blob),data_only=True).active
    header=next(i for i,row in enumerate(sheet.values,1)if row[0]=='№')
    assert sheet.cell(header+1,8).value==sheet.cell(header+1,12).value==0
    assert sheet.cell(header+1,8).data_type=='n'
    assert native==original


def test_literal_lifetime_component_zero_does_not_need_historical_rds_repricing(context):
    import developaid_contract_rds as rds
    import developaid_contract_comparison_export as export
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    native=native_card_from_row(register(context,split=True,changes=changes))
    # There is no complete historical component valuation for this RDS
    # position. Native source zeros remain independently readable.
    native['fact']['rds_positions']=[]
    native['rds_comparison']=rds.build(native)
    value,=native['rds_comparison']['rows'];shown=rds.reporting_row(value)
    assert shown['work_fact']==shown['material_fact']==0
    assert shown['work_deviation']==-shown['work_planned']
    assert shown['material_deviation']==-shown['material_planned']
    assert value['money_components']['work']['source_zero']['basis']=='lifetime_source_component_zero'
    assert value['money_components']['work']['source_zero']['cell']=='AB8'
    assert value['money_components']['material']['source_zero']['cell']=='AA8'
    assert not native['fact']['rds_positions']
    meta=export.bind_snapshot('Пример','2026-02-01','c'*64,native,{'contract':'А-1'})
    sheet=openpyxl.load_workbook(io.BytesIO(export.workbook(
        meta,native['rds_comparison'],native['rds_comparison']['rows'])),data_only=True).active
    header=next(i for i,row in enumerate(sheet.values,1)if row[0]=='№')
    assert sheet.cell(header+1,12).value==0 and sheet.cell(header+1,12).data_type=='n'
    assert sheet.cell(header+1,13).value==-shown['work_planned']
    assert 'AB8' in sheet.cell(header+1,12).comment.text


@pytest.mark.parametrize('bad',[
    {'schema':'ks6-annual-source-components-v1'},
    {'basis':'labelled_annual_work_material_columns'},
    {'period_scope':'year'}, {'cut':'2026-01-01'},
    {'work':None}, {'work':True}, {'work':5}, {'work_asof':None}, {'total':None}, {'total':5},
    {'work_cell':'AB9'}, {'work_cell':'AA8'}, {'total_cell':'AB8'},
])
def test_lifetime_component_zero_requires_its_own_literal_cell_and_asof_proof(context,bad):
    import developaid_contract_rds as rds
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    native=native_card_from_row(register(context,split=True,changes=changes))
    native['fact']['rds_positions']=[]
    item=native['fact']['physical_source_rows'][0]
    item['reported_lifetime_component_amounts'].update(bad)
    value,=rds.build(native)['rows']
    shown=rds.reporting_row(value)
    assert shown['work_fact']is shown['work_deviation']is None


@pytest.mark.parametrize('component,cell',[('work','AB8'),('material','AA8')])
def test_blank_literal_component_is_unknown_while_other_native_zero_remains_zero(context,component,cell):
    import developaid_contract_rds as rds
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    changes[cell]=None
    native=native_card_from_row(register(context,split=True,changes=changes))
    native['fact']['rds_positions']=[]
    value,=rds.build(native)['rows'];shown=rds.reporting_row(value)
    other='material'if component=='work'else'work'
    assert shown[component+'_fact']is shown[component+'_deviation']is None
    assert shown[other+'_fact']==0
    assert shown[other+'_deviation']==-shown[other+'_planned']


def test_lifetime_work_zero_does_not_infer_a_zero_material_or_combined_value(context):
    import developaid_contract_rds as rds
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    changes.update(Q8=5,S8=5,V8=7,X8=7,AA8=12,AC8=12,AC9=12)
    native=native_card_from_row(register(context,split=True,changes=changes))
    native['fact']['rds_positions']=[]
    value,=rds.build(native)['rows'];shown=rds.reporting_row(value)
    assert shown['work_fact']==0 and shown['work_deviation']==-shown['work_planned']
    assert shown['material_fact']is shown['combined_fact']is None


@pytest.mark.parametrize('bad',['foreign_source','unread_period','nonzero_period','incomplete_financial_source'])
def test_lifetime_component_zero_rejects_foreign_or_unresolved_evidence(context,bad):
    import developaid_contract_rds as rds
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    native=native_card_from_row(register(context,split=True,changes=changes))
    native['fact']['rds_positions']=[]
    item=native['fact']['physical_source_rows'][0]
    if bad=='foreign_source':item['reported_lifetime_component_amounts']['source']['file_sha256']='a'*64
    elif bad=='unread_period':item['periods'][0]['invalid_fields']=['work_amount']
    elif bad=='nonzero_period':item['periods'][0]['work_amount']=5
    else:native['fact']['statement_components']['sources'][0]['financial_complete']=False
    value,=rds.build(native)['rows'];shown=rds.reporting_row(value)
    assert shown['work_fact']is shown['work_deviation']is None


def test_contradictory_literal_component_subtotals_are_not_known_zero(context):
    import developaid_contract_rds as rds
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    changes.update(S8=5,AC8=5,AC9=5)
    native=native_card_from_row(register(context,split=True,changes=changes))
    native['fact']['rds_positions']=[]
    value,=rds.build(native)['rows'];shown=rds.reporting_row(value)
    assert shown['work_fact']is shown['material_fact']is None


@pytest.mark.parametrize('bad',[{'period_scope':'year'},{'native_lifetime_scope':False},
    {'monetary_cut_proven':False},{'quantity_cut':'2026-01-01'}])
def test_lifetime_card_zero_requires_its_own_scope_and_cut_proof(context,bad):
    import developaid_contract_rds as rds
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    row=register(context,split=True,changes=changes)
    row['reported_performance_sources'][0].update(bad)
    native=native_card_from_row(row)
    value,=native['rds_comparison']['rows']
    # The incomplete scope may not authorize the annual-only reporting fallback.
    assert not value.get('ks_reporting')


def test_full_three_sheet_book_keeps_lifetime_rds_zero_and_date_scope(context):
    import developaid_contract_gpr_export as export
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    native=native_card_from_row(register(context,split=True,changes=changes))
    schedule=native['documents'][1]['schedule']
    native['gpr']={'source':{'sha256':'b'*64,'title':'Учебный ГПР','date':'2025-01-01','edition':'Учебная редакция'},'schedule':schedule}
    meta={'project':'Пример','contract_id':'c'*64,'cut':'2026-02-01','label':{'contract':'А-1'},'mode':'active'}
    book=openpyxl.load_workbook(io.BytesIO(export.workbook(meta,native)),data_only=True)
    assert book.sheetnames==['ГПР','Выполнение','Численность подрядчика']
    sheet=book['Выполнение'];header=next(i for i,row in enumerate(sheet.values,1)if row[0]=='№')
    assert sheet.cell(header+1,8).value==sheet.cell(header+1,12).value==0
    assert sheet.cell(header+1,8).data_type=='n' and sheet.cell(header+1,12).data_type=='n'
    assert 'КС-6а' in sheet['A3'].value


@pytest.mark.parametrize('width',[390,1440])
def test_native_page_displays_lifetime_scope_and_numeric_zero_in_register_and_card(context,width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page
    changes={k:0 for k in ['O8','P8','Q8','R8','S8','T8','U8','V8','W8','X8','Y8','Z8','AA8','AB8','AC8','AC9']}
    row=register(context,split=True,changes=changes)
    native=native_card_from_row(row,contract_id=row['id'])
    assert native['contract_id']==row['id']  # Fixture ownership is set at construction, never repaired after transport.
    display.attach({'rows':[row]},'2026-02-01')
    with browser_page(width)as(page,responses,errors):
        responses.data.update(rows=[row],cut='2026-02-01')
        page.locator('#cut').fill('2026-02-01');page.locator('#contractsTab').click()
        block=page.locator('.contract-register-completion')
        expect(block).to_contain_text('0%')
        expect(block).to_contain_text('с начала строительства')
        page.route('**/monitor/contracts/document*',lambda route:route.fulfill(json={'ok':True,'pending':False,**native}))
        page.locator('.contract-open').first.click()
        page.locator('#contractExecution > summary').click()
        expect(page.locator('#contractComparisonRows')).to_contain_text('Монтаж стены')
        # The real renderer selects the canonical reporting row, including its qualified source zero.
        cells=page.locator('#contractComparisonRows tr').first.locator('td')
        expect(cells.nth(3)).to_contain_text('0 м2')
        expect(cells.nth(4)).to_contain_text('−100 %')
        assert native['rds_comparison']['rows'][0]['fact_quantity']==native['rds_comparison']['rows'][0]['fact']==0
        assert not errors and page.evaluate('document.documentElement.scrollWidth<=innerWidth')


@pytest.mark.parametrize('bad',[None,False,'bad','=SUM(R8:R8)'])
def test_unread_printed_footer_keeps_row_fact_but_not_full_financial_completeness(bad):
    ledger,_=parsed(changes={'R9':bad})
    assert ledger['items'][0]['completed_amount']==500
    assert ledger['footer_evidence'][1]['state']=='unknown'
    assert not ledger['financial_source_complete']and not ledger['source_complete']
    assert physical(ledger)[0]['completed_amount']==500


def test_native_comma_vat_footer_caption_is_checked_instead_of_skipped():
    ledger,_=parsed(changes={'A9':'Всего работ, с НДС, руб.:','R9':510})
    assert ledger['footer_evidence'][1]['state']=='different'
    assert ledger['footer_evidence'][1]['cell']=='R9'
    assert not ledger['financial_source_complete']


def test_material_footer_conflict_cannot_become_known_contract_percent_via_rss_price(context):
    row=register(context,footer_difference=50)
    assert row['lifetime_financial_sources_valid']is False
    assert row['completed']is None and row['completion_ratio']is None
    assert row['physical_items'][0]['completed_amount']==500
    reference,=row['reported_performance_sources']
    assert reference['completed']==500 and reference['financial_source_valid']is False
    assert reference['financial_complete']is False
    # Even a separately admitted full contract denominator cannot waive the source contradiction.
    row.update(amount=1000,amount_basis='without_vat',completed_basis='without_vat',
               monetary_comparable=True,completion_ratio=.5,completed=500)
    result=display.completion(row,'2026-02-01')
    assert result['ratio']is None and 'итог накопительной'in result['why']


def material_block():
    return {'A10':'в том числе НДС (22%):','A11':'№ п/п','B11':'Основание передачи',
            'C11':'Давальческие материалы','D11':'Ед. изм.','E11':'Кол-во',
            'A12':1,'B12':'Накладная № 12','C12':'Плитка','D12':'м2','H12':10,
            'L12':800,'M12':5,'N12':400,'Q12':5,'R12':400,
            'A13':'Всего давальческих материалов, без НДС:'}


def test_customer_materials_have_separate_source_rows_and_no_work_or_money(context):
    import developaid_contract_fact as fact
    data = material_block()
    row = register(context, changes=data)
    assert [x['position'] for x in row['physical_items']] == ['1.1']
    assert row['reported_performance_sources'][0]['completed'] == 500
    assert row['reported_performance_sources'][0]['planned'] == 1000
    assert not fact.acts(row)['unread']
    assert any('Давальческие материалы' in note for note in row['warnings'])
    ledger,_ = parsed(changes=data)
    assert [x['source']['row'] for x in ledger['items']] == [8,11,12]


@pytest.mark.parametrize('bad', [{'A9':None},{'A13':None},{'B11':'Примечание'},
                                 {'A12':3},{'B12':'1.2'},{'C11':'Материалы подрядчика'}])
def test_unproven_customer_material_block_does_not_hide_rows(context,bad):
    row = register(context, changes={**material_block(),**bad})
    assert any(x['name']=='Плитка' for x in row['physical_items'])


def test_material_projection_requires_verified_original_even_on_cache_hit(context):
    import json
    data = archive(workbook(changes=material_block()))
    sid = ledgers.store_archive('Пример', data, '2026-02-01')['snapshot_id']
    root = ledgers._root('Пример')
    path = root / (sid + '.json')
    saved = json.loads(path.read_text())
    saved.pop('customer_material_blocks', None)
    path.write_text(json.dumps(saved))
    before = path.read_bytes()
    snap = ledgers.read_snapshot('Пример', sid)
    native, = snap['ledgers']
    blocks = snap['customer_material_blocks']
    work = lifetime.work_projection(native, blocks)
    assert len(work['items']) == 1 and work['source_complete']
    assert work['incomplete_rows_count'] == 0
    assert path.read_bytes() == before and len(native['items']) == 3
    assert lifetime.work_projection(native, blocks * 2) is native
    assert lifetime.work_projection(native, [dict(blocks[0], file_sha256='0'*64)]) is native
    saved['customer_material_blocks'] = blocks
    path.write_text(json.dumps(saved))
    (root / (sid + '.zip')).rename(root / 'offline.zip')
    missing = ledgers.read_snapshot('Пример', sid)
    assert missing['source_parse_state'] == 'original_unavailable'
    assert not missing.get('customer_material_blocks')


def test_customer_material_projection_does_not_clear_bad_work_total(context):
    row = register(context, changes={**material_block(), 'R9': 1500})
    source, = row['reported_performance_sources']
    assert source['completed'] == 500
    assert source['financial_source_valid'] is False and source['financial_complete'] is False


@pytest.mark.parametrize('first,last', [(500, 900), (900, 500)])
def test_competing_work_totals_before_receipts_require_review(context, first, last):
    row = register(context, changes={**material_block(), 'R9': first,
                                    'A10': 'Всего работ:', 'L10': 1000, 'R10': last})
    source, = row['reported_performance_sources']
    assert [x['cell'] for x in source['footer_evidence']] == ['L9', 'R9', 'L10', 'R10']
    assert source['financial_source_valid'] is False and source['financial_complete'] is False
    assert [x['position'] for x in row['physical_items']] == ['1.1']


def test_repeated_actual_total_cannot_stand_in_for_missing_plan(context):
    row = register(context, changes={**material_block(), 'L8': None,
                                    'A10': 'Всего работ:', 'L10': 1500, 'R10': 500})
    source, = row['reported_performance_sources']
    assert [(x['cell'], x['state']) for x in source['footer_evidence']] == [
        ('L9', 'unknown'), ('R9', 'exact'), ('L10', 'unknown'), ('R10', 'exact')]
    assert source['financial_source_valid'] is False and source['financial_complete'] is False


def m15_block():
    return {**material_block(), 'A9': 'Всего работ, с НДС, руб.:',
            'B12': 'Накладные \nпо форме № М-15:\nТ-1 от 10.01.2026',
            'A13': 'Всего давальческих материалов, без НДС, руб.:'}


def test_m15_receipts_excluded_only_from_work_projection(context):
    row = register(context, changes=m15_block())
    assert [x['position'] for x in row['physical_items']] == ['1.1']
    source, = row['reported_performance_sources']
    assert (source['planned'], source['completed']) == (1000, 500)
    ledger, _ = parsed(changes=m15_block())
    assert [x['source']['row'] for x in ledger['items']] == [8, 11, 12]


@pytest.mark.parametrize('bad', [{'B12': 'Накладные по форме № М-15:'},
                                 {'B12': 'Накладные по форме № М-16: Т-1'},
                                 {'A13': None}, {'A12': 2}, {'A9': 'Всего работ:'}])
def test_unproven_m15_table_is_not_removed(context, bad):
    row = register(context, changes={**m15_block(), **bad})
    assert any(x['name'] == 'Плитка' for x in row['physical_items'])
