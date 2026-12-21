"""Synthetic, explicitly labelled six-column tables."""
import hashlib
import pymupdf as pm
import pytest

import developaid_contract_documents as reader
import developaid_contract_estimate_discovery as discovery
from tests.test_contract_native_nine_column_estimate import _font, _text
from tests.test_contract_new_estimate_stays_pending import OPTIONS, held


def sample(*, title='на выполненные и принятые работы', swapped=False, quantity='2', agreement=False, price_header=None, base=False, annex=False):
    doc = pm.open()
    page = doc.new_page(width=850, height=800)
    page.insert_font(fontname='cyr', fontfile=_font())
    _text(page, 40, 35, 'Приложение № 3. Расчет договорной стоимости '+title)
    if base:
        _text(page, 40, 75, 'Договор подряда № 12 от 02.03.2026')
    if agreement:
        _text(page, 40, 60, 'К дополнительному соглашению № 7 от 01.05.2026')
    xs = [40, 72, 270, 320, 365, 550, 740]
    for y in range(100, 201, 20):
        page.draw_line((xs[0], y), (xs[-1], y))
    for j, x in enumerate(xs):
        page.draw_line((x, 100), (x, 200 if j in (0,1,5,6) else 160))
    headers = ['№ п/п', 'Наименование работ и затрат', 'Ед. изм.', 'Кол-во',
               'Цена за ед. изм., руб., в т. ч. НДС', 'Стоимость, руб., в т. ч. НДС']
    if price_header:
        headers[-2:] = [price_header, 'Стоимость, руб., с НДС']
    if base:
        headers[-2:] = ['Цена за единицу измерения, руб., с НДС', 'Общая стоимость, руб., с НДС']
    if annex:
        headers[-2:] = ['Цена за ед. изм., руб. в т. ч. НДС', 'Стоимость., руб., в т. ч. НДС']
    if swapped:
        headers[-2:] = headers[-2:][::-1]
    for n, row in enumerate([headers, ['1', 'Макет', 'шт', quantity, '15', '30'],
                             ['2', 'Проверка', 'шт', '0', '15', '0'],
                             ['', 'Итого', '', '', '', '30'],
                             ['', 'В том числе НДС', '', '', '', '5']]):
        for x, value in zip(xs, row):
            if value:
                _text(page, x+2, 114+n*20, value)
    raw = doc.tobytes()
    doc.close()
    return raw


