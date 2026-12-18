"""Распознавание PDF-скана: одна реализация на весь сервис.

Скан без текстового слоя — это не пустой документ, и молча вернуть пустую
строку значит выдать «не смогли прочитать» за «в документе ничего нет». Пока
распознавание жило внутри читателя распоряжений о торгах, оно отвечало на один
вопрос — где адрес площадки; тизер и справка по участку упирались в тот же скан
и получали отказ, хотя средство лежало в двух модулях от них.

Две половины, и обе обязаны быть на месте. Растеризует страницу `pymupdf`,
читает буквы `tesseract` с русским словарём; в образе стоит и то и другое.
Проверять только одну половину нельзя: `tesseract` в образе есть с 31.08.2026,
а `pymupdf` не был объявлен нигде — и `ocr_available()` отвечало «да» ровно до
`import pymupdf`, после которого распознавание распоряжений умирало
`ModuleNotFoundError`. Тот же класс, что «файл лежит и корень принят — разные
вещи»: проверка половины says «умеем» о том, чего нет.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import contextlib
import contextvars
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import stat
import sys
import tempfile
import time
import document_processing

# Плотность растра. Двести точек — то, на чём распознавание распоряжений о
# торгах сошлось с прописью; ниже начинают путаться цифры, выше растёт время
# на страницу, а платим мы им.
DEFAULT_DPI = 200
# Сколько ждём распознавание ОДНОЙ страницы. Человек ждёт ответа в окне, и
# зависшая страница не имеет права держать его до конца бесконечности.
PAGE_TIMEOUT_SECONDS = 60
MAX_RASTER_PIXELS = 25_000_000
MAX_FRAME_BYTES = 16 * 1024**2
MAX_PAGE_OUTPUT_BYTES = 16 * 1024**2  # Each of the two native outputs; 32 MiB total.
_WORD_CAPTURE = contextvars.ContextVar('pdf_ocr_word_capture', default=None)
_LIMITED_EXEC = ('import ctypes,os,resource,signal,sys; '
    'libc=ctypes.CDLL(None,use_errno=True); '
    'parent=int(sys.argv[1]); '
    'result=libc.prctl(1,signal.SIGKILL,0,0,0); '
    'restricted=libc.prctl(38,1,0,0,0); '
    'os._exit(125) if result!=0 or restricted!=0 or os.getppid()!=parent else None; '
    'os._exit(125) if os.stat(sys.argv[4]).st_mode & 0o6000 else None; '
    'resource.setrlimit(resource.RLIMIT_AS,(2147483648,2147483648)); '
    'resource.setrlimit(resource.RLIMIT_CPU,(int(sys.argv[2]),int(sys.argv[2]))); '
    'resource.setrlimit(resource.RLIMIT_FSIZE,(int(sys.argv[3]),int(sys.argv[3]))); '
    'os.execv(sys.argv[4],sys.argv[4:])')


@contextlib.contextmanager
def capture_words(*, require_header=True, expected_pages=None, psm=6, model_scope=None):
    """Collect only the selected reads of the existing bounded page search."""
    if type(psm) is not int or psm not in (6, 11):
        raise ValueError('Режим распознавания слов не поддерживается.')
    if model_scope not in (None, 'contracts_body') or (
            model_scope is not None and (psm != 11 or require_header is not False)):
        raise ValueError('Область распознавания слов не поддерживается.')
    state = {'pages': [], 'errors': [], 'profile': None, 'require_header': require_header,
             'expected_pages': expected_pages, 'psm': psm,
             'orientation_candidates': [], 'orientation_decisions': []}
    if model_scope is not None:
        state['model_scope'] = model_scope
    token = _WORD_CAPTURE.set(state)
    try:
        yield state
    finally:
        # Selected renderer bytes are transient, even after a cancelled body read.
        for page in state['pages']:
            page.pop('_frame_png', None)
            page.pop('_word_tokens', None)
            page.pop('_text_bytes', None)
        _WORD_CAPTURE.reset(token)


def _native_environment(tessdata_dir=None):
    """The established allowlist, with a child-local explicit model selection."""
    env = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'LC_ALL': 'C.UTF-8',
           'OMP_THREAD_LIMIT': '1', 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1'}
    prefix = tessdata_dir if tessdata_dir is not None else os.environ.get('TESSDATA_PREFIX')
    if prefix:
        env['TESSDATA_PREFIX'] = str(prefix)
    return env


def _limited_run(args, *, input_bytes=None, stdout_path=None, seconds=PAGE_TIMEOUT_SECONDS,
                 file_bytes=MAX_PAGE_OUTPUT_BYTES, tessdata_dir=None):
    """One owned child, fixed resource bounds; no inherited application secrets."""
    if not sys.platform.startswith('linux'):
        raise Unavailable('Распознавание с координатами недоступно в этой среде.')
    if input_bytes is not None and len(input_bytes) > MAX_FRAME_BYTES:
        raise BoundExceeded('Растр страницы превышает допустимый размер.')
    document_processing.check()
    timeout = document_processing.remaining(min(seconds, PAGE_TIMEOUT_SECONDS))
    env = _native_environment(tessdata_dir)
    with contextlib.ExitStack() as stack:
        output = subprocess.DEVNULL
        if stdout_path is not None:
            fd = os.open(stdout_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            output = stack.enter_context(os.fdopen(fd, 'wb'))
        process = subprocess.Popen([sys.executable, '-I', '-S', '-c', _LIMITED_EXEC,
            str(os.getpid()), str(max(1, math.ceil(timeout))), str(file_bytes), *args],
            stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
            stdout=output, stderr=subprocess.DEVNULL, env=env, close_fds=True, start_new_session=True)
        try:
            import select
            until, offset = time.monotonic()+timeout, 0
            pending = memoryview(input_bytes) if input_bytes is not None else None
            writer = process.stdin
            if writer is not None:
                descriptor = writer.fileno()
                os.set_blocking(descriptor, False)
                writable = select.poll()
                writable.register(descriptor, select.POLLOUT | select.POLLERR | select.POLLHUP)
                if not pending:
                    writer.close()
                    writer = None
            while True:
                document_processing.check()
                left = until-time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(args, timeout)
                if writer is not None:
                    if process.poll() is not None:
                        raise BoundExceeded('Процесс распознавания завершился до передачи всего растра.')
                    try:
                        sent = os.write(descriptor, pending[offset:offset+65536])
                    except BlockingIOError:
                        sent = 0
                    except BrokenPipeError:
                        raise BoundExceeded('Процесс распознавания не принял весь растр.') from None
                    offset += sent
                    if offset == len(pending):
                        writer.close()
                        writer = None
                    else:
                        writable.poll(max(0, int(min(left, 0.1)*1000)))
                        continue
                try:
                    process.wait(timeout=min(left, 0.1))
                    break
                except subprocess.TimeoutExpired:
                    pass
        except BaseException as exc:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
            if isinstance(exc, subprocess.TimeoutExpired):
                raise BoundExceeded('Время распознавания страницы истекло.') from None
            raise
        finally:
            if process.stdin is not None:
                with contextlib.suppress(OSError):
                    process.stdin.close()
        if process.returncode:
            raise BoundExceeded('Распознавание страницы с координатами не завершилось в заданных границах.')
    document_processing.check()


def _bounded_file(path, maximum):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > maximum:
            raise BoundExceeded('Результат распознавания превышает допустимый размер.')
        with os.fdopen(fd, 'rb', closefd=False) as source:
            raw = source.read(maximum+1)
        if (len(raw) > maximum or _stamp(os.fstat(fd)) != _stamp(before)
                or _stamp(Path(path).stat(follow_symlinks=False)) != _stamp(before)):
            raise Unavailable('Результат распознавания изменился во время чтения.')
        return raw
    finally:
        os.close(fd)


def _asset_digest(path, maximum, pins=None):
    requested = Path(path).absolute()
    alias = _stamp(requested.lstat())
    path = requested.resolve(strict=True)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Unavailable('Профиль установленного распознавания не подтверждён.')
        if info.st_size > maximum:
            raise BoundExceeded('Профиль распознавания превышает допустимый размер.')
        digest, size = hashlib.sha256(), 0
        while block := os.read(fd, 1024*1024):
            document_processing.check()
            size += len(block)
            if size > maximum:
                raise BoundExceeded('Профиль распознавания превышает допустимый размер.')
            digest.update(block)
        if size != info.st_size or _stamp(os.fstat(fd)) != _stamp(info) or _stamp(path.stat()) != _stamp(info):
            raise Unavailable('Профиль распознавания изменился во время чтения.')
        if requested.resolve(strict=True) != path or _stamp(requested.lstat()) != alias:
            raise Unavailable('Путь компонента распознавания изменился во время чтения.')
        if pins is not None:
            pins[str(requested)] = alias
            pins[str(path)] = _stamp(info)
        return digest.hexdigest()
    finally:
        os.close(fd)


def _stamp(info):
    return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink,
            info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _word_profile(*, psm=6, tessdata_dir=None, model_pin=None):
    """Fingerprint assets actually selected by the native command, only on use."""
    if type(psm) is not int or psm not in (6, 11):
        raise ValueError('Режим распознавания слов не поддерживается.')
    if (tessdata_dir is None) != (model_pin is None):
        raise Unavailable('Выбор русского словаря не подтверждён.')
    if model_pin is not None and not (isinstance(tessdata_dir, str) and tessdata_dir
            and Path(tessdata_dir).is_absolute() and isinstance(model_pin, dict)
            and isinstance(model_pin.get('sha256'), str)
            and re.fullmatch('[a-f0-9]{64}', model_pin['sha256'])
            and type(model_pin.get('bytes')) is int and 0 < model_pin['bytes'] <= 128*1024**2):
        raise Unavailable('Выбор русского словаря не подтверждён.')
    engine = shutil.which('tesseract')
    if not engine:
        raise Unavailable('В среде нет программы распознавания.')
    engine = str(Path(engine).resolve(strict=True))
    with tempfile.TemporaryDirectory(prefix='developaid-ocr-profile-') as folder:
        listing, version = Path(folder)/'languages', Path(folder)/'version'
        configured = tessdata_dir if tessdata_dir is not None else os.environ.get('TESSDATA_PREFIX')
        language_args = (['--tessdata-dir', str(Path(configured).resolve(strict=True))] if configured else [])
        selected = language_args[1] if tessdata_dir is not None else None
        child = {'tessdata_dir': selected} if selected is not None else {}
        _limited_run([engine, *language_args, '--list-langs'], stdout_path=listing, seconds=5, file_bytes=64*1024, **child)
        _limited_run([engine, '--version'], stdout_path=version, seconds=5, file_bytes=64*1024, **child)
        languages = _bounded_file(listing, 64*1024).decode('utf-8', errors='strict')
        match = re.search(r'^List of available languages in "([^"\n]+)"', languages)
        if match is None or 'rus' not in languages.splitlines()[1:]:
            raise Unavailable('Путь установленного русского словаря не определён.')
        directory = Path(match[1]).resolve(strict=True)
        if selected is not None and directory != Path(selected):
            raise Unavailable('Программа выбрала другой русский словарь.')
        version_lines = _bounded_file(version, 64*1024).decode('utf-8', errors='strict').splitlines()
        if not version_lines:
            raise Unavailable('Версия установленной программы распознавания не определена.')
        engine_version = version_lines[0][:120]
        if re.fullmatch(r'tesseract [A-Za-z0-9.+_-]{1,100}', engine_version) is None:
            raise Unavailable('Версия установленной программы распознавания не определена.')
    import pymupdf
    pins = {}
    configuration = {'language': 'rus', 'psm': psm, 'outputs': ['txt', 'tsv'],
        'parameter_source': 'inline',
        'parameters': {'tessedit_create_txt': '1', 'tessedit_create_tsv': '1'}}
    public = {'engine': 'tesseract', 'engine_version': engine_version,
        'engine_sha256': _asset_digest(engine, 64*1024**2, pins),
        'model_sha256': _asset_digest(directory/'rus.traineddata',
            model_pin['bytes'] if model_pin is not None else 128*1024**2, pins),
        'renderer': 'pymupdf', 'renderer_version': str(pymupdf.VersionBind),
        'renderer_module_sha256': _asset_digest(pymupdf.__file__, 4*1024**2, pins),
        'configuration': configuration, 'accuracy_accepted': False}
    if model_pin is not None and (public['model_sha256'] != model_pin['sha256']
            or pins[str(directory/'rus.traineddata')][4] != model_pin['bytes']):
        raise Unavailable('Русский словарь для текста договоров не совпал с закреплённой версией.')
    public['profile_sha256'] = hashlib.sha256(json.dumps(public, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'public': public, 'engine_path': engine, 'tessdata_dir': str(directory),
            'asset_stamps': pins}


def _capture_profile(capture):
    """Only the explicit BODY caller acquires the isolated model directory."""
    psm = capture.get('psm', 6)
    if capture.get('model_scope') == 'contracts_body':
        from contracts_body_ocr_model import load_manifest
        model = load_manifest()
        directory = os.environ.get(model['environment_selector'], '').strip()
        if not directory or not Path(directory).is_absolute():
            raise Unavailable('Русский словарь для текста договоров не настроен.')
        return _word_profile(psm=psm, tessdata_dir=directory,
                             model_pin={key: model['model'][key] for key in ('sha256', 'bytes')})
    return _word_profile() if psm == 6 else _word_profile(psm=psm)


def _recognized_words(png, capture):
    psm = capture.get('psm', 6)
    if type(psm) is not int or psm not in (6, 11):
        raise Unavailable('Режим распознавания слов не подтверждён.')
    if capture['profile'] is None:
        capture['profile'] = _capture_profile(capture)
    profile = capture['profile']
    if type(profile['public']['configuration']['psm']) is not int or profile['public']['configuration']['psm'] != psm:
        raise Unavailable('Профиль распознавания не соответствует выбранному режиму.')
    def unchanged():
        if any(_stamp(Path(path).lstat()) != stamp for path, stamp in profile.get('asset_stamps', {}).items()):
            raise Unavailable('Установленное распознавание изменилось во время чтения.')
    unchanged()
    child = ({'tessdata_dir': profile['tessdata_dir']}
             if capture.get('model_scope') == 'contracts_body' else {})
    with tempfile.TemporaryDirectory(prefix='developaid-ocr-page-') as folder:
        base = Path(folder)/'page'
        _limited_run([profile['engine_path'], 'stdin', str(base), '--tessdata-dir', profile['tessdata_dir'],
            '-l', 'rus', '--psm', str(psm), '-c', 'tessedit_create_txt=1',
            '-c', 'tessedit_create_tsv=1'], input_bytes=png, **child)
        text_bytes = _bounded_file(base.with_suffix('.txt'), MAX_PAGE_OUTPUT_BYTES)
        try:
            tsv = _bounded_file(base.with_suffix('.tsv'), MAX_PAGE_OUTPUT_BYTES)
        except BoundExceeded:
            raise
        except (OSError, Unavailable):
            tsv = None  # The same successful process can still supply the legacy header.
    unchanged()
    return {'text': text_bytes.decode('utf-8', errors='replace'), '_text_bytes': text_bytes,
        'text_sha256': hashlib.sha256(text_bytes).hexdigest(),
        'tsv_sha256': hashlib.sha256(tsv).hexdigest() if tsv is not None else None, 'tsv': tsv,
        'frame_sha256': hashlib.sha256(png).hexdigest(), 'profile': profile['public']}


def _page_read(page, dpi, *, turn=0):
    import pymupdf
    capture = _WORD_CAPTURE.get()
    pixmap = (page.get_pixmap(matrix=pymupdf.Matrix(dpi/72, dpi/72).prerotate(turn))
              if turn else page.get_pixmap(dpi=dpi))
    if capture is not None and (pixmap.width*pixmap.height > MAX_RASTER_PIXELS):
        raise BoundExceeded('Растр страницы превышает допустимый размер.')
    png = pixmap.tobytes('png')
    if capture is None:
        return {'text': _recognized(png)}
    if len(png) > MAX_FRAME_BYTES:
        raise BoundExceeded('Растр страницы превышает допустимый размер.')
    if capture.get('disabled'):
        return {'text': _recognized_header_fallback(png) if capture['require_header'] else ''}
    if capture['profile'] is None:
        try:
            capture['profile'] = _capture_profile(capture)
        except BoundExceeded:
            raise
        except (OSError, ValueError, Unavailable):
            capture['disabled'] = True
            capture['errors'].append('runtime_profile_unavailable')
            return {'text': _recognized_header_fallback(png) if capture['require_header'] else ''}
    result = _recognized_words(png, capture)
    result.update(pixels=[pixmap.width, pixmap.height], dpi=dpi, rotation=turn, _frame_png=png)
    return result
# Сколько русских слов от четырёх букв должно найтись на странице, чтобы
# считать её стоящей прямо. Акт КС-2 и график сканируют альбомным листом,
# положенным боком: прямо такая страница даёт два-три десятка обрывков,
# повёрнутая — больше сотни слов.
UPRIGHT_WORDS = 80
_WORD = re.compile(r"[А-Яа-яЁё]{4,}")


def _native_orientation_evidence(result, *, source_sha256, local_page_zero_based, _tokens=None):
    """One scoring pass over the strict decoder's immutable native tokens."""
    import statistics
    document_processing.check()
    sha = lambda value: value if isinstance(value, str) and re.fullmatch(r'[a-f0-9]{64}', value) else None
    profile = result.get('profile') if isinstance(result.get('profile'), dict) else {}
    pixels = result.get('pixels')
    pixels = list(pixels) if isinstance(pixels, (list, tuple)) and len(pixels) == 2 and all(type(n) is int and n > 0 for n in pixels) else None
    rotation = result.get('rotation')
    rotation = rotation if type(rotation) is int and rotation in (0, 90, 270) else None
    dpi = result.get('dpi')
    dpi = dpi if type(dpi) is int and dpi > 0 else None
    evidence = dict(schema='native-ocr-orientation-evidence-v1', source_sha256=sha(source_sha256),
        local_page_zero_based=local_page_zero_based if type(local_page_zero_based) is int and 0 <= local_page_zero_based < 100000 else None,
        rotation=rotation, dpi=dpi, pixels=pixels, frame_sha256=sha(result.get('frame_sha256')),
        text_sha256=sha(result.get('text_sha256')), tsv_sha256=sha(result.get('tsv_sha256')),
        profile_sha256=sha(profile.get('profile_sha256')), tokens=0, confident_tokens=0,
        confidence_threshold=60, confidence_fraction=0.0, median_confidence=None,
        readable_lines=0, score=0.0, eligible=False, reason='native_words_unavailable',
        accuracy_accepted=False, financial_adoption=False, header_approval=False)
    if _tokens is None:
        return evidence
    words, confidences, lines, bad, identities = _tokens.words, [], {}, False, set()
    for index, word in enumerate(words):
        if index % 128 == 0:
            document_processing.check()
        identity = word.ocr_identity
        valid = (len(identity) == 5 and all(type(n) is int and n > 0 for n in identity)
            and identity[0] == 1 and word.input_issue is None and bool(word.text.strip())
            and math.isfinite(word.confidence) and 0 <= word.confidence <= 100
            and identity not in identities)
        identities.add(identity)
        bad |= not valid
        confidences.append(word.confidence if valid else 0.0)
        if valid and word.confidence >= 60:
            evidence['confident_tokens'] += 1
            if not re.search(r'[\x00-\x1f\ufffd]', word.text):
                lines[identity[:4]] = lines.get(identity[:4], 0) + len(re.findall(r'[^\W\d_]{2,}', word.text))
    count = len(words)
    median = statistics.median(confidences) if count else None
    fraction = evidence['confident_tokens']/count if count else 0.0
    readable = sum(n >= 2 for n in lines.values())
    evidence.update(tokens=count, confidence_fraction=round(fraction, 6), median_confidence=median,
                    readable_lines=readable, score=round((median or 0.0)*fraction, 6))
    raw = result.get('_text_bytes')
    if type(raw) is bytes and len(raw) > MAX_PAGE_OUTPUT_BYTES:
        raise BoundExceeded('Текст страницы превышает допустимый размер.')
    pair = (type(raw) is bytes and evidence['text_sha256'] == hashlib.sha256(raw).hexdigest()
        and raw.decode('utf-8', errors='replace') == result.get('text')
        and type(result.get('tsv')) is bytes
        and evidence['tsv_sha256'] == hashlib.sha256(result['tsv']).hexdigest())
    reason = ('native_output_pair_unbound' if not pair else 'native_word_evidence_invalid' if bad else
              'too_few_native_tokens' if count < 8 else
              'low_native_confidence' if evidence['confident_tokens']*10 < count*6 else
              'insufficient_readable_lines' if readable < 2 else 'confidence_line_quality_gate')
    evidence.update(reason=reason, eligible=reason == 'confidence_line_quality_gate')
    document_processing.check()
    return evidence


