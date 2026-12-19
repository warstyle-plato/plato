"""Benign generated source comments, bounded views and all old scan audits."""
import copy
import hashlib
import io
import json
import time

import pytest
from openpyxl import Workbook,load_workbook

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_evidence_catalogue as evidence
import developaid_contract_scan_quote_export as exports
import developaid_contract_scan_rds_review as pending_review
import developaid_contract_scan_table_review as table_review
import developaid_contract_scan_table_observations as tables
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_quotes as quotes
import developaid_contract_comparison_export as rds
from tests.test_contract_scan_body_cache import legacy_fixture
from tests.test_scan_caption_guide_unit_candidate import owned,reseal_words
from tests.test_contract_scan_rds_review import owned_record
from tests.test_scan_document_continuation import document


def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':')).encode()


def source_meta(record):
    result={'documents':[record]}
    result[pending_review.KEY]=pending_review.prepare(result['documents'])
    assert result[pending_review.KEY]['sources'][0]['component'] is not None
    context=pending_review.visible(result)
    return {pending_review.KEY:pending_review._commit(context),'_scan_rds_pending_context':context,
            'scan_source_quotes':quotes.visible_previews(result),
            'scan_table_observations':tables.visible_previews(result)}


def book_for(meta):
    book=Workbook();book.remove(book.active)
    exports.append_scan_review_sheets(book,meta,meta['scan_source_quotes'],text=rds._text,problem=rds.ExportProblem)
    return book


def physical_text(book):
    return sum((len(cell.value) if isinstance(cell.value,str) else 0)+
        (len(cell.comment.text) if cell.comment else 0)
        for sheet in book for row in sheet for cell in row)


def crowded_word_record():
    # Benign overlapping OWN words create a large audit but a short, explicitly
    # unordered visible line. No document/image/model or native reader is used.
    word,geometry=owned(guide=None)
    word['provenance']['source_sha256']='f'*64;geometry['page']['source_sha256']='f'*64
    template=next(w for w in word['words'] if w['text']=='=1+1')
    for index in range(240):
        value=copy.deepcopy(template);value['text']='OWNED';value['ocr_identity'][-1]=index+2
        word['words'].append(value)
    reseal_words(word)
    marker={'reader_version':cache.VERSION,'financial_adoption':False,'header_approval':False,
            'source_sha256':'f'*64,'total_pages':1}
    return {'sha256':'f'*64,'pages':1,'scan':{},'filename':'OWNED.pdf',
            **cache.component(marker,cache.pack([(word,candidate.construct(word,geometry))]))}


def continuation_record(page=1):
    legacy=document(page=page)
    marker={'reader_version':cache.VERSION,'financial_adoption':False,'header_approval':False,
        'source_sha256':legacy['sha256'],'total_pages':legacy['pages']}
    record={key:legacy[key] for key in ('sha256','pages','scan','filename')}
    record.update(cache.component(marker,cache.pack(list(zip(
        legacy['scan_source_quotes'],legacy['scan_table_observations'])))))
    return record


@pytest.mark.parametrize('page',[1,2])
def test_two_page_basis_keeps_native_json_order_and_all_old_comments_verbatim(page):
    meta=source_meta(continuation_record(page));before=copy.deepcopy(meta);book=book_for(meta)
    reader=evidence.CommentReader(book);row=4;ordered=[]
    for item in meta['scan_table_observations']:
        notes=evidence.TableNotes(item['source']['sha256'],item['proposal'],item.get('continuation'))
        sheet=book[table_review.TITLE]
        first=sheet.cell(row,1).comment
        if notes.basis():
            assert reader.resolve(first.text)==notes.basis()
            if item.get('continuation'):
                ref=json.loads(first.text);assert ref[5] is not None
                ordered.append(first.text)
        for index,source_row in enumerate(item['proposal']['rows']):
            for column,role in enumerate(table_review.ROLES,4):
                assert reader.resolve(sheet.cell(row+index,column).comment.text)==notes.field(index,role)
        row+=len(item['proposal']['rows'])
    assert len(ordered)==1 and meta==before
    assert physical_text(book)==book._developaid_scan_review_text_chars<=quotes.MAX_TEXT
    rows=list(book[evidence.TITLE].values)[2:]
    source=json.loads(''.join(row[2] for row in rows if row[5]=='source'))
    assert canonical(source)==canonical({'proposal':meta['_scan_rds_pending_context']['bundle']['sources'][0],
        'record':meta['_scan_rds_pending_context']['records'][0]})
    assert {row[5] for row in rows}=={'source','json_order'}
    raw=io.BytesIO();book.save(raw);loaded=load_workbook(io.BytesIO(raw.getvalue()))
    reopened=evidence.CommentReader(loaded)
    for title in (exports.TITLE,table_review.TITLE):
        for source_row in book[title]:
            for cell in source_row:
                current=loaded[title][cell.coordinate]
                assert (current.value,current.data_type)==(cell.value,cell.data_type)
                if cell.comment:assert reopened.resolve(current.comment.text)==reader.resolve(cell.comment.text)


