"""Weekly metadata cannot become native intake or an implicit source choice."""
import copy
from urllib.parse import urlparse

import pytest

from test_monitor_cumulative_controls import browser_page, KEY
from test_contract_disk_catalog_browser import install as install_manual

URL = 'https://disk.yandex.ru/d/weekly-fixture'


def observation(index=1, **overrides):
    values = dict(observation_id=f'{index:064x}', path=f'/Экономист/Подрядчик/Д-01/КС-6а/book{index}.xlsx',
                classification_path=f'/Экономист/Подрядчик/Д-01/КС-6а/book{index}.xlsx',
                filename=f'book{index}.xlsx', sha256='c' * 64, bytes=123,
                kind='baseline', source=URL, source_generation='d' * 64,
                coverage_key='e' * 64, current=True)
    return {**values, **overrides}


def weekly(**overrides):
    values = dict(configured=True, source=URL, enabled=True, config_revision='a' * 64,
                service_ready=True, pending_revision='b' * 64, pending=[observation()], files=[observation()],
                scope={}, scope_notice='Проверен Экономист. Остальные разделы не просмотрены; число файлов неизвестно.',
                last_success_at='2026-12-01T10:00:00+00:00', last_attempt_at='2026-12-01T10:00:00+00:00',
                next_check_at='2026-12-08T10:00:00+00:00', status='scheduled', error='', deferred='',
                baseline='first', running=False, notice='Проверка списка не применяет файлы.')
    return {**values, **overrides}


def route_weekly(page, value=None, handler=None):
    calls = []
    value = copy.deepcopy(value if value is not None else weekly())

    def handle(route):
        body = route.request.post_data_json
        path = urlparse(route.request.url).path
        calls.append((path, body))
        assert body['key'] == KEY and body['session'] == ''
        expected = {'project', 'key', 'session'}
        if path.endswith('/settings'):
            expected |= {'source', 'enabled', 'expected_revision'}
            assert type(body['enabled']) is bool
            if body.get('include_existing') is True:
                expected |= {'include_existing', 'include_acts'}
                assert body['enabled'] and type(body['include_acts']) is bool
        elif path.endswith('/reviewed'):
            expected |= {'expected_revision', 'pending_revision', 'observation_ids'}
        assert set(body) == expected  # No cut, ticket or native/server fields.
        if handler and handler(route, path, body):
            return
        route.fulfill(json={'ok': True, 'disk_weekly': value})

    page.route('**/monitor/contracts/disk/weekly**', handle)
    return calls


def open_weekly(page):
    page.locator('#dataTab').click()
    page.locator('#contractWeeklyBox > summary').click()


@pytest.mark.parametrize('width', [390, 1440])
def test_weekly_is_lazy_readonly_literal_metadata_with_oversize_and_unknown_scope(width):
    from playwright.sync_api import expect
    marker = '<img src=x onerror="window.weeklyInjected=true">'
    item = observation(filename=marker, path='/Экономист/' + marker, bytes=30 * 1024 * 1024)
    with browser_page(width) as (page, _, errors):
        calls = route_weekly(page, weekly(pending=[item], files=[item]))
        page.locator('#dataTab').click()
        assert not calls
        page.locator('#contractWeeklyBox > summary').click()
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('первый успешный обход')
        expect(page.locator('#contractWeeklyScope')).to_contain_text('число файлов неизвестно')
        expect(page.locator('#contractWeeklyPendingSummary')).to_contain_text('Отметок для просмотра: 1')
        page.locator('#contractWeeklyPendingSummary').click()
        expect(page.locator('#contractWeeklyPendingList')).to_contain_text('Найдено в первом обходе')
        expect(page.locator('#contractWeeklyPendingList')).to_contain_text('Больше 20 МБ')
        expect(page.locator('#contractWeeklyPendingList')).to_contain_text(marker)
        assert page.locator('#contractWeeklyBox img, #contractWeeklyBox .contract-disk-choice').count() == 0
        assert page.evaluate('window.weeklyInjected') is None
        assert page.evaluate('contractDiskState') is None
        assert page.locator('.contract-weekly-path[open]').count() == 0
        assert len(calls) == 1 and not errors
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')


