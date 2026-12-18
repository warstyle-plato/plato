"""One plain source catalogue and reversible bounded scan-comment views."""
from __future__ import annotations
import hashlib
import json

from openpyxl.comments import Comment
from openpyxl.styles import Alignment

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_observations as tables

SCHEMA='scan-shared-source-catalogue-v3'
COMMENT_SCHEMA='scan-evidence-ref-v3'
LEGACY_SCHEMA='scan-shared-source-catalogue-v2'
LEGACY_COMMENT_SCHEMA='scan-evidence-ref-v2'
ORDER_SCHEMA='scan-json-object-order-v1'
TITLE='Скан — каталог РДС'
CHUNK_CHARS=30000
CELL_CHARS=32767
KINDS=('word_source_note','word_line_audit','table_page_basis','header_annotation',
       'source_band_words','table_field_evidence')
_STATE='_developaid_scan_evidence_catalogue'


def _sha(raw):return hashlib.sha256(raw).hexdigest()
def _json(value):return json.dumps(value,ensure_ascii=False,allow_nan=False)


def _capture_order(value,budget):
    """Only dictionary key order, in canonical-key traversal; no source values."""
    key_sets=[];identifiers={};objects=[];pending=[value]
    while pending:
        budget.add();item=pending.pop()
        if type(item)is dict:
            budget.add(len(item)*(1+len(item).bit_length()))
            keys=tuple(item)
            if keys not in identifiers:
                identifiers[keys]=len(key_sets);key_sets.append(list(keys))
            objects.append(identifiers[keys])
            pending.extend(item[key] for key in reversed(sorted(item)))
        elif type(item)is list:
            budget.add(len(item));pending.extend(reversed(item))
    return {'schema':ORDER_SCHEMA,'key_sets':key_sets,'objects':objects}


def _restore_order(value,recipe,budget):
    """Rebuild the same typed JSON values with an explicit validated order."""
    cache._raw(value,budget,logical=True);cache._raw(recipe,budget,logical=True)
    if (type(recipe)is not dict or set(recipe)!={'schema','key_sets','objects'}
            or recipe['schema']!=ORDER_SCHEMA or type(recipe['key_sets'])is not list
            or type(recipe['objects'])is not list):raise ValueError('scan_evidence_json_order')
    key_sets=recipe['key_sets'];objects=recipe['objects']
    for keys in key_sets:
        budget.add(1+len(keys) if type(keys)is list else 1)
        if type(keys)is not list or any(type(key)is not str for key in keys) or len(set(keys))!=len(keys):
            raise ValueError('scan_evidence_json_order_keys')
    result=[None];pending=[(value,result,0)];position=0
    while pending:
        budget.add();item,parent,slot=pending.pop()
        if type(item)is dict:
            budget.add(len(item)*(1+len(item).bit_length()))
            if position>=len(objects):raise ValueError('scan_evidence_json_order_count')
            index=objects[position];position+=1
            if type(index)is not int or not 0<=index<len(key_sets):raise ValueError('scan_evidence_json_order_index')
            keys=key_sets[index]
            if set(keys)!=set(item):raise ValueError('scan_evidence_json_order_members')
            output={key:None for key in keys};parent[slot]=output
            pending.extend((item[key],output,key) for key in reversed(sorted(item)))
        elif type(item)is list:
            budget.add(len(item));output=[None]*len(item);parent[slot]=output
            pending.extend((item[index],output,index) for index in range(len(item)-1,-1,-1))
        else:parent[slot]=item
    if position!=len(objects):raise ValueError('scan_evidence_json_order_count')
    return result[0]


def _charge(book,count,problem):
    used=getattr(book,'_developaid_scan_review_text_chars',0)
    if type(used)is not int or used<0 or used+count>quotes.MAX_TEXT:
        raise problem('Текст проверки скана превышает допустимый объём.')
    book._developaid_scan_review_text_chars=used+count


