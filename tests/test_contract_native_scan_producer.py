"""OWNED pages/TSV and stubbed OCR only; no installed model or engine is used."""
import copy
import contextlib
import hashlib
import json
import io
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import document_processing
import pdf_ocr
import developaid_contract_documents as documents
import developaid_contract_files as files
import developaid_contract_scan as scan
import developaid_contract_scan_quotes as quotes
from tests.test_contract_logical_ownership import pair  # noqa: F401

HEADER = 'Договор подряда № 12-ТСТ от 01.09.2025'
TSV_HEADER = 'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext'


@contextlib.contextmanager
def offline_browser_page(width):
    """Real page, intercepted test origin only; no listening socket/network grant."""
    from playwright.sync_api import sync_playwright
    from tests.browser import chromium_or_skip
    from tests.test_monitor_cumulative_controls import Responses, KEY
    from tests.contract_card_transport_fixture import CardProtocolFixture
    from developaid_monitor_page import MONITOR_PAGE
    import management_contour
    import plato_question
    html = (MONITOR_PAGE.replace('__DEVELOPAID_CONTOUR_STYLE__', management_contour.STYLE)
        .replace(management_contour.PLACEHOLDER, management_contour.markup('/monitor'))
        .replace(plato_question.PLACEHOLDER, plato_question.SCRIPT))
    responses, errors = Responses(), []
    with sync_playwright() as pw:
        chrome = chromium_or_skip()
        browser = pw.chromium.launch(executable_path=str(chrome), headless=True, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': width, 'height': 950})
        page.set_default_timeout(5000)
        page.add_init_script("localStorage.setItem('plato_projects_key',"+json.dumps(KEY)+
            ");localStorage.setItem('monitor_project','Учебный проект');")
        def closed_origin(route):
            if route.request.url == 'https://owned.invalid/monitor':
                return route.fulfill(content_type='text/html', body=html)
            return route.abort('blockedbyclient')
        page.route('**/*', closed_origin)
        page.route('**/monitor/**', responses)
        page.card_protocol_fixture = CardProtocolFixture(page)
        page.route('**/monitor/contracts/documents', responses)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto('https://owned.invalid/monitor')
        page.locator('#privateArea').wait_for(state='visible')
        try:
            yield page, responses, errors
        finally:
            browser.close()


def profile(psm=11):
    p = {'engine': 'tesseract', 'engine_version': 'tesseract OWNED', 'engine_sha256': 'a'*64,
        'model_sha256': 'b'*64, 'renderer': 'pymupdf', 'renderer_version': 'OWNED',
        'renderer_module_sha256': 'c'*64, 'accuracy_accepted': False,
        'configuration': {'language': 'rus', 'psm': psm, 'outputs': ['txt', 'tsv'],
                          'config_hashes': {'txt': 'd'*64, 'tsv': 'e'*64}}}
    return {**p, 'profile_sha256': quotes.digest(p)}


def word_tsv(text):
    rows = [TSV_HEADER]
    for line, content in enumerate(text.splitlines(), 1):
        for word, token in enumerate(content.split(), 1):
            rows.append('\t'.join(map(str, [5, 1, 1, 1, line, word, 10+word*15, line*30, 12, 20, 95, token])))
    return ('\n'.join(rows)+'\n').encode()


@pytest.fixture
def native_pages(monkeypatch):
    state = {'pages': 2, 'calls': [], 'profiles': 0, 'fail_page': None, 'failure': None,
             'texts': {}, 'turn_texts': {}}
    class Matrix:
        def __init__(self, *args): self.turn = 0
        def prerotate(self, turn): self.turn = turn; return self
    class Page:
        rect = SimpleNamespace(width=841, height=594)
        def __init__(self, index): self.index = index
        def get_text(self): return ''
        def get_pixmap(self, dpi=None, matrix=None):
            turn = matrix.turn if matrix else 0
            raw = f'OWNED:{self.index}:{turn}'.encode()
            return SimpleNamespace(width=3505, height=2475, tobytes=lambda *_: raw)
    class Document:
        @property
        def page_count(self): return state['pages']
        def __getitem__(self, index): return Page(index)
        def __iter__(self): return iter([Page(i) for i in range(state['pages'])])
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def close(self): pass
    def runtime(*, psm=6, **selection):
        state['profiles'] += 1
        return {'public': profile(psm), 'engine_path': 'OWNED_NOT_EXECUTED', 'tessdata_dir': 'OWNED_NOT_READ'}
    def recognized(png, capture):
        _, index, turn = png.decode().split(':'); index, turn = int(index), int(turn)
        state['calls'].append((index, turn))
        if index == state['fail_page']:
            raise state['failure']
        text = state['turn_texts'].get(turn, state['texts'].get(index,
            (HEADER if index == 0 else 'Поздняя страница другого содержания')+'\n'+'работа '*85))
        tsv, raw = word_tsv(text), text.encode()
        if turn in state.get('turn_confidences', {}):
            lines = tsv.decode().splitlines()
            for i in range(1, len(lines)):
                fields = lines[i].split('\t', 11)
                fields[10] = str(state['turn_confidences'][turn])
                lines[i] = '\t'.join(fields)
            tsv = ('\n'.join(lines)+'\n').encode()
        return {'text': text, '_text_bytes': raw, 'text_sha256': hashlib.sha256(raw).hexdigest(),
                'tsv': tsv, 'tsv_sha256': hashlib.sha256(tsv).hexdigest(), 'frame_sha256': hashlib.sha256(png).hexdigest(),
                'profile': profile(capture['psm'])}
    import pymupdf
    monkeypatch.setattr(pymupdf, 'open', lambda *a, **k: Document())
    monkeypatch.setattr(pymupdf, 'Matrix', Matrix)
    monkeypatch.setattr(pdf_ocr, 'unavailable_reason', lambda: '')
    monkeypatch.setattr(pdf_ocr, '_word_profile', runtime)
    monkeypatch.setenv('DEVELOPAID_CONTRACTS_BODY_TESSDATA_DIR', '/OWNED/NOT_READ/body-model')
    monkeypatch.setattr(pdf_ocr, '_recognized_words', recognized)
    monkeypatch.setattr(pdf_ocr, '_limited_run', lambda *a, **k: pytest.fail('Actual OCR child forbidden'))
    return state


def record(data=b'%PDF-OWNED'):
    return files._record(hashlib.sha256(data).hexdigest(), 'OWNED.pdf', data, '2026-12-04T00:00:00Z')


def stored_quotes(value):
    import developaid_contract_scan_body_cache as cache
    return [word for word, _ in cache.page_views(value, tables=False)]


def stored_tables(value):
    import developaid_contract_scan_body_cache as cache
    return [table for _, table in cache.page_views(value) if table is not None]


def test_ordinary_record_pipeline_keeps_first_header_and_collects_both_pages(native_pages):
    found = record()
    assert found['contract'] == {'number': '12-ТСТ', 'date': '2025-09-01'}
    assert found['scan']['confirmed_at'] is None and found['scan']['page'] == 1
    assert 'Поздняя страница' not in found['scan']['text']
    assert found['estimates'] == [] and found['schedule'] is None
    assert native_pages['calls'] == [(0, 0), (1, 0)] and native_pages['profiles'] == 1
    assert found['scan_body']['word_coverage_complete'] is True
    assert found['scan_body']['coverage_complete'] is False
    assert found['scan_body']['attempted_pages'] == found['scan_body']['observed_pages'] == [0, 1]
    assert scan.body_current(found)
    ids = [w['id'] for q in stored_quotes(found) for w in q['words']]
    assert len(ids) == len(set(ids)) and any(w.startswith('p:0:') for w in ids) and any(w.startswith('p:1:') for w in ids)
    for quote in stored_quotes(found):
        assert quotes.validate(quote, found) == quote
        assert quote['reader_result_sha256'] is quote['ordering_result_sha256'] is None
        assert 'geometry_sha256' not in quote['provenance'] and quote['cell_fragments'] == []
        assert all(a['cell_id'] is None and a['reason'] == 'cell_geometry_not_measured' for a in quote['assignments'])
        assert quote['model_status'] == 'recorded_runtime_unverified_accuracy'
        assert quote['provenance']['global_original_page'] is None


def test_long_source_is_honestly_three_of_sixty_pages_and_no_extra_page_process(native_pages):
    native_pages['pages'] = 60
    found = record()
    assert native_pages['calls'] == [(0, 0), (1, 0), (2, 0)]
    assert found['scan_body']['state'] == 'partial' and found['scan_body']['coverage_complete'] is False
    assert found['scan_body']['total_pages'] == 60 and found['scan_body']['observed_pages'] == [0, 1, 2]
    assert found['scan_body']['remaining_unknown_pages'] == 57
    assert scan.body_current(found)


def test_huge_or_corrupt_page_metadata_has_no_range_allocation_or_native_work(native_pages, monkeypatch):
    calls = []
    def bounded_range(n):
        calls.append(n)
        assert n <= scan.PAGES
        return range(n)
    monkeypatch.setattr(scan, 'range', bounded_range, raising=False)
    native_pages['pages'] = 60
    found = record()
    assert scan.body_current(found) and all(n <= 3 for n in calls)
    produced = list(native_pages['calls'])
    for bad in (10**400, 0, -1, True, '2', None):
        wrong = copy.deepcopy(found); wrong['pages'] = bad
        assert scan.body_current(wrong) is False
        with pytest.raises(ValueError, match='Число страниц'):
            scan.read_body(b'%PDF-OWNED', bad)
        with pytest.raises(ValueError, match='Число страниц'):
            scan.read(b'%PDF-OWNED', bad)
    assert native_pages['calls'] == produced


def test_cached_page_count_cannot_claim_complete_for_a_different_decoded_file(native_pages):
    assert native_pages['pages'] == 2
    with pytest.raises(pdf_ocr.BoundExceeded, match='Число страниц исходного PDF'):
        scan.read_body(b'%PDF-OWNED', 1)
    assert native_pages['calls'] == [] and native_pages['profiles'] == 0


def test_upright_word_stream_is_from_the_same_selected_rotation(native_pages):
    native_pages.update(pages=1, turn_texts={0: 'ыв ащ', 90: HEADER+'\n'+'договор '*90, 270: 'договор '*5},
                        turn_confidences={0: 20, 90: 95, 270: 20})
    found = record()
    quote, = stored_quotes(found)
    assert native_pages['calls'] == [(0, 0), (0, 90), (0, 270)]
    assert quote['provenance']['rotation'] == 90
    assert quote['provenance']['frame_sha256'] == hashlib.sha256(b'OWNED:0:90').hexdigest()
    assert found['contract']['number'] == '12-ТСТ'


@pytest.mark.parametrize('failure', [pdf_ocr.BoundExceeded('OWNED cap'), document_processing.Expired(),
                                  document_processing.Cancelled('OWNED cancellation')])
def test_resource_deadline_and_cancel_do_not_return_a_partial_component(native_pages, failure):
    native_pages.update(fail_page=1, failure=failure)
    with pytest.raises(type(failure)):
        record()


def test_legacy_body_reader_never_runs_header_parser_and_provider_unknown_is_terminal_metadata(native_pages, monkeypatch):
    monkeypatch.setattr(scan, '_header', lambda *_: pytest.fail('Legacy header must not be parsed'))
    body = scan.read_body(b'%PDF-OWNED', 2)
    assert body['scan_body']['word_coverage_complete'] is True
    assert body['scan_body']['coverage_complete'] is False
    monkeypatch.setattr(pdf_ocr, 'unavailable_reason', lambda: 'OWNED missing provider')
    unknown = scan.read_body(b'%PDF-OWNED', 2)
    found = {'sha256': hashlib.sha256(b'%PDF-OWNED').hexdigest(), 'pages': 2, 'scan': {'confirmed_at': 'old'}, **unknown}
    assert unknown['scan_source_quotes'] == [] and unknown['scan_body']['state'] == 'unavailable'
    assert unknown['scan_body']['attempted_pages'] == [] and scan.body_current(found)
    assert files._requires_refresh(found) is False and files._requires_selected_refresh(found, False) is False
    assert files._requires_selected_refresh(found, True) is False
    assert files._requires_selected_refresh(found, True, retry_scan_body=True) is True


def test_cache_current_check_reads_no_engine_model_renderer_or_profile(native_pages, monkeypatch):
    found = record()
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda: pytest.fail('Pure metadata cache check'))
    monkeypatch.setattr(pdf_ocr, '_asset_digest', lambda *a: pytest.fail('No asset hashing on cache read'))
    assert scan.body_current(found)
    assert files._requires_refresh(found) is False and files._requires_selected_refresh(found, True) is False
    wrong = copy.deepcopy(found); wrong['scan_body']['source_sha256'] = 'f'*64
    assert not scan.body_current(wrong)
    corrupt = copy.deepcopy(found); corrupt['scan_body']['body_cache']['content_sha256'] = '0'*64
    assert scan.body_current(corrupt) is False
    assert files._requires_selected_refresh(corrupt, True) is True
    assert files._requires_refresh(corrupt) is False


