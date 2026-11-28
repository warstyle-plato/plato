"""Adding annual source evidence preserves choice; real execution/source changes do not."""
import copy
import pytest
import developaid_contract_correction as correction


def sample():
    item={'position':'1.1','completed_quantity':0,'completed_amount':0,
          'source':{'file_sha256':'a'*64,'row':31},'quantity_cut':'2026-11-28',
          'periods':[{'quantity':0,'amount':0,'date_end':'2026-11-20'}]}
    item['history_sources']=[{'file_sha256':'b'*64,'view':copy.deepcopy(item)}]
    return {'id':'fixture','source_date':'2026-11-20','physical_items':[item]}


def test_new_component_evidence_including_history_does_not_revoke_existing_source_choice():
    old=sample();new=copy.deepcopy(old)
    witness={'schema':'ks6-annual-source-components-v1','work':0,'material':0,'work_cell':'AX31'}
    new['physical_items'][0]['reported_component_amounts']=witness
    new['physical_items'][0]['history_sources'][0]['view']['reported_component_amounts']=copy.deepcopy(witness)
    assert correction.execution_token(new)==correction.execution_token(old)


@pytest.mark.parametrize('change',[
    lambda item:item['source'].update(file_sha256='c'*64),
    lambda item:item.update(completed_quantity=1),
    lambda item:item.update(completed_amount=1),
    lambda item:item['periods'][0].update(date_end='2026-11-21'),
    lambda item:item['history_sources'][0]['view'].update(completed_amount=1),
])
def test_real_source_quantity_money_date_and_history_still_invalidate_choice(change):
    old=sample();new=copy.deepcopy(old);change(new['physical_items'][0])
    assert correction.execution_token(new)!=correction.execution_token(old)
