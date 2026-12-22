import datetime as dt
from test_contract_disk_source_operational import operational, pair, PROJECT, CUT, main, pdf_for, disk, journal

from tests.test_contract_disk_owner_role_layout import native_legal_pdf, native_act_pdf
from tests.test_contract_disk_source import Client, URL, ROW
from tests.test_contract_pdf_intake import CUSTOMER, CONTRACTOR
from tests.test_contract_documents_are_read_from_their_tables import pymupdf, _text, _font
import developaid_contract_disk_weekly as weekly
import developaid_contract_files as files
import developaid_monitor as monitor


def stamped(raw, status='УТВЕРЖДЕНО', extra=''):
    with pymupdf.open(stream=raw, filetype='pdf') as pdf:
        page = pdf.new_page()
        page.insert_font(fontname="cyr", fontfile=_font())
        _text(page, 35, 40, 'ДОКУМЕНТ ПОДПИСАН ЭЛЕКТРОННОЙ ПОДПИСЬЮ')
        for i, line in enumerate(('ОТПРАВЛЕНО', '05.11.26 11:00', status, '06.11.26 12:00')):
            _text(page, 35, 70+i*18, line)
        if extra:
            other = pdf.new_page()
            other.insert_font(fontname="cyr", fontfile=_font())
            _text(other, 35, 40, extra)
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
    # Different signed annex at the same location, followed by a repeat.
    client.files[legal+'Новый.pdf'] = stamped(native_legal_pdf('gpr'))
    assert run(37)[legal+'Новый.pdf'] == 'Загружен'
    run(44)
    assert len(files._all_records(folders)) == 5
    assert len(files._all_records(folders, date.isoformat())) == 3
    client.files.pop(legal+'Новый.pdf')
    run(51)
    assert len(files._all_records(folders)) == 5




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


def test_ambiguous_folder_and_stale_source_do_not_write(monkeypatch, tmp_path):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    candidates = [row, dict(row, id='b'*64)]
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    folder = '/Юрист/Подрядчик Учебный/88-ТСТ/'
    client = Client({folder+'base.pdf': b'baseline'})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(lambda *args: candidates, None))
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker) == {'checked': 1}
    client.files[folder+'agreement.pdf'] = stamped(native_legal_pdf('agreement'))
    assert weekly.run_due(now=start+2*weekly.INTERVAL, **worker) == {'checked': 1}
    assert any('однозначно' in x.get('intake','') for x in weekly.view(project,epoch=epoch)['pending'])
    candidates[:] = [dict(row, _disk_review_reason='Устарел источник цены')]
    client.files[folder+'annex.pdf'] = stamped(native_legal_pdf('rds'))
    assert weekly.run_due(now=start+3*weekly.INTERVAL, **worker) == {'checked': 1}
    assert any(x.get('intake')=='Устарел источник цены' for x in weekly.view(project,epoch=epoch)['pending'])
    assert not client.downloads
    assert not files._all_records(files._folders(project, row['id']))


def test_card_shows_stale_folder_separately():
    from tests.test_monitor_cumulative_controls import CONTRACT, browser_page
    from playwright.sync_api import expect
    with browser_page(390) as (page, _, errors):
        page.locator('#contractsTab').click()
        button = page.locator(f'tr[data-contract-id="{CONTRACT}"] .contract-open')
        button.wait_for()
        row = page.evaluate("""id=>{
            const r=contractById(id);
            r.source_correction={fresh:false,roles:{documents_raw_id:id,execution_raw_id:id}};
            return r;
        }""", CONTRACT)
        def handle(route):
            items = [dict(classification_path=f"/Юрист/{p}/Д-01/{name}", filename=name, sha256=digit*64)
                     for p,name,digit in [(row['contractor'],'ДС.pdf','b'),('Чужой','иной.pdf','c')]]
            route.fulfill(json={'ok':True,'disk_weekly':dict(enabled=True,files=items,last_success_at='2026-01-01')})
        page.route('**/monitor/contracts/disk/weekly', handle)
        button.click()
        review = page.locator('#contractDiskReview')
        expect(review).to_contain_text('ДС.pdf',timeout=8000)
        expect(review).not_to_contain_text('иной.pdf')
        expect(page.locator('#contractDocuments')).not_to_contain_text('ДС.pdf')
        assert not errors


