"""One native source-membership decision across facts, dates, cash and materials."""
import copy

import pytest
import developaid_monitor_contracts as contracts
import developaid_monitor_statement_sources as statements
import developaid_contract_detail_history as history
import developaid_contract_fact as fact
import developaid_contract_act_dates as dates
import developaid_contract_control as control
import developaid_contract_plan as plan
import developaid_contract_statement_components as components
from tests.test_contract_material_source_components import case

CUT='2026-06-30'


def native(sha='a', *, rename=False, different=False, day='2026-03-01', scope='Building', index=0, value=None):
    edition, row=case(quantities=(50.,50.,0.,0.))
    item=copy.deepcopy(row['physical_items'][index])
    if value is not None:
        item['periods'][0].update(quantity=value, material_quantity=0., work_amount=value,
                                  material_amount=0., amount=value)
    item.update(completed_quantity=sum(p['quantity'] for p in item['periods']),
                completed_amount=sum(p['amount'] for p in item['periods']),
                material_quantity=sum(p['material_quantity'] for p in item['periods']),
                planned_amount=item['planned_work_amount']+item['planned_material_amount'])
    zero=copy.deepcopy(item);zero.update(position='8.2' if different else '8.1',name='Other operation')
    zero['source']['row']=30
    zero.update(completed_quantity=0.,completed_amount=0.,material_quantity=0.)
    for p in zero['periods']:
        p.update(quantity=0.,material_quantity=0.,amount=0.,work_amount=0.,material_amount=0.)
        p['source']['row']=30
    filename='Renamed.xlsx' if rename else 'Original.xlsx'
    ledger={'customer':'Customer','contractor':'Contractor','contract':'A-1','contract_date':'2026-01-01',
            'period_year':2026,'object_scope':scope,'site_scope':'Site','system_scope':'System',
            'source_complete':True,'file_sha256':sha*64,'archive_snapshot_id':day+'-'+sha*64,
            'source_date':day,'source':{'filename':filename,'sheet':'КС6','row':1},'items':[item,zero]}
    for item in ledger['items']:
        item['source']['filename']=filename
        for p in item['periods']:p['source']['filename']=filename
    return edition,(ledger,[contracts._physical(i,ledger,CUT) for i in ledger['items']])


def compose(*sources):
    result=history.compose(sources,CUT,statement_families=statements.statement_family_map(sources))
    return {'physical_items':result['items'],**({'source_selection':result['source_selection']} if result.get('source_selection') else {})}


def calculate(edition,row):
    found=fact.acts(row); resolved=dates.resolve(found,[],CUT)
    planned=plan.build([edition],CUT)
    actual=fact.build([edition],planned['in_force'],resolved,CUT)
    return found,resolved,actual,control.build(planned,actual,None,'',CUT)


def test_real_native_family_proof_preserves_renamed_sources_and_true_single_origin():
    edition,old=native();_,new=native('b',rename=True,day='2026-04-01')
    row=compose(old,new)
    assert 'source_selection' not in row
    found,resolved,actual,measured=calculate(edition,row)
    assert found['period_amounts']=={'КС-2 № 1':300.}
    assert actual['statement_components']['cash']['source']['total']==300.
    assert actual['statement_components']['source_hashes']==['b'*64]
    assert len(components.observations(resolved)[0])==2  # includes the qualified explicit zero


def test_true_origin_is_pinned_before_composed_latest_parent_can_replace_it():
    _,old=native();_,new=native('b',different=True,rename=True,day='2026-04-01')
    original=copy.deepcopy((old,new));row=compose(old,new)
    selected=[(p['selected_source']['file_sha256'],components.period_source(i,p)['file_sha256'])
              for i in row['physical_items'] for p in i.get('periods') or []]
    assert selected and all(a==b for a,b in selected)
    assert (old,new)==original


def test_native_origin_additions_do_not_mutate_family_definitions_or_owner_material_tokens():
    from developaid_monitor_statement_union import _digest
    from developaid_contract_execution_books import _content
    _,source=native()
    ledger=source[0];before=copy.deepcopy(ledger)
    family=statements._family_references([source])
    hashes=[statements._family(family[0],ledger),_digest(_content(ledger))]
    for item in ledger['items']:contracts._physical(item,ledger,CUT)
    assert ledger==before
    assert [statements._family(family[0],ledger),_digest(_content(ledger))]==hashes


