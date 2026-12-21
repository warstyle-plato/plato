"""Operational spreadsheet intake keeps the chosen document address."""
import hashlib

import pytest

import developaid_contract_correction as correction
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from test_closing_summary_contracts import closing_book
from test_contract_logical_ownership import PROJECT, CUT, changed_book
from test_contract_source_correction import confirm, selection
from test_contract_spreadsheet_ks2 import workbook
from test_contracts_from_cumulative_headers import ks
from test_monitor_cumulative_ledgers import archive


def test_manual_ks2_uses_verified_execution_name_and_stores_only_under_document_owner(tmp_path, monkeypatch):
    import main
    import developaid_contract_identity_store as journal

    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monkeypatch.setattr(contracts, '_read_rss', lambda *_: ([], None, []))
    party = 'ООО «Учебный исполнитель»'
    source = changed_book(ks(number='TEST-7'), {'C1': 'ООО «Учебный заказчик»', 'C2': party})
    summary = changed_book(closing_book(reference='Дог. № TEST-7 от 01.01.26'),
                           {'A3': party+' (монолит)'}, {'C8': 1500, 'F8': 300})
    for name, book, day in [('work', source, '2026-11-06'), ('summary', summary, '2026-11-13')]:
        ledgers.store_archive(PROJECT, archive([(name+'.xlsx', book)]), day, name+'.zip')
    rows = contracts.build(PROJECT, CUT, include_history=False)['rows']
    assert len(rows) == 2
    pair = {'old': next(r['id'] for r in rows if '(' not in r['contractor']),
            'new': next(r['id'] for r in rows if '(' in r['contractor'])}
    checked, values = selection(pair)
    values['canonical_source_token'] = next(m['source_token'] for m in checked['source_versions']
                                            if m['raw_id'] == pair['old'])
    confirm(pair, **values)
    def payload():
        row, = contracts.build(PROJECT, CUT, include_history=False)['rows']
        selected = row['source_correction']
        return row, dict(project=PROJECT, cut=CUT, contract_id=pair['new'], logical_contract_id=row['id'],
                         view='operational', correction_id=selected['decision_id'],
                         correction_guard=selected['read_guard'], filename='act.xlsx')
    row, body = payload()
    raw = workbook(row=row, contractor=party)
    sha = hashlib.sha256(raw).hexdigest()
    execute = main.core._monitor_cumulative_execute
    wrong = workbook(row=row, contractor='ООО «Другой исполнитель»')
    assert not execute('document-upload', body, wrong)['ok']
    assert not execute('document-upload', dict(body, correction_guard='f'*64), raw)['ok']
    root = journal.project_root(PROJECT)/'contract_documents'
    assert not list(root.rglob('*.xlsx'))
    result = execute('document-upload', body, raw)
    assert result['ok'], result.get('detail')
    assert (root/pair['new']/(sha+'.xlsx')).read_bytes() == raw
    assert execute('document-upload', payload()[1], raw)['ok']
    assert len(list(root.rglob('*.xlsx'))) == 1


@pytest.mark.parametrize('change', ['pdf', 'raw', 'expired', 'policy', 'active', 'execution', 'contractor'])
def test_external_label_cannot_override_a_conflict_or_missing_authority(monkeypatch, change):
    import main
    row = dict(contractor='ООО «Учебный исполнитель»', customer='ООО «Заказчик»',
               contract='TEST-7', contract_date='2026-01-01')
    owner = dict(row, contractor=row['contractor']+' (монолит)', id='b'*64)
    selected = dict(fresh=True, role_freshness={'execution': True}, source_policy=correction.SOURCE_POLICY,
                    roles={'execution_raw_id': 'a'*64})
    execution = dict(row)
    if change == 'raw':
        selected = None
    elif change == 'expired':
        selected['fresh'] = False
    elif change == 'policy':
        selected['source_policy'] = 'other'
    elif change == 'active':
        row['customer'] = 'ООО «Другой заказчик»'
    elif change == 'execution':
        execution['contract_date'] = '2026-01-02'
    elif change == 'contractor':
        owner['contractor'] = 'ООО «Учебный исполнитель (монолит)»'
    monkeypatch.setattr(contracts, 'find_raw_row', lambda *_: execution)
    content = b'%PDF-1.4' if change == 'pdf' else b'book'
    assert main.core._monitor_manual_act_owner({}, owner, row, selected, 'act.xlsx', content) is owner