def _native_orientation_candidate(result, source_sha256, local_page_zero_based, capture):
    import developaid_contract_scan_quotes as quotes
    page = {**result, 'source_sha256': source_sha256, 'local_page_zero_based': local_page_zero_based}
    try:
        tokens = quotes._native_word_tokens(page)
    except quotes.QuoteLimit as exc:
        raise BoundExceeded(str(exc)) from None
    except (quotes.QuoteProblem, KeyError, TypeError, ValueError, OverflowError):
        tokens = None
    result['_word_tokens'] = tokens
    evidence = _native_orientation_evidence(result, source_sha256=source_sha256,
        local_page_zero_based=local_page_zero_based, _tokens=tokens)
    result['orientation_evidence'] = evidence
    if len(capture['orientation_candidates']) >= 9:
        raise BoundExceeded('Слишком много проверок ориентации в одном документе.')
    capture['orientation_candidates'].append(evidence)
    return result


def _native_orientation_choice(page, result, dpi, upright, source_sha256, index, capture):
    result = _native_orientation_candidate(result, source_sha256, index, capture)
    scores = [result['orientation_evidence']]
    if upright and not scores[0]['eligible']:
        for turn in (90, 270):
            turned = _native_orientation_candidate(_page_read(page, dpi, turn=turn), source_sha256, index, capture)
            scores.append(turned['orientation_evidence'])
            loser = result
            if turned['orientation_evidence']['score'] > result['orientation_evidence']['score']:
                result = turned
            else:
                loser = turned
            for key in ('_frame_png', '_word_tokens', '_text_bytes'):
                loser.pop(key, None)
    decision = _native_orientation_decision(result, scores)
    result['orientation_decision'] = decision
    capture['orientation_decisions'].append(decision)
    if decision['state'] == 'unresolved':
        capture['errors'].append('orientation_unresolved')
        result.pop('_frame_png', None)  # Raw quotes survive; no unconfirmed geometry/roles.
    return result


