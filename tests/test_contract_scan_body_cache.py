"""Lossless typed evidence views and pre-expansion resource counterexamples."""
import copy
import base64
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


def native_scalar_v1_fixture():
    # Independent old protocol, not whatever the current encoder selects.
    value=legacy_fixture()
    value['node_encoding']=cache.NODE_ENCODING
    value['nodes']=[[-(n[1]+1),*n[2]] if n[0]=='o' else
                    [0,*n[1]] if n[0]=='a' else n[1] for n in value['nodes']]
    return seal(value)


def test_legacy_string_tag_fixture_keeps_its_literal_typed_views():
    value=legacy_fixture();assert 'node_encoding' not in value
    reader=cache.Reader(value);page=reader.pages[0]
    assert canonical(reader.view(page,'word'))==canonical(word())
    assert canonical(reader.view(page,'table'))==canonical(table())


def test_prior_native_scalar_v1_fixture_keeps_every_literal_typed_view():
    reader=cache.Reader(native_scalar_v1_fixture());page=reader.pages[0]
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


def test_fused_view_uses_validated_tokens_without_reencoding_returned_tree(monkeypatch):
    literal={'unicode\n"ключ':['юникод',True,False,None,0,0.0,-0.0,2**60,[],{}]}
    value=word(extra=[literal,literal])
    reader=cache.Reader(cache.pack([(value,table())]))
    original=cache._json_bytes
    def only_descriptor(item,budget):
        assert set(item)=={'page','word','word_sha256','table','table_sha256'}
        return original(item,budget)
    monkeypatch.setattr(cache,'_json_bytes',only_descriptor)
    result=reader.view(reader.pages[0],'word')
    assert canonical(result)==canonical(value)
    # Equal stored subtrees still materialise separate caller-owned objects.
    result['extra'][0]['unicode\n"ключ'].append('caller edit')
    assert result['extra'][1]==literal
    assert canonical(reader.view(reader.pages[0],'word'))==canonical(value)
    assert sum(len(t) for t in reader._scalar_tokens if t is not None)+sum(
        len(t) for tokens in reader._key_tokens for t in tokens)<=cache.MAX_BYTES


@pytest.mark.parametrize('count',[0,1,2,32])
def test_fused_digest_keeps_sorted_keys_empty_containers_and_scalar_types(count):
    value=word(extra=[{'z':[-0.0,False,0,None], 'а\n"':{}, 'a':[]} for _ in range(count)])
    reader=cache.Reader(cache.pack([(value,table())]))
    assert canonical(reader.view(reader.pages[0],'word'))==canonical(value)


def test_frozen_graph_walk_matches_canonical_json_and_has_no_caller_aliases():
    value={'я\n"':[-0.0,False,None,2**60,{'empty':[],'ключ':'значение'}], 'a':{}}
    frozen,size,digest=cache._snapshot(value,cache._Budget())
    raw=canonical(value)
    assert size==len(raw) and digest==hashlib.sha256(raw).hexdigest()
    assert canonical(frozen)==raw
    value['я\n"'][-1]['empty'].append(1)
    assert canonical(frozen)==raw


@pytest.mark.parametrize('bad', ['depth','bytes','non_json','key','non_finite'])
def test_frozen_graph_walk_preserves_preflight_limits(bad):
    value=[]
    if bad=='depth':
        for _ in range(cache.MAX_DEPTH+1):value=[value]
    elif bad=='bytes':value='x'*(cache.MAX_BYTES+1)
    elif bad=='non_json':value=object()
    elif bad=='key':value={1:None}
    else:value=float('inf')
    with pytest.raises(cache.CacheProblem):cache._snapshot(value,cache._Budget())


def test_fused_reference_reachability_rejects_a_whole_disconnected_chain():
    value=legacy_fixture()
    value['nodes'].append(['s','unreachable source'])
    value['nodes'].append(['a',[len(value['nodes'])-1]])
    value['nodes'].append(['a',[len(value['nodes'])-1]])
    seal(value)
    with pytest.raises(cache.CacheProblem,match='unreferenced'):cache.Reader(value)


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
    value=native_scalar_v1_fixture();assert value['node_encoding']==cache.NODE_ENCODING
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


