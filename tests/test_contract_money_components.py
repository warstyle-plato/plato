"""Separate monetary components reuse native valuations and never zero a mixed total."""
import copy
import io

import openpyxl
import pytest

import developaid_contract_rds as rds
import developaid_contract_comparison_export as export
import developaid_monitor_ledgers as ledgers
from test_monitor_cumulative_ledgers import book
from test_works_materials_split import parsed_ledger
from test_contract_ks6_reporting_zero import statement_card


def parts(observed, *, share=.6, whole=None, row=None, conflict=False):
    position={'amount':whole or {'work':100,'material':900,'total':1000}}
    row=row or {'planned':600,'fact':None,'deviation':None,'comments':{}}
    return rds._money_components(position,row,observed,share,{},(0,0),{},observation_conflict=conflict)


def test_complete_work_zero_is_visible_while_unknown_material_does_not_become_zero():
    observed={'work_amount':0,'material_amount':None,'amount':None,'known_amount':0,
              'priced_editions':['Учебная редакция']}
    before=copy.deepcopy(observed)
    value=parts(observed)
    assert [value['work'][key] for key in ('planned','fact','deviation')]==[60,0,-60]
    assert value['material']['fact'] is value['material']['deviation'] is None
    assert value['combined']['fact'] is value['combined']['deviation'] is None
    assert observed==before


@pytest.mark.parametrize('observed',[{'work_amount':None,'known_amount':0},
    {'known_amount':0},{'work_amount':True},{'work_amount':float('nan')}])
def test_partial_or_unpriced_component_never_becomes_a_complete_zero(observed):
    value=parts(observed)
    assert value['work']['fact'] is value['work']['deviation'] is None


def test_signed_native_component_values_are_preserved_without_repricing_or_clamping():
    value=parts({'work_amount':-20,'material_amount':35})
    assert value['work']['fact']==-20 and value['work']['deviation']==-80
    assert value['material']['fact']==35 and value['material']['deviation']==-505


def test_missing_plan_keeps_deviation_unknown_and_zero_fact_known():
    value=parts({'work_amount':0},share=None)
    assert value['work']['planned'] is value['work']['deviation'] is None
    assert value['work']['fact']==0


def test_duplicate_native_observations_do_not_select_last_component_value():
    assert parts({'work_amount':0},conflict=True)['work']['fact'] is None


def annual(data, **changes):
    wb=openpyxl.load_workbook(io.BytesIO(data));ws=wb.active
    for address,value in changes.items():ws[address]=value
    out=io.BytesIO();wb.save(out)
    return parsed_ledger(out.getvalue())['items'][0]['reported_component_amounts']


def test_annual_component_witness_follows_explicit_swapped_labels():
    direct=annual(book(split=True),P9=0,Q9=200)
    swapped=annual(book(split=True),P8='Стоимость СМР',Q8='Стоимость материалы',P9=0,Q9=200)
    assert direct['work']==200 and direct['work_cell']=='Q9'
    assert direct['material']==0 and direct['material_cell']=='P9'
    assert swapped['work']==0 and swapped['work_cell']=='P9'
    assert swapped['material']==200 and swapped['material_cell']=='Q9'


@pytest.mark.parametrize('changes',[{'P8':'Стоимость','Q8':'Стоимость'},
    {'P8':'Стоимость СМР','Q8':'Стоимость СМР'}, {'Q9':None}])
def test_missing_ambiguous_labels_or_blank_component_do_not_prove_work_zero(changes):
    value=annual(book(split=True),**changes)
    assert not value['split'] or value['work'] is None


def witness(item, *, work=0,material=0):
    source=item['source']
    item['reported_component_amounts']={'schema':'ks6-annual-source-components-v1',
        'basis':'labelled_annual_work_material_columns','split':True,'year':2026,
        'work':work,'material':material,'work_cell':'AX31','material_cell':'AW31',
        'source':{'source_date':source['source_date'],'snapshot_id':source['snapshot_id'],
            'file_sha256':source['file_sha256'],'source':source.copy()}}


def test_independent_source_component_zero_is_not_a_combined_zero_inference():
    cached,_=statement_card(cash_zero=True,source_change=lambda item:witness(item,work=5,material=-5))
    value=cached['rds_comparison']['rows'][0]['money_components']
    assert value['combined']['fact']==0
    assert value['work']['fact'] is None
    cached,_=statement_card(cash_zero=True,source_change=witness)
    value=cached['rds_comparison']['rows'][0]['money_components']
    assert value['work']['fact']==value['material']['fact']==0
    assert value['work']['basis']=='annual_source_component_zero'


@pytest.mark.parametrize('change',[lambda x:x.update(split=False),lambda x:x.update(year=2025),
    lambda x:x.update(work_cell='AX32'),lambda x:x['source'].update(file_sha256='e'*64),
    lambda x:x.update(material_cell=[]),lambda x:x.update(material_cell='AV31'),
    lambda x:x.update(work=None)])
