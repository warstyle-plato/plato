"""The negotiated profile restores every scalar/container without aliases."""
import copy
import json
import math
import subprocess

import pytest

import developaid_contract_wire as wire
from tests import page_blocks
from developaid_monitor_page import MONITOR_PAGE


def encoded(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False).encode()


def test_exact_roundtrip_order_scalar_types_and_independent_containers():
    value={'2':True,'1':False,'01':None,'text':'\u0000 солнце 🏗',
           'floats':[1.0,-0.0,1.23e-8,1e30],'integers':[0,-12,2**60],
           'array':[['o',1],['s',0],{}],'copy1':{'same':[{'zero':0}]},'copy2':{'same':[{'zero':0}]},
           '__proto__':{'polluted':True},'constructor':'source field','prototype':[]}
    before=copy.deepcopy(value);packed=wire.pack(value);source=copy.deepcopy(packed)
    restored=wire.unpack(json.loads(encoded(packed)))
    assert encoded(restored)==encoded(value)and restored==before and value==before and packed==source
    assert type(restored['floats'][0])is float and type(restored['integers'][0])is int
    assert math.copysign(1,restored['floats'][1])==-1
    restored['copy1']['same'][0]['zero']=5
    assert restored['copy2']['same'][0]['zero']==0
    assert list(restored)==list(value)


def js_decode(packed,value):
    # The real PAGE helper, including actual string escaping/order semantics.
    prelude='const packed='+json.dumps(packed,ensure_ascii=True)+';const original='+json.dumps(value,ensure_ascii=True)+';'
    return page_blocks.run_json(prelude,"const result=cumulativeExpandRegister(packed);console.log(JSON.stringify({same:JSON.stringify(result)===JSON.stringify(original),proto:Object.getPrototypeOf(result)===Object.prototype,own:Object.hasOwn(result,'__proto__'),polluted:({}).polluted===true,negative:Object.is(result.floats?.[1],-0)}));",page=MONITOR_PAGE)


def test_actual_page_decoder_matches_legacy_json_parse_and_keeps_prototype_fields_safe():
    value={'2':True,'1':False,'01':None,'__proto__':{'polluted':True},'constructor':'value',
           'floats':[1.0,-0.0,1.2e-8], 'objects':[{},{}],'array':['s',1],'unicode':'🧭\u0008\u2028'}
    # A JS literal '__proto__' differs from JSON.parse, so parse the original string explicitly.
    packed=wire.pack(value)
    prelude='const packed='+json.dumps(packed)+';const original=JSON.parse('+json.dumps(json.dumps(value))+');'
    out=page_blocks.run_json(prelude,"const result=cumulativeExpandRegister(packed);result.objects[0].changed=true;console.log(JSON.stringify({same:JSON.stringify({...result,objects:original.objects})===JSON.stringify(original),proto:Object.getPrototypeOf(result)===Object.prototype,own:Object.hasOwn(result,'__proto__'),polluted:({}).polluted===true,alias:!!result.objects[1].changed,negative:Object.is(result.floats[1],-0)}));",page=MONITOR_PAGE)
    assert out=={'same':True,'proto':True,'own':True,'polluted':False,'alias':False,'negative':True}


def malformed():
    base=wire.pack({'one':[0,None,1.0]})
    result=[]
    def add(change):
        value=copy.deepcopy(base);change(value);result.append(value)
    add(lambda x:x.update(wire_format='future'))
    add(lambda x:x.update(extra=True))
    add(lambda x:x.update(nodes=True))
    add(lambda x:x.update(nodes=x['nodes']+1))
    add(lambda x:x.update(expanded_bytes=x['expanded_bound']+1))
    add(lambda x:x.update(expanded_bytes=wire.MAX_EXPANDED_BYTES+1))
    add(lambda x:x.update(strings=['same','same']))
    add(lambda x:x.update(strings=[None]))
    add(lambda x:x.update(strings=['\ud800']))
    add(lambda x:x.update(root=['s',True]))
    add(lambda x:x.update(root=['s',-1]))
    add(lambda x:x.update(root=['s',999]))
    add(lambda x:x.update(root=['o',[0,None,0,None]]))
    add(lambda x:x.update(root=['o',[0]]))
    add(lambda x:x.update(root=['a',{}]))
    add(lambda x:x.update(root=['invalid',[]]))
    add(lambda x:x.update(root=['s',0,1]))
    add(lambda x:x.update(root={'__proto__':[]}))
    add(lambda x:x.update(root=['n','NaN']))
    add(lambda x:x.update(root=['n','1e999']))
    add(lambda x:x.update(root=['n','01']))
    add(lambda x:x.update(root=['n',True]))
    add(lambda x:x.update(root=1.5))
    return result


