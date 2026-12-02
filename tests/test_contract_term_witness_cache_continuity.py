"""One ownership read keeps immutable term inputs across repeated native builds."""
import copy

import pytest

import developaid_contract_files as files
import developaid_contract_ownership as ownership
import developaid_contract_register_display as display
import developaid_contract_term_admission as admission
import developaid_monitor_contracts as contracts
from tests.test_contract_legal_term_has_its_own_admission import stale_price  # noqa:F401
from tests.test_contract_logical_ownership import pair, PROJECT, CUT  # noqa:F401


def witnesses(context):
    return {key:value for key,value in context.source_cache.items()
            if isinstance(key,tuple) and key[0]=='native-legal-terms'}


def test_repeated_builds_keep_the_same_inputs_and_current_qualified_term(stale_price):
    with ownership.read_scope(PROJECT,CUT) as context:
        first = contracts.build(PROJECT,CUT,include_history=False)
        cached = dict(context.source_cache)
        values = copy.deepcopy(witnesses(context))
        pin = copy.deepcopy(context.pin())
        second = contracts.build(PROJECT,CUT,include_history=False)
        assert context.pin()==pin and witnesses(context)==values
        assert all(context.source_cache[key] is value for key,value in cached.items())
        assert first['rows'][0]['source_correction']['term_admission']==second['rows'][0]['source_correction']['term_admission']
        assert display.finish(second['rows'][0])['date']=='2027-03-20'
        assert second['rows'][0]['source_correction']['role_freshness']['price'] is False


@pytest.mark.parametrize('changed',['result','terms','scan','withdrawal'])
def test_new_term_inputs_under_the_same_pin_are_not_rebased_or_mutated(stale_price,changed):
    with ownership.read_scope(PROJECT,CUT) as context:
        contracts.build(PROJECT,CUT,include_history=False)
        before = dict(witnesses(context))
        frozen = copy.deepcopy(before)
        records = files._all_records(files._folders(PROJECT,stale_price['new']))
        result = files.terms.resolve(records,CUT)
        if changed=='result':
            result['warnings'].append('Synthetic inconsistent native resolution.')
        elif changed=='terms':
            records[0]['terms']['warnings'].append('Synthetic inconsistent terms input.')
        elif changed=='scan':
            records[0]['scan']={'confirmed_at':'2026-11-14T09:00:00Z'}
        else:
            records[0]['removed_at']='2026-11-14T09:00:00Z'
        with pytest.raises(ownership.OwnershipProblem,match='Условия договора изменились'):
            admission.capture(PROJECT,stale_price['new'],CUT,[],records,result)
        assert witnesses(context)==frozen
        assert all(context.source_cache[key] is value for key,value in before.items())


def test_a_fresh_ownership_read_owns_its_own_term_inputs(stale_price):
    with ownership.read_scope(PROJECT,CUT) as context:
        first = contracts.build(PROJECT,CUT,include_history=False)
        old = witnesses(context)
    with ownership.read_scope(PROJECT,CUT) as context:
        fresh = contracts.build(PROJECT,CUT,include_history=False)
        current = witnesses(context)
        assert current==old and all(current[key] is not value for key,value in old.items())
        assert display.finish(fresh['rows'][0])==display.finish(first['rows'][0])