@pytest.mark.parametrize('price', ['Цена за ед. изм., руб., с НДС', 'Цена ед. изм., руб., с НДС'])
def test_six_columns_in_agreement_are_total_only(price):
    raw = sample(title='', agreement=True, price_header=price)
    fresh = {**reader.read(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    estimate, = fresh['estimates']
    assert estimate['scope'] == 'full'
    first, zero = estimate['positions']
    assert first['unit_price'] == dict(work=None, material=None, total=15)
    assert first['amount'] == dict(work=None, material=None, total=30)
    assert zero['quantity'] == zero['amount']['total'] == 0
    assert estimate['totals'][0]['amount'] == 30
    old = dict(sha256=fresh['sha256'], pages=1, estimates=[], agreement=fresh['agreement'])
    layout = discovery.native_coverage(raw, 1, [1], [], OPTIONS['estimate_reader'], OPTIONS['composition_reader'])
    layout.pop('full_six_reader_version')
    old['estimate_layout'] = discovery.bound_layout(old, layout)
    assert not discovery.current(old, **OPTIONS)
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    result = held(old, fresh)
    assert discovery.current(result, **OPTIONS)
    assert result['estimates'] == []
    assert result['estimate_discovery']['financial_adoption'] is False


@pytest.mark.parametrize('options', [dict(agreement=False), dict(swapped=True),
                                     dict(title='на завершение работ'), dict(price_header='Цена без НДС')])
def test_unqualified_agreement_layout_is_rejected(options):
    params = dict(title='', agreement=True, price_header='Цена за ед. изм., руб., с НДС')
    assert not reader.read(sample(**{**params, **options}))['estimates']


def test_long_headers_require_full_agreement_and_column_order():
    for swapped in (False, True):
        result = reader.read(sample(title='', agreement=True, base=True, swapped=swapped))
        if swapped:
            assert not result['estimates']
        else:
            estimate, = result['estimates']
            assert estimate['scope'] == 'full'
            assert [p['amount']['total'] for p in estimate['positions']] == [30, 0]


def test_accepted_annex_refresh_keeps_prior_plan_and_preserves_total_only():
    raw = sample(agreement=True)
    fresh = {**reader.read(raw), 'sha256': hashlib.sha256(raw).hexdigest()}
    estimate, = fresh['estimates']
    assert estimate['scope'] == 'accepted'
    first, zero = estimate['positions']
    assert first['amount'] == dict(material=None, work=None, total=30)
    assert first['unit_price'] == dict(material=None, work=None, total=15)
    assert zero['quantity'] == zero['amount']['total'] == 0
    assert estimate['totals'][0]['amount'] == 30
    old = dict(sha256=fresh['sha256'], pages=1, estimates=[], agreement=fresh['agreement'])
    layout = discovery.native_coverage(raw, 1, [1], [], OPTIONS['estimate_reader'], OPTIONS['composition_reader'])
    layout.pop('accepted_six_reader_version')
    old['estimate_layout'] = discovery.bound_layout(old, layout)
    assert not discovery.current(old, **OPTIONS)
    fresh['estimate_layout'] = discovery.bound_layout(fresh, fresh['estimate_layout'])
    result = held(old, fresh)
    assert discovery.current(result, **OPTIONS) and result['estimates'] == []
    assert result['estimate_discovery']['financial_adoption'] is False
    assert result['estimate_discovery']['payload']['estimates'][0]['scope'] == 'accepted'
    result['estimate_layout']['accepted_six_reader_version'] = True
    with pytest.raises(discovery.DiscoveryProblem):
        discovery.current(result, **OPTIONS)


@pytest.mark.parametrize('options', [dict(agreement=False), dict(swapped=True), dict(title=''),
                                     dict(title='на завершение работ'),
                                     dict(title='на выполненные и принятые работы и на завершение работ')])
def test_accepted_header_needs_exact_scope_and_amendment(options):
    assert not reader.read(sample(**{'agreement': True, **options}))['estimates']


def test_accepted_table_caption_in_review_and_export():
    import openpyxl
    import developaid_contract_pending_export as pending
    import developaid_contract_comparison_export as export
    from tests.test_monitor_cumulative_controls import browser_page
    raw = sample(agreement=True)
    item = dict(state='pending', financial_adoption=False, excluded_from_active_calculation=True,
                source=dict(sha256=hashlib.sha256(raw).hexdigest(), filename='test.pdf'),
                estimates=reader.read(raw)['estimates'])
    caption = 'на выполненные и принятые работы по документу'
    book = openpyxl.Workbook()
    pending.append_review_sheet(book, [item], text=export._text, number=export._number, problem=export.ExportProblem)
    page = book[pending.TITLE]
    assert caption in page['C4'].value
    assert page['H6'].value == page['N6'].value == 0
    assert page['L6'].value is page['M6'].value is None
    with browser_page(390) as (browser, response, errors):
        html = browser.evaluate('item=>contractEstimateDiscoveryHtml(item)', item)
        assert caption in html and 'В действующий расчёт эти данные не включены' in html
        assert not errors


def test_missing_accepted_marker_does_not_mask_future_header_version():
    raw = sample(agreement=True)
    old = dict(sha256=hashlib.sha256(raw).hexdigest(), pages=1, estimates=[], agreement={'number': '1'})
    layout = discovery.native_coverage(raw, 1, [1], [], OPTIONS['estimate_reader'], OPTIONS['composition_reader'])
    layout.pop('accepted_six_reader_version')
    layout['equipment_header_version'] = 2
    old['estimate_layout'] = discovery.bound_layout(old, layout)
    with pytest.raises(discovery.DiscoveryProblem):
        discovery.current(old, **OPTIONS)


@pytest.mark.parametrize('title', ['на выполнение дополнительных работ', 'дополнительных работ',
                                   'на дополнительные работы'])
def test_additional_work_annex_stays_pending_on_first_upload(title):
    import developaid_contract_files as files
    raw = sample(title=title, agreement=True, base=True,
                 price_header='Цена за ед. изм., руб., с НДС')
    sha = hashlib.sha256(raw).hexdigest()
    record = files._record(sha, 'table.pdf', raw, '2026-06-02')
    assert not record['estimates'] and '_additional_work_annex' not in record
    item, = discovery.previews([record])
    assert item['estimates'][0]['scope'] == 'additional'
    assert item['position_count'] == 2 and item['financial_adoption'] is False
    assert 'Дополнительные работы' in item['warnings'][0]
    assert not files._editions([record], {})
    assert not files._requires_refresh(record)
    assert discovery.current(record, **OPTIONS)
    assert not discovery.previews([{**record, 'removed_at': '2026-06-03'}])


def test_extra_work_filename_cannot_demote_full_estimate():
    import developaid_contract_files as files
    raw = sample(title='на выполнение основных работ', agreement=True,
                 price_header='Цена за ед. изм., руб., с НДС')
    with pm.open(stream=raw, filetype='pdf') as pdf:
        _text(pdf[0], 40, 260, 'См. Расчет договорной стоимости на выполнение дополнительных работ')
        raw = pdf.tobytes()
    record = files._record(hashlib.sha256(raw).hexdigest(), 'РДС на выполнение дополнительных работ.pdf',
                           raw, '2026-06-02')
    assert len(record['estimates']) == 1 and not discovery.previews([record])
