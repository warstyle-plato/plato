"""Lossless typed evidence views and pre-expansion resource counterexamples."""
import copy
import hashlib
import json
from pathlib import Path
import time

import pytest

import developaid_contract_scan_body_cache as cache


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':')).encode()


def seal(value):
    value['content_sha256']=hashlib.sha256(canonical({k:v for k,v in value.items()
                                                   if k!='content_sha256'})).hexdigest()
    return value


def word(page=0, **extra):
    return {'provenance':{'source_sha256':'a'*64,'local_page_zero_based':page},
            'words':[{'id':f'p:{page}:w:1','text':'=literal','box':[1,2,3,4],
                      'ocr_identity':[1,2,3,4,5],'confidence':0.0,'input_issue':None}],**extra}


def table(page=0):
    return {'source_sha256':'a'*64,'local_page_zero_based':page,
            'fields':{'zero':0,'unknown':None,'false':False,'decimal':0.0,
                      'negative_zero':-0.0,'large_int':2**60,'literal':'0,00'}}


def legacy_fixture():
    # Frozen synthetic output of the prior string-tag codec, independent of
    # the current producer. No retained business/source documents are fixtures.
    return json.loads((Path(__file__).parent/'fixtures/contract_scan_body_legacy_owned.json').read_text())


def test_legacy_string_tag_fixture_keeps_its_literal_typed_views():
    value=legacy_fixture();assert 'node_encoding' not in value
    reader=cache.Reader(value);page=reader.pages[0]
    assert canonical(reader.view(page,'word'))==canonical(word())
    assert canonical(reader.view(page,'table'))==canonical(table())


def test_round_trip_keeps_every_type_unknown_literal_order_and_shared_source_object():
    values=[(word(),table()),(word(1),None)]
    encoded=cache.pack(values);reader=cache.Reader(encoded)
    assert len(reader.pages)==2 and len(canonical(encoded))<cache.MAX_BYTES
    for desc,(w,t) in zip(reader.pages,values):
        assert canonical(reader.view(desc,'word'))==canonical(w)
        assert canonical(reader.view(desc,'table'))==canonical(t)
    fields=reader.view(reader.pages[0],'table')['fields']
    assert type(fields['zero']) is int and type(fields['false']) is bool
    assert type(fields['decimal']) is float and fields['negative_zero'].hex()==(-0.0).hex()


def test_identical_typed_literals_are_json_encoded_once_but_replayed_into_every_view(monkeypatch):
    literal='OWNED repeated scalar / newline\n and юникод '*10
    copies=[literal.encode().decode() for _ in range(100)]
    assert len({id(value) for value in copies})==100
    values=[(word(extra=copies),table())]
    original=cache.json.dumps;encoded_literals=[]
    def observed(value,*args,**kwargs):
        if type(value) is str and value==literal:encoded_literals.append(value)
        return original(value,*args,**kwargs)
    with monkeypatch.context() as patches:
        patches.setattr(cache.json,'dumps',observed)
        encoded=cache.pack(values)
    assert len(encoded_literals)==1
    reader=cache.Reader(encoded)
    assert canonical(reader.view(reader.pages[0],'word'))==canonical(values[0][0])
    assert canonical(reader.view(reader.pages[0],'table'))==canonical(values[0][1])


def test_page_scoped_views_can_fit_without_expanding_a_large_whole_body():
    text='x'*600_000
    values=[(word(0,source_text=text),None),(word(1,source_text=text),None)]
    assert sum(len(canonical(w)) for w,_ in values)>cache.MAX_BYTES
    encoded=cache.pack(values);assert len(canonical(encoded))<cache.MAX_BYTES
    reader=cache.Reader(encoded)
    assert all(reader.view(desc,'word')['source_text']==text for desc in reader.pages)