def test_legacy_selected_refresh_only_changes_body_fields_and_keeps_entire_header_preimage(native_pages, tmp_path, monkeypatch):
    data = b'%PDF-OWNED'; sha = hashlib.sha256(data).hexdigest()
    folder = tmp_path/('d'*64); folder.mkdir(); (folder/(sha+'.pdf')).write_bytes(data)
    old = {'sha256': sha, 'filename': 'OWNED.pdf', 'pages': 2, 'reader': documents.READER_VERSION,
        'scan': {'confirmed_at': '2026-01-01', 'read': {'contract': {'number': 'old'}}, 'text': 'original header', 'corrected': ['date']},
        'contract': {'number': 'manual', 'date': '2025-01-01'}, 'agreement': {'number': '1', 'date': '2026-01-01'},
        'act': {'number': '9', 'total': None}, 'price': {'candidates': [{'value': 123}]},
        'terms': {'manual': True}, 'schedule': {'retained': True}, 'warnings': ['old'], 'signature': {'old': True}}
    path = folder/(sha+'.json'); files._json(path, old); before = path.read_bytes()
    import developaid_contract_ownership as ownership
    monkeypatch.setattr(ownership, 'require_unpinned_refresh', lambda *_: None)
    monkeypatch.setattr(scan, '_header', lambda *_: pytest.fail('Header cannot be re-recognized'))
    fresh = files._reread(folder, sha, old, data, expected_metadata_sha256=hashlib.sha256(before).hexdigest())
    assert {k: v for k, v in fresh.items() if k not in scan.BODY_COMPONENT_FIELDS} == old
    assert fresh['scan_body']['word_coverage_complete'] is True
    saved = path.read_bytes()
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda: pytest.fail('No repeated cache OCR'))
    assert files._current(folder, sha) == fresh and path.read_bytes() == saved


