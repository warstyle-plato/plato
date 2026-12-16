"""Native disk admission of itemised workbooks with a separate summary sheet."""
from datetime import datetime
import io

import openpyxl
import pytest

import developaid_contract_disk_source as disk
import developaid_contract_files as files
import developaid_contract_identity_store as journal
from test_contract_disk_source import setup, Client, ROW, URL


def book(**changes):
    wb = openpyxl.Workbook()
    sheet = wb.active
    sheet.title = 'KC2'
    wb.create_sheet('KC3')['G29'] = 9999
    cells = dict(G1='Унифицированная форма № КС-2', A6='Генподрядчик:', A8='Подрядчик:',
                 C6=ROW['customer'], C8=ROW['contractor'], E15='Договор', G15=ROW['contract'],
                 E16='дата', G16=datetime(2026, 1, 1), A23='АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ',
                 D23=1, E23=datetime(2026, 2, 28), F23=datetime(2026, 2, 1), G23=datetime(2026, 2, 28),
                 C26='Наименование работ', B27='позиции по смете', E27='количество', G27='стоимость, руб.',
                 A28=1, B28='1.1', C28='Монтаж', D28='м', E28=3, F28=15, G28=45,
                 A29='ИТОГО по Акту', G29=45, A31='Генподрядчик:', C31='Директор '+ROW['customer'],
                 A33='Подрядчик:', C33='Директор '+ROW['contractor'])
    for address, value in {**cells, **changes}.items():
        sheet[address] = value
    data = io.BytesIO()
    wb.save(data)
    return data.getvalue()


def stage(raw):
    client = Client({'/Экономист/Учебный подрядчик/A-12/КС-2, КС-3/КС-2, КС-3 №1.xlsx': raw})
    view = disk.scan('Fixture', URL, '2026-11-25', client=client)
    entry, = view['entries']
    assert entry['family'] == 'act_book'
    return client, disk.stage('Fixture', view['revision'], [entry['id']], client=client)


@pytest.mark.parametrize('changes', [dict(G15='A-13'), dict(C8=ROW['customer']), dict(C31='Директор ООО «Другой»'),
                                     dict(F23=datetime(2026, 3, 1)), dict(E28=None), dict(G29=44), dict(F28=14)])
def test_uncertain_workbook_requires_review(setup, changes):
    with journal.namespace('Fixture'):
        _, result = stage(book(**changes))
        assert result['entries'][0]['status'] == 'review'


def test_original_workbook_preserved_and_only_act_enters_card(setup):
    raw = book()
    with journal.namespace('Fixture'):
        client, result = stage(raw)
        assert result['entries'][0]['status'] == 'ready'
        assert disk.apply('Fixture', result['stage_token'])['entries'][0]['status'] == 'imported'
        assert disk.scan('Fixture', URL, '2026-11-25', client=client)['entries'][0]['status'] == 'already'
        record, = files.listing('Fixture', ROW['id'], '2026-11-25')['documents']
        assert record['act']['total'] == 45 and record['act']['positions'][0]['sheet_row'] == 28
        directory = files._directory('Fixture', ROW['id'])
        assert (directory / (record['sha256']+'.xlsx')).read_bytes() == raw
        assert not list(directory.glob('*.pdf'))


@pytest.mark.parametrize('valid', [True, False])
def test_extended_act_requires_second_amendment_and_period_labels(valid):
    from developaid_contract_act_xlsx import read
    wb = openpyxl.load_workbook(io.BytesIO(book(B28='1.1.')))
    sheet = wb['KC2']
    sheet.insert_rows(19, 2)
    sheet.insert_rows(28)
    sheet['E19'] = 'Дополнительное соглашение'
    sheet['E20'] = 'дата'
    sheet['D23'] = '№ документа'
    sheet['F23'] = 'Отчетный период'
    sheet['F24'] = 'с'
    sheet['G24'] = 'по' if valid else 'неизвестно'
    sheet['C36'] = 'Генеральный Директор '+ROW['contractor']
    data = io.BytesIO()
    wb.save(data)
    if not valid:
        with pytest.raises(ValueError):
            read(data.getvalue(), ROW, 'КС-2.xlsx', '')
        return
    record = read(data.getvalue(), ROW, 'КС-2.xlsx', '')
    position, = record['act']['positions']
    assert position['number'] == '1.1' and position['sheet_row'] == 31


def test_selected_execution_confirms_only_external_work_label(setup):
    owner = dict(ROW, id='b'*64, contractor=ROW['contractor']+' (грунт)')
    entry = dict(family='act_book', filename='акт.xlsx', locations=[dict(role='Экономист', kind='КС-2')])
    row = dict(ROW, _disk_native_owner=owner, _disk_execution_owner=ROW, _disk_operational={'view':'operational'})
    chosen = disk.document_row(entry, row)
    assert chosen == dict(ROW, id=owner['id'])
    assert disk.act_owner(dict(owner, contractor=ROW['contractor']+' (монолит)'), ROW) == chosen
    assert disk.check_document(entry, book(), chosen)['positions'] == 1
    assert disk.document_row(entry, dict(row, _disk_operational=None)) is owner
    assert disk.document_row(dict(entry, locations=[dict(role='Юрист', kind='Договор')]), row) is owner
    for change in [dict(customer='ООО «Иной»'), dict(contractor='ООО «Иной»'),
                   dict(contract='A-13'), dict(contract_date='2026-01-02')]:
        assert disk.act_owner(owner, dict(ROW, **change)) is owner
    for name in ['ООО «Учебный подрядчик (грунт)»', 'ООО «Учебный подрядчик» (филиал)']:
        assert disk.act_owner(dict(owner, contractor=name), ROW)['contractor'] == name