class WordNotes:
    """Exact original WORD comment equations, shared by writer and decoder."""
    def __init__(self,quote):
        self.quote=quote
        self.assignments={a['word_id']:a for a in quote['assignments']}
        self.fragments={f['cell_id']:f for f in quote['cell_fragments']}
        self.words={w['id']:w for w in quote['words']}

    def conflicts(self,line):
        return {self.assignments[wid].get('cell_id'):
            self.fragments[self.assignments[wid]['cell_id']]['order_reason']
            for wid in line['source_word_ids'] if self.assignments[wid].get('cell_id') in self.fragments
            and self.fragments[self.assignments[wid]['cell_id']].get('order_reason')}

    def source(self):
        quote=self.quote;p=quote['provenance']
        return ('Номер страницы общего исходного документа не установлен. '
            'Диапазон страниц в имени файла не использован.\n'+
            '\n'.join(key+': '+str(value) for key,value in p.items())+
            '\nreader_result_sha256: '+str(quote['reader_result_sha256'])+
            '\nordering_result_sha256: '+str(quote['ordering_result_sha256'])+
            '\nlaunch_evidence: '+quote['launch_evidence'])

    def line(self,index):
        if type(index)is not int or not 0<=index<len(self.quote['lines']):
            raise ValueError('scan_evidence_line_index')
        line=self.quote['lines'][index];ids=line['source_word_ids']
        return _json({'native_line_identity':line['native_line_identity'],
            'original_word_ids':ids,'candidate_word_ids':line['ordered_word_ids'],
            'order_reason':line['order_reason'],'cell_order_limitations':self.conflicts(line),
            'words':[self.words[wid] for wid in ids],
            'assignments':[self.assignments[wid] for wid in ids]})


class TableNotes:
    """Exact original table audit equations; no role/value inference."""
    def __init__(self,source_sha,proposal,relation):
        self.source,self.proposal,self.relation=source_sha,proposal,relation
        paths=[];self.path_ids={}
        for row in proposal.get('rows') or []:
            for field in row['fields'].values():
                path=field.get('label_path')
                if path:
                    key=json.dumps(path,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':'))
                    if key not in self.path_ids:self.path_ids[key]=len(paths);paths.append(path)
        self.catalogue=({'schema':'scan-field-label-path-catalogue-v1','source_sha256':source_sha,
            'local_page_zero_based':proposal['local_page_zero_based'],'label_paths':paths} if paths else None)
        self.catalogue_sha=quotes.digest(self.catalogue) if self.catalogue else None
        self.relation_sha=quotes.digest(relation) if relation else None

    def basis(self):
        value={}
        if self.catalogue:value.update(label_path_catalogue_sha256=self.catalogue_sha,
                                       label_path_catalogue=self.catalogue)
        if self.relation:value.update(continuation_sha256=self.relation_sha,continuation=self.relation)
        return _json(value) if value else ''

    def row(self,index):
        if type(index)is not int or not 0<=index<len(self.proposal['rows']):
            raise ValueError('scan_evidence_row_index')
        return self.proposal['rows'][index]

    def annotation(self,index):
        p=self.proposal;row=self.row(index)
        return _json({'source_sha256':self.source,'local_page_zero_based':p['local_page_zero_based'],
            'global_original_page':None,'header_annotation':row['header_annotation'],
            'word_observation_sha256':p['word_observation_sha256'],
            'geometry_observation_sha256':p.get('geometry_observation_sha256')})

    def band(self,index,words):
        p=self.proposal;row=self.row(index)
        return _json({'source_sha256':self.source,'local_page_zero_based':p['local_page_zero_based'],
            'global_original_page':None,'source_H_stroke_pair':row['source_H_stroke_pair'],
            'source_word_ids':row['source_word_ids'],'unresolved_word_ids':row['unresolved_word_ids'],
            'words':words,'order_reason':'source_role_and_order_unconfirmed',
            'word_observation_sha256':p['word_observation_sha256'],
            'geometry_observation_sha256':p.get('geometry_observation_sha256')})

    def field(self,index,role):
        p=self.proposal;row=self.row(index)
        if type(role)is not str or role not in row['fields']:raise ValueError('scan_evidence_field_role')
        original=row['fields'][role]
        note={'source_sha256':self.source,'local_page_zero_based':p['local_page_zero_based'],
            'global_original_page':None,'field_role':role,'evidence':original,
            'word_observation_sha256':p['word_observation_sha256'],
            'geometry_observation_sha256':p.get('geometry_observation_sha256')}
        if original.get('label_path'):
            key=json.dumps(original['label_path'],ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':'))
            note['evidence']={key:value for key,value in original.items() if key!='label_path'}
            note.update(evidence_encoding='field-label-path-reference-v1',
                label_path_reference={'catalogue_sha256':self.catalogue_sha,'index':self.path_ids[key]})
        if self.relation and self.relation['state']=='proposed' and role in self.relation['rows'][index]:
            note['continuation']={'relation_sha256':self.relation_sha,'field':self.relation['rows'][index][role]}
        return _json(note)


