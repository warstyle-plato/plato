"""Unconfirmed scan headers and independent source-text/table observations.

Header confirmation retains its existing financial boundary. Native words and
cited table-role proposals are separate body components, always unadopted; they
cannot supply active estimates, schedules, acts, prices or header approval.
"""
from __future__ import annotations

import re
import hashlib
import json
import time

import document_processing

import developaid_contract_documents as documents

# Pages recognised in search of the header: a КС-3 or a cover letter may come first.
PAGES = 3
# Forms are printed small; at 200 dpi the dates of the act's row run together.
DPI = 300
# Enough of the recognised text to find the card's contract number in it again.
KEPT_TEXT = 20000
BODY_VERSION = 6
TABLE_BODY_VERSION = 3
BODY_COMPONENT_FIELDS = frozenset({'scan_body', 'scan_source_quotes', 'scan_table_observations'})
MAX_BODY_BYTES = 1024 * 1024
_ACT_TITLE = re.compile(r'АКТ\s+О\s+ПРИ[ЕЁ]МКЕ\s+ВЫПОЛНЕННЫХ\s+РАБОТ', re.I)
_ACT_NUMBER = re.compile(r'[\w/.-]*\d[\w/.-]*')
_UNNUMBERED = re.compile(r'Дополнительн\w+\s+соглашени\w+\W{0,6}(?:б/н\W{0,3})?к\s+Договор', re.I)
_ACT_CONTRACT = re.compile(r'^\W*(?:Договор|Д\w{4,6}р)\w*(?:\s+подряда)?[\s|\]\[:—_-]+№?\s*([\w./-]*\d[\w./-]*)',
                           re.I | re.M)
TABLES_NOT_READ = ('Документ — скан: распознана только шапка. Таблицы расчёта, графика и позиций акта по скану '
                   'не читаются — для них нужен PDF с текстом, например выгрузка из системы электронного '
                   'документооборота.')
TABLES_UNAPPLIED = ('Таблицы скана автоматически не включаются в расчёт, график и акт. '
                    'Доступный результат распознавания показан отдельно для проверки источника.')
CHECK = ('Значения прочитаны со скана распознаванием и могут быть ошибочны. Проверьте их, исправьте при '
         'необходимости и подтвердите: до подтверждения документ в расчёт не входит.')


def unavailable(reason: str) -> str:
    return (f'В PDF нет текстового слоя: это скан, а распознавание на сервере сейчас недоступно ({reason}). '
            'Загрузите PDF с текстом, например выгрузку из системы электронного документооборота.')


def _act(text: str) -> dict | None:
    """Number, date and reporting period from the title row of the act КС-2, or None for another document."""
    title = _ACT_TITLE.search(text)
    if not title:
        return None
    row = text[title.end():].split('\n', 1)[0]
    dates = [documents._date(m[0]) for m in documents._DATE.finditer(row)]
    first = documents._DATE.search(row)
    number = _ACT_NUMBER.search(row[:first.start()] if first else row)
    act = {'number': number[0].strip('.') if number else None, 'date': None, 'start': None, 'finish': None,
           'total': None, 'positions': [], 'table_total': None}
    warnings = []
    if len(dates) == 3 and all(dates) and dates[1] <= dates[2]:
        act.update(date=dates[0], start=dates[1], finish=dates[2])
    else:
        warnings.append('Дата акта и отчётный период по скану не распознаны: впишите их по документу.')
    if act['date'] and act['date'] < act['finish']:
        warnings.append('Дата акта по скану раньше конца отчётного периода: проверьте обе даты по документу.')
    if act['number'] is None:
        warnings.append('Номер акта по скану не распознан: впишите его по документу.')
    found = _ACT_CONTRACT.search(text[:title.start()])
    contract = None
    if found:
        after = text[found.end():found.end() + 120]
        when = documents._DATE.search(after)
        contract = {'number': documents._contract_number(found[1]), 'date': when and documents._date(when[0])}
    return {'act': act, 'contract': contract, 'warnings': warnings}


def _header(text: str) -> dict | None:
    """The header found on one recognised page, or None when the page names no document."""
    act = _act(text)
    if act:
        return {'contract': act['contract'], 'agreement': None, 'act': act['act'], 'warnings': act['warnings']}
    found = documents.identity(text)
    if found['agreement'] is None and _UNNUMBERED.search(documents._space(text)):
        spaced = documents._space(text)
        contract = documents._CONTRACT.search(spaced)
        found['agreement'] = {'number': 'б/н', 'date': contract and documents._dated(spaced, contract.end())}
    if found['contract'] or found['agreement']:
        return {**found, 'act': None, 'warnings': []}
    return None


