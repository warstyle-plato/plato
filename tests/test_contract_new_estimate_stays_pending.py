"""OWNED source observations never activate a newly decoded financial scope."""
import copy
import hashlib
import json

import pytest

import developaid_contract_documents as documents
import developaid_contract_estimate_composition as composition
import developaid_contract_estimate_discovery as discovery
import developaid_contract_files as files
import developaid_contract_identity_store as identity
from tests.test_contract_native_nine_column_estimate import native_pdf

OPTIONS = dict(max_pages=documents.MAX_PAGES, estimate_reader=documents.ESTIMATE_READER_VERSION,
               composition_reader=composition.READER_VERSION)


def owned_record(*, positions=25, active=False):
    # Invented cache dictionaries, not a reconstruction of any owner's PDF.
    sha = hashlib.sha256(b'OWNED cache fixture').hexdigest()
    estimate = {'reader_version': 3, 'annex': '1', 'scope': 'full', 'pages': [1],
        'positions': [{'number': f'1.{i}', 'name': f'Учебная работа {i}', 'page': 1,
            'unit': 'м2', 'quantity': i, 'unit_price': {'material': 0, 'work': 7, 'total': None},
            'amount': {'material': 0, 'work': i*7, 'total': i*7},
            'group': {'number': '1', 'name': 'Учебная группа', 'page': 1}}
            for i in range(1, positions+1)],
        'structure': [], 'totals': [{'kind': 'overall', 'label': 'Итого', 'page': 1,
            'material': 0, 'work': 91, 'amount': 91, 'checked': False, 'reason': 'Учебный источник'}],
        'warnings': []}
    record = {'sha256': sha, 'filename': 'OWNED.pdf', 'title': 'Учебный договор',
        'reader': documents.READER_VERSION, 'pages': 1, 'uploaded_at': '2026-03-01',
        'contract': {'number': 'OWNED-17', 'date': '2026-02-01'}, 'agreement': None,
        'schedule': None, 'estimates': [estimate] if active else [], 'warnings': [],
        'price': {'candidates': [{'amount': 42, 'quote': 'Сохранённое условие'}]},
        'terms': {'source': 'retained'}, 'signature_evidence': {'state': 'unknown'},
        'price_reader_provenance': {'state': 'retained'}}
    if active:
        record['estimate_layout'] = discovery.bound_layout(record,
            discovery.native_coverage(b'OWNED cache fixture', 1, [1], [1], 3, 1))
    return record


def held(old, fresh):
    result = copy.deepcopy(old)
    result.update(discovery.observation_patch(old, fresh, old['sha256'], **OPTIONS))
    return result


def test_empty_active_scope_keeps_all_25_new_positions_outside_active_consumers():
    old, fresh = owned_record(), owned_record(active=True)
    result = held(old, fresh)
    assert result['estimates'] == [] and 'estimate_composition' not in result
    assert list(files._in_force([result])) == [] and files._editions([result], {}) == []
    assert composition.resolve([result]) == ({}, set())
    preview, = discovery.previews([result])
    assert preview['position_count'] == 25 and preview['group_count'] == 1
    assert preview['financial_adoption'] is False and preview['excluded_from_active_calculation'] is True
    assert preview['source']['sha256'] == old['sha256'] and preview['source']['pages'] == [1]
    assert preview['printed_totals'][0]['total'] == 91  # Printed source value, never a sum of rows.
    assert all(p['unit_price']['total'] is None for p in preview['estimates'][0]['positions'])
    assert discovery.current(result, **OPTIONS) and not files._requires_refresh(result)
    assert set(result)-set(old) == {'estimate_layout', 'estimate_discovery'}
    assert result['estimate_discovery']['prior_record_sha256'] == identity.digest(old)


