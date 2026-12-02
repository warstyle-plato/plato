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
