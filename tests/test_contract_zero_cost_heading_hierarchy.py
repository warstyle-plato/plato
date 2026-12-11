"""A printed zero in a source caption is not a zero-valued work position."""
import copy
import hashlib

import pytest

import developaid_contract_documents as documents
import developaid_contract_files as files
from tests.test_contract_documents_are_read_from_their_tables import estimate_pdf


def heading(number='8', name='Монтаж учебного оборудования', **columns):
    row=[number,name,'','','','0','','','','']
    for key,value in columns.items():
        row[int(key)]=value
    return tuple(row)


def work(number='8.1', name='Учебная деталь', *, amount='300'):
    return (number,name,'шт','2','100','50','150','200','100',amount)


def parsed(first,second=()):
    return documents.read(estimate_pdf(first=first,second=second,stamp=False))['estimates'][0]


def test_source_zero_heading_is_confirmed_by_exact_child_without_changing_leaf_values():
    row=work()
    estimate=parsed([heading(),row])
    (position,)=estimate['positions']
    assert position['group']=={'number':'8','name':'Монтаж учебного оборудования'}
    assert (position['number'],position['name'],position['quantity'],position['unit'])==row[:2]+(2,'шт')
    assert position['unit_price']=={'material':100,'work':50,'total':150}
    assert position['amount']=={'material':200,'work':100,'total':300}
    (parent,)=estimate['structure']
    evidence=parent['zero_heading_evidence']
    assert evidence['cells']==list(heading())
    assert evidence['child']['number']=='8.1' and evidence['child']['page']==1
    assert parent['name']=='Монтаж учебного оборудования' and not parent['name'].endswith('0')
    assert not any('не распознана как позиция' in w for w in estimate['warnings'])
    assert estimate['reader_version']==3


def test_zero_heading_can_end_a_page_and_identical_caption_can_repeat_on_the_next():
    estimate=parsed([heading()],[heading(),work()])
    assert estimate['positions'][0]['group']['number']=='8'
    (parent,)=estimate['structure']
    assert parent['page']==1 and parent['zero_heading_evidence']['child']['page']==2


@pytest.mark.parametrize('bad',[heading('9'),('','Раздел 2')+('',)*8,
    ('','ВСЕГО','','','','','','','','0'),work('8.А'),work('9.1'),work('8.1')[:-1]+('',)])
def test_nearest_peer_section_total_or_malformed_child_cannot_qualify_the_heading(bad):
    estimate=parsed([('7','Прежний заголовок')+('',)*8,heading(),bad,work()])
    actual=estimate['positions'][-1]
    assert actual['group']is None
    assert not any(s.get('number')=='8' and 'zero_heading_evidence'in s for s in estimate['structure'])
    assert any('не подтверждён' in w for w in estimate['warnings'])


@pytest.mark.parametrize('columns',[{'2':'шт'},{'3':'0'},{'5':'1'},{'5':'-1'},{'5':'O'},
    {'4':'не прочитано'},{'4':'1','5':'0'}])
def test_scope_nonzero_or_unread_cells_cannot_be_zero_heading(columns):
    estimate=parsed([('7','Прежний заголовок')+('',)*8,heading(**columns),work()])
    assert estimate['positions'][-1]['group']is None
    assert not any('zero_heading_evidence'in s for s in estimate['structure'])


def test_explicit_zero_valued_work_with_unit_and_quantity_remains_a_leaf():
    row=('8','Бесплатная учебная операция','шт','2','0','0','0','0','0','0')
    estimate=parsed([row,work()])
    assert len(estimate['positions'])==2
    assert estimate['positions'][0]['amount']['total']==0
    assert not estimate['structure']
    assert estimate['positions'][1]['group']is None


@pytest.mark.parametrize('child_first',[False,True])
def test_conflicting_same_code_captions_fail_closed(child_first):
    rows=[heading()]+([work()]if child_first else[])+[heading(name='Другое оборудование'),work('8.2')]
    estimate=parsed(rows)
    assert all(p['group']is None for p in estimate['positions'])
    assert any('не определён' in w for w in estimate['warnings'])


def test_deepest_source_parent_is_used_and_orphan_never_inherits_a_foreign_number():
    estimate=parsed([heading('8'),work('8.1'),heading('8.2',name='Подгруппа'),work('8.2.1'),work('9.1')])
    assert [(p['number'],(p['group']or{}).get('number'))for p in estimate['positions']]==[
        ('8.1','8'),('8.2.1','8.2'),('9.1',None)]


