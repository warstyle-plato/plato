"""The native page selects a bounded batch independently of catalog filters."""
import copy
import re
from urllib.parse import urlparse

import pytest

from test_monitor_cumulative_controls import browser_page, KEY


def catalog():
    entries = []
    for i in range(189):
        status = 'new' if i < 29 else 'review' if i < 120 else 'already'
        family = 'ks6' if i in (0, 1, 2, 29, 30, 31, 32) else 'pdf'
        entries.append(dict(id=f'{i:064x}', filename=f'File-{i:03}.xlsx' if family == 'ks6' else f'File-{i:03}.pdf',
                            family=family, status=status,
                            reason='Сверьте реквизиты в исходнике.' if status == 'review' else '',
                            locations=[dict(role='Экономист', party=f'Подрядчик {i // 10}', contract=f'Д-{i // 10}',
                                            path=f'/Экономист/Подрядчик {i // 10}/Д-{i // 10}/КС/File-{i:03}')]))
    return dict(revision='a' * 64, entries=entries,
                issues=[dict(path=f'/Служебная папка {i}', status='review', reason='Папка не просмотрена.') for i in range(2)],
                missing_previous_files=[], notice='Каталог проверен', scope_notice='Проверен раздел Экономист.')


def install(page, data=None):
    data = copy.deepcopy(data or catalog())
    calls = []

    def handle(route):
        body = route.request.post_data_json
        assert body['key'] == KEY
        path = urlparse(route.request.url).path
        calls.append((path, body))
        if path.endswith('/scan'):
            value = data
        elif path.endswith('/stage'):
            chosen = [e for e in data['entries'] if e['id'] in body['item_ids']]
            value = dict(stage_token='d' * 64, entries=[{**e, 'status': 'ready'} for e in chosen], notice='Проверка завершена')
        else:
            value = dict(entries=[dict(id=i, status='imported') for i in calls[-2][1]['item_ids']], review=[], notice='Файлы переданы')
        route.fulfill(json=dict(ok=True, pending=False, disk_source=value))

    page.route('**/monitor/contracts/disk/**', handle)
    page.locator('#dataTab').click()
    page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/catalog-fixture')
    page.locator('#contractDiskScan').click()
    from playwright.sync_api import expect
    expect(page.locator('#contractDiskMsg')).to_contain_text(data['notice'])
    return calls, data