def test_same_sha_contradictory_native_parse_is_not_an_alias():
    edition,old=native();_,new=native(day='2026-04-01')
    new[0]['items'][0]['periods'][0]['amount']=301.
    new=(new[0],[contracts._physical(i,new[0],CUT)for i in new[0]['items']])
    _,_,actual,_=calculate(edition,compose(old,new))
    assert actual['statement_components']['source_selection']['state']=='unknown'
    assert actual['statement_components']['cash']['source']['known_total'] is None


def test_same_sha_coordinate_proof_preserves_reordered_native_views():
    edition,old=native();_,new=native(day='2026-04-01')
    new[0]['items'].reverse();new[1].reverse()
    row=compose(old,new)
    assert 'source_selection' not in row
    _,_,actual,_=calculate(edition,row)
    assert actual['statement_components']['cash']['source']['total']==300.


@pytest.mark.parametrize('bad',[None,'','not-a-source-hash'])
def test_unverified_native_sha_does_not_collapse_or_admit_a_book(bad):
    edition,(ledger,_)=native()
    ledger['file_sha256']=bad
    source=(ledger,[contracts._physical(i,ledger,CUT) for i in ledger['items']])
    _,_,actual,_=calculate(edition,compose(source))
    assert actual['total'] is None
    assert not actual.get('rds_positions')
    assert actual['statement_components']['cash']['source']['known_total'] is None


@pytest.mark.parametrize('change',['renumber','unit','negative','different_amount','duplicate_position'])
def test_unqualified_sources_never_reach_dates_historical_physical_or_material_fact(change):
    edition,old=native();_,new=native('b',different=True,rename=True,day='2026-04-01')
    if change=='unit':new[0]['items'][0]['unit']='шт'
    if change=='negative':new[0]['items'][0]['periods'][0]['amount']=-300.
    if change=='different_amount':new[0]['items'][0]['periods'][0]['amount']=301.
    if change=='duplicate_position':new[0]['items'].append(copy.deepcopy(new[0]['items'][0]))
    new=(new[0],[contracts._physical(i,new[0],CUT) for i in new[0]['items']])
    row=compose(old,new); found,resolved,actual,measured=calculate(edition,row)
    assert found['period_amounts']['КС-2 № 1'] is None
    assert not resolved['acts'] and not resolved['works']
    assert actual['source']=='ks6a' and actual['total'] is None and actual['money_incomplete']
    assert not actual['rds_positions'] and not actual['materials'] and not actual['material_statement']['rows']
    projection=actual['statement_components']
    assert projection['available'] and not projection['source_hashes']
    assert set(projection['source_selection']['observed_source_hashes'])=={'a'*64,'b'*64}
    for bucket in projection['cash'].values():
        assert all(bucket[k] is None for k in ('total','work','material','known_total','known_work','known_material'))
    assert measured['statement_summary']['source_selection']['state']=='unknown'
    assert measured['statement_summary']['ratio'] is None
    assert len(actual['physical_source_rows'])>=3


def test_missing_single_period_sha_uses_only_uncomposed_own_native_book():
    edition,source=native()
    assert source[0]['items'][0]['periods'][0]['source'].get('file_sha256') is None
    assert source[1][0]['periods'][0]['source']['file_sha256']=='a'*64
    found,resolved,actual,_=calculate(edition,{'physical_items':source[1]})
    assert actual['statement_components']['cash']['source']['total']==300.
    period=copy.deepcopy(source[1][0]['periods'][0]);period['source'].pop('file_sha256')
    item={**source[1][0],'history_sources':[{}]}
    assert components.period_source(item,period).get('file_sha256') is None


def test_valid_zero_stays_qualified_but_unknown_overlap_does_not_make_zero():
    edition,source=native(value=0.)
    _,_,actual,_=calculate(edition,{'physical_items':source[1]})
    assert actual['statement_components']['cash']['source']['total']==0
    assert actual['statement_components']['cash']['source']['known_total']==0
    _,other=native('b',different=True,value=0.)
    _,_,unknown,_=calculate(edition,compose(source,other))
    assert unknown['statement_components']['cash']['source']['total'] is None
    assert unknown['statement_components']['cash']['source']['known_total'] is None


def test_conflicting_native_period_origin_cannot_create_physical_zero():
    edition,(ledger,_)=native(value=0.)
    ledger['items'][0]['periods'][0]['source']['file_sha256']='b'*64
    views=[contracts._physical(i,ledger,CUT) for i in ledger['items']]
    _,_,actual,_=calculate(edition,{'physical_items':views})
    assert not actual['rds_positions']
    assert actual['statement_components']['unbound']