def _native_orientation_decision(result, scores):
    """Pure decision boundary; selected bytes still exist until the caller discards them."""
    selected = result['orientation_evidence']
    ordered = sorted((row['score'] for row in scores), reverse=True)
    margin = round(ordered[0]-ordered[1], 6) if len(ordered) > 1 else None
    supported = selected['eligible'] and (margin is None or margin >= 10)
    reason = ('quality_gate_alternatives_not_tested' if supported and margin is None else
              'quality_margin_supported' if supported else
              'quality_margin_ambiguous' if selected['eligible'] else 'insufficient_native_evidence')
    decision = {key: selected[key] for key in ('source_sha256', 'local_page_zero_based', 'rotation',
        'frame_sha256', 'text_sha256', 'tsv_sha256', 'profile_sha256', 'score')}
    decision.update(state='quality_supported' if supported else 'unresolved', reason=reason,
        alternatives_tested=len(scores) > 1, margin=margin, accuracy_accepted=False,
        financial_adoption=False, header_approval=False)
    return decision


class Unavailable(RuntimeError):
    """Распознавания нет — это отказ, а не пустой ответ."""

    def __init__(self, message: str = "") -> None:
        super().__init__(message)
        # Подпись написана нами для человека: её отдают наружу вместо
        # `str(exc)`, чтобы в ответ не уходило ничего, кроме этого текста.
        self.public_message = str(message)


