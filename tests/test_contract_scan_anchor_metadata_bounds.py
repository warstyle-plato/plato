"""Malformed optional cache metadata is a typed refusal, never a card error."""
import copy

import pytest

import developaid_contract_scan_table_observations as tables
from tests.test_contract_scan_compact_cache import dense_page, DENSE_SOURCE


def malformed_entry(value):
    observation,_,_,entry=dense_page(0,bands=2)
    evidence=tables.geometry_evidence(entry)
    evidence['anchor_fit_evidence']=value
    # Independent, source-preserving OWNED DAG builder. No unused nodes remain
    # to hide the intended metadata failure behind a reference/hash failure.
    keys,key_ids,nodes=[],{},[]
    def encode(item):
        if not isinstance(item,(dict,list)):
            return item
        if isinstance(item,dict):
            names=tuple(sorted(item))
            if names not in key_ids:
                key_ids[names]=len(keys);keys.append(list(names))
            key=key_ids[names];values=[encode(item[name]) for name in names]
        else:key=None;values=[encode(v) for v in item]
        index=len(nodes);nodes.append([key,values]);return [index]
    root=encode(evidence)[0]
    entry['geometry']={'key_sets':keys,'nodes':nodes,'root':root}
    entry['geometry_cache_sha256']=tables.digest(entry['geometry'])
    entry['content_sha256']=tables.digest({k:v for k,v in entry.items() if k!='content_sha256'})
    record={'sha256':DENSE_SOURCE,'filename':'OWNED.pdf','pages':2,'scan':{'confirmed_at':None},
        'scan_source_quotes':[observation],'scan_table_observations':[entry]}
    return observation,entry,record


@pytest.mark.parametrize('value',[None,3,{},True])
def test_coherently_resealed_anchor_metadata_must_be_a_bounded_list(value):
    observation,entry,record=malformed_entry(value)
    before=copy.deepcopy(record)
    with pytest.raises(tables.TableProblem,match='table_anchor_list'):
        tables.validate(entry,record,observation)
    with pytest.raises(tables.TableProblem,match='table_anchor_list'):
        tables.previews([record])
    assert record==before


def test_valid_owned_anchor_list_and_full_source_lineage_remain_unchanged():
    observation,geometry,proposal,entry=dense_page(0,bands=2)
    record={'sha256':DENSE_SOURCE,'filename':'OWNED.pdf','pages':2,'scan':{'confirmed_at':None},
        'scan_source_quotes':[observation],'scan_table_observations':[entry]}
    before=copy.deepcopy(record)
    assert tables.validate(entry,record,observation)==entry
    projected=tables.previews([record])[0]
    assert projected['proposal']==proposal and record==before
    assert tables.geometry_evidence(entry)['strokes']==geometry['strokes']


def test_anchor_list_bound_precedes_its_iteration_in_shape_validation():
    class Trap(list):
        def __iter__(self):raise AssertionError('Oversized anchor list traversed')
    _,geometry,_,_=dense_page(0,bands=2)
    geometry['anchor_fit_evidence']=Trap([None]*513)
    with pytest.raises(tables.TableProblem,match='table_anchor_list'):
        tables._geometry_input_shape(geometry)