def test_unconfirmed_heading_at_end_has_source_warning_without_internal_state_leaks():
    estimate=parsed([heading()])
    assert not estimate['positions']
    assert any('не подтверждён' in w for w in estimate['warnings'])
    assert not any(key.startswith('_zero_heading')for key in estimate)


@pytest.mark.parametrize('group',[None,{'number':'7.4','name':'Чужой заголовок'}])
@pytest.mark.parametrize('version',[None,1,2])
def test_legacy_orphan_or_foreign_parent_refreshes_even_with_checked_overall_total(group,version):
    estimate=parsed([heading(),work()])
    estimate['positions'][0]['group']=group
    estimate['reader_version']=version
    estimate['totals']=[{'kind':'overall','checked':True,'amount':300}]
    record={'reader':18,'estimates':[estimate]}
    assert files._component_refresh_fields(record)=={'estimates','estimate_layout'}
    assert files._requires_refresh(record)
    estimate['reader_version']=3
    # Hierarchy is current; the separate, previously absent full-layout
    # observation still needs its first source-bound pass.
    assert files._component_refresh_fields(record)=={'estimate_layout'}


def test_current_consistent_or_unnumbered_parents_are_not_hierarchy_refresh_targets():
    estimate=parsed([heading(),work()]);estimate['reader_version']=2
    estimate['totals']=[{'kind':'overall','checked':True,'amount':300}]
    assert files._component_refresh_fields({'reader':18,'estimates':[estimate]})=={'estimate_layout'}
    estimate['positions'][0]['group']={'number':'','name':'Учебный корпус'}
    assert files._component_refresh_fields({'reader':18,'estimates':[estimate]})=={'estimate_layout'}


def test_future_estimate_epoch_is_refused_even_when_no_refresh_would_be_required():
    estimate=parsed([heading(),work()]);estimate['reader_version']=4
    estimate['totals']=[{'kind':'overall','checked':True,'amount':300}]
    with pytest.raises(files.ContractFilesProblem,match='новее установленной'):
        files._requires_refresh({'reader':18,'estimates':[estimate]})


def test_unprinted_cached_total_stays_legacy_while_new_source_observation_is_pending(tmp_path,monkeypatch):
    raw=estimate_pdf(first=[heading(),work()],second=[],stamp=False)
    sha=hashlib.sha256(raw).hexdigest();record=files._record(sha,'synthetic.pdf',raw,'2026-01-01')
    record.update(price={'evidence':{'keep':'exact'}},terms={'manual':'untouched'},
                  price_reader_provenance={'do_not_migrate':[17,18]},custom_witness={'sha':'p'*64})
    old=record['estimates'][0];old['reader_version']=2;old['positions'][0]['group']={'number':'7','name':'Wrong'}
    old['totals']=[{'kind':'overall','checked':True,'amount':300}]
    folder=tmp_path/('c'*64);folder.mkdir();path=folder/(sha+'.json')
    (folder/(sha+'.pdf')).write_bytes(raw);files._json(path,record)
    calls=[];native=documents.read
    def read(data, **kwargs):
        calls.append(data)
        return native(data, **kwargs)
    monkeypatch.setattr(documents,'read',read)
    fresh=files._current(folder,sha);after=path.read_bytes()
    assert files._current(folder,sha)==fresh and path.read_bytes()==after
    assert len(calls)==1 and calls[0]==raw
    # There is no printed overall in second=[]: the synthetic checked total
    # above cannot be combined with a freshly repaired parent as a new verified
    # financial source. Preserve the legacy scope and show the contradiction.
    assert fresh['estimates']==record['estimates']
    candidate=fresh['estimate_discovery']['payload']['estimates'][0]
    assert candidate['positions'][0]['group']['number']=='8' and candidate['totals']==[]
    assert fresh['estimate_discovery']['financial_adoption']is False
    assert any('прежние данные'in w for w in fresh['estimate_discovery']['warnings'])
    assert {k:v for k,v in fresh.items()if k not in ('estimate_layout','estimate_discovery')}=={
        k:v for k,v in record.items()if k not in ('estimate_layout','estimate_discovery')}
    assert documents.READER_VERSION==18


def test_a_new_explicit_caption_can_resolve_a_previous_unconfirmed_parent():
    estimate=parsed([heading(),work('9.1'),heading(),work()])
    assert estimate['positions'][0]['group']is None
    assert estimate['positions'][1]['group']['number']=='8'


