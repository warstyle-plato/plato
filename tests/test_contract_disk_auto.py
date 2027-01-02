import pytest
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
    assert weekly.view(project, epoch=epoch)['include_existing'] is False
    assert client.downloads == []
    client.files[path] = raw
    # A previously configured folder still auto-processes later changes
    # without granting permission to import its initial inventory.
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
    # A future date does not postpone an otherwise conflicting revision.
    # Validate its history before choosing the date-only retry.
    reason, = run(6)
    assert 'расходится' in reason and 'Отложено' not in reason
    assert ledgers.list_snapshots(project) == [saved]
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
    # No download or intake at baseline, even before the later explicit opt-in.
    assert client.downloads == []
    old = weekly.view(project, epoch=epoch)
    assert old['include_existing'] is False
    baseline, = old['pending']
    assert baseline['kind'] == 'baseline' and not baseline.get('intake')
    now = start+2*weekly.INTERVAL
    enabled = weekly.configure(project, URL, True, old['config_revision'], epoch=epoch, now=now, include_existing=True)
    assert enabled['include_existing'] is True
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


def test_dated_native_archive_admission_guards_and_source_events(monkeypatch, tmp_path):
    """Use the native archive writer, existing namespace, real ZIP/XLSX and journal."""
    import fcntl
    import io
    import openpyxl
    import pytest
    import developaid_monitor_ledgers as ledgers
    import developaid_reports_cache_events as events
    from test_contract_disk_source import ks

    project = 'Dated fixture'
    other = 'Other dated fixture'
    admission, fact = '2026-03-16', '2026-03-15'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    native = monitor._project_dir(project)
    monitor._project_dir(other)
    root = native/'cumulative'
    workbook = openpyxl.load_workbook(io.BytesIO(ks()))
    workbook.active['E2'], workbook.active['F2'] = 'Дата среза', fact
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    raw = stream.getvalue()
    archive = disk.archive_bytes([('KS.xlsx', raw)])
    multiple = disk.archive_bytes([('KS.xlsx', raw), ('KS2.xlsx', raw)])
    def policy(name=project):
        return {'archive_revision': ledgers.snapshot_inventory(name)['revision']}

    # The production disk intake wraps the native commit in an event scope;
    # imitate that scope and preserve the outer identity/namespace lock.
    @events.after_source_write(project_position=0, project_keyword='project', success=lambda _: False)
    def admit(project, value, day, proof, *, fact_date=fact):
        with journal.locked(project):
            return ledgers.store_archive(project, value, day, 'dated.zip',
                                         source_policy=proof, fact_date=fact_date)

    seen = []
    def on_commit(name):
        for lock in (root/'.lock', native/'.contract_identity.lock'):
            with lock.open('a+b') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle, fcntl.LOCK_UN)
        seen.append(name)

    events.install(on_commit)
    try:
        # Fact dating is not an alternate manual upload route, a malformed
        # date, a future fact, a multi-book batch or a foreign/stale CAS.
        original = policy()
        with pytest.raises(ledgers.LedgerConflict, match='Дата факта'):
            ledgers.store_archive(project, archive, admission, fact_date=fact)
        with pytest.raises(ledgers.LedgerConflict, match='Дата факта'):
            admit(project, archive, admission, original, fact_date='2026-03-17')
        with pytest.raises(ledgers.LedgerProblem):
            admit(project, archive, admission, original, fact_date='2026-02-31')
        # The parser may reject identical physical books before date checks;
        # either way there must be no archive and no event.
        with pytest.raises(ledgers.LedgerProblem):
            admit(project, multiple, admission, original)
        with pytest.raises(ledgers.LedgerConflict, match='Состав снимков изменился'):
            admit(project, archive, admission, policy(other))
        assert not ledgers.list_snapshots(project)
        assert not list(root.glob('*.json')) and not list(root.glob('*.zip')) and seen == []

        accepted = admit(project, archive, admission, original)
        assert accepted['duplicate'] is False
        assert accepted['taken_at'] == admission and accepted['fact_date'] == fact
        assert seen == [project]
        snapshot, = ledgers.list_snapshots(project)
        assert snapshot['taken_at'] == admission and snapshot['fact_date'] == fact
        assert ledgers.latest_snapshot(project, fact) is None
        stored = ledgers.latest_snapshot(project, admission)
        assert stored['fact_date'] == fact
        assert stored['snapshot_id'] == snapshot['snapshot_id']
        assert stored['ledgers'][0]['file_sha256'] == disk.hashlib.sha256(raw).hexdigest()
        manifest = root/(stored['snapshot_id']+'.json')
        source = root/(stored['snapshot_id']+'.zip')
        saved = (manifest.read_bytes(), source.read_bytes())

        seen.clear()
        duplicate = ledgers.store_archive(project, archive, admission, 'renamed.zip')
        assert duplicate['duplicate'] and duplicate['fact_date'] == fact
        assert seen == []
        with pytest.raises(ledgers.LedgerConflict, match='Состав снимков изменился'):
            admit(project, archive, '2026-03-17', original)
        with pytest.raises(ledgers.LedgerConflict, match='уже сохранена'):
            admit(project, archive, '2026-03-17', policy())
        assert seen == [] and (manifest.read_bytes(), source.read_bytes()) == saved

        ledgers.change_snapshot_activity(project, stored['snapshot_id'], policy()['archive_revision'])
        assert ledgers.list_snapshots(project) == []
        assert ledgers.snapshot_inventory(project)['snapshots'][0]['removed'] is True
        seen.clear()
        with pytest.raises(ledgers.LedgerConflict, match='уже сохранена'):
            admit(project, archive, '2026-03-18', policy())
        assert not ledgers.list_snapshots(project)
        assert seen == [] and (manifest.read_bytes(), source.read_bytes()) == saved
    finally:
        events.install(None)


