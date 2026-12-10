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


@pytest.mark.parametrize('bad',['swap_bands','omit_word','reorder_words','drop_band',
                              'empty_rows','layout_bypass','conservation','false_count'])
def test_resealed_unlabelled_citations_keep_complete_same_band_native_word_inventory(bad):
    obs,geom=continuation();entry=candidate.construct(obs,geom);p=entry['proposal']
    rows=[row for row in p['rows'] if row['source_word_ids']]
    if bad=='swap_bands':
        a,b=rows[:2]
        a['source_word_ids'],b['source_word_ids']=b['source_word_ids'],a['source_word_ids']
        a['unresolved_word_ids'],b['unresolved_word_ids']=b['unresolved_word_ids'],a['unresolved_word_ids']
    elif bad=='omit_word':
        rows[0]['source_word_ids']=rows[0]['source_word_ids'][1:]
        rows[0]['unresolved_word_ids']=rows[0]['unresolved_word_ids'][1:]
    elif bad=='reorder_words':
        rows[0]['source_word_ids'].reverse();rows[0]['unresolved_word_ids'].reverse()
    elif bad=='drop_band':p['rows'].pop(0)
    elif bad=='empty_rows':p['rows']=[]
    elif bad=='layout_bypass':p['layout']='partial_labelled_roles'
    elif bad=='conservation':p['word_conservation']['unresolved_body_ids'].pop()
    else:p['word_conservation']['proposed_once']=False
    reseal_candidate(entry)
    with pytest.raises(tables.TableProblem,match='candidate_unlabelled_'):
        candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)


def test_multiple_contacts_in_one_horizontal_band_do_not_invent_column_ownership():
    obs,geom=continuation()
    geom['cells'].append(copy.deepcopy(geom['cells'][4]))
    entry=candidate.construct(obs,geom)
    assert candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)==entry
    row=next(row for row in entry['proposal']['rows'] if row['source_H_stroke_pair']==[1,2])
    assert len(row['source_word_ids'])==4
    assert all(field['source_V_stroke_pair'] is None for field in row['fields'].values())


def test_word_supported_by_two_different_horizontal_bands_stays_globally_unresolved():
    obs,geom=continuation();parent=copy.deepcopy(geom['cells'][0])
    parent['side_stroke_indices']=[0,2,5,6]
    quad=[[0,10],[100,10],[100,140],[0,140]]
    parent['native_pixel_quad']=quad
    parent['corner_source_pixel_witnesses']=[{'native_intersection':point,
        'shared_source_pixel':list(point)} for point in quad]
    geom['cells'].append(parent)
    entry=candidate.construct(obs,geom)
    assert candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)==entry
    wid=next(w['id'] for w in obs['words'] if w['text']=='1')
    assert all(wid not in row['source_word_ids'] for row in entry['proposal']['rows'])
    assert wid in entry['proposal']['word_conservation']['unresolved_body_ids']


def ambiguous_captions():
    obs,geom=owned(split=False)
    captions=['п/п','Наименование работ','Ед. изм','Кол-во']
    for word in obs['words']:
        if word['box'][1]==115:
            word['text']=captions[word['box'][0]//100]
    reseal_words(obs)
    return obs,geom


def test_ambiguous_captions_remain_header_citations_and_do_not_join_the_body():
    obs,geom=ambiguous_captions()
    entry=candidate.construct(obs,geom);p=entry['proposal']
    assert p['layout']=='unlabelled_source_bands'
    assert all(header['state']=='unknown' for header in p['header_roles'].values())
    assert p['word_conservation']['header_source_ids']
    assert candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)==entry
    body_ids={wid for row in p['rows'] for wid in row['source_word_ids']}
    assert not body_ids.intersection(p['word_conservation']['header_source_ids'])


def test_malformed_header_word_reference_is_a_table_problem_before_set_allocation():
    obs,geom=ambiguous_captions();entry=candidate.construct(obs,geom)
    entry['proposal']['header_roles']['name']['observations'][0]['source_word_ids']=[[]]
    reseal_candidate(entry)
    with pytest.raises(tables.TableProblem,match='candidate_unlabelled_header_refs'):
        candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)


def test_explicit_null_parent_is_not_a_lost_ambiguous_caption_reference():
    obs,geom=ambiguous_captions();entry=candidate.construct(obs,geom)
    for header in entry['proposal']['header_roles'].values():
        for anchor in header['observations']:
            anchor['parent']=None
    reseal_candidate(entry)
    assert candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)==entry