from tests.test_contract_logical_ownership import pair, PROJECT, CUT  # noqa:E402,F401


@pytest.mark.parametrize('origin',[17,18])
def test_hierarchy_only_refresh_keeps_native_price_approval_and_reader_witness(pair,monkeypatch,origin):
    import developaid_contract_identity as identity
    import developaid_contract_identity_store as journal
    import developaid_contract_price_provenance as provenance
    import developaid_monitor_contracts as contracts
    from tests.test_contract_source_correction import confirm
    from tests.test_contract_price_follows_its_agreements import _pdf
    from tests.test_contract_documents_are_read_from_their_tables import pymupdf

    price=pymupdf.open(stream=_pdf('Договор подряда № SOURCE-B от 01.01.2026',
        '3.1. Цена Договора составляет 2 000 рублей с НДС.'),filetype='pdf')
    estimate=pymupdf.open(stream=estimate_pdf(first=[heading(),work()],second=[
        ('','ВСЕГО','','','','','','','300','300')],stamp=False,title=(
        'к Договору подряда № SOURCE-B от 01.01.2026','Расчёт договорной стоимости')),filetype='pdf')
    price.insert_pdf(estimate);raw=price.tobytes()
    monkeypatch.setattr(documents,'READER_VERSION',origin)
    row=next(row for row in pair['before']['rows']if row['id']==pair['new'])
    sha=files.store(PROJECT,row,'synthetic-hierarchy.pdf',raw)['sha256']
    confirm(pair)
    monkeypatch.setattr(documents,'READER_VERSION',18)
    first,=contracts.build(PROJECT,CUT,include_history=False)['rows']
    assert first['source_correction']['fresh']and first['amount']==2000
    folder=pair['root']/'contract_documents'/pair['new'];path=folder/(sha+'.json')
    old=files._stored(path)
    if origin==17:
        assert old[provenance.FIELD]['from_reader']==17 and old[provenance.FIELD]['to_reader']==18
    else:
        assert provenance.FIELD not in old
    for item in old['estimates']:
        item['reader_version']=2
        item['positions'][0]['group']={'number':'7','name':'Foreign old parent'}
        assert any(t['kind']=='overall'and t['checked']for t in item['totals'])
    files._json(path,old)
    before=copy.deepcopy(journal.load(PROJECT));evidence=identity.document_evidence(old,sha)
    calls=[];native=documents.read
    def observed(data, **kwargs):
        calls.append(data)
        return native(data, **kwargs)
    monkeypatch.setattr(documents,'read',observed)
    for _ in range(2):
        current,=contracts.build(PROJECT,CUT,include_history=False)['rows']
        assert current['source_correction']['fresh']and current['amount']==2000
    fresh=files._stored(path)
    assert calls==[raw] and fresh['estimates'][0]['positions'][0]['group']['number']=='8'
    assert identity.document_evidence(fresh,sha)==evidence
    assert {k:v for k,v in fresh.items()if k!='estimates'}=={k:v for k,v in old.items()if k!='estimates'}
    assert journal.load(PROJECT)==before


def test_a_short_unread_row_is_a_meaningful_barrier_for_pending_source_heading():
    state={'section':'Учебный раздел','group':None,'headings':{},'untitled':None,
           'positions':[],'totals':[]};warnings=[]
    documents._estimate_rows([heading(),['8.1','Неполная строка'],work('8.2')],2,state,warnings)
    assert state['positions'][0]['group']is None and any('не подтверждён' in w for w in warnings)


@pytest.mark.parametrize('child_first',[False,True])
def test_a_blank_cost_continuation_cannot_replace_a_conflicting_zero_caption(child_first):
    blank=('8','Противоречащий заголовок')+('',)*8
    estimate=parsed([heading()]+([work()]if child_first else[])+[blank,work('8.2')])
    assert all(p['group']is None for p in estimate['positions'])
    assert any('разные названия' in w for w in estimate['warnings'])


@pytest.mark.parametrize('bad',[heading(**{'5':'O'}),heading(**{'5':'1'}),heading(**{'3':'—'})])
def test_unread_coded_parent_never_borrows_a_prior_caption_with_the_same_number(bad):
    estimate=parsed([('8','Предыдущий заголовок')+('',)*8,bad,work()])
    assert estimate['positions'][0]['group']is None


