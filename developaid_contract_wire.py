"""Negotiated lossless register transport, separate from legacy job budgets.

The packed JSON stays within 64 MiB. This explicit new-client resource profile
allows at most 128 MiB of canonical expanded JSON, 4M values and depth 64.
Objects use ordered key/value pairs; only immutable strings are shared.
"""
from __future__ import annotations

import json
import math
import re

FORMAT = 'contract-dictionary-v1'
PROFILE = 'monitor-cumulative-v1:contracts:dictionary-v1'
MAX_PACKED_BYTES = 64 * 1024 * 1024
MAX_EXPANDED_BYTES = 128 * 1024 * 1024
MAX_NODES = 4_000_000
MAX_DEPTH = 64
MAX_STRINGS = 100_000
MAX_DICTIONARY_BYTES = 16 * 1024 * 1024
SAFE_INTEGER = 2**53-1
NUMBER = re.compile(r'-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?\Z')


class WireProblem(ValueError):
    pass


def _problem():
    raise WireProblem('Invalid compact register or resource limit.')


def _quoted_size(value):
    # UTF-8 is strict: invalid lone surrogates cannot become replacement text.
    return len(json.dumps(value, ensure_ascii=False).encode('utf-8'))


def _number(text):
    if type(text) is not str or len(text) > 1024 or not NUMBER.fullmatch(text):
        _problem()
    try:
        value = json.loads(text)
        if not math.isfinite(value):
            _problem()
    except (ValueError, OverflowError):
        _problem()
    return value


def pack(value):
    """Encode a JSON tree without mutating it or coalescing any container."""
    strings, indexes, quoted_sizes = [], {}, []
    dictionary_bytes = 0
    ancestors = set()

    def quoted_size(text):
        index = indexes.get(text)
        return quoted_sizes[index] if index is not None else _quoted_size(text)

    def intern(text, size):
        nonlocal dictionary_bytes
        if text in indexes:
            return indexes[text]
        if len(strings) >= MAX_STRINGS or len(text) > MAX_DICTIONARY_BYTES:
            _problem()
        if dictionary_bytes+size > MAX_DICTIONARY_BYTES:
            _problem()
        dictionary_bytes += size
        indexes[text] = len(strings)
        strings.append(text)
        quoted_sizes.append(size)
        return indexes[text]

    nodes = expanded = packed_nodes = 0

    def charge(size):
        nonlocal expanded
        expanded += size
        if expanded > MAX_EXPANDED_BYTES:
            _problem()

    def visit(item, depth):
        nonlocal nodes, packed_nodes
        nodes += 1
        if nodes > MAX_NODES or depth > MAX_DEPTH:
            _problem()
        typ = type(item)
        if item is None or typ is bool:
            size = 4 if item is None or item else 5
            charge(size)
            packed_nodes += size
            return item
        if typ is str:
            size = quoted_size(item)
            charge(size)
            index = intern(item, size)
            packed_nodes += 6 + len(str(index))  # ["s",index]
            return ['s', index]
        if typ in (int, float):
            if typ is float and not math.isfinite(item):
                _problem()
            text = json.dumps(item, allow_nan=False)
            _number(text)
            charge(max(len(text),32) if typ is float or abs(item)>SAFE_INTEGER else len(text))
            # Native safe integer literals have identical JSON spelling in JS.
            # A lexeme retains float/int type, -0.0 and exact expanded byte size.
            native = typ is int and abs(item) <= SAFE_INTEGER
            packed_nodes += len(text) if native else 8 + len(text)  # ["n","text"]
            return item if native else ['n', text]
        if typ not in (dict, list, tuple) or id(item) in ancestors:
            _problem()
        ancestors.add(id(item))
        try:
            charge(2 + max(0, len(item)-1)*2)
            if typ is dict:
                packed_nodes += 8 + max(0, 2*len(item)-1)  # ["o",[key,value,...]]
                contents, keys = [], set()
                for key, child in item.items():
                    # Match the existing JSON encoder's legal key spelling.
                    # Reject collisions rather than let JSON.parse drop a field.
                    if type(key) is not str:
                        if key is None or type(key) in (bool,int,float):
                            key = json.dumps(key, allow_nan=False)
                        else:
                            _problem()
                    if key in keys:
                        _problem()
                    keys.add(key)
                    size = quoted_size(key)
                    charge(size+2)
                    index = intern(key, size)
                    packed_nodes += len(str(index))
                    contents.extend((index, visit(child, depth+1)))
                return ['o', contents]
            packed_nodes += 8 + max(0, len(item)-1)  # ["a",[value,...]]
            return ['a', [visit(child, depth+1) for child in item]]
        finally:
            ancestors.remove(id(item))

    root = visit(value, 0)
    envelope = {'wire_format': FORMAT, 'strings': strings, 'root': root,
                'expanded_bound': expanded, 'nodes': nodes}
    # Count the same compact bytes during the visit. Only this small header
    # needs serialization; the complete tree is serialized once by its caller.
    header = dict(envelope, strings=[], root=None)
    size = len(json.dumps(header, ensure_ascii=False, allow_nan=False,
                          separators=(',', ':')).encode('utf-8')) - 6  # [] and null
    size += 2 + dictionary_bytes + max(0, len(strings)-1) + packed_nodes
    if size > MAX_PACKED_BYTES:
        _problem()
    return envelope


