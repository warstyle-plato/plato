"""A stale price cannot hide an independently current, source-qualified legal term."""
import copy
import json

import pytest

import developaid_contract_correction as correction
import developaid_contract_files as files
import developaid_contract_identity_store as journal
import developaid_contract_ownership as ownership
import developaid_contract_register_display as display
import developaid_monitor_contracts as contracts
from test_contract_deadline_follows_its_agreements import _pdf
from test_contract_logical_ownership import pair, PROJECT, CUT  # noqa: F401
from test_contract_source_correction import confirm


def store_pdf(pair, *lines, filename='Contract.pdf'):
    row = next(row for row in pair['before']['rows'] if row['id'] == pair['new'])
    return files.store(PROJECT, row, filename, _pdf(*lines))


@pytest.fixture
def stale_price(pair):
    stored = store_pdf(pair, 'Договор подряда № SOURCE-B от 01.01.2026',
        '2.4. Окончание работ — 20.03.2027.',
        '3.1. Цена Договора составляет 1 500 рублей, в том числе НДС 20%.')
    event = confirm(pair)
    path = pair['root']/'contract_documents'/pair['new']/(stored['sha256']+'.json')
    record = json.loads(path.read_text())
    # This invalidates only the chosen price evidence; the independent legal
    # clause, its edition, its scan status and its original SHA stay unchanged.
    record['price']['warnings'].append('Synthetic changed price evidence.')
    path.write_text(json.dumps(record, ensure_ascii=False))
    return {**pair, 'source': stored['sha256'], 'path': path, 'event': event}


def native_row():
    register = contracts.build(PROJECT, CUT, include_history=False)
    row, = register['rows']
    assert row['source_correction']['role_freshness'] == {'execution': True, 'price': False}
    assert row['source_correction']['warning']
    return register, row


def test_stale_price_keeps_its_warning_and_current_legal_term(stale_price):
    register, row = native_row()
    before = copy.deepcopy(row)
    finish = display.finish(row)
    assert finish['state'] == 'known' and finish['date'] == '2027-03-20'
    assert finish['kind'] == 'contract' and 'цены' in finish['caveat']
    assert row == before
    assert row['source_correction']['term_admission']['source']['sha256'] == stale_price['source']
    assert row['source_correction']['term_admission']['source']['clause'] == '2.4'
    assert row['source_correction']['term_admission']['read_guard'] == ownership.store_guard(register['logical_ownership']['read_guard'])
    assert row['completion_ratio'] is None and not row['monetary_comparable']
    assert display.completion(row, CUT)['scope'] != 'contract'
    assert display.finish(copy.deepcopy(row)) == finish  # The sealed retained view is portable.


@pytest.mark.parametrize('path,value', [
    ('source_correction.term_admission', None),
    ('source_correction.term_admission.proof_sha256', 'f'*64),
    ('source_correction.term_admission.cut', '2026-11-15'),
    ('source_correction.decision_id', 'f'*64),
    ('source_correction.roles.documents_raw_id', 'f'*64),
    ('source_correction.provenance.documents.raw_id', 'f'*64),
    ('source_correction.read_guard', 'f'*64),
    ('source_correction.input_guard.journal_head', 'f'*64),
    ('source_correction.input_guard.namespace_sha256', 'f'*64),
    ('source_correction.input_guard.bindings', []),
    ('source_correction.input_guard', 'not a native read guard'),
    ('raw_member_ids', [None]),
    ('raw_member_ids', []),
    ('deadline', '2027-03-21'),
    ('deadline_source.sha256', 'f'*64),
    ('deadline_documents.source.clause', '2.5'),
    ('deadline_documents.source.page', 2),
    ('deadline_documents.state', 'unknown'),
    ('logical_ownership.decision_id', 'f'*64),
])
def test_date_alone_or_a_changed_retained_projection_is_not_an_admission(stale_price, path, value):
    _, row = native_row()
    target, parts = row, path.split('.')
    for key in parts[:-1]:
        target = target[key]
    target[parts[-1]] = value
    proof = (row.get('source_correction') or {}).get('term_admission')
    if isinstance(proof, dict) and path != 'source_correction.term_admission.proof_sha256':
        proof['proof_sha256'] = journal.digest({k: v for k, v in proof.items() if k != 'proof_sha256'})
    assert display.finish(row)['state'] == 'unknown'


@pytest.mark.parametrize('new_term,expected', [
    ('Цена Договора составляет 1 600 рублей. Остальные условия без изменений.', '2027-03-20'),
    ('Окончание работ — 30.04.2027.', '2027-04-30'),
    ('Окончание работ — 30.04.2027, при условии своевременной выплаты аванса.', '2027-04-30'),
    ('Окончание работ — 31.02.2027.', None),
    ('Окончание работ — через 120 дней после передачи площадки.', None),
    ('Изменить срок окончания работ на дату передачи последнего этажа.', None),
])
def test_current_native_amendments_keep_or_replace_only_their_own_condition(stale_price, new_term, expected):
    store_pdf(stale_price, 'Дополнительное соглашение № 1 от 01.02.2026',
        'к Договору подряда № SOURCE-B от 01.01.2026', new_term, filename='Amendment.pdf')
    _, row = native_row()
    finish = display.finish(row)
    assert finish['date'] == expected
    assert finish['state'] == ('known' if expected else 'unknown')
    assert row['source_correction']['role_freshness']['price'] is False


def test_future_amendment_never_moves_the_current_cut(stale_price):
    store_pdf(stale_price, 'Дополнительное соглашение № 2 от 01.12.2026',
        'к Договору подряда № SOURCE-B от 01.01.2026',
        'Окончание работ — 30.04.2028.', filename='Future.pdf')
    _, row = native_row()
    assert display.finish(row)['date'] == '2027-03-20'


