"""The actual page chooses native books through the actual private API."""
from urllib.parse import urlparse
import io

import openpyxl
import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

import main
import developaid_contract_execution_books as books
import developaid_monitor_ledgers as ledgers
from test_contract_execution_books import mixed, PROJECT, CUT
from test_ks6_construction_lifetime import workbook as lifetime_book
from test_monitor_cumulative_ledgers import archive
from test_monitor_cumulative_controls import browser_page, KEY


def native_routes(page, monkeypatch, behavior=None):
    monkeypatch.setenv('DEVELOPAID_ADMIN_KEY', KEY)
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '')
    api, calls = TestClient(main.core.app), []
    behavior = behavior or {}
    def native(route):
        path, body = urlparse(route.request.url).path, route.request.post_data_json
        calls.append((path, body))
        response = api.post(path, json=body)
        value = response.json()
        receipt = value.get('execution_books') or {}
        if receipt.get('event_id') and receipt.get('journal_pin'):
            if behavior.pop('lose_receipt', False):
                route.abort('connectionfailed')
                return
            if behavior.pop('source_after_receipt', False):
                ledgers.store_archive(PROJECT, archive([('new-version.xlsx', lifetime_book(changes={'B8':'9.9'}))]), '2026-02-02')
        route.fulfill(status=response.status_code, body=response.content,
            headers={'content-type': 'application/json', 'cache-control': 'private, no-store'})
    page.route('**/monitor/contracts/identity/**', native)
    for path in ('build', 'result-part', 'result'):
        page.route('**/monitor/contracts/'+path, native)
    return calls


def open_review(page, mixed, cut=CUT):
    page.locator('#project').fill(PROJECT)
    page.locator('#cut').fill(cut)
    page.locator('#contractsTab').click()
    page.locator('[data-execution-books="'+mixed['id']+'"]').click()
    expect(page.locator('#executionBookToken')).to_be_visible()


@pytest.mark.parametrize('width', [390, 1440])
@pytest.mark.parametrize('note', ['', '  Проверена накопительная с начала строительства.  '])
def test_native_book_choice_is_explicit_and_visible_after_readback(mixed, monkeypatch, width, note, tmp_path):
    with browser_page(width) as (page, responses, errors):
        calls = native_routes(page, monkeypatch)
        open_review(page, mixed)
        expect(page.locator('#contractExecutionBooks')).to_contain_text('Прежние книги сохраняются')
        expect(page.locator('#contractExecutionBooks')).to_contain_text('с начала строительства')
        assert books.load(PROJECT)['revision'] == 0
        options = page.locator('#executionBookToken option').all()
        token = next(x.get_attribute('value') for x in options if 'с начала строительства' in x.inner_text())
        page.locator('#executionBookToken').select_option(token)
        page.locator('#executionBooksPreview').click()
        expect(page.locator('#executionBooksSave')).to_be_disabled()
        assert books.load(PROJECT)['revision'] == 0
        page.locator('#executionBooksNote').fill(note)
        page.screenshot(path=str(tmp_path / ('execution-comment-'+str(width)+('-manual' if note else '-empty')+'.png')), full_page=True)
        page.locator('#executionBooksChecked').check()
        expect(page.locator('#executionBooksSave')).to_be_enabled()
        expect(page.get_by_text('Комментарий (необязательно)', exact=True)).to_be_visible()
        page.locator('#executionBooksSave').click()
        expect(page.locator('#contractsMsg')).to_have_attribute('data-source-review-saved', 'true', timeout=15000)
        expect(page.locator('#contractsMsg')).to_be_visible()
        expect(page.locator('#contractsMsg')).to_contain_text('Выбор накопительной сохранён')
        assert books.load(PROJECT)['revision'] == 1
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 1
        sent = next(body['note'] for path, body in calls if path.endswith('/execution-book-confirm'))
        saved = books.load(PROJECT)['events'][0]['payload']['note']
        assert saved == sent
        if note.strip():
            assert saved == note.strip()
        else:
            assert saved.startswith('Автоматическая запись. Выбран источник выполнения с '+CUT+': ')
            assert 0 < len(saved) <= 500
            assert 'Проверена' not in saved and 'проверил' not in saved
        assert sum(path.endswith('/execution-books') for path, _ in calls) == 2
        row = page.evaluate('id=>contractRegister.rows.find(x=>x.id===id)', mixed['id'])
        assert row['completed'] == 500 and row['execution_book_choice']['state'] == 'selected'
        assert not errors and page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_cancel_and_change_do_not_write_or_reuse_previous_confirmation(mixed, monkeypatch):
    with browser_page() as (page, responses, errors):
        calls = native_routes(page, monkeypatch)
        open_review(page, mixed)
        options = page.locator('#executionBookToken option').all()
        values = [x.get_attribute('value') for x in options if x.get_attribute('value')]
        page.locator('#executionBookToken').select_option(values[0])
        page.locator('#executionBooksPreview').click()
        expect(page.locator('#executionBooksSave')).to_be_disabled()
        page.locator('#executionBooksNote').fill('Первый источник проверен.')
        page.locator('#executionBooksChecked').check()
        page.locator('#executionBookToken').select_option(values[1])
        expect(page.locator('#executionBooksSave')).to_have_count(0)
        page.locator('#contractDialogClose').click()
        expect(page.locator('#contractDialog')).not_to_be_visible()
        assert books.load(PROJECT)['revision'] == 0
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 0
        assert not errors


