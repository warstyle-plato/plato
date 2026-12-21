import pytest
from urllib.parse import urlparse
from test_monitor_cumulative_controls import browser_page,KEY

@pytest.mark.parametrize('width',[390,1440])
def test_native_page_manual_preview_apply_and_literal_source_text(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page,responses,errors):
        calls=[]
        marker='<img src=x onerror="window.diskInjected=true">'
        entry=dict(id='b'*64,sha256='c'*64,family='pdf',filename=marker,locations=[dict(path='/Юрист/Подрядчик/A-12/Договор/'+marker)],status='new')
        def handle(route):
            body=route.request.post_data_json
            assert body['key']==KEY
            path=urlparse(route.request.url).path
            calls.append((path,body))
            if path.endswith('/scan'):
                value=dict(revision='a'*64,entries=[entry],issues=[],missing_previous_files=[],notice='Каталог проверен',scope_notice='Проверены только найденные разделы: Юрист. Не просмотрены: Служебные, Бухгалтер, Строитель. '+marker)
            elif path.endswith('/stage'):
                assert body['item_ids']==['b'*64]
                value=dict(stage_token='d'*64,entries=[{**entry,'status':'ready'}],notice='Проверенные исходники готовы')
            else:
                assert body['stage_token']=='d'*64
                assert body['taken_at']=='2026-11-25'
                value=dict(entries=[dict(id='b'*64,sha256='c'*64,status='imported')],review=[],notice='Прежние версии сохранены')
            route.fulfill(json=dict(pending=False,ok=True,disk_source=value))
        page.route('**/monitor/contracts/disk/**',handle)
        assert not calls
        page.locator('#dataTab').click()
        page.locator('#contractDiskUrl').fill('https://disk.360.yandex.ru/d/fixture-source')
        page.locator('#contractDiskScan').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Каталог проверен')
        expect(page.locator('.contract-disk-choice')).to_have_count(1)
        expect(page.locator('#contractDiskScope')).to_contain_text('Не просмотрены: Служебные, Бухгалтер, Строитель')
        expect(page.locator('#contractDiskScope')).to_contain_text(marker)
        assert len(calls)==1
        assert calls[0][1]['source']=='https://disk.360.yandex.ru/d/fixture-source'
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskMsg')).to_have_text('Проверенные исходники готовы')
        expect(page.locator('#contractDiskApplyReason')).to_contain_text('Можно применить проверенные файлы')
        page.locator('#contractDiskDate').fill('2026-11-25')
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Прежние версии сохранены')
        expect(page.locator('#contractDiskApply')).to_be_disabled()
        expect(page.locator('#contractDiskApplyReason')).to_have_text(
            'Обработка этой партии завершена. Для следующей партии проверьте каталог заново.')
        assert len(calls)==3
        assert page.evaluate('window.diskInjected') is None
        assert page.locator('#contractDiskList img').count()==0
        assert page.locator('#contractDiskScope img').count()==0
        expect(page.locator('#contractDiskScope')).to_contain_text('Служебные')
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/another-source')
        expect(page.locator('#contractDiskScope')).to_be_empty()
        expect(page.locator('#contractDiskApplyReason')).to_be_empty()
        assert not errors
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')


@pytest.mark.parametrize('width',[390,1440])
def test_economist_bulk_date_error_and_native_review_are_visible(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page,responses,errors):
        calls=[]
        entries=[dict(id=str(i)*64,sha256=str(i)*64,filename=f'book{i}.xlsx',family='ks6',
                      locations=[dict(role='Экономист',path=f'/Party/Contract{i}/КС-6а/book.xlsx')],status='new')
                 for i in [1,2]]
        entries[0]['ks_history'] = [
            dict(at='2026-11-25T10:00:00+00:00', status='not_selected'),
            dict(at='2026-11-24T09:00:00+00:00', status='imported', snapshot_id='2026-11-24-'+'d'*64),
        ]
        native_reason='В накопительной не распознаны колонки количества выполненных работ.'
        def handle(route):
            body=route.request.post_data_json;path=urlparse(route.request.url).path
            calls.append((path,body))
            if path.endswith('/scan'):
                value=dict(revision='a'*64,entries=entries,issues=[],missing_previous_files=[],
                           scope_notice='Проверены только найденные разделы: Экономист.',notice='Каталог проверен')
            elif path.endswith('/stage'):
                assert body['item_ids']==['1'*64,'2'*64]
                value=dict(stage_token='d'*64,entries=[{**entries[0],'status':'ready'},
                           {**entries[1],'status':'review','reason':native_reason,
                            'proof':dict(period_preview=dict(through='2026-10-31',amount=500,
                                         previous_date='2026-09-30',previous=0,same_basis=False))}],notice='Проверка завершена')
            elif not body.get('taken_at'):
                route.fulfill(status=400,json={'detail':'Укажите дату снимка КС-6а.'});return
            else:
                assert body['taken_at']=='2026-11-25'
                value=dict(entries=[{**entries[0],'status':'imported'}],review=[{**entries[1],'status':'review','reason':native_reason}],notice='Принят один проверенный файл')
            route.fulfill(json={'pending':False,'ok':True,'disk_source':value})
        page.route('**/monitor/contracts/disk/**',handle)
        page.locator('#dataTab').click()
        expect(page.locator('#contractDiskBox')).to_contain_text('Экономист')
        expect(page.locator('#contractDiskBox')).to_contain_text('сразу несколько ведомостей')
        expect(page.locator('#contractDiskBox')).to_contain_text('общую дату снимка')
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/economist-fixture')
        page.locator('#contractDiskScan').click()
        expect(page.locator('.contract-disk-choice')).to_have_count(2)
        expect(page.locator('#contractDiskScope')).to_contain_text('Экономист')
        history = page.locator('#contractDiskList details:has(> summary:text-is("История проверки КС-6а"))').filter(has_text='История проверки КС-6а')
        expect(history).to_have_count(1)
        history.locator('summary').click()
        expect(history).to_contain_text('13:00:00 МСК · Не выбрана в этой проверке')
        expect(history).to_contain_text('снимок от 24.11.2026')
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskList')).to_contain_text(native_reason)
        expect(page.locator('#contractDiskList')).to_contain_text('Сводная от 30.09.2026 — 0 ₽. База НДС не сверена.')
        expect(page.locator('#contractDiskList')).to_contain_text('Подписи по книге не проверены.')
        expect(page.locator('#contractDiskApply')).to_be_enabled()
        page.locator('#contractDiskDate').fill('')
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Укажите дату снимка КС-6а')
        expect(page.locator('#contractDiskApply')).to_be_enabled()
        page.locator('#contractDiskDate').fill('2026-11-25')
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Принят один проверенный файл')
        expect(page.locator('#contractDiskList')).to_contain_text(native_reason)
        assert len(calls)==3 and not errors
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')