def test_validated_graph_is_independent_of_later_input_and_returned_descriptor_mutation():
    encoded=cache.pack([(word(),table())]);before=copy.deepcopy(encoded)
    reader=cache.Reader(encoded);desc=reader.pages[0]
    encoded['nodes'].clear();desc['word']=False
    assert reader.view(reader.pages[0],'word')==word()
    with pytest.raises(cache.CacheProblem):reader.view(desc,'word')
    assert before['nodes']


@pytest.mark.parametrize('bad',['bool_ref','self_ref','negative_ref','outside_ref','scalar_type',
                              'root_bool','view_digest','orphan','unused_keys','key_alias','unknown_tag'])
def test_resealed_graph_cannot_weaken_references_types_or_view_commitments(bad):
    value=legacy_fixture()
    array=next(node for node in value['nodes'] if node[0]=='a' and node[1])
    if bad=='bool_ref':array[1][0]=True
    elif bad=='self_ref':array[1][0]=value['nodes'].index(array)
    elif bad=='negative_ref':array[1][0]=-1
    elif bad=='outside_ref':array[1][0]=len(value['nodes'])
    elif bad=='scalar_type':next(n for n in value['nodes'] if n[0]=='i')[1]=True
    elif bad=='root_bool':value['pages'][0]['word']=True
    elif bad=='view_digest':value['pages'][0]['word_sha256']='f'*64
    elif bad=='orphan':value['nodes'].append(['s','unreferenced'])
    elif bad=='unused_keys':value['key_sets'].append(['unused'])
    elif bad=='key_alias':value['key_sets'][0].append(value['key_sets'][0][0])
    else:array[0]='future'
    seal(value)
    with pytest.raises(cache.CacheProblem):
        reader=cache.Reader(value);reader.view(reader.pages[0],'word')


@pytest.mark.parametrize('bad',['bool_ref','self_ref','negative_ref','outside_ref','bool_tag',
                              'positive_tag','encoding','root_bool','view_digest','orphan','mixed_legacy'])
def test_explicit_native_scalar_format_never_guesses_or_weakens_reference_checks(bad):
    value=cache.pack([(word(),table())]);assert value['node_encoding']==cache.NODE_ENCODING
    array=next(node for node in value['nodes'] if type(node) is list and node[0]==0 and len(node)>1)
    if bad=='bool_ref':array[1]=True
    elif bad=='self_ref':array[1]=value['nodes'].index(array)
    elif bad=='negative_ref':array[1]=-1
    elif bad=='outside_ref':array[1]=len(value['nodes'])
    elif bad=='bool_tag':array[0]=False
    elif bad=='positive_tag':array[0]=1
    elif bad=='encoding':value['node_encoding']='future'
    elif bad=='root_bool':value['pages'][0]['word']=True
    elif bad=='view_digest':value['pages'][0]['word_sha256']='f'*64
    elif bad=='orphan':value['nodes'].append('unreferenced')
    else:value['nodes'][0]=['s','legacy tag is forbidden in a compact graph']
    seal(value)
    with pytest.raises(cache.CacheProblem):
        reader=cache.Reader(value);reader.view(reader.pages[0],'word')


@pytest.mark.parametrize('kind',['bytes','nodes','depth'])
def test_small_graphs_cannot_authorize_excessive_expansion(kind):
    if kind=='bytes':nodes=[['s','x'*400_000],['a',[0,0,0]]]
    else:
        nodes=[['s','x']]
        for i in range(34 if kind=='depth' else 17):
            nodes.append(['a',[i] if kind=='depth' else [i,i]])
    nodes.append(['o',0,[len(nodes)-1]])
    value=seal({'schema':cache.SCHEMA,'key_sets':[['source']], 'nodes':nodes,
        'pages':[{'page':0,'word':len(nodes)-1,'word_sha256':'b'*64,'table':None,'table_sha256':None}]})
    with pytest.raises(cache.CacheProblem,match='expansion_limit'):cache.Reader(value)


