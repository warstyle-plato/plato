"""Explicit pure generation-3 candidate. Never an ordinary BODY5 producer.

Only source-cell caption composition, column-guide annotations and the literal
unit комплекс differ from generation 1/2. No I/O, loading or active adoption.
"""
from __future__ import annotations

import copy
import re
import time

import developaid_contract_scan_table_roles as r

SCHEMA = 'contract-scan-table-role-proposals-v2'
GENERATION = 3
UNIT = re.compile('(?:'+r.UNIT.pattern+r'|комплекс)', re.I)


def _closed_cells(geometry, budget):
    strokes, page, result = geometry['strokes'], geometry['page'], []
    for stroke in strokes:
        budget.add()
        r._need(all(type(stroke.get(k)) is int for k in ('first','stop','observed_samples')),
                'candidate_stroke_native_span')
    for index, cell in enumerate(geometry['cells']):
        budget.add()
        r._need(isinstance(cell, dict), 'candidate_cell')
        sides=cell.get('side_stroke_indices')
        r._need(type(cell.get('four_observed_borders')) is bool and isinstance(sides,list) and len(sides)==4
            and all(i is None and not cell['four_observed_borders'] or type(i) is int
                    and 0<=i<len(strokes) and strokes[i]['family']==family
                    for i,family in zip(sides,('h','h','v','v'))), 'candidate_cell_refs')
        if cell.get('four_observed_borders') is not True:
            continue
        sides, corners, quad = (cell.get(k) for k in
            ('side_stroke_indices','corner_source_pixel_witnesses','native_pixel_quad'))
        r._need(isinstance(sides,list) and len(sides)==4
            and all(type(i) is int and 0<=i<len(strokes) for i in sides)
            and len(set(sides))==4 and [strokes[i]['family'] for i in sides]==['h','h','v','v']
            and isinstance(corners,list) and len(corners)==4
            and isinstance(quad,list) and len(quad)==4, 'candidate_closed_cell_refs')
        for corner,(hi,vi),point in zip(corners,((sides[0],sides[2]),(sides[0],sides[3]),
                                              (sides[1],sides[3]),(sides[1],sides[2])),quad):
            budget.add()
            r._need(isinstance(corner,dict) and set(corner)=={'native_intersection','shared_source_pixel'},
                    'candidate_corner')
            hit,pixel=corner['native_intersection'],corner['shared_source_pixel']
            r._need(isinstance(hit,list) and len(hit)==2 and all(r._finite(v) for v in hit)
                and isinstance(pixel,list) and len(pixel)==2 and all(type(v) is int for v in pixel)
                and 0<=pixel[0]<page['width'] and 0<=pixel[1]<page['height']
                and 0<=hit[0]<page['width'] and 0<=hit[1]<page['height']
                and r._canonical(point)==r._canonical(hit), 'candidate_corner')
            h,v=strokes[hi],strokes[vi]
            r._need(h['first']<=pixel[0]<h['stop'] and v['first']<=pixel[1]<v['stop']
                and abs(pixel[1]-r._at(h,pixel[0]))<=1 and abs(pixel[0]-r._at(v,pixel[1]))<=1,
                'candidate_corner_support')
        result.append({'index':index,'cell':cell,'sides':sides,'quad':quad,
            'bounds':[min(p[0] for p in quad),min(p[1] for p in quad),
                      max(p[0] for p in quad),max(p[1] for p in quad)]})
    return result


def _contains(box, cell, strokes):
    t,b,l,rr=(strokes[i] for i in cell['sides'])
    return (r._inside(box,cell['sides'][2:],strokes)
        and all(s['first']<=box[0] and s['stop']>=box[2] for s in (t,b))
        and max(r._at(t,x) for x in (box[0],box[2]))<box[1]
        and min(r._at(b,x) for x in (box[0],box[2]))>box[3])


def _intersects(box, cell, budget):
    budget.add(4)
    a=cell['bounds']
    if box[2]<a[0] or box[0]>a[2] or box[3]<a[1] or box[1]>a[3]:
        return False
    points=cell['quad']; rectangle=[[box[0],box[1]],[box[2],box[1]],
                                   [box[2],box[3]],[box[0],box[3]]]
    axes=[(1,0),(0,1)]+[(a[1]-b[1],b[0]-a[0]) for a,b in zip(points,points[1:]+points[:1])]
    for x,y in axes:
        budget.add(8)
        aa=[p[0]*x+p[1]*y for p in points];bb=[p[0]*x+p[1]*y for p in rectangle]
        if max(aa)<min(bb) or max(bb)<min(aa):
            return False
    return True