@pytest.mark.parametrize('width', [390, 1440])
def test_weekly_view_ack_and_explicit_off_preserve_manual_selection_and_cas_payload(width):
    from playwright.sync_api import expect
    new = observation(2, kind='discovered')

    def handler(route, path, body):
        if path.endswith('/reviewed'):
            assert body['expected_revision'] == 'a' * 64 and body['pending_revision'] == 'b' * 64
            assert body['observation_ids'] == [f'{1:064x}']
            route.fulfill(json={'ok': True, 'disk_weekly': weekly(pending=[new], pending_revision='f' * 64)})
            return True
        if path.endswith('/settings'):
            assert body['enabled'] is False
            route.fulfill(json={'ok': True, 'disk_weekly': weekly(enabled=False, status='disabled', pending=[new])})
            return True

    with browser_page(width) as (page, _, errors):
        manual, _ = install_manual(page)
        page.locator('.contract-disk-choice').first.check()
        selection = page.evaluate('[...contractDiskState.selected]')
        calls = route_weekly(page, handler=handler)
        page.locator('#contractWeeklyBox > summary').click()
        expect(page.locator('#contractWeeklySource')).to_contain_text(URL)
        assert page.evaluate('[...contractDiskState.selected]') == selection
        page.locator('#contractWeeklyPendingSummary').click()
        page.locator('#contractWeeklyReviewed').click()
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('данные Монитора не менялись')
        expect(page.locator('#contractWeeklyPendingList')).to_contain_text('Обнаружено системой')
        assert page.evaluate('[...contractDiskState.selected]') == selection
        page.locator('#contractWeeklyEnabled').uncheck()
        page.locator('#contractWeeklySave').click()
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('выключена')
        assert page.evaluate('[...contractDiskState.selected]') == selection
        assert len(manual) == 1 and len(calls) == 3 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_explicit_fresh_action_uses_saved_source_and_current_native_scan_empty_selection(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        manual, _ = install_manual(page)
        page.locator('#contractDiskSelectVisible').click()
        expect(page.locator('.contract-disk-choice:checked')).to_have_count(20)
        calls = route_weekly(page)
        page.locator('#contractWeeklyBox > summary').click()
        expect(page.locator('#contractWeeklySource')).to_contain_text(URL)
        page.locator('#contractWeeklyPendingSummary').click()
        page.locator('#contractWeeklyFresh').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Каталог проверен')
        expect(page.locator('.contract-disk-choice:checked')).to_have_count(0)
        assert manual[-1][1]['source'] == URL and manual[-1][1]['cut'] == page.locator('#cut').input_value()
        assert len(manual) == 2 and len(calls) == 1
        assert page.evaluate('contractDiskState.revision') == 'a' * 64
        assert page.evaluate('contractDiskState.stage_token') is None
        assert not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_first_missing_config_service_off_and_latched_auth_pause_are_explicit(width):
    from playwright.sync_api import expect
    value = weekly(configured=False, source='', enabled=False, config_revision='', pending_revision='',
                   pending=[], files=[], service_ready=False, status='service_off', last_success_at=None,
                   last_attempt_at=None, next_check_at=None, baseline='none')
    with browser_page(width) as (page, _, errors):
        calls = route_weekly(page, value)
        page.locator('#dataTab').click()
        page.locator('#contractDiskUrl').fill(URL)
        page.locator('#contractWeeklyBox > summary').click()
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('Включение пока невозможно')
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('Успешного исходного обхода ещё не было')
        expect(page.locator('#contractWeeklyEnabled')).not_to_be_checked()
        expect(page.locator('#contractWeeklyEnabled')).to_be_disabled()
        expect(page.locator('#contractWeeklyDraft')).to_contain_text('ещё не сохранена')
        assert len(calls) == 1
        calls = route_weekly(page, weekly(status='auth_paused', error='Доступ для фоновой проверки отозван.'))
        page.locator('#contractWeeklyRefresh').click()
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('действующим ключом администратора')
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('Следующая проверка: не назначена')
        assert len(calls) == 1 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_display_cap_ack_and_conflict_do_not_clear_unshown_or_retry(width):
    from playwright.sync_api import expect
    entries = [observation(i) for i in range(1, 202)]

    def handler(route, path, body):
        if path.endswith('/reviewed'):
            assert body['observation_ids'] == [e['observation_id'] for e in entries[:200]]
            route.fulfill(status=409, json={'detail': 'Список отметок изменился.'})
            return True

    with browser_page(width) as (page, _, errors):
        calls = route_weekly(page, weekly(pending=entries, files=entries), handler)
        open_weekly(page)
        expect(page.locator('#contractWeeklyPendingSummary')).to_contain_text('Показаны первые 200')
        page.locator('#contractWeeklyPendingSummary').click()
        expect(page.locator('.contract-weekly-entry')).to_have_count(200)
        box = page.locator('#contractWeeklyPendingList').evaluate('(e)=>({height:e.clientHeight,scroll:e.scrollHeight})')
        assert box['height'] <= 360 and box['scroll'] > box['height']
        page.locator('#contractWeeklyReviewed').click()
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('повтор не отправлен')
        expect(page.locator('.contract-weekly-entry')).to_have_count(200)
        assert len(calls) == 2 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_late_weekly_response_never_overwrites_typed_source_or_new_project(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        pending = []
        route_weekly(page, handler=lambda route, *_: pending.append(route) or True)
        open_weekly(page)
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('Читаю настройку')
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/typed-but-unsaved')
        pending[0].fulfill(json={'ok': True, 'disk_weekly': weekly()})
        page.wait_for_load_state('networkidle')
        expect(page.locator('#contractDiskUrl')).to_have_value('https://disk.yandex.ru/d/typed-but-unsaved')
        assert page.evaluate('contractWeeklyState') is None
        page.locator('#contractWeeklyRefresh').click()
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('Читаю настройку')
        page.locator('#project').fill('Другой проект')
        pending[1].fulfill(json={'ok': True, 'disk_weekly': weekly()})
        page.wait_for_load_state('networkidle')
        assert page.evaluate('contractWeeklyState') is None and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_saved_source_fallback_save_and_server_failure_never_auto_retry(width):
    from playwright.sync_api import expect

    def handler(route, path, body):
        if path.endswith('/settings'):
            assert body['source'] == URL and body['expected_revision'] == 'a' * 64
            route.fulfill(status=503, json={'detail': 'Служба фоновой проверки недоступна.'})
            return True

    with browser_page(width) as (page, _, errors):
        calls = route_weekly(page, handler=handler)
        open_weekly(page)
        expect(page.locator('#contractWeeklySource')).to_contain_text(URL)
        expect(page.locator('#contractDiskUrl')).to_be_empty()
        page.locator('#contractWeeklySave').click()
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('Служба фоновой проверки недоступна')
        assert len(calls) == 2
        assert page.evaluate('contractDiskState') is None and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_late_old_auth_failure_does_not_replace_new_auth_context(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        pending = []
        route_weekly(page, handler=lambda route, *_: pending.append(route) or True)
        open_weekly(page)
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('Читаю настройку')
        page.evaluate("localStorage.setItem('plato_projects_key','synthetic-replacement-key');window.dispatchEvent(new StorageEvent('storage',{key:'plato_projects_key'}))")
        pending[0].fulfill(status=403, json={'detail': 'Прежний ключ не принят.'})
        page.wait_for_load_state('networkidle')
        assert page.evaluate('contractWeeklyState') is None
        assert page.evaluate('keyRejected') is False
        expect(page.locator('#privateArea')).to_be_visible()
        expect(page.locator('#contractWeeklySource')).to_be_empty()
        assert not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_unavailable_weekly_response_preserves_manual_selection_and_explicit_scope_gap(width):
    from playwright.sync_api import expect

    def missing(route, *_):
        route.fulfill(json={'ok': True})
        return True

    with browser_page(width) as (page, _, errors):
        manual, _ = install_manual(page)
        page.locator('.contract-disk-choice').first.check()
        before = page.evaluate('[...contractDiskState.selected]')
        route_weekly(page, handler=missing)
        page.locator('#contractWeeklyBox > summary').click()
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('Ручной каталог доступен отдельно')
        assert page.evaluate('[...contractDiskState.selected]') == before
        route_weekly(page, weekly(baseline='coverage_changed', error='Не удалось закончить обход.',
                                 deferred='manual', pending=[observation(kind='missing', current=False)]))
        page.locator('#contractWeeklyRefresh').click()
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('Область обхода изменилась')
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('Не удалось закончить обход')
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('отложен на время ручной проверки')
        page.locator('#contractWeeklyPendingSummary').click()
        expect(page.locator('#contractWeeklyPendingList')).to_contain_text('Больше не видно на Диске')
        expect(page.locator('#contractWeeklyPendingList')).to_contain_text('из прежнего источника или версии')
        assert page.evaluate('[...contractDiskState.selected]') == before
        assert len(manual) == 1 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_current_auth_denial_uses_existing_private_access_boundary(width):
    from playwright.sync_api import expect

    def deny(route, *_):
        route.fulfill(status=403, json={'detail': 'Нужен ключ администратора.'})
        return True

    with browser_page(width) as (page, _, errors):
        calls = route_weekly(page, handler=deny)
        open_weekly(page)
        expect(page.locator('#privateArea')).to_be_hidden()
        expect(page.locator('#loginMsg')).to_contain_text('ключ администратора')
        assert page.evaluate('contractWeeklyState') is None
        assert page.evaluate('contractDiskState') is None
        assert len(calls) == 1 and not errors


def test_current_changes_precede_baseline_and_only_visible_observations_are_acknowledged():
    from playwright.sync_api import expect
    initial = [observation(i) for i in range(1, 202)]
    changes = [observation(202, kind='modified'), observation(203, kind='discovered')]
    entries = [observation(204, kind='modified', current=False), *initial, *changes]
    with browser_page(390) as (page, _, errors):
        calls = route_weekly(page, weekly(pending=entries, files=initial + changes))
        open_weekly(page)
        summary = page.locator('#contractWeeklyPendingSummary')
        expect(summary).to_contain_text('Новых или изменённых файлов: 2')
        summary.click()
        filenames = page.locator('.contract-weekly-file')
        expect(filenames).to_have_count(200)
        assert filenames.all_text_contents()[:2] == ['book202.xlsx', 'book203.xlsx']
        assert 'book201.xlsx' not in filenames.all_text_contents()
        assert page.evaluate('contractWeeklyDisplayed') == [
            item['observation_id'] for item in changes + entries[:198]]
        assert len(calls) == 1 and not errors


@pytest.mark.parametrize('count', [0, 3, 21])
def test_prepare_books_rescans_and_never_applies(count):
    from playwright.sync_api import expect
    from test_contract_disk_catalog_browser import catalog
    with browser_page(390) as (page, _, errors):
        data = catalog()
        for index, entry in enumerate(data['entries'][:29]):
            entry['family'] = 'ks6' if index < count else 'pdf'
        data['entries'][0]['status'] = 'changed'
        manual, _ = install_manual(page, data)
        route_weekly(page)
        page.locator('#contractWeeklyBox > summary').click()
        page.locator('#contractWeeklyBooks').click(timeout=5000)
        if count == 3:
            expect(page.locator('#contractDiskMsg')).to_contain_text('Проверка завершена')
            assert manual[-1][0].endswith('/stage')
            assert manual[-1][1]['item_ids'] == [f'{i:064x}' for i in range(3)]
        else:
            expect(page.locator('#contractDiskMsg')).to_contain_text('Нет доступных' if not count else 'Выбраны первые 20')
            assert len(manual) == 2
        assert manual[1][0].endswith('/scan') and manual[1][1]['source'] == URL
        assert not any(path.endswith('/apply') for path, _ in manual)
        assert not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_prepare_acts_rescans_only_act_candidates_without_applying(width):
    from playwright.sync_api import expect
    from test_contract_disk_catalog_browser import catalog
    with browser_page(width) as (page, _, errors):
        data = catalog()
        for index, name in enumerate(['КС-2 №1', 'КС-3 №1', 'КС-2, КС-3', 'КС-20', 'КС-2 №2',
                                      'КС-2 №3', 'КС 2 №4', 'КС-2 №5', 'КС-2 №6']):
            entry = data['entries'][index]
            entry.update(family='pdf', filename=name+'.pdf')
            entry['locations'][0].update(kind='КС-2', role='Юрист' if index == 4 else 'Экономист')
        data['entries'][5]['status'] = 'already'
        data['entries'][6]['status'] = 'changed'
        data['entries'][7]['status'] = 'review'
        data['entries'][8]['family'] = 'ks6'
        data['entries'][9].update(family='act_book', filename='КС-2, КС-3 №7.xlsx')
        data['entries'][9]['locations'][0].update(kind='КС-2', role='Экономист')
        manual, _ = install_manual(page, data)
        route_weekly(page)
        page.locator('#contractWeeklyBox > summary').click()
        page.locator('#contractWeeklyActs').click(timeout=5000)
        expect(page.locator('#contractDiskMsg')).to_contain_text('Проверка завершена')
        assert manual[1][0].endswith('/scan') and manual[1][1]['source'] == URL
        assert manual[-1][0].endswith('/stage')
        assert manual[-1][1]['item_ids'] == [f'{i:064x}' for i in (0, 6, 9)]
        assert not any(path.endswith('/apply') for path, _ in manual)
        assert not errors


@pytest.mark.parametrize('family,mode', [('ks6','new'),('ks2','new'),('ks6','already'),
                                         ('ks6','stale'),('ks2','review'),('ks6','baseline')])
def test_prepare_only_observed_versions_for_one_contract(family, mode):
    from playwright.sync_api import expect
    from test_contract_disk_catalog_browser import catalog
    with browser_page(390) as (page, _, errors):
        data = catalog()
        pending = []
        for i, entry in enumerate(data['entries'][:3]):
            kind = 'КС-2' if family == 'ks2' else 'КС-6а'
            name = f'КС-2 №{i}.pdf' if family == 'ks2' else f'book{i}.xlsx'
            path = f'/Экономист/Фирма/Д-01/{kind}/{name}'
            obs = observation(i, path=path, classification_path=path, filename=name,
                              sha256=str(i)*64, kind='baseline' if mode=='baseline' else 'modified', current=i!=2)
            pending.append(obs)
            entry.update(family='pdf' if family=='ks2' else 'ks6', filename=name,
                         sha256=obs['sha256'], bytes=obs['bytes'], contract_id='x')
            entry['locations'][0].update(path=path, kind=kind)
            if mode=='already' or mode=='review' and i==1:
                entry['status']=mode
            if mode=='stale' and i==1:
                entry['sha256']='f'*64
        manual, _ = install_manual(page, data)
        weekly_calls = route_weekly(page, weekly(pending=pending))
        open_weekly(page)
        page.locator('#contractWeeklyPending > summary').click()
        button=page.locator(f'[data-weekly-family="{family}"]')
        expect(button).to_contain_text('(2)')
        if mode=='baseline':
            expect(button).to_contain_text('из исходного списка')
            mode='new'
        button.click(timeout=5000)
        message={'new':'Проверка завершена','already':'уже сохранены'}.get(mode,'Подготовка остановлена')
        expect(page.locator('#contractDiskMsg')).to_contain_text(message)
        assert manual[1][0].endswith('/scan')
        if mode=='new':
            assert manual[-1][0].endswith('/stage')
            assert manual[-1][1]['item_ids']==[f'{i:064x}' for i in range(2)]
        else:
            assert len(manual)==2
        assert len(weekly_calls)==1 and not any(p.endswith('/apply') for p,_ in manual)
        assert not errors


def test_do_not_prepare_a_partial_group_or_merge_legacy_contracts():
    from playwright.sync_api import expect
    entries = [observation(i, kind='modified') for i in range(201)]
    for i in (1, 2):
        path = f'/Сметчик/КС-6/Фирма/Д-{i}/book{i}.xlsx'
        entries[i].update(path=path, classification_path=path)
    with browser_page(390) as (page, _, errors):
        calls = route_weekly(page, weekly(pending=entries, files=entries))
        open_weekly(page)
        page.locator('#contractWeeklyPendingSummary').click()
        buttons = page.locator('[data-weekly-family="ks6"]')
        expect(buttons).to_have_count(2)
        assert all('(1)' in label for label in buttons.all_text_contents())
        assert len(calls) == 1 and not errors

def test_more_observations_reveal_whole_act_group_without_acknowledging_or_staging():
    from playwright.sync_api import expect
    entries = [observation(i) for i in range(401)]
    for i in (0, 200, 400):
        name = f'КС-2 №{i}.pdf'
        path = '/Экономист/Фирма/Д-02/КС-2/' + name
        entries[i].update(filename=name, path=path, classification_path=path, sha256=f'{i:064x}')
    with browser_page(390) as (page, _, errors):
        calls = route_weekly(page, weekly(pending=entries, files=entries))
        open_weekly(page)
        page.locator('#contractWeeklyPendingSummary').click()
        acts = page.locator('[data-weekly-family="ks2"]')
        more = page.locator('#contractWeeklyMore')
        for n in (200, 400):
            expect(acts).to_have_count(0)
            expect(more).to_have_text('Показать ещё '+str(min(200, 401-n)))
            expect(page.locator('.contract-weekly-entry')).to_have_count(n)
            more.click()
        expect(acts).to_contain_text('(3)')
        expect(more).to_be_hidden()
        assert page.evaluate('contractWeeklyDisplayed') == [x['observation_id'] for x in entries]
        assert len(calls) == 1 and not errors


def test_weekly_combined_acts_skip_saved_old_versions_and_other_contracts():
    from playwright.sync_api import expect
    from test_contract_disk_catalog_browser import catalog
    data = catalog()
    entries = []
    for i, entry in enumerate(data['entries'][:5]):
        name = f'КС-2 №{i}.pdf'
        path = '/Экономист/Фирма/Д-01/КС-2/' + name
        entries.append(observation(i, path=path, classification_path=path, filename=name,
                                   sha256=str(i)*64, kind='discovered' if i==0 else 'baseline', current=i!=4))
        entry.update(family='pdf', filename=name, sha256=str(i)*64, bytes=123, contract_id='x',
                     status='already' if i==1 else 'new')
        entry['locations'][0].update(path=path, kind='КС-2')
    entries.append(dict(entries[0], kind='baseline', observation_id='a'*64))
    path='/Экономист/Фирма/Д-02/КС-2/КС-2 №9.pdf'
    entries.append(observation(9, path=path, classification_path=path, filename='КС-2 №9.pdf'))
    with browser_page(390) as (page, _, errors):
        calls, _ = install_manual(page, data)
        weekly_calls = route_weekly(page, weekly(pending=entries))
        open_weekly(page)
        page.locator('#contractWeeklyPendingSummary').click()
        button = page.locator('[data-weekly-all-acts]')
        expect(button).to_contain_text('(4)')
        button.click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Проверка завершена')
        assert calls[-1][0].endswith('/stage')
        assert calls[-1][1]['item_ids'] == [f'{i:064x}' for i in (0, 2, 3)]
        assert len(weekly_calls)==1 and not any(p.endswith('/apply') for p,_ in calls)
        assert not errors


def test_inventory_scope_is_explicit_and_reset_on_source_change():
    from playwright.sync_api import expect
    with browser_page(390) as (page, _, errors):
        item = observation(inventory_disabled=True, intake_notice='Только опись. Приём выключен.')
        calls = route_weekly(page, weekly(pending=[item]))
        open_weekly(page)
        expect(page.locator('#contractWeeklyStatus')).to_contain_text('Только в описи без обработки: 1')
        acts = page.locator('#contractWeeklyInitialActs')
        expect(acts).to_be_disabled()
        page.locator('#contractWeeklyExisting').check()
        acts.check()
        page.locator('#contractWeeklySave').click()
        expect(page.locator('#contractWeeklyMsg')).to_contain_text('Настройка сохранена')
        assert calls[-1][1]['include_acts'] and calls[-1][1]['include_existing']
        page.locator('#contractWeeklyExisting').check()
        acts.check()
        page.locator('#contractDiskUrl').fill(URL+'-other')
        expect(acts).not_to_be_checked()
        expect(acts).to_be_disabled()
        assert len(calls) == 2 and not errors