def test_auto_batches_distinct_contracts_and_retains_per_book_fact_days(monkeypatch, tmp_path):
    import io
    import openpyxl
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from test_contract_disk_source import ks

    def edition(number, day):
        workbook = openpyxl.load_workbook(io.BytesIO(ks(number=number)))
        workbook.active['E2'], workbook.active['F2'] = 'Дата среза', day
        stream = io.BytesIO()
        workbook.save(stream); workbook.close()
        return stream.getvalue()

    project = 'Batch dated fixture'
    cut = '2026-03-16'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    historical = ledgers.store_archive(project, disk.archive_bytes([('old.xlsx', ks(number='OLD-1'))]),
                                      '2026-03-10')
    before = contracts.build(project, '2026-03-15', include_history=False)
    raw = {'A-12': edition('A-12', '2026-03-14'), 'B-22': edition('B-22', '2026-03-15')}
    rows, sources = [], {}
    for i, (number, data) in enumerate(raw.items()):
        book, = ledgers.parse_archive(disk.archive_bytes([('KS.xlsx', data)]), 'test.zip')['ledgers']
        row = dict(ROW, **{k: book[k] for k in ('contractor','customer','contract','contract_date')})
        row['id'] = ('a' if not i else 'b')*64
        rows.append(row)
        sources['/Сметчик/'+row['contractor']+'/'+number+'/КС-6а/KS.xlsx'] = data
    native_build = contracts.build
    monkeypatch.setattr(contracts, 'build', lambda *args, **kw: {'rows': rows})
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    now = int(dt.datetime.fromisoformat(cut).replace(tzinfo=dt.timezone.utc).timestamp())
    client = Client(sources)
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(
        main.core._monitor_contract_disk_rows, main.core._monitor_contract_disk_document_commit,
        main.core._monitor_contract_disk_book_commit))
    weekly.configure(project, URL, True, '', epoch=epoch, now=now, include_existing=True)
    assert weekly.run_due(now=now, **worker) == {'checked':1}
    saved = ledgers.list_snapshots(project)
    assert len(saved) == 2 and saved[0]['taken_at'] == cut
    dates = {disk.hashlib.sha256(raw['A-12']).hexdigest():'2026-03-14',
             disk.hashlib.sha256(raw['B-22']).hexdigest():'2026-03-15'}
    assert saved[0]['fact_dates'] == dates
    current = native_build(project, cut, include_history=False)
    assert current['source_date_range'] == ['2026-03-14', '2026-03-15']
    assert {r['contract']:r['source_date'] for r in current['rows']} == {
        'A-12':'2026-03-14','B-22':'2026-03-15','OLD-1':'2026-03-10'}
    assert native_build(project, '2026-03-15', include_history=False) == before
    assert {r['intake'] for r in weekly.view(project, epoch=epoch)['pending'] if r['current']} == {'Загружен'}
    assert weekly.run_due(now=now+weekly.INTERVAL, **worker) == {'checked':1}
    assert ledgers.list_snapshots(project) == saved
    assert sorted(client.downloads) == sorted(sources)


