"""OWNED literal TSV/TXT and fake pages only; no native OCR or source assets."""
import copy
import hashlib
import json

import pytest

import document_processing
import pdf_ocr
import developaid_contract_scan as scan
import developaid_contract_scan_quotes as quotes
from tests.test_contract_native_scan_producer import (
    native_pages, profile, record, stored_quotes, stored_tables, word_tsv, HEADER,
)

SOURCE = hashlib.sha256(b'%PDF-OWNED').hexdigest()
GOOD = HEADER+'\nКачественный текст учебного примера сохраняется без изменения исходных слов.'
WRONG = '\n'.join(['щзкф '*76, 'ывпо '*76])


def page(text=GOOD, confidence=95, turn=0):
    raw = text.encode()
    rows = word_tsv(text).decode().splitlines()
    for index in range(1, len(rows)):
        fields = rows[index].split('\t', 11)
        fields[10] = str(confidence)
        rows[index] = '\t'.join(fields)
    tsv = ('\n'.join(rows)+'\n').encode()
    return dict(text=text, _text_bytes=raw, text_sha256=hashlib.sha256(raw).hexdigest(),
        tsv=tsv, tsv_sha256=hashlib.sha256(tsv).hexdigest(), profile=profile(),
        frame_sha256=hashlib.sha256(('OWNED:0:'+str(turn)).encode()).hexdigest(),
        source_sha256=SOURCE, local_page_zero_based=0, pixels=[3505, 2475], dpi=300, rotation=turn)


@pytest.fixture
def candidates(native_pages, monkeypatch):
    import developaid_contract_scan_geometry as geometry
    native_pages['pages'] = 1
    state = dict(reads=[], geometry=[], values={0: page(), 90: page(turn=90), 270: page(turn=270)})
    def recognized(png, capture):
        _, index, turn = png.decode().split(':')
        assert index == '0'
        state['reads'].append(int(turn))
        return copy.deepcopy(state['values'][int(turn)])
    def measured(png, *args, **kwargs):
        state['geometry'].append(png)
        raise geometry.GeometryProblem('owned_unknown')
    monkeypatch.setattr(pdf_ocr, '_recognized_words', recognized)
    monkeypatch.setattr(geometry, 'observe_png', measured)
    return state


def evidence(value):
    tokens = quotes._native_word_tokens(value)
    return pdf_ocr._native_orientation_evidence(value, source_sha256=SOURCE,
        local_page_zero_based=0, _tokens=tokens)


def test_measured_native_quality_beats_more_upside_down_gibberish_words(candidates):
    candidates['values'] = {0: page(WRONG, 25), 90: page(GOOD, 95, 90), 270: page(WRONG, 20, 270)}
    assert pdf_ocr._words(WRONG) > 80 and pdf_ocr._words(WRONG) > pdf_ocr._words(GOOD)
    found = record()
    decision, = found['scan_body']['orientation_decisions']
    assert candidates['reads'] == [0, 90, 270]
    assert candidates['geometry'] == [b'OWNED:0:90']
    assert decision['rotation'] == 90 and decision['state'] == 'quality_supported'
    assert decision['reason'] == 'quality_margin_supported' and decision['margin'] >= 10
    assert found['contract']['number'] == '12-ТСТ' and found['scan']['confirmed_at'] is None
    assert found['scan']['text'] == GOOD and scan.body_current(found)
    quote, = stored_quotes(found)
    assert quote['provenance']['frame_sha256'] == hashlib.sha256(b'OWNED:0:90').hexdigest()
    assert decision['text_sha256'] == hashlib.sha256(GOOD.encode()).hexdigest()


def test_fast_initial_gate_does_not_claim_measured_alternatives_or_accuracy(candidates):
    found = record()
    decision, = found['scan_body']['orientation_decisions']
    assert candidates['reads'] == [0] and len(candidates['geometry']) == 1
    assert decision['reason'] == 'quality_gate_alternatives_not_tested'
    assert decision['alternatives_tested'] is False and decision['margin'] is None
    assert decision['accuracy_accepted'] is decision['financial_adoption'] is decision['header_approval'] is False