def test_negative_or_conflicting_edo_never_reaches_card(monkeypatch, tmp_path):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    folder = '/Юрист/Подрядчик Учебный/88-ТСТ/'
    client = Client({folder+'base.pdf': b'baseline'})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(lambda *args: [row], None))
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker) == {'checked': 1}
    raw = native_legal_pdf('agreement')
    for index, status in enumerate(['НЕ УТВЕРЖДЕНО', 'НЕУТВЕРЖДЕНО', 'ОТКЛОНЕНО', 'АННУЛИРОВАНО']):
        client.files[folder+str(index)+'.pdf'] = stamped(raw, status)
    client.files[folder+'conflict.pdf'] = stamped(raw, extra='ДОКУМЕНТ АННУЛИРОВАН')
    assert weekly.run_due(now=start+2*weekly.INTERVAL, **worker) == {'checked': 1}
    reasons = [x.get('intake') for x in weekly.view(project, epoch=epoch)['pending'] if x['kind']=='discovered']
    assert len(reasons) == 5 and all('подписи' in reason for reason in reasons)
    assert not files._all_records(files._folders(project, row['id']))


def test_same_pdf_rechecked_once_after_source_confirmation(operational):
    provider = main.core._monitor_contract_disk_rows
    row, = provider(PROJECT, CUT)
    folder = '/Юрист/Учебный исполнитель/SOURCE-B/Приложения/'
    path = folder+'annex.pdf'
    client = Client({folder+'base.pdf': b'baseline'})
    now = dt.datetime.fromisoformat(CUT).replace(tzinfo=dt.timezone.utc).timestamp()
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    weekly.configure(PROJECT, URL, True, '', epoch=epoch, now=now-3*weekly.INTERVAL)
    blocked = True

    def candidates(project, cut):
        if blocked:
            correction = row['source_correction']
            stale = dict(correction, fresh=False, roles=dict(correction['roles'], price_token='old'))
            return [dict(row, source_correction=stale, _disk_review_reason='Устарел источник цены')]
        return provider(project, cut)

    worker = dict(epoch=epoch, client_factory=lambda: client,
                  intake=(candidates, main.core._monitor_contract_disk_document_commit))
    assert weekly.run_due(now=now-2*weekly.INTERVAL, **worker) == {'checked': 1}
    client.files[path] = stamped(pdf_for(disk.native_owner(row), 'Приложение 1'))
    assert weekly.run_due(now=now-weekly.INTERVAL, **worker) == {'checked': 1}
    folders = files._folders(PROJECT, operational['new'])
    assert not client.downloads and not files._all_records(folders)
    assert any(x.get('intake')=='Устарел источник цены' for x in weekly.view(PROJECT,epoch=epoch)['pending'])
    blocked = False
    assert weekly.run_due(now=now, **worker) == {'checked': 1}
    assert client.downloads == [path]
    assert len(files._all_records(folders, CUT)) == 1
    assert not files._all_records(folders, '2026-11-13')
    assert weekly.run_due(now=now+weekly.INTERVAL, **worker) == {'checked': 1}
    assert client.downloads == [path]
    assert len(files._all_records(folders)) == 1