def preflight(envelope):
    """Bound the actual expansion BEFORE allocating restored containers.

    Strings/keys/syntax/safe integers are counted exactly. Numeric lexemes
    are charged at least 32 bytes, above both Python and JS canonical renderings,
    so noncanonical numeric lexemes cannot understate the allocation budget.
    """
    if type(envelope) is not dict or set(envelope) != {'wire_format','strings','root','expanded_bound','nodes'}:
        _problem()
    if envelope['wire_format'] != FORMAT:
        _problem()
    for key, limit in [('expanded_bound',MAX_EXPANDED_BYTES), ('nodes',MAX_NODES)]:
        if type(envelope[key]) is not int or not 1 <= envelope[key] <= limit:
            _problem()
    strings = envelope['strings']
    if type(strings) is not list or len(strings) > MAX_STRINGS:
        _problem()
    sizes, unique, dictionary_bytes = [], set(), 0
    for text in strings:
        if type(text) is not str or len(text) > MAX_DICTIONARY_BYTES or text in unique:
            _problem()
        size = _quoted_size(text)
        dictionary_bytes += size
        if dictionary_bytes > MAX_DICTIONARY_BYTES:
            _problem()
        unique.add(text); sizes.append(size)
    nodes = expanded = 0
    ancestors = set()

    def charge(size):
        nonlocal expanded
        expanded += size
        if expanded > MAX_EXPANDED_BYTES:
            _problem()

    def index(value):
        if type(value) is not int or not 0 <= value < len(strings):
            _problem()
        return value

    def visit(item, depth):
        nonlocal nodes
        nodes += 1
        if nodes > MAX_NODES or depth > MAX_DEPTH:
            _problem()
        if item is None or type(item) is bool:
            charge(4 if item is None or item else 5)
            return
        if type(item) is int and abs(item) <= SAFE_INTEGER:
            charge(len(str(item))); return
        if type(item) is not list or len(item) != 2 or id(item) in ancestors:
            _problem()
        tag, contents = item
        if type(tag) is not str:
            _problem()
        if tag == 's':
            charge(sizes[index(contents)]); return
        if tag == 'n':
            value = _number(contents)
            charge(max(len(contents),32)); return
        if tag not in ('o','a') or type(contents) is not list:
            _problem()
        if tag == 'o' and len(contents)%2:
            _problem()
        ancestors.add(id(item))
        try:
            count = len(contents)//2 if tag == 'o' else len(contents)
            charge(2 + max(0,count-1)*2)
            if tag == 'o':
                keys = set()
                for i in range(0,len(contents),2):
                    key = index(contents[i])
                    if key in keys:
                        _problem()
                    keys.add(key); charge(sizes[key]+2)
                    visit(contents[i+1],depth+1)
            else:
                for child in contents:
                    visit(child,depth+1)
        finally:
            ancestors.remove(id(item))
    visit(envelope['root'],0)
    if nodes != envelope['nodes'] or expanded != envelope['expanded_bound']:
        _problem()
    return nodes, expanded


def unpack(envelope):
    preflight(envelope)
    strings = envelope['strings']

    def restore(item):
        if type(item) is not list:
            return item
        tag, contents = item
        if tag == 's':
            return strings[contents]
        if tag == 'n':
            return json.loads(contents)
        if tag == 'a':
            return [restore(child) for child in contents]
        return {strings[contents[i]]: restore(contents[i+1]) for i in range(0,len(contents),2)}
    return restore(envelope['root'])