def _legacy_body_current(record: dict) -> bool:
    """Pure component epoch/source check: never discover assets or start OCR."""
    marker = record.get('scan_body')
    if not isinstance(marker, dict):
        return False
    version = marker.get('reader_version')
    if type(version) is int and version > BODY_VERSION:
        raise ValueError('Версия распознанного текста новее установленной. Исходник не изменён.')
    observations = record.get('scan_source_quotes') or []
    if (not isinstance(observations, list) or len(observations) > PAGES
            or any(not isinstance(q, dict) or not isinstance(q.get('provenance'), dict)
                   or not isinstance(q['provenance'].get('profile'), dict) for q in observations)):
        return False
    pages = record.get('pages')
    if type(pages) is not int or not 0 < pages <= documents.MAX_PAGES:
        return False
    attempted, observed = marker.get('attempted_pages'), marker.get('observed_pages')
    configuration, references = marker.get('configuration'), marker.get('observations')
    valid = lambda xs: (isinstance(xs, list) and len(xs) <= PAGES
        and all(type(n) is int and 0 <= n < min(PAGES, pages) for n in xs) and xs == sorted(set(xs)))
    current = (type(version) is int and version == 5 and isinstance(record.get('scan'), dict)
        and marker.get('source_sha256') == record.get('sha256') and type(pages) is int and pages > 0
        and type(marker.get('total_pages')) is int and marker['total_pages'] == pages
        and type(marker.get('page_limit')) is int and marker['page_limit'] == PAGES
        and isinstance(configuration, dict) and set(configuration) == {'dpi', 'psm', 'max_pages', 'upright'}
        and all(type(configuration[key]) is int and configuration[key] == value
                for key, value in (('dpi', DPI), ('psm', 6), ('max_pages', PAGES)))
        and configuration['upright'] is True
        and valid(attempted) and valid(observed) and set(observed) <= set(attempted)
        and type(marker.get('remaining_unknown_pages')) is int
        and marker['remaining_unknown_pages'] == pages-len(observed)
        and observed == [q['provenance'].get('local_page_zero_based') for q in observations]
        and all(q['provenance'].get('source_sha256') == record.get('sha256') for q in observations)
        and isinstance(marker.get('errors'), list) and len(marker['errors']) <= 16
        and all(isinstance(code, str) and re.fullmatch(r'[a-z_]{1,80}', code) for code in marker['errors'])
        and isinstance(references, list) and len(references) <= PAGES
        and all(isinstance(ref, dict) and type(ref.get('page')) is int for ref in references)
        and references == [{'page': q.get('provenance', {}).get('local_page_zero_based'),
            'content_sha256': q.get('content_sha256'),
            'profile_sha256': q.get('provenance', {}).get('profile', {}).get('profile_sha256')}
            for q in observations]
        and marker.get('state') in {'complete', 'partial', 'unavailable'}
        and type(marker.get('coverage_complete')) is bool
        and marker.get('header_approval') is False and marker.get('financial_adoption') is False
        and type(marker.get('word_coverage_complete')) is bool
        and marker['word_coverage_complete'] == (pages <= PAGES and observed == list(range(pages)))
        and marker['coverage_complete'] == (pages <= PAGES and observed == list(range(pages)) and not marker.get('errors'))
        and marker['state'] == ('complete' if marker['coverage_complete'] else 'partial' if observed else 'unavailable'))
    if not current:
        return False
    decisions = marker.get('orientation_decisions')
    if not isinstance(decisions, list) or len(decisions) != len(observations) or len(decisions) > PAGES:
        return False
    for decision, observation in zip(decisions, observations):
        p = observation['provenance']
        if (not isinstance(decision, dict) or set(decision) != {'source_sha256', 'local_page_zero_based',
                'rotation', 'frame_sha256', 'text_sha256', 'tsv_sha256', 'profile_sha256', 'score',
                'state', 'reason', 'alternatives_tested', 'margin', 'accuracy_accepted',
                'financial_adoption', 'header_approval'}
                or type(decision.get('local_page_zero_based')) is not int
                or type(decision.get('rotation')) is not int
                or any(decision.get(key) != p.get(key) for key in
                    ('source_sha256', 'local_page_zero_based', 'rotation', 'frame_sha256', 'tsv_sha256'))
                or decision.get('profile_sha256') != p['profile'].get('profile_sha256')
                or not isinstance(decision.get('text_sha256'), str)
                or not re.fullmatch(r'[a-f0-9]{64}', decision['text_sha256'])
                or type(decision.get('score')) not in (int, float) or not 0 <= decision['score'] <= 100
                or type(decision.get('alternatives_tested')) is not bool
                or decision.get('accuracy_accepted') is not False or decision.get('financial_adoption') is not False
                or decision.get('header_approval') is not False):
            return False
        margin = decision.get('margin')
        if (decision['alternatives_tested'] and (type(margin) not in (int, float) or not 0 <= margin <= 100)
                or not decision['alternatives_tested'] and margin is not None):
            return False
        if decision.get('state') == 'quality_supported':
            if ((decision['reason'] != 'quality_gate_alternatives_not_tested' or margin is not None)
                    if not decision['alternatives_tested'] else
                    (decision['reason'] != 'quality_margin_supported' or margin < 10)):
                return False
        elif decision.get('state') != 'unresolved' or decision.get('reason') not in {
                'quality_margin_ambiguous', 'insufficient_native_evidence'}:
            return False
    unresolved_pages = marker.get('orientation_unresolved_pages')
    if (not isinstance(unresolved_pages, list) or any(type(n) is not int for n in unresolved_pages)
            or unresolved_pages != [d['local_page_zero_based'] for d in decisions if d['state'] == 'unresolved']):
        return False
    import developaid_contract_scan_quotes as quotes
    try:
        for observation in observations:
            quotes.validate(observation, record)
    except (quotes.QuoteProblem, TypeError, KeyError, OverflowError, RecursionError):
        return False
    import developaid_contract_scan_table_observations as tables
    values = record.get('scan_table_observations')
    if not isinstance(values, list) or len(values) != len(observations):
        return False
    try:
        tables.previews([record])
        if tables.encoded_size({k: record[k] for k in BODY_COMPONENT_FIELDS}) > MAX_BODY_BYTES:
            return False
    except (tables.TableProblem, quotes.QuoteProblem, TypeError, KeyError, OverflowError, RecursionError):
        return False
    return (marker.get('table_reader_version') == tables.VERSION
        and type(marker.get('table_reader_version')) is int
        and all(type(v.get('reader_version')) is int and v['reader_version'] == tables.VERSION for v in values)
        and marker.get('table_observations') == [
            {'page': v['local_page_zero_based'], 'content_sha256': v['content_sha256']} for v in values])


