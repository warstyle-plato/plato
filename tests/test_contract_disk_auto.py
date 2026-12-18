import datetime as dt
from test_contract_disk_source_operational import operational, pair, PROJECT, CUT, main, pdf_for, disk, journal

from tests.test_contract_disk_owner_role_layout import native_legal_pdf, native_act_pdf
from tests.test_contract_disk_source import Client, URL, ROW
from tests.test_contract_pdf_intake import CUSTOMER, CONTRACTOR
from tests.test_contract_documents_are_read_from_their_tables import pymupdf, _text, _font
import developaid_contract_disk_weekly as weekly
import developaid_contract_files as files
import developaid_monitor as monitor


def stamped(raw):
    with pymupdf.open(stream=raw, filetype='pdf') as pdf:
        page = pdf.new_page()
        page.insert_font(fontname="cyr", fontfile=_font())
        _text(page, 35, 40, 'ДОКУМЕНТ ПОДПИСАН ЭЛЕКТРОННОЙ ПОДПИСЬЮ')
        _text(page, 35, 70, 'ОТПРАВЛЕНО 05.11.26 11:00 УТВЕРЖДЕНО 06.11.26 12:00')
        return pdf.tobytes()


def test_scheduled_changes(monkeypatch, tmp_path):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    legal = '/Юрист/Подрядчик Учебный/88-ТСТ/'
    act = '/Сметчик/Подрядчик Учебный/88-ТСТ/КС-2/акт.pdf'
    client = Client({legal+'старый.pdf': b'baseline', act.replace('акт.pdf','старый.pdf'): b'baseline2'})

    def run(day):
        result = weekly.run_due(epoch=epoch, now=start+day*86400, client_factory=lambda: client,
                                intake=(lambda *args: [row], None))
        assert result == {'checked': 1}, result
        return {x['path']: x.get('intake') for x in weekly.view(project, epoch=epoch)['pending'] if x['current']}

    assert not any(run(7).values())
    assert not client.downloads
    client.files.update({legal+'ДС.pdf': stamped(native_legal_pdf('agreement')),
                         legal+'Приложения/РДС.pdf': stamped(native_legal_pdf('rds')),
                         act: stamped(native_act_pdf())})
    result = run(14)
    assert list(result.values()).count('Загружен') == 3, result
    folders = files._folders(project, row['id'])
    date = dt.datetime.fromtimestamp(start+14*86400, dt.timezone.utc).date()
    assert len(files._all_records(folders, date.isoformat())) == 3
    assert not files._all_records(folders, (date-dt.timedelta(days=1)).isoformat())
    run(21)
    assert len(client.downloads) == 3
    client.files[legal+'ДС.pdf'] = native_legal_pdf('agreement')
    monkeypatch.setattr(weekly.time, 'time', lambda: start+22*86400)
    weekly.request_check(project, URL)
    assert 'подписи' in run(22)[legal+'ДС.pdf']
    assert len(files._all_records(folders)) == 3
    # A failed download must remain due without a new SHA or manual refresh.
    client.files[legal+'Новый.pdf'] = stamped(native_legal_pdf('contract'))
    download = client.download
    def unavailable(*args):
        raise OSError('offline')
    monkeypatch.setattr(client, 'download', unavailable)
    assert 'Повтор' in run(29)[legal+'Новый.pdf']
    assert len(files._all_records(folders)) == 3
    monkeypatch.setattr(client, 'download', download)
    assert run(30)[legal+'Новый.pdf'] == 'Загружен'
    assert len(files._all_records(folders)) == 4
    client.files.pop(legal+'Новый.pdf')
    run(37)
    assert len(files._all_records(folders)) == 4




def test_native_worker_uses_selected_owner_and_keeps_previous_cut(operational):
    provider = main.core._monitor_contract_disk_rows
    row, = provider(PROJECT, CUT)
    path = '/Юрист/Учебный исполнитель/SOURCE-B/Приложения/'
    client = Client({path+'старый.pdf': b'baseline'})
    now = dt.datetime.fromisoformat(CUT).replace(tzinfo=dt.timezone.utc).timestamp()
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    weekly.configure(PROJECT, URL, True, '', epoch=epoch, now=now-2*weekly.INTERVAL)
    worker = dict(epoch=epoch, client_factory=lambda: client,
                  intake=(provider, main.core._monitor_contract_disk_document_commit))
    assert weekly.run_due(now=now-weekly.INTERVAL, **worker) == {'checked': 1}
    head = journal.load(PROJECT)['head']
    for i in range(2):
        client.files[path+str(i)+'.pdf'] = stamped(pdf_for(disk.native_owner(row), f'Приложение {i}'))
    assert weekly.run_due(now=now, **worker) == {'checked': 1}
    events = weekly.view(PROJECT, epoch=epoch)['pending']
    assert [x.get('intake') for x in events if x['kind']=='discovered'] == ['Загружен']*2, [x.get('intake') for x in events]
    assert journal.load(PROJECT)['head'] == head
    folders = files._folders(PROJECT, operational['new'])
    assert len(files._all_records(folders, CUT)) == 2
    assert not files._all_records(folders, '2026-11-13')
    assert not files._all_records(files._folders(PROJECT, operational['old']))
