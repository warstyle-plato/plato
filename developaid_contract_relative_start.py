"""Quoted relative-GPR start conditions, never dates or an active schedule.

This separate derived component leaves both old schedules and human decisions
unchanged. Text interpretation does not establish that an event has occurred.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

LEGACY_FIELD = 'relative_start_condition_observation'
FIELD = 'relative_start_condition_observation_v2'
WITNESS_FIELD = 'relative_start_native_text_witness'
PARSED_FIELD = '_relative_start_native_texts'
SCHEMA = 'contract-relative-start-condition-observation-v2'
PROPOSAL_SCHEMA = 'contract-relative-start-condition-proposals-v2'
WITNESS_SCHEMA = 'contract-relative-start-native-text-witness-v1'
VERSION = 2
WITNESS_VERSION = 1
MAX_WITNESS_BYTES = 1024**2
MAX_TEXT = 2 * 1024**2
MAX_CONDITIONS = 128
NOTICE = ('Условия начала прочитаны для проверки. Действующий ГПР и указанные ранее даты сохранены. '
          'Эти предложения не меняют план, факт и прогноз и не подтверждают наступление событий.')
UNKNOWN = ('Календарные даты по этому предложению не определены: наступление событий и '
           'база отсчёта шкалы не подтверждены. Ранее указанные даты сюда не подставлялись.')
EVENT_LABELS = {'signed_site_handover': 'подписание акта передачи площадки',
    'paid_advance': 'оплата аванса', 'contract_conclusion': 'заключение договора',
    'work_permit_received': 'получение ордера на работы'}


class ConditionProblem(ValueError):
    pass


def _need(value):
    if not value:
        raise ConditionProblem('Происхождение предложения условий начала ГПР не подтверждено; прежний график сохранён.')


def _hash_text(value):
    try:
        return hashlib.sha256(value.encode()).hexdigest()
    except (UnicodeError, AttributeError) as exc:
        raise ConditionProblem('Текст условия начала не сериализуется без потери символов.') from exc


def _bounded_bytes(value, *, max_bytes, text_limit, serialize=True):
    """Account exact UTF8 JSON size before serialization or a full operand copy."""
    def limit(condition, reason):
        if not condition:
            raise ConditionProblem('Проверка текстового свидетельства ГПР остановлена: '+reason+'. Прежний график сохранён.')
    pending, nodes, characters, size = [(value,0)], 0, 0, 0
    while pending:
        item,depth = pending.pop();nodes += 1
        limit(nodes <= 100_000 and depth <= 32,'превышен предел 100000 узлов или глубины 32')
        if type(item) is dict:
            _need(len(item) <= 100_000 and all(type(k) is str for k in item))
            limit(nodes+len(pending)+2*len(item) <= 100_000,'превышен предел 100000 узлов')
            size += 2+max(0,len(item)-1)+len(item)
            pending.extend((v,depth+1) for pair in item.items() for v in pair)
        elif type(item) is list:
            limit(nodes+len(pending)+len(item) <= 100_000,'превышен предел 100000 узлов')
            size += 2+max(0,len(item)-1)
            pending.extend((v,depth+1) for v in item)
        elif type(item) is str:
            characters += len(item)
            limit(text_limit is None or characters <= text_limit,'превышен предел текста 2 МиБ')
            limit(len(item)+size+2 <= max_bytes,'JSON превышает '+str(max_bytes//1024)+' КиБ')
            size += 2
            for char in item:
                code=ord(char)
                _need(not 0xD800 <= code <= 0xDFFF)
                size += (2 if char in '"\\\b\f\n\r\t' else 6 if code < 32 else
                         1 if code < 128 else 2 if code < 2048 else 3 if code < 65536 else 4)
                limit(size <= max_bytes,'JSON превышает '+str(max_bytes//1024)+' КиБ')
        elif item is None:
            size += 4
        elif type(item) is bool:
            size += 4 if item else 5
        elif type(item) is int:
            _need(item.bit_length() <= 4096);size += len(str(item))
        elif type(item) is float:
            _need(math.isfinite(item));size += len(json.dumps(item))
        else:
            _need(False)
        limit(size <= max_bytes,'JSON превышает '+str(max_bytes//1024)+' КиБ')
    if not serialize:
        return None
    raw=json.dumps(value,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()
    _need(len(raw)==size and len(raw)<=max_bytes)
    return raw


def _witness_bytes(value):
    return _bounded_bytes(value,max_bytes=MAX_WITNESS_BYTES,text_limit=MAX_TEXT)


def _record_bound(record):
    import developaid_contract_gpr as gpr
    try:
        # Retained document metadata has its existing4MiB cap. The2MiB
        # native-text cap is applied separately to the new witness operand.
        _bounded_bytes(record,max_bytes=gpr.READ_MAX_BYTES,text_limit=None,serialize=False)
    except ConditionProblem as exc:
        raise gpr.ReadObservationProblem('Метаданные документа превышают 4 МиБ или предел структуры; прежний разбор сохранён.') from exc


def native_text_operand(texts):
    _need(type(texts) is list and 0 < len(texts) <= 300 and all(type(t) is str for t in texts))
    return json.loads(_witness_bytes(texts))


def _condition(quote):
    """Closed positive grammar; extra, negated or incomplete language stays unknown."""
    text = re.sub(r'\s+', ' ', quote).strip().lstrip('*').strip().rstrip('.').casefold()
    text = re.sub('[–—]', '-', text)
    event = lambda kind: {'op': 'event', 'kind': kind}
    handover = r'подписания сторонами акта (?:приема-передачи|передачи) строительной площадки'
    prefix = r'срок начала работ\s*[-:]\s*(?:с\s+)?дат[аы]\s+'
    expression, scope = None, 'schedule'
    if re.fullmatch(prefix + handover, text):
        expression = event('signed_site_handover')
    elif re.fullmatch(prefix + r'оплаты аванса и ' + handover, text):
        expression = {'op': 'all', 'operands': [event('paid_advance'), event('signed_site_handover')]}
    elif re.fullmatch(prefix + r'заключения договора,? но не ранее получения ордера на работы', text):
        expression = {'op': 'later_of', 'operands': [event('contract_conclusion'), event('work_permit_received')]}
    elif re.fullmatch(r'срок начала строительно-монтажных работ:\s*дата ' + handover, text):
        expression, scope = event('signed_site_handover'), 'construction'
    elif re.fullmatch(r'начало приобретения оборудования и материалов\s*-\s*дата оплаты аванса по договору', text):
        expression, scope = event('paid_advance'), 'procurement'
    return {'state': 'proposed' if expression else 'unknown', 'scope': scope,
        'expression': expression, 'calendar_date': None,
        'reason': UNKNOWN if expression else 'Условие начала сохранено цитатой, но его смысл не распознан однозначно. '+UNKNOWN}


def _start_line(quote):
    # Strip the prefix once; adjacent whitespace quantifiers can otherwise
    # backtrack quadratically on a long empty source line.
    text = quote.lstrip().removeprefix('*').lstrip()
    return re.match(r'^(?:срок\s+начала\b|начало\s+приобретения\b)', text, re.I)


def expression_label(expression):
    if not expression:
        return 'Основание начала не определено'
    if expression['op'] == 'event':
        return EVENT_LABELS[expression['kind']]
    prefix = 'Все условия должны наступить: ' if expression['op'] == 'all' else 'Не ранее более позднего события: '
    return prefix + '; '.join(expression_label(item) for item in expression['operands'])


def propose(texts, pages):
    """Pure held-text input; page numbers are actual one-based schedule pages."""
    _need(type(texts) is list and 0 < len(texts) <= 300 and all(type(t) is str for t in texts))
    _need(sum(map(len, texts)) <= MAX_TEXT)
    _need(type(pages) is list and pages and all(type(p) is int and 1 <= p <= len(texts) for p in pages)
          and pages == sorted(set(pages)))
    conditions, witnesses = [], []
    for page in pages:
        text = texts[page-1]
        page_hash = _hash_text(text)
        witnesses.append({'page': page, 'text_sha256': page_hash})
        for line, quote in enumerate(text.splitlines(), 1):
            if not _start_line(quote):
                continue
            _need(len(quote) <= 8000 and len(conditions) < MAX_CONDITIONS)
            conditions.append({'quote': quote, 'source': {'page': page, 'text_line': line,
                'page_text_sha256': page_hash, 'quote_sha256': _hash_text(quote)}, **_condition(quote)})
    result = {'schema': PROPOSAL_SCHEMA, 'reader_version': VERSION,
        'schedule_page_texts': witnesses, 'conditions': conditions,
        'reason': UNKNOWN if conditions else 'В прочитанных страницах ГПР не найдено однозначного условия начала. '+UNKNOWN,
        'calendar_date': None, 'state': 'pending_source_review', 'financial_adoption': False}
    _validate_proposal_shape(result, len(texts), pages)
    return result


def _validate_proposal_shape(value, count, pages):
    import developaid_contract_gpr as gpr
    gpr._read_bytes(value)
    _need(type(count) is int and 0 < count <= 300)
    _need(type(value) is dict and set(value) == {'schema','reader_version','schedule_page_texts',
        'conditions','reason','calendar_date','state','financial_adoption'})
    _need(value['schema'] == PROPOSAL_SCHEMA and type(value['reader_version']) is int
          and value['reader_version'] == VERSION and value['state'] == 'pending_source_review'
          and value['financial_adoption'] is False and value['calendar_date'] is None)
    witnesses = value['schedule_page_texts']
    _need(type(pages) is list and pages and all(type(p) is int and 1 <= p <= count for p in pages)
          and pages == sorted(set(pages)) and type(witnesses) is list and len(witnesses) == len(pages))
    for item, page in zip(witnesses, pages):
        _need(type(item) is dict and set(item) == {'page','text_sha256'} and type(item['page']) is int
              and item['page'] == page and type(item['text_sha256']) is str
              and re.fullmatch('[a-f0-9]{64}', item['text_sha256']))
    page_hashes = {item['page']: item['text_sha256'] for item in witnesses}
    conditions = value['conditions']
    _need(type(conditions) is list and len(conditions) <= MAX_CONDITIONS)
    previous = (0,0)
    for item in conditions:
        _need(type(item) is dict and set(item) == {'quote','source','state','scope','expression','calendar_date','reason'})
        quote, source = item['quote'], item['source']
        _need(type(quote) is str and 0 < len(quote) <= 8000 and _start_line(quote) and type(source) is dict
              and set(source) == {'page','text_line','page_text_sha256','quote_sha256'})
        _need(type(source['page']) is int and source['page'] in page_hashes
              and type(source['text_line']) is int and source['text_line'] > 0
              and (source['page'],source['text_line']) > previous
              and source['page_text_sha256'] == page_hashes[source['page']]
              and source['quote_sha256'] == _hash_text(quote))
        _need({k:v for k,v in item.items() if k not in {'quote','source'}} == _condition(quote))
        previous = source['page'], source['text_line']
    expected = UNKNOWN if conditions else 'В прочитанных страницах ГПР не найдено однозначного условия начала. '+UNKNOWN
    _need(value['reason'] == expected)


def validate_proposal(value, texts, pages):
    """Exact inclusion AND complete ordered extraction from immutable text."""
    import developaid_contract_gpr as gpr
    _validate_proposal_shape(value,len(texts),pages)
    expected=propose(texts,pages)
    _need(gpr._read_bytes(value)==gpr._read_bytes(expected))


def eligible(record):
    schedule = record.get('schedule')
    return (record.get('scan') is None and record.get('act') is None and type(schedule) is dict
            and schedule.get('calendar_basis') == 'relative' and bool(schedule.get('lines')))


def _coverage(record, coverage):
    import developaid_contract_gpr as gpr
    import developaid_contract_documents as documents
    _need(eligible(record) and type(record.get('reader')) is int and record['reader']==documents.READER_VERSION)
    gpr._preflight_read_payload({k:record.get(k) for k in ('schedule','contract','agreement','signature_evidence')},coverage,record)


def _witness(value):
    # The canonical bytes are snapshotted only after every allocation bound.
    raw=_witness_bytes(value)
    value=json.loads(raw)
    keys={'schema','reader_version','parser_reader','source_pdf_sha256','source_preimage_sha256',
          'active_schedule_sha256','coverage','page_texts','schedule_pages','method'}
    _need(type(value) is dict and set(value)==keys and value['schema']==WITNESS_SCHEMA
          and type(value['reader_version']) is int and value['reader_version']==WITNESS_VERSION
          and value['method']=='full_native_page_texts')
    texts=value['page_texts']
    _need(type(texts) is list and 0<len(texts)<=300 and all(type(t) is str for t in texts))
    for key in ('source_pdf_sha256','source_preimage_sha256','active_schedule_sha256'):
        _need(type(value[key]) is str and re.fullmatch('[a-f0-9]{64}',value[key]))
    coverage=value['coverage']
    _need(type(coverage) is dict and set(coverage)=={'source_pdf_sha256','page_count','pages_inspected','coverage','method'})
    count=coverage['page_count']
    _need(type(count) is int and len(texts)==count and coverage['source_pdf_sha256']==value['source_pdf_sha256']
          and type(coverage['pages_inspected']) is list and len(coverage['pages_inspected'])==count
          and all(type(p) is int and p==i for i,p in enumerate(coverage['pages_inspected'],1))
          and coverage['coverage']=='full_native_document' and coverage['method']=='native_text_and_rules')
    pages=value['schedule_pages']
    _need(type(pages) is list and pages and all(type(p) is int and 1<=p<=count for p in pages)
          and pages==sorted(set(pages)))
    return value,hashlib.sha256(raw).hexdigest()


def build(record, texts, coverage):
    """Trusted native-producer operand -> separate text witness and proposal.

    PDF ownership/SHA/native coverage and metadata CAS remain caller-owned.
    This component proves text membership, not cryptographic PDF extraction.
    """
    import developaid_contract_gpr as gpr
    import developaid_contract_documents as documents
    _record_bound(record)
    _coverage(record,coverage)
    # Check the whole witness before deepcopy, including encoded text size.
    witness={'schema':WITNESS_SCHEMA,'reader_version':WITNESS_VERSION,
        'parser_reader':documents.READER_VERSION,'source_pdf_sha256':record['sha256'],
        'source_preimage_sha256':gpr._read_hash(gpr.read_source_preimage(record)),
        'active_schedule_sha256':gpr._read_hash(gpr.retained_schedule(record)),
        'coverage':coverage,'page_texts':texts,'schedule_pages':record['schedule'].get('pages'),
        'method':'full_native_page_texts'}
    witness,witness_sha=_witness(witness)
    _need(len(witness['page_texts'])==record['pages'])
    proposal=propose(witness['page_texts'],record['schedule'].get('pages'))
    value={'schema':SCHEMA,'reader_version':VERSION,'parser_reader':documents.READER_VERSION,
        'source_pdf_sha256':record['sha256'],'source_preimage_sha256':witness['source_preimage_sha256'],
        'active_schedule_sha256':witness['active_schedule_sha256'],'coverage':witness['coverage'],
        'native_text_witness_sha256':witness_sha,'proposal':proposal,'proposal_sha256':gpr._read_hash(proposal),
        'state':'pending_source_review','financial_adoption':False,'excluded_from_active_calculation':True}
    patch={WITNESS_FIELD:witness,FIELD:value}
    _record_bound({**record,**patch})
    validate({**record,**patch})
    return patch


def _validated_marker(value, witness, witness_sha, pages):
    import developaid_contract_gpr as gpr
    import developaid_contract_documents as documents
    gpr._read_bytes(value)
    _need(type(value) is dict and set(value)=={'schema','reader_version','parser_reader',
        'source_pdf_sha256','source_preimage_sha256','active_schedule_sha256','coverage',
        'native_text_witness_sha256','proposal','proposal_sha256','state','financial_adoption',
        'excluded_from_active_calculation'})
    _need(value['schema']==SCHEMA and type(value['reader_version']) is int and value['reader_version']==VERSION
          and type(value['parser_reader']) is int and value['parser_reader']==documents.READER_VERSION
          and type(witness['parser_reader']) is int and witness['parser_reader']==documents.READER_VERSION
          and value['state']=='pending_source_review' and value['financial_adoption'] is False
          and value['excluded_from_active_calculation'] is True
          and value['native_text_witness_sha256']==witness_sha)
    _need(all(value[k]==witness[k] for k in ('source_pdf_sha256','source_preimage_sha256',
        'active_schedule_sha256','coverage')))
    _need(pages==witness['schedule_pages'])
    validate_proposal(value['proposal'],witness['page_texts'],pages)
    _need(value['proposal_sha256']==gpr._read_hash(value['proposal']))


def validate(record, *, active=True):
    import developaid_contract_gpr as gpr
    if FIELD not in record:
        return None  # The historical v1 sibling never establishes v2 currentness.
    _record_bound(record)
    _need(WITNESS_FIELD in record)
    witness,witness_sha=_witness(record[WITNESS_FIELD])
    value=record[FIELD]
    _coverage(record,witness['coverage'])
    _validated_marker(value,witness,witness_sha,record['schedule'].get('pages'))
    _need(value['source_pdf_sha256']==record.get('sha256')
          and value['source_preimage_sha256']==gpr._read_hash(gpr.read_source_preimage(record))
          and (not active or value['active_schedule_sha256']==gpr._read_hash(gpr.retained_schedule(record))))
    # Return detached, checked bytes; never cache by a claimed digest.
    return json.loads(gpr._read_bytes(value))


def current(record):
    return validate(record) is not None


def captured_native_witness(record):
    """Capture before the existing producer applies its lifecycle metadata."""
    if FIELD not in record:
        return None
    _need(validate(record) is not None)
    return _witness(record[WITNESS_FIELD])[0]


def observe(old, parsed):
    """Rebind full native text to the retained intent without replacing v1."""
    marker=validate(parsed)
    _need(marker is not None and old.get('sha256')==parsed.get('sha256') and old.get('pages')==parsed.get('pages'))
    witness,_=_witness(parsed[WITNESS_FIELD])
    patch=build(old,witness['page_texts'],witness['coverage'])
    prior=validate(old)
    if prior is not None:
        _need(prior==patch[FIELD] and old[WITNESS_FIELD]==patch[WITNESS_FIELD])
    elif WITNESS_FIELD in old:
        # An independently retained native witness is immutable too.
        _need(_witness_bytes(old[WITNESS_FIELD])==_witness_bytes(patch[WITNESS_FIELD]))
    return patch


def previews(records, *, active=True):
    import developaid_contract_gpr as gpr
    result=[]
    for record in records:
        value=validate(record,active=active)
        if value is not None and not record.get('removed_at'):
            item={'source':{'sha256':record['sha256'],'filename':record.get('filename') or ''},
                **value,'native_text_witness':record[WITNESS_FIELD],'notice':NOTICE,
                'expression_labels':[expression_label(c['expression']) for c in value['proposal']['conditions']]}
            gpr._read_bytes([*result,item])
            result.append(item)
    # Bound the aggregate before the final presentation copy as well.
    return json.loads(gpr._read_bytes(result))


def validate_preview(item):
    """The two formatters independently enforce the same text completeness."""
    import developaid_contract_gpr as gpr
    gpr._read_bytes(item)
    _need(type(item) is dict and 'native_text_witness' in item and 'source' in item)
    witness,witness_sha=_witness(item['native_text_witness'])
    pages=[page['page'] for page in item['proposal']['schedule_page_texts']]
    # Pages themselves are source-bound by the marker/current record validator
    # in the ordinary binder; a writer cannot replace its native text operand.
    marker={k:v for k,v in item.items() if k not in {'source','native_text_witness','notice','expression_labels'}}
    _validated_marker(marker,witness,witness_sha,pages)
    _need(item['source']['sha256']==witness['source_pdf_sha256'] and item.get('notice')==NOTICE
          and item.get('expression_labels')==[expression_label(c['expression']) for c in item['proposal']['conditions']])
    return item


def visible_previews(result):
    import developaid_contract_gpr as gpr
    values=previews(result.get('documents') or [],active=False)
    _need(gpr._read_bytes(values)==gpr._read_bytes((result.get('gpr') or {}).get('start_condition_observations') or []))
    return values