@pytest.mark.parametrize('present,value', [(False, None), (True, None), (True, {'reader_version': 1, 'declarations': []})])
def test_nonempty_active_estimate_and_composition_keep_exact_presence_and_values(present, value):
    old, fresh = owned_record(active=True), owned_record(active=True, positions=3)
    old.pop('estimate_layout')
    old['estimates'][0]['reader_version'] = 2
    old['estimates'][0]['links'] = {'status': 'confirmed', 'positions': {'1.1': 'legacy'}}
    old['estimates'][0]['scope'] = 'accepted'  # Accepted work is not discovery activation.
    if present:
        old['estimate_composition'] = value
    fresh['estimate_composition'] = {'reader_version': 1, 'declarations': [{'state': 'known'}]}
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    before = copy.deepcopy(old)
    result = held(old, fresh)
    assert discovery.active_scope(result) == discovery.active_scope(before)
    assert old == before and not files._requires_refresh(result)
    assert result['estimate_discovery']['payload']['estimate_composition'] == fresh['estimate_composition']
    assert result['estimate_discovery']['financial_adoption'] is False
    assert discovery.observation_patch(result, fresh, old['sha256'], **OPTIONS) == {
        'estimate_layout': discovery.bound_layout(result, fresh['estimate_layout'])}


def test_discovery_cannot_supply_a_missing_declared_cohort_part():
    from tests.test_contract_explicit_estimate_composition import records
    source = records()
    complete, _ = composition.resolve(copy.deepcopy(source))
    assert next(iter(complete.values()))['estimate_composition']['state'] == 'known'
    missing = source[-1]
    fresh = {**copy.deepcopy(missing), 'reader': documents.READER_VERSION, 'pages': 1}
    fresh['estimate_layout'] = discovery.native_coverage(b'OWNED cache fixture', 1, [1], [1], 3, 1)
    fresh['estimate_layout']['source_pdf_sha256'] = missing['sha256']
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    old = {**copy.deepcopy(fresh), 'estimates': []}
    old.pop('estimate_layout')
    source[-1] = held(old, fresh)
    cohorts, _ = composition.resolve(source)
    cohort, = cohorts.values()
    assert cohort['estimate_composition']['state'] == 'unknown' and not cohort['estimates']
    assert len(discovery.previews(source)) == 1


def test_distinct_annex_groups_and_printed_totals_are_never_combined():
    old, fresh = owned_record(), owned_record(active=True, positions=2)
    fresh['estimates'].append(copy.deepcopy(fresh['estimates'][0]))
    fresh['estimates'][1]['annex'] = '2'
    fresh['estimates'][1]['totals'][0]['amount'] = 105
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    preview, = discovery.previews([held(old, fresh)])
    assert preview['group_count'] == 2 and preview['position_count'] == 4
    assert [(t['estimate_index'], t['total']) for t in preview['printed_totals']] == [(0, 91), (1, 105)]
    assert 'total' not in preview  # No financial composition or cross-part sum inferred.


@pytest.mark.parametrize('target', ['active', 'candidate', 'source', 'state', 'adoption', 'schema'])
def test_tampered_pending_fails_before_a_new_source_read(target):
    old = owned_record(); result = held(old, owned_record(active=True))
    if target == 'active':
        result['estimates'] = [{'positions': []}]
    elif target == 'candidate':
        result['estimate_discovery']['payload']['estimates'][0]['positions'][0]['quantity'] = 999
    elif target == 'source':
        result['estimate_discovery']['source_pdf_sha256'] = 'f'*64
    elif target == 'state':
        result['estimate_discovery']['state'] = 'accepted'
    elif target == 'adoption':
        result['estimate_discovery']['financial_adoption'] = True
    else:
        result['estimate_discovery']['schema'] = 'unrecognized'
    with pytest.raises(files.ContractFilesProblem):
        files._requires_refresh(result)
    with pytest.raises(discovery.DiscoveryProblem):
        discovery.previews([result])


def test_a_valid_prior_pending_observation_is_not_silently_overwritten():
    old = held(owned_record(), owned_record(active=True))
    before = copy.deepcopy(old)
    with pytest.raises(discovery.DiscoveryProblem, match='не заменено'):
        held(old, owned_record(active=True, positions=2))
    assert old == before