@pytest.mark.parametrize('failure', [pdf_ocr.BoundExceeded('OWNED cap'), document_processing.Expired(),
                                  document_processing.Cancelled('OWNED cancellation')])
def test_failed_legacy_body_component_publishes_nothing(native_pages, tmp_path, monkeypatch, failure):
    data = b'%PDF-OWNED'; sha = hashlib.sha256(data).hexdigest()
    folder = tmp_path/('d'*64); folder.mkdir(); (folder/(sha+'.pdf')).write_bytes(data)
    old = {'sha256': sha, 'pages': 2, 'scan': {'confirmed_at': 'old', 'text': 'exact old header'}, 'price': {'old': 123}}
    path = folder/(sha+'.json'); files._json(path, old); before = path.read_bytes()
    import developaid_contract_ownership as ownership
    monkeypatch.setattr(ownership, 'require_unpinned_refresh', lambda *_: None)
    native_pages.update(fail_page=1, failure=failure)
    with pytest.raises(type(failure)):
        files._reread(folder, sha, old, data, expected_metadata_sha256=hashlib.sha256(before).hexdigest())
    assert path.read_bytes() == before and (folder/(sha+'.pdf')).read_bytes() == data


def test_owner_header_edit_during_optional_body_read_cannot_be_absorbed_into_publication(native_pages, tmp_path, monkeypatch):
    data = b'%PDF-OWNED'; sha = hashlib.sha256(data).hexdigest()
    folder = tmp_path/('d'*64); folder.mkdir(); (folder/(sha+'.pdf')).write_bytes(data)
    old = {'sha256': sha, 'pages': 2, 'scan': {'confirmed_at': 'old', 'text': 'old header'}}
    changed = copy.deepcopy(old); changed['scan']['confirmed_at'] = 'new owner edit'
    path = folder/(sha+'.json'); files._json(path, old); before = path.read_bytes()
    import developaid_contract_ownership as ownership
    monkeypatch.setattr(ownership, 'require_unpinned_refresh', lambda *_: None)
    original = scan.read_body
    def edited(*args):
        result = original(*args)
        files._json(path, changed)
        return result
    monkeypatch.setattr(scan, 'read_body', edited)
    with pytest.raises(files.ContractFilesProblem, match='привязки изменились'):
        files._reread(folder, sha, old, data, expected_metadata_sha256=hashlib.sha256(before).hexdigest())
    assert files._stored(path) == changed and 'scan_body' not in files._stored(path)


