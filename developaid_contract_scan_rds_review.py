"""Pending scan rows and their complete encoded source catalogue; no adoption/I/O."""
import copy
import hashlib
import json
import time

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_rds_candidates as pending
import developaid_contract_scan_table_roles as roles

SCHEMA = 'contract-scan-rds-pending-review-v2'
KEY = 'scan_rds_pending'
# Existing digest context boundary; each normalized component retains its own
# stricter 1MiB/100k/depth32 boundary and its source retains the BODY codec caps.
MAX_CONTEXT_BYTES = 16 * 1024**2
SOURCE_KEYS = ('sha256', 'pages', 'scan', 'scan_body', 'scan_source_quotes',
               'scan_table_observations', 'removed_at')
NOTICE = 'Предложения скана не приняты в РДС, расчёт, цену или график.'


def _raw(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                         separators=(',', ':')).encode()
    except (TypeError, ValueError, RecursionError):
        raise pending.CandidateProblem('scan_rds_review_json') from None
    if len(raw) > MAX_CONTEXT_BYTES:
        raise pending.CandidateLimit('scan_rds_review_context_bytes')
    return raw


def _source(record):
    return {key: record.get(key) for key in SOURCE_KEYS}


def prepare(records):
    """Derive from whole ordinary records. Keep one shared source catalogue."""
    sources = []
    used = 0
    deadline = time.monotonic()+roles.SECONDS
    refusal = None
    for index, record in enumerate(records):
        if not cache.encoded(record):
            continue
        component, reason = None, refusal
        if refusal is None:
            try:
                component = pending.propose_normalized(_source(record), previous_work=used, deadline=deadline)
                used += component['charged_work']
            except pending.CandidateProblem as exc:
                reason = str(exc)
                # Failed work has no reusable remaining-budget witness. Do not
                # restart another source parser under a fresh work allowance.
                refusal = 'scan_rds_review_prior_source_unavailable'
        sources.append({'source_document_index': index, 'source_sha256': record.get('sha256'),
                        'component': component, 'unavailable_reason': reason})
    value = {'schema': SCHEMA, 'state': 'unavailable' if any(
        item['component'] is None for item in sources) else 'pending_source_review',
        'sources': sources, 'excluded_from_active_calculation': True, **pending.FLAGS}
    _raw(value)
    return copy.deepcopy(value)


def visible(result):
    """Validate full shared components/catalogue before any export digest.

    The returned context is formatter-local. It is never duplicated in saved
    export metadata; its digest commits to all bytes of both operands.
    """
    records = [(index, _source(record)) for index, record in enumerate(result.get('documents') or [])
               if cache.encoded(record)]
    value = result.get(KEY)
    if value is None and not records:
        return None  # Historical non-scan cards make no pending-v2 claim.
    pending._need(type(value) is dict and value.get('schema') == SCHEMA,
                  'scan_rds_review_unavailable')
    _raw(value)
    pending._need(set(value) == {'schema', 'state', 'sources', 'excluded_from_active_calculation',
                                *pending.FLAGS}, 'scan_rds_review_shape')
    pending._need(value['excluded_from_active_calculation'] is True and all(
        value.get(key) is False for key in pending.FLAGS), 'scan_rds_review_adoption')
    sources = value['sources']
    pending._need(type(sources) is list and len(sources) == len(records), 'scan_rds_review_sources')
    used = 0
    deadline = time.monotonic()+roles.SECONDS
    unavailable = False
    for item, (index, record) in zip(sources, records):
        pending._need(type(item) is dict and set(item) == {'source_document_index', 'source_sha256',
            'component', 'unavailable_reason'} and type(item['source_document_index']) is int
            and item['source_document_index'] == index and item['source_sha256'] == record['sha256'],
            'scan_rds_review_source_differs')
        if item['component'] is None:
            pending._need(type(item['unavailable_reason']) is str and bool(item['unavailable_reason']),
                          'scan_rds_review_reason')
            unavailable = True
            continue
        pending._need(not unavailable and item['unavailable_reason'] is None, 'scan_rds_review_reason')
        reader = pending.Reader(item['component'], record, previous_work=used, deadline=deadline)
        used += reader._value['charged_work']
    pending._need(value['state'] == ('unavailable' if any(item['component'] is None
        for item in sources) else 'pending_source_review'), 'scan_rds_review_state')
    context = {'bundle': value, 'records': [record for _, record in records]}
    _raw(context)
    return context