@pytest.mark.parametrize('change', ['undated', 'unconfirmed_scan', 'conflicting_twin'])
def test_ambiguous_current_deadline_inputs_do_not_receive_a_proof(stale_price, change):
    amendment = store_pdf(stale_price, 'Дополнительное соглашение № 1 от 01.02.2026',
        'к Договору подряда № SOURCE-B от 01.01.2026',
        'Окончание работ — 30.04.2027.', filename='Amendment.pdf')
    path = stale_price['root']/'contract_documents'/stale_price['new']/(amendment['sha256']+'.json')
    value = json.loads(path.read_text())
    if change == 'undated':
        value['agreement']['date'] = None
        path.write_text(json.dumps(value))
    elif change == 'unconfirmed_scan':
        value['scan'] = {'confirmed_at': None, 'read': {}}
        path.write_text(json.dumps(value))
    else:
        store_pdf(stale_price, 'Дополнительное соглашение № 1 от 01.02.2026',
            'к Договору подряда № SOURCE-B от 01.01.2026',
            'Окончание работ — 15.05.2027.', filename='Other.pdf')
    _, row = native_row()
    assert display.finish(row)['state'] == 'unknown'


def test_removed_term_source_is_not_reused(stale_price):
    value = json.loads(stale_price['path'].read_text())
    value['removed_at'] = '2026-11-14T09:00:00Z'
    stale_price['path'].write_text(json.dumps(value))
    _, row = native_row()
    assert not row['source_correction'].get('term_admission')
    assert display.finish(row)['state'] == 'unknown'


@pytest.mark.parametrize('header', [None, {'number': 'OTHER', 'date': '2026-01-01'},
                                    {'number': 'SOURCE-B', 'date': '2026-02-01'}])
def test_current_clause_of_an_unbound_contract_never_uses_the_family_name(stale_price, header):
    value = json.loads(stale_price['path'].read_text())
    value['contract'] = header
    stale_price['path'].write_text(json.dumps(value))
    _, row = native_row()
    assert not row['source_correction'].get('term_admission')
    assert display.finish(row)['state'] == 'unknown'


@pytest.mark.parametrize('drift', ['metadata', 'journal'])
def test_native_final_cas_rejects_drift_after_term_capture(stale_price, monkeypatch, drift):
    import developaid_contract_term_admission as admission
    original, changed = admission.build, []
    def moved(*args, **kwargs):
        proof = original(*args, **kwargs)
        if proof and not changed:
            changed.append(True)
            if drift == 'metadata':
                value = json.loads(stale_price['path'].read_text())
                value['terms']['warnings'].append('Concurrent term edit.')
                stale_price['path'].write_text(json.dumps(value))
            else:
                event = stale_price['event']
                import developaid_contract_identity as identity
                identity.revoke(PROJECT, expected_revision=event['revision'], decision_id=event['event_id'],
                    note='Synthetic concurrent revoke.', actor='a'*64)
        return proof
    monkeypatch.setattr(admission, 'build', moved)
    with pytest.raises(contracts.ContractProblem, match='изменил'):
        contracts.build(PROJECT, CUT, include_history=False)
    assert changed


def test_absent_native_capture_does_not_infer_a_proof_from_the_date(stale_price, monkeypatch):
    import developaid_contract_term_admission as admission
    monkeypatch.setattr(admission, 'capture', lambda *args: None)
    _, row = native_row()
    assert row['deadline'] == '2027-03-20'
    assert not row['source_correction'].get('term_admission')
    assert display.finish(row)['state'] == 'unknown'


def test_metadata_change_during_the_native_terms_read_cannot_publish_a_witness(stale_price, monkeypatch):
    original, changed = files.terms.resolve, []
    def moved(*args, **kwargs):
        result = original(*args, **kwargs)
        if result.get('deadline') and not changed:
            changed.append(True)
            value = json.loads(stale_price['path'].read_text())
            value['removed_at'] = '2026-11-14T09:00:00Z'
            stale_price['path'].write_text(json.dumps(value))
        return result
    monkeypatch.setattr(files.terms, 'resolve', moved)
    with pytest.raises(contracts.ContractProblem, match='изменил'):
        contracts.build(PROJECT, CUT, include_history=False)
    assert changed


@pytest.mark.parametrize('width', [390, 1440])
def test_native_register_and_card_show_the_same_source_qualified_term(stale_price, width):
    from playwright.sync_api import expect
    from tests.test_monitor_cumulative_controls import browser_page
    register, _ = native_row()
    register = files.register_control(PROJECT, register, CUT)
    row, = register['rows']
    listed = files.listing(PROJECT, row['source_correction']['roles']['documents_raw_id'], CUT)
    assert listed['terms']['deadline'] == row['register_display']['finish']['date'] == '2027-03-20'
    with browser_page(width) as (page, responses, errors):
        responses.data.update(rows=[row], cut=CUT)
        page.route('**/monitor/contracts/documents', lambda route: route.fulfill(
            json={'pending': False, 'ok': True, **listed}))
        page.locator('#cut').fill(CUT)
        page.locator('#contractsTab').click()
        expect(page.locator('.contract-register-finish')).to_contain_text('20.03.2027')
        expect(page.locator('.contract-register-finish')).to_contain_text('По договору')
        page.locator(f'tr[data-contract-id="{row["id"]}"] .contract-open').click()
        expect(page.locator('.contract-card-pill[data-label="Срок договора"]')).to_contain_text('20.03.2027')
        assert page.locator('.contract-modal-scroll').evaluate('e=>e.scrollWidth<=e.clientWidth+1')
        assert errors == []
