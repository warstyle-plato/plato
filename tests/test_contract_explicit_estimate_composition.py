"""Independent annexes are one plan only when the contract explicitly says so."""
import copy
import itertools
import textwrap

import pytest

import developaid_contract_estimate_composition as composition
import developaid_contract_files as files
import developaid_contract_plan as plan
import developaid_contract_fact as fact
import developaid_contract_rds as rds
import developaid_contract_price as price

CUT='2026-11-14'
CONTRACT={'number':'COMPOSITION-8','date':'2026-01-01'}
AGREEMENT={'number':'2','date':'2026-11-01'}


def text(values=(100,200,300), total=600):
    parts='; '.join(f'стоимости работ согласно Расчету договорной стоимости № {i} '
        f'(Приложение № 1.{i} к Договору) в размере {amount} рублей с НДС'
        for i,amount in enumerate(values,1))
    return f'«3.1. Цена Договора составляет {total} рублей с НДС, и складывается из: - {parts}».'


def records():
    declaration={'sha256':'d'*64,'title':'Учебное соглашение','uploaded_at':'2026-11-01T10:00:00Z',
        'filename':'declaration.pdf','contract':CONTRACT,'agreement':AGREEMENT,'estimates':[],
        'schedule':None,'terms':{},'price':price.read([text()]),'estimate_composition':composition.read([text()])}
    result=[declaration]
    schedule={'sha256':'e'*64,'title':'Учебный график','uploaded_at':'2026-11-01T11:00:00Z',
        'contract':CONTRACT,'agreement':AGREEMENT,'estimates':[],'terms':{},'price':{},
        'schedule':{'lines':[{'code':f'{i}.1','name':f'Монтаж учебный {i}','start':'2026-11-01',
            'finish':'2026-11-30','page':1,'parent':None}for i in range(1,4)]}}
    result.append(schedule)
    for i,amount in enumerate((100,200,300),1):
        result.append({'sha256':str(i)*64,'title':f'РДС приложение 1.{i}',
            'filename':f'annex-{i}.pdf','uploaded_at':f'2026-11-01T1{i+1}:00:00Z',
            'contract':CONTRACT,'agreement':AGREEMENT,'schedule':None,'terms':{},'price':{},
            'estimates':[{'annex':f'1.{i}','scope':'full','edition':AGREEMENT,'structure':[],
                'positions':[{'number':f'{i}.1.1','name':f'Монтаж учебный {i}','unit':'шт','quantity':10,
                    'group':{'number':f'{i}.1','name':f'Монтаж учебный {i}'},'section':f'Раздел {i}',
                    'page':1,'amount':{'total':amount,'work':amount,'material':0}}],
                'totals':[{'kind':'overall','checked':True,'label':'Всего с НДС','amount':amount}]}]})
    return result


def listing(source,found=None):
    source=copy.deepcopy(source)
    source.sort(key=lambda r:(files._edition(r),r.get('uploaded_at',''),r['sha256']))
    for record,_,estimate,schedule in files._in_force(source):
        estimate['links']={**files._proposal(record,estimate,schedule),
                           'schedule_sha256':schedule['sha256'] if schedule else ''}
    editions=files._editions(source,{})
    planned=plan.build(editions,CUT)
    observed=fact.build(editions,planned['in_force'],found,CUT)
    listed=files._with_control({'contract_id':'c'*64,'documents':source,'plan':planned,
                               'fact':observed,'performed':{}},found,CUT)
    listed['rds_comparison']=rds.build(listed)
    return listed


def current(listed):
    return next(e for e in listed['plan']['editions']if e['in_force'])


def test_native_declaration_reads_all_named_parts_and_control_total():
    declaration,=composition.read([text()])['declarations']
    assert declaration['state']=='known' and declaration['total']==600
    assert [(p['annex'],p['amount'])for p in declaration['parts']]==[('1.1',100),('1.2',200),('1.3',300)]