def test_native_profile_and_config_are_bound_and_private_paths_are_rejected(native_pages):
    found = record(); quote = stored_quotes(found)[0]
    bad = copy.deepcopy(quote); bad['provenance']['profile']['tessdata_dir'] = '/private/model'
    with pytest.raises(quotes.QuoteProblem): quotes.validate(bad, found)
    bad = copy.deepcopy(quote); bad['provenance']['profile']['configuration']['psm'] = 6
    with pytest.raises(quotes.QuoteProblem): quotes.validate(bad, found)


def test_native_tsv_literal_quotes_zero_and_formula_tokens_are_never_coerced(native_pages):
    native_pages['texts'][0] = HEADER+'\n'+'работа '*85+'\n"цитата" 0 =1+1 1 150,00'
    found = record(); words = stored_quotes(found)[0]['words']
    assert [w['text'] for w in words][-5:] == ['"цитата"', '0', '=1+1', '1', '150,00']
    assert all(a['cell_id'] is None for a in stored_quotes(found)[0]['assignments'])


def test_native_component_output_bound_propagates_instead_of_a_false_unknown_marker(native_pages, monkeypatch):
    monkeypatch.setattr(scan, 'MAX_BODY_BYTES', 10)
    with pytest.raises(pdf_ocr.BoundExceeded): record()