@pytest.mark.parametrize("change_family", [False, True])
def test_same_day_archive_defers_books_without_losing_unchanged_sources(monkeypatch, tmp_path, change_family):
    import io
    import openpyxl
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from test_contract_disk_source import ks

    project = 'Deferred dated fixture'
    cut = '2026-03-16'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    existing = ledgers.store_archive(project, disk.archive_bytes([('old.xlsx', ks(number='OLD-1'))]), cut)
    old = ledgers.latest_snapshot(project, cut)
    root = ledgers._root(project)
    manifest = root/(old['snapshot_id']+'.json')
    original = manifest.read_bytes()
    workbook = openpyxl.load_workbook(io.BytesIO(ks()))
    workbook.active['E2'], workbook.active['F2'] = 'Дата среза', '2026-03-15'
    stream = io.BytesIO(); workbook.save(stream); workbook.close()
    raw = stream.getvalue()
    book, = ledgers.parse_archive(disk.archive_bytes([('KS.xlsx',raw)]), 'test.zip')['ledgers']
    row = dict(ROW, **{k:book[k] for k in ('contractor','customer','contract','contract_date')})
    monkeypatch.setattr(contracts, 'build', lambda *args, **kw: {'rows':[row]})
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    now = int(dt.datetime.fromisoformat(cut).replace(tzinfo=dt.timezone.utc).timestamp())
    path = '/Сметчик/'+row['contractor']+'/'+row['contract']+'/КС-6а/KS.xlsx'
    client = Client({path:raw})
    worker = dict(epoch=epoch, client_factory=lambda:client, intake=(
        main.core._monitor_contract_disk_rows, main.core._monitor_contract_disk_document_commit,
        main.core._monitor_contract_disk_book_commit))
    weekly.configure(project, URL, True, '', epoch=epoch, now=now, include_existing=True)
    assert weekly.run_due(now=now, **worker) == {'checked':1}
    assert len(ledgers.list_snapshots(project)) == 1
    view = weekly.view(project, epoch=epoch)
    assert 'Отложено' in view['pending'][0]['intake']
    assert view['next_check_at'][:10] == '2026-03-17'
    assert weekly.run_due(now=now+3600, **worker) == {'checked':0}
    if change_family:
        row['document_source_ids'] = ['b'*64]
    assert weekly.run_due(now=now+86400, **worker) == {'checked':1}
    if change_family:
        assert len(ledgers.list_snapshots(project)) == 1
        pending = weekly.view(project, epoch=epoch)['pending'][0]['intake']
        assert 'Изменился договор' in pending
        assert manifest.read_bytes() == original
        assert weekly.run_due(now=now+86400+weekly.INTERVAL, **worker) == {'checked':1}
        assert len(ledgers.list_snapshots(project)) == 1
        return
    saved = ledgers.list_snapshots(project)
    assert len(saved)==2 and saved[0]['taken_at']=='2026-03-17' and saved[0]['fact_date']=='2026-03-15'
    assert manifest.read_bytes()==original and ledgers.latest_snapshot(project, cut)['snapshot_id']==old['snapshot_id']
    assert client.downloads==[path]
    assert weekly.run_due(now=now+86400+weekly.INTERVAL, **worker)=={'checked':1}
    assert ledgers.list_snapshots(project)==saved and client.downloads==[path]