def test_mixed_preserves_independent_qualified_material_component_and_known_prefix():
    edition,old=native();_,new=native('b',different=True,day='2026-04-01')
    _,independent=native('c',scope='Independent building',index=1)
    row=compose(old,new,independent)
    _,_,actual,_=calculate(edition,row)
    projection=actual['statement_components'];cash=projection['cash']['source']
    assert cash['total'] is None and cash['known_total']==100.
    assert cash['known_material']==100. and cash['known_work']==0.
    assert projection['source_hashes']==['c'*64]
    assert any(p['source']['file_sha256']=='c'*64 for p in actual['material_statement']['rows'])


def test_future_source_does_not_poison_current_native_single_book():
    edition,old=native();_,future=native('b',different=True,day='2026-07-01')
    row=compose(old,future)
    assert 'source_selection' not in row
    _,_,actual,_=calculate(edition,row)
    assert actual['statement_components']['cash']['source']['total']==300.


def increments(*, boundary='2026-03-06', partial=False, future_overlap=False):
    edition,old=native();_,new=native('b',different=True,rename=True,day='2026-04-01')
    result=[]
    for pair,first,last,label,multiplier in [(old,'2026-03-01','2026-03-05','First increment',1),
                                           (new,boundary,'2026-03-10','Second increment',2)]:
        ledger=pair[0]
        for index,item in enumerate(ledger['items']):
            for period in item['periods']:
                period.update(date_start=first,date_end=last,label=label)
                if index==0:
                    period.update(quantity=float(multiplier),material_quantity=float(multiplier),
                                  amount=100.*multiplier,work_amount=60.*multiplier,material_amount=40.*multiplier)
            if index==0:item.update(completed_quantity=float(multiplier),material_quantity=float(multiplier),completed_amount=100.*multiplier)
        result.append(ledger)
    if partial:result[1]['items'][0]['periods'][0]['date_start']=None
    if future_overlap:
        for ledger in result:
            extra=copy.deepcopy(ledger['items'][0]['periods'][0]);extra.update(date_start='2026-07-01',date_end='2026-07-05',label='Future increment')
            ledger['items'][0]['periods'].append(extra)
    return edition,[(ledger,[contracts._physical(i,ledger,CUT) for i in ledger['items']])for ledger in result]


def test_existing_disjoint_printed_increments_are_not_a_new_family_alias():
    edition,sources=increments()
    assert not statements.statement_family_map(sources)
    row=compose(*sources)
    assert 'source_selection' not in row
    found,_,actual,_=calculate(edition,row)
    assert found['period_amounts']=={'First increment':100.,'Second increment':200.}
    cash=actual['statement_components']['cash']['source']
    assert (cash['total'],cash['work'],cash['material'])==(300.,180.,120.)
    assert contracts._cumulative_money(row['physical_items'],[])[0]==300.


@pytest.mark.parametrize('kind',['inclusive_boundary','partly_undated','overlap_hidden_after_cut'])
def test_disjoint_proof_requires_complete_original_nonempty_printed_intervals(kind):
    edition,sources=increments(boundary='2026-03-05' if kind=='inclusive_boundary' else '2026-03-06',
        partial=kind=='partly_undated',future_overlap=kind=='overlap_hidden_after_cut')
    row=compose(*sources)
    _,_,actual,_=calculate(edition,row)
    assert row['source_selection']['state']=='unknown'
    assert actual['statement_components']['cash']['source']['known_total'] is None


def test_summary_date_cannot_revive_unqualified_named_periods():
    edition,old=native();_,new=native('b',different=True,day='2026-04-01')
    sources=[]
    for ledger,_ in (old,new):
        for item in ledger['items']:
            for p in item['periods']:p.update(date_start=None,date_end=None)
        sources.append((ledger,[contracts._physical(i,ledger,CUT) for i in ledger['items']]))
    row=compose(*sources)
    row['financial_sources']=[{'acts':[{'number':'1','date':'2026-02-01','amount':300.}]}]
    found=fact.acts(row);resolved=dates.resolve(found,[],CUT)
    assert not resolved['acts']
    evidence,=resolved['act_dates']
    assert evidence['ks6_amount'] is None and evidence['act_amount']==300.
    assert not evidence['warnings'] and len(evidence['ks6_source_amounts'])==2
    assert len(resolved['unread'])>=3


def test_same_event_conflict_is_unknown_in_diagnostic_and_cash_together():
    edition,row=case()
    duplicate=copy.deepcopy(row['physical_items'][0]['periods'][0])
    duplicate['amount']=301.
    row['physical_items'][0]['periods'].append(duplicate)
    found,_,actual,_=calculate(edition,row)
    assert found['period_amounts']['КС-2 № 1'] is None
    assert actual['statement_components']['cash']['source']['total'] is None