@pytest.mark.parametrize('kind', ['tie', 'weak', 'numeric', 'short_good'])
def test_unresolved_page_is_read_and_literal_without_header_geometry_or_roles(candidates, monkeypatch, kind):
    short = 'Дополнительное соглашение номер один к договору составлено сегодня.'
    numeric = '0 1.00 20 300 400 500\n600 700 800 900 — 0.00'
    values = {0: page(WRONG, 20), 90: page(GOOD, 95, 90), 270: page(GOOD, 95, 270)}
    expected = GOOD
    if kind == 'weak':
        values = {turn: page(WRONG, 20, turn) for turn in (0, 90, 270)}
        expected = WRONG
    elif kind == 'numeric':
        values = {turn: page(numeric, 95, turn) for turn in (0, 90, 270)}
        expected = numeric
    elif kind == 'short_good':
        values[90], values[270] = page(short, 95, 90), page(WRONG, 20, 270)
        expected = short
    candidates['values'] = values
    monkeypatch.setattr(scan, '_header', lambda *_: pytest.fail('Unknown orientation cannot infer a header'))
    found = record()
    body = found['scan_body'];decision, = body['orientation_decisions']
    assert decision['state'] == 'unresolved' and body['orientation_unresolved_pages'] == [0]
    assert body['observed_pages'] == [0] and body['word_coverage_complete'] is True
    assert body['coverage_complete'] is False and body['remaining_unknown_pages'] == 0
    assert candidates['reads'] == [0, 90, 270] and candidates['geometry'] == []
    assert found['contract'] is None and found['scan']['text'] == expected and scan.body_current(found)
    import developaid_contract_files as files
    assert files._requires_refresh(found) is False
    assert files._requires_selected_refresh(found, True) is False
    assert files._requires_selected_refresh(found, False) is False
    table, = stored_tables(found)
    assert table['proposal']['rows'] == []
    quote, = stored_quotes(found)
    assert [w['text'] for w in quote['words']] == expected.split()
    assert any('ориентация и качество чтения не подтверждены' in w for w in found['warnings'])
    if kind == 'short_good':
        assert decision['rotation'] == 90  # Better diagnostic evidence, still not a claimed winner.


def test_literal_zero_dash_formula_tokens_and_exact_selected_process_pair_survive(candidates):
    text = GOOD+'\n0 0.00 — =SUM(1,2) +cmd @literal'
    candidates['values'][0] = page(text)
    found = record()
    quote, = stored_quotes(found)
    assert [w['text'] for w in quote['words']] == text.split()
    assert quote['financial_adoption'] is quote['text_accuracy_accepted'] is False
    assert found['scan_body']['orientation_decisions'][0]['tsv_sha256'] == quote['provenance']['tsv_sha256']
    assert all(s not in json.dumps(found) for s in ('_word_tokens', '_text_bytes', '_frame_png'))


def test_each_candidate_decodes_once_and_only_selected_projection_is_called(candidates, monkeypatch):
    candidates['values'] = {0: page(WRONG, 20), 90: page(GOOD, 95, 90), 270: page(WRONG, 20, 270)}
    decode, project = quotes._native_word_tokens, quotes.from_native_words
    parsed, projected = [], []
    def counted_decode(value):
        parsed.append(value['rotation']);return decode(value)
    def counted_projection(value, **kwargs):
        projected.append((value['rotation'], kwargs.get('_tokens')));return project(value, **kwargs)
    monkeypatch.setattr(quotes, '_native_word_tokens', counted_decode)
    monkeypatch.setattr(quotes, 'from_native_words', counted_projection)
    record()
    assert parsed == [0, 90, 270] and len(projected) == 1 and projected[0][0] == 90
    assert type(projected[0][1]) is quotes._NativeWordTokens


def test_passive_decision_hook_observes_unknown_selected_pair_before_discard(candidates, monkeypatch):
    candidates['values'][0] = page(WRONG, 20)
    original, seen = pdf_ocr._native_orientation_decision, []
    def observe(result, scores):
        decision = original(result, scores)
        seen.append((result['_frame_png'], result['_text_bytes'], copy.deepcopy(decision), len(scores)))
        return decision
    monkeypatch.setattr(pdf_ocr, '_native_orientation_decision', observe)
    found = record()
    raw_frame, raw_text, decision, count = seen[0]
    assert len(seen) == 1 and count == 3 and decision['state'] == 'unresolved'
    assert raw_frame == b'OWNED:0:90' and raw_text == GOOD.encode()
    assert decision['frame_sha256'] == hashlib.sha256(raw_frame).hexdigest()
    assert candidates['geometry'] == [] and '_frame_png' not in json.dumps(found)


def test_measured_quality_margin_is_explicit_and_its_boundary_is_closed():
    best, other = evidence(page(confidence=95)), evidence(page(confidence=85))
    result = dict(orientation_evidence=best)
    assert pdf_ocr._native_orientation_decision(result, [best, other])['state'] == 'quality_supported'
    close = evidence(page(confidence=85.000001))
    decision = pdf_ocr._native_orientation_decision(result, [best, close])
    assert decision['state'] == 'unresolved' and decision['margin'] == 9.999999