def test_a_later_section_conflict_preserves_prior_section_source_parents():
    first=('', 'Раздел 1. Корпус 1')+('',)*8
    second=('', 'Раздел 2. Корпус 2')+('',)*8
    estimate=parsed([first,heading(),work(),second,heading(name='Второй монтаж'),work('8.2'),
                     heading(name='Противоречащий монтаж'),work('8.3')])
    a,b,c=estimate['positions']
    assert a['section']=='Раздел 1. Корпус 1' and a['group']['name']=='Монтаж учебного оборудования'
    assert b['section']==c['section']=='Раздел 2. Корпус 2' and b['group']is c['group']is None


@pytest.mark.parametrize('zero',[True,False])
def test_implicit_source_section_resets_earlier_conflict_before_new_numbered_header(zero):
    section=('', 'Корпус 2')+('',)*8
    new=heading(name='Новый монтаж') if zero else ('8','Новый монтаж')+('',)*8
    estimate=parsed([heading(),heading(name='Противоречащий монтаж'),work(),section,new,work('8.2')])
    assert estimate['positions'][0]['group']is None
    assert estimate['positions'][1]['section']=='Корпус 2'
    assert estimate['positions'][1]['group']=={'number':'8','name':'Новый монтаж'}


@pytest.mark.parametrize('label',['ВСЕГО','Итого по разделу','Итого по подразделу'])
def test_a_numbered_zero_total_is_a_total_instead_of_a_parent(label):
    row=('8',label,'','','','0','','','','0')
    estimate=parsed([row,work()])
    assert estimate['positions'][0]['group']is None
    assert len(estimate['totals'])==1 and estimate['totals'][0]['amount']==0
    assert not any('zero_heading_evidence'in s for s in estimate['structure'])


@pytest.mark.parametrize('label',['ВСЕГО','Итого по разделу','Итого по подразделу'])
def test_a_shaped_coded_subtotal_is_not_a_qualifying_first_child(label):
    estimate=parsed([heading(),work(name=label,amount='0'),work('8.2')])
    assert len(estimate['positions'])==1 and estimate['positions'][0]['group']is None
    assert len(estimate['totals'])==1 and estimate['totals'][0]['amount']==0
    assert not any('zero_heading_evidence'in s for s in estimate['structure'])


@pytest.mark.parametrize('costs',[('-',)*6,('','-','-','-','-','-'),('','—','—','—','—','—')])
def test_known_scope_with_unpriced_cost_cells_is_preserved_as_source_only_not_parent(costs):
    row=('8','Учебное оборудование','шт','1')+costs
    estimate=parsed([row,work('9.1')])
    assert len(estimate['positions'])==1 and estimate['positions'][0]['group']is None
    (source,)=estimate['structure']
    assert {k:source[k]for k in('before_position','number','name','page','unit','quantity')}=={
        'before_position':0,'number':'8','name':'Учебное оборудование','page':1,'unit':'шт','quantity':1}
    assert source['source_only_unknown']is True and source['source_cost_cells']==list(costs)
    assert 'нулевая стоимость не присвоена'in source['unknown_reason']


def test_source_only_unknown_entry_does_not_replace_a_real_source_parent_of_other_children():
    row=('8.2','Отдельное оборудование','шт','1')+('-',)*6
    estimate=parsed([heading(),work(),row,work('8.3'),work('8.2.1')])
    assert estimate['positions'][1]['group']['number']=='8'
    assert estimate['positions'][2]['group']is None