def test_batch_competing_revisions_do_not_block_other_contract(monkeypatch, tmp_path):
    import io
    import openpyxl
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    from test_contract_disk_source import ks

    project = 'Batch competing fixture'
    cut='2026-03-16'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    def edition(number, day):
        wb=openpyxl.load_workbook(io.BytesIO(ks(number=number)))
        wb.active['E2'],wb.active['F2']='Дата среза',day
        out=io.BytesIO();wb.save(out);wb.close();return out.getvalue()
    sources={}
    rows=[]
    for i, number in enumerate(('A-12','B-22')):
        raw=edition(number,'2026-03-15')
        book,=ledgers.parse_archive(disk.archive_bytes([('KS.xlsx',raw)]), 'test.zip')['ledgers']
        row=dict(ROW, **{k:book[k] for k in ('contractor','customer','contract','contract_date')})
        row['id']=('a' if i==0 else 'b')*64
        rows.append(row)
        prefix='/Сметчик/'+row['contractor']+'/'+row['contract']+'/КС-6а/'
        sources[prefix+'KS.xlsx']=raw
        if i==0:
            sources[prefix+'Alternative.xlsx']=edition(number,'2026-03-14')
    monkeypatch.setattr(contracts, 'build', lambda *args, **kw:{'rows':rows})
    epoch=lambda binding:weekly.authorization_epoch('fixture',binding)
    now=int(dt.datetime.fromisoformat(cut).replace(tzinfo=dt.timezone.utc).timestamp())
    client=Client(sources)
    worker=dict(epoch=epoch,client_factory=lambda:client,intake=(
        main.core._monitor_contract_disk_rows,main.core._monitor_contract_disk_document_commit,
        main.core._monitor_contract_disk_book_commit))
    weekly.configure(project,URL,True,'',epoch=epoch,now=now,include_existing=True)
    assert weekly.run_due(now=now,**worker)=={'checked':1}
    snapshot=ledgers.latest_snapshot(project,cut)
    assert [r['contract'] for r in snapshot['ledgers']]==['B-22']
    outcomes=[r.get('intake') for r in weekly.view(project,epoch=epoch)['pending'] if r['current']]
    assert outcomes.count('Загружен')==1 and sum('несколько редакций' in r.casefold() for r in outcomes)==2


