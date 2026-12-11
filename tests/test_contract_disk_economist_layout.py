"""Anonymized observed acts layout; actual provider paths never gain a prefix."""

import pytest

import developaid_contract_disk_source as disk
import developaid_monitor_ledgers as ledgers
from test_contract_disk_source import setup, Client, ROW, URL
from test_contracts_from_cumulative_headers import ks


class RootClient(Client):
    def __init__(self, files, name='Экономист'):
        super().__init__(files)
        self.name, self.reads = name, []

    def metadata(self, url, path='/', offset=0):
        self.reads.append((path, offset))
        result = super().metadata(url, path, offset)
        if path == '/':
            result['name'] = self.name
        return result


@pytest.mark.parametrize('kind,canonical', [('КС-2', 'КС-2'), ('КС-2, КС-3', 'КС-2'),
                                           ('КС-6', 'КС-6а'), ('КС-6а', 'КС-6а')])
def test_economist_is_a_distinct_active_acts_role(kind, canonical):
    loc = disk.location(f'/Экономист/Учебная фирма/А-12/{kind}/file.xlsx')
    assert loc['role'] == 'Экономист' and loc['kind'] == canonical and loc['layout'] == 'current'
    assert disk.location_purpose(loc) == ('ks2_pdf' if canonical == 'КС-2' else 'ks6_book')


def test_project_root_scans_economist_and_preserves_archive_and_other_omissions():
    files = {'/Экономист/Учебная фирма/А-12/КС-6а/a.xlsx': b'book',
             '/Сметчик (архив)/Учебная фирма/А-12/КС-6а/old.xlsx': b'old',
             '/Строитель/Учебная фирма/A-12/ГПР/x.pdf': b'gpr',
             '/Бухгалтер/x.xlsx': b'payments', '/Служебные/x.xlsx': b'other'}
    client = RootClient(files, name='Учебный проект')
    scope = {}
    result = disk.catalog(client, URL, coverage=scope)
    assert [r['path'] for r in result] == ['/Экономист/Учебная фирма/А-12/КС-6а/a.xlsx']
    assert result[0]['classification_path'] == result[0]['path']
    assert scope['source_kind'] == 'project' and scope['root_role'] is None
    assert scope['scanned_roots'] == ['Экономист']
    assert set(scope['not_scanned_roots']) == {'Сметчик (архив)', 'Строитель', 'Бухгалтер', 'Служебные'}
    assert not any(path.startswith(('/Сметчик (архив)', '/Строитель', '/Бухгалтер', '/Служебные'))
                   for path, _ in client.reads)


@pytest.mark.parametrize('role,path', [('Экономист','/Учебная фирма/А-12/КС-6а/a.xlsx'),
                                     ('Сметчик','/Учебная фирма/А-12/КС-6/a.xlsx'),
                                     ('Юрист','/Учебная фирма/А-12/a.pdf'),
                                     ('Общие по проекту','/Сводная по закрытию/a.xlsx')])
def test_direct_share_uses_observed_root_name_only_for_classification(role, path):
    scope = {}
    result = disk.catalog(RootClient({path:b'bytes'}, name=role), URL, coverage=scope)
    row, = result
    assert row['path'] == path and row['classification_path'] == '/'+role+path
    assert disk.location(row['classification_path'])['role'] == role
    assert scope['source_kind'] == 'role' and scope['root_role'] == role
    assert scope['scanned_roots'] == [role]
    assert 'Остальные разделы проекта не проверялись' in disk.scope_notice(scope)


@pytest.mark.parametrize('root', ['Сметчик (архив)', 'Строитель', 'Бухгалтер', 'Служебные'])
def test_direct_excluded_section_never_borrows_a_child_role(root):
    client = RootClient({'/Экономист/Учебная фирма/A-12/КС-6а/a.xlsx':b'no'}, name=root)
    with pytest.raises(disk.DiskSourceProblem, match='не просматривается'):
        disk.catalog(client, URL)
    assert client.reads == [('/',0)]


def test_arbitrary_party_root_does_not_become_a_role_from_its_children():
    scope = {}
    assert disk.catalog(RootClient({'/А-12/КС-6а/a.xlsx': b'book'}, name='Учебная фирма'), URL, coverage=scope) == []
    assert scope['scanned_roots'] == [] and scope['root_role'] is None
    assert disk.location('/Сметчик (архив)/Учебная фирма/A-12/КС-6а/a.xlsx') is None


@pytest.mark.parametrize('name', [[], {}, 12, 'Экономист/..', 'Экономист\x00'])
def test_malformed_root_metadata_fails_closed(name):
    with pytest.raises(disk.DiskSourceProblem, match='корневой папки'):
        disk.catalog(RootClient({}, name=name), URL)


def test_direct_role_paging_and_identity_change_are_checked():
    class Paged(RootClient):
        def metadata(self, url, path='/', offset=0):
            if path == '/':
                values=[dict(name='Учебная фирма',type='dir'),dict(name='Другая фирма',type='dir')]
                return dict(type='dir',name=self.name,_embedded=dict(total=2,items=values[offset:offset+1]))
            return super().metadata(url,path,offset)
    client=Paged({'/Учебная фирма/A-12/КС-6а/a.xlsx':b'1','/Другая фирма/B-22/КС-6а/b.xlsx':b'2'})
    assert len(disk.catalog(client,URL)) == 2
    class Changed(Paged):
        def metadata(self, url, path='/', offset=0):
            result=super().metadata(url,path,offset)
            if path=='/' and offset:result['name']='Сметчик'
            return result
    with pytest.raises(disk.DiskSourceProblem,match='изменилась'):
        disk.catalog(Changed(client.files),URL)


