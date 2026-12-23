"""Folder punctuation may find a candidate, never establish legal identity."""
import pytest

import developaid_contract_disk_source as disk
from tests.test_contract_disk_source import Client, ROW, URL, setup
from tests.test_contract_spreadsheet_ks2 import workbook


NUMBER = 'A/02.30-ТСТ'
HINT = 'A-02.30-ТСТ'


def path(filename='Акт.xlsx', role='Экономист', kind='КС-2', party='Учебный подрядчик'):
    return f'/{role}/{party}/{HINT}/{kind}/{filename}'


def owner(setup, monkeypatch, **changes):
    row = {**ROW, 'contract': NUMBER, **changes}
    monkeypatch.setattr(disk, 'rows', lambda *_: [row])
    return row


@pytest.mark.parametrize('kind,filename,family', [('КС-2', 'Акт.xlsx', 'ks2'),
                                                ('КС-2', 'КС-2.xlsx', 'act_book'),
                                                ('КС-6а', 'Книга.xlsx', 'ks6'),
                                                ('КС-6а', 'Книга.xlsm', 'ks6')])
def test_unique_same_party_spreadsheet_hint_is_selectable_without_download(setup, monkeypatch, kind, filename, family):
    row = owner(setup, monkeypatch)
    client = Client({path(filename, kind=kind): b'not-yet-read'})
    entry, = disk.scan('Fixture', URL, '2026-02-02', client=client)['entries']
    assert (entry['status'], entry['contract_id'], entry['family']) == ('new', row['id'], family)
    assert not client.downloads


def test_exact_folder_match_wins_before_punctuation_hint():
    row = {**ROW, 'contract': NUMBER}
    other = {**row, 'id': 'b'*64, 'contract': HINT}
    loc = dict(role='Экономист', party='Учебный подрядчик', contract='A_02.30-ТСТ')
    assert disk.match_rows(loc, [row, other], spreadsheet_hint=True) == [row]
    assert disk.match_rows(loc, [row, other]) == [row]


def test_multiple_hint_candidates_remain_review_without_reading_source(setup, monkeypatch):
    first = {**ROW, 'contract': NUMBER}
    second = {**first, 'id': 'b'*64, 'contract': 'A.02/30-ТСТ'}
    monkeypatch.setattr(disk, 'rows', lambda *_: [first, second])
    client = Client({path(): b'not-yet-read'})
    entry, = disk.scan('Fixture', URL, '2026-02-02', client=client)['entries']
    assert entry['status'] == 'review' and entry['contract_id'] is None
    assert not client.downloads


def test_separators_do_not_join_distinct_number_tokens():
    loc = dict(role='Экономист', party='Учебный подрядчик', contract='12-3')
    assert disk.match_rows(loc, [{**ROW, 'contract': '123'}], spreadsheet_hint=True) == []
    assert disk.match_rows(loc, [{**ROW, 'contract': '12/3'}], spreadsheet_hint=True)
    assert disk.match_rows({**loc, 'party': 'Другой подрядчик'},
                           [{**ROW, 'contract': '12/3'}], spreadsheet_hint=True) == []


@pytest.mark.parametrize('separator', ['/', '_', '-', '.', ' '])
def test_only_declared_folder_separators_can_form_a_hint(separator):
    loc = dict(role='Экономист', party='Учебный подрядчик', contract=separator.join(('12', '3', '4', 'A')))
    row = {**ROW, 'contract': '12/3.4-A'}
    assert disk.match_rows(loc, [row], spreadsheet_hint=True) == [row]


@pytest.mark.parametrize('separator', [':', '?'])
def test_other_punctuation_cannot_form_a_folder_hint(separator):
    loc = dict(role='Экономист', party='Учебный подрядчик', contract='12'+separator+'3')
    assert disk.match_rows(loc, [{**ROW, 'contract': '12/3'}], spreadsheet_hint=True) == []


@pytest.mark.parametrize('filename,role,kind', [('Акт.pdf', 'Экономист', 'КС-2'),
    ('Акт.xlsm', 'Экономист', 'КС-2'), ('Договор.pdf', 'Юрист', 'Договор'),
    ('Расчёт.xlsx', 'Юрист', 'РДС')])
def test_pdf_legal_and_unsupported_ks2_formats_get_no_hint(setup, monkeypatch, filename, role, kind):
    owner(setup, monkeypatch)
    client = Client({path(filename, role=role, kind=kind): b'not-yet-read'})
    view = disk.scan('Fixture', URL, '2026-02-02', client=client)
    if view['entries']:
        assert view['entries'][0]['status'] == 'review'
        assert view['entries'][0]['contract_id'] is None
    else:
        assert view['issues']
    assert not client.downloads


@pytest.mark.parametrize('changes', [{'contract': 'A-02.30-ТСТ'},
    {'contract_date': '2026-01-02'}, {'customer': 'ООО Другой заказчик'},
    {'contractor': 'АО «Учебный подрядчик»'}])
def test_folder_hint_never_overrides_actual_workbook_requisites(setup, monkeypatch, changes):
    row = owner(setup, monkeypatch)
    actual = {**row, **changes}
    raw = workbook(row=actual, contractor=actual['contractor'], contract_date=actual['contract_date'])
    client = Client({path(): raw})
    view = disk.scan('Fixture', URL, '2026-02-02', client=client)
    entry, = view['entries']
    assert entry['status'] == 'new'
    staged = disk.stage('Fixture', view['revision'], [entry['id']], client=client)
    assert staged['entries'][0]['status'] == 'review'
    assert 'внутри книги КС-2' in staged['entries'][0]['reason']


def test_unique_hint_reaches_ready_only_after_exact_body_identity_check(setup, monkeypatch):
    row = owner(setup, monkeypatch)
    client = Client({path(): workbook(row=row)})
    view = disk.scan('Fixture', URL, '2026-02-02', client=client)
    staged = disk.stage('Fixture', view['revision'], [view['entries'][0]['id']], client=client)
    assert staged['entries'][0]['status'] == 'ready'
    assert not list(setup[1].rglob('contract_documents/**/*.xlsx'))


def test_current_legal_folder_hyphen_only_suggests_one_slash_number(setup, monkeypatch):
    row = owner(setup, monkeypatch)
    filename = f'/Юрист/Учебный подрядчик/{HINT}/ДС.pdf'
    client = Client({filename: b'unread'})
    entry, = disk.scan('Fixture', URL, '2026-02-02', client=client)['entries']
    assert entry['contract_id'] == row['id'] and not client.downloads
    loc = disk.location(filename)
    other = {**row, 'id': 'e'*64, 'contract': HINT}
    assert len(disk.match_rows(loc, [row, other], legal_pdf_hint=True)) == 2
    assert not disk.match_rows(loc, [dict(row, contract='A/02/30-ТСТ')], legal_pdf_hint=True)
    assert not disk.match_rows(loc, [dict(row, contractor='Другой')], legal_pdf_hint=True)