@pytest.mark.parametrize('bad',malformed())
def test_malformed_refs_types_counts_keys_and_nonfinite_fail_before_restore(bad):
    with pytest.raises((wire.WireProblem,UnicodeError)):
        wire.unpack(bad)


def test_actual_page_rejects_all_malformed_inputs():
    values=malformed()
    prelude='const values='+json.dumps(values)+';'
    out=page_blocks.run_json(prelude,"console.log(JSON.stringify(values.map(x=>{try{cumulativeExpandRegister(x);return false}catch(e){return true}})))",page=MONITOR_PAGE)
    assert out==[True]*len(values)


@pytest.mark.parametrize('value',[float('nan'),float('inf'),float('-inf')])
def test_source_nonfinite_is_not_a_value_or_zero(value):
    with pytest.raises(wire.WireProblem):wire.pack({'amount':value})


def test_cycles_and_expansion_limits_are_checked_before_restore(monkeypatch):
    cycle=['a',[]];cycle[1].append(cycle)
    with pytest.raises(wire.WireProblem):wire.unpack({'wire_format':wire.FORMAT,'strings':[],'root':cycle,'nodes':1,'expanded_bound':2})
    source=[];source.append(source)
    with pytest.raises(wire.WireProblem):wire.pack(source)
    deep=None
    for _ in range(wire.MAX_DEPTH+1):deep=[deep]
    with pytest.raises(wire.WireProblem):wire.pack(deep)
    packed=wire.pack(['x'*30]*5)
    monkeypatch.setattr(wire,'MAX_EXPANDED_BYTES',64)
    with pytest.raises(wire.WireProblem):wire.unpack(packed)
    with pytest.raises(wire.WireProblem):wire.pack(['x'*30]*5)


def test_dictionary_candidate_collection_is_bounded(monkeypatch):
    monkeypatch.setattr(wire,'MAX_STRINGS',2)
    with pytest.raises(wire.WireProblem):wire.pack(['a','b','c'])
    monkeypatch.setattr(wire,'MAX_STRINGS',100)
    monkeypatch.setattr(wire,'MAX_DICTIONARY_BYTES',8)
    with pytest.raises(wire.WireProblem):wire.pack(['large value'])


def test_noncanonical_float_lexemes_cannot_understate_expansion_budget():
    value={'wire_format':wire.FORMAT,'strings':[],'root':['n','1e20'],'nodes':1,'expanded_bound':4}
    with pytest.raises(wire.WireProblem):wire.unpack(value)
    value['expanded_bound']=32
    assert wire.unpack(value)==1e20
    assert len(json.dumps(wire.unpack(value)).encode())<=value['expanded_bound']
    out=page_blocks.run_json('const value='+json.dumps(value)+';',"let bad=false;try{cumulativeExpandRegister({...value,expanded_bound:4})}catch(e){bad=true}console.log(JSON.stringify({bad,value:cumulativeExpandRegister(value)}))",page=MONITOR_PAGE)
    assert out=={'bad':True,'value':1e20}


def test_rounded_large_integer_lexeme_has_sufficient_browser_byte_bound():
    value=99999999999999999999
    packed=wire.pack(value)
    assert wire.unpack(packed)==value and packed['expanded_bound']>=32
    prelude='const value='+json.dumps(packed)+';'
    out=page_blocks.run_json(prelude,"const result=cumulativeExpandRegister(value);console.log(JSON.stringify({fits:new TextEncoder().encode(JSON.stringify(result)).length<=value.expanded_bound,number:typeof result==='number'}))",page=MONITOR_PAGE)
    assert out=={'fits':True,'number':True}


def test_legal_native_json_keys_and_aliased_input_match_existing_serialization():
    shared={'items':[{}]}
    value={2026:[shared,shared],1.5:None,False:True,None:'known'}
    restored=wire.unpack(wire.pack(value))
    assert encoded(restored)==encoded(value)
    assert restored['2026'][0]is not restored['2026'][1]
    assert restored['2026'][0]['items']is not restored['2026'][1]['items']
    with pytest.raises(wire.WireProblem):wire.pack({1:0,'1':5})