def test_batch_capacity_overflow_is_resumed_once_next_day(monkeypatch, tmp_path):
    import io
    import openpyxl
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    import developaid_contract_disk_auto as auto
    from test_contract_disk_source import ks

    monkeypatch.setattr(auto, 'AUTO_ARCHIVE_MAX_BOOKS', 2)
    project='Batch capacity fixture';cut='2026-03-16'
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    monitor._project_dir(project)
    sources={};rows=[]
    for i, number in enumerate(('A-12','B-22','C-33')):
        wb=openpyxl.load_workbook(io.BytesIO(ks(number=number)))
        wb.active['E2'],wb.active['F2']='Дата среза','2026-03-15'
        out=io.BytesIO();wb.save(out);wb.close();raw=out.getvalue()
        book,=ledgers.parse_archive(disk.archive_bytes([('KS.xlsx',raw)]), 'test.zip')['ledgers']
        row=dict(ROW, **{k:book[k] for k in ('contractor','customer','contract','contract_date')})
        row['id']='abc'[i]*64;rows.append(row)
        sources['/Сметчик/'+row['contractor']+'/'+row['contract']+'/КС-6а/KS.xlsx']=raw
    monkeypatch.setattr(contracts,'build',lambda *args,**kw:{'rows':rows})
    epoch=lambda binding:weekly.authorization_epoch('fixture',binding)
    now=int(dt.datetime.fromisoformat(cut).replace(tzinfo=dt.timezone.utc).timestamp())
    client=Client(sources)
    worker=dict(epoch=epoch,client_factory=lambda:client,intake=(
        main.core._monitor_contract_disk_rows, main.core._monitor_contract_disk_document_commit,
        main.core._monitor_contract_disk_book_commit))
    weekly.configure(project,URL,True,'',epoch=epoch,now=now,include_existing=True)
    assert weekly.run_due(now=now,**worker)=={'checked':1}
    first=ledgers.latest_snapshot(project,cut)
    assert len(first['ledgers'])==2
    outcomes=[r.get('intake') for r in weekly.view(project,epoch=epoch)['pending'] if r['current']]
    assert outcomes.count('Загружен')==2 and sum('Отложено' in r for r in outcomes)==1
    assert weekly.run_due(now=now+86400,**worker)=={'checked':1}
    second=ledgers.latest_snapshot(project,'2026-03-17')
    assert len(second['ledgers'])==1 and second['fact_date']=='2026-03-15'
    assert {r['contract'] for r in first['ledgers']+second['ledgers']}=={'A-12','B-22','C-33'}
    assert ledgers.latest_snapshot(project,cut)['snapshot_id']==first['snapshot_id']
    assert sorted(client.downloads)==sorted(sources)
    assert weekly.run_due(now=now+86400+weekly.INTERVAL,**worker)=={'checked':1}
    assert len(ledgers.list_snapshots(project))==2 and sorted(client.downloads)==sorted(sources)


def test_native_batch_date_map_must_match_exact_verified_originals(monkeypatch, tmp_path):
    import pytest
    import developaid_monitor_ledgers as ledgers
    import developaid_reports_cache_events as events
    from test_contract_disk_source import ks

    project='Batch date proof fixture';cut='2026-03-16'
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    monitor._project_dir(project)
    a,b=ks(number='A-12'),ks(number='B-22')
    archive=disk.archive_bytes([('A.xlsx',a),('B.xlsx',b)])
    sha_a,sha_b=disk.hashlib.sha256(a).hexdigest(),disk.hashlib.sha256(b).hexdigest()
    proof={'archive_revision':ledgers.snapshot_inventory(project)['revision']}
    dates={sha_a:'2026-03-14',sha_b:'2026-03-15'}
    seen=[];events.install(seen.append)
    try:
        cases=[{sha_a:'2026-03-14'}, {**dates,'c'*64:'2026-03-15'},
               {**dates,sha_a:'2026-03-17'}, {**dates,sha_b:'2026-02-31'}]
        for wrong in cases:
            with journal.locked(project):
                with pytest.raises(ledgers.LedgerProblem):
                    ledgers.store_archive(project,archive,cut,'batch.zip',source_policy=proof,fact_dates=wrong)
        with pytest.raises(ledgers.LedgerProblem):
            ledgers.store_archive(project,archive,cut,'batch.zip',fact_dates=dates)
        assert not ledgers.list_snapshots(project) and seen==[]
    finally:
        events.install(None)


