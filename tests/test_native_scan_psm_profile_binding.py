"""Decoder-only OWNED profiles/TSV: never invokes OCR or discovers assets."""
import copy

import pytest

import developaid_contract_scan_quotes as quotes

HEADER='level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext'
TSV=(HEADER+'\n5\t1\t1\t1\t1\t1\t10\t10\t30\t20\t95\t0,00\n'
    '5\t1\t1\t1\t2\t1\t10\t40\t50\t20\t84.5\t=1+1\n'
    '5\t1\t1\t1\t3\t1\t10\t70\t40\t20\t90\tм²\n').encode()
# Exact frozen 1e32 decoder results for these generated fixtures, not new
# expectations derived from the changed decoder.
OLD6_DTO_SHA={
    'legacy':'203b29df0fe6288485b52a0e2cbeb9c66fa9505dea02e504e3c3d0a0dc79fc47',
    'inline':'e7dc2fb8c16f673850e7b089e1ea15337767bb778ca39b5e4b84cb2a9201c188'}


def page(psm=6,variant='inline'):
    config={'language':'rus','psm':psm,'outputs':['txt','tsv']}
    if variant=='legacy':config['config_hashes']={'txt':'d'*64,'tsv':'e'*64}
    else:config.update(parameter_source='inline',parameters={
        'tessedit_create_txt':'1','tessedit_create_tsv':'1'})
    profile={'engine':'tesseract','engine_version':'tesseract OWNED','engine_sha256':'a'*64,
        'model_sha256':'b'*64,'renderer':'pymupdf','renderer_version':'OWNED',
        'renderer_module_sha256':'c'*64,'configuration':config,'accuracy_accepted':False}
    profile['profile_sha256']=quotes.digest(profile)
    return {'tsv':TSV,'profile':profile,'source_sha256':'f'*64,'frame_sha256':'0'*64,
        'local_page_zero_based':0,'dpi':300,'pixels':[300,200],'rotation':0}


@pytest.mark.parametrize('variant',['legacy','inline'])
@pytest.mark.parametrize('explicit_caller',[False,True])
def test_old_psm6_decoder_has_exact_frozen_byte_parity(variant,explicit_caller):
    value=page(6,variant)
    if explicit_caller:value['psm']=6
    before=copy.deepcopy(value)
    result=quotes.from_native_words(value)
    assert quotes.digest(result)==OLD6_DTO_SHA[variant] and value==before
    assert result['provenance']['psm']==6


@pytest.mark.parametrize('variant',['legacy','inline'])
@pytest.mark.parametrize('explicit_caller',[False,True])
def test_truthful_psm11_profile_tokens_and_word_projection(variant,explicit_caller):
    value=page(11,variant)
    if explicit_caller:value['psm']=11
    before=copy.deepcopy(value)
    tokens=quotes._native_word_tokens(value)
    result=quotes.from_native_words(value,_tokens=tokens)
    assert result['provenance']['psm']==11
    assert result['provenance']['profile']==value['profile']
    assert [w['text'] for w in result['words']]==['0,00','=1+1','м²']
    assert all(w['id'].startswith('p:0:w:') for w in result['words'])
    assert result['word_conservation']['listed_once']==3
    assert result['reader_result_sha256'] is result['ordering_result_sha256'] is None
    assert all(result[k] is False for k in ('calculation_eligible','financial_adoption',
        'header_approval','text_accuracy_accepted')) and value==before
    record={'sha256':value['source_sha256'],'pages':1,'scan':{'confirmed_at':None}}
    assert quotes.validate(result,record)==result


@pytest.mark.parametrize('psm',[True,False,0,5,7,12,6.0,11.0,'11',None])
def test_profile_accepts_only_exact_integer_psm6_or11(psm):
    with pytest.raises(quotes.QuoteProblem):quotes.from_native_words(page(psm))


@pytest.mark.parametrize('profile_psm,caller_psm',[(6,11),(11,6),(6,True),(11,11.0),(11,'11'),(6,None)])
def test_explicit_caller_psm_must_match_the_profile(profile_psm,caller_psm):
    value=page(profile_psm);value['psm']=caller_psm
    with pytest.raises(quotes.QuoteProblem):quotes.from_native_words(value)


@pytest.mark.parametrize('profile_psm,reported_psm',[(6,11),(11,6),(11,True),(6,6.0)])
def test_resealed_dto_provenance_psm_mismatch_is_refused(profile_psm,reported_psm):
    value=page(profile_psm)
    result=quotes.from_native_words(value)
    result['provenance']['psm']=reported_psm
    result['content_sha256']=quotes.digest({k:v for k,v in result.items() if k!='content_sha256'})
    record={'sha256':value['source_sha256'],'pages':1,'scan':{'confirmed_at':None}}
    with pytest.raises(quotes.QuoteProblem):quotes.validate(result,record)


@pytest.mark.parametrize('before,after',[(6,11),(11,6)])
def test_token_bundle_cannot_be_borrowed_from_a_different_psm_profile(before,after):
    original=page(before);tokens=quotes._native_word_tokens(original)
    changed=page(after)
    assert changed['tsv'] is original['tsv']  # Reach provenance, not byte identity refusal.
    with pytest.raises(quotes.QuoteProblem,match='Исходник разбора слов изменился'):
        quotes.from_native_words(changed,_tokens=tokens)


def test_changed_profile_psm_needs_its_own_canonical_profile_hash():
    value=page(6)
    value['profile']['configuration']['psm']=11
    with pytest.raises(quotes.QuoteProblem):quotes.from_native_words(value)