@pytest.mark.parametrize('field', ['estimate_layout', 'estimate_discovery'])
def test_future_component_epoch_refuses_even_while_general_reader_is_old(field):
    record = owned_record(); record['reader'] -= 1
    record[field] = {'reader_version': discovery.READER_VERSION+1}
    with pytest.raises(files.ContractFilesProblem, match='новее'):
        files._requires_refresh(record)


@pytest.mark.parametrize('change', ['coverage', 'pages', 'source', 'state', 'financial'])
def test_partial_or_mismatched_component_cannot_be_marked_current(change):
    record = owned_record(active=True)
    if change == 'coverage':
        record['estimate_layout']['coverage'] = 'retained_page_only'
    elif change == 'pages':
        record['estimate_layout']['pages_inspected'] = []
    elif change == 'source':
        record['estimate_layout']['source_pdf_sha256'] = 'f'*64
    elif change == 'state':
        record['estimate_layout']['state'] = 'not_mentioned'
    else:
        record['estimate_layout']['financial_coverage_complete'] = True
    with pytest.raises(files.ContractFilesProblem):
        files._requires_refresh(record)


def test_future_active_composition_is_not_hidden_by_current_layout():
    record = owned_record(active=True)
    record['estimate_composition'] = {'reader_version': composition.READER_VERSION+1}
    with pytest.raises(files.ContractFilesProblem, match='состава РДС новее'):
        files._requires_refresh(record)


def test_current_layout_is_invalidated_by_a_change_to_retained_active_components():
    record = owned_record(active=True)
    record['estimate_composition'] = {'reader_version': 1, 'declarations': []}
    record['estimate_layout'] = discovery.bound_layout(record, record['estimate_layout'])
    assert not files._requires_refresh(record)
    record.pop('estimate_composition')
    assert files._requires_refresh(record)
    record = owned_record(active=True)
    record['estimates'][0]['positions'][0]['group']['number'] = '8'
    assert files._requires_refresh(record)


def test_confirmed_scans_are_never_native_reread_or_pending_sources():
    record = owned_record(); record['reader'] = 1
    record['scan'] = {'confirmed_at': '2026-03-01T10:00:00Z'}
    record['estimate_layout'] = {'reader_version': 999}
    assert files._requires_refresh(record) is False and discovery.previews([record]) == []
    with pytest.raises(discovery.DiscoveryProblem, match='скан'):
        held(record, owned_record(active=True))


def test_complete_native_pass_produces_source_bound_coverage_and_no_financial_claim():
    raw = native_pdf(); parsed = documents.read(raw)
    layout = parsed['estimate_layout']
    assert layout['source_pdf_sha256'] == hashlib.sha256(raw).hexdigest()
    assert layout['pages_inspected'] == [1] and layout['estimate_pages'] == [1]
    assert layout['state'] == 'recognized' and layout['financial_coverage_complete'] is False


@pytest.mark.parametrize('reader', [17, documents.READER_VERSION])
def test_normal_refresh_holds_discovery_and_preserves_every_active_field(monkeypatch, tmp_path, reader):
    raw = native_pdf(); sha = hashlib.sha256(raw).hexdigest()
    folder = tmp_path/('c'*64); folder.mkdir()
    (folder/(sha+'.pdf')).write_bytes(raw)
    old = files._record(sha, 'OWNED.pdf', raw, '2026-03-01')
    old.update(reader=reader, estimates=[], estimate_composition=None, removed_at='2026-03-02')
    old.pop('estimate_layout')
    prior = copy.deepcopy(old)
    result = files._reread(folder, sha, old, verified_bytes=raw, _stage=True)
    assert old == prior and discovery.active_scope(result) == discovery.active_scope(prior)
    assert result['removed_at'] == prior['removed_at']
    assert discovery.previews([result]) == []  # Removed documents never regain an active preview.
    if reader == documents.READER_VERSION:
        assert {k:v for k,v in result.items() if k not in ('estimate_layout', 'estimate_discovery')} == prior
    result.pop('removed_at')
    assert discovery.previews([result])[0]['position_count'] == 1
    assert not files._requires_refresh(result)