@pytest.mark.parametrize('variant', ['rds', 'gpr'])
def test_ordinary_producer_cache_feeds_the_same_native_source_review_books(native_pages, variant):
    from openpyxl import load_workbook
    import developaid_contract_gpr_export as gpr_export
    import developaid_contract_comparison_export as rds_export
    import developaid_contract_scan_quote_export as review
    from tests.test_contract_scan_source_quotes import source_card, PROJECT, CUT, CONTRACT
    produced = record()
    cached = source_card(produced)
    meta = cached['source_review_export'][variant]
    assert meta.get('available') is True, meta
    assert cached['comparison_export']['available'] is cached['gpr_export']['available'] is False
    meta = review.select_snapshot(cached, PROJECT, CUT, CONTRACT, meta['revision'],
                                 variant, rds_export.ExportProblem)
    raw = (gpr_export.workbook(meta, cached) if variant == 'gpr'
           else rds_export.workbook(meta, cached['rds_comparison'], []))
    book = load_workbook(io.BytesIO(raw))
    import developaid_contract_scan_table_review as table_review
    import developaid_contract_scan_evidence_catalogue as catalogue
    assert book.sheetnames == [review.TITLE, table_review.TITLE,
                              'Скан — предложения РДС', catalogue.TITLE]
    assert 'Поля таблицы не определены' in book[table_review.TITLE]['N4'].value
    decoder = catalogue.CommentReader(book)
    audit = [json.loads(decoder.resolve(row[2].comment.text))
             for row in book[review.TITLE] if row[2].comment]
    listed = [word for row in audit for word in row['words']]
    canonical = [word for quote in stored_quotes(produced) for word in quote['words']]
    assert listed == canonical and len({w['id'] for w in listed}) == len(listed)
    assert {w['ocr_identity'][0] for w in listed} == {1}
    assert all(cell.data_type != 'f' for sheet in book for row in sheet for cell in row)


def test_selected_native_preparation_refreshes_one_legacy_body_and_preserves_source_decisions(pair, monkeypatch, request):
    from tests.test_contract_reader_refresh_before_binding import retained
    from tests.test_contract_logical_ownership import PROJECT, CUT
    import developaid_contract_parse_refresh as preparation
    import developaid_contract_identity_store as store
    import developaid_monitor_contracts as contracts
    # First create the existing OWNED native PDF/approval preimage with the normal reader.
    folder, sha, raw, old = retained(pair, monkeypatch, documents.READER_VERSION,
        scan={'confirmed_at': '2026-01-01', 'read': {'old': 'exact'}, 'text': 'unchanged header', 'corrected': ['date']})
    before_event = copy.deepcopy(store.load(PROJECT))
    before_row, = contracts.build(PROJECT, CUT, include_history=False)['rows']
    before = (folder/(sha+'.json')).read_bytes()
    native = request.getfixturevalue('native_pages'); native['pages'] = old['pages']
    monkeypatch.setattr(scan, '_header', lambda *_: pytest.fail('Confirmed header parser cannot run'))
    automatic = preparation.prepare(PROJECT, CUT)
    assert automatic['remaining'] == 0 and native['calls'] == []
    planned = preparation.prepare(PROJECT, CUT, raw_id=folder.name, document_sha256=sha)
    assert planned['remaining'] == 1 and planned['processed'] == 0 and native['calls'] == []
    done = preparation.prepare(PROJECT, CUT, expected_guard=planned['guard'], raw_id=folder.name, document_sha256=sha)
    assert done['remaining'] == 0 and done['processed'] == 1
    fresh = files._stored(folder/(sha+'.json'))
    assert {k: v for k, v in fresh.items() if k not in scan.BODY_COMPONENT_FIELDS} == old
    assert fresh['scan_body']['word_coverage_complete'] is True and scan.body_current(fresh)
    assert (folder/(sha+'.pdf')).read_bytes() == raw and before != (folder/(sha+'.json')).read_bytes()
    assert store.load(PROJECT) == before_event
    after_row, = contracts.build(PROJECT, CUT, include_history=False)['rows']
    assert {k: after_row.get(k) for k in ('amount', 'completed', 'remaining')} == {k: before_row.get(k) for k in ('amount', 'completed', 'remaining')}
    assert after_row['source_correction']['role_freshness'] == before_row['source_correction']['role_freshness']
    saved = (folder/(sha+'.json')).read_bytes(); calls = list(native['calls'])
    current = preparation.prepare(PROJECT, CUT, raw_id=folder.name, document_sha256=sha)
    assert current['remaining'] == 0 and native['calls'] == calls and (folder/(sha+'.json')).read_bytes() == saved