def test_changed_owner_requires_explicit_register_refresh_not_silent_adoption(mixed, monkeypatch):
    original = books.inventory
    def changed(*args, **kwargs):
        value = original(*args, **kwargs)
        value['raw_id'] = 'f'*64
        return value
    monkeypatch.setattr(books, 'inventory', changed)
    with browser_page() as (page, responses, errors):
        calls = native_routes(page, monkeypatch)
        page.locator('#project').fill(PROJECT)
        page.locator('#cut').fill(CUT)
        page.locator('#contractsTab').click()
        page.locator('[data-execution-books="'+mixed['id']+'"]').click()
        expect(page.locator('#executionBooksMsg')).to_contain_text('Обновите реестр')
        expect(page.locator('#executionBooksPreview')).to_have_count(0)
        page.locator('[data-books-register]').click()
        expect(page.locator('#contractDialog')).not_to_be_visible()
        monkeypatch.setattr(books, 'inventory', original)
        page.locator('[data-execution-books="'+mixed['id']+'"]').click()
        expect(page.locator('#executionBookToken')).to_be_visible()
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 0
        assert books.load(PROJECT)['revision'] == 0 and not errors


def prepare_choice(page):
    options = page.locator('#executionBookToken option').all()
    token = next(x.get_attribute('value') for x in options if 'с начала строительства' in x.inner_text())
    page.locator('#executionBookToken').select_option(token)
    page.locator('#executionBooksPreview').click()
    page.locator('#executionBooksNote').fill('Накопительная и область выполнения проверены.')
    page.locator('#executionBooksChecked').check()


def test_default_audit_note_describes_cancellation_and_bounds_unicode_labels():
    with browser_page() as (page, responses, errors):
        value = page.evaluate('''() => ({
          cleared: executionBooksDefaultNote({action:'clear', applies_from:'2026-02-01'}),
          chosen: executionBooksDefaultNote({action:'choose', applies_from:'2026-02-01',
            book:{source:{filename:'🧱'.repeat(500)+'.xlsx',sheet:'Ведомость',source_date:'2026-02-01'},
              period_scope:'construction_lifetime'}})
        })''')
        assert value['cleared'] == 'Автоматическая запись. Ручной выбор источника выполнения отменён с 2026-02-01.'
        assert len(value['chosen']) == 500
        assert not any(0xD800 <= ord(char) <= 0xDFFF for char in value['chosen'])
        assert not errors


def test_native_double_click_writes_only_once(mixed, monkeypatch):
    with browser_page() as (page, responses, errors):
        calls = native_routes(page, monkeypatch)
        open_review(page, mixed)
        prepare_choice(page)
        page.locator('#executionBooksSave').dblclick()
        expect(page.locator('#contractsMsg')).to_have_attribute('data-source-review-saved', 'true', timeout=15000)
        assert books.load(PROJECT)['revision'] == 1
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 1
        assert not errors


def test_lost_committed_reply_requires_reload_and_never_automatically_repeats_write(mixed, monkeypatch):
    with browser_page() as (page, responses, errors):
        calls = native_routes(page, monkeypatch, {'lose_receipt': True})
        open_review(page, mixed)
        prepare_choice(page)
        page.locator('#executionBooksSave').click()
        expect(page.locator('#executionBooksMsg')).to_contain_text('мог сохраниться')
        expect(page.locator('#executionBooksSave')).to_have_count(0)
        assert books.load(PROJECT)['revision'] == 1
        page.locator('[data-books-reload]').click()
        expect(page.locator('#contractExecutionBooks')).to_contain_text('Сейчас выбрана')
        page.locator('#executionBooksPreview').click()
        expect(page.locator('#executionBooksSave')).to_be_disabled()
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 1
        assert not errors


def test_new_source_after_receipt_prevents_green_readback(mixed, monkeypatch):
    with browser_page() as (page, responses, errors):
        calls = native_routes(page, monkeypatch, {'source_after_receipt': True})
        open_review(page, mixed, '2026-02-02')
        prepare_choice(page)
        page.locator('#executionBooksSave').click()
        expect(page.locator('#executionBooksMsg')).to_contain_text('источники или подтверждения уже изменились', timeout=15000)
        expect(page.locator('#executionBooksSave')).to_have_count(0)
        assert page.locator('#contractsMsg').get_attribute('data-source-review-saved') is None
        assert books.load(PROJECT)['revision'] == 1
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 1
        assert not errors


