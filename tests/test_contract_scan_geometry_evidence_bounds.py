"""Direct legacy resolver bounds, with generated metadata and no source I/O."""
import copy

import pytest

import developaid_contract_scan_table_observations as tables


@pytest.mark.parametrize('kind',['cycle','list_limit','text_limit'])
def test_direct_old_geometry_preflight_refuses_before_copy(kind,monkeypatch):
    class Trap(list):
        def __iter__(self):raise AssertionError('Oversized list traversed')
    geometry={}
    if kind=='cycle':geometry['nested']=geometry
    elif kind=='list_limit':geometry['nested']=Trap([None]*20_001)
    else:geometry['text']='x'*(tables.MAX_BYTES+1)
    value={'reader_version':1,'geometry':geometry}
    copies=[]
    def copied(*args,**kwargs):
        copies.append(True)
        raise AssertionError('Copy must follow the shared preflight')
    monkeypatch.setattr(tables.copy,'deepcopy',copied)
    with pytest.raises(tables.TableLimit):tables.geometry_evidence(value)
    assert copies==[]


def test_direct_bounded_old_geometry_keeps_values_and_returns_an_independent_copy():
    geometry={'cells':[{'content':None,'four_observed_borders':False}],
        'literal_values':[None,0,0.0,False,'0,00','=1+1']}
    value={'reader_version':1,'geometry':geometry}
    before=copy.deepcopy(value)
    result=tables.geometry_evidence(value)
    assert tables._canonical(result)==tables._canonical(geometry) and value==before
    result['cells'][0]['content']='changed copy'
    assert value==before