def test_bounded_child_uses_only_owned_process_limits_and_sanitized_environment(monkeypatch):
    calls = []
    read_fd, write_fd = os.pipe()
    class Child:
        returncode = None
        stdin = os.fdopen(write_fd, 'wb')
        def poll(self): return None
        def wait(self, **kwargs): calls.append(kwargs); self.returncode = 0
    def spawn(args, **kwargs): calls.append((args, kwargs)); return Child()
    monkeypatch.setattr(pdf_ocr.subprocess, 'Popen', spawn)
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', 'OWNED_SECRET_MUST_NOT_INHERIT')
    try:
        pdf_ocr._limited_run(['/OWNED/never-executed'], input_bytes=b'OWNED')
        assert os.read(read_fd, 16) == b'OWNED' and os.read(read_fd, 16) == b''
    finally:
        Child.stdin.close()
        os.close(read_fd)
    args, policy = calls[0]
    assert args[1:4] == ['-I', '-S', '-c'] and '2147483648' in args[4]
    assert args[5:8] == [str(os.getpid()), '60', str(16*1024**2)]
    assert 'prctl(1,signal.SIGKILL' in args[4] and 'os.getppid()!=parent' in args[4]
    assert policy['start_new_session'] is True and policy['close_fds'] is True
    assert 'DEVELOPAID_ADMIN_KEY' not in policy['env']
    assert policy['env']['OMP_THREAD_LIMIT'] == '1' and calls[1]['timeout'] <= 60


@pytest.mark.parametrize('returncode', [1, -9, -25])
def test_nonzero_bounded_word_child_is_not_an_optional_provider_unknown(monkeypatch, returncode):
    child = SimpleNamespace(stdin=None, returncode=returncode, wait=lambda **kwargs: None)
    monkeypatch.setattr(pdf_ocr.subprocess, 'Popen', lambda *a, **k: child)
    with pytest.raises(pdf_ocr.BoundExceeded):
        pdf_ocr._limited_run(['/OWNED/never-executed'])