def test_bulk_import_keeps_other_contract_and_allows_separate_explicit_book_choices(mixed, monkeypatch):
    w = openpyxl.load_workbook(io.BytesIO(lifetime_book()))
    w.active['B3'] = 'OTHER'
    out = io.BytesIO(); w.save(out)
    ledgers.store_archive(PROJECT, archive([('other-lifetime.xlsx', out.getvalue())]), '2026-02-02')
    with browser_page() as (page, responses, errors):
        calls = native_routes(page, monkeypatch)
        page.locator('#project').fill(PROJECT)
        page.locator('#cut').fill('2026-02-02')
        page.locator('#contractsTab').click()
        expect(page.locator('#contractsRows tr[data-contract-id]')).to_have_count(2)
        ids = page.evaluate('contractRegister.rows.map(x=>x.id)')
        for index, identifier in enumerate(ids, 1):
            page.locator('[data-execution-books="'+identifier+'"]').click()
            expect(page.locator('#executionBookToken')).to_be_visible()
            prepare_choice(page)
            page.locator('#executionBooksSave').click()
            expect(page.locator('#contractDialog')).not_to_be_visible(timeout=15000)
            expect(page.locator('#contractsMsg')).to_have_attribute('data-source-review-saved', 'true', timeout=15000)
            expect(page.locator('#contractsRows tr[data-contract-id]')).to_have_count(2)
            assert books.load(PROJECT)['revision'] == index
        rows = page.evaluate('contractRegister.rows')
        assert all(row['execution_book_choice']['state']=='selected' and row['completed']==500 for row in rows)
        assert sum(path.endswith('/execution-book-confirm') for path, _ in calls) == 2
        assert not errors


def test_incomplete_annual_shows_quantities_before_preview(mixed, monkeypatch):
    from test_contract_execution_books import annual
    w = openpyxl.load_workbook(io.BytesIO(annual()))
    for cell in ('H9', 'K9', 'N9'):
        w.active[cell].value = None
    content = io.BytesIO()
    w.save(content)
    cut = '2026-02-02'
    ledgers.store_archive(PROJECT, archive([('incomplete.xlsx', content.getvalue())]), cut)
    inventory = books.inventory(PROJECT, mixed['id'], cut)
    candidate = next(x for x in inventory['candidates'] if x['source']['filename']=='incomplete.xlsx')
    assert candidate['summary']['book_quantities']['unknown'] == 1
    with pytest.raises(books.BookProblem, match='Общий итог'):
        books.preview(PROJECT, mixed['id'], cut, book_token=candidate['token'])
    with browser_page(390) as (page, responses, errors):
        calls = native_routes(page, monkeypatch)
        open_review(page, mixed, cut)
        page.locator('#executionBookToken').select_option(candidate['token'])
        expect(page.locator('[data-book-issue]')).to_contain_text('без подтверждённого объёма — 1')
        expect(page.locator('#executionBooksPreview')).to_be_disabled()
        assert not any(path.endswith('execution-book-preview') for path, _ in calls)
        valid = next(x for x in inventory['candidates'] if x['financial_source_complete'])
        page.locator('#executionBookToken').select_option(valid['token'])
        expect(page.locator('[data-book-issue]')).to_have_count(0)
        expect(page.locator('#executionBooksPreview')).to_be_enabled()
        assert not errors
    assert books.load(PROJECT)['revision'] == 0


def test_changed_read_identifies_only_exact_previous_book_without_selecting_it():
    with browser_page() as (page, responses, errors):
        result = page.evaluate("""() => {
          const source={filename:'Тест.xlsx',sheet:'Лист',source_date:'2026-02-01',
            snapshot_id:'2026-02-01-'+'a'.repeat(64),file_sha256:'b'.repeat(64)};
          const book={source,content_token:'c'.repeat(64),raw_id:'raw'};
          const candidate={...book,content_token:'d'.repeat(64),token:'new',financial_source_complete:false,
            summary:{book_quantities:{rows:5,positive:3,zero:0,unknown:2}}};
          const inventory={current:{state:'stale',book,raw_id:'raw',reason:'Нужна проверка'},
            raw_id:'raw',candidates:[candidate],cut:'2026-02-01',server_day:'2026-02-01'};
          const other=[{...candidate,raw_id:'other'},book,...Object.keys(source).map(
            key=>({...candidate,source:{...source,[key]:'other'}}))];
          const misses=other.every(x=>!executionBookReview({...inventory,candidates:[x]}));
          const duplicate=executionBookReview({...inventory,candidates:[candidate,candidate]});
          const host=document.createElement('div');
          host.id='contractExecutionBooks';document.body.append(host);
          const saved=executionBooksCurrent;
          try {
            executionBooksCurrent=()=>true;
            renderExecutionBooks({inventory,token:'',busy:false});
            return [misses,duplicate,host.textContent,host.querySelector('select').value,
                    host.querySelector('select').options[1].text,host.querySelector('#executionBooksPreview').disabled];
          } finally {executionBooksCurrent=saved;host.remove()}
        }""")
        assert result[:2] == [True, None]
        assert 'Файл не изменился' in result[2] and 'Без подтверждённого объёма — 2 из 5' in result[2]
        assert 'Выберите книгу, чтобы увидеть причину' not in result[2]
        assert result[3] == '' and 'Ранее выбрана' in result[4] and result[5]
        assert not errors
