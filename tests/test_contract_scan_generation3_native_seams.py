"""Owned WORD fixtures only: no renderer, OCR, asset discovery or external I/O."""
import copy
import time

import pytest

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
import pdf_ocr
from test_native_scan_psm_profile_binding import page
from tests.test_contract_native_scan_producer import native_pages, record as ordinary_record


def observation(index=0):
    value = page(11)
    value['local_page_zero_based'] = index
    return quotes.from_native_words(value)


def record(pairs):
    return {'sha256': 'f'*64, 'pages': len(pairs), 'scan': {'confirmed_at': None},
            **cache.component({'reader_version': 6, 'financial_adoption': False,
                               'header_approval': False, 'source_sha256': 'f'*64,
                               'total_pages': len(pairs)}, cache.pack(pairs))}


@pytest.mark.parametrize('psm', [6, 11])
def test_native_command_and_recorded_profile_have_the_same_requested_psm(monkeypatch, psm):
    calls = []
    profile = {'public': page(psm)['profile'], 'engine_path': '/owned/tesseract',
               'tessdata_dir': '/owned/model', 'asset_stamps': {}}
    def profile_for(**kw):
        assert kw == ({} if psm == 6 else {'psm': 11})
        return profile
    def run(args, **kw):
        calls.append(args)
        assert kw == {'input_bytes': b'owned png'}
        from pathlib import Path
        base = Path(args[2])
        base.with_suffix('.txt').write_bytes(b'owned text')
        base.with_suffix('.tsv').write_bytes(page(psm)['tsv'])
    monkeypatch.setattr(pdf_ocr, '_word_profile', profile_for)
    monkeypatch.setattr(pdf_ocr, '_limited_run', run)
    with pdf_ocr.capture_words(psm=psm) as capture:
        value = pdf_ocr._recognized_words(b'owned png', capture)
    assert len(calls) == 1 and calls[0][calls[0].index('--psm')+1] == str(psm)
    assert value['profile']['configuration']['psm'] == psm


def test_wrong_profile_is_rejected_before_native_command(monkeypatch):
    monkeypatch.setattr(pdf_ocr, '_limited_run', lambda *a, **k: pytest.fail('native command'))
    with pdf_ocr.capture_words(psm=11) as capture:
        capture['profile'] = {'public': page(6)['profile']}
        with pytest.raises(pdf_ocr.Unavailable):
            pdf_ocr._recognized_words(b'owned png', capture)


@pytest.mark.parametrize('psm', [True, False, 6.0, 11.0, '11', 12, None])
def test_unknown_capture_mode_refused_before_any_native_work(psm):
    with pytest.raises(ValueError):
        with pdf_ocr.capture_words(psm=psm):
            pytest.fail('capture accepted an unknown mode')


def test_generation3_missing_same_frame_preserves_literal_words_and_unknowns():
    word = observation()
    before = copy.deepcopy(word)
    value = tables.produce(word, None, deadline=time.monotonic()+10, check=lambda: None, generation=3)
    saved = record([(word, value)])
    assert candidate.validate(value, saved, word) == value
    assert value['reader_version'] == 3 and value['geometry'] is None
    assert value['proposal']['reason'] == 'same_frame_unavailable'
    assert value['financial_adoption'] is value['calculation_eligible'] is value['header_approval'] is False
    assert word == before
    assert tables.previews([saved])[0]['proposal'] == value['proposal']
    assert quotes.previews([saved])[0]['quote'] == word


@pytest.mark.parametrize('generation', [True, 1, 4, '3', 3.0])
def test_unknown_generation_fails_before_geometry_or_source_callback(generation):
    with pytest.raises(tables.TableProblem, match='table_generation'):
        tables.produce({}, b'', deadline=time.monotonic()+10,
                       check=lambda: pytest.fail('callback reached'), generation=generation)


def test_codec_previews_read_two_exact_page_views_and_refuse_changed_bindings():
    pairs = [(observation(0), None), (observation(1), None)]
    saved = record(pairs)
    assert [entry['quote'] for entry in quotes.previews([saved])] == [word for word, _ in pairs]
    assert tables.previews([saved]) == []
    changed = copy.deepcopy(saved)
    changed['sha256'] = 'e'*64
    with pytest.raises(quotes.QuoteProblem):
        quotes.previews([changed])
    with pytest.raises(tables.TableProblem):
        tables.previews([changed])
    saved['removed_at'] = 'owned removal'
    assert quotes.previews([saved]) == tables.previews([saved]) == []