def test_varint_container_variant_keeps_complete_typed_views_and_shrinks_native_graph():
    values=[(word(extra=['OWNED-'+str(i) for i in range(400)]),table()),(word(1),None)]
    encoded=cache.pack(values)
    assert encoded['node_encoding']==cache.PACKED_REFS_ENCODING
    reader=cache.Reader(encoded)
    for page,(w,t) in zip(reader.pages,values):
        assert canonical(reader.view(page,'word'))==canonical(w)
        assert canonical(reader.view(page,'table'))==canonical(t)
    # Independent prior-format representation of exactly the decoded graph.
    native=copy.deepcopy(encoded)
    native['node_encoding']=cache.NODE_ENCODING
    native['nodes']=[[-(n[1]+1),*n[2]] if n[0]=='o' else
                     [0,*n[1]] if n[0]=='a' else n[1] for n in reader._nodes]
    seal(native)
    assert len(canonical(encoded))<len(canonical(native))
    old=cache.Reader(native)
    assert [canonical(old.view(p,'word')) for p in old.pages]==[
        canonical(w) for w,_ in values]
    fields=reader.view(reader.pages[0],'table')['fields']
    assert type(fields['zero']) is int and type(fields['false']) is bool
    assert type(fields['decimal']) is float and fields['negative_zero'].hex()==(-0.0).hex()


def test_small_graph_keeps_the_prior_native_scalar_encoding_without_extra_metadata():
    value=cache.pack([({'provenance':{'source_sha256':'a'*64,'local_page_zero_based':0},
                       'words':[]},None)])
    assert value['node_encoding']==cache.NODE_ENCODING
    assert all(type(n) is not list or all(type(ref) is int for ref in n)
               for n in value['nodes'])


def test_shortest_unsigned_varints_round_trip_across_reference_widths():
    refs=[0,1,127,128,16383,16384,99998]
    encoded=cache._pack_refs(refs,cache._Budget())
    assert cache._unpack_refs(encoded,99999,cache._Budget())==refs
    assert base64.b64decode(encoded)==b'\x00\x01\x7f\x80\x01\xff\x7f\x80\x80\x01\x9e\x8d\x06'


@pytest.mark.parametrize('payload',[
    b'\x80\x00', b'\x80', b'\x80\x80\x80\x00', b'\x01'])
def test_incomplete_overlong_or_non_backwards_varints_are_refused(payload):
    with pytest.raises(cache.CacheProblem):
        cache._unpack_refs(base64.b64encode(payload).decode(),1,cache._Budget())


@pytest.mark.parametrize('payload',['*','AB==','AA=','é'])
def test_base64_reference_spelling_is_exact_and_canonical(payload):
    with pytest.raises(cache.CacheProblem):
        cache._unpack_refs(payload,1,cache._Budget())


def test_packed_reference_decoder_charges_before_allocating_or_appending():
    with pytest.raises(cache.CacheProblem,match='resource_limit'):
        cache._unpack_refs('AA==',1,cache._Budget(max_work=1))
    with pytest.raises(cache.CacheProblem,match='packed_refs'):
        cache._unpack_refs('A'*(4*cache.MAX_NODES+4),1,cache._Budget())
    with pytest.raises(cache.CacheProblem,match='reference'):
        cache._unpack_refs(base64.b64encode(b'\0'*(cache.MAX_NODES+1)).decode(),
                           1,cache._Budget())


@pytest.mark.parametrize('bad',['overlong','truncated','self_ref','noncanonical_base64'])
def test_untrusted_packed_graph_is_checked_before_any_view_can_be_materialized(bad):
    value=cache.pack([(word(extra=['OWNED-'+str(i) for i in range(400)]),table())])
    index,node=next((i,n) for i,n in enumerate(value['nodes'])
                   if type(n) is list and len(n)==2 and type(n[1]) is str)
    if bad=='overlong':node[1]=base64.b64encode(b'\x80\x00').decode()
    elif bad=='truncated':node[1]=base64.b64encode(b'\x80').decode()
    elif bad=='self_ref':node[1]=cache._pack_refs([index],cache._Budget())
    else:node[1]='AB=='
    seal(value)
    with pytest.raises(cache.CacheProblem):cache.Reader(value)
