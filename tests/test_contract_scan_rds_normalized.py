"""Generated WORD/cell records and bounded source-reference codec only."""
import copy
import json
import time

import pytest

import developaid_contract_scan_body_cache as cache
import developaid_contract_scan_rds_candidates as pending
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_roles as roles
from tests.test_scan_caption_guide_unit_candidate import owned,reseal_words


def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False,separators=(',',':')).encode()


def source(*,continued=False,ambiguous=False):
    first,geometry=owned(guide=None,shared=ambiguous)
    pairs=[(first,candidate.construct(first,geometry))]
    if continued:
        second,later=copy.deepcopy(first),copy.deepcopy(geometry)
        second['words']=[w for w in second['words'] if w['box'][1]>140]
        second['provenance'].update(local_page_zero_based=1,frame_sha256='f'*64)
        reseal_words(second)
        later['page'].update(page=2,raster_sha256='f'*64)
        later['raster_source_binding']['raster_sha256']='f'*64
        pairs.append((second,candidate.construct(second,later)))
    marker={'reader_version':cache.VERSION,'financial_adoption':False,'header_approval':False,
            'source_sha256':'a'*64,'total_pages':len(pairs)}
    return {'sha256':'a'*64,'pages':len(pairs),'scan':{},
            'estimates':[{'OWNED_active':True}],'schedule':{'OWNED_intent':True},
            **cache.component(marker,cache.pack(pairs))}


def flat_projection(record):
    return pending._prepare(record,roles._Budget(time.monotonic()+30,0,roles.MAX_WORK),share=True)


def restore_owned(view):
    # Generated small fixtures only. Product API deliberately has no whole()
    # decoder; actual evidence uses streamed bounded views instead.
    return {**view.metadata(),
            'positions':[view.row('positions',i) for i in range(len(view._value['positions']))],
            'source_bands':[view.row('source_bands',i) for i in range(len(view._value['source_bands']))],
            'pages':[view.page(i) for i in range(len(view._value['pages']))]}


@pytest.mark.parametrize('continued,ambiguous',[(False,False),(True,False),(True,True)])
def test_whole_source_catalogue_roundtrip_preserves_every_field_band_and_intent(continued,ambiguous):
    record=source(continued=continued,ambiguous=ambiguous);before=copy.deepcopy(record)
    flat=flat_projection(record)
    value=pending.propose_normalized(record)
    assert value['schema']==pending.NORMALIZED_SCHEMA and value['reader_version']==2
    assert len(canonical(value))<=1024**2 and value['charged_work']<=roles.MAX_WORK
    assert all(value[key] is False for key in pending.FLAGS)
    reader=pending.Reader(value,record)
    assert canonical(restore_owned(reader))==canonical(flat)
    assert record==before and not hasattr(reader,'whole')
    assert reader.metadata()['conservation']['source_band_count']==sum(
        len(value[group]) for group in ('positions','source_bands'))
    for group in ('positions','source_bands'):
        for i,row in enumerate(flat[group]):
            for role in roles.ROLES:
                assert canonical(reader.field(group,i,role))==canonical(row['fields'][role])


def test_codec_preserves_unknowns_diagnostics_original_fields_and_exact_scalar_types():
    flat=flat_projection(source(continued=True))
    row=flat['source_bands'][0] if flat['source_bands'] else flat['positions'][0]
    row['fields']['number']['OWNED_scalar_types']=[None,False,0,0.0,-0.0,'юникод\n"']
    value,values=pending._normalise_projection(flat,roles._Budget(time.monotonic()+30,0,roles.MAX_WORK))
    reader=pending._Views(value,values)
    assert canonical(restore_owned(reader))==canonical(flat)


@pytest.mark.parametrize('change',['literal','reference','omit_band','authority','continuation'])
def test_ordinary_invalid_components_refuse_against_the_whole_generated_source(change):
    record=source(continued=True);value=pending.propose_normalized(record)
    if change=='literal':
        group='positions' if value['positions'] else 'source_bands'
        value[group][0]['fields']['number'][0]='OWNED_invalid_state'
    elif change=='reference':
        group='positions' if value['positions'] else 'source_bands'
        value[group][0]['source']['catalogue_ref']=len(value['source_catalogue']['entries'])
    elif change=='omit_band':value['source_bands'].pop()
    elif change=='authority':value['source_catalogue']['authorities'][0]['frame_sha256']=None
    else:value['source_catalogue']['continuations'].clear()
    with pytest.raises(pending.CandidateProblem,match='differs'):pending.Reader(value,record)


def test_reader_freezes_component_and_encoded_source_then_returns_independent_views():
    record=source();value=pending.propose_normalized(record);reader=pending.Reader(value,record)
    group='positions' if value['positions'] else 'source_bands'
    before=reader.row(group,0)
    value[group].clear();record['scan_body']['body_cache']['nodes'].clear()
    row=reader.row(group,0);row['fields']['name'].clear()
    assert canonical(reader.row(group,0))==canonical(before)


def test_v2_is_explicit_and_preserves_the_shared_work_cap_and_old_v1_boundary():
    record=source();old=pending.propose(record)
    with pytest.raises(pending.CandidateProblem,match='differs'):pending.Reader(old,record)
    with pytest.raises(pending.CandidateLimit):pending.propose_normalized(record,previous_work=roles.MAX_WORK-1)
    legacy={'sha256':'a'*64,'pages':1,'scan':{},'scan_source_quotes':[],'scan_table_observations':[]}
    with pytest.raises(pending.CandidateProblem,match='encoded_body'):pending.propose_normalized(legacy)


def test_one_expanded_view_is_bounded_before_copy(monkeypatch):
    flat=flat_projection(source());group='positions' if flat['positions'] else 'source_bands'
    flat[group][0]['fields']['name']['raw_quote']='x'*(1024**2+1)
    value,values=pending._normalise_projection(flat,roles._Budget(time.monotonic()+30,0,roles.MAX_WORK))
    reader=pending._Views(value,values)
    monkeypatch.setattr(pending.copy,'deepcopy',lambda *args:pytest.fail('copy before view bounds'))
    with pytest.raises(pending.CandidateLimit):reader.field(group,0,'name')