@pytest.mark.parametrize('direct', [True,False])
def test_native_ks6_bulk_scan_stage_date_gate_uses_actual_download_path(setup, monkeypatch, direct):
    raw=ks()
    native=ledgers.parse_archive(disk.archive_bytes([('source.xlsx',raw)]),'source.zip')['ledgers'][0]
    row={**ROW,**{k:native.get(k) for k in ('contractor','customer','contract','contract_date')}}
    monkeypatch.setattr(disk,'rows',lambda *args:[row])
    base='/'+row['contractor']+'/'+row['contract']+'/КС-6а/'
    provider=base+'source.xlsx' if direct else '/Экономист'+base+'source.xlsx'
    client=RootClient({provider:raw},name='Экономист'if direct else'Учебный проект')
    scan=disk.scan('Fixture',URL,'2026-11-25',client=client)
    entry,=scan['entries']
    assert entry['family']=='ks6' and entry['status']=='new'
    assert entry['locations'][0]['role']=='Экономист' and entry['locations'][0]['path']==provider
    staged=disk.stage('Fixture',scan['revision'],[entry['id']],client=client)
    assert staged['entries'][0]['status']=='ready' and client.downloads==[provider]
    assert not ledgers.list_snapshots('Fixture')
    with pytest.raises(disk.DiskSourceProblem,match='дату снимка'):
        disk.apply('Fixture',staged['stage_token'])
    assert not ledgers.list_snapshots('Fixture')
    applied=disk.apply('Fixture',staged['stage_token'],taken_at='2026-11-25')
    assert applied['entries'][0]['status']=='imported'


def test_same_bytes_across_active_roles_deduplicate_but_legal_cross_role_does_not_admit(setup):
    files={'/Экономист/Учебный подрядчик/A-12/КС-2, КС-3/act.pdf':b'act',
           '/Сметчик/Учебный подрядчик/A-12/КС-2/act.pdf':b'act'}
    view=disk.scan('Fixture',URL,'2026-11-25',client=Client(files))
    entry,=view['entries']
    assert len(entry['locations'])==2 and disk.pdf_role_reason(entry,{'act':True})==''
    assert disk.pdf_role_reason(entry,{})
    entry['locations'].append(dict(role='Юрист',kind=disk.LEGAL_DOCUMENTS))
    assert disk.pdf_role_reason(entry,{'act':True})


def test_combined_folder_ks2_excel_is_supported_and_native_ks3_stays_review(setup):
    from test_contract_spreadsheet_ks2 import workbook
    files={'/Экономист/Учебный подрядчик/A-12/КС-2, КС-3/act.xlsx':workbook(),
           '/Экономист/Учебный подрядчик/A-12/КС-2, КС-3/broken.xlsx':b'excel',
           '/Экономист/Учебный подрядчик/A-12/КС-2, КС-3/act.pdf':b'pdf'}
    client=Client(files)
    view=disk.scan('Fixture',URL,'2026-11-25',client=client)
    assert len(view['entries'])==3 and not client.downloads
    excel=next(e for e in view['entries']if e['filename']=='act.xlsx')
    broken=next(e for e in view['entries']if e['filename']=='broken.xlsx')
    assert all(e['status']=='new' and e['family']=='ks2' and e['contract_id']==ROW['id']
               for e in (excel,broken))
    staged=disk.stage('Fixture',view['revision'],[excel['id'],broken['id']],client=client)
    checked={e['filename']:e for e in staged['entries']}
    assert checked['act.xlsx']['status']=='ready'
    assert checked['act.xlsx']['proof']['kind']=='ks2'
    assert checked['act.xlsx']['proof']['positions']==1
    assert checked['broken.xlsx']['status']=='review' and checked['broken.xlsx']['reason']
    assert not list(setup[1].rglob('contract_documents/**/*.xlsx'))
    pdf=next(e for e in view['entries']if e['filename'].endswith('.pdf'))
    assert disk.pdf_role_reason(pdf,{'contract':{}})  # Native non-act/KS3 is not a KS2.


def test_two_native_ks6_books_from_scattered_contract_folders_share_one_manual_batch(setup, monkeypatch):
    files, rows = {}, []
    for i, number in enumerate(['A-12','B-22']):
        raw=ks(number=number)
        native=ledgers.parse_archive(disk.archive_bytes([('source.xlsx',raw)]),'source.zip')['ledgers'][0]
        row={**ROW,'id':str(i+1)*64,**{k:native.get(k)for k in('contractor','customer','contract','contract_date')}}
        rows.append(row)
        files['/'+row['contractor']+'/'+row['contract']+'/КС-6а/source.xlsx']=raw
    monkeypatch.setattr(disk,'rows',lambda *args:rows)
    client=RootClient(files)
    view=disk.scan('Fixture',URL,'2026-11-25',client=client)
    assert len(view['entries'])==2 and all(e['status']=='new' for e in view['entries'])
    staged=disk.stage('Fixture',view['revision'],[e['id']for e in view['entries']],client=client)
    assert len(staged['entries'])==2 and all(e['status']=='ready'for e in staged['entries'])
    assert set(client.downloads)==set(files)
    assert not ledgers.list_snapshots('Fixture')
    with pytest.raises(disk.DiskSourceProblem,match='дату снимка'):
        disk.apply('Fixture',staged['stage_token'])
    result=disk.apply('Fixture',staged['stage_token'],taken_at='2026-11-25')
    assert len(result['entries'])==2 and all(e['status']=='imported'for e in result['entries'])
    snapshots=ledgers.list_snapshots('Fixture')
    assert len(snapshots)==1