def test_pending_pdf_cannot_follow_reassigned_owner(operational):
    provider = main.core._monitor_contract_disk_rows
    row, = provider(PROJECT, CUT)
    folder = '/Юрист/Учебный исполнитель/SOURCE-B/Приложения/'
    client = Client({folder+'base.pdf': b'baseline'})
    now = dt.datetime.fromisoformat(CUT).replace(tzinfo=dt.timezone.utc).timestamp()
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    weekly.configure(PROJECT, URL, True, '', epoch=epoch, now=now-3*weekly.INTERVAL)
    correction = row['source_correction']
    stale = dict(correction, fresh=False, roles=dict(correction['roles'], documents_raw_id=operational['old']))
    candidates = [dict(row, source_correction=stale, _disk_review_reason='Устарел источник цены')]
    worker = dict(epoch=epoch, client_factory=lambda: client,
                  intake=(lambda *args: candidates, main.core._monitor_contract_disk_document_commit))
    assert weekly.run_due(now=now-2*weekly.INTERVAL, **worker) == {'checked': 1}
    client.files[folder+'new.pdf'] = stamped(pdf_for(disk.native_owner(row), 'Приложение 1'))
    assert weekly.run_due(now=now-weekly.INTERVAL, **worker) == {'checked': 1}
    candidates[:] = [row]
    assert weekly.run_due(now=now, **worker) == {'checked': 1}
    assert any('вручную' in x.get('intake','') for x in weekly.view(PROJECT,epoch=epoch)['pending'])
    assert not client.downloads
    for owner in ('new', 'old'):
        assert not files._all_records(files._folders(PROJECT, operational[owner]))


def test_existing_signed_legal_pdf_opt_in_rechecks_legacy_delta_once(monkeypatch, tmp_path):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    base = '/Юрист/Подрядчик Учебный/88-ТСТ/'
    first, second = base+'ДС.pdf', base+'РДС.pdf'
    client = Client({first: stamped(native_legal_pdf('agreement'))})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(lambda *args: [row], None))
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker) == {'checked': 1}
    client.files[second] = stamped(native_legal_pdf('rds'))
    assert weekly.run_due(now=start+2*weekly.INTERVAL, epoch=epoch, client_factory=lambda: client) == {'checked': 1}
    with weekly._locked(project) as folder:
        bundle = weekly._read(folder, project)
        bundle['state'].pop('intake')
        weekly._write(folder/'connection.json', bundle)
    assert weekly.run_due(now=start+3*weekly.INTERVAL, **worker) == {'checked': 1}
    assert client.downloads == [second]
    old = weekly.view(project, epoch=epoch)
    now = start+4*weekly.INTERVAL
    weekly.configure(project, URL, True, old['config_revision'], epoch=epoch, now=now, include_existing=True)
    assert weekly.run_due(now=now, **worker) == {'checked': 1}
    assert client.downloads == [second, first]
    assert weekly.run_due(now=now+weekly.INTERVAL, **worker) == {'checked': 1}
    assert len(client.downloads) == 2 and len(files._all_records(files._folders(project, row['id']))) == 2


def test_baseline_pdf_enters_reopened_card_once(monkeypatch, tmp_path):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    path = '/Юрист/Подрядчик Учебный/88-ТСТ/ДС.pdf'
    client = Client({path: stamped(native_legal_pdf('agreement'))})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(lambda *args: [row], None))
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker) == {'checked': 1}
    assert not files._all_records(files._folders(project, row['id']))
    cfg = weekly.view(project, epoch=epoch)
    now = start+2*weekly.INTERVAL
    weekly.configure(project, URL, True, cfg['config_revision'], epoch=epoch, now=now, include_existing=True)
    for when in (now, now+weekly.INTERVAL):
        assert weekly.run_due(now=when, **worker) == {'checked': 1}
        cut = dt.datetime.fromtimestamp(when, dt.timezone.utc).date().isoformat()
        doc, = files.listing(project, row['id'], cut)['documents']
        assert doc['sha256'] == disk.hashlib.sha256(client.files[path]).hexdigest()
    assert client.downloads == [path]


