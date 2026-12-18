"""Rejected same-number rows remain evidence without qualifying another work."""
import copy

import pytest
import developaid_contract_physical_audit as audit
import developaid_contract_rds as rds
from tests.contract_rds_fixtures import native_card

POSITION={'number':'1','name':'Учебный монтаж','unit':'шт','quantity':10}
CURRENT={'estimates':[{'scope':'full','positions':[POSITION]}],'estimate_sha256':'a'*64}
CUT='2026-03-05'


def source(*,foreign=False,value=5,derived=False):
    return {'position':'1','name':'Чужой раздел'if foreign else POSITION['name'],
        'unit':'м3'if foreign else POSITION['unit'],'reported_completed_quantity':value,
        'source':{'file_sha256':('c'if foreign else'b')*64,'sheet':'Учебная КС6','row':90 if foreign else 10},
        'undated_periods':[{'quantity_basis':'Нулевой объём подтверждён нулевой суммой при положительной цене компонента.'}]if derived else[]}


def event(quantity=0,end=CUT):
    return {'end':end,'quantity_kind':'increment','work_quantity':quantity,'source':{'sha256':'d'*64,'page':2,'row':7}}


def observed(quantity=0):
    return {'work_observed':True,'work_quantity':quantity,'reporting_events':[event(quantity)]}


def projection(rows,accepted=None,current=CURRENT):
    fact={'source':'ks6a','physical_source_rows':rows};before=copy.deepcopy((rows,accepted,current))
    direct=audit.position_audit(POSITION,(0,0),current,fact,accepted,None,CUT)
    prepared=audit.prepare(current,fact,CUT)(POSITION,(0,0),accepted,None)
    assert direct==prepared and (rows,accepted,current)==before
    assert len(direct['sources'])==len(rows)
    return direct


@pytest.mark.parametrize('reverse',[False,True])
def test_linked_undated_quantity_has_its_own_reason_and_keeps_rejected_evidence(reverse):
    rows=[source(),source(foreign=True)]
    result=projection(list(reversed(rows))if reverse else rows)
    assert result['state']=='known_source_value_unaccepted'
    assert 'нет принятой датированной записи'in result['reason']
    assert result['accepted_work_quantity']is None and result['accepted_events']==[]
    rejected=next(s for s in result['sources']if s['match_status']=='rejected')
    assert 'измеряется'in rejected['match'] and rejected['source']['row']==90
    assert rejected['conversion']=='unit_conflict'and rejected['reported_work_quantity']==5


def test_unread_linked_quantity_does_not_borrow_foreign_numeric_value():
    result=projection([source(value=None),source(foreign=True,value=7)])
    assert result['state']=='source_quantity_missing'and result['accepted_work_quantity']is None


@pytest.mark.parametrize('quantity',[0,5])
@pytest.mark.parametrize('reverse',[False,True])
def test_rejected_monetary_zero_cannot_change_accepted_own_physical_quantity(quantity,reverse):
    rows=[source(value=quantity),source(foreign=True,value=0,derived=True)]
    result=projection(list(reversed(rows))if reverse else rows,observed(quantity))
    assert result['state']==('confirmed_zero'if quantity==0 else'confirmed_quantity')
    assert result['accepted_work_quantity']==quantity and result['accepted_events']==[event(quantity)]
    assert any('нулевой суммой'in basis for s in result['sources']if s['match_status']=='rejected'for basis in s['quantity_bases'])


@pytest.mark.parametrize('foreign',[False,True])
def test_position_linked_monetary_zero_still_cannot_confirm_physical_zero(foreign):
    result=projection([source(value=0,derived=True),source(foreign=foreign,value=0)],observed())
    assert result['state']=='accounted_zero_physical_unknown'
    assert result['accepted_work_quantity']is None and result['accepted_events']==[]


def test_mismatched_only_rows_remain_rejected_and_do_not_create_a_zero():
    result=projection([source(foreign=True,value=0,derived=True)])
    assert result['state']=='unit_conflict'and result['accepted_work_quantity']is None
    assert result['sources'][0]['match_status']=='rejected'


def test_multiple_ambiguous_matches_stay_unlinked_even_with_numeric_source_values():
    current=copy.deepcopy(CURRENT)
    current['estimates'][0]['positions'].append({**POSITION,'name':'Другой монтаж'})
    raw=source(value=0,derived=True);raw['name']='Неопределённый монтаж'
    result=projection([raw],current=current)
    assert result['state']=='known_value_unlinked'and result['accepted_work_quantity']is None
    assert result['sources'][0]['match_status']=='rejected'and 'несколько позиций'in result['reason']


def test_two_position_linked_rows_remain_separate_without_accepted_dated_fact():
    rows=[source(value=2),source(value=3)];rows[1]['source']['row']=11
    result=projection(rows)
    assert result['state']=='known_source_value_unaccepted'and result['accepted_work_quantity']is None
    assert [s['reported_work_quantity']for s in result['sources']]==[2,3]
    assert [s['source']['row']for s in result['sources']]==[10,11]


def test_rejected_zero_does_not_remove_past_accepted_events_or_admit_future_events():
    accepted=observed();accepted['reporting_events'] += [event(7,'2026-03-06'),event(3,'not-a-date')]
    result=projection([source(value=0),source(foreign=True,value=0,derived=True)],accepted)
    assert result['state']=='confirmed_zero'and result['accepted_events']==[event()]


def native_poisoned_card():
    card=native_card(unknown=True)
    own=card['fact']['physical_source_rows'][0]
    foreign=copy.deepcopy(own);foreign.update(unit='т',reported_completed_quantity=0,
        source={'file_sha256':'e'*64,'sheet':'Чужой раздел','row':90})
    card['fact']['physical_source_rows'].append(foreign)
    card['fact']['rds_positions']=[p for p in card['fact']['rds_positions']if(p['estimate'],p['index'])!=(0,0)]
    card['fact']['rds_unread']=[]
    card['rds_comparison']=rds.build(card)
    return card


def test_native_rds_and_audit_sheet_show_linked_reason_and_keep_all_rejections():
    from openpyxl import Workbook
    from developaid_contract_physical_sheets import write_audit
    card=native_poisoned_card();first=card['rds_comparison']['rows'][0]
    result=first['physical_audit']
    assert result['state']=='known_source_value_unaccepted'and first['fact_quantity']is None
    assert [s['match_status']for s in result['sources']]==['linked','rejected']
    book=Workbook();write_audit(book,card['rds_comparison']);sheet=book['Аудит физобъёмов']
    index=next(i for i in range(4,sheet.max_row+1)if sheet.cell(i,2).value==first['number'])
    assert 'нет принятой датированной записи'in sheet.cell(index,15).value
    assert '"match_status": "rejected"'in sheet.cell(index,6).comment.text
    assert 'Чужой раздел'in sheet.cell(index,6).comment.text


def test_known_volume_and_empty_line_remain_separate_without_total():
    extra = source(value=None)
    extra['source']['row'] += 1
    result = projection([source(value=0.5), extra])
    assert result['state'] == 'known_source_value_unaccepted'
    assert '0,5' in result['reason'] and 'объём не указан' in result['reason']
    assert 'Общий объём не подтверждён' in result['reason']