def test_aggregate_preview_bound_is_checked_before_append(monkeypatch):
    monkeypatch.setattr(tables, 'MAX_BYTES', 100)
    result, budget = [], {'bytes': 2, 'nodes': 1, 'text': 0}
    tables._append_preview(result, {'text': 'x'*45}, budget)
    before = copy.deepcopy(result)
    with pytest.raises(tables.TableLimit, match='table_bytes_limit'):
        tables._append_preview(result, {'text': 'y'*45}, budget)
    assert result == before


@pytest.mark.parametrize('bad', ['configuration', 'version_bool', 'table_generation', 'table_bool',
                               'source', 'total_pages', 'attempt_bool', 'word_reference',
                               'orientation_profile', 'adoption', 'coverage_claim', 'missing_table_error',
                               'raw_word_array', 'raw_table_array', 'word_ref_bool', 'table_ref_bool', 'unresolved_bool'])
def test_body6_currentness_is_exact_and_cannot_turn_unknown_tables_into_complete(native_pages, bad):
    import developaid_contract_scan as scan
    saved = ordinary_record()
    assert scan.body_current(saved)
    assert saved['scan_source_quotes'] == saved['scan_table_observations'] == []
    marker = saved['scan_body']
    assert marker['reader_version'] == 6 and marker['configuration']['psm'] == 11
    assert marker['word_coverage_complete'] is True and marker['coverage_complete'] is False
    assert marker['state'] == 'partial' and 'table_observation_unavailable' in marker['errors']
    changed = copy.deepcopy(saved)
    m = changed['scan_body']
    if bad == 'configuration': m['configuration']['psm'] = 6
    elif bad == 'version_bool': m['reader_version'] = True
    elif bad == 'table_generation': m['table_reader_version'] = 2
    elif bad == 'table_bool': m['table_reader_version'] = True
    elif bad == 'source': m['source_sha256'] = 'e'*64
    elif bad == 'total_pages': m['total_pages'] = True
    elif bad == 'attempt_bool': m['attempted_pages'][0] = False
    elif bad == 'word_reference': m['observations'][0]['content_sha256'] = 'e'*64
    elif bad == 'orientation_profile': m['orientation_decisions'][0]['profile_sha256'] = 'e'*64
    elif bad == 'adoption': m['financial_adoption'] = True
    elif bad == 'coverage_claim': m.update(coverage_complete=True, state='complete')
    elif bad == 'missing_table_error': m['errors'] = []
    elif bad == 'word_ref_bool': m['observations'][0]['page'] = False
    elif bad == 'table_ref_bool': m['table_observations'][0]['page'] = False
    elif bad == 'unresolved_bool': m['orientation_unresolved_pages'] = [False]
    elif bad == 'raw_word_array': changed['scan_source_quotes'] = [{'forged': True}]
    else: changed['scan_table_observations'] = [{'forged': True}]
    assert not scan.body_current(changed)


def test_body5_is_stale_and_future_body_is_refused_without_native_work(native_pages):
    import developaid_contract_scan as scan
    saved = ordinary_record()
    calls = list(native_pages['calls'])
    saved['scan_body']['reader_version'] = 5
    assert not scan.body_current(saved)
    saved['scan_body']['reader_version'] = 7
    with pytest.raises(ValueError, match='новее установленной'):
        scan.body_current(saved)
    assert native_pages['calls'] == calls


def test_source_review_aggregate_refusal_is_explicit_in_both_download_capabilities(monkeypatch):
    import developaid_contract_scan_quote_export as review
    from tests.test_contract_scan_source_quotes import source_card
    from tests.contract_rds_fixtures import PROJECT, CUT, CONTRACT
    saved = source_card()
    def bounded_out(*args, **kwargs):
        raise tables.TableLimit('table_bytes_limit')
    monkeypatch.setattr(tables, 'visible_previews', bounded_out)
    for meta in review.bindings(PROJECT, CUT, CONTRACT, saved, {}).values():
        assert meta['available'] is False
        assert 'Объём сохранённых таблиц' in meta['detail']
        assert 'Исходные данные сохранены' in meta['detail']