def _owner(box, cells, strokes, budget):
    matches=[]
    for cell in cells:
        if _intersects(box,cell,budget):
            if not _contains(box,cell,strokes):
                return None
            matches.append(cell)
    return matches[0] if len(matches)==1 else None


def _membership_axis(cells, budget):
    """Charge the geometry-only adaptive choice separately from tree/query work."""
    # Projected total interval length / axis span estimates overlap for point
    # queries. Compare products (no division); ties retain the prior X choice.
    budget.add(8*len(cells)+1)
    low=[float('inf')]*2;high=[float('-inf')]*2;total=[0,0]
    for cell in cells:
        bounds=cell['bounds']
        for axis in (0,1):
            low[axis]=min(low[axis],bounds[axis]);high[axis]=max(high[axis],bounds[axis+2])
            total[axis]+=bounds[axis+2]-bounds[axis]
    span=[high[i]-low[i] for i in (0,1)]
    return 1 if cells and span[1]>0 and (
        span[0]<=0 or total[1]*span[0]<total[0]*span[1]) else 0


class _CellMembership:
    """Ephemeral source-coverage index; never a persisted assertion or role parser."""
    def __init__(self, cells, words, strokes, page, budget):
        r._need(len(cells)<=r.MAX_CELLS and len(words)<=r.MAX_WORDS,
                'candidate_membership_count')
        self.budget,self.strokes=budget,strokes
        budget.add(6*len(cells)+2*len(words))
        self.cells={cell['index']:cell for cell in cells}
        self.words={word['id']:word for word in words}
        self.inventory={cell['index']:[] for cell in cells}
        # All contacts are evidence, including words which cannot be assigned
        # to one cell. They must not disappear behind a clean ordinal suffix.
        self.contacts={cell['index']:[] for cell in cells}
        self.unsafe=set();self.ownership={};self._sets={};self._envelopes={}
        aliases={}
        for cell in cells:
            budget.add()
            key=tuple(cell['sides'])
            if key in aliases:
                budget.add(2);self.unsafe.update((aliases[key],cell['index']))
            else:
                budget.add();aliases[key]=cell['index']
        # Geometry sparsity, never a semantic row/column choice. The charge
        # remains in the SAME budget; exposing its boundary grants no refund.
        self.primary_axis=_membership_axis(cells,budget)
        self.tree=self.y_tree=None;self._ready=set()
        self._tree(self.primary_axis)
        for word in words:
            budget.add();box=word.get('box')
            r._need(isinstance(box,list) and len(box)==4 and all(r._finite(n) for n in box)
                and 0<=box[0]<box[2]<=page['width'] and 0<=box[1]<box[3]<=page['height'],
                'candidate_complete_inventory_unknown_word_box')
            first=None;hits=0;contained=False
            for index in self._hits(box):
                budget.add();self.contacts[index].append(word['id'])
                budget.add();hits+=1
                budget.add(8);inside=_contains(box,self.cells[index],strokes)
                if first is None:first=index;contained=inside
                else:
                    budget.add(2);self.unsafe.update((first,index))
                if not inside or word.get('input_issue'):
                    budget.add();self.unsafe.add(index)
            if hits==1 and contained:
                budget.add(2);self.inventory[first].append(word['id']);self.ownership[word['id']]=first
            else:
                budget.add();self.ownership[word['id']]=None

    def _build(self, endpoints, axis=0):
        if not endpoints:return None
        budget=self.budget
        # All temporary map/list slots are reserved before partitioning.
        budget.add(5*len(endpoints)+1)
        center=endpoints[len(endpoints)//2][0];disposition={}
        for _,side,index in endpoints:
            budget.add()
            if side==axis:
                bounds=self.cells[index]['bounds']
                disposition[index]=-1 if bounds[axis+2]<center else 1 if bounds[axis]>center else 0
        left=[];right=[];low=[];high=[]
        for endpoint in endpoints:
            budget.add();_,side,index=endpoint;kind=disposition[index]
            if kind<0:left.append(endpoint)
            elif kind>0:right.append(endpoint)
            elif side==axis:low.append(endpoint)
            else:high.append(endpoint)
        r._need(bool(low),'candidate_interval_partition')
        # Filtering preserves the one initial endpoint sort; no per-node sort.
        budget.add(len(low)+len(high)+1)
        node=(center,tuple(low),tuple(reversed(high)))
        del endpoints,disposition,low,high
        return (*node,self._build(left,axis),self._build(right,axis))

    def _candidates(self, box):
        yield from self._range_candidates(box,self._tree(0),0)

    def _tree(self, axis):
        if axis not in self._ready:
            count=2*len(self.cells)
            self.budget.add(count+2*count*(max(2,count).bit_length()+1))
            endpoints=sorted((cell['bounds'][side],side,cell['index'])
                for cell in self.cells.values() for side in (axis,axis+2))
            tree=self._build(endpoints,axis)
            if axis==0:self.tree=tree
            else:self.y_tree=tree
            self._ready.add(axis)
        return self.tree if axis==0 else self.y_tree

    def _range_candidates(self, box, tree, axis):
        budget=self.budget
        def visit(node):
            budget.add()
            if node is None:return
            center,low,high,left,right=node
            if box[axis+2]<center:
                for endpoint in low:
                    budget.add()
                    if endpoint[0]>box[axis+2]:break
                    budget.add();yield endpoint[2]
                yield from visit(left)
            elif box[axis]>center:
                for endpoint in high:
                    budget.add()
                    if endpoint[0]<box[axis]:break
                    budget.add();yield endpoint[2]
                yield from visit(right)
            else:
                for endpoint in low:
                    budget.add(2);yield endpoint[2]
                yield from visit(left);yield from visit(right)
        yield from visit(tree)

    def _hits(self, box):
        axis=self.primary_axis;other=1-axis
        for index in self._range_candidates(box,self._tree(axis),axis):
            # Inclusive primary intervals discard only provably disjoint
            # cells; charge remaining incidences before the other AABB/SAT.
            self.budget.add(4);cell=self.cells[index];bounds=cell['bounds']
            if box[other+2]<bounds[other] or box[other]>bounds[other+2]:continue
            if _intersects(box,cell,self.budget):yield index

    def complete(self, index, ids):
        r._need(type(index) is int and index in self.cells,'candidate_cell_ref')
        r._need(isinstance(ids,list) and len(ids)<=len(self.words),'candidate_word_refs')
        self.budget.add(3*len(ids)+1)
        if index in self.unsafe or any(type(w) is not str for w in ids):return False
        if index not in self._sets:
            self.budget.add(len(self.inventory[index])+1)
            self._sets[index]=frozenset(self.inventory[index])
        supplied=set(ids)
        return len(ids)==len(self._sets[index]) and len(ids)==len(supplied) and supplied==self._sets[index]

    def envelope_owned(self, index):
        """One derived FULL inventory bbox query/cell, never an arbitrary subset."""
        self.budget.add()
        r._need(type(index) is int and index in self.cells,'candidate_cell_ref')
        if index in self._envelopes:return self._envelopes[index]
        if index in self.unsafe or not self.inventory[index]:return False
        ids=self.inventory[index]
        self.budget.add(5*len(ids)+1)
        box=r._bbox([self.words[wid] for wid in ids])
        first=None;hits=0
        for current in self._hits(box):
            self.budget.add();hits+=1
            if first is None:first=current
        self.budget.add(8)
        result=hits==1 and first==index and _contains(box,self.cells[index],self.strokes)
        self.budget.add();self._envelopes[index]=result
        return result


def _coalesce(anchors, words, geometry, budget, membership):
    budget.add(len(membership.cells))
    cells=list(membership.cells.values());strokes=geometry['strokes']
    budget.add(len(words)+len(cells)+len(anchors))
    wordmap={w['id']:w for w in words}
    by_index={c['index']:c for c in cells}
    groups={}
    for anchor in anchors:
        cell=_owner(anchor['bbox'],cells,strokes,budget)
        if cell is not None and anchor['side_stroke_indices']==cell['sides'][2:]:
            groups.setdefault((cell['index'],anchor['role']),[]).append(anchor)
    replaced,composites=set(),[]
    for (index,role),parts in groups.items():
        budget.add(sum(len(p['source_word_ids']) for p in parts))
        if len(parts)<2:
            continue
        ids=[wid for p in parts for wid in p['source_word_ids']]
        if len(ids)!=len(set(ids)) or len(ids)>12:
            continue
        if not membership.complete(index,ids) or not membership.envelope_owned(index):
            continue
        ordered,reason=r._ordered([wordmap[wid] for wid in ids])
        if reason or r._label(' '.join(w['text'] for w in ordered))!=role:
            continue
        cell=by_index[index]
        quote=r._quote(ordered,parts[0]['source_sha256'],parts[0]['local_page_zero_based'])
        positions={w['id']:i for i,w in enumerate(ordered)}
        parts=sorted(parts,key=lambda p:min(positions[wid] for wid in p['source_word_ids']))
        constituents=[]
        for part in parts:
            budget.add(len(r._canonical(part)))
            constituents.append({**copy.deepcopy(part),'native_line_identities':[list(k) for k in sorted({
                tuple(wordmap[wid]['ocr_identity'][:4]) for wid in part['source_word_ids']})]})
        witness={'geometry_cell_index':index,'side_stroke_indices':list(cell['sides']),
            'corner_source_pixel_witnesses':copy.deepcopy(cell['cell']['corner_source_pixel_witnesses']),
            'source_sha256':quote['source_sha256'],'local_page_zero_based':quote['local_page_zero_based'],
            'global_original_page':None,'frame_sha256':geometry['page']['raster_sha256'],'constituents':constituents}
        composites.append({'role':role,'side_stroke_indices':list(cell['sides'][2:]),
                           **quote,'composite_caption':witness})
        replaced.update(id(p) for p in parts)
    return [a for a in anchors if id(a) not in replaced]+composites


def _chain(cells, budget):
    budget.add(len(cells))
    by_left={};rights=set()
    for cell in cells:
        left,right=cell['sides'][2:]
        if left in by_left:
            return None
        by_left[left]=cell;rights.add(right)
    starts=set(by_left)-rights
    if len(starts)!=1:
        return None
    chain=[];seen=set();left=starts.pop()
    while left in by_left:
        budget.add()
        cell=by_left[left]
        if cell['index'] in seen:
            return None
        chain.append(cell);seen.add(cell['index']);left=cell['sides'][3]
    return chain if len(chain)==len(cells) and 2<=len(chain)<r.MAX_RULES else None


def _guide_annotations(words, geometry, headers, budget, membership):
    budget.add(len(membership.cells))
    cells=list(membership.cells.values());strokes=geometry['strokes'];contexts=[]
    for role in ('name','unit','quantity'):
        anchor=headers[role]['anchor']
        if anchor is None:
            return {}
        owner=_owner(anchor['bbox'],cells,strokes,budget)
        if owner is None or not membership.envelope_owned(owner['index']):
            return {}
        contexts.append((anchor,owner))
    bottoms={cell['sides'][1] for _,cell in contexts}
    if len(bottoms)!=1:
        return {}
    bottom=bottoms.pop();bands={}
    budget.add(len(cells))
    for cell in cells:
        if cell['sides'][0]==bottom:
            bands.setdefault(tuple(cell['sides'][:2]),[]).append(cell)
    result={}
    for pair,items in bands.items():
        chain=_chain(items,budget)
        if chain is None:
            continue
        budget.add(3*len(chain))
        boundaries={i for c in chain for i in c['sides'][2:]}
        if not all(set(anchor['side_stroke_indices'])<=boundaries
                   and r._header_above_band(anchor,pair,strokes) for anchor,_ in contexts):
            continue
        budget.add(len(chain));columns=[]
        bad=any(cell['index'] in membership.unsafe for cell in chain)
        for cell in chain:
            index=cell['index']
            ids=membership.inventory[index];budget.add(len(ids)+1)
            columns.append([membership.words[wid] for wid in ids])
        if any(len(ws)!=1 or ws[0]['text']!=str(i+1) or ws[0].get('input_issue')
               for i,ws in enumerate(columns[1:],1)):
            continue
        first=columns[0]
        complete=len(first)==1 and first[0]['text']=='1'
        incomplete=(not first or len(first)==1 and re.search(r'[0-9]',first[0]['text']) is None)
        if not complete and not incomplete or any(w.get('input_issue') for w in first):
            continue
        citations=[]
        for i,(cell,ws) in enumerate(zip(chain,columns)):
            budget.add(len(ws)+1)
            quote=r._quote(ws,geometry['page']['source_sha256'],geometry['page']['page']-1)
            citations.append({'geometry_cell_index':cell['index'],'source_V_stroke_pair':list(cell['sides'][2:]),
                'ordinal':i+1 if not bad and ws and ws[0]['text']==str(i+1) else None,**quote})
        result[pair]={'state':'uncertain' if bad else 'complete' if complete else 'incomplete',
            'source_H_stroke_pair':list(pair),
            'caption_cell_indices':[c['index'] for _,c in contexts], 'columns':citations,
            'source_word_ids':[w['id'] for ws in columns for w in ws],
            'reason':'source_cell_contacts_unresolved' if bad else None if complete else
                'first_column_unresolved_no_ordinal_invented',
            'financial_adoption':False,'calculation_eligible':False}
        if bad:
            result[pair]['uncertainty_evidence']=_guide_contacts(chain,membership,budget)
    return result


def _guide_contacts(chain, membership, budget):
    """References from the already charged membership pass, never a new fit.

    These are diagnostic citations. They do not assign a crossing word to the
    guide, change the canonical word partition, or certify an OCR value.
    """
    budget.add(len(chain))
    contacts={}
    for cell in chain:
        index=cell['index']
        for wid in membership.contacts[index]:
            budget.add(2)
            contacts.setdefault(wid,[]).append(index)
    budget.add(len(contacts))
    result=[]
    for wid,indices in contacts.items():
        word=membership.words[wid]
        budget.add(len(r._canonical(word))+len(indices)+3)
        reasons=[]
        if membership.ownership[wid] is None:reasons.append('no_unique_closed_cell_ownership')
        if word.get('input_issue'):reasons.append('unresolved_input_issue')
        if any(index in membership.unsafe for index in indices):reasons.append('unsafe_source_cell')
        result.append({'word':copy.deepcopy(word),'intersected_cell_indices':indices,
            'unique_cell_index':membership.ownership[wid],'reasons':reasons})
    return result


def _annotation_row(annotation, words, headers, source, page):
    fields={}
    for role in r.ROLES:
        anchor=headers[role]['anchor']
        fields[role]={**r._value([],role,anchor,source,page,'header_annotation_not_work'),
            'source_H_stroke_pair':list(annotation['source_H_stroke_pair']),
            'source_V_stroke_pair':None if anchor is None else list(anchor['side_stroke_indices'])}
    return {'kind':'header_annotation','source_H_stroke_pair':list(annotation['source_H_stroke_pair']),
        'source_word_ids':[w['id'] for w in words],'fields':fields,
        'unresolved_word_ids':[w['id'] for w in words],'diagnostics':[],
        'financial_adoption':False,'calculation_eligible':False,'header_annotation':annotation}


def construct(observation, geometry, *, deadline=None, max_work=r.MAX_WORK):
    """Pure generation3 builder; no I/O or active financial adoption."""
    import developaid_contract_scan_table_observations as tables
    tables._canonical(observation)
    if geometry is not None:
        tables._canonical(geometry)
    proposal=r._build_pending(observation,geometry,deadline=deadline,max_work=max_work,_candidate=True)
    return tables._seal(observation,geometry,proposal,_generation=GENERATION)


def validate(value, record, observation, *, _evidence=None):
    import developaid_contract_scan_table_observations as tables
    try:
        return tables._validate(value,record,observation,_candidate=True,_evidence=_evidence)
    except r.RoleLimit as exc:
        raise tables.TableLimit(str(exc)) from None
    except r.RoleProblem as exc:
        raise tables.TableProblem(str(exc)) from None


def preview(value, record, observation):
    """Explicit candidate-only DTO for existing pure presentation helpers."""
    entry=validate(value,record,observation)
    return {'source':{'sha256':record['sha256'],'filename':record.get('filename') or '',
                      'title':record.get('title') or ''}, 'proposal':entry['proposal'],
            'geometry':entry['geometry'],'geometry_evidence_encoding':entry['geometry_evidence_encoding'],
            'geometry_sha256':entry['geometry_sha256'],'geometry_cache_sha256':entry['geometry_cache_sha256'],
            'content_sha256':entry['content_sha256']}


def _unlabelled_band_references(proposal, observation, membership, budget):
    """Check complete row citations against the existing cell-contact index.

    This verifies stored WORD/border references only. It does not fit pixels,
    parse captions, assign a column role or reconstruct a financial value.
    """
    budget.add(len(proposal['header_roles'])+1)
    missing=all(header['state']=='unknown' and header['anchor'] is None
                for header in proposal['header_roles'].values())
    declared=proposal.get('layout')=='unlabelled_source_bands'
    if not declared and (not missing or not membership.cells):
        return
    r._need(declared and missing,'candidate_unlabelled_source_layout')
    header_ids=set()
    for header in proposal['header_roles'].values():
        budget.add(len(header['observations'])+1)
        for anchor in header['observations']:
            for part in (anchor,anchor.get('parent') or {}):
                ids=part.get('source_word_ids',[])
                r._need(isinstance(ids,list),'candidate_unlabelled_header_refs')
                budget.add(2*len(ids)+1)
                r._need(len(ids)<=len(membership.words)
                    and all(type(wid) is str and wid in membership.words for wid in ids)
                    and len(ids)==len(set(ids)),'candidate_unlabelled_header_refs')
                header_ids.update(ids)
    budget.add(3*len(membership.cells)+1)
    expected={}
    supported={}
    for index,cell in membership.cells.items():
        pair=tuple(cell['sides'][:2]);expected.setdefault(pair,[])
        contacts=membership.contacts[index]
        budget.add(4*len(contacts)+1)
        for wid in contacts:
            word=membership.words[wid]
            budget.add(8)
            if wid in header_ids or word.get('input_issue') or not _contains(word['box'],cell,membership.strokes):
                continue
            if wid not in supported:
                supported[wid]=pair
            elif supported[wid]!=pair:
                supported[wid]=None
    budget.add(3*len(observation['words'])+1)
    valid=[]
    for word in observation['words']:
        if not word.get('input_issue') and word['id'] not in header_ids:
            valid.append(word['id'])
        pair=supported.get(word['id'])
        if pair is not None:
            expected[pair].append(word['id'])
    rows=proposal['rows'];budget.add(3*len(rows)+1)
    r._need([tuple(row['source_H_stroke_pair']) for row in rows]==list(expected),
            'candidate_unlabelled_source_bands')
    for row in rows:
        ids=expected[tuple(row['source_H_stroke_pair'])]
        budget.add(3*len(ids)+len(r.ROLES)+1)
        r._need(row['kind']=='source_band_not_confirmed_work'
            and row['source_word_ids']==ids and row['unresolved_word_ids']==ids
            and all(field['state']=='unknown' and field['value'] is None
                and field['printed_decimal'] is None and field['source_word_ids']==[]
                and field['label_path']==[] and field['source_V_stroke_pair'] is None
                for field in row['fields'].values()),'candidate_unlabelled_row_citations')
    conservation=proposal.get('word_conservation');budget.add(len(valid)+1)
    r._need(isinstance(conservation,dict) and type(conservation.get('input')) is int
        and conservation['input']==len(observation['words'])
        and type(conservation.get('proposed_once')) is int and conservation['proposed_once']==0
        and conservation.get('header_source_ids')==sorted(header_ids)
        and conservation.get('annotation_source_ids')==[]
        and conservation.get('unresolved_body_ids')==sorted(valid),
        'candidate_unlabelled_word_conservation')


def _validate_lineage(proposal, geometry, observation, *, _evidence=None):
    """Bounded citation/reference checks; never fit, classify or parse roles."""
    budget=r._Budget(time.monotonic()+r.SECONDS,0,r.MAX_WORK)
    cells=_closed_cells(geometry,budget)
    membership=_CellMembership(cells,observation['words'],geometry['strokes'],geometry['page'],budget)
    budget.add(len(cells))
    by_cell={c['index']:c for c in cells}
    strokes=geometry['strokes'];p=observation['provenance'];words=membership.words
    _unlabelled_band_references(proposal,observation,membership,budget)
    def quote(value, *, nonempty=False):
        ids=value.get('source_word_ids')
        r._need(isinstance(ids,list) and len(ids)<=len(words), 'candidate_word_refs')
        budget.add(2*len(ids)+1)
        r._need(all(type(w) is str and w in words for w in ids)
            and len(ids)==len(set(ids)) and (bool(ids) or not nonempty), 'candidate_word_refs')
        budget.add(sum(len(words[w]['text']) for w in ids))
        expected=r._quote([words[w] for w in ids],p['source_sha256'],p['local_page_zero_based'])
        for key in ('source_sha256','local_page_zero_based','global_original_page',
                    'source_word_ids','raw_quote','bbox','order_reason','confidence_min'):
            r._need(r._canonical(value.get(key))==r._canonical(expected[key]), 'candidate_literal_citation')
        return ids
    def cell_ref(index):
        r._need(type(index) is int and index in by_cell, 'candidate_cell_ref')
        return by_cell[index]
    checked=set()
    def composite(anchor):
        if not isinstance(anchor,dict):
            return
        if anchor.get('parent') is not None:
            composite(anchor['parent'])
        whole=quote(anchor,nonempty=True)
        r._need(len(whole)<=12, 'candidate_caption_word_count')
        if 'composite_caption' not in anchor:
            budget.add(len(whole))
            r._need(len({tuple(words[w]['ocr_identity'][:4]) for w in whole})==1,
                    'candidate_caption_missing_closed_cell_witness')
            return
        witness=anchor['composite_caption']
        budget.add(len(anchor['source_word_ids'])+1)
        key=r._canonical(anchor)
        if key in checked:
            return
        checked.add(key);budget.add()
        r._need(isinstance(witness,dict) and set(witness)=={'geometry_cell_index','side_stroke_indices',
            'corner_source_pixel_witnesses','source_sha256','local_page_zero_based','global_original_page',
            'frame_sha256','constituents'}, 'candidate_composite_shape')
        cell=cell_ref(witness['geometry_cell_index'])
        r._need(r._canonical(witness['side_stroke_indices'])==r._canonical(cell['sides'])
            and r._canonical(witness['corner_source_pixel_witnesses'])==r._canonical(cell['cell']['corner_source_pixel_witnesses'])
            and anchor['side_stroke_indices']==cell['sides'][2:]
            and witness['source_sha256']==p['source_sha256']
            and type(witness['local_page_zero_based']) is int and witness['local_page_zero_based']==p['local_page_zero_based']
            and witness['global_original_page'] is None and witness['frame_sha256']==p['frame_sha256'],
            'candidate_composite_binding')
        parts=witness['constituents']
        r._need(isinstance(parts,list) and 2<=len(parts)<=12, 'candidate_composite_parts')
        ids=[]
        for part in parts:
            budget.add()
            expected_keys={'role','side_stroke_indices','source_sha256','local_page_zero_based',
                'global_original_page','source_word_ids','raw_quote','bbox','order_reason','confidence_min',
                'label_path','native_line_identities'}
            r._need(isinstance(part,dict) and set(part)==expected_keys
                and part['role']==anchor['role'].split('.')[-1]
                and r._canonical(part['side_stroke_indices'])==r._canonical(cell['sides'][2:])
                and part['label_path']==[], 'candidate_composite_part')
            current=quote(part,nonempty=True);ids.extend(current)
            r._need(len(ids)<=12, 'candidate_composite_word_coverage')
            budget.add(len(current))
            native=[list(k) for k in sorted({tuple(words[w]['ocr_identity'][:4]) for w in current})]
            r._need(len(native)==1 and r._canonical(part['native_line_identities'])==r._canonical(native)
                and _contains(part['bbox'],cell,strokes), 'candidate_composite_part')
        ordered,reason=r._ordered([words[w] for w in ids])
        r._need(len(ids)==len(set(ids)) and len(ids)<=12 and reason is None
            and [w['id'] for w in ordered]==whole, 'candidate_composite_word_coverage')
        r._need(membership.complete(cell['index'],whole), 'candidate_composite_complete_cell_words')
        r._need(membership.envelope_owned(cell['index']), 'candidate_composite_owner')
    headers=proposal['header_roles']
    for header in headers.values():
        for anchor in header['observations']:
            composite(anchor)
    annotation_ids=[]
    for row in proposal['rows']:
        budget.add(len(r.ROLES))
        for field in row['fields'].values():
            if field['source_word_ids']:
                quote(field,nonempty=True)
            if any(part.get('composite_caption') and part['confidence_min']<r.QUALITY for part in field['label_path']):
                r._need(field['quality']=='needs_review', 'candidate_confidence_upgrade')
        if row['kind']!='header_annotation':
            r._need('header_annotation' not in row, 'candidate_row_annotation')
            continue
        annotation=row.get('header_annotation')
        uncertain=isinstance(annotation,dict) and annotation.get('state')=='uncertain'
        r._need(isinstance(annotation,dict) and set(annotation)==({'state','source_H_stroke_pair',
            'caption_cell_indices','columns','source_word_ids','reason','financial_adoption','calculation_eligible'}
            | ({'uncertainty_evidence'} if uncertain else set()))
            and annotation['state'] in ('complete','incomplete','uncertain')
            and isinstance(annotation['source_H_stroke_pair'],list) and len(annotation['source_H_stroke_pair'])==2
            and all(type(i) is int for i in annotation['source_H_stroke_pair'])
            and annotation['source_H_stroke_pair']==row['source_H_stroke_pair']
            and annotation['financial_adoption'] is False and annotation['calculation_eligible'] is False,
            'candidate_annotation_shape')
        columns=annotation['columns']
        r._need(isinstance(columns,list) and 2<=len(columns)<r.MAX_RULES, 'candidate_annotation_columns')
        budget.add(len(columns))
        used,used_set,all_ids,boundaries=[],set(),[],set()
        for position,column in enumerate(columns):
            required={'geometry_cell_index','source_V_stroke_pair','ordinal','source_sha256',
                'local_page_zero_based','global_original_page','source_word_ids','raw_quote','bbox',
                'order_reason','confidence_min','label_path'}
            r._need(isinstance(column,dict) and set(column)==required and column['label_path']==[],
                    'candidate_annotation_column')
            cell=cell_ref(column['geometry_cell_index'])
            r._need(cell['index'] not in used_set and cell['sides'][:2]==row['source_H_stroke_pair']
                and r._canonical(column['source_V_stroke_pair'])==r._canonical(cell['sides'][2:])
                and (not used or by_cell[used[-1]]['sides'][3]==cell['sides'][2]),
                'candidate_annotation_chain')
            used.append(cell['index']);used_set.add(cell['index']);boundaries.update(cell['sides'][2:])
            ids=quote(column);r._need(len(ids)<=1, 'candidate_annotation_literal')
            if uncertain:
                budget.add(len(ids)+len(membership.inventory[cell['index']])+1)
                r._need(set(ids)==set(membership.inventory[cell['index']]),
                        'candidate_annotation_contained_cell_words')
            else:
                r._need(membership.complete(cell['index'],ids), 'candidate_annotation_complete_cell_words')
            ordinal=column['ordinal']
            if uncertain:
                r._need(ordinal is None and (position==0 and (not ids or words[ids[0]]['text']=='1'
                    or re.search(r'[0-9]',words[ids[0]]['text']) is None)
                    or position>0 and len(ids)==1 and words[ids[0]]['text']==str(position+1))
                    and not any(words[wid].get('input_issue') for wid in ids),
                    'candidate_annotation_uncertain_literal')
            elif annotation['state']=='incomplete' and position==0:
                r._need(ordinal is None and (not ids or re.search(r'[0-9]',words[ids[0]]['text']) is None),
                        'candidate_annotation_first_missing')
            else:
                r._need(type(ordinal) is int and ordinal==position+1 and len(ids)==1
                    and words[ids[0]]['text']==str(ordinal), 'candidate_annotation_ordinal')
            all_ids.extend(ids)
        if uncertain:
            r._need(any(index in membership.unsafe for index in used),
                    'candidate_annotation_uncertainty_missing')
            expected=_guide_contacts([by_cell[index] for index in used],membership,budget)
            r._need(r._canonical(annotation['uncertainty_evidence'])==r._canonical(expected),
                    'candidate_annotation_uncertainty_evidence')
        r._need(len(all_ids)==len(set(all_ids)) and annotation['source_word_ids']==all_ids
            and set(row['source_word_ids'])==set(all_ids) and set(row['unresolved_word_ids'])==set(all_ids)
            and row['diagnostics']==[], 'candidate_annotation_coverage')
        captions=annotation['caption_cell_indices']
        r._need(isinstance(captions,list) and len(captions)==3, 'candidate_annotation_caption_refs')
        for role,index in zip(('name','unit','quantity'),captions):
            anchor=headers[role]['anchor'];cell=cell_ref(index)
            r._need(anchor is not None and _contains(anchor['bbox'],cell,strokes)
                and membership.envelope_owned(index)
                and cell['sides'][1]==row['source_H_stroke_pair'][0]
                and set(anchor['side_stroke_indices'])<=boundaries
                and r._header_above_band(anchor,row['source_H_stroke_pair'],strokes),
                'candidate_annotation_caption_relation')
        r._need(annotation['reason']==('source_cell_contacts_unresolved' if uncertain else
            None if annotation['state']=='complete' else
            'first_column_unresolved_no_ordinal_invented'), 'candidate_annotation_reason')
        r._need(all(field['state']=='unknown' and field['value'] is None and field['printed_decimal'] is None
            and field['source_word_ids']==[] and field['reason']=='header_annotation_not_work'
            for field in row['fields'].values()), 'candidate_annotation_work_fields')
        annotation_ids.extend(all_ids)
    conservation=proposal.get('word_conservation')
    if conservation is not None:
        r._need(isinstance(conservation,dict) and conservation.get('annotation_source_ids')==sorted(annotation_ids),
                'candidate_annotation_conservation')
    if _evidence is not None:
        _evidence.update(geometry=geometry, membership=membership, observation=observation,
                         lineage_work=budget.used)


def annotation_text(annotation):
    if annotation['state']=='uncertain':
        return 'Возможная разметка граф (не определена): '+' | '.join(
            c['raw_quote'] or '—' for c in annotation['columns'])
    status='полная' if annotation['state']=='complete' else 'неполная'
    return 'Разметка граф ('+status+'): '+' | '.join(c['raw_quote'] or '—' for c in annotation['columns'])
