"""Owned WORD/geometry only: continuation bands never imply semantic roles."""
import copy

import pytest

import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_roles as roles
import developaid_contract_scan_table_observations as tables
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_words, reseal_candidate


def continuation():
    obs,geom=owned()
    obs['words']=[w for w in obs['words'] if w['box'][1]>100]
    reseal_words(obs)
    return obs,geom


def test_candidate_retains_closed_physical_bands_without_guessing_their_headers():
    obs,geom=continuation();before=copy.deepcopy((obs,geom))
    entry=candidate.construct(obs,geom)
    record={'sha256':'a'*64,'pages':1,'filename':'OWNED-continuation.pdf','scan':{}}
    assert candidate.validate(entry,record,obs)==entry
    proposal=entry['proposal']
    assert proposal['reason']=='no_supported_table_headers'
    assert proposal['layout']=='unlabelled_source_bands'
    assert len(proposal['rows'])==4
    assert all(header['state']=='unknown' and header['anchor'] is None
               for header in proposal['header_roles'].values())
    for row in proposal['rows']:
        assert row['kind']=='source_band_not_confirmed_work'
        assert row['unresolved_word_ids']==row['source_word_ids']
        assert row['financial_adoption'] is row['calculation_eligible'] is False
        for field in row['fields'].values():
            assert field['state']=='unknown' and field['value'] is None
            assert field['printed_decimal'] is None and field['source_V_stroke_pair'] is None
            assert field['source_word_ids']==field['label_path']==[]
    conservation=proposal['word_conservation']
    assert conservation['proposed_once']==0
    assert set(conservation['unresolved_body_ids'])=={w['id'] for w in obs['words']}
    assert any(w['text']=='0,00' for w in obs['words'])
    assert (obs,geom)==before


def test_legacy_generation_and_missing_geometry_keep_the_existing_empty_proposal():
    obs,geom=continuation()
    legacy=roles.build_pending(obs,geom)
    assert legacy['rows']==[] and legacy['reason']=='no_supported_table_headers'
    missing=candidate.construct(obs,None)['proposal']
    assert missing['rows']==[] and missing['reason']=='geometry_unavailable'


@pytest.mark.parametrize('bad',['number','unit','quantity','amount.total'])
def test_an_unlabelled_band_cannot_be_resealed_as_a_semantic_value(bad):
    obs,geom=continuation();entry=candidate.construct(obs,geom)
    field=entry['proposal']['rows'][2]['fields'][bad]
    field['state']='proposed';field['value']=0;field['printed_decimal']='0';field['reason']=None
    reseal_candidate(entry)
    with pytest.raises(tables.TableProblem):
        candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)
