"""Lossless page-scoped scan evidence storage; never expand a whole BODY.

Every WORD/table view keeps the existing 1MiB/100000-node/depth32 bounds.
Only identical typed JSON values share storage. This module has no I/O,
renderer, OCR, role parser, financial interpretation or adoption operation.
"""
from __future__ import annotations

import hashlib
import base64
import binascii
import json
import math
import re
import time

SCHEMA = 'contract-scan-body-dictionary-v1'
NODE_ENCODING = 'native-scalars-v1'
PACKED_REFS_ENCODING = 'native-varint-v2'
VERSION = 6
MAX_BYTES = 1024 * 1024
MAX_NODES = 100_000
MAX_DEPTH = 32
MAX_PAGES = 3
MAX_WORK = 2_000_000
SHA = re.compile(r'[a-f0-9]{64}')


class CacheProblem(ValueError):
    pass


def need(condition, reason):
    if not condition:
        raise CacheProblem(reason)


class _Budget:
    def __init__(self, deadline=None, max_work=MAX_WORK):
        need(type(max_work) is int and 0 < max_work <= MAX_WORK, 'body_cache_work_limit')
        need(deadline is None or type(deadline) in (int,float) and math.isfinite(deadline),
             'body_cache_deadline')
        self.deadline = min(time.monotonic()+30, deadline if deadline is not None else float('inf'))
        self.limit, self.used = max_work, 0

    def add(self, amount=1):
        self.used += amount
        need(self.used <= self.limit and time.monotonic() < self.deadline, 'body_cache_resource_limit')


def _raw(value, budget, *, logical=False):
    """Bound input before JSON encoding; logical views retain old limits."""
    pending = [(value,0)]
    count = 0
    while pending:
        item, depth = pending.pop();count += 1;budget.add()
        need(depth <= MAX_DEPTH and count <= (MAX_NODES if logical else MAX_WORK),
             'body_cache_view_limit')
        if type(item) is dict:
            need(len(item) <= MAX_NODES and all(type(k) is str and len(k) <= 200 for k in item),
                 'body_cache_keys')
            need(len(pending)+len(item) <= (MAX_NODES if logical else MAX_WORK), 'body_cache_view_limit')
            budget.add(len(item))
            pending.extend((v,depth+1) for v in item.values())
        elif type(item) is list:
            need(len(item) <= MAX_NODES and len(pending)+len(item) <= (MAX_NODES if logical else MAX_WORK),
                 'body_cache_view_limit')
            budget.add(len(item))
            pending.extend((v,depth+1) for v in item)
        else:
            need(item is None or type(item) in (str,int,float,bool), 'body_cache_scalar')
            need(type(item) is not str or len(item) <= MAX_BYTES, 'body_cache_scalar_limit')
            need(type(item) is not float or math.isfinite(item), 'body_cache_scalar')
    return _json_bytes(value,budget)