def test_incomplete_or_foreign_source_witness_is_unknown(change):
    def apply(item):
        witness(item);change(item['reported_component_amounts'])
    cached,_=statement_card(cash_zero=True,source_change=apply)
    assert cached['rds_comparison']['rows'][0]['money_components']['work']['fact'] is None


def test_new_work_headers_never_relabel_legacy_combined_money():
    row={'planned':100,'fact':90,'deviation':-10}
    view=rds.reporting_row(row)
    assert view['work_fact'] is view['material_fact'] is None
    assert view['combined_fact']==90 and view['combined_deviation']==-10


def test_22_column_native_workbook_caches_work_zero_and_negative_deviation():
    cached,_=statement_card(accounted=True)
    observation=cached['fact']['rds_positions'][0]
    observation.update(material_amount=None,amount=None,reasons=['Историческая цена материалов не подтверждена.'])
    cached['rds_comparison']=rds.build(cached)
    row=cached['rds_comparison']['rows'][0]
    assert row['money_components']['work']['fact']==0
    table=cached['rds_comparison'];binding=cached['comparison_export']
    raw=export.workbook(binding,table,table['rows'])
    values=openpyxl.load_workbook(io.BytesIO(raw),data_only=True).active
    formulas=openpyxl.load_workbook(io.BytesIO(raw),data_only=False).active
    assert values.max_column==22 and values['L7'].value==0
    assert formulas['M7'].data_type=='f' and values['M7'].value==-500
    assert values['O7'].value is None and values['R7'].value is None
    assert 'Работы без материалов'==values['K5'].value
    assert values.auto_filter.ref.startswith('A6:V')


def test_source_reference_does_not_replace_the_component_name_in_plan_or_deviation_basis():
    value=parts({'work_amount':0,'sources':[{'source':{'filename':'Учебная.xlsx','sheet':'1','row':42}}]})
    assert 'Учебная.xlsx' in value['work']['comments']['fact']
    assert 'стоимость работ действующей РДС' in value['work']['comments']['planned']
    assert 'стоимости работ минус план' in value['work']['comments']['deviation']


@pytest.mark.parametrize('field,canonical,stale', [('planned',100,90),('fact',29,0),('fact',-29,0),('deviation',-471,-500),('deviation',0,-500)])
def test_inconsistent_component_projection_keeps_canonical_combined_and_unknown_split(field,canonical,stale):
    row={field:canonical,'money_components':{'schema':rds.MONEY_COMPONENTS_SCHEMA,
        'work':{field:0},'material':{field:0},'combined':{field:stale}}}
    before=copy.deepcopy(row)
    view=rds.reporting_row(row)
    assert view['combined_'+field]==canonical
    assert view['work_'+field] is view['material_'+field] is None
    assert 'не соответствует общему итогу' in view['comments']['combined_'+field]
    assert row==before


@pytest.mark.parametrize('amount',[29,-29,0])
def test_malformed_reporting_and_stale_components_cannot_mask_known_cash_in_native_book(amount):
    cached,_=statement_card(cash_zero=True)
    row=cached['rds_comparison']['rows'][0]
    row.update(fact=amount,deviation=amount-500)
    before=copy.deepcopy(row)
    view=rds.reporting_row(row)
    assert view['fact']==view['combined_fact']==amount and view['combined_deviation']==amount-500
    assert view['work_fact'] is view['material_fact'] is None
    raw=export.workbook(cached['comparison_export'],cached['rds_comparison'],cached['rds_comparison']['rows'])
    sheet=openpyxl.load_workbook(io.BytesIO(raw),data_only=True).active
    assert sheet['R7'].value==amount and sheet['S7'].value==amount-500
    assert sheet['L7'].value is sheet['O7'].value is None
    assert row==before


@pytest.mark.parametrize('amount',[True,False,'0',float('nan')])
def test_untyped_cash_never_becomes_a_known_component(amount):
    view=rds.reporting_row({'fact':amount,'money_components':{'schema':rds.MONEY_COMPONENTS_SCHEMA,
        'work':{'fact':amount},'material':{'fact':amount},'combined':{'fact':amount}}})
    assert all(view[component+'_fact'] is None for component in ('work','material','combined'))


@pytest.mark.parametrize('claimed',[False,'0',None])
def test_ks6_reporting_cannot_replace_a_known_numeric_zero_with_untyped_cash(claimed):
    cached,_=statement_card(cash_zero=True)
    row=cached['rds_comparison']['rows'][0]
    row.update(fact=0,deviation=-500)
    row['ks_reporting']['fact']=claimed
    view=rds.reporting_row(row)
    assert type(view['fact']) is int and view['fact']==0
    assert view['combined_fact']==0 and view['combined_deviation']==-500