@pytest.mark.parametrize('width', [390, 1440])
def test_catalog_is_full_width_bounded_and_starts_without_selection(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        calls, _ = install(page)
        expect(page.locator('#contractDiskSummary')).to_contain_text('Файлов: 189')
        for text in ['Новый: 29', 'Требует сверки: 91', 'Уже сохранён: 69', 'Замечаний к папкам: 2']:
            expect(page.locator('#contractDiskSummary')).to_contain_text(text)
        expect(page.locator('.contract-disk-choice')).to_have_count(29)
        expect(page.locator('.contract-disk-choice:checked')).to_have_count(0)
        expect(page.locator('#contractDiskStage')).to_be_disabled()
        expect(page.locator('#contractDiskSelectionCount')).to_contain_text('Выбрано: 0 из 20')
        page.locator('#contractDiskStatus').select_option('all')
        expect(page.locator('.contract-disk-row')).to_have_count(191)
        expect(page.locator('.contract-disk-choice')).to_have_count(29)
        sizes = page.evaluate('''() => {
          const box=document.querySelector('#contractDiskBox'), list=document.querySelector('#contractDiskList');
          const parent=box.parentElement, style=getComputedStyle(parent);
          return {width:box.getBoundingClientRect().width,parent:parent.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight),height:list.clientHeight,
            grid:getComputedStyle(box).gridColumn,
            scroll:list.scrollHeight,actionsAbove:document.querySelector('.contract-disk-actions').getBoundingClientRect().bottom<=list.getBoundingClientRect().top,
            font:parseFloat(getComputedStyle(document.querySelector('.contract-disk-title')).fontSize),
            overflow:document.documentElement.scrollWidth>innerWidth};
        }''')
        assert sizes['width'] >= sizes['parent'] - 4
        assert sizes['grid'] == '1 / -1'
        assert 200 <= sizes['height'] <= 520 and sizes['scroll'] > sizes['height'] * 2
        assert sizes['actionsAbove'] and sizes['font'] >= 13 and not sizes['overflow']
        assert page.locator('.contract-disk-paths[open]').count() == 0
        page.locator('#contractDiskFamily').select_option('ks6')
        expect(page.locator('.contract-disk-row')).to_have_count(7)
        expect(page.locator('.contract-disk-choice')).to_have_count(3)
        page.locator('#contractDiskStatus').select_option('review')
        expect(page.locator('.contract-disk-row')).to_have_count(4)
        expect(page.locator('.contract-disk-choice')).to_have_count(0)
        expect(page.locator('#contractDiskList')).to_contain_text('Сверьте реквизиты')
        assert len(calls) == 1 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_pending_stage_freezes_controls_and_context_reset_rejects_late_result(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        calls, data = install(page)
        expect(page.locator('#contractDiskApply')).to_have_attribute('aria-describedby', 'contractDiskApplyReason')
        expect(page.locator('#contractDiskApplyReason')).to_have_attribute('role', 'status')
        expect(page.locator('#contractDiskApplyReason')).to_have_attribute('aria-live', 'polite')
        expect(page.locator('#contractDiskApplyReason')).to_contain_text('после проверки выбранных')
        pending = []
        page.route('**/monitor/contracts/disk/stage', lambda route: pending.append(route))
        page.locator('.contract-disk-choice').first.check()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Загружаю выбранные исходники')
        expect(page.locator('#contractDiskApplyReason')).to_contain_text('Дождитесь завершения обработки')
        for id_ in ('contractDiskStatus', 'contractDiskFamily', 'contractDiskSearch',
                    'contractDiskSelectVisible', 'contractDiskClear', 'contractDiskApply'):
            expect(page.locator('#' + id_)).to_be_disabled()
        expect(page.locator('.contract-disk-choice').first).to_be_disabled()
        assert pending[0].request.post_data_json['item_ids'] == [data['entries'][0]['id']]
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/new-context')
        pending[0].fulfill(json=dict(ok=True, pending=False, disk_source=dict(stage_token='d' * 64,
                            entries=[{**data['entries'][0], 'status': 'ready'}], notice='Проверен старый каталог')))
        page.wait_for_load_state('networkidle')
        expect(page.locator('#contractDiskCatalog')).to_be_hidden()
        expect(page.locator('#contractDiskApply')).to_be_disabled()
        expect(page.locator('#contractDiskMsg')).to_be_empty()
        expect(page.locator('#contractDiskApplyReason')).to_be_empty()
        assert page.evaluate('contractDiskState') is None and len(calls) == 1 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_all_review_catalog_has_explicit_empty_default_and_never_enables_apply(width):
    from playwright.sync_api import expect
    data = catalog()
    for entry in data['entries']:
        entry['status'] = 'review'
    with browser_page(width) as (page, _, errors):
        calls, _ = install(page, data)
        expect(page.locator('#contractDiskList')).to_contain_text('Требуют сверки')
        expect(page.locator('.contract-disk-choice')).to_have_count(0)
        for id_ in ('contractDiskStage', 'contractDiskApply', 'contractDiskSelectVisible'):
            expect(page.locator('#' + id_)).to_be_disabled()
        page.locator('#contractDiskStatus').select_option('review')
        expect(page.locator('.contract-disk-row')).to_have_count(191)
        expect(page.locator('#contractDiskList')).to_contain_text('Сверьте реквизиты')
        assert len(calls) == 1 and not errors


@pytest.mark.parametrize('width', [390, 1440])
@pytest.mark.parametrize('ready_count', [0, 1, 2])
def test_completed_stage_preserves_server_notice_and_explains_apply_eligibility(width, ready_count):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        calls, data = install(page)
        reason = 'Реквизиты договора изменились. Проверьте каталог заново.'
        entries = [{**data['entries'][i], 'status': 'review', 'reason': reason} for i in (0, 3)]
        for entry in entries[2-ready_count:]:
            entry.update(status='ready', reason='')
        notice = (f'Готово к применению: {ready_count}. Требуют сверки: {2-ready_count}. '
                  'Применение обновит Монитор только по проверенным файлам.' if ready_count else
                  'Ни один файл не готов к применению. Требуют сверки: 2. '
                  'Причины указаны под каждым файлом.')

        def stage(route):
            body = route.request.post_data_json
            assert body['key'] == KEY and body['item_ids'] == [data['entries'][i]['id'] for i in (0, 3)]
            calls.append(('/monitor/contracts/disk/stage', body))
            route.fulfill(json=dict(ok=True, pending=False, disk_source=dict(
                stage_token='d' * 64, entries=entries, counts={'ready': ready_count, 'review': 2-ready_count},
                notice=notice)))

        page.route('**/monitor/contracts/disk/stage', stage)
        for i in (0, 3):
            page.locator(f'.contract-disk-choice[value="{i:064x}"]').check()
        page.locator('#contractDiskStage').click()

        expect(page.locator('#contractDiskMsg')).to_have_text(notice)
        expect(page.locator('#contractDiskMsg')).to_have_class(re.compile(r'\b'+('ok' if ready_count else 'warn')+r'\b'))
        if ready_count < 2:
            expect(page.locator('#contractDiskList')).to_contain_text(reason)
        expect(page.locator('.contract-disk-choice')).to_have_count(0)
        expect(page.locator('#contractDiskSelectedSummary')).to_contain_text('Выбранные файлы: 2')
        assert page.evaluate('contractDiskState.selected.size') == 2
        if ready_count:
            expect(page.locator('#contractDiskApply')).to_be_enabled()
            expect(page.locator('#contractDiskApplyReason')).to_have_text(
                'Можно применить проверенные файлы. Файлы для сверки останутся без изменений.')
        else:
            expect(page.locator('#contractDiskApply')).to_be_disabled()
            expect(page.locator('#contractDiskApplyReason')).to_have_text(
                'Применение недоступно: готовых файлов нет. Причины указаны под файлами.')
            expect(page.locator('#contractDiskApplyReason')).to_have_class('msg warn')
        page.locator('#contractDiskSearch').fill('нет результата')
        expect(page.locator('#contractDiskSelectionCount')).to_contain_text('Скрыто фильтром из выбранных: 2')
        assert page.locator('#contractDiskApply').is_enabled() == bool(ready_count)
        expect(page.locator('#contractDiskMsg')).to_have_text(notice)
        assert len(calls) == 2 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_selection_survives_filters_and_hidden_selection_is_reviewable_in_payload(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        calls, data = install(page)
        for i in (0, 3):
            page.locator(f'.contract-disk-choice[value="{i:064x}"]').check()
        page.locator('#contractDiskFamily').select_option('ks6')
        expect(page.locator('#contractDiskSelectionCount')).to_contain_text('Скрыто фильтром из выбранных: 1')
        page.locator('#contractDiskSearch').fill('ничего такого нет')
        expect(page.locator('#contractDiskList')).to_contain_text('Новых или изменённых файлов')
        expect(page.locator('#contractDiskSelectedSummary')).to_contain_text('скрыто фильтром: 2')
        page.locator('#contractDiskSelectedSummary').click()
        for i in (0, 3):
            expect(page.locator('#contractDiskSelectedList')).to_contain_text(data['entries'][i]['filename'])
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Проверка завершена')
        assert calls[-1][1]['item_ids'] == [f'{i:064x}' for i in (0, 3)]
        assert calls[-1][1]['revision'] == 'a' * 64
        expect(page.locator('#contractDiskStatus')).to_have_value('all')
        expect(page.locator('.contract-disk-row')).to_have_count(2)
        expect(page.locator('.contract-disk-choice')).to_have_count(0)
        expect(page.locator('#contractDiskSelectVisible')).to_be_disabled()
        page.locator('#contractDiskFamily').select_option('ks6')
        page.locator('#contractDiskSearch').fill('hidden')
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Укажите дату снимка КС-6а')
        assert len(calls) == 2  # Hidden ready KS-6 still requires its date.
        page.locator('#contractDiskDate').fill('2026-12-01')
        page.locator('#contractDiskApply').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Файлы переданы')
        assert calls[-1][1]['stage_token'] == 'd' * 64 and calls[-1][1]['taken_at'] == '2026-12-01'
        expect(page.locator('#contractDiskApply')).to_be_disabled()
        assert len(calls) == 3 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_twenty_file_limit_and_explicit_clear_and_invalid_payload_are_enforced(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        calls, _ = install(page)
        page.locator('#contractDiskSelectVisible').click()
        expect(page.locator('.contract-disk-choice:checked')).to_have_count(20)
        expect(page.locator('#contractDiskMsg')).to_contain_text('Ещё 9 видимых файлов не выбраны')
        page.locator('.contract-disk-choice:not(:checked)').first.click()
        expect(page.locator('.contract-disk-choice:checked')).to_have_count(20)
        expect(page.locator('#contractDiskMsg')).to_contain_text('не больше 20 файлов')
        page.evaluate("contractDiskState.selected.add('invalid-id')")
        page.locator('#contractDiskStage').click()
        assert len(calls) == 1
        expect(page.locator('#contractDiskMsg')).to_contain_text('не больше 20 файлов')
        page.locator('#contractDiskClear').click()
        expect(page.locator('.contract-disk-choice:checked')).to_have_count(0)
        page.evaluate("contractDiskState.selected.add('invalid-id');contractDiskSelectionUpdate()")
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('недоступны для проверки')
        assert len(calls) == 1
        page.locator('#contractDiskClear').click()
        page.locator('#contractDiskSelectVisible').click()
        page.locator('#contractDiskStage').click()
        expect(page.locator('#contractDiskMsg')).to_contain_text('Проверка завершена')
        assert len(calls[-1][1]['item_ids']) == len(set(calls[-1][1]['item_ids'])) == 20
        page.locator('#contractDiskUrl').fill('https://disk.yandex.ru/d/other')
        expect(page.locator('#contractDiskCatalog')).to_be_hidden()
        expect(page.locator('#contractDiskApply')).to_be_disabled()
        assert page.evaluate('contractDiskState') is None and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_unsupported_new_and_review_items_are_never_selectable_and_search_is_literal(width):
    from playwright.sync_api import expect
    data = catalog()
    data['entries'][3]['family'] = ''
    data['entries'][4]['family'] = 'unsupported'
    marker = '<img src=x onerror="window.diskInjected=true">'
    data['entries'][0]['locations'][0]['party'] = marker
    with browser_page(width) as (page, _, errors):
        calls, _ = install(page, data)
        expect(page.locator('.contract-disk-choice')).to_have_count(27)
        page.locator('#contractDiskStatus').select_option('all')
        page.locator('#contractDiskSearch').fill(marker)
        expect(page.locator('.contract-disk-row')).to_have_count(1)
        expect(page.locator('#contractDiskList')).to_contain_text(marker)
        assert page.locator('#contractDiskList img').count() == 0
        assert page.evaluate('window.diskInjected') is None
        page.locator('#contractDiskSearch').fill('Д-12')
        expect(page.locator('.contract-disk-row')).to_have_count(10)
        page.locator('#contractDiskSearch').fill('КС/File-188')
        expect(page.locator('.contract-disk-row')).to_have_count(1)
        expect(page.locator('.contract-disk-choice')).to_have_count(0)
        assert len(calls) == 1 and not errors


@pytest.mark.parametrize('width', [390, 1440])
def test_connected_scan_does_not_require_a_second_manual_stage(width):
    from playwright.sync_api import expect
    with browser_page(width) as (page, _, errors):
        data = dict(catalog(), automatic_check_requested=True, notice='Обход подключённой папки запрошен')
        calls, _ = install(page, data)
        expect(page.locator('#contractDiskStage')).to_be_hidden()
        page.locator('#contractDiskManual > summary').click()
        expect(page.locator('#contractDiskStage')).to_be_visible()
        assert len(calls) == 1 and not errors