def test_deferred_book_binding_keeps_owner_roles_and_excludes_renewed_price_guard():
    import copy
    from developaid_contract_disk_auto import _deferred_book_binding as binding
    entry = dict(sha256='c'*64, contract_id='a'*64, identity='same', source_family=['a','b'],
                 native_context=dict(logical_contract_id='logical', contract_id='a', correction_id='decision',
                     member_ids=['a','b'], correction_guard='old',
                     roles=dict(documents_raw_id='a',price_raw_id='b',execution_raw_id='b',price_token='old')))
    renewed=copy.deepcopy(entry)
    renewed['source_family'].reverse()
    renewed['native_context']['member_ids'].reverse()
    renewed['native_context']['roles']['price_token']='new'
    renewed['native_context']['correction_guard']='new'
    assert binding(entry)==binding(renewed)
    renewed['native_context']['roles']['execution_raw_id']='c'
    assert binding(entry)!=binding(renewed)
    renewed=copy.deepcopy(entry)
    renewed['source_family'].append('c')
    assert binding(entry)!=binding(renewed)


@pytest.mark.parametrize(('fact_day','change_family'), [('2026-12-24',False), ('2026-12-24',True), ('2026-12-26',False), ('2026-12-24','draft')])
def test_otherwise_clean_future_local_day_retries_on_utc_boundary(monkeypatch,tmp_path,fact_day,change_family):
    import io
    import openpyxl
    from test_contract_disk_source import ks
    import developaid_monitor_ledgers as ledgers
    import developaid_monitor_contracts as contracts
    project='UTC boundary fixture'
    monkeypatch.setattr(monitor,'_SNAPSHOT_DIR',tmp_path/'monitor')
    monitor._project_dir(project)
    ledgers.store_archive(project,disk.archive_bytes([('old.xlsx',ks(number='OLD-1'))]),'2026-03-10')
    old=ledgers.latest_snapshot(project,'2026-12-23')
    manifest=ledgers._root(project)/(old['snapshot_id']+'.json'); original=manifest.read_bytes()
    workbook=openpyxl.load_workbook(io.BytesIO(ks()))
    workbook.active['E2'],workbook.active['F2']='Дата среза',fact_day
    if change_family=='draft':
        workbook.active['G2']='Черновик'
    stream=io.BytesIO(); workbook.save(stream);workbook.close()
    raw=stream.getvalue(); book,=ledgers.parse_archive(disk.archive_bytes([('KS.xlsx',raw)]),'test.zip')['ledgers']
    row=dict(ROW,**{k:book[k] for k in ('contractor','customer','contract','contract_date')})
    monkeypatch.setattr(contracts,'build',lambda *args,**kw:{'rows':[row]})
    epoch=lambda binding:weekly.authorization_epoch('fixture',binding)
    initial=int(dt.datetime(2026,12,23,22,30,tzinfo=dt.timezone.utc).timestamp())
    threshold=int(dt.datetime.fromisoformat(fact_day).replace(tzinfo=dt.timezone.utc).timestamp())
    path='/Сметчик/'+row['contractor']+'/'+row['contract']+'/КС-6а/KS.xlsx'
    client=Client({path:raw})
    worker=dict(epoch=epoch,client_factory=lambda:client,intake=(main.core._monitor_contract_disk_rows,main.core._monitor_contract_disk_document_commit,main.core._monitor_contract_disk_book_commit))
    weekly.configure(project,URL,True,'',epoch=epoch,now=initial,include_existing=True)
    assert weekly.run_due(now=initial,**worker)=={'checked':1}
    assert len(ledgers.list_snapshots(project))==1
    view=weekly.view(project,epoch=epoch)
    if change_family=='draft':
        assert 'неподтверждённой редакции' in view['pending'][0]['intake']
        assert weekly.run_due(now=threshold,**worker)=={'checked':0}
        assert len(ledgers.list_snapshots(project))==1 and manifest.read_bytes()==original
        return
    assert 'Отложено' in view['pending'][0]['intake']
    assert view['next_check_at']==fact_day+'T00:00:00+00:00'
    assert weekly.run_due(now=threshold-1,**worker)=={'checked':0}
    # A user-requested rescan must not bypass the same date gate.
    monkeypatch.setattr(weekly.time,'time',lambda:threshold-1)
    weekly.request_check(project,URL)
    assert weekly.run_due(now=threshold-1,**worker)=={'checked':1}
    assert len(ledgers.list_snapshots(project))==1
    assert weekly.view(project,epoch=epoch)['next_check_at']==fact_day+'T00:00:00+00:00'
    # Changed source family must fail closed even after the date becomes eligible.
    if change_family:
        row['document_source_ids']=['b'*64]
    assert weekly.run_due(now=threshold,**worker)=={'checked':1}
    saved=ledgers.list_snapshots(project)
    if change_family:
        assert len(saved)==1 and 'Изменился договор' in weekly.view(project,epoch=epoch)['pending'][0]['intake']
        assert manifest.read_bytes()==original and client.downloads==[path]
        assert weekly.run_due(now=threshold+weekly.INTERVAL,**worker)=={'checked':1}
        assert ledgers.list_snapshots(project)==saved
        return
    assert len(saved)==2
    assert saved[0]['taken_at']==fact_day
    snapshot=ledgers.read_snapshot(project,saved[0]['snapshot_id'])
    statement,=snapshot['ledgers']
    assert ledgers.statement_fact_date(snapshot,statement)==fact_day
    assert statement['file_sha256']==disk.hashlib.sha256(raw).hexdigest()
    assert manifest.read_bytes()==original and ledgers.latest_snapshot(project,'2026-12-23')['snapshot_id']==old['snapshot_id']
    assert weekly.run_due(now=threshold+weekly.INTERVAL,**worker)=={'checked':1}
    assert ledgers.list_snapshots(project)==saved and client.downloads==[path]