class BoundExceeded(Unavailable):
    """No component publication after a resource/time/size bound is hit."""


def available() -> bool:
    """Есть ли обе половины. Половина — это «нет»."""
    return bool(shutil.which("tesseract")) and _rasterizer_ready()


def unavailable_reason() -> str:
    """Чего именно не хватает. Пусто — всё на месте."""
    missing = []
    if not shutil.which("tesseract"):
        missing.append("tesseract")
    if not _rasterizer_ready():
        missing.append("pymupdf")
    return ("в образе нет " + " и ".join(missing)) if missing else ""


def _rasterizer_ready() -> bool:
    try:
        import pymupdf  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _words(text: str) -> int:
    return len(_WORD.findall(text))


def _recognized(png: bytes) -> str:
    # Keep the established plain-text service contract for existing callers.
    document_processing.check()
    timeout = document_processing.remaining(PAGE_TIMEOUT_SECONDS)
    done = subprocess.run(
        ['tesseract', 'stdin', 'stdout', '-l', 'rus', '--psm', '6'],
        input=png, capture_output=True, timeout=timeout)
    document_processing.check()
    if done.returncode:
        raise Unavailable('Распознавание страницы не выполнилось; проверьте '
                          'Tesseract и наличие русского словаря на сервере.')
    return done.stdout.decode('utf-8', errors='replace')