class _Decoder:
    """One private page_views generator/source preimage, ONE shared ledger."""
    def __init__(self,read_entry):
        self.read_entry=read_entry;self.budget=cache._Budget()
        self.entries={};self.preimages={};self.iterators={};self.pages={};self.word_notes={};self.table_notes={}

    def entry(self,identifier,sha):
        key=(identifier,sha)
        if key not in self.entries:
            kind,literal=self.read_entry(identifier,sha)
            if sha in self.preimages:
                prior_kind,prior_literal,value=self.preimages[sha]
                if (kind,literal)!=(prior_kind,prior_literal):raise ValueError('scan_evidence_preimage_changed')
            else:
                value=json.loads(literal) if kind=='source' else literal
                if kind=='source':
                    if set(value)!={'proposal','record'} or value['proposal']['source_sha256']!=value['record']['sha256']:
                        raise ValueError('scan_evidence_source_binding')
                self.preimages[sha]=(kind,literal,value)
            self.entries[key]=(kind,value)
        return self.entries[key]

    def page(self,key,page):
        kind,value=self.entry(*key)
        if kind!='source' or type(page)is not int:raise ValueError('scan_evidence_source_view')
        token=key[1]  # Actual verified immutable preimage, not a claimed hash cache.
        if token not in self.iterators:
            self.iterators[token]=cache.page_views(value['record'],_budget=self.budget)
        while (token,page) not in self.pages:
            try:word,table=next(self.iterators[token])
            except StopIteration:raise ValueError('scan_evidence_source_page') from None
            local=word['provenance']['local_page_zero_based']
            self.pages[token,local]=(word,table)
        return self.pages[token,page]

    def word(self,key,page):
        token=(key[1],page)
        if token not in self.word_notes:
            word,_=self.page(key,page);self.budget.add(4*len(word['words'])+1)
            self.word_notes[token]=WordNotes(word)
        return self.word_notes[token]

    def table(self,key,page):
        token=(key[1],page)
        if token not in self.table_notes:
            _,table=self.page(key,page);_,source=self.entry(*key)
            component=source['proposal']['component'];relation=None
            if component is not None:
                # Existing normalized selected-view bounds, not whole expansion.
                tables._canonical(component)
                positions=[i for i,p in enumerate(component['pages']) if p['local_page_zero_based']==page]
                if len(positions)!=1:raise ValueError('scan_evidence_component_page')
                relations=[x['value'] for x in component['source_catalogue']['continuations']
                           if x['page_ref']==positions[0]]
                if len(relations)>1:raise ValueError('scan_evidence_continuation')
                relation=relations[0] if relations else None
            elif table['proposal'].get('layout') == 'unlabelled_source_bands':
                # RDS normalization can be unavailable while table previews still
                # have a continuation. Rebuild only from validated page operands.
                from developaid_contract_scan_continuation import derive
                prior=max((n for (sha,n),(_,t) in self.pages.items()
                           if sha==key[1] and n<page and t is not None),default=None)
                if prior is not None:
                    left,right={},{}
                    word,previous=self.pages[key[1],prior]
                    first=tables._preview_entry(previous,source['record'],word,_evidence=left)
                    word,_=self.pages[token]
                    second=tables._preview_entry(table,source['record'],word,_evidence=right)
                    if left and right:
                        relation,used=derive(left,right,first,second)
                        self.budget.add(used)
            self.budget.add(1+sum(len(row['fields']) for row in table['proposal']['rows']))
            self.table_notes[token]=TableNotes(source['record']['sha256'],table['proposal'],relation)
        return self.table_notes[token]

    def note(self,key,selector):
        self.budget.add()
        if not isinstance(selector,list) or not selector or type(selector[0])is not int:
            raise ValueError('scan_evidence_selector')
        kind=selector[0]
        if kind==0 and len(selector)==2:return self.word(key,selector[1]).source()
        if kind==1 and len(selector)==3:return self.word(key,selector[1]).line(selector[2])
        if kind==2 and len(selector)==2:return self.table(key,selector[1]).basis()
        if kind==3 and len(selector)==3:return self.table(key,selector[1]).annotation(selector[2])
        if kind==4 and len(selector)==3:
            note=self.table(key,selector[1]);words=self.word(key,selector[1]).words
            return note.band(selector[2],[words[wid] for wid in note.row(selector[2])['source_word_ids']])
        if kind==5 and len(selector)==4:return self.table(key,selector[1]).field(selector[2],selector[3])
        raise ValueError('scan_evidence_selector')