@pytest.mark.parametrize('legacy', [True, False])
def test_weekly_act_recovery_preserves_scope_and_card(monkeypatch, tmp_path, legacy):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    path = '/Сметчик/Подрядчик Учебный/88-ТСТ/КС-2/акт.pdf'
    raw = stamped(native_act_pdf())
    client = Client({path.replace('акт.pdf','старый.pdf'): b'-'} if legacy else {path: raw})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(lambda *args: [row], None))
    weekly.configure(project, URL, True, '', epoch=epoch, now=start)
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker) == {'checked': 1}
    if legacy:
        client.files[path] = raw
        assert weekly.run_due(now=start+2*weekly.INTERVAL, epoch=epoch, client_factory=lambda: client) == {'checked': 1}
        with weekly._locked(project) as folder:
            bundle = weekly._read(folder, project)
            bundle['state'].pop('intake')
            weekly._write(folder/'connection.json', bundle)
    else:
        cfg = weekly.view(project, epoch=epoch)
        assert 'Только опись' in cfg['pending'][0]['intake_notice']
        cfg = weekly.configure(project, URL, True, cfg['config_revision'], epoch=epoch,
                               now=start+2*weekly.INTERVAL, include_existing=True)
        assert weekly.run_due(now=start+2*weekly.INTERVAL, **worker) == {'checked': 1}
        assert not client.downloads
        weekly.configure(project, URL, True, cfg['config_revision'], epoch=epoch,
                         now=start+3*weekly.INTERVAL, include_existing=True, include_acts=True)
    for n in (3, 4):
        assert weekly.run_due(now=start+n*weekly.INTERVAL, **worker) == {'checked': 1}
        event, = [x for x in weekly.view(project, epoch=epoch)['pending'] if x['path'] == path]
        assert event['intake'] == 'Загружен'
        doc, = files._all_records(files._folders(project, row['id']))
        assert event['sha256'] == doc['sha256'] == disk.hashlib.sha256(raw).hexdigest()
    assert client.downloads == [path]