def test_source_only_scope_reaches_excel_without_becoming_a_parent_volume():
    import io
    import json
    from openpyxl import load_workbook
    import developaid_contract_comparison_export as export
    from tests.test_contract_rds_projection import card,edition
    source=parsed([('8','Учебное оборудование','шт','1')+('-',)*6])['structure'][0]
    current=edition();current['estimates'][0]['structure'].insert(0,source)
    native=card([current]);view=native['rds_comparison']
    assert len(view['rows'])==len(current['estimates'][0]['positions'])
    meta=export.bind_snapshot('Учебный',view['cut'],'c'*64,
        {**native,'contract_id':'c'*64}, {'contract':'Учебный'})
    book=load_workbook(io.BytesIO(export.workbook(meta,view,view['rows'])))
    sheet=book.active
    found=next(row[1]for row in sheet if row[0].value=='8'and row[1].value=='Учебное оборудование')
    assert sheet['W6'].value=='Количество по РДС'
    assert sheet.cell(found.row,3).value==source['unit']=='шт'
    quantity=sheet.cell(found.row,23)
    assert quantity.value==source['quantity']==1 and quantity.data_type=='n'
    assert 'не подтверждает выполнение' in quantity.comment.text
    assert all(sheet.cell(found.row,column).value is None for column in range(4,23))
    assert 'Исходная позиция РДС.' in found.comment.text
    assert source['unknown_reason'] in found.comment.text
    assert json.dumps(source['source_cost_cells'],ensure_ascii=False) in found.comment.text
    assert 'Источник позиции РДС: '+current['title']+'; SHA256: '+current['estimate_sha256'] in found.comment.text
    assert '; страница '+str(source['page'])+'; индекс расчёта в PDF 0; исходный номер позиции 8.' in found.comment.text
    assert 'не принято за объём родительской работы' in found.comment.text
    assert 'Объём по заголовку РДС'not in found.comment.text
    book.close()


@pytest.mark.parametrize('title',['Раздел 2. Корпус 2','Раздел2. Корпус2','Раздел №2','Раздел. Корпус2'])
@pytest.mark.parametrize('with_child',[False,True])
def test_explicit_zero_section_has_source_boundary_priority_without_becoming_a_work_parent(title,with_child):
    first=('','Раздел 1. Корпус 1')+('',)*8
    estimate=parsed([first,heading(name=title)]+([work()]if with_child else[]))
    section=estimate['structure'][-1]
    assert section['name']==title and 'source_section_evidence'in section
    assert 'zero_heading_evidence'not in section
    if with_child:
        assert estimate['positions'][0]['section']==title and estimate['positions'][0]['group']is None


def test_an_explicit_section_caption_is_not_a_qualifying_first_work_child():
    estimate=parsed([heading(),work(name='Раздел2',amount='0'),work('8.2')])
    assert all(p['group']is None for p in estimate['positions'])
    assert not any('zero_heading_evidence'in s for s in estimate['structure'])


def test_cable_preparation_is_a_work_caption_instead_of_the_word_section():
    estimate=parsed([heading(name='Разделка кабеля'),work()])
    assert estimate['positions'][0]['group']['name']=='Разделка кабеля'
    assert estimate['positions'][0]['section']is None


@pytest.mark.parametrize('cost',['1','-1','O'])
@pytest.mark.parametrize('number',['8',''])
def test_unqualified_literal_section_is_a_scope_barrier_not_an_accepted_new_title(cost,number):
    first=('','Раздел 1. Корпус 1')+('',)*8
    row=list(heading(number=number,name='Раздел 2. Корпус 2'));row[5]=cost
    estimate=parsed([first,tuple(row),work()])
    assert estimate['positions'][0]['section']is None and estimate['positions'][0]['group']is None
    assert any('Граница раздела не подтверждена'in w for w in estimate['warnings'])
    if not number and cost in ('O','—'):
        entry=estimate['structure'][-1]
        assert entry['name']=='Раздел 2. Корпус 2 '+cost
        assert entry['source_section_unknown']is True and entry['source_cost_cells'][1]==cost


def test_a_genuine_zero_work_with_scope_keeps_its_original_position_classification():
    first=('','Раздел 1. Корпус 1')+('',)*8
    row=('8','Раздел 2. Учебная работа','шт','2','0','0','0','0','0','0')
    estimate=parsed([first,row,work()])
    assert len(estimate['positions'])==2
    assert estimate['positions'][0]['quantity']==2 and estimate['positions'][0]['amount']['total']==0
    assert all(p['section']=='Раздел 1. Корпус 1'for p in estimate['positions'])


def test_legacy_blank_section_entries_have_no_new_metadata_or_changed_fields():
    row=('8','Раздел 2. Корпус 2')+('',)*8
    estimate=parsed([row,work()])
    assert estimate['structure']==[{'before_position':0,'number':'8','name':'Раздел 2. Корпус 2',
        'page':1,'unit':None,'quantity':None}]
    assert estimate['positions'][0]['section']=='Раздел 2. Корпус 2'