SCRIPT = r'''
function cumulativeExpandRegister(envelope){
 const bad=()=>{throw Error('Получена неверная версия реестра. Обновите договоры.')},format=__FORMAT__,maxBytes=__BYTES__,maxNodes=__NODES__,maxDepth=__DEPTH__,maxStrings=__STRINGS__,maxDictionary=__DICTIONARY__,safe=Number.MAX_SAFE_INTEGER;
 if(!envelope||Object.getPrototypeOf(envelope)!==Object.prototype||Object.keys(envelope).sort().join(',')!=='expanded_bound,nodes,root,strings,wire_format'||envelope.wire_format!==format)bad();
 if(!Number.isSafeInteger(envelope.expanded_bound)||envelope.expanded_bound<=0||envelope.expanded_bound>maxBytes||!Number.isSafeInteger(envelope.nodes)||envelope.nodes<=0||envelope.nodes>maxNodes||!Array.isArray(envelope.strings)||Object.getPrototypeOf(envelope.strings)!==Array.prototype||envelope.strings.length>maxStrings)bad();
 const encoder=new TextEncoder(),strings=envelope.strings,sizes=[],unique=new Set();let dictionaryBytes=0;
 function quoted(text){
  if(typeof text!=='string'||text.length>maxDictionary)bad();
  for(let i=0;i<text.length;i++){const c=text.charCodeAt(i);if(c>=0xd800&&c<=0xdbff){const next=text.charCodeAt(++i);if(!(next>=0xdc00&&next<=0xdfff))bad()}else if(c>=0xdc00&&c<=0xdfff)bad()}
  return encoder.encode(JSON.stringify(text)).length;
 }
 for(const text of strings){const size=quoted(text);if(unique.has(text))bad();unique.add(text);dictionaryBytes+=size;if(dictionaryBytes>maxDictionary)bad();sizes.push(size)}
 let nodes=0,expanded=0;const ancestors=new Set();
 const charge=size=>{expanded+=size;if(expanded>maxBytes)bad()},index=i=>{if(!Number.isSafeInteger(i)||i<0||i>=strings.length)bad();return i};
 function number(text){if(typeof text!=='string'||text.length>1024||! /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(text))bad();const value=JSON.parse(text);if(!Number.isFinite(value))bad();return value}
 function visit(item,depth){
  if(++nodes>maxNodes||depth>maxDepth)bad();
  if(item===null||typeof item==='boolean'){charge(item===null||item?4:5);return}
  if(typeof item==='number'){if(!Number.isSafeInteger(item)||Object.is(item,-0))bad();charge(String(item).length);return}
  if(!Array.isArray(item)||Object.getPrototypeOf(item)!==Array.prototype||item.length!==2||ancestors.has(item))bad();
  const [tag,contents]=item;if(typeof tag!=='string')bad();
  if(tag==='s'){charge(sizes[index(contents)]);return}
  if(tag==='n'){number(contents);charge(Math.max(contents.length,32));return}
  if(!['o','a'].includes(tag)||!Array.isArray(contents)||Object.getPrototypeOf(contents)!==Array.prototype||tag==='o'&&contents.length%2)bad();
  ancestors.add(item);const count=tag==='o'?contents.length/2:contents.length;charge(2+Math.max(0,count-1)*2);
  if(tag==='o'){const keys=new Set();for(let i=0;i<contents.length;i+=2){const key=index(contents[i]);if(keys.has(key))bad();keys.add(key);charge(sizes[key]+2);visit(contents[i+1],depth+1)}}else for(const child of contents)visit(child,depth+1);
  ancestors.delete(item);
 }
 visit(envelope.root,0);if(nodes!==envelope.nodes||expanded!==envelope.expanded_bound)bad();
 function restore(item){
  if(!Array.isArray(item))return item;
  const [tag,contents]=item;
  if(tag==='s')return strings[contents];if(tag==='n')return number(contents);
  if(tag==='a')return contents.map(restore);
  const out={};for(let i=0;i<contents.length;i+=2)Object.defineProperty(out,strings[contents[i]],{value:restore(contents[i+1]),enumerable:true,writable:true,configurable:true});return out;
 }
 return restore(envelope.root);
}
'''.replace('__FORMAT__',json.dumps(FORMAT)).replace('__BYTES__',str(MAX_EXPANDED_BYTES)).replace('__NODES__',str(MAX_NODES)).replace('__DEPTH__',str(MAX_DEPTH)).replace('__STRINGS__',str(MAX_STRINGS)).replace('__DICTIONARY__',str(MAX_DICTIONARY_BYTES))


def check_result(value):
    """The negotiated transport is an ordinary register result, not any JSON root."""
    if type(value) is not dict or type(value.get('ok')) is not bool:
        _problem()
    if value['ok'] and (type(value.get('register')) is not dict
            or type(value['register'].get('rows')) is not list):
        _problem()
    return value