def test_native_listing_exposes_pending_evidence_without_plan_fact_or_export_adoption(monkeypatch, tmp_path):
    import developaid_monitor as monitor
    import developaid_contract_rds as rds
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    row = {'id': 'c'*64, 'contract': '17-Т', 'contract_date': '2026-02-01'}
    raw = native_pdf()
    saved = files.store('Учебный pending', row, 'OWNED.pdf', raw)
    folder = files._directory('Учебный pending', row['id']); path = folder/(saved['sha256']+'.json')
    old = json.loads(path.read_bytes()); old['estimates'] = []; old.pop('estimate_layout')
    path.write_text(json.dumps(old, ensure_ascii=False))
    choice_bytes = b'{"choices": {"retained-source": {"status": "confirmed"}}}'
    (folder/files.CHOICES).write_bytes(choice_bytes)
    listed = files.listing('Учебный pending', row['id'], '2026-03-03')
    preview, = listed['estimate_discoveries']
    assert preview['position_count'] == 1 and preview['estimates'][0]['positions'][0]['unit_price']['total'] is None
    assert listed['documents'][0]['estimates'] == [] and listed['plan']['editions'] == []
    assert not rds.build(listed)['available'] and listed['fact']['total'] is None
    assert (folder/files.CHOICES).read_bytes() == choice_bytes
    # A second ordinary listing must not parse, mutate choices, or adopt the observation.
    monkeypatch.setattr(documents, 'read', lambda *_: pytest.fail('A current held discovery was reread.'))
    assert files.listing('Учебный pending', row['id'], '2026-03-03')['estimate_discoveries'] == [preview]


def test_stale_publication_cas_does_not_store_discovery_or_change_active_scope(tmp_path):
    path = tmp_path/('c'*64)/('a'*64+'.json'); path.parent.mkdir()
    before = identity.canonical(owned_record()); path.write_bytes(before)
    fresh = held(owned_record(), owned_record(active=True))
    with pytest.raises(files.ContractFilesProblem, match='привязки изменились'):
        files._publish_reread(path, fresh, 'f'*64)
    assert path.read_bytes() == before


def test_same_source_observation_that_changes_nothing_only_updates_coverage():
    old = owned_record(active=True); old.pop('estimate_layout')
    fresh = owned_record(active=True)
    assert discovery.observation_patch(old, fresh, old['sha256'], **OPTIONS) == {'estimate_layout': fresh['estimate_layout']}
    fresh = owned_record(); fresh['estimate_layout'] = discovery.native_coverage(b'OWNED cache fixture', 1, [], [], 3, 1)
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    empty = held(owned_record(), fresh)
    assert 'estimate_discovery' not in empty and not files._requires_refresh(empty)


def test_empty_active_overwrite_mutant_is_detected_by_the_scope_counterexample():
    old, candidate = owned_record(), owned_record(active=True)
    def requires_preserved_scope(record):
        assert discovery.active_scope(record) == discovery.active_scope(old), 'New financial source was activated.'
    requires_preserved_scope(held(old, candidate))
    with pytest.raises(AssertionError, match='activated'):
        requires_preserved_scope(candidate)  # Previous wholesale-cache-replacement behavior.


def hierarchy_pair():
    fresh = owned_record(active=True, positions=1)
    fresh['estimates'][0]['positions'][0]['group'] = {'number': '1', 'name': 'Учебная группа'}
    fresh['estimates'][0]['structure'] = [{'number': '1', 'name': 'Учебная группа',
        'page': 1, 'before_position': 0, 'unit': None, 'quantity': None,
        'zero_heading_evidence': {'cells': ['1', 'Учебная группа', '', '', '', '0', '', '', '', ''],
                                 'row': 1, 'child': {'number': '1.1', 'page': 1, 'row': 2}}}]
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    old = copy.deepcopy(fresh)
    old['estimates'][0]['reader_version'] = 2
    old['estimates'][0]['positions'][0]['group'] = {'number': '8', 'name': 'Чужой кэшированный заголовок'}
    return old, fresh