def test_order_recipe_preserves_only_key_order_without_changing_typed_values_or_spelling():
    expected={'я':{'second':-0.0,'first':True},'a':[{'z':None,'value':'=1+1','b':0.0},False,0,2**60]}
    original=json.dumps(expected,ensure_ascii=False,allow_nan=False)
    stored=json.loads(canonical(expected));budget=cache._Budget()
    recipe=evidence._capture_order(expected,budget)
    restored=evidence._restore_order(stored,recipe,budget)
    assert json.dumps(restored,ensure_ascii=False,allow_nan=False)==original
    assert canonical(restored)==canonical(expected) and restored['я']['second'].hex()==(-0.0).hex()
    assert set(recipe)=={'schema','key_sets','objects'}
    assert '=1+1' not in canonical(recipe).decode() and str(2**60) not in canonical(recipe).decode()
    with pytest.raises(cache.CacheProblem):evidence._capture_order(expected,cache._Budget(max_work=1))


@pytest.mark.parametrize('change',['missing','bool_index','duplicate_keys','different_members','extra_object'])
def test_order_recipe_incomplete_or_invalid_members_refuse(change):
    value={'z':{'b':1,'a':None},'a':False};recipe=evidence._capture_order(value,cache._Budget())
    if change=='missing':recipe['objects'].pop()
    elif change=='bool_index':recipe['objects'][0]=False
    elif change=='duplicate_keys':recipe['key_sets'][0].append(recipe['key_sets'][0][0])
    elif change=='different_members':recipe['key_sets'][0][0]='OWNED different key'
    else:recipe['objects'].append(0)
    with pytest.raises(ValueError):evidence._restore_order(value,recipe,cache._Budget())


def test_prior_v2_plain_source_refs_remain_offline_readable():
    book=book_for(source_meta(owned_record()));book[evidence.TITLE].cell(1,2).value=evidence.LEGACY_SCHEMA
    expected=[]
    for title in (exports.TITLE,table_review.TITLE):
        for row in book[title]:
            for cell in row:
                if cell.comment:
                    ref=json.loads(cell.comment.text);assert ref[-1] is None
                    ref[0]=evidence.LEGACY_COMMENT_SCHEMA
                    cell.comment.text=json.dumps(ref[:-1],ensure_ascii=False,separators=(',',':'))
                    expected.append(cell.comment.text)
    reader=evidence.CommentReader(book)
    assert all(isinstance(reader.resolve(note),str) for note in expected)


def test_complete_one_catalogue_and_all_word_table_comments_resolve_verbatim():
    meta=source_meta(owned_record());before=copy.deepcopy(meta);book=book_for(meta)
    assert book.sheetnames[-1]==evidence.TITLE and book.sheetnames.count(evidence.TITLE)==1
    assert physical_text(book)==book._developaid_scan_review_text_chars<=quotes.MAX_TEXT
    reader=evidence.CommentReader(book)
    for observation in meta['scan_source_quotes']:
        note=evidence.WordNotes(observation['quote']);sheet=book[exports.TITLE]
        assert reader.resolve(sheet.cell(5,1).comment.text)==note.source()
        for i in range(len(observation['quote']['lines'])):
            assert reader.resolve(sheet.cell(5+i,3).comment.text)==note.line(i)
    for item in meta['scan_table_observations']:
        note=evidence.TableNotes(item['source']['sha256'],item['proposal'],item.get('continuation'))
        sheet=book[table_review.TITLE]
        assert reader.resolve(sheet.cell(4,1).comment.text)==note.basis()
        for index,row in enumerate(item['proposal']['rows']):
            for column,role in enumerate(table_review.ROLES,4):
                assert reader.resolve(sheet.cell(4+index,column).comment.text)==note.field(index,role)
    assert meta==before
    raw=io.BytesIO();book.save(raw);loaded=load_workbook(io.BytesIO(raw.getvalue()))
    reopened=evidence.CommentReader(loaded)
    for title in (exports.TITLE,table_review.TITLE):
        for row in book[title]:
            for cell in row:
                assert loaded[title][cell.coordinate].value==cell.value
                if cell.comment:
                    assert reopened.resolve(loaded[title][cell.coordinate].comment.text)==reader.resolve(cell.comment.text)
    assert all(cell.data_type=='s' and len(cell.value)<=32767
        for sheet in book for row in sheet for cell in row if cell.value is not None)


