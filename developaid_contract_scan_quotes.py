"""Read-only, source-bound OCR text. Never an estimate, schedule or approval.

This module accepts retained JSON only. It has no source reader, storage writer,
OCR/model dependency, semantic field selection or calculation entry point.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from typing import NamedTuple

SCHEMA = 'contract-scan-source-quotes-v1'
MAX_BYTES = 16 * 1024**2
MAX_WORDS = 20_000
MAX_TEXT = 2 * 1024**2
NOTICE = 'Распознанный текст скана — не проверен. В расчёт не включён.'
MODEL_NOTICE = 'Точность распознавания и порядок слов не подтверждены. Сверьте с исходным PDF.'
SHA = re.compile(r'[a-f0-9]{64}')
PROVENANCE_KEYS = {'source_sha256', 'frame_sha256', 'tsv_sha256', 'engine_sha256', 'model_sha256',
    'geometry_sha256', 'producer_receipt_sha256', 'local_page_zero_based', 'global_original_page',
    'tsv_page_one_based', 'diagnostic_only', 'model_status', 'dpi', 'pixels', 'psm',
    'geometry_version', 'ocr_geometry_tag'}


class QuoteProblem(ValueError):
    pass


class QuoteLimit(QuoteProblem):
    pass


def _need(condition, reason):
    if not condition:
        raise QuoteProblem(reason)


def _canonical(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False).encode()
    except (ValueError, TypeError, RecursionError):
        raise QuoteProblem('Некорректные данные сохранённого распознавания.') from None
    if len(raw) > MAX_BYTES:
        raise QuoteLimit('Сохранённый текст скана превышает допустимый размер.')
    return raw


def digest(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _sha(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def _native_provenance(p):
    required = {'method', 'source_sha256', 'frame_sha256', 'tsv_sha256', 'engine_sha256', 'model_sha256',
        'profile', 'local_page_zero_based', 'global_original_page', 'tsv_page_one_based',
        'diagnostic_only', 'model_status', 'dpi', 'pixels', 'psm', 'rotation'}
    _need(set(p) == required and all(_sha(p.get(key)) for key in
        ('source_sha256', 'frame_sha256', 'tsv_sha256', 'engine_sha256', 'model_sha256')),
        'Не подтверждён исходник обычного распознавания.')
    profile = p.get('profile')
    keys = {'engine', 'engine_version', 'engine_sha256', 'model_sha256', 'renderer', 'renderer_version',
            'renderer_module_sha256', 'configuration', 'accuracy_accepted', 'profile_sha256'}
    _need(isinstance(profile, dict) and set(profile) == keys
        and profile.get('engine') == 'tesseract' and profile.get('renderer') == 'pymupdf'
        and profile.get('engine_sha256') == p['engine_sha256']
        and profile.get('model_sha256') == p['model_sha256']
        and _sha(profile.get('renderer_module_sha256'))
        and isinstance(profile.get('engine_version'), str)
        and re.fullmatch(r'tesseract [A-Za-z0-9.+_-]{1,100}', profile['engine_version']) is not None
        and isinstance(profile.get('renderer_version'), str)
        and re.fullmatch(r'[A-Za-z0-9._-]{1,64}', profile['renderer_version']) is not None
        and profile.get('accuracy_accepted') is False,
        'Профиль использованного распознавания не подтверждён.')
    configuration = profile.get('configuration')
    legacy_config = (isinstance(configuration, dict)
        and set(configuration) == {'language', 'psm', 'outputs', 'config_hashes'}
        and isinstance(configuration.get('config_hashes'), dict)
        and set(configuration['config_hashes']) == {'txt', 'tsv'}
        and all(_sha(value) for value in configuration['config_hashes'].values()))
    inline_config = (isinstance(configuration, dict)
        and set(configuration) == {'language', 'psm', 'outputs', 'parameter_source', 'parameters'}
        and configuration.get('parameter_source') == 'inline'
        and configuration.get('parameters') == {'tessedit_create_txt': '1', 'tessedit_create_tsv': '1'})
    _need(isinstance(configuration, dict) and (legacy_config or inline_config)
        and configuration.get('language') == 'rus' and type(configuration.get('psm')) is int
        and configuration['psm'] in (6, 11) and configuration.get('outputs') == ['txt', 'tsv']
        and profile.get('profile_sha256') == digest({key: value for key, value in profile.items() if key != 'profile_sha256'}),
        'Параметры распознавания не подтверждены.')
    _need(type(p.get('local_page_zero_based')) is int and 0 <= p['local_page_zero_based'] < 100_000
        and p.get('global_original_page') is None and type(p.get('tsv_page_one_based')) is int
        and p['tsv_page_one_based'] == 1 and p.get('diagnostic_only') is True
        and p.get('model_status') == 'recorded_runtime_unverified_accuracy'
        and type(p.get('dpi')) is int and p['dpi'] > 0 and type(p.get('psm')) is int
        and p['psm'] == configuration['psm']
        and type(p.get('rotation')) is int and p['rotation'] in (0, 90, 270)
        and isinstance(p.get('pixels'), list) and len(p['pixels']) == 2
        and all(type(n) is int and n > 0 for n in p['pixels']) and math.prod(p['pixels']) <= 25_000_000,
        'Границы страницы распознавания не подтверждены.')


def _bounded_tsv_lines(raw):
    # Count before allocating rows/tokens. Keep splitlines semantics, including
    # malformed non-LF separators, without ever materializing a row list.
    decoded = raw.decode('utf-8', errors='strict')
    pattern = r'\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]'
    count = 1 if decoded else 0
    for boundary in re.finditer(pattern, decoded):
        count += boundary.end() < len(decoded)
        if count > 100_000:
            raise QuoteLimit('Число строк распознавания превышает допустимое.')
    def lines():
        first = 0
        for boundary in re.finditer(pattern, decoded):
            yield decoded[first:boundary.start()]
            first = boundary.end()
        if first < len(decoded):
            yield decoded[first:]
    return lines()


class _NativeWord(NamedTuple):
    id: str
    tsv_line: int
    ocr_identity: tuple
    box: tuple
    confidence: float
    text: str
    input_issue: str | None


class _NativeWordTokens:
    """Transient immutable result of the strict decoder, never cached in a DTO."""
    __slots__ = ('_tsv', '_provenance', '_words')

    def __new__(cls):
        raise TypeError('Native token bundles are created by the decoder only')

    def __setattr__(self, name, value):
        raise AttributeError('Native token bundles are immutable')

    def __delattr__(self, name):
        raise AttributeError('Native token bundles are immutable')

    @property
    def words(self):
        return self._words


def _native_page_provenance(page):
    _need(isinstance(page, dict) and type(page.get('tsv')) is bytes,
          'Слова страницы не переданы целиком.')
    if len(page['tsv']) > MAX_BYTES:
        raise QuoteLimit('Результат распознавания превышает границы размера.')
    _need(all(key in page for key in ('profile', 'source_sha256', 'frame_sha256',
        'local_page_zero_based', 'dpi', 'pixels', 'rotation')),
        'Привязка страницы распознавания не подтверждена.')
    profile = page['profile']
    _need(isinstance(profile, dict) and all(key in profile for key in ('engine_sha256', 'model_sha256')),
        'Профиль распознавания не подтверждён.')
    configuration = profile.get('configuration')
    _need(isinstance(configuration, dict) and type(configuration.get('psm')) is int
        and configuration['psm'] in (6, 11)
        and ('psm' not in page or type(page['psm']) is int and page['psm'] == configuration['psm']),
        'Режим страницы не соответствует профилю распознавания.')
    provenance = {'method': 'native_tesseract_words_v1', 'source_sha256': page['source_sha256'],
        'frame_sha256': page['frame_sha256'], 'tsv_sha256': hashlib.sha256(page['tsv']).hexdigest(),
        'engine_sha256': profile['engine_sha256'], 'model_sha256': profile['model_sha256'],
        'profile': copy.deepcopy(profile), 'local_page_zero_based': page['local_page_zero_based'],
        'global_original_page': None, 'tsv_page_one_based': 1, 'diagnostic_only': True,
        'model_status': 'recorded_runtime_unverified_accuracy', 'dpi': page['dpi'], 'pixels': page['pixels'],
        'psm': configuration['psm'], 'rotation': page['rotation']}
    _native_provenance(provenance)
    return provenance


def _native_word_tokens(page):
    """The one bounded native TSV decoder shared by scoring and projection."""
    provenance = _native_page_provenance(page)
    try:
        lines = _bounded_tsv_lines(page['tsv'])
        header = next(lines, None)
        _need(header is not None and header.split('\t', 12) ==
            ['level', 'page_num', 'block_num', 'par_num', 'line_num', 'word_num',
             'left', 'top', 'width', 'height', 'conf', 'text'], 'Формат слов распознавания не подтверждён.')
        words = []
        for line_number, line in enumerate(lines, 2):
            fields = line.split('\t', 11)  # TSV text is literal, never CSV quoted.
            _need(len(fields) == 12 and all(re.fullmatch(r'-?[0-9]{1,9}', n) is not None for n in fields[:10]),
                  'Строка распознавания не прочитана.')
            numbers = [int(n) for n in fields[:10]]
            if numbers[0] != 5:
                continue
            _need(numbers[1] == 1, 'Слово относится к другой странице распознавания.')
            if len(words) >= MAX_WORDS or len(fields[11]) > 500:
                raise QuoteLimit('Состав слов превышает границы распознавания.')
            _need(re.fullmatch(r'-?[0-9]{1,3}(?:\.[0-9]{1,9})?', fields[10]) is not None,
                'Состав слов превышает границы распознавания.')
            x, y, width, height = numbers[6:10]
            issue = ('degenerate_word_box' if width <= 0 or height <= 0 else
                'word_box_outside_frame' if x < 0 or y < 0 or x+width > page['pixels'][0]
                    or y+height > page['pixels'][1] else 'empty_word_text' if not fields[11].strip() else None)
            words.append({'id': 'p:'+str(page['local_page_zero_based'])+':w:'+str(line_number),
                'tsv_line': line_number, 'ocr_identity': numbers[1:6], 'box': [x, y, x+width, y+height],
                'confidence': float(fields[10]), 'text': fields[11], 'input_issue': issue})
        _need(bool(words), 'На странице не получены распознанные слова.')
        if sum(len(word['text']) for word in words) > MAX_TEXT:
            raise QuoteLimit('Распознанный текст превышает допустимый размер.')
    except (UnicodeError, TypeError, KeyError, OverflowError, RecursionError) as exc:
        raise QuoteProblem('Слова страницы не прочитаны; исходник не изменён.') from exc
    bundle = object.__new__(_NativeWordTokens)
    object.__setattr__(bundle, '_tsv', page['tsv'])
    object.__setattr__(bundle, '_provenance', _canonical(provenance))
    object.__setattr__(bundle, '_words', tuple(_NativeWord(
        word['id'], word['tsv_line'], tuple(word['ocr_identity']), tuple(word['box']),
        word['confidence'], word['text'], word['input_issue']) for word in words))
    return bundle


def from_native_words(page, *, _tokens=None):
    """One selected source page; an internal decoder bundle avoids retokenizing."""
    _need(isinstance(page, dict), 'Страница распознавания не подтверждена.')
    if _tokens is None:
        _tokens = _native_word_tokens(page)
    _need(type(_tokens) is _NativeWordTokens
        and type(getattr(_tokens, '_tsv', None)) is bytes
        and getattr(_tokens, '_tsv', None) is page.get('tsv')
        and type(getattr(_tokens, '_provenance', None)) is bytes
        and type(getattr(_tokens, '_words', None)) is tuple
        and 0 < len(_tokens._words) <= MAX_WORDS
        and all(type(word) is _NativeWord for word in _tokens._words),
        'Внутренний разбор слов не подтверждён.')
    provenance = _native_page_provenance(page)
    _need(_tokens._provenance == _canonical(provenance), 'Исходник разбора слов изменился.')
    words = [dict(id=w.id, tsv_line=w.tsv_line, ocr_identity=list(w.ocr_identity), box=list(w.box),
                  confidence=w.confidence, text=w.text, input_issue=w.input_issue) for w in _tokens.words]
    assignments = [{'word_id': word['id'], 'cell_id': None, 'reason': 'cell_geometry_not_measured'} for word in words]
    body = _body(words, assignments, provenance, None, None, [])
    return {**body, 'content_sha256': digest(body)}


def _body(words, assignments, provenance, reader_sha256, ordering_sha256, fragments):
    native = isinstance(provenance, dict) and provenance.get('method') == 'native_tesseract_words_v1'
    if native:
        _native_provenance(provenance)
        _need(reader_sha256 is None and ordering_sha256 is None,
              'Распознавание слов не подтверждает геометрию или независимую проверку.')
    else:
        _need(isinstance(provenance, dict) and all(_sha(provenance.get(key)) for key in
            ('source_sha256', 'frame_sha256', 'tsv_sha256', 'engine_sha256', 'model_sha256',
             'geometry_sha256', 'producer_receipt_sha256')) and _sha(reader_sha256)
            and _sha(ordering_sha256), 'Не подтверждена привязка текста к исходнику.')
        _need(set(provenance) == PROVENANCE_KEYS
            and all(isinstance(provenance.get(key), str) and
                re.fullmatch(r'[A-Za-z0-9._-]{1,100}', provenance[key]) is not None
                for key in ('geometry_version', 'ocr_geometry_tag'))
            and type(provenance.get('psm')) is int and 0 <= provenance['psm'] <= 13,
            'В происхождении текста есть неподдерживаемые поля.')
        _need(type(provenance.get('local_page_zero_based')) is int
            and provenance['local_page_zero_based'] >= 0
            and provenance.get('global_original_page') is None
            and type(provenance.get('tsv_page_one_based')) is int and provenance['tsv_page_one_based'] == 1
            and provenance.get('diagnostic_only') is True
            and provenance.get('model_status') == 'unsigned_diagnostic_only'
            and type(provenance.get('dpi')) is int and provenance['dpi'] > 0
            and isinstance(provenance.get('pixels'), list) and len(provenance['pixels']) == 2
            and all(type(n) is int and 0 < n <= 25_000_000 for n in provenance['pixels'])
            and math.prod(provenance['pixels']) <= 25_000_000,
            'Страница и диагностический статус распознавания не подтверждены.')
    _need(isinstance(words, list) and 0 < len(words) <= MAX_WORDS
        and isinstance(assignments, list) and len(assignments) == len(words),
        'Состав распознанных слов не подтверждён.')
    wordmap, groups, texts = {}, {}, 0
    for word in words:
        _need(isinstance(word, dict) and isinstance(word.get('id'), str)
            and re.fullmatch(r'(?:p:[0-9]{1,5}:)?w:[0-9]{1,9}', word['id']) is not None
            and word['id'] not in wordmap and isinstance(word.get('text'), str)
            and len(word['text']) <= 500, 'Идентификаторы распознанных слов неоднозначны.')
        _need(set(word) <= {'id', 'tsv_line', 'ocr_identity', 'box', 'confidence', 'text', 'input_issue'}
            and type(word.get('tsv_line')) is int and word['tsv_line'] > 0
            and word['id'] == ('p:'+str(provenance['local_page_zero_based'])+':' if native else '')+'w:'+str(word['tsv_line'])
            and type(word.get('confidence')) in (int, float) and math.isfinite(word['confidence'])
            and (word.get('input_issue') is None or isinstance(word['input_issue'], str)
                 and re.fullmatch(r'[a-z_]{1,100}', word['input_issue']) is not None),
            'Метаданные распознанного слова не подтверждены.')
        wordmap[word['id']] = word
        texts += len(word['text'])
        key = word.get('ocr_identity')
        valid = isinstance(key, list) and len(key) == 5 and all(type(n) is int and n > 0 for n in key)
        _need(not valid or key[0] == provenance['tsv_page_one_based'],
              'Слово относится к другой странице распознавания.')
        group = ('line', *key[:4]) if valid else ('unknown', word['id'])
        groups.setdefault(group, []).append(word['id'])
    if native and texts > MAX_TEXT:
        raise QuoteLimit('Распознанный текст превышает допустимый размер.')
    _need(texts <= MAX_TEXT, 'Распознанный текст превышает допустимый размер.')
    amap = {}
    for assignment in assignments:
        _need(isinstance(assignment, dict) and assignment.get('word_id') in wordmap
            and assignment['word_id'] not in amap
            and set(assignment) == {'word_id', 'cell_id', 'reason'}
            and (isinstance(assignment.get('cell_id'), str)
                 and re.fullmatch(r'c:[0-9]{1,5}', assignment['cell_id']) is not None and assignment.get('reason') is None
                 or assignment.get('cell_id') is None and isinstance(assignment.get('reason'), str)
                 and re.fullmatch(r'[a-z_]{1,100}', assignment['reason']) is not None),
            'Не сохранены причины несопоставленных слов.')
        amap[assignment['word_id']] = assignment
    _need(set(amap) == set(wordmap), 'Часть распознанных слов потеряна.')
    _need(isinstance(fragments, list) and len(fragments) <= 10_000,
          'Не прочитаны ограничения порядка фрагментов.')
    seen_fragments, fragment_words = set(), []
    for fragment in fragments:
        _need(isinstance(fragment, dict) and isinstance(fragment.get('cell_id'), str)
            and fragment['cell_id'] not in seen_fragments,
            'Фрагменты распознавания неоднозначны.')
        seen_fragments.add(fragment['cell_id'])
        ids = fragment.get('original_word_ids')
        _need(isinstance(ids, list) and len(ids) <= len(wordmap)
            and all(isinstance(wid, str) for wid in ids) and len(ids) == len(set(ids))
            and all(wid in amap and amap[wid].get('cell_id') == fragment['cell_id'] for wid in ids),
            'Фрагмент не соответствует исходным словам.')
        fragment_words.extend(ids)
        ordered, reason = fragment.get('candidate_word_ids'), fragment.get('order_reason')
        if reason is None:
            _need(isinstance(ordered, list) and len(ordered) == len(ids)
                and all(isinstance(wid, str) for wid in ordered)
                and len(set(ordered)) == len(ordered) and set(ordered) == set(ids),
                'Не сохранена неопределённость порядка фрагмента.')
        else:
            _need(isinstance(reason, str) and ordered is None and fragment.get('candidate_text') is None,
                'Не сохранена неопределённость порядка фрагмента.')
        expected_text, previous = [], None
        if reason is None:
            for wid in ordered:
                identity = wordmap[wid].get('ocr_identity')
                key = identity[:4] if isinstance(identity, list) else None
                if key != previous or not expected_text:
                    expected_text.append([])
                expected_text[-1].append(wordmap[wid]['text'])
                previous = key
        _need(reason is not None or fragment.get('candidate_text') ==
              '\n'.join(' '.join(line) for line in expected_text),
            'Не сохранена неопределённость порядка фрагмента.')
    _need(len(fragment_words) == len(set(fragment_words)) and set(fragment_words) ==
          {wid for wid, assignment in amap.items() if assignment.get('cell_id') is not None},
          'Состав сопоставленных фрагментов изменился.')
    lines = []
    for key, ids in groups.items():
        ordered, reason = None, 'invalid_native_line_identity'
        if key[0] == 'line':
            candidate = sorted(ids, key=lambda wid: wordmap[wid]['ocr_identity'][4])
            numbers = [wordmap[wid]['ocr_identity'][4] for wid in candidate]
            boxes = [wordmap[wid].get('box') for wid in candidate]
            valid = all(isinstance(b, list) and len(b) == 4
                and all(type(n) in (int, float) and math.isfinite(n) for n in b)
                and 0 <= b[0] < b[2] <= provenance['pixels'][0]
                and 0 <= b[1] < b[3] <= provenance['pixels'][1] for b in boxes)
            reason = ('duplicate_native_word_ordinal' if len(set(numbers)) != len(numbers)
                      else 'invalid_word_box' if not valid
                      else 'native_order_spatial_conflict' if any(a[0] > b[0] for a, b in zip(boxes, boxes[1:]))
                      else None)
            if reason is None:
                ordered = candidate
        lines.append({'line_id': 'l:'+str(len(lines)),
            'native_line_identity': list(key[1:]) if key[0] == 'line' else None,
            'source_word_ids': ids, 'ordered_word_ids': ordered, 'order_reason': reason,
            'recognized_text': ' '.join(wordmap[wid]['text'] for wid in ordered) if ordered else None})
    return {'schema': SCHEMA, 'state': 'unreviewed', 'notice': NOTICE,
        'provenance': copy.deepcopy(provenance), 'reader_result_sha256': reader_sha256,
        'ordering_result_sha256': ordering_sha256, 'words': copy.deepcopy(words),
        'assignments': copy.deepcopy(assignments), 'lines': lines,
        'cell_fragments': copy.deepcopy(fragments),
        'word_conservation': {'words': len(words), 'listed_once': sum(len(x['source_word_ids']) for x in lines),
            'assigned': sum(a.get('cell_id') is not None for a in assignments),
            'unassigned': sum(a.get('cell_id') is None for a in assignments)},
        'model_status': provenance['model_status'], 'text_accuracy_accepted': False,
        'header_approval': False, 'financial_adoption': False, 'calculation_eligible': False,
        'launch_evidence': 'native_page_process_completed' if native else 'not_verified_by_quote_projection'}


def from_retained(raw: bytes, *, expected_sha256: str):
    """Prepare a quoted-text DTO; the caller owns any separately authorized save."""
    _need(type(raw) is bytes and len(raw) <= MAX_BYTES and _sha(expected_sha256)
        and hashlib.sha256(raw).hexdigest() == expected_sha256, 'Сохранённый результат распознавания изменился.')
    def pairs(items):
        result = {}
        for key, value in items:
            _need(key not in result, 'Повторяющийся ключ сохранённого результата.')
            result[key] = value
        return result
    try:
        retained = json.loads(raw, object_pairs_hook=pairs)
        original = retained['original_reader_output']
        reader = original['result']
        _need(original['header_schema'] == {} and original['relations'] == []
            and retained['calculation_eligible'] is False and retained['quality_pass'] is False
            and retained['table_or_financial_adoption'] is False
            and reader['calculation_eligible'] is False and reader['quality_pass'] is False
            and reader['table_or_financial_adoption'] is False,
            'Результат не является неприменённым текстом.')
        _need(retained.get('typed_fields_modified') is False
            and type(retained.get('numeric_fields_parsed')) is int and retained['numeric_fields_parsed'] == 0
            and retained.get('header_dictionary_applied') is False,
            'Назначение полей не должно переноситься в цитаты.')
        source_fragments = retained.get('cell_order_evidence')
        _need(isinstance(source_fragments, list) and len(source_fragments) <= 10_000
            and all(isinstance(value, dict) for value in source_fragments),
            'Не прочитаны ограничения порядка фрагментов.')
        fragments = [{key: value.get(key) for key in ('cell_id', 'original_aggregate_text',
            'original_word_ids', 'candidate_word_ids', 'candidate_text', 'order_reason')}
            for value in source_fragments]
        body = _body(reader['words'], reader['assignments'], reader['provenance'],
                     retained['input_reader_sha256'], expected_sha256, fragments)
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError) as exc:
        if isinstance(exc, QuoteProblem):
            raise
        raise QuoteProblem('Сохранённый результат распознавания не прочитан.') from None
    return {**body, 'content_sha256': digest(body)}


def validate(value, record):
    _need(isinstance(value, dict) and isinstance(record, dict), 'Текст скана не связан с документом.')
    try:
        body = _body(value.get('words'), value.get('assignments'), value.get('provenance'),
                     value.get('reader_result_sha256'), value.get('ordering_result_sha256'), value.get('cell_fragments'))
    except (TypeError, KeyError, IndexError, RecursionError, OverflowError):
        raise QuoteProblem('Структура сохранённых цитат скана не прочитана.') from None
    _need(value == {**body, 'content_sha256': digest(body)}, 'Сохранённые цитаты скана изменились.')
    p = body['provenance']
    _need(not record.get('removed_at') and isinstance(record.get('scan'), dict)
        and p['source_sha256'] == record.get('sha256') and type(record.get('pages')) is int
        and p['local_page_zero_based'] < record['pages'], 'Цитаты относятся к другому файлу или странице.')
    return copy.deepcopy(value)


def previews(records):
    """Project only a retained observation on its exact currently listed source."""
    result, seen, word_count = [], set(), 0
    for record in records:
        if record.get('removed_at'):
            continue
        import developaid_contract_scan_body_cache as cache
        values = record.get('scan_source_quotes') or []
        _need(isinstance(values, list), 'Не прочитан список цитат скана.')
        if cache.encoded(record):
            values = (q for q, _ in cache.page_views(record, tables=False))
        try:
            source_values = iter(values)
            for value in source_values:
                quote = validate(value, record)
                word_count += len(quote['words'])
                _need(word_count <= MAX_WORDS, 'Слишком много сохранённых слов для одного просмотра.')
                key = (record['sha256'], quote['provenance']['local_page_zero_based'])
                _need(key not in seen, 'Для страницы сохранены неоднозначные цитаты скана.')
                seen.add(key)
                filename = str(record.get('filename') or '').replace('\\', '/').rsplit('/', 1)[-1]
                result.append({'source': {'sha256': record['sha256'], 'filename': filename,
                    'title': record.get('title') or ''}, 'quote': quote})
        except cache.CacheProblem as exc:
            raise QuoteProblem(str(exc)) from None
    _canonical(result)
    return result


def visible_previews(listed):
    records = listed.get('documents') or []
    _need(isinstance(records, list) and all(isinstance(r, dict) for r in records), 'Список документов не прочитан.')
    shas = [r.get('sha256') for r in records]
    _need(len(shas) == len(set(shas)), 'Источники цитат неоднозначны.')
    return previews(records)