class _Catalogue:
    def __init__(self,book, *, text,problem,notice):
        if TITLE in book.sheetnames:raise problem('Сохранённый каталог нельзя дополнять с новым счётчиком объёма.')
        self.book,self.text,self.problem=book,text,problem
        self.sheet=book.create_sheet(TITLE);self.next_row=3;self.entries={};self.sources={};self.raw_ids={};self.order_ids={}
        self.decoder=_Decoder(self.read_entry)
        self.put(1,1,notice);self.put(1,2,SCHEMA)
        self.put(2,1,'JSON UTF-8: соединить фрагменты столбца C по порядку для каждого источника.')
        self.put(2,2,json.dumps(list(KINDS),ensure_ascii=False,separators=(',',':')))
        for column,label in enumerate(('SHA256 записи','SHA256 фрагмента','Вид','Фрагментов','Символов','Байт UTF-8'),4):
            self.put(2,column,label)

    def put(self,row,column,value):
        literal=self.text(value);_charge(self.book,len(literal),self.problem)
        cell=self.sheet.cell(row,column,literal);cell.data_type='s'
        return cell

    def add(self,identifier,kind,literal):
        if len(literal)>quotes.MAX_TEXT:raise self.problem('Каталог проверки скана превышает допустимый размер.')
        if identifier in self.entries:
            if self.entries[identifier]!=(kind,literal):raise self.problem('Исходный каталог проверки скана изменился.')
            return _sha(literal.encode('utf-8'))
        raw=literal.encode('utf-8');digest=_sha(raw);count=(len(literal)+CHUNK_CHARS-1)//CHUNK_CHARS
        for index,start in enumerate(range(0,len(literal),CHUNK_CHARS)):
            chunk=literal[start:start+CHUNK_CHARS]
            values=(str(identifier),str(index),chunk,digest,_sha(chunk.encode('utf-8')),kind,
                    str(count),str(len(literal)),str(len(raw)))
            for column,value in enumerate(values,1):self.put(self.next_row,column,value)
            self.next_row+=1
        self.entries[identifier]=(kind,literal)
        return digest

    def read_entry(self,identifier,sha):
        kind,literal=self.entries[identifier]
        if _sha(literal.encode('utf-8'))!=sha:raise ValueError('scan_evidence_entry_sha')
        return kind,literal

    def source_handle(self,source_sha,page,operand,kind,relation=None):
        for identifier,key in self.sources.items():
            _,source=self.decoder.entry(*key)
            if source['record']['sha256']!=source_sha:continue
            word,table=self.decoder.page(key,page)
            actual=word if kind=='word' else table['proposal']
            if tables._canonical(actual)!=tables._canonical(operand):continue
            if kind=='table' and tables._canonical(self.decoder.table(key,page).relation)!=tables._canonical(relation):continue
            return key
        raise self.problem('Свидетельства комментария не совпали с полным исходным каталогом.')

    def reference(self,key,selector,note):
        # Fund the exact selected output under the same native per-view and
        # operation guards; no JSON/string/numeric conversion is inferred.
        cache._raw(note,self.decoder.budget,logical=True)
        actual=self.decoder.note(key,selector)
        order=None
        if actual!=note:
            # A canonical source payload preserves values/types, not insertion
            # order of separately derived preview dictionaries. Store ONLY that
            # formatting order; it is never a substitute source operand.
            cache._raw(actual,self.decoder.budget,logical=True)
            try:expected,value=json.loads(note),json.loads(actual)
            except (ValueError,TypeError):
                raise self.problem('Комментарий не восстанавливается из исходного каталога.') from None
            if cache._raw(expected,self.decoder.budget,logical=True)!=cache._raw(value,self.decoder.budget,logical=True):
                raise self.problem('Комментарий не восстанавливается из исходного каталога.')
            recipe=_capture_order(expected,self.decoder.budget)
            if _json(_restore_order(value,recipe,self.decoder.budget))!=note:
                raise self.problem('Комментарий не восстанавливается из исходного каталога.')
            raw=cache._raw(recipe,self.decoder.budget,logical=True)
            identifier=self.order_ids.get(raw)
            if identifier is None:
                identifier='order:'+str(len(self.order_ids));self.order_ids[raw]=identifier
            order=[identifier,self.add(identifier,'json_order',raw.decode('utf-8'))]
        return json.dumps([COMMENT_SCHEMA,key[0],key[1],selector,_sha(note.encode('utf-8')),order],
                          ensure_ascii=False,separators=(',',':'))

    def raw_reference(self,note):
        cache._raw(note,self.decoder.budget,logical=True)
        canonical=json.dumps(note,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8')
        identifier=self.raw_ids.get(canonical)
        if identifier is None:
            identifier='comment:'+str(len(self.raw_ids));self.raw_ids[canonical]=identifier
        sha=self.add(identifier,'comment',note)
        return json.dumps([COMMENT_SCHEMA,identifier,sha,None,_sha(note.encode('utf-8')),None],separators=(',',':'))


def prepare_sources(book,checked, *, encoder,text,problem,notice):
    if checked is None or not checked['bundle']['sources']:return
    catalogue=getattr(book,_STATE,None)
    if catalogue is None:
        catalogue=_Catalogue(book,text=text,problem=problem,notice=notice);setattr(book,_STATE,catalogue)
    payloads=tuple(encoder({'proposal':item,'record':checked['records'][index]}).decode('utf-8')
                   for index,item in enumerate(checked['bundle']['sources']))
    if hasattr(catalogue,'source_preimage') and catalogue.source_preimage!=payloads:
        raise problem('Полный исходный каталог изменился во время формирования файла.')
    catalogue.source_preimage=payloads
    for index,literal in enumerate(payloads):
        sha=catalogue.add(index,'source',literal);catalogue.sources[index]=(index,sha)


def attach_word(book,source,quote):
    catalogue=getattr(book,_STATE,None)
    if catalogue is None or not catalogue.sources:return None
    try:return catalogue.source_handle(source['sha256'],quote['provenance']['local_page_zero_based'],quote,'word')
    except (cache.CacheProblem,tables.TableProblem) as exc:
        raise catalogue.problem('Исходные свидетельства комментария недоступны: '+str(exc)) from None


def attach_table(book,source,item):
    catalogue=getattr(book,_STATE,None)
    if catalogue is None or not catalogue.sources:return None
    try:return catalogue.source_handle(source['sha256'],item['proposal']['local_page_zero_based'],
        item['proposal'],'table',item.get('continuation'))
    except (cache.CacheProblem,tables.TableProblem) as exc:
        raise catalogue.problem('Исходные свидетельства комментария недоступны: '+str(exc)) from None


def _write(book,sheet,row,column,value, *, text,problem,note='',reference=None):
    if TITLE in book.sheetnames and not hasattr(book,_STATE):
        raise problem('Сохранённый каталог нельзя дополнять с новым счётчиком объёма.')
    value=text(value)
    if not isinstance(note,str):raise problem('Основание комментария не является текстом.')
    catalogue=getattr(book,_STATE,None)
    if note and reference is not None:
        if catalogue is None:raise problem('Исходный каталог комментария не найден.')
        note=catalogue.reference(reference[0],reference[1],note)
    elif note and catalogue is not None and catalogue.sources:
        raise problem('Комментарий не связан с исходным каталогом.')
    elif len(note)>CELL_CHARS:
        if catalogue is None:
            catalogue=_Catalogue(book,text=text,problem=problem,notice=quotes.NOTICE);setattr(book,_STATE,catalogue)
        note=catalogue.raw_reference(note)
    note=text(note);_charge(book,len(value)+len(note),problem)
    cell=sheet.cell(row,column,value);cell.data_type='s'
    if note:cell.comment=Comment(note,'DevelopAid')
    return cell


def write(book,sheet,row,column,value, *, text,problem,note='',reference=None):
    try:return _write(book,sheet,row,column,value,text=text,problem=problem,note=note,reference=reference)
    except (cache.CacheProblem,tables.TableProblem) as exc:
        raise problem('Исходные свидетельства комментария недоступны: '+str(exc)) from None


class CommentReader:
    """Offline reversible audit views, never financial/source adoption."""
    def __init__(self,book):
        sheet=book[TITLE]
        if sheet.cell(1,2).value not in (SCHEMA,LEGACY_SCHEMA):raise ValueError('scan_evidence_schema')
        self.decoder=_Decoder(self._read);self.rows=[];characters=0
        # Freeze one private actual catalogue preimage for this read operation.
        # A subsequent operation uses a new reader, never a claimed SHA cache.
        for row in range(3,sheet.max_row+1):
            self.decoder.budget.add(10)
            values=tuple(sheet.cell(row,col).value for col in range(1,10))
            if any(type(value)is not str for value in values):raise ValueError('scan_evidence_chunk_type')
            characters+=sum(map(len,values))
            if characters>quotes.MAX_TEXT:raise ValueError('scan_evidence_catalogue_text')
            self.decoder.budget.add(sum(len(value.encode('utf-8'))//64 for value in values))
            self.rows.append(values)
        self.rows=tuple(self.rows)

    def _read(self,identifier,sha):
        chunks=[];kind=None;count=chars=size=None
        for values in self.rows:
            self.decoder.budget.add()
            if values[0]!=str(identifier):continue
            if (values[3]!=sha or values[1]!=str(len(chunks)) or type(values[2])is not str
                    or len(values[2])>CHUNK_CHARS or _sha(values[2].encode('utf-8'))!=values[4]):
                raise ValueError('scan_evidence_chunk_binding')
            for v in values[6:]:
                if type(v)is not str or not v.isascii() or not v.isdecimal() or len(v)>9:
                    raise ValueError('scan_evidence_entry_size')
            current=(values[5],int(values[6]),int(values[7]),int(values[8]))
            if kind is None:kind,count,chars,size=current
            if (current!=(kind,count,chars,size) or kind not in ('source','comment','json_order')
                    or not 0<chars<=quotes.MAX_TEXT or not 0<size<=4*quotes.MAX_TEXT):
                raise ValueError('scan_evidence_entry_binding')
            chunks.append(values[2])
        literal=''.join(chunks)
        if len(chunks)!=count or len(literal)!=chars or len(literal.encode('utf-8'))!=size or _sha(literal.encode('utf-8'))!=sha:
            raise ValueError('scan_evidence_entry_sha')
        return kind,literal

    def resolve(self,note):
        try:ref=json.loads(note)
        except (ValueError,TypeError):return note
        if not isinstance(ref,list) or not ref or ref[0] not in (COMMENT_SCHEMA,LEGACY_COMMENT_SCHEMA):return note
        if ref[0]==LEGACY_COMMENT_SCHEMA and len(ref)==5:ref=[*ref,None]
        elif ref[0]!=COMMENT_SCHEMA or len(ref)!=6:raise ValueError('scan_evidence_reference')
        _,identifier,sha,selector,value_sha,order=ref;key=(identifier,sha)
        if ((type(identifier)is not int or identifier<0) and
                (type(identifier)is not str or not identifier.startswith('comment:') or not identifier[8:].isdecimal())):
            raise ValueError('scan_evidence_entry_identifier')
        if any(type(value)is not str or not quotes.SHA.fullmatch(value) for value in (sha,value_sha)):
            raise ValueError('scan_evidence_reference_sha')
        kind,value=self.decoder.entry(*key)
        actual=value if kind=='comment' and selector is None else self.decoder.note(key,selector)
        if order is not None:
            if (kind!='source' or type(order)is not list or len(order)!=2 or type(order[0])is not str
                    or not order[0].startswith('order:') or not order[0][6:].isdecimal()
                    or type(order[1])is not str or not quotes.SHA.fullmatch(order[1])):
                raise ValueError('scan_evidence_order_reference')
            order_kind,literal=self.decoder.entry(*order)
            if order_kind!='json_order':raise ValueError('scan_evidence_order_reference')
            cache._raw(actual,self.decoder.budget,logical=True)
            actual=_json(_restore_order(json.loads(actual),json.loads(literal),self.decoder.budget))
        cache._raw(actual,self.decoder.budget,logical=True)
        if _sha(actual.encode('utf-8'))!=value_sha:raise ValueError('scan_evidence_value_sha')
        return actual


def resolve_comment(book,note):
    try:ref=json.loads(note)
    except (ValueError,TypeError):return note
    if not isinstance(ref,list) or not ref or ref[0] not in (COMMENT_SCHEMA,LEGACY_COMMENT_SCHEMA):return note
    reader=getattr(book,'_developaid_scan_comment_reader',None)
    if reader is None:reader=CommentReader(book);book._developaid_scan_comment_reader=reader
    return reader.resolve(note)