def test_plain_oversized_metadata_is_exact_typed_chunked_literal_and_deduplicated():
    book=Workbook();sheet=book.active
    value={'label_path_catalogue':{'schema':'OWNED-page-basis','source_sha256':'a'*64,
        'label_paths':[{'raw_quote':'я\n"'*12000,'literal':'=1+1'}]},
        'continuation':{'state':'unknown','reason':'OWNED_unresolved','rows':[]},
        'types':[None,False,0,0.0,-0.0,2**60]}
    note=json.dumps(value,ensure_ascii=False,allow_nan=False)
    for row in (1,2):evidence.write(book,sheet,row,1,'=1+1',note=note,text=rds._text,problem=rds.ExportProblem)
    assert sheet.cell(1,1).data_type=='s' and sheet.cell(1,1).value=='=1+1'
    ref=json.loads(sheet.cell(1,1).comment.text);assert ref==json.loads(sheet.cell(2,1).comment.text)
    assert book[evidence.TITLE].max_row<2*(len(note)//evidence.CHUNK_CHARS+4)
    reader=evidence.CommentReader(book);actual=reader.resolve(sheet.cell(1,1).comment.text)
    assert actual==note and canonical(json.loads(actual))==canonical(value)
    assert json.loads(actual)['types'][4].hex()==(-0.0).hex()
    assert physical_text(book)==book._developaid_scan_review_text_chars


def test_large_real_equation_audit_reuses_complete_owned_source_without_duplicate_payload():
    meta=source_meta(crowded_word_record());book=book_for(meta)
    word=meta['scan_source_quotes'][0]['quote'];notes=evidence.WordNotes(word)
    index=max(range(len(word['lines'])),key=lambda i:len(notes.line(i)))
    original=notes.line(index);assert len(original)>32767
    with pytest.raises(rds.ExportProblem):rds._text(original)
    cell=book[exports.TITLE].cell(5+index,3)
    ref=json.loads(cell.comment.text)
    assert ref[0]==evidence.COMMENT_SCHEMA and type(ref[1])is int
    assert len(cell.value)<32767 and cell.data_type=='s'
    reader=evidence.CommentReader(book)
    assert reader.resolve(cell.comment.text)==original
    assert len(book[evidence.TITLE].cell(3,3).value)<=30000
    assert physical_text(book)==book._developaid_scan_review_text_chars<=quotes.MAX_TEXT
    # One real proposal/record payload, not a second copy of this audit JSON.
    assert {row[5] for row in list(book[evidence.TITLE].values)[2:]}=={'source'}


def test_shared_text_cap_counts_catalogue_chunks_headers_refs_and_old_new_sheets(monkeypatch):
    meta=source_meta(owned_record());book=book_for(meta);used=physical_text(book)
    monkeypatch.setattr(quotes,'MAX_TEXT',used)
    exact=book_for(meta);assert physical_text(exact)==used
    monkeypatch.setattr(quotes,'MAX_TEXT',used-1)
    with pytest.raises(rds.ExportProblem):book_for(meta)


@pytest.mark.parametrize('change',['chunk','entry','selector','value_sha','missing'])
def test_unresolvable_or_mismatched_catalogue_refs_refuse(change):
    book=book_for(source_meta(owned_record()));note=book[exports.TITLE].cell(5,3).comment.text
    ref=json.loads(note)
    if change=='chunk':book[evidence.TITLE].cell(3,3).value+='OWNED'
    elif change=='entry':ref[1]=999
    elif change=='selector':ref[3]=[1,0,-1]
    elif change=='value_sha':ref[4]='0'*64
    else:book.remove(book[evidence.TITLE])
    with pytest.raises((ValueError,KeyError)):
        evidence.CommentReader(book).resolve(json.dumps(ref))


def test_no_foreign_source_fallback_or_catalogue_preimage_replacement():
    meta=source_meta(owned_record());book=book_for(meta)
    observation=copy.deepcopy(meta['scan_source_quotes'][0]);observation['source']['sha256']='0'*64
    with pytest.raises(rds.ExportProblem):evidence.attach_word(book,observation['source'],observation['quote'])
    changed=copy.deepcopy(meta['_scan_rds_pending_context']);changed['records'][0]['pages']=2
    with pytest.raises(rds.ExportProblem):
        evidence.prepare_sources(book,changed,encoder=pending_review._raw,text=rds._text,
            problem=rds.ExportProblem,notice=pending_review.NOTICE)


def test_decoder_reuses_one_private_context_and_never_restarts_spent_budget():
    book=book_for(source_meta(owned_record()));reader=evidence.CommentReader(book)
    notes=[cell.comment.text for title in (exports.TITLE,table_review.TITLE)
           for row in book[title] for cell in row if cell.comment]
    for note in notes:reader.resolve(note)
    assert len(reader.decoder.iterators)==1
    assert len(reader.decoder.pages)==1 and len(reader.decoder.word_notes)==len(reader.decoder.table_notes)==1
    used=reader.decoder.budget.used
    reader.decoder.budget.limit=used
    with pytest.raises(cache.CacheProblem):reader.resolve(notes[0])
    assert reader.decoder.budget.used>used


@pytest.mark.parametrize('bad',['type','expired','overspent','bool','wide_limit','nonfinite'])
def test_shared_native_budget_invalid_states_refuse_before_graph_work(bad):
    work=cache._Budget()
    if bad=='type':work=object()
    elif bad=='expired':work.deadline=time.monotonic()-1
    elif bad=='overspent':work.used=work.limit+1
    elif bad=='bool':work.used=False
    elif bad=='wide_limit':work.limit=cache.MAX_WORK+1
    else:work.deadline=float('inf')
    with pytest.raises(cache.CacheProblem,match='shared_budget'):cache.Reader(legacy_fixture(),_budget=work)


def test_shared_budget_only_narrows_and_default_legacy_results_and_work_are_equal():
    value=legacy_fixture();default=cache.Reader(value);explicit=cache.Reader(value,_budget=None)
    work=cache._Budget();shared=cache.Reader(value,_budget=work)
    assert default.budget.used==explicit.budget.used==shared.budget.used
    for page in default.pages:
        for kind in ('word','table'):
            assert canonical(default.view(page,kind))==canonical(explicit.view(page,kind))==canonical(shared.view(page,kind))
            assert default.budget.used==explicit.budget.used==shared.budget.used
    prior=work.used;until=work.deadline
    cache.Reader(value,_budget=work,deadline=until-1,max_work=work.limit-1)
    assert work.used>prior and work.deadline==until-1 and work.limit==cache.MAX_WORK-1
    with pytest.raises(cache.CacheProblem):cache.Reader(value,_budget=work,max_work=work.used-1)


def test_unavailable_rds_still_authenticates_table_continuation():
    meta=source_meta(continuation_record())
    context=meta['_scan_rds_pending_context']
    bundle=context['bundle']
    bundle['sources'][0].update(component=None,unavailable_reason='scan_rds_review_unavailable')
    bundle['state']='unavailable'
    meta[pending_review.KEY]=pending_review._commit(context)
    item=meta['scan_table_observations'][1]
    expected=evidence.TableNotes(item['source']['sha256'],item['proposal'],item['continuation'])
    book=book_for(meta)
    row=4+len(meta['scan_table_observations'][0]['proposal']['rows'])
    assert evidence.CommentReader(book).resolve(book[table_review.TITLE].cell(row,1).comment.text)==expected.basis()
    item['continuation']['reason']='altered'
    with pytest.raises(rds.ExportProblem):
        book_for(meta)
