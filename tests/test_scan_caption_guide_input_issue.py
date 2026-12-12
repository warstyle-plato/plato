"""Generated valid-box issue flags stay observed but cannot certify completeness."""
import copy

import pytest

import developaid_contract_scan_quotes as quotes
import developaid_contract_scan_table_candidate as candidate
import developaid_contract_scan_table_observations as tables
from tests.test_scan_caption_guide_unit_candidate import owned, reseal_candidate, reseal_words
from tests.test_scan_caption_guide_membership import member


def target(obs,where):
    return next(w for w in obs['words'] if w['text']==('№' if where=='caption' else '2'))


@pytest.mark.parametrize('where',['caption','guide'])
def test_valid_box_issue_marks_cell_unsafe_preserves_word_and_rejects_stored_complete_claim(where):
    obs,geom=owned();record={'sha256':'a'*64,'pages':1,'scan':{}}
    entry=candidate.construct(obs,geom)
    assert candidate.validate(entry,record,obs)==entry
    word=target(obs,where);old=obs['content_sha256'];literal=copy.deepcopy(word)
    word['input_issue']='owned_unresolved_input'
    obs['content_sha256']=quotes.digest({k:v for k,v in obs.items() if k!='content_sha256'})
    assert quotes.validate(obs,record)==obs
    index=member(obs,geom);cell=index.ownership[word['id']]
    assert cell is not None and cell in index.unsafe
    assert word['id'] in index.inventory[cell]
    assert not index.complete(cell,index.inventory[cell])
    assert not index.envelope_owned(cell)
    assert {k:v for k,v in word.items() if k!='input_issue'}=={k:v for k,v in literal.items() if k!='input_issue'}
    entry['word_observation_sha256']=obs['content_sha256']
    entry['proposal']['word_observation_sha256']=obs['content_sha256'];reseal_candidate(entry)
    with pytest.raises(tables.TableProblem,match='complete_cell_words'):
        candidate.validate(entry,record,obs)
    fresh=candidate.construct(obs,geom)
    if where=='caption':
        assert all('composite_caption' not in a for a in fresh['proposal']['header_roles']['number']['observations'])
    else:
        assert not any(row['kind']=='header_annotation' for row in fresh['proposal']['rows'])
    assert obs['content_sha256']!=old and target(obs,where)['input_issue']=='owned_unresolved_input'


@pytest.mark.parametrize('where',['caption','guide'])
@pytest.mark.parametrize('confidence',[20,95])
def test_lowconfidence_alone_is_observed_safe_and_never_upgraded(where,confidence):
    obs,geom=owned();target(obs,where)['confidence']=confidence;reseal_words(obs)
    index=member(obs,geom);word=target(obs,where);cell=index.ownership[word['id']]
    assert cell is not None and cell not in index.unsafe
    assert word['id'] in index.inventory[cell] and index.complete(cell,index.inventory[cell])
    entry=candidate.construct(obs,geom)
    assert candidate.validate(entry,{'sha256':'a'*64,'pages':1,'scan':{}},obs)==entry
    if where=='caption':
        assert entry['proposal']['header_roles']['number']['anchor']['confidence_min']==confidence
    else:
        annotation=next(row['header_annotation'] for row in entry['proposal']['rows'] if row['kind']=='header_annotation')
        assert annotation['state']=='complete' and annotation['columns'][1]['confidence_min']==confidence
