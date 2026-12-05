"""A ruled total has a caption and a numeric dedicated total-cost cell."""
import copy
import pytest
import developaid_contract_documents as documents
import developaid_contract_files as files
from tests.test_contract_documents_are_read_from_their_tables import estimate_pdf, pymupdf


def footer(column=8,label='ВСЕГО',amount='53 150,00'):
    row=['']*10;row[column]=label;row[9]=amount
    return tuple(row)


@pytest.mark.parametrize('column',[7,8])
def test_right_aligned_total_is_checked_against_positions(column):
    estimate,=documents.read(estimate_pdf(second=[footer(column)]))['estimates']
    total,=estimate['totals']
    assert total['kind']=='overall' and total['amount']==53150 and total['checked']is True
    assert estimate['reader_version']==documents.ESTIMATE_READER_VERSION
    assert not any('нет общего итога' in w.lower()for w in estimate['warnings'])


@pytest.mark.parametrize('change',['wrong_amount','no_amount','note','position','price'])
def test_cost_column_text_cannot_supply_a_false_checked_overall_total(change):
    row=list(footer())
    if change=='wrong_amount':row[9]='54 150,00'
    elif change=='no_amount':row[9]='не прочитано'
    elif change=='note':row[8]='Примечание: ВСЕГО'
    elif change=='position':row[:4]=['1.9','Монтаж','шт','2']
    else:row[4]='1 000,00'
    estimate,=documents.read(estimate_pdf(second=[tuple(row)]))['estimates']
    assert not any(t['kind']=='overall' and t['checked']is True for t in estimate['totals'])


@pytest.mark.parametrize('printed',['3OO,00',''])
def test_unread_or_empty_right_total_retains_the_caption_and_unknown_reason(printed):
    estimate,=documents.read(estimate_pdf(second=[footer(amount=printed)]))['estimates']
    total,=estimate['totals']
    assert total['label']=='ВСЕГО' and total['amount']is None and total['checked']is False
    assert total['reason'] and (not printed or printed in total['reason'])


def test_explicit_numeric_zero_total_is_not_confused_with_unknown():
    position=('1.1','Учебная операция','шт','2','0,00','0,00','0,00','0,00','0,00','0,00')
    estimate,=documents.read(estimate_pdf(first=[position],second=[footer(amount='0,00')]))['estimates']
    total,=estimate['totals']
    assert total['amount']==0 and total['checked']is True and not total['reason']


@pytest.mark.parametrize('checked',[False,True])
def test_future_estimate_reader_is_refused_before_using_or_rewriting_metadata(tmp_path,checked):
    import hashlib
    raw=estimate_pdf(second=[footer()]);sha=hashlib.sha256(raw).hexdigest()
    record=files._record(sha,'synthetic-rds.pdf',raw,'2026-01-01T00:00:00Z')
    for estimate in record['estimates']:
        estimate['reader_version']=documents.ESTIMATE_READER_VERSION+1
        if not checked:estimate['totals']=[]
    folder=tmp_path/('c'*64);folder.mkdir();path=folder/(sha+'.json')
    files._json(path,record);(folder/(sha+'.pdf')).write_bytes(raw);before=path.read_bytes()
    with pytest.raises(files.ContractFilesProblem,match='новее установленной'):
        files._current(folder,sha)
    assert path.read_bytes()==before


from tests.test_contract_logical_ownership import pair, PROJECT, CUT  # noqa:E402,F401


@pytest.mark.parametrize('origin',[17,18])
def test_estimate_only_refresh_keeps_native_price_approval_and_reader_witness(pair,monkeypatch,origin):
    import developaid_contract_identity as identity
    import developaid_contract_identity_store as journal
    import developaid_contract_price_provenance as provenance
    import developaid_monitor_contracts as contracts
    from tests.test_contract_source_correction import confirm
    from tests.test_contract_price_follows_its_agreements import _pdf

    price=pymupdf.open(stream=_pdf('Договор подряда № SOURCE-B от 01.01.2026',
        '3.1. Цена Договора составляет 2 000 рублей с НДС.'),filetype='pdf')
    estimate=pymupdf.open(stream=estimate_pdf(second=[footer()],title=(
        'к Договору подряда № SOURCE-B от 01.01.2026','Расчёт договорной стоимости')),filetype='pdf')
    price.insert_pdf(estimate);raw=price.tobytes()
    monkeypatch.setattr(documents,'READER_VERSION',origin)
    row=next(row for row in pair['before']['rows']if row['id']==pair['new'])
    sha=files.store(PROJECT,row,'synthetic-price-and-estimate.pdf',raw)['sha256']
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
        item.pop('reader_version');item['totals']=[]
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
    assert len(calls)==1 and calls[0]==raw
    assert fresh['estimates'][0]['totals'][0]['checked']is True
    assert identity.document_evidence(fresh,sha)==evidence
    assert {k:v for k,v in fresh.items()if k!='estimates'}=={k:v for k,v in old.items()if k!='estimates'}
    assert journal.load(PROJECT)==before