def _recognized_header_fallback(png):
    """No profile proof is fabricated when only the legacy header can be read."""
    with tempfile.TemporaryDirectory(prefix='developaid-ocr-text-') as folder:
        output = Path(folder)/'text'
        _limited_run([shutil.which('tesseract') or 'tesseract', 'stdin', 'stdout', '-l', 'rus', '--psm', '6'],
                     input_bytes=png, stdout_path=output)
        return _bounded_file(output, MAX_PAGE_OUTPUT_BYTES).decode('utf-8', errors='replace')


def text(pdf: bytes, pages: int = 3, dpi: int = DEFAULT_DPI, *,
         page_indices: list[int] | None = None, upright: bool = False) -> str:
    """Распознать первые страницы документа.

    Сколько страниц — решает вызывающий: у распоряжения о торгах адрес, цена и
    задаток стоят в начале, у тизера числа рассыпаны по всему листу. Общего
    правильного числа тут нет, поэтому умолчание маленькое, а не щедрое.

    `upright` — страница могла лечь боком: если прямо слов меньше
    `UPRIGHT_WORDS`, она читается ещё повёрнутой на четверть оборота в обе
    стороны, и остаётся чтение, где слов больше.
    """
    reason = unavailable_reason()
    if reason:
        raise Unavailable(
            f"Распознавание недоступно: {reason}. Документ — скан, и без "
            "распознавания текста из него не достать.")
    import pymupdf

    document = pymupdf.open(stream=pdf, filetype="pdf")
    try:
        capture = _WORD_CAPTURE.get()
        if capture is not None and capture['expected_pages'] is not None and document.page_count != capture['expected_pages']:
            raise BoundExceeded('Число страниц исходного PDF не соответствует сохранённому разбору.')
        indices = (list(dict.fromkeys(page_indices)) if page_indices is not None
                   else list(range(min(max(0, int(pages)), document.page_count))))
        out: list[str] = []
        for index in indices:
            document_processing.check()
            if not isinstance(index, int) or not 0 <= index < document.page_count:
                raise ValueError("Номер страницы вне документа")
            page = document[index]
            rect = getattr(page,'rect',None)
            if rect is not None and (rect.width*float(dpi)/72)*(rect.height*float(dpi)/72) > MAX_RASTER_PIXELS:
                raise BoundExceeded('Страница PDF слишком велика для распознавания: пришлите её в меньшем разрешении.')
            result = _page_read(page, dpi)
            capture = _WORD_CAPTURE.get()
            if capture is not None and not capture.get('disabled'):
                result = _native_orientation_choice(page, result, dpi, upright,
                    hashlib.sha256(pdf).hexdigest(), index, capture)
            elif upright and _words(result['text']) < UPRIGHT_WORDS:
                for turn in (90, 270):
                    turned = _page_read(page, dpi, turn=turn)
                    if _words(turned['text']) > _words(result['text']):
                        result = turned
            capture = _WORD_CAPTURE.get()
            if capture is not None and result.get('tsv') is not None:
                capture['pages'].append({**result, 'local_page_zero_based': index,
                    'source_sha256': hashlib.sha256(pdf).hexdigest(), 'source_page_count': document.page_count})
            elif capture is not None:
                capture['errors'].append('word_output_unavailable')
            # Legacy callers parse plain text. The document reader asks for exact
            # page identities, including a scan on page 12 of a mixed PDF.
            out.append((f"[стр. {index + 1}]\n" if page_indices is not None else "")
                       + result['text'])
        return "\n".join(out)
    finally:
        document.close()