def test_old_manual_date_result_retries_only_exact_current_change():
    import copy
    path = '/Экономист/Учебный/А-01/КС-6а/Книга.xlsx'
    config = dict(source=URL, source_generation='b'*32)
    item = dict(path=path, classification_path=path, sha256='a'*64)
    manifest = dict(config, coverage_key='c'*64, files=[item])
    bundle = dict(config=config, state=weekly._new_state())
    weekly._merge(bundle, dict(manifest, files=[]), manifest, 1800000000)
    manual = 'Укажите дату снимка при ручной проверке ведомости.'
    bundle['state']['intake'][path]['result'] = manual
    for field in ('source', 'classification_path', 'sha256', 'coverage_key'):
        changed = copy.deepcopy(bundle)
        next(iter(changed['state']['pending'].values()))[field] = 'd'*64
        weekly._merge(changed, manifest, manifest, 1800000001)
        assert changed['state']['intake'][path]['result'] == manual
    weekly._merge(bundle, manifest, manifest, 1800000001)
    assert bundle['state']['intake'][path]['result'] == ''
    bundle['state']['intake'][path]['result'] = manual
    weekly._merge(bundle, manifest, manifest, 1800000002)
    assert bundle['state']['intake'][path]['result'] == manual


def test_ocr_failure_leaves_owner_due_and_other_contract_can_finish(monkeypatch, tmp_path):
    from pdf_ocr import BoundExceeded
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    other = dict(row, id='b'*64, contract='89-ТСТ')
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    path = '/Юрист/Подрядчик Учебный/88-ТСТ/ДС.pdf'
    scan = path.replace('88-', '89-')
    client = Client({path: stamped(native_legal_pdf('agreement')), scan: b'bad scan'})
    worker = dict(epoch=epoch, client_factory=lambda: client, intake=(lambda *args: [row, other], None))
    original = disk.check_document

    def check(entry, raw, *args):
        if raw == b'bad scan':
            raise BoundExceeded()
        return original(entry, raw, *args)

    monkeypatch.setattr(disk, 'check_document', check)
    weekly.configure(project, URL, True, '', epoch=epoch, now=start, include_existing=True)
    for when in (start, start+weekly.RETRY):
        assert weekly.run_due(now=when, **worker) == {'checked': 1}
        results = {e['path']: e.get('intake') for e in weekly.view(project, epoch=epoch)['pending']}
        assert results[path] == 'Загружен' and 'Повтор' in results[scan]
        assert len(files._all_records(files._folders(project, row['id']))) == 1
        assert not files._all_records(files._folders(project, other['id']))
    assert client.downloads.count(scan) == 2


@pytest.mark.parametrize('keep_grant,keep_event,expected', [(False, True, 0), (True, True, 1), (True, False, 0)])
def test_unfinished_legacy_inventory_requires_provenance(monkeypatch, tmp_path, keep_grant, keep_event, expected):
    project = 'Fixture'
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    monitor._project_dir(project)
    row = dict(ROW, contract='88-ТСТ', contract_date='2026-02-01', customer=CUSTOMER, contractor=CONTRACTOR)
    epoch = lambda binding: weekly.authorization_epoch('fixture', binding)
    start = 1800000000
    path = '/Юрист/Подрядчик Учебный/88-ТСТ/ДС.pdf'
    client = Client({path: stamped(native_legal_pdf('agreement'))})
    worker = dict(epoch=epoch, client_factory=lambda: client)
    cfg = weekly.configure(project, URL, True, '', epoch=epoch, now=start, include_existing=True)
    assert weekly.run_due(now=start, **worker) == {'checked': 1}
    with weekly._locked(project) as folder:
        bundle = weekly._read(folder, project)
        bundle['state']['intake'][path].pop('inventory_grant')
        if not keep_event:
            bundle['state']['pending'].clear()
        weekly._write(folder/'connection.json', bundle)
    weekly.configure(project, URL, True, cfg['config_revision'], epoch=epoch, now=start+1, include_existing=keep_grant)
    assert weekly.run_due(now=start+weekly.INTERVAL, **worker, intake=(lambda *args: [row], None)) == {'checked': 1}
    assert len(client.downloads) == expected
    assert len(files._all_records(files._folders(project, row['id']))) == expected
