"""One native match per physical source row, scoped to one RDS projection."""
import copy

import pytest
import developaid_contract_physical_audit as audit
import developaid_contract_rds as rds
from tests.contract_rds_fixtures import native_card


def card_case(case):
    card=native_card(unknown=case=='unknown')
    rows=card['fact']['physical_source_rows']
    for index,row in enumerate(rows):
        row['source']={'file_sha256':str(index+1)*64,'sheet':'Учебная ведомость','row':index+5,
                       'source_date':'2026-03-05'}
    if case=='duplicate_sources':
        extra=copy.deepcopy(rows[0]);extra['source']['file_sha256']='f'*64
        rows.insert(0,extra)
    elif case=='wrong_unit':
        rows[0]['unit']='т'
    elif case=='duplicate_code':
        positions=card['documents'][0]['estimates'][0]['positions']
        extra=copy.deepcopy(positions[0]);extra['name']='Другой вид кладки'
        positions.append(extra)
        rows[0]['name']='Неопределённая кладка'
    elif case=='wrong_source':
        rows[0]['source']={'file_sha256':'e'*64,'sheet':'Другая ведомость','row':999}
        rows[0]['position']='неизвестный номер';rows[0]['name']='Другая операция'
    elif case=='unknown':
        card['fact']['rds_positions']=[]
        rows[0].update(reported_completed_quantity=None,completed_quantity=None,periods=[],undated_periods=[])
    elif case=='derived_zero':
        first=card['fact']['rds_positions'][0]
        first.update(work_observed=True,work_quantity=0)
        rows[0].update(reported_completed_quantity=0,completed_quantity=0,periods=[],
            undated_periods=[{'quantity':0,'quantity_basis':'Нулевой объём подтверждён нулевой суммой при положительной цене компонента.'}])
    elif case=='nested':
        rows[0]['position']='3.1.1';rows[0]['name']='Вложенная операция'
    return card


def uncached_prepare(current,fact,cut):
    return lambda position,identity,observed,binding:audit.position_audit(
        position,identity,current,fact,observed,binding,cut)


@pytest.mark.parametrize('case',['normal','duplicate_sources','wrong_unit','duplicate_code',
    'wrong_source','unknown','derived_zero','nested'])
def test_cached_full_dto_and_source_reasons_equal_uncached_reference(monkeypatch,case):
    card=card_case(case);before=copy.deepcopy(card)
    native=audit.match;calls=[]
    def counted(evidence,estimates):
        calls.append(copy.deepcopy(evidence))
        return native(evidence,estimates)
    monkeypatch.setattr(audit,'match',counted)
    cached=rds.build(card);cached_calls=list(calls);calls.clear()
    with monkeypatch.context()as uncached:
        uncached.setattr(audit,'prepare',uncached_prepare)
        reference=rds.build(card)
    assert cached==reference and card==before
    count=len(card['fact']['physical_source_rows'])
    assert len(cached_calls)==count
    assert len(calls)==count*len(cached['rows'])
    assert all(cached_calls==calls[index:index+count]for index in range(0,len(calls),count))
    if case=='derived_zero':
        row=cached['rows'][0]
        assert row['physical_audit']['state']=='accounted_zero_physical_unknown'
        assert row['physical_audit']['accepted_work_quantity']is None and row['fact_quantity']is None
    elif case=='unknown':
        assert cached['rows'][0]['physical_audit']['accepted_work_quantity']is None
        assert cached['rows'][0]['fact_quantity']is None
    elif case=='wrong_unit':
        assert cached['rows'][0]['physical_audit']['sources'][0]['match_status']=='rejected'


@pytest.mark.parametrize('change',['same','source','catalog','cut'])
def test_every_new_build_matches_its_own_source_catalog_and_cut(monkeypatch,change):
    card=card_case('normal');native=audit.match;calls=[]
    def counted(evidence,estimates):
        calls.append(copy.deepcopy(evidence))
        return native(evidence,estimates)
    monkeypatch.setattr(audit,'match',counted)
    first=rds.build(card);count=len(card['fact']['physical_source_rows'])
    assert len(calls)==count
    if change=='source':card['fact']['physical_source_rows'][0]['unit']='т'
    elif change=='catalog':card['documents'][0]['estimates'][0]['positions'][0]['unit']='т'
    elif change=='cut':card['plan']['cut']='2026-03-01'
    second=rds.build(card)
    assert len(calls)==count*2
    with monkeypatch.context()as uncached:
        uncached.setattr(audit,'prepare',uncached_prepare)
        reference=rds.build(card)
    assert second==reference
    if change=='same':assert first==second
    elif change in {'source','catalog'}:assert first['rows'][0]['physical_audit']!=second['rows'][0]['physical_audit']
    else:assert second['rows'][0]['physical_audit']['cut']=='2026-03-01'


def test_no_leaf_rows_do_not_start_matching_or_attach_cache_fields(monkeypatch):
    card=card_case('normal')
    card['documents'][0]['estimates'][0]['positions']=[]
    before=copy.deepcopy(card)
    def unexpected(*args):raise AssertionError('No position is being audited')
    monkeypatch.setattr(audit,'match',unexpected)
    assert rds.build(card)['rows']==[] and card==before