def test_weekly_dated_book_and_conflicting_revision(monkeypatch, tmp_path):
    import io
    import openpyxl
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from test_contract_disk_source import ks

    def edition(day, amount):
        workbook = openpyxl.load_workbook(io.BytesIO(ks()))
        sheet = workbook.active
        sheet['E2'], sheet['F2'] = 'Дата среза', day
        sheet['I9'], sheet['O9'] = amount, amount+200
        stream = io.BytesIO()
        workbook.save(stream)
        return stream.getvalue()

    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    raw = edition('2026-03-16', 200)
    book, = ledgers.parse_archive(disk.archive_bytes([('KS.xlsx', raw)]), 'test.zip')['ledgers']
    row = dict(ROW, **{k: book[k] for k in ('contractor', 'customer', 'contract', 'contract_date')})
    monkeypatch.setattr(contracts, 'build', lambda *args, **kw: {'rows': [row]})
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = int(dt.datetime(2026, 3, 2, tzinfo=dt.timezone.utc).timestamp())
    path = '/Сметчик/'+row['contractor']+'/'+row['contract']+'/КС-6а/KS.xlsx'
    client = Client({path: ks()})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(
        main.core._monitor_contract_disk_rows, main.core._monitor_contract_disk_document_commit,
        main.core._monitor_contract_disk_book_commit))
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)

    def run(n):
        assert weekly.run_due(now=start+n*weekly.INTERVAL, **worker) == {'checked': 1}
        return [v.get('intake') for v in weekly.view(project, epoch=epoch)['pending'] if v['current']]

    run(1)
    client.files[path] = raw
    assert run(2) == ['Загружен']
    saved, = ledgers.list_snapshots(project)
    assert saved['taken_at'] == '2026-03-16'
    assert ledgers.read_snapshot(project, saved['snapshot_id'])['ledgers'][0]['file_sha256'] == book['file_sha256']
    run(3)
    client.files[path] = edition('2026-03-30', 190)
    assert 'расходится' in run(4)[0]
    assert ledgers.list_snapshots(project) == [saved]
    client.files[path] = edition('2026-03-16', 200)
    run(5)
    client.files[path] = edition('2026-05-01', 210)
    assert 'дат' in run(6)[0]
    client.files[path] = ks()
    assert 'дат' in run(7)[0]
    assert ledgers.list_snapshots(project) == [saved]


def test_unchanged_baseline_ks6_admitted_once_on_explicit_existing_opt_in(monkeypatch, tmp_path):
    import io
    import openpyxl
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from test_contract_disk_source import ks

    workbook = openpyxl.load_workbook(io.BytesIO(ks()))
    workbook.active['E2'], workbook.active['F2'] = 'Дата среза', '2026-03-15'
    stream = io.BytesIO()
    workbook.save(stream)
    raw = stream.getvalue()
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    book, = ledgers.parse_archive(disk.archive_bytes([('KS.xlsx', raw)]), 'test.zip')['ledgers']
    row = dict(ROW, **{k: book[k] for k in ('contractor', 'customer', 'contract', 'contract_date')})
    native_build = contracts.build
    monkeypatch.setattr(contracts, 'build', lambda *args, **kw: {'rows': [row]})
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = int(dt.datetime(2026, 3, 2, tzinfo=dt.timezone.utc).timestamp())
    path = '/Сметчик/'+row['contractor']+'/'+row['contract']+'/КС-6а/KS.xlsx'
    client = Client({path: raw})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(
        main.core._monitor_contract_disk_rows, main.core._monitor_contract_disk_document_commit,
        main.core._monitor_contract_disk_book_commit))
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker) == {'checked': 1}
    assert not ledgers.list_snapshots(project)
    old = weekly.view(project, epoch=epoch)
    now = start+2*weekly.INTERVAL
    weekly.configure(project, URL, True, old['config_revision'], epoch=epoch, now=now, include_existing=True)
    assert weekly.run_due(now=now, **worker) == {'checked': 1}
    saved, = ledgers.list_snapshots(project)
    assert saved['taken_at'] == '2026-03-16'
    assert saved['fact_date'] == '2026-03-15'
    assert ledgers.latest_snapshot(project, '2026-03-15') is None
    snapshot = ledgers.latest_snapshot(project, '2026-03-16')
    assert snapshot['fact_date'] == '2026-03-15'
    items, _, notes, _ = contracts._qualify(snapshot, '2026-03-16')
    assert not notes and items[0]['source_date'] == '2026-03-15'
    assert weekly.run_due(now=now+weekly.INTERVAL, **worker) == {'checked': 1}
    assert ledgers.list_snapshots(project) == [saved]
    assert client.downloads == [path]

    before = native_build(project, '2026-03-15', include_history=False)
    current = native_build(project, '2026-03-16', include_history=False)
    assert not before['rows']
    assert current['rows'][0]['source_date'] == '2026-03-15'
