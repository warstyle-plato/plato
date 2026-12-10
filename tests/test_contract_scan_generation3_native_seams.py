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


def observation(index=0):
    value = page(11)
    value['local_page_zero_based'] = index
    return quotes.from_native_words(value)


def record(pairs):
    return {'sha256': 'f'*64, 'pages': len(pairs), 'scan': {'confirmed_at': None},
            **cache.component({'reader_version': 6, 'financial_adoption': False,
                               'header_approval': False}, cache.pack(pairs))}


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