def test_complete_composition_is_independent_of_upload_order_and_keeps_source_ids():
    source=records()
    for members in itertools.permutations(source[2:]):
        members=copy.deepcopy(members)
        for index,member in enumerate(members):
            member['uploaded_at']=f'2026-11-01T1{index+2}:00:00Z'
        listed=listing(source[:2]+list(members))
        entry=current(listed)
        assert entry['estimate_sha256']=='d'*64
        assert entry['estimate_composition']['state']=='known' and entry['total']==600
        rows=listed['rds_comparison']['rows']
        assert len(rows)==3 and [r['source_sha256']for r in rows]==[str(i)*64 for i in range(1,4)]
        assert [(r['estimate'],r['index'])for r in rows]==[(0,0),(1,0),(2,0)]
        assert all(r['fact_quantity']is None for r in rows)


@pytest.mark.parametrize('which',[2,3,4])
def test_missing_part_never_selects_the_remaining_partial_document(which):
    source=records();source.pop(which)
    listed=listing(source);entry=current(listed)
    assert entry['estimate_composition']['state']=='unknown'
    assert entry['total']is None and entry['planned']is None
    assert not listed['rds_comparison']['available'] and listed['fact']['total']is None


@pytest.mark.parametrize('change',['duplicate','unlisted','wrong_contract','wrong_date','old_edition',
    'remaining','unchecked','mismatched_total','unknown_tax','conflicting_edition'])
def test_ambiguous_or_unqualified_parts_are_not_added(change):
    source=records()
    part=source[-1]
    if change in {'duplicate','unlisted'}:
        duplicate=copy.deepcopy(part);duplicate['sha256']='f'*64
        if change=='unlisted':duplicate['estimates'][0]['annex']='1.4'
        source.insert(-1,duplicate)
    elif change=='wrong_contract':part['contract']={**CONTRACT,'number':'COMPOSITION-9'}
    elif change=='wrong_date':part['contract']={**CONTRACT,'date':'2026-01-02'}
    elif change=='old_edition':part['agreement']={'number':'1','date':'2026-10-01'}
    elif change=='remaining':part['estimates'][0]['scope']='remaining'
    elif change=='unchecked':part['estimates'][0]['totals'][0]['checked']=False
    elif change=='mismatched_total':part['estimates'][0]['totals'][0]['amount']=301
    elif change=='unknown_tax':part['estimates'][0]['totals'][0]['label']='Всего'
    else:part['estimates'][0]['edition']={'number':'3','date':'2026-11-01'}
    sources,_=composition.resolve(source)
    assert len(sources)==1
    projected=next(iter(sources.values()))
    assert projected['estimate_composition']['state']=='unknown' and not projected['estimates']
    listed=listing(source)
    assert current(listed)['estimate_composition']['state']=='unknown'
    assert not listed['rds_comparison']['available'] and current(listed)['total']is None


@pytest.mark.parametrize('content',[text(total=601),text(values=(100,200,301)),
    text().replace('Приложение № 1.3','Приложение № 1.2'),
    text().replace('300 рублей с НДС','300 рублей без НДС')])
def test_incomplete_or_conflicting_declaration_does_not_authorize_a_sum(content):
    declaration,=composition.read([content])['declarations']
    assert declaration['state']=='unknown' and declaration['reason']


def test_without_an_explicit_declaration_legacy_estimates_are_not_automatically_summed():
    source=records()[1:]
    listed=listing(source)
    assert 'estimate_composition'not in current(listed)
    assert len(listed['rds_comparison']['rows'])==1


def test_identical_annexes_of_an_earlier_edition_do_not_join_the_current_cohort():
    source=records();old=copy.deepcopy(source[-1]);old['sha256']='a'*64
    old['agreement']={'number':'1','date':'2026-10-01'}
    old['estimates'][0]['edition']=old['agreement']
    listed=listing([old]+source)
    assert current(listed)['estimate_composition']['state']=='known'
    assert len(listed['rds_comparison']['rows'])==3