def _decision_current(decision, observation):
    p = observation['provenance']
    if (not isinstance(decision, dict) or set(decision) != {'source_sha256', 'local_page_zero_based',
            'rotation', 'frame_sha256', 'text_sha256', 'tsv_sha256', 'profile_sha256', 'score',
            'state', 'reason', 'alternatives_tested', 'margin', 'accuracy_accepted',
            'financial_adoption', 'header_approval'}
            or type(decision.get('local_page_zero_based')) is not int
            or type(decision.get('rotation')) is not int
            or any(decision.get(key) != p.get(key) for key in
                ('source_sha256', 'local_page_zero_based', 'rotation', 'frame_sha256', 'tsv_sha256'))
            or decision.get('profile_sha256') != p['profile'].get('profile_sha256')
            or not isinstance(decision.get('text_sha256'), str)
            or not re.fullmatch(r'[a-f0-9]{64}', decision['text_sha256'])
            or type(decision.get('score')) not in (int, float) or not 0 <= decision['score'] <= 100
            or type(decision.get('alternatives_tested')) is not bool
            or decision.get('accuracy_accepted') is not False or decision.get('financial_adoption') is not False
            or decision.get('header_approval') is not False):
        return False
    margin = decision.get('margin')
    if (decision['alternatives_tested'] and (type(margin) not in (int, float) or not 0 <= margin <= 100)
            or not decision['alternatives_tested'] and margin is not None):
        return False
    if decision.get('state') == 'quality_supported':
        return ((decision['reason'] == 'quality_gate_alternatives_not_tested' and margin is None)
                if not decision['alternatives_tested'] else
                (decision['reason'] == 'quality_margin_supported' and margin >= 10))
    return decision.get('state') == 'unresolved' and decision.get('reason') in {
            'quality_margin_ambiguous', 'insufficient_native_evidence'}