@pytest.mark.parametrize('changed', [False, True])
@pytest.mark.parametrize('mixed', [False, True, 'legal', 'legal_pair'])
def test_selected_operational_acts_require_fresh_review_per_file(changed, mixed):
    from playwright.sync_api import expect
    with browser_page(390) as (page, responses, errors):
        calls = []
        entries = [dict(id=str(i)*64, sha256=str(i)*64, filename=f'КС-2 №{i}.pdf', family='pdf',
                        locations=[dict(role='Экономист', kind='КС-2', path=f'/Test/{i}.pdf')],
                        contract_id='a'*64, native_context=dict(correction_id='c'*64), status='new')
                   for i in (1, 2)]
        if mixed in ('legal', 'legal_pair'):
            for i in range(2 if mixed == 'legal_pair' else 1):
                entries[i].update(filename=f'Приложение {i}.pdf', locations=[
                    dict(role='Юрист', kind='Документы договора', path=f'/Юрист/А/Б/{i}.pdf')])
        if mixed != 'legal_pair' and mixed:
            entries[1].update(filename='КС-2 №2.xlsx', family='act_book')
            entries[1]['locations'][0]['path'] = '/Test/2.xlsx'

        def handle(route):
            body = route.request.post_data_json
            name = urlparse(route.request.url).path.split('/')[-1]
            calls.append(name)
            n = calls.count('scan')
            if name == 'scan':
                current = entries if n == 1 else [dict(entries[0], status='already'),
                          dict(entries[1], sha256='b'*64 if changed else entries[1]['sha256'])]
                result = dict(revision=str(n)*64, entries=current, issues=[], missing_previous_files=[])
            elif name == 'stage':
                assert body['revision'] == str(n)*64 and body['item_ids'] == [str(n)*64]
                result = dict(stage_token=str(n)*64, entries=[dict(entries[n-1], status='ready')])
            else:
                assert name == 'apply' and body['stage_token'] == str(n)*64
                result = dict(entries=[dict(entries[n-1], status='imported')], review=[])
            route.fulfill(json=dict(pending=False, ok=True, disk_source=dict(result, notice='Готово')))

        page.route('**/monitor/contracts/disk/**', handle)
        page.locator('#dataTab').click()
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/fixture-source')
        page.locator('#contractDiskScan').click()
        expect(page.locator('.contract-disk-choice')).to_have_count(2)
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('по одному')
        page.locator('#contractDiskApply').click()
        page.locator('#contractDiskNext').click(timeout=5000)
        if changed:
            expect(page.locator('#contractDiskMsg')).to_contain_text('изменились')
            expect(page.locator('#contractDiskApply')).to_be_disabled()
            assert calls == ['scan','stage','apply','scan']
        else:
            expect(page.locator('#contractDiskApply')).to_be_enabled()
            assert calls == ['scan','stage','apply','scan','stage']
            page.locator('#contractDiskApply').click()
            expect(page.locator('#contractDiskApply')).to_be_disabled()
            expect(page.locator('#contractDiskNext')).to_be_hidden()
            assert calls == ['scan','stage','apply']*2
        assert not errors


def test_matching_act_advances_to_new_act_without_writing():
    from playwright.sync_api import expect
    with browser_page(390) as (page, responses, errors):
        calls = []
        entries = [dict(id=str(i)*64,sha256=str(i)*64,filename=f'КС-2 №{i}.pdf',family='pdf',
                        locations=[dict(role='Экономист',kind='КС-2',path=f'/Test/{i}.pdf')],
                        contract_id='a'*64,native_context=dict(correction_id='c'*64),status='new')
                   for i in (1,2)]

        def handle(route):
            op = urlparse(route.request.url).path.split('/')[-1]
            calls.append(op)
            if op == 'scan':
                result = dict(revision='a'*64,entries=entries,issues=[],missing_previous_files=[])
            else:
                assert op == 'stage'
                n = calls.count('stage')
                assert route.request.post_data_json['item_ids'] == [str(n)*64]
                status = 'matching_act' if n == 1 else 'ready'
                result = dict(stage_token=str(n)*64,entries=[dict(entries[n-1],status=status)])
            route.fulfill(json=dict(pending=False,ok=True,disk_source=dict(result,notice='Проверено')))

        page.route('**/monitor/contracts/disk/**',handle)
        page.locator('#dataTab').click()
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/fixture-source')
        page.locator('#contractDiskScan').click()
        expect(page.locator('.contract-disk-choice')).to_have_count(2)
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskApply')).to_be_enabled()
        expect(page.locator('#contractDiskSummary')).to_contain_text('Данные акта уже есть')
        assert calls == ['scan','stage','stage'] and not errors