def _json_bytes(value,budget):
    """Stream bounded canonical JSON after its owner's shape validation."""
    chunks=[];size=0
    try:
        for part in json.JSONEncoder(sort_keys=True,ensure_ascii=False,allow_nan=False,
                                     separators=(',',':')).iterencode(value):
            encoded=part.encode('utf-8');size += len(encoded)
            # JSON pieces and fixed-size byte blocks are metadata work; the
            # independent byte ceiling is checked on every emitted piece.
            budget.add(1+len(encoded)//64)
            need(size <= MAX_BYTES, 'body_cache_bytes_limit');chunks.append(encoded)
    except CacheProblem:
        raise
    except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
        raise CacheProblem('body_cache_json') from None
    return b''.join(chunks)


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _snapshot(value, budget):
    """Validate, freeze and hash graph input in one bounded canonical walk.

    Unlike _raw's preflight stack followed by JSONEncoder and json.loads,
    every visit here creates its caller-independent output slot directly.
    No pending child stack or second traversal of the caller tree is needed.
    """
    count=size=token_bytes=0;digest=hashlib.sha256();tokens={}
    def token(value):
        nonlocal token_bytes
        identity=(type(value),value.hex() if type(value) is float else value)
        if identity not in tokens:
            try:
                raw=json.dumps(value,ensure_ascii=False,allow_nan=False,
                               separators=(',',':')).encode()
            except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
                raise CacheProblem('body_cache_json') from None
            budget.add(1+len(raw)//64);token_bytes+=len(raw)
            need(token_bytes<=MAX_BYTES,'body_cache_bytes_limit');tokens[identity]=raw
        return tokens[identity]
    def emit(prefix, raw):
        nonlocal size
        length=len(prefix)+len(raw);budget.add(1+length//64)
        size+=length;need(size<=MAX_BYTES,'body_cache_bytes_limit')
        digest.update(prefix+raw)
    def visit(item,depth=0,prefix=b''):
        nonlocal count
        count+=1;budget.add()
        need(depth<=MAX_DEPTH and count<=MAX_WORK,'body_cache_view_limit')
        if type(item) is dict:
            need(len(item)<=MAX_NODES and all(type(k) is str and len(k)<=200 for k in item),
                 'body_cache_keys')
            budget.add(len(item));names=sorted(item);result={}
            if not names:emit(prefix,b'{}');return result
            for position,key in enumerate(names):
                key_token=token(key)
                # Charge prefix construction before allocating it. The prefix
                # is emitted by the first child, without a second key walk.
                budget.add(1+(len(prefix) if not position else 0)//64)
                lead=(prefix+b'{' if not position else b',')+key_token+b':'
                result[key]=visit(item[key],depth+1,lead)
            emit(b'',b'}');return result
        if type(item) is list:
            need(len(item)<=MAX_NODES,'body_cache_view_limit')
            if not item:emit(prefix,b'[]');return []
            budget.add(1+len(prefix)//64);first=prefix+b'['
            result=[visit(child,depth+1,b',' if position else first)
                    for position,child in enumerate(item)]
            emit(b'',b']');return result
        need(item is None or type(item) in (str,int,float,bool),'body_cache_scalar')
        need(type(item) is not str or len(item)<=MAX_BYTES,'body_cache_scalar_limit')
        need(type(item) is not float or math.isfinite(item),'body_cache_scalar')
        emit(prefix,token(item));return item
    frozen=visit(value)
    return frozen,size,digest.hexdigest()


def _pack_refs(refs, budget):
    # References are encoder-owned backwards IDs. Charge their walk and byte
    # blocks before allocating the bounded temporary varint/base64 containers.
    budget.add(len(refs)+2+(7*len(refs)+63)//64)
    raw=bytearray()
    for ref in refs:
        while ref>=128:
            raw.append((ref&127)|128);ref>>=7
        raw.append(ref)
    return base64.b64encode(raw).decode('ascii')


def _unpack_refs(encoded, index, budget, *, _consume=None):
    need(type(encoded) is str and len(encoded)<=4*MAX_NODES, 'body_cache_packed_refs')
    budget.add(2+2*(len(encoded)+63)//64)
    try:
        raw=base64.b64decode(encoded,validate=True)
    except (ValueError,UnicodeError,binascii.Error):
        raise CacheProblem('body_cache_packed_refs') from None
    need(base64.b64encode(raw).decode('ascii')==encoded, 'body_cache_packed_refs')
    refs=[];value=shift=0
    for byte in raw:
        need(shift<=14, 'body_cache_packed_refs')
        value|=(byte&127)<<shift
        if byte&128:
            shift+=7
        else:
            need((shift==0 or byte!=0) and 0<=value<index
                 and len(refs)<MAX_NODES, 'body_cache_reference')
            budget.add()
            if _consume is not None:_consume(value)
            refs.append(value);value=shift=0
    need(shift==0, 'body_cache_packed_refs')
    return refs


def _container(head, refs, budget):
    # The new explicit format tag is shorter than the old tag. Select only a
    # strictly smaller container; a graph with none stays byte-identical v1.
    if len(refs)>=2:
        encoded=_pack_refs(refs,budget)
        saving=sum(len(str(ref))+1 for ref in refs)-(len(encoded)+3)
        if saving>0:
            return [head,encoded],True
    return [head,*refs],False


def pack(pages, *, deadline=None, max_work=MAX_WORK):
    """Consume at most three (WORD, optional table) pairs, one view at a time."""
    budget=_Budget(deadline,max_work);keys=[];key_ids={};nodes=[];node_ids={};roots=[]
    scalar_tokens={};scalar_token_bytes=0
    packed_refs_used=False
    # The producer has already returned these bounded page observations. Do
    # not run an arbitrary iterator/callback, or fetch a fourth page to learn
    # that the limit was exceeded.
    need(type(pages) in (list,tuple) and 0<len(pages)<=MAX_PAGES, 'body_cache_page_limit')
    source=None;seen=set()
    tags={type(None):'n',bool:'b',int:'i',float:'f',str:'s'}
    def encode_view(value):
        # Validate, hash the literal canonical view and intern its typed nodes
        # in one bounded traversal. No full-source JSON copy or second source
        # walk is needed before constructing exactly the same encoded DAG.
        view_nodes=0;view_bytes=0;hasher=hashlib.sha256()
        def emit(token):
            nonlocal view_bytes
            view_bytes+=len(token);budget.add(1+len(token)//64)
            need(view_bytes<=MAX_BYTES,'body_cache_bytes_limit');hasher.update(token)
        def token(value):
            try:
                return json.dumps(value,ensure_ascii=False,allow_nan=False,
                                  separators=(',',':')).encode('utf-8')
            except (ValueError,TypeError,UnicodeError,OverflowError,RecursionError):
                raise CacheProblem('body_cache_json') from None
        def encode(value,depth=0):
            nonlocal view_nodes,scalar_token_bytes,packed_refs_used
            view_nodes+=1;budget.add()
            need(depth<=MAX_DEPTH and view_nodes<=MAX_NODES,'body_cache_view_limit')
            if type(value) is dict:
                need(len(value)<=80 and all(type(k) is str and len(k)<=200 for k in value),
                     'body_cache_keys')
                names=tuple(sorted(value));budget.add(len(names)+1)
                need(view_nodes+len(names)<=MAX_NODES,'body_cache_view_limit')
                key=key_ids.get(names)
                if key is None:
                    key=len(keys);keys.append(list(names));key_ids[names]=key
                emit(b'{');refs=[]
                for index,name in enumerate(names):
                    if index:emit(b',')
                    emit(token(name));emit(b':');refs.append(encode(value[name],depth+1))
                emit(b'}');node=['o',key,refs]
            elif type(value) is list:
                need(len(value)<=MAX_NODES and view_nodes+len(value)<=MAX_NODES,
                     'body_cache_view_limit')
                budget.add(len(value));emit(b'[');refs=[]
                for index,child in enumerate(value):
                    if index:emit(b',')
                    refs.append(encode(child,depth+1))
                emit(b']');node=['a',refs]
            else:
                need(value is None or type(value) in (str,int,float,bool),'body_cache_scalar')
                need(type(value) is not str or len(value)<=MAX_BYTES,'body_cache_scalar_limit')
                need(type(value) is not float or math.isfinite(value),'body_cache_scalar')
                tag=tags[type(value)]
                identity=(tag,value.hex()) if tag=='f' else (tag,value)
                found=node_ids.get(identity)
                if found is not None:
                    # The exact typed literal was already encoded and checked.
                    # Replay its bytes into this view's bounded hash; do not
                    # JSON-encode/scan the same scalar text again.
                    budget.add(1);emit(scalar_tokens[found]);return found
                encoded_scalar=token(value)
                scalar_token_bytes+=len(encoded_scalar)
                need(scalar_token_bytes<=MAX_BYTES,'body_cache_bytes_limit')
                emit(encoded_scalar);node=[tag,value]
            budget.add((len(node[-1]) if node[0] in ('a','o','s') else 1)+1)
            if node[0]=='o':identity=('o',node[1],tuple(node[2]))
            elif node[0]=='a':identity=('a',tuple(node[1]))
            elif node[0]=='f':identity=('f',node[1].hex())
            else:identity=(node[0],node[1])
            found=node_ids.get(identity)
            if found is not None:return found
            need(len(nodes)<MAX_NODES,'body_cache_node_limit')
            # JSON already preserves the scalar type, including float -0.0.
            # Only containers need a tag: 0 is an array, a negative head is
            # -(key-set id + 1). References remain unchanged integer IDs.
            if node[0] in ('a','o'):
                stored,packed=_container(-(node[1]+1) if node[0]=='o' else 0,
                                         node[-1],budget)
                packed_refs_used|=packed
            else:stored=node[1]
            index=len(nodes);nodes.append(stored);node_ids[identity]=index
            if node[0] not in ('a','o'):scalar_tokens[index]=encoded_scalar
            return index
        root=encode(value)
        return root,hasher.hexdigest()
    for pair in pages:
        budget.add();need(type(pair) in (list,tuple) and len(pair)==2, 'body_cache_page_pair')
        word,table=pair
        word_ref,word_sha=encode_view(word)
        p=word.get('provenance') if type(word) is dict else None
        need(type(p) is dict and type(p.get('local_page_zero_based')) is int
             and p['local_page_zero_based'] >= 0 and type(p.get('source_sha256')) is str
             and SHA.fullmatch(p['source_sha256']) and p['local_page_zero_based'] not in seen,
             'body_cache_page_binding')
        source=source or p['source_sha256'];need(source == p['source_sha256'], 'body_cache_page_binding')
        seen.add(p['local_page_zero_based'])
        table_ref=None;table_sha=None
        if table is not None:
            table_ref,table_sha=encode_view(table)
            need(type(table) is dict and table.get('source_sha256')==source
                 and type(table.get('local_page_zero_based')) is int
                 and table['local_page_zero_based']==p['local_page_zero_based'], 'body_cache_page_binding')
        roots.append({'page':p['local_page_zero_based'],'word':word_ref,'word_sha256':word_sha,
                      'table':table_ref,'table_sha256':table_sha})
    need(bool(roots) and [r['page'] for r in roots]==sorted(seen), 'body_cache_page_order')
    value={'schema':SCHEMA,'node_encoding':PACKED_REFS_ENCODING if packed_refs_used else NODE_ENCODING,
           'key_sets':keys,'nodes':nodes,'pages':roots}
    # This flat DAG is owned by the encoder above: every key set, typed node,
    # backwards reference, root and count was checked before allocation. Do
    # not revalidate that same derived structure a second time. Untrusted
    # persisted graphs still use the full _raw + Reader checks below.
    raw=_json_bytes(value,budget)
    # Adding one fixed-size digest does not require walking/encoding the whole
    # already checked graph a second time. Account for its exact JSON bytes.
    overhead=len(json.dumps({'content_sha256':'0'*64},separators=(',',':')).encode())-1
    need(len(raw)+overhead <= MAX_BYTES, 'body_cache_bytes_limit')
    value['content_sha256']=_digest(raw)
    return value


def component(marker, cache):
    """The existing three component fields, with explicit internal epoch6."""
    budget=_Budget()
    _raw(marker,budget,logical=True)
    need(type(marker) is dict and type(marker.get('reader_version')) is int
         and marker['reader_version']==VERSION and marker.get('financial_adoption') is False
         and marker.get('header_approval') is False and 'body_cache' not in marker
         and 'storage_encoding' not in marker, 'body_cache_marker')
    if cache is None:
        need(_unavailable(marker), 'body_cache_empty_state')
    else:
        Reader(cache)
    value={'scan_body':{**marker,'storage_encoding':SCHEMA,'body_cache':cache},
           'scan_source_quotes':[],'scan_table_observations':[]}
    _raw(value,budget)
    return value


def _unavailable(marker):
    """Explicit absence, never a fabricated empty WORD/table root."""
    return (marker.get('state')=='unavailable' and marker.get('observed_pages')==[]
        and type(marker.get('observed_pages')) is list
        and marker.get('coverage_complete') is False and marker.get('word_coverage_complete') is False
        and type(marker.get('errors')) is list and 0<len(marker['errors'])<=16
        and all(type(e) is str and re.fullmatch(r'[a-z_]{1,80}',e) for e in marker['errors']))


class Reader:
    """Validate the stored DAG, then materialise one existing bounded view."""
    def __init__(self, value, *, deadline=None, max_work=MAX_WORK, _budget=None):
        if _budget is not None:
            now=time.monotonic()
            need(type(_budget)is _Budget
                and type(_budget.limit)is int and 0<_budget.limit<=MAX_WORK
                and type(_budget.used)is int and 0<=_budget.used<=_budget.limit
                and type(_budget.deadline) in (int,float) and math.isfinite(_budget.deadline)
                and now<_budget.deadline<=now+30
                and type(max_work)is int and 0<max_work<=MAX_WORK
                and (deadline is None or type(deadline) in (int,float) and math.isfinite(deadline)),
                'body_cache_shared_budget')
            limit=min(_budget.limit,max_work)
            until=min(_budget.deadline,deadline if deadline is not None else float('inf'))
            need(_budget.used<=limit and now<until,'body_cache_shared_budget')
            _budget.limit=limit;_budget.deadline=until
        self.budget=_budget if _budget is not None else _Budget(deadline,max_work);budget=self.budget
        fields={'schema','key_sets','nodes','pages','content_sha256'}
        need(type(value) is dict and (set(value)==fields or set(value)==fields|{'node_encoding'})
             and value['schema']==SCHEMA and ('node_encoding' not in value
                 or value['node_encoding'] in (NODE_ENCODING,PACKED_REFS_ENCODING)), 'body_cache_shape')
        need(type(value['content_sha256']) is str and SHA.fullmatch(value['content_sha256']),
             'body_cache_digest')
        frozen,size,digest=_snapshot({k:v for k,v in value.items() if k!='content_sha256'},budget)
        need(digest==value['content_sha256'], 'body_cache_digest')
        overhead=len(json.dumps({'content_sha256':'0'*64},separators=(',',':')).encode())-1
        need(size+overhead <= MAX_BYTES, 'body_cache_bytes_limit')
        # A caller changing the input object after validation must not change
        # the graph whose expansion costs were checked.
        self._keys,self._nodes,self._pages=(frozen[k] for k in ('key_sets','nodes','pages'))
        need(type(self._keys) is list and len(self._keys)<=MAX_NODES and type(self._nodes) is list
             and 0 < len(self._nodes)<=MAX_NODES and type(self._pages) is list
             and 0 < len(self._pages)<=MAX_PAGES, 'body_cache_count')
        key_sizes=[];key_seen=set();self._key_tokens=[];token_bytes=0
        for names in self._keys:
            budget.add(len(names)+1 if type(names) is list else 1)
            need(type(names) is list and len(names)<=80
                 and all(type(k) is str and len(k)<=200 for k in names)
                 and names==sorted(set(names)) and tuple(names) not in key_seen, 'body_cache_keys')
            key_seen.add(tuple(names))
            tokens=[json.dumps(k,ensure_ascii=False).encode()+b':' for k in names]
            token_bytes+=sum(map(len,tokens))
            need(token_bytes<=MAX_BYTES,'body_cache_bytes_limit')
            self._key_tokens.append(tokens);key_sizes.append(sum(map(len,tokens)))
        encoded_nodes=self._nodes;self._nodes=[]
        self.costs=[];referenced=set();used_keys=set();self._scalar_tokens=[]
        native=frozen.get('node_encoding') in (NODE_ENCODING,PACKED_REFS_ENCODING)
        for index,stored in enumerate(encoded_nodes):
            budget.add()
            packed=None;flat=None
            if native:
                if type(stored) is list:
                    need(0<len(stored)<=MAX_NODES+1 and type(stored[0]) is int
                         and stored[0]<=0,'body_cache_node')
                    if (frozen['node_encoding']==PACKED_REFS_ENCODING and len(stored)==2
                            and type(stored[1]) is str):
                        packed=stored[1]
                    else:flat=stored
                    node=['a',[]] if stored[0]==0 else ['o',-stored[0]-1,[]]
                else:
                    tag={type(None):'n',bool:'b',int:'i',float:'f',str:'s'}.get(type(stored))
                    need(tag is not None,'body_cache_scalar_type');node=[tag,stored]
            else:node=stored
            need(type(node) is list and len(node) in (2,3) and type(node[0]) is str, 'body_cache_node')
            tag=node[0]
            if tag in ('n','b','i','f','s'):
                expected={'n':type(None),'b':bool,'i':int,'f':float,'s':str}[tag]
                need(len(node)==2 and type(node[1]) is expected, 'body_cache_scalar_type')
                encoded=_raw(node[1],budget,logical=True)
                token_bytes+=len(encoded)
                need(token_bytes<=MAX_BYTES,'body_cache_bytes_limit')
                cost=(1,0,len(encoded));refs=[]
            else:
                need(tag in ('a','o') and len(node)==(3 if tag=='o' else 2), 'body_cache_node')
                if tag=='o':
                    key=node[1];need(type(key) is int and 0<=key<len(self._keys),
                                    'body_cache_key_ref')
                    used_keys.add(key)
                count,depth,size=1,1,2+(key_sizes[node[1]] if tag=='o' else 0)
                ref_count=0
                def consume(ref):
                    nonlocal count,depth,size,ref_count
                    need(type(ref) is int and 0<=ref<index,'body_cache_reference')
                    n,d,b=self.costs[ref];count+=n;depth=max(depth,d+1)
                    size+=b+(1 if ref_count else 0);ref_count+=1
                    need(count<=MAX_NODES and depth<=MAX_DEPTH and size<=MAX_BYTES,
                         'body_cache_expansion_limit')
                    referenced.add(ref)
                if packed is not None:
                    refs=_unpack_refs(packed,index,budget,_consume=consume)
                elif flat is not None:
                    refs=[]
                    for position in range(1,len(flat)):
                        budget.add();ref=flat[position];consume(ref);refs.append(ref)
                else:
                    refs=node[-1]
                    need(type(refs) is list and len(refs)<=MAX_NODES,'body_cache_reference')
                    for ref in refs:
                        budget.add();consume(ref)
                if tag=='o':
                    need(len(refs)==len(self._keys[node[1]]),'body_cache_key_ref')
                node[-1]=refs
                cost=(count,depth,size)
            self._nodes.append(node)
            self._scalar_tokens.append(encoded if tag in ('n','b','i','f','s') else None)
            self.costs.append(cost)
        seen_pages=set()
        for page in self._pages:
            need(type(page) is dict and set(page)=={'page','word','word_sha256','table','table_sha256'}
                 and type(page['page']) is int and 0<=page['page']<100_000
                 and page['page'] not in seen_pages, 'body_cache_page_binding')
            seen_pages.add(page['page'])
            for name in ('word','table'):
                ref,sha=page[name],page[name+'_sha256']
                need(name=='table' and ref is None and sha is None or type(ref) is int
                     and 0<=ref<len(self._nodes) and self._nodes[ref][0]=='o'
                     and type(sha) is str and SHA.fullmatch(sha), 'body_cache_page_reference')
                if ref is not None:budget.add();referenced.add(ref)
        need([p['page'] for p in self._pages]==sorted(seen_pages), 'body_cache_page_order')
        # Every edge points strictly backwards. A disconnected finite DAG has
        # a maximal node with no incoming edge. Thus all nodes are reachable
        # iff every node is either referenced by an edge or a page root. Keep
        # this invariant during the same reference visit as validation/costs;
        # no second pending-stack traversal of all edges is needed.
        need(len(referenced)==len(self._nodes) and len(used_keys)==len(self._keys), 'body_cache_unreferenced')

    @property
    def pages(self):
        return tuple(dict(page) for page in self._pages)

    def view(self, page, kind):
        need(type(page) is dict and kind in ('word','table'),
             'body_cache_selected_view')
        selected=_raw(page,self.budget,logical=True)
        found=next((p for p in self._pages if _raw(p,self.budget,logical=True)==selected),None)
        need(found is not None, 'body_cache_selected_view')
        root=found[kind]
        if root is None:return None
        budget=self.budget;digest=hashlib.sha256();size=0
        def emit(prefix, token):
            nonlocal size
            length=len(prefix)+len(token)
            budget.add(1+length//64)
            size+=length;need(size<=MAX_BYTES,'body_cache_bytes_limit')
            digest.update(prefix+token)
        def expand(index, prefix=b''):
            budget.add();node=self._nodes[index];tag=node[0]
            if tag=='a':
                if not node[1]:emit(prefix,b'[]');return []
                emit(prefix,b'[')
                result=[expand(ref,b',' if position else b'') for position,ref in enumerate(node[1])]
                emit(b'',b']');return result
            if tag=='o':
                if not node[2]:emit(prefix,b'{}');return {}
                emit(prefix,b'{');result={}
                for position,(key,ref,token) in enumerate(zip(
                        self._keys[node[1]],node[2],self._key_tokens[node[1]])):
                    # Reserve the comma/key prefix before constructing it.
                    budget.add();result[key]=expand(ref,b','+token if position else token)
                emit(b'',b'}');return result
            emit(prefix,self._scalar_tokens[index])
            return node[1]
        result=expand(root)
        # Expand and digest the frozen, preflighted DAG in the same walk. The
        # cached tokens came from its canonical key/scalar validation, not a
        # caller-provided digest or a mutable returned view.
        need(size==self.costs[root][2] and digest.hexdigest()==found[kind+'_sha256'],
             'body_cache_view_digest')
        return result


def encoded(record):
    marker=record.get('scan_body')
    return type(marker) is dict and (marker.get('reader_version')==VERSION or 'body_cache' in marker)


def page_views(record, *, tables=True, _progress=None, _budget=None):
    """Only new encoded records; legacy readers keep their existing branches."""
    marker=record.get('scan_body')
    need(type(marker) is dict and type(marker.get('reader_version')) is int
         and marker['reader_version']==VERSION and marker.get('storage_encoding')==SCHEMA
         and marker.get('financial_adoption') is False and marker.get('header_approval') is False
         and record.get('scan_source_quotes')==[] and record.get('scan_table_observations')==[]
         and isinstance(record.get('scan'),dict) and not record.get('removed_at')
         and type(record.get('pages')) is int and record['pages']>0
         and marker.get('source_sha256')==record.get('sha256')
         and type(marker.get('source_sha256')) is str and SHA.fullmatch(marker['source_sha256'])
         and type(marker.get('total_pages')) is int and marker['total_pages']==record['pages'],
         'body_cache_record')
    if marker.get('body_cache') is None:
        need(_unavailable(marker), 'body_cache_empty_state')
        return
    reader=Reader(marker.get('body_cache'),_budget=_budget)
    for page in reader.pages:
        need(page['page']<record['pages'], 'body_cache_page_binding')
        word=reader.view(page,'word');p=word.get('provenance')
        need(type(p) is dict and p.get('source_sha256')==record.get('sha256')
             and type(p.get('local_page_zero_based')) is int
             and p['local_page_zero_based']==page['page'], 'body_cache_page_binding')
        table=reader.view(page,'table') if tables else None
        if table is not None:
            need(table.get('source_sha256')==p['source_sha256']
                 and type(table.get('local_page_zero_based')) is int
                 and table['local_page_zero_based']==page['page'], 'body_cache_page_binding')
        if _progress is not None:
            _progress['reader_work'] = reader.budget.used
        yield word,table