def body_current(record: dict) -> bool:
    """Validate the epoch6 DAG and one source-bound page view at a time; no I/O.

    BODY5 remains downloadable through its legacy projection, but it does not
    masquerade as a current PSM11/generation3 component.
    """
    import developaid_contract_scan_body_cache as cache
    import developaid_contract_scan_quotes as quotes
    import developaid_contract_scan_table_candidate as candidate
    import developaid_contract_scan_table_observations as tables
    import developaid_contract_scan_geometry as geometry
    marker = record.get('scan_body')
    if not isinstance(marker, dict):
        return False
    version = marker.get('reader_version')
    if type(version) is int and version > BODY_VERSION:
        raise ValueError('Версия распознанного текста новее установленной. Исходник не изменён.')
    if type(version) is not int or version != BODY_VERSION:
        return False
    pages = record.get('pages')
    if type(pages) is not int or not 0 < pages <= documents.MAX_PAGES:
        return False
    attempted, observed = marker.get('attempted_pages'), marker.get('observed_pages')
    configuration, references = marker.get('configuration'), marker.get('observations')
    valid = lambda xs: (isinstance(xs, list) and len(xs) <= PAGES
        and all(type(n) is int and 0 <= n < min(PAGES, pages) for n in xs) and xs == sorted(set(xs)))
    decisions, errors = marker.get('orientation_decisions'), marker.get('errors')
    table_references, unresolved_pages = marker.get('table_observations'), marker.get('orientation_unresolved_pages')
    def valid_refs(values):
        return (isinstance(values, list) and len(values) <= PAGES
            and all(isinstance(value, dict) and type(value.get('page')) is int for value in values))
    if not (isinstance(record.get('scan'), dict) and not record.get('removed_at')
            and marker.get('source_sha256') == record.get('sha256')
            and type(marker.get('total_pages')) is int and marker['total_pages'] == pages
            and type(marker.get('page_limit')) is int and marker['page_limit'] == PAGES
            and isinstance(configuration, dict) and set(configuration) == {'dpi', 'psm', 'max_pages', 'upright'}
            and all(type(configuration[key]) is int and configuration[key] == value
                    for key, value in (('dpi', DPI), ('psm', 11), ('max_pages', PAGES)))
            and configuration['upright'] is True
            and valid(attempted) and valid(observed) and set(observed) <= set(attempted)
            and type(marker.get('remaining_unknown_pages')) is int
            and marker['remaining_unknown_pages'] == pages-len(observed)
            and isinstance(errors, list) and len(errors) <= 16
            and all(isinstance(code, str) and re.fullmatch(r'[a-z_]{1,80}', code) for code in errors)
            and valid_refs(references) and len(references) == len(observed)
            and valid_refs(table_references) and len(table_references) <= len(observed)
            and valid(unresolved_pages) and set(unresolved_pages) <= set(observed)
            and isinstance(decisions, list) and len(decisions) == len(observed)
            and type(marker.get('table_reader_version')) is int and marker['table_reader_version'] == TABLE_BODY_VERSION
            and marker.get('geometry_producer_version') == geometry.VERSION
            and marker.get('header_approval') is False and marker.get('financial_adoption') is False
            and type(marker.get('word_coverage_complete')) is bool
            and marker['word_coverage_complete'] == (pages <= PAGES and observed == list(range(min(PAGES, pages))))
            and type(marker.get('coverage_complete')) is bool
            and marker['coverage_complete'] == (marker['word_coverage_complete'] and not errors)
            and marker.get('state') == ('complete' if marker['coverage_complete'] else 'partial' if observed else 'unavailable')):
        return False
    word_refs, table_refs, view_pages, unresolved, word_count, missing_tables = [], [], [], [], 0, False
    try:
        for observation, table in cache.page_views(record):
            quote = quotes.validate(observation, record)
            p = quote['provenance']
            if p.get('psm') != 11 or type(p.get('psm')) is not int:
                return False
            index = len(view_pages)
            if index >= len(decisions) or not _decision_current(decisions[index], quote):
                return False
            view_pages.append(p['local_page_zero_based'])
            word_count += len(quote['words'])
            if word_count > quotes.MAX_WORDS:
                return False
            word_refs.append({'page': p['local_page_zero_based'], 'content_sha256': quote['content_sha256'],
                'profile_sha256': p['profile']['profile_sha256']})
            if decisions[index]['state'] == 'unresolved':
                unresolved.append(p['local_page_zero_based'])
            if table is None:
                missing_tables = True
                continue
            if type(table.get('reader_version')) is not int or table['reader_version'] != TABLE_BODY_VERSION:
                return False
            context = {}
            candidate.validate(table, record, quote, _evidence=context)
            measured = context.get('geometry')
            if measured is not None and (measured.get('schema') != geometry.VERSION
                    or measured.get('page', {}).get('geometry_version') != geometry.VERSION):
                return False
            missing_tables |= table.get('geometry') is None
            table_refs.append({'page': table['local_page_zero_based'], 'content_sha256': table['content_sha256']})
        if (view_pages != observed or word_refs != references or table_refs != marker.get('table_observations')
                or unresolved != marker.get('orientation_unresolved_pages')
                or missing_tables and 'table_observation_unavailable' not in errors):
            return False
        component = {key: record[key] for key in BODY_COMPONENT_FIELDS}
        return len(json.dumps(component, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()) <= MAX_BODY_BYTES
    except (cache.CacheProblem, quotes.QuoteProblem, tables.TableProblem,
            KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return False


def _body_component(data, pages, capture, attempted):
    import developaid_contract_scan_quotes as quotes
    import pdf_ocr
    import developaid_contract_scan_table_observations as tables
    import developaid_contract_scan_body_cache as cache
    import developaid_contract_scan_geometry as geometry
    _valid_page_count(pages)
    document_processing.check()
    source_sha256 = hashlib.sha256(data).hexdigest()
    observations, table_observations, observed, errors = [], [], [], list(capture['errors'])
    for page in capture['pages']:
        frame_png = page.pop('_frame_png', None)
        tokens = page.pop('_word_tokens', None)
        page.pop('_text_bytes', None)
        if type(page.get('source_page_count')) is not int or page['source_page_count'] != pages:
            raise pdf_ocr.BoundExceeded('Число страниц исходного PDF не соответствует сохранённому разбору.')
        try:
            if (page.get('source_sha256') != source_sha256
                    or page.get('local_page_zero_based') not in attempted
                    or page.get('local_page_zero_based') in observed):
                raise quotes.QuoteProblem('Идентичность страницы не подтверждена.')
            if 'orientation_decision' in page and tokens is None:
                raise quotes.QuoteProblem('Строгий разбор слов страницы не получен.')
            observation = quotes.from_native_words(page, _tokens=tokens)
            document_processing.check()

        except quotes.QuoteLimit as exc:
            raise pdf_ocr.BoundExceeded(str(exc)) from None
        except (quotes.QuoteProblem, KeyError, TypeError, ValueError, OverflowError):
            errors.append('word_observation_unavailable')
            continue
        try:
            until = time.monotonic()+document_processing.remaining(30.0)
            table = tables.produce(observation, frame_png, deadline=until, check=document_processing.check,
                                   generation=TABLE_BODY_VERSION)
        except tables.TableLimit as exc:
            raise pdf_ocr.BoundExceeded(str(exc)) from None
        finally:
            frame_png = None
        observations.append(observation)
        table_observations.append(table)
        if table.get('geometry') is None:
            errors.append('table_observation_unavailable')
        observed.append(page['local_page_zero_based'])
    if sum(len(q['words']) for q in observations) > quotes.MAX_WORDS:
        raise pdf_ocr.BoundExceeded('Текст скана превышает допустимый размер компонента.')
    document_processing.check()
    observed = sorted(set(observed))
    if not observations:
        errors.append('word_observation_unavailable')
    complete = pages <= PAGES and observed == list(range(pages)) and not errors
    decisions = [dict(d) for d in capture.get('orientation_decisions', [])
                 if d['local_page_zero_based'] in observed]
    marker = {'reader_version': BODY_VERSION, 'table_reader_version': TABLE_BODY_VERSION,
        'geometry_producer_version': geometry.VERSION,
        'table_observations': [{'page': v['local_page_zero_based'], 'content_sha256': v['content_sha256']}
            for v in table_observations], 'source_sha256': source_sha256,
        'total_pages': pages, 'page_limit': PAGES, 'attempted_pages': list(attempted),
        'configuration': {'dpi': DPI, 'psm': 11, 'max_pages': PAGES, 'upright': True},
        'observations': [{'page': q['provenance']['local_page_zero_based'], 'content_sha256': q['content_sha256'],
            'profile_sha256': q['provenance']['profile']['profile_sha256']} for q in observations],
        'observed_pages': observed, 'coverage_complete': complete,
        'word_coverage_complete': pages <= PAGES and observed == list(range(pages)),
        'orientation_decisions': decisions,
        'orientation_unresolved_pages': [d['local_page_zero_based'] for d in decisions if d['state'] == 'unresolved'],
        'remaining_unknown_pages': pages-len(observed),
        'state': 'complete' if complete else 'partial' if observed else 'unavailable',
        'errors': sorted(set(errors)), 'financial_adoption': False, 'header_approval': False}
    try:
        encoded = cache.pack(list(zip(observations, table_observations)),
            deadline=time.monotonic()+document_processing.remaining(30.0)) if observations else None
        component = cache.component(marker, encoded)
        document_processing.check()
        if len(json.dumps(component, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()) > MAX_BODY_BYTES:
            raise cache.CacheProblem('body_cache_bytes_limit')
    except cache.CacheProblem as exc:
        raise pdf_ocr.BoundExceeded(str(exc)) from None
    return component


def _valid_page_count(pages):
    if type(pages) is not int or not 0 < pages <= documents.MAX_PAGES:
        raise ValueError('Число страниц скана не подтверждено или превышает предел читателя.')


def read_body(data: bytes, pages: int) -> dict:
    """A selected source's body component only; the saved header is never read again."""
    import pdf_ocr
    _valid_page_count(pages)
    attempted = []
    with document_processing.operation(), pdf_ocr.capture_words(require_header=False, expected_pages=pages,
                                                               psm=11, model_scope='contracts_body') as capture:
        if pdf_ocr.unavailable_reason():
            capture['errors'].append('provider_unavailable')
        else:
            for index in range(min(PAGES, pages)):
                attempted.append(index)
                try:
                    pdf_ocr.text(data, dpi=DPI, page_indices=[index], upright=True)
                    if capture.get('disabled'):
                        break
                except pdf_ocr.BoundExceeded:
                    raise
                except (pdf_ocr.Unavailable, OSError, ValueError):
                    capture['errors'].append('page_read_unavailable')
                    break
        return _body_component(data, pages, capture, attempted)


def read(data: bytes, pages: int) -> dict:
    """Keep the first header proposal; collect at most three pages of unreviewed text."""
    import pdf_ocr
    _valid_page_count(pages)
    reason = pdf_ocr.unavailable_reason()
    if reason:
        raise ValueError(unavailable(reason))
    texts, header, page, attempted = [], None, None, []
    with document_processing.operation(), pdf_ocr.capture_words(expected_pages=pages, psm=11) as capture:
        for index in range(min(PAGES, pages)):
            attempted.append(index)
            try:
                text = pdf_ocr.text(data, dpi=DPI, page_indices=[index], upright=True).split('\n', 1)[-1]
            except pdf_ocr.BoundExceeded:
                raise
            except pdf_ocr.Unavailable as exc:
                if header is None:
                    raise ValueError(unavailable(exc.public_message)) from None
                capture['errors'].append('page_read_unavailable')
                break
            # Body coverage continues, but later pages cannot replace the first header.
            if header is None:
                texts.append(text)
                unresolved = any(d['local_page_zero_based'] == index and d['state'] == 'unresolved'
                                 for d in capture['orientation_decisions'])
                header = None if unresolved else _header(text)
                if header:
                    page = index+1
        body = _body_component(data, pages, capture, attempted)
    warnings = list(header['warnings']) if header else [
        'Текст скана получен для сверки, но ориентация и качество чтения не подтверждены. '
        'Реквизиты по такому тексту не принимаются: сверьте их с исходным PDF.'] if 'orientation_unresolved' in capture['errors'] else [
        f'На первых {len(texts)} страницах скана не распознаны ни договор, ни дополнительное соглашение, '
        'ни акт КС-2: впишите, что это за документ, или загрузите PDF с текстом.']
    found = {key: (header or {}).get(key) for key in ('contract', 'agreement', 'act')}
    return {**found, 'estimates': [], 'schedule': None, 'pages': pages, 'warnings': [TABLES_UNAPPLIED, *warnings],
        'scan': {'page': page, 'read': found, 'text': '\n'.join(texts)[:KEPT_TEXT], 'confirmed_at': None}, **body}
