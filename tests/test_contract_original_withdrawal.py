import pytest

import developaid_contract_files as files
import developaid_contract_withdrawal as withdrawal


def example(monkeypatch):
    stamp = dict(method='visible_edo_text', observations=[dict(sent_mark=True, approved_mark=True,
        quote='ОТПРАВЛЕНО 02.03.25 08:00 УТВЕРЖДЕНО 03.03.25 09:00')])
    contract = dict(number='TEST', date='2025-01-01')
    chart = dict(sha256='a'*64, contract=contract, schedule={'lines': [1]}, gpr_status='accepted')
    old = dict(sha256='b'*64, contract=contract, estimates=[{'scope': 'full'}])
    body = dict(sha256='c'*64, contract=contract, agreement=dict(number='2', date='2025-03-01'),
                pages=1, signature_evidence=stamp)
    annex = dict(body, sha256='d'*64, text='Приложение', estimates=[dict(
        scope='full', annex='1', totals=[dict(kind='overall', checked=True, amount=100)])])
    name = 'Приложение № 2 «График производства работ»'
    body['text'] = (f'5. Стороны пришли к соглашению {name} исключить из состава приложений к Договору, '
                    f'при этом, {name} в редакции от 01.01.2025 утрачивает силу с даты подписания настоящего Соглашения.')
    chart['text'] = 'Приложение № 2 к Договору подряда № TEST от 01.01.2025'
    monkeypatch.setattr(withdrawal, '_page', lambda record, folders: record['text'])
    label = 'Приложение № 1 «Расчет договорной стоимости»'
    body['text'] += (f' Стороны пришли к соглашению {label} к Договору изменить и изложить в новой редакции, '
                     f'прилагаемой к настоящему Соглашению, при этом, {label} в редакции от 01.01.2025 '
                     'утрачивает силу с даты подписания настоящего Соглашения.')
    return [chart, old, annex, body]


def apply_scope(records, cut='2025-03-03', amount=100):
    price = dict(state='known', amount=amount, source=dict(sha256=records[3]['sha256']))
    withdrawal.original_scope(records, [], cut, price)


def test_only_joint_replacement_stops_inheriting_after_visible_approval(monkeypatch):
    records = example(monkeypatch)
    apply_scope(records, '2025-03-02')
    assert all(v[-1] is records[0] for v in files._in_force(records))
    apply_scope(records)
    assert files._schedule_identity(records, '2025-03-03') is None
    assert [r[-1] for r in files._in_force(records)] == [records[0], None]
    assert 'Пункт 5' in records[2]['schedule_withdrawal']['note']


@pytest.mark.parametrize('change', ['missing', 'draft', 'other', 'edition', 'annex', 'removed', 'new', 'total', 'partial', 'no_replacement'])
def test_no_hold_without_exact_basis(monkeypatch, change):
    records = example(monkeypatch)
    chart, old, annex, body = records
    if change == 'missing':
        annex.pop('signature_evidence')
    elif change == 'draft':
        body['signature_evidence']['observations'][0]['approved_mark'] = False
    elif change == 'other':
        body['contract'] = dict(body['contract'], number='OTHER')
    elif change == 'edition':
        body['text'] = body['text'].replace('01.01', '02.01')
    elif change == 'annex':
        chart['text'] = chart['text'].replace('№ 2', '№ 3')
    elif change == 'removed':
        body['removed_at'] = '2025-03-04'
    elif change == 'total':
        annex['estimates'][0]['totals'][0]['amount'] = 99
    elif change == 'partial':
        annex['estimates'][0]['additional_only'] = True
    elif change == 'no_replacement':
        body['text'] = body['text'].replace('изменить', 'сохранить')
    else:
        records.append(dict(chart, sha256='e'*64, agreement=body['agreement']))
    apply_scope(records)
    assert 'schedule_withdrawal' not in annex and 'withdrawal_observed' not in chart


def test_final_act_qualifies_discrepancy_only_after_visible_approval(monkeypatch):
    _, estimate, _, body = example(monkeypatch)
    record = dict(body, agreement=None, text=(
        'Договор подряда № TEST от 01.01.2025 ИТОГОВЫЙ АКТ г. Город «01» марта 2025 года 1. '
        'Подрядчик выполнил в полном объеме Работы, а именно: Монтаж. '
        'Фактические сроки окончания работ 1 марта 2025 года Замечания отсутствуют 2. Настоящий Итоговый Акт'))
    def review(*records, cut='2025-03-03', start='2025-01-01'):
        plan = dict(cut=cut, editions=[dict(estimate_sha256=estimate['sha256'], in_force=True, start=start)])
        return withdrawal.completion_review([estimate, *records], [], plan, cut)
    result = review(record)
    assert result['date'] == '2025-03-01' and result['source'] == record['sha256']
    assert '01.03.2025' in result['note']
    price = '1 250 000 000 (Один миллион двести пятьдесят тысяч) рублей'
    changed = dict(record, text=record['text'].replace('Замечания', price + ' Замечания'))
    warning = review(changed)
    assert '1 250 000 000' in warning['note'] and 'КС-3' in warning['note']
    assert {**warning, 'note': result['note']} == result
    assert not review(changed, cut='2025-03-02')
    assert review(dict(changed, text=changed['text'].replace('1 250 000 000', '1 250 000'))) == result
    assert review(dict(record, text=record['text'] + price)) == result
    assert not withdrawal._act_price_warning('120 000 (аванс не уплачен) рублей')
    assert not withdrawal._act_price_warning('1 000 (Одна тысяча) рублей')
    assert '1 000,30' in withdrawal._act_price_warning('1 000,30 (Один миллион) рублей')
    assert not review(record, cut='2025-03-02')
    assert not review(record, start='2025-03-02')
    assert not review(record, dict(record, sha256='e'*64))
    assert not review(dict(record, removed_at='2025-03-03'))
    assert not review(dict(record, signature_evidence={}))
    for old, new in [('TEST', 'OTHER'), ('1 марта', '2 марта'), ('полном', 'частичном')]:
        assert not review(dict(record, text=record['text'].replace(old, new)))