def test_same_existing_leaf_and_printed_totals_allow_only_proved_legacy_parent_repair():
    old, fresh = hierarchy_pair(); result = held(old, fresh)
    assert result['estimates'] == fresh['estimates'] and 'estimate_discovery' not in result
    assert {k:v for k,v in result.items() if k not in ('estimates','estimate_layout')} == {
        k:v for k,v in old.items() if k not in ('estimates','estimate_layout')}


@pytest.mark.parametrize('change', ['quantity','unit','name','number','price','amount','page','section',
    'annex','scope','edition','total','checked','extra_leaf','extra_table','unknown_scope','parent_scope','unproved_parent'])
def test_parent_repair_does_not_admit_new_financial_scope_or_eligibility(change):
    old, fresh = hierarchy_pair()
    estimate = fresh['estimates'][0]; position = estimate['positions'][0]
    if change in ('quantity','page'):
        position[change] += 1
    elif change in ('unit','name','number','section'):
        position[change] = 'другая исходная величина'
    elif change in ('price','amount'):
        position['unit_price' if change=='price' else 'amount']['work'] += 1
    elif change in ('annex','scope','edition'):
        estimate[change] = 'иная редакция'
    elif change == 'total':
        estimate['totals'][0]['amount'] += 1
    elif change == 'checked':
        estimate['totals'][0]['checked'] = True
    elif change == 'extra_leaf':
        estimate['positions'].append(copy.deepcopy(position))
    elif change == 'extra_table':
        fresh['estimates'].append(copy.deepcopy(estimate))
    elif change == 'unknown_scope':
        estimate['structure'].append({'source_only_unknown': True, 'unit': 'м2', 'quantity': 8})
    elif change == 'parent_scope':
        position['group']['name'] = 'Корпус 2, этажи 8–12'
        estimate['structure'][0]['name'] = position['group']['name']
        estimate['structure'][0]['zero_heading_evidence']['cells'][1] = position['group']['name']
    else:
        estimate['structure'] = []
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    result = held(old, fresh)
    assert result['estimates'] == old['estimates'] and result['estimate_discovery']['financial_adoption'] is False


def composition_pair():
    from tests.test_contract_explicit_estimate_composition import text
    import developaid_contract_price as price
    old, fresh = owned_record(), owned_record(active=True)
    old['price'] = price.read([text()]); fresh['price'] = copy.deepcopy(old['price'])
    fresh['estimates'] = []
    fresh['estimate_composition'] = composition.read([text()])
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    return old, fresh


def test_existing_retained_price_clause_allows_its_typed_composition_restoration():
    old, fresh = composition_pair(); result = held(old, fresh)
    assert result['estimates'] == [] and result['estimate_composition'] == fresh['estimate_composition']
    assert result['price'] == old['price'] and 'estimate_discovery' not in result


@pytest.mark.parametrize('change', ['no_old_quote','different_quote','different_page','different_value',
    'different_basis','new_member','new_table','current_composition'])
def test_composition_restoration_cannot_add_new_source_evidence_or_table_members(change):
    old, fresh = composition_pair()
    if change == 'new_member':
        fresh['estimates'] = owned_record(active=True)['estimates']
    elif change == 'new_table':
        old['estimates'] = owned_record(active=True)['estimates']
        fresh['estimates'] = old['estimates']+[copy.deepcopy(old['estimates'][0])]
    elif change == 'current_composition':
        old['estimate_composition'] = {'reader_version': 1, 'declarations': []}
    else:
        candidate = old['price']['candidates'][0]
        if change == 'no_old_quote':
            old['price']['candidates'] = []
        elif change == 'different_quote':
            candidate['quote'] = 'Новая цена без прежнего состава'
        elif change == 'different_page':
            candidate['page'] += 1
        elif change == 'different_value':
            candidate['value'] += 1
        else:
            candidate['amount_basis'] = 'without_vat'
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    result = held(old, fresh)
    assert discovery.active_scope(result) == discovery.active_scope(old)
    assert result['price'] == old['price'] and result['estimate_discovery']['financial_adoption'] is False