def _commit(context):
    return None if context is None else {'schema': SCHEMA,
        'sha256': hashlib.sha256(_raw(context)).hexdigest()}


def binding(result, *, problem=pending.CandidateProblem):
    try:
        return _commit(visible(result))
    except pending.CandidateProblem:
        raise problem('Предложения скана или их источник изменились. Откройте карточку заново.') from None


def resolve(meta, result):
    """Resolve only the cached shared catalogue after native ticket selection."""
    context = visible(result)
    pending._need(meta.get(KEY) == _commit(context), 'scan_rds_review_binding_differs')
    return {**meta, '_scan_rds_pending_context': copy.deepcopy(context)}


def _resolved(meta):
    context = meta.get('_scan_rds_pending_context')
    pending._need(meta.get(KEY) == _commit(context), 'scan_rds_review_binding_unresolved')
    return context


def append_sheet(book, meta, *, text, problem):
    """Common literal appendix for both export modes. No numeric coercion.

    The encoded source catalogue is complete and reversibly chunked. Rows use
    only normalized summaries and exact catalogue refs; no whole expansion.
    """
    try:
        checked = _resolved(meta)
    except pending.CandidateProblem as exc:
        raise problem('Предложения скана недоступны: '+str(exc)) from None
    if checked is None or not checked['bundle']['sources']:
        return
    total = getattr(book, '_developaid_scan_review_text_chars', 0)
    def put(sheet, row, column, value):
        nonlocal total
        literal = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False,
            sort_keys=True, allow_nan=False, separators=(',', ':'))
        literal = text(literal)
        total += len(literal)
        if total > quotes.MAX_TEXT:
            raise problem('Текст проверки скана превышает допустимый объём.')
        cell = sheet.cell(row, column, literal)
        cell.data_type = 's'
        book._developaid_scan_review_text_chars = total
    sheet = book.create_sheet('Скан — предложения РДС')
    put(sheet, 1, 1, NOTICE)
    headers = ['Источник SHA256', 'Группа', 'Индекс', 'Тип', 'Причина',
               'Ссылка на строку каталога', *roles.ROLES]
    for column, header in enumerate(headers, 1):
        put(sheet, 2, column, header)
    row_index = 3
    for source_index, item in enumerate(checked['bundle']['sources']):
        component = item['component']
        if component is None:
            for column, literal in enumerate([item['source_sha256'], 'unavailable',
                    source_index, 'unknown', item['unavailable_reason']], 1):
                put(sheet, row_index, column, literal)
            row_index += 1
            continue
        for group in ('positions', 'source_bands'):
            for index, row in enumerate(component[group]):
                values = [item['source_sha256'], group, index, row['row_type'],
                          row.get('reason'), row['source'],
                          *[dict(zip(pending.FIELD_SUMMARY_KEYS, row['fields'][role]))
                            for role in roles.ROLES]]
                for column, literal in enumerate(values, 1):
                    put(sheet, row_index, column, literal)
                row_index += 1
    sheet.freeze_panes = 'G3'
    catalogue = book.create_sheet('Скан — каталог РДС')
    put(catalogue, 1, 1, NOTICE)
    put(catalogue, 2, 1, 'JSON UTF-8: соединить фрагменты столбца C по порядку для каждого источника.')
    # Include every descriptor, source page/WORD/frame/cell and unknown audit
    # operand. Chunks are storage boundaries, never omitted/truncated evidence.
    row_index = 3
    for source_index, item in enumerate(checked['bundle']['sources']):
        literal = _raw({'proposal': item, 'record': checked['records'][source_index]}).decode('utf-8')
        for chunk_index, start in enumerate(range(0, len(literal), 30_000)):
            put(catalogue, row_index, 1, source_index)
            put(catalogue, row_index, 2, chunk_index)
            put(catalogue, row_index, 3, literal[start:start+30_000])
            row_index += 1