def test_active_document_cancellation_kills_only_the_owned_native_group(monkeypatch):
    active, killed, waited = [True], [], []
    class Child:
        pid = 424242
        returncode = None
        stdin = None
        def wait(self, timeout):
            waited.append(timeout)
            if active[0]:
                active[0] = False
                raise subprocess.TimeoutExpired('OWNED', timeout)
            self.returncode = -9
    monkeypatch.setattr(pdf_ocr.subprocess, 'Popen', lambda *a, **k: Child())
    monkeypatch.setattr(pdf_ocr.os, 'killpg', lambda pid, sig: killed.append((pid, sig)))
    with document_processing.operation(current=lambda: active[0]):
        with pytest.raises(document_processing.Cancelled):
            pdf_ocr._limited_run(['/OWNED/never-executed'])
    assert killed == [(424242, signal.SIGKILL)] and 0 < waited[0] <= .1 and waited[1:] == [5]


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux parent-death signal contract')
def test_hard_parent_death_kills_and_reaps_owned_stub_after_exec(tmp_path):
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    previous = ctypes.c_int()
    assert libc.prctl(37, ctypes.byref(previous), 0, 0, 0) == 0
    assert libc.prctl(36, 1, 0, 0, 0) == 0  # Test process can reap its OWNED orphan.
    pidfile = tmp_path/'OWNED_CHILD_PID'
    child_code = "import os,time; open("+repr(str(pidfile))+",'x').write(str(os.getpid())); time.sleep(45)"
    parent_code = ("import sys;sys.path.insert(0,"+repr(str(Path(pdf_ocr.__file__).parent))+
        ");import pdf_ocr;pdf_ocr._limited_run([sys.executable,'-I','-S','-c',"+repr(child_code)+"],input_bytes=b'OWNED'*1000000,seconds=20)")
    parent, child = None, None
    try:
        parent = subprocess.Popen([sys.executable, '-I', '-S', '-B', '-c', parent_code],
            env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic()+5
        while not pidfile.exists() and time.monotonic() < deadline and parent.poll() is None:
            time.sleep(.01)
        assert pidfile.exists(), 'OWNED child did not reach exec'
        child = int(pidfile.read_text())
        os.kill(parent.pid, signal.SIGKILL); parent.wait(timeout=5)
        deadline = time.monotonic()+5
        result = (0, 0)
        while time.monotonic() < deadline:
            result = os.waitpid(child, os.WNOHANG)
            if result[0]: break
            time.sleep(.01)
        assert result[0] == child and os.WIFSIGNALED(result[1]) and os.WTERMSIG(result[1]) == signal.SIGKILL
        child = None
    finally:
        if parent is not None and parent.poll() is None:
            parent.kill(); parent.wait(timeout=5)
        if child is not None:
            with contextlib.suppress(ProcessLookupError): os.kill(child, signal.SIGKILL)
            with contextlib.suppress(ChildProcessError): os.waitpid(child, 0)
        assert libc.prctl(36, previous.value, 0, 0, 0) == 0


@pytest.mark.skipif(not sys.platform.startswith('linux'), reason='Linux expected-parent race contract')
def test_parent_race_check_refuses_before_owned_stub_execution(tmp_path):
    marker = tmp_path/'MUST_NOT_EXIST'
    child = "open("+repr(str(marker))+",'x').write('not allowed')"
    result = subprocess.run([sys.executable, '-I', '-S', '-c', pdf_ocr._LIMITED_EXEC,
        str(os.getpid()+1_000_000), '2', str(1024**2), sys.executable, '-c', child],
        env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    assert result.returncode == 125 and not marker.exists()


def test_profile_unavailable_keeps_bounded_legacy_header_without_fake_word_provenance(native_pages, monkeypatch):
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda **kw: (_ for _ in ()).throw(pdf_ocr.Unavailable('OWNED profile missing')))
    calls = []
    monkeypatch.setattr(pdf_ocr, '_recognized_header_fallback', lambda png: calls.append(png) or HEADER+'\n'+'работа '*85)
    found = record()
    assert found['contract']['number'] == '12-ТСТ' and found['scan']['confirmed_at'] is None
    assert len(calls) == 2 and stored_quotes(found) == []
    assert found['scan_body']['state'] == 'unavailable'
    assert found['scan_body']['attempted_pages'] == [0, 1] and scan.body_current(found)


def test_body_only_unavailable_profile_does_not_start_header_fallback(native_pages, monkeypatch):
    monkeypatch.setattr(pdf_ocr, '_word_profile', lambda **kw: (_ for _ in ()).throw(pdf_ocr.Unavailable('OWNED missing model')))
    monkeypatch.setattr(pdf_ocr, '_recognized_header_fallback', lambda *_: pytest.fail('No header OCR on body-only refresh'))
    result = scan.read_body(b'%PDF-OWNED', 2)
    assert result['scan_body']['state'] == 'unavailable'
    assert result['scan_body']['attempted_pages'] == [0] and result['scan_source_quotes'] == []


def test_output_limit_refuses_oversized_or_linked_owned_file(tmp_path):
    path = tmp_path/'OWNED'; path.write_bytes(b'12345678')
    with pytest.raises(pdf_ocr.BoundExceeded): pdf_ocr._bounded_file(path, 4)
    link = tmp_path/'alias'; link.symlink_to(path)
    with pytest.raises(OSError): pdf_ocr._bounded_file(link, 16)


@pytest.mark.parametrize('case', ['complete', 'already_current', 'view_changed', 'bad_plan'])
def test_real_page_selected_body_action_is_finite_and_source_bound_without_network(case):
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    prelude = r'''
let authEpoch=1,contractRawMode=false,contractDocumentsState={id:'logical'},calls=[],loaded=[],messages=[];
const host={isConnected:true},button={isConnected:true,disabled:false,dataset:{scanBodyOwner:'d'.repeat(64),scanBodyRefresh:'a'.repeat(64),scanBodyRetry:'false'}};
function $(id){return host};function hasAuth(){return true};function requireLogin(){throw Error('Unexpected login')};
function contractById(){return{id:'logical'}};function cumulativeContext(){return{project:'OWNED',cut:'2026-12-04'}};
function sameCumulativeContext(){return true};function msg(...args){messages.push(args)};
async function loadContractDocuments(id){loaded.push(id)};
async function cumulativeJob(path,result,payload,current){calls.push({path,result,payload});
 if(calls.length===1){if(scenario==='view_changed')contractDocumentsState.id='other';return{parse_refresh:{remaining:scenario==='already_current'?0:scenario==='bad_plan'?2:1,processed:0,guard:'e'.repeat(64)}}}
 return{parse_refresh:{remaining:0,processed:1,guard:'f'.repeat(64)}};
}
'''
    result = page_blocks.run_json('const scenario='+json.dumps(case)+';\n'+prelude,
        "(async()=>{await readContractScanBody(button);console.log(JSON.stringify({calls,loaded,messages,disabled:button.disabled}));})().catch(e=>{console.error(e);process.exit(1)});",
        page=MONITOR_PAGE)
    assert len(result['calls']) == (2 if case == 'complete' else 1)
    for call in result['calls']:
        assert call['path'] == '/monitor/contracts/parse-refresh' and call['result'] == '/monitor/contracts/result'
        assert call['payload']['raw_id'] == 'd'*64 and call['payload']['document_sha256'] == 'a'*64
        assert call['payload']['retry_scan_body'] is False
        assert not {'header', 'values', 'choices', 'source_policy', 'price', 'contract'} & call['payload'].keys()
    assert result['calls'][0]['payload']['expected_guard'] == ''
    if case == 'complete': assert result['calls'][1]['payload']['expected_guard'] == 'e'*64
    assert result['loaded'] == (['logical'] if case in {'complete', 'already_current'} else [])


@pytest.mark.parametrize('width', [390, 1440])
def test_native_card_source_action_uses_one_selected_job_and_shows_two_page_body(native_pages, width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import CONTRACT as UI_CONTRACT
    from tests.contract_card_transport_fixture import partial_display_card
    from tests.test_contract_scan_source_quotes import source_card, PROJECT, CUT
    import developaid_contract_scan_quote_export as review
    produced = record()
    legacy = copy.deepcopy(produced)
    legacy.pop('scan_body'); legacy.pop('scan_source_quotes')
    legacy['scan_body_refresh'] = {'raw_id': 'd'*64, 'document_sha256': produced['sha256'], 'needed': True, 'can_retry': False}
    ready = source_card(produced); old = source_card(legacy)
    for value in (ready, old):
        value['contract_id'] = UI_CONTRACT
        value['gpr']['contract_id'] = UI_CONTRACT
        value['source_review_export'] = review.bindings(PROJECT, CUT, UI_CONTRACT, value, {})
    state = {'ready': False, 'calls': [], 'jobs': {}}
    with offline_browser_page(width) as (page, responses, errors):
        def documents_result(route):
            value = ready if state['ready'] else old
            route.fulfill(json=partial_display_card(value, expected_contract_id=UI_CONTRACT))
        def prepare(route):
            request = route.request.post_data_json
            state['calls'].append(request)
            assert request['raw_id'] == 'd'*64 and request['document_sha256'] == produced['sha256']
            if request['expected_guard']:
                assert request['expected_guard'] == 'e'*64
                state['ready'] = True
                result = {'guard': 'f'*64, 'remaining': 0, 'processed': 1, 'done': True}
            else:
                result = {'guard': 'e'*64, 'remaining': 1, 'processed': 0, 'done': False}
            state['jobs'][request['ticket']] = result
            route.fulfill(status=202, json={'ticket': request['ticket'], 'pending': True})
        def poll(route):
            ticket = route.request.post_data_json.get('ticket')
            if ticket not in state['jobs']:
                return responses(route)
            route.fulfill(json={'ok': True, 'pending': False, 'parse_refresh': state['jobs'][ticket]})
        page.route('**/monitor/contracts/documents', documents_result)
        page.route('**/monitor/contracts/parse-refresh', prepare)
        page.route('**/monitor/contracts/result', poll)
        page.locator('#contractsTab').click()
        page.locator(f'tr[data-contract-id="{UI_CONTRACT}"] .contract-open').click()
        page.locator('#contractDocumentList > summary').click()
        doc = page.locator('[data-document-sha]')
        doc.locator(':scope > summary').click()
        button = doc.locator('[data-scan-body-refresh]')
        expect(button).to_have_text('Прочитать текст скана')
        button.click()
        expect(page.locator('.contract-scan-body-status')).to_contain_text('Текст получен на 2 из 2 страниц файла.')
        assert len(state['calls']) == 2 and all(x['retry_scan_body'] is False for x in state['calls'])
        assert page.evaluate('contractGprExport.available') is False
        expect(page.locator('#contractGprDownload')).to_be_enabled()
        blocks = page.locator('[data-scan-source-quotes]')
        expect(blocks).to_have_count(2)
        assert page.locator('[data-scan-word-id]').evaluate_all('(xs)=>new Set(xs.map(x=>x.dataset.scanWordId)).size') == sum(len(q['words']) for q in stored_quotes(produced))
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not errors, errors
