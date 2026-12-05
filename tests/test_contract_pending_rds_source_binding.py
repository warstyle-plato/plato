"""A new reading cannot borrow another legal identity or invent PDF citations."""
import copy

import pytest

import developaid_contract_estimate_discovery as discovery
from tests.test_contract_new_estimate_stays_pending import (
    OPTIONS, composition_pair, hierarchy_pair, held, owned_record,
)


@pytest.mark.parametrize('pair', [composition_pair, hierarchy_pair])
@pytest.mark.parametrize('kind,field,value', [
    ('contract', 'number', 'OTHER-88'), ('contract', 'date', '2026-02-02'),
    ('agreement', 'number', '99'), ('agreement', 'date', '2026-04-01'),
])
def test_legacy_repair_never_changes_active_scope_under_a_different_identity(pair, kind, field, value):
    old, fresh = pair()
    if kind == 'agreement':
        old[kind] = {'number': '1', 'date': '2026-03-01'}
        fresh[kind] = copy.deepcopy(old[kind])
    fresh[kind][field] = value
    before = copy.deepcopy(discovery.active_scope(old))
    result = held(old, fresh)
    assert discovery.active_scope(result) == before
    assert result['estimate_discovery']['state'] == 'pending'


@pytest.mark.parametrize('change', ['outside', 'bool', 'missing', 'candidate', 'coverage', 'source', 'huge'])
def test_pending_citations_require_real_candidate_pages_and_complete_source_coverage(change):
    result = held(owned_record(), owned_record(active=True))
    pending = result['estimate_discovery']
    if change == 'outside':
        pending['pages'] = [999]
    elif change == 'bool':
        pending['pages'] = [True]
    elif change == 'missing':
        pending['pages'] = []
    elif change == 'candidate':
        pending['payload']['estimates'][0]['pages'] = [999]
        pending['candidate_sha256'] = discovery._digest(pending['payload'])
    elif change == 'coverage':
        result['estimate_layout']['pages_inspected'] = []
    elif change == 'huge':
        result['pages'] = 10**12
        result['estimate_layout']['page_count'] = 10**12
        result['estimate_layout']['pages_inspected'] = []
    else:
        result['estimate_layout']['source_pdf_sha256'] = 'f' * 64
    with pytest.raises(discovery.DiscoveryProblem):
        discovery.previews([result])
