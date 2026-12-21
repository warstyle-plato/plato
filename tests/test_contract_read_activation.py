"""Activation of a retained calendar must be explicit, date-bound and reproducible."""
import copy

import pytest

import developaid_contract_documents as documents
import developaid_contract_files as files
import developaid_contract_gpr as gpr
from tests.test_contract_relative_gpr_calendar import PROJECT, ROW, CUT, record, card


def setup_offer(folder, monkeypatch):
    sha, source = record(folder, 'calendar', schedule=False)
    source['signature_evidence'] = {'state': 'observed', 'cryptographically_validated': False}
    parsed = copy.deepcopy(source)
    parsed['schedule'] = {'pages': [1], 'lines': [
        dict(code='1', name='Монтаж', start='2026-02-02', finish='2026-02-05', page=1)]}
    source[gpr.READ_OBSERVATION] = gpr.observe_read(source, parsed)
    estimate = dict(contract=source['contract'], sha256='a'*64,
                    estimates=[dict(scope='full', positions=[dict(number='1')])])
    records = [source, estimate]
    monkeypatch.setattr(files, '_now', lambda: CUT + 'T12:00:00+00:00')
    monkeypatch.setattr(files, '_all_records', lambda *args: copy.deepcopy(records))
    monkeypatch.setattr(documents, 'read', lambda data, *, native_only: parsed if native_only else None)
    return records, parsed


def test_calendar_approval(card, monkeypatch):
    folder = card[0]
    records, parsed = setup_offer(folder, monkeypatch)
    original = copy.deepcopy(records)
    guard = gpr.guard([folder])
    sha = records[0]['sha256']
    offer = gpr.read_offer(records, [folder], CUT)
    assert offer['sha256'] == sha and offer['gpr_pending']
    assert not gpr.read_offer(records, [folder], '2026-02-11')
    monkeypatch.setattr(files, 'listing', lambda *args: {})
    def confirm(signed=True, expected=guard):
        return gpr.confirm_read(PROJECT, ROW, CUT, sha, expected, 'Подпись, стр. 1',
                        'tester', counterparty_signed=signed)
    with pytest.raises(files.ContractFilesProblem):
        confirm(False)
    line = parsed['schedule']['lines'][0]
    line['finish'] = '2026-02-06'
    with pytest.raises(files.ContractFilesProblem):
        confirm()
    assert not gpr.events(folder)
    line['finish'] = '2026-02-05'
    confirm()
    old = files._project_for_links(records, [folder], '2026-02-11', project=PROJECT)
    assert not old[0]['schedule'] and gpr.READ_OBSERVATION in old[0]
    active = files._project_for_links(records, [folder], CUT, project=PROJECT)
    assert active[0]['gpr_status'] == 'accepted' and gpr.READ_OBSERVATION not in active[0]
    assert active[0]['schedule']['lines'] == [line]
    assert not files._project_for_links(records, [folder], CUT, project='other')[0]['schedule']
    with pytest.raises(files.ContractFilesProblem):
        confirm()
    with pytest.raises(files.ContractFilesProblem):
        confirm(expected=gpr.guard([folder]))
    assert records == original and len(gpr.events(folder)) == 1


@pytest.mark.parametrize('extra', [dict(agreement={'number':'1'}), dict(schedule={'lines':[{}]}),
                                  dict(contract={}), dict(removed_at=CUT)])
def test_read_does_not_resolve_conflict(card, monkeypatch, extra):
    records, _ = setup_offer(card[0], monkeypatch)
    records[1].update(extra)
    assert not gpr.read_offer(records, [card[0]], CUT)