def test_native_physical_observations_and_builder_sheet_keep_each_part_source():
    import developaid_contract_gpr as gpr
    from developaid_contract_physical_sheets import write_builder_template
    from openpyxl import Workbook
    source=records()
    found=fact.acts({'physical_items':[{'position':f'{i}.1.1','name':f'Монтаж учебный {i}',
        'unit':'шт','plan_quantity':10,'completed_quantity':5,'reported_completed_quantity':5,
        'source':{'file_sha256':'b'*64,'sheet':'Учебная КС6','row':i+10},
        'periods':[{'label':'КС-2 № 1','quantity':5,'amount':amount/2,'work_amount':amount/2,
            'material_amount':0,'date_start':'2026-11-01','date_end':'2026-11-10'}]}
        for i,amount in enumerate((100,200,300),1)]})
    listed=listing(source,found);table=listed['rds_comparison']
    assert listed['fact']['total']==300
    assert [r['fact_quantity']for r in table['rows']]==[5,5,5]
    assert [r['physical_audit']['estimate_sha256']for r in table['rows']]==[str(i)*64 for i in range(1,4)]
    assert [r['estimate_sha256']for r in listed['fact']['rds_positions']]==[str(i)*64 for i in range(1,4)]
    schedule=next(d['schedule']for d in source if d.get('schedule'))
    projected=gpr.position_projections(listed,table,schedule)
    assert len(projected)==3 and all(p['quantity']['fact_quantity']==5 for p in projected)
    book=Workbook();sheet=write_builder_template(book,table,schedule)
    identities=[sheet.cell(row,19).value for row in range(1,sheet.max_row+1)]
    assert [identities.count(str(i)*64)for i in range(1,4)]==[2,2,2]


from tests.test_contract_logical_ownership import pair, PROJECT  # noqa:E402,F401


@pytest.mark.parametrize('origin',[17,18])
def test_composition_only_refresh_keeps_native_price_approval_and_reader_witness(pair,monkeypatch,origin):
    import developaid_contract_documents as documents
    import developaid_contract_identity as identity
    import developaid_contract_identity_store as journal
    import developaid_contract_price_provenance as provenance
    import developaid_monitor_contracts as contracts
    from tests.test_contract_source_correction import confirm
    from tests.test_contract_price_follows_its_agreements import _pdf

    raw=_pdf('Договор подряда № SOURCE-B от 01.01.2026',*textwrap.wrap(text((500,700,800),2000),100))
    monkeypatch.setattr(documents,'READER_VERSION',origin)
    row=next(row for row in pair['before']['rows']if row['id']==pair['new'])
    sha=files.store(PROJECT,row,'synthetic-explicit-composition.pdf',raw)['sha256']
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
    old.pop('estimate_composition')
    files._json(path,old)
    before=copy.deepcopy(journal.load(PROJECT));evidence=identity.document_evidence(old,sha)
    calls=[];native=documents.read
    def observed(data, **kwargs):
        calls.append(data)
        return native(data, **kwargs)
    monkeypatch.setattr(documents,'read',observed)
    for _ in range(2):
        current_row,=contracts.build(PROJECT,CUT,include_history=False)['rows']
        assert current_row['source_correction']['fresh']and current_row['amount']==2000
    fresh=files._stored(path)
    assert len(calls)==1 and calls[0]==raw
    assert fresh['estimate_composition']['reader_version']==composition.READER_VERSION
    assert fresh['estimate_composition']['declarations'][0]['state']=='known'
    assert identity.document_evidence(fresh,sha)==evidence
    assert {k:v for k,v in fresh.items()if k!='estimate_composition'}==old
    assert journal.load(PROJECT)==before


def test_editor_uses_the_graph_of_the_declared_set_even_when_an_annex_precedes_it():
    docs = records()
    chart = docs.pop(1)
    docs.insert(3, chart)
    assert [s for _, _, _, s in files._in_force(docs)] == [chart] * 3
    # Incomplete composition and unrelated amendments cannot look forward.
    assert next(files._in_force(docs[:-1]))[-1] is None
    other = dict(chart, agreement=dict(AGREEMENT, number='3'))
    assert next(files._in_force([*docs[:3], other, docs[-1]]))[-1] is None
    duplicate = dict(chart, sha256='f' * 64)
    assert next(files._in_force([*docs, duplicate]))[-1] is None
    for guard in (dict(gpr_pending=True), dict(gpr_status='conflicting_edition'),
                  dict(withdrawal_observed='2026-11-02')):
        assert next(files._in_force([*docs[:3], dict(chart, **guard), docs[-1]]))[-1] is None