def test_final_act_review_preserves_missing_and_confirmed_zero(monkeypatch):
    import copy
    import io
    import openpyxl
    import developaid_contract_comparison_export as export
    import developaid_contract_rds as rds
    from tests.test_monitor_cumulative_controls import browser_page

    cut = '2025-03-04'
    act = dict(date='2025-03-01', approved='2025-03-03', source='a'*64, note='Объёмы требуют сверки')
    card = dict(control=dict(completion_review=act), fact=dict(source='ks6a', cut=cut),
                documents=[dict(sha256=act['source'])])
    rows = [dict(name='=Тест <img>', number=str(i), unit='м', contract_quantity=4, fact_quantity=value)
            for i, value in enumerate([None, 0, 2, 4, 6])]
    rows[0]['ks_reporting'] = dict(fact_quantity=0)
    original = copy.deepcopy((card, rows))
    review = rds._completion_differences(card, rows, cut)
    assert [x['completed'] for x in review['rows']] == [None, 0, 2, 6]
    assert review['unknown'] == 1 and (card, rows) == original
    for flag in ('termination', 'performed_positions'):
        assert not rds._completion_differences(dict(card, control=dict(card['control'], **{flag: 1})), rows, cut)
    assert not rds._completion_differences(dict(card, documents=[]), rows, cut)
    assert not rds._completion_differences(card, [rows[3]], cut)
    book = openpyxl.Workbook()
    export._completion_sheet(book, review)
    raw = io.BytesIO()
    book.save(raw)
    sheet = openpyxl.load_workbook(raw)['Сверка итогового акта']
    assert sheet['B3'].data_type == 's' and sheet['E3'].value is None and sheet['E4'].value == 0
    with browser_page(390) as (page, response, errors):
        actual = page.evaluate("""review=>{
          const div=document.createElement('div');
          div.innerHTML=contractActReviewHtml(review);
          return [div.querySelectorAll('img').length,...Array.from(div.querySelectorAll('tbody tr'),tr=>tr.cells[4].textContent)]
        }""", review)
        assert actual == [0, '—', '0', '2', '6'] and not errors


def test_contract_dates_are_display_evidence_only(monkeypatch):
    records = example(monkeypatch)
    body = records[3]
    body['text'] += ' «2.4. Сроки выполнения Работ: - начало Работ – 01.01.2025; - окончание Работ – 28.02.2025.'
    body['terms'] = dict(deadline=dict(value='2025-02-28', clause='2.4'))
    apply_scope(records)
    assert records[2]['schedule_withdrawal']['contract_period'] == dict(
        start='2025-01-01', finish='2025-02-28', clause='2.4')
    assert files._schedule_identity(records, '2025-03-03') is None
    body['terms']['deadline']['value'] = '2025-03-11'
    apply_scope(records)
    assert 'contract_period' not in records[2]['schedule_withdrawal']


def test_withdrawn_chart_shows_contract_period_without_date_prompt():
    from tests.test_monitor_cumulative_controls import browser_page
    from tests.test_contract_relative_gpr_calendar import ROW
    period = dict(start='2025-01-01', finish='2025-02-28', clause='2.4')
    annex = dict(sha256='b'*64, agreement=dict(number='2'),
                 schedule_withdrawal=dict(source='a'*64, contract_period=period))
    state = dict(cut='2025-03-03', withdrawal_sources=['a'*64, 'b'*64])
    with browser_page(390) as (page, responses, errors):
        responses.data['rows'] = [ROW]
        page.locator('#contractsTab').click()
        page.locator('.contract-open').first.click()
        page.locator('#contractGpr > summary').click()
        page.wait_for_function("document.querySelector('#contractGprBody').getAttribute('aria-busy') !== 'true'")
        page.evaluate('([s,d])=>renderContractGpr(s,[],null,[d])', [state, annex])
        body = page.locator('#contractGprBody')
        assert 'Поэтапный график исключён по ДС № 2' in body.inner_text()
        assert '01.01.2025 по 28.02.2025' in body.inner_text()
        assert 'подтверждения начала' not in body.inner_text()
        assert not body.locator('[data-gpr-jump], #contractGprHandover').count()
        assert not errors