@pytest.mark.parametrize('kind',['wrong_source','wrong_page','duplicate_page','bool_page'])
def test_packing_refuses_foreign_or_ambiguous_page_bindings(kind):
    w,t=word(),table()
    if kind=='wrong_source':t['source_sha256']='f'*64
    elif kind=='wrong_page':t['local_page_zero_based']=1
    elif kind=='bool_page':w['provenance']['local_page_zero_based']=False
    pairs=[(w,t)] if kind!='duplicate_page' else [(w,t),(w,None)]
    with pytest.raises(cache.CacheProblem):cache.pack(pairs)


def test_preflight_refuses_arbitrary_page_iterators_before_fetching_any_source():
    def forbidden():raise AssertionError('The codec fetched a source');yield None
    with pytest.raises(cache.CacheProblem,match='page_limit'):cache.pack(forbidden())
    with pytest.raises(cache.CacheProblem,match='page_limit'):cache.pack([(word(),None)]*4)


def test_limits_only_shrink_and_expiry_refuses_without_returning_a_partial_cache():
    with pytest.raises(cache.CacheProblem,match='resource_limit'):cache.pack([(word(),table())],max_work=1)
    with pytest.raises(cache.CacheProblem,match='resource_limit'):
        cache.pack([(word(),table())],deadline=time.monotonic()-1)
    with pytest.raises(cache.CacheProblem,match='work_limit'):
        cache.pack([(word(),table())],max_work=cache.MAX_WORK+1)


def test_new_record_is_explicit_and_never_uses_an_old_body_marker_or_removed_source():
    encoded=cache.pack([(word(),table())])
    marker={'reader_version':cache.VERSION,'financial_adoption':False,'header_approval':False,
            'source_sha256':'a'*64,'total_pages':2}
    component=cache.component(marker,encoded)
    record={'sha256':'a'*64,'pages':2,'scan':{},**component}
    assert list(cache.page_views(record))==[(word(),table())]
    assert list(cache.page_views(record,tables=False))==[(word(),None)]
    for bad in ['old_version','removed','wrong_source','duplicate_raw']:
        other=copy.deepcopy(record)
        if bad=='old_version':other['scan_body']['reader_version']=5
        elif bad=='removed':other['removed_at']='2026-01-01'
        elif bad=='wrong_source':other['sha256']='f'*64
        else:other['scan_source_quotes']=[word()]
        with pytest.raises(cache.CacheProblem):list(cache.page_views(other))


def test_encoder_refuses_a_key_set_before_returning_a_graph_the_reader_cannot_accept():
    with pytest.raises(cache.CacheProblem,match='keys'):
        cache.pack([(word(extra={str(i):i for i in range(81)}),None)])


def unavailable_marker():
    return {'reader_version':cache.VERSION,'source_sha256':'a'*64,'total_pages':2,
            'financial_adoption':False,'header_approval':False,'state':'unavailable',
            'observed_pages':[],'coverage_complete':False,'word_coverage_complete':False,
            'errors':['provider_unavailable']}


def test_unavailable_terminal_has_no_fake_word_and_keeps_source_identity():
    marker=unavailable_marker();stored=cache.component(marker,None)
    record={'sha256':'a'*64,'pages':2,'scan':{},**stored}
    assert list(cache.page_views(record))==[]
    assert stored['scan_body']['body_cache'] is None
    assert marker==unavailable_marker()
    record['sha256']='f'*64
    with pytest.raises(cache.CacheProblem,match='record'):list(cache.page_views(record))


@pytest.mark.parametrize('bad',['partial','observed','coverage','word_coverage','empty_reason','false_reason'])
def test_none_cache_cannot_hide_partial_or_claimed_complete_evidence(bad):
    marker=unavailable_marker()
    if bad=='partial':marker['state']='partial'
    elif bad=='observed':marker['observed_pages']=[0]
    elif bad=='coverage':marker['coverage_complete']=True
    elif bad=='word_coverage':marker['word_coverage_complete']=True
    elif bad=='empty_reason':marker['errors']=[]
    else:marker['errors']=[False]
    with pytest.raises(cache.CacheProblem,match='empty_state'):cache.component(marker,None)