def test_decoder_bundle_is_immutable_and_foreign_missing_or_json_bundles_refuse():
    value = page();tokens = quotes._native_word_tokens(value)
    expected = quotes.from_native_words(value)
    assert quotes.from_native_words(value, _tokens=tokens) == expected
    with pytest.raises(TypeError):quotes._NativeWordTokens()
    with pytest.raises(AttributeError):tokens.words = ()
    with pytest.raises(AttributeError):tokens.words[0].text = 'changed'
    for forged in ({}, object.__new__(quotes._NativeWordTokens)):
        with pytest.raises(quotes.QuoteProblem):quotes.from_native_words(value, _tokens=forged)
    for key, other in [('source_sha256', 'e'*64), ('frame_sha256', 'e'*64),
                       ('local_page_zero_based', 1), ('rotation', 90), ('pixels', [3504,2475])]:
        with pytest.raises(quotes.QuoteProblem):quotes.from_native_words({**value, key: other}, _tokens=tokens)
    with pytest.raises(quotes.QuoteProblem):
        quotes.from_native_words({**value, 'tsv': bytes(bytearray(value['tsv']))}, _tokens=tokens)


@pytest.mark.parametrize('defect', ['header', 'utf8', 'nan', 'huge_identity', 'bool_page', 'duplicate_identity'])
def test_malformed_or_ambiguous_native_evidence_never_gets_a_quality_gate(defect):
    value = page()
    if defect == 'header':value['tsv'] = b'wrong\n'
    elif defect == 'utf8':value['tsv'] = b'\xff'
    elif defect == 'bool_page':value['local_page_zero_based'] = True
    else:
        lines=value['tsv'].decode().splitlines();fields=lines[1].split('\t',11)
        if defect == 'nan':fields[10]='NaN'
        elif defect == 'huge_identity':fields[2]='9'*10000
        else:
            second=lines[2].split('\t',11);second[1:6]=fields[1:6];lines[2]='\t'.join(second)
        lines[1]='\t'.join(fields);value['tsv']=('\n'.join(lines)+'\n').encode()
    value['tsv_sha256']=hashlib.sha256(value['tsv']).hexdigest()
    with pdf_ocr.capture_words() as capture:
        result=pdf_ocr._native_orientation_candidate(value,SOURCE,value['local_page_zero_based'],capture)
        assert result['orientation_evidence']['eligible'] is False


@pytest.mark.parametrize('defect', ['rows', 'bytes', 'words', 'word_length'])
def test_quality_uses_existing_native_prework_caps(defect):
    value=page()
    if defect=='rows':value['tsv']=b'\n'*100001
    elif defect=='bytes':value['tsv']=b'x'*(quotes.MAX_BYTES+1)
    elif defect=='word_length':value['tsv']=word_tsv('x'*501)
    else:
        header=word_tsv('word').splitlines()[0]
        row=b'5\t1\t1\t1\t1\t1\t1\t1\t2\t2\t95\tx\n'
        value['tsv']=header+b'\n'+row*(quotes.MAX_WORDS+1)
    value['tsv_sha256']=hashlib.sha256(value['tsv']).hexdigest()
    with pdf_ocr.capture_words() as capture:
        with pytest.raises(pdf_ocr.BoundExceeded):
            pdf_ocr._native_orientation_candidate(value,SOURCE,0,capture)


def test_quality_cancellation_propagates_without_capture_or_geometry(candidates, monkeypatch):
    count=[0]
    def check():
        count[0]+=1
        if count[0]>=2:raise document_processing.Cancelled('OWNED cancellation')
    value=page();tokens=quotes._native_word_tokens(value)
    monkeypatch.setattr(pdf_ocr.document_processing,'check',check)
    with pytest.raises(document_processing.Cancelled):
        pdf_ocr._native_orientation_evidence(value,source_sha256=SOURCE,local_page_zero_based=0,_tokens=tokens)
    assert candidates['geometry']==[]


def test_quality_unknown_status_says_read_without_claiming_absence():
    from tests import page_blocks
    from developaid_monitor_page import MONITOR_PAGE
    body=dict(total_pages=1,observed_pages=[0],word_coverage_complete=True,coverage_complete=False,
              state='partial',orientation_unresolved_pages=[0])
    result=page_blocks.run_json('', 'console.log(JSON.stringify(contractScanBodyStatusHtml('+json.dumps(
        dict(scan={},scan_body=body))+')));',page=MONITOR_PAGE)
    assert 'Текст получен на 1 из 1' in result and 'Ориентация и качество чтения не подтверждены' in result
    assert 'Для остальных страниц' not in result and 'пока не получен' not in result


def test_plain_legacy_text_api_does_not_invoke_native_quality_or_profile(native_pages, monkeypatch):
    native_pages['pages']=1
    called=[]
    values={0:'мало',90:'договор '*90,270:'мало'}
    def plain(png):
        turn=int(png.decode().split(':')[-1]);called.append(turn);return values[turn]
    monkeypatch.setattr(pdf_ocr,'_recognized',plain)
    monkeypatch.setattr(pdf_ocr,'_native_orientation_evidence',lambda *a,**k:pytest.fail('Plain API has no native evidence'))
    found=pdf_ocr.text(b'OWNED-FAKE-PDF',page_indices=[0],upright=True)
    assert called==[0,90,270] and found=='[стр. 1]\n'+values[90]
    assert native_pages['profiles']==0