def test_a_preserved_unread_section_has_an_unknown_scope_comment_in_excel():
    import io
    from openpyxl import load_workbook
    import developaid_contract_comparison_export as export
    from tests.test_contract_rds_projection import card,edition
    native=card([edition()]);view=native['rds_comparison']
    source=parsed([('','Раздел 2. Корпус 2','','','','O','','','','')])['structure'][0]
    view['headings'].insert(0,source)
    meta=export.bind_snapshot('Учебный',view['cut'],'c'*64,{**native,'contract_id':'c'*64},{'contract':'Учебный'})
    sheet=load_workbook(io.BytesIO(export.workbook(meta,view,view['rows']))).active
    found=next(row[1]for row in sheet if row[1].value==source['name'])
    assert 'Исходный заголовок РДС'in found.comment.text
    assert 'Граница раздела не подтверждена'in found.comment.text
    assert 'Объём по заголовку РДС'not in found.comment.text


@pytest.mark.parametrize('placeholder',['-','–','—'])
@pytest.mark.parametrize('section',[False,True])
def test_exact_legacy_dash_placeholders_retain_source_headers_and_contexts(placeholder,section):
    name='Раздел 8. Учебный корпус'if section else'Учебное оборудование'
    row=('8',name,'','')+(placeholder,)*6
    estimate=parsed([row,work()])
    expected=name+' '+ ' '.join((placeholder,)*3)
    assert estimate['structure']==[{'before_position':0,'number':'8','name':expected,
        'page':1,'unit':None,'quantity':None}]
    actual=estimate['positions'][0]
    assert actual['section']==(expected if section else None)
    assert actual['group']==(None if section else{'number':'8','name':expected})
    assert not any('Граница раздела не подтверждена'in w for w in estimate['warnings'])


@pytest.mark.parametrize('change',['zero','ocr','number','dashword'])
def test_mixed_cost_tokens_cannot_qualify_as_a_legacy_placeholder_heading(change):
    row=list(('8','Учебное оборудование','','')+('-',)*6)
    row[5]={'zero':'0','ocr':'O','number':'1','dashword':'- неизвестно'}[change]
    estimate=parsed([tuple(row),work()])
    assert estimate['positions'][0]['group']is None
    assert not estimate['structure']


def physical_parent(quantity='100',name='Учебная конструкция'):
    return ('8',name,'м2',quantity)+('-',)*6


def operation(number='8.1'):
    return (number,'Монтаж учебной операции','м','3','0','10','10','0','30','30')


@pytest.mark.parametrize('crosspage',[False,True])
def test_dash_priced_declared_parent_volume_needs_explicit_child_and_is_not_summed(crosspage):
    estimate=parsed([physical_parent()],[operation()])if crosspage else parsed([physical_parent(),operation()])
    group=estimate['positions'][0]['group']
    assert group=={'number':'8','name':'Учебная конструкция','unit':'м2','quantity':100,'page':1}
    source=estimate['structure'][0]
    assert 'source_only_unknown'not in source and source['quantity']==100
    assert source['declared_parent_evidence']['child']['number']=='8.1'
    assert source['declared_parent_evidence']['child']['page']==(2 if crosspage else 1)
    assert not any(p['number']=='8'for p in estimate['positions'])


@pytest.mark.parametrize('barrier',[heading('9'),('','Раздел 2')+('',)*8,
    ('','ВСЕГО','','','','','','','','0'),operation('8.А'),operation('9.1')])
def test_unconfirmed_dash_scope_remains_source_only_and_never_a_ghost_parent(barrier):
    estimate=parsed([physical_parent(),barrier,operation('8.2')])
    assert estimate['positions'][-1]['group']is None
    assert estimate['structure'][0]['source_only_unknown']is True
    assert 'declared_parent_evidence'not in estimate['structure'][0]


@pytest.mark.parametrize('quantity,name',[('50','Учебная конструкция'),('100','Другая конструкция')])
def test_conflicting_declared_scope_never_assigns_ambiguous_parent_volume(quantity,name):
    estimate=parsed([physical_parent(),operation(),physical_parent(quantity,name),operation('8.2')])
    assert all(p['group']is None for p in estimate['positions'])
    assert any('разные названия'in w for w in estimate['warnings'])


def test_identical_declared_parent_continuation_keeps_all_source_entries():
    estimate=parsed([physical_parent()],[physical_parent(),operation()])
    assert len(estimate['structure'])==2
    assert all('declared_parent_evidence'in s and 'source_only_unknown'not in s for s in estimate['structure'])
    assert estimate['positions'][0]['group']['quantity']==100
    assert estimate['positions'][0]['group']['page']==2
