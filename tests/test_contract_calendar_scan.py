import copy
import io

import openpyxl
import pytest
from playwright.sync_api import expect

import developaid_contract_calendar_scan as calendar
import developaid_contract_weekly_download as download
from tests.test_contract_weekly_download import example, SCAN, Delivery, opened, ready, browser_page


def _card():
    dto = example()
    chart = dto['documents'][0]
    chart.update(pages=4, agreement=dict(number='1', date='2026-01-02'))
    chart['scan'].update(kind='agreement', confirmed_at='2026-01-02T10:00:00Z')
    return dto


def test_calendar_picker_requires_a_valid_page_and_posts_only_calendar_fields():
    delivery = Delivery(_card())
    with browser_page(390) as (page, _, errors):
        page.locator('#cut').fill(delivery.value['comparison_export']['cut'])
        opened(page, delivery)
        ready(page)
        picker = page.locator('[data-calendar-picker]')
        picker.locator('summary').click(timeout=5000)
        picker.locator('select').select_option(SCAN)
        for value in ('0', '5', '2.5'):
            picker.locator('input').fill(value)
            expect(picker.locator('button')).to_be_disabled()
        picker.locator('input').fill('3')
        picker.locator('button').click()
        expect(picker.locator('[role=status]')).to_contain_text('Synthetic export source check')
        (name, body), = delivery.exports
        assert name == 'comparison.xlsx' and body['calendar_page'] == 3
        assert body['calendar_scan'] == SCAN and 'weekly_scan' not in body
        assert body['selected_tokens'] == delivery.value['comparison_export']['row_tokens']
        assert not errors


@pytest.mark.parametrize('bad', ['unconfirmed', 'withdrawn', 'foreign', 'future', 'page', 'correction'])
def test_page_is_only_available_after_header_confirmation_for_same_contract(bad):
    dto = _card()
    d = dto['documents'][0]
    meta = dto['comparison_export']
    meta['cut'] = '2026-06-01'
    if bad == 'unconfirmed':
        d['scan']['confirmed_at'] = None
    if bad == 'withdrawn':
        dto['rds_comparison']['schedule_withdrawn'] = True
    if bad == 'foreign':
        d['contract'] = dict(number='Other', date='2026-01-01')
    if bad == 'future':
        d['agreement']['date'] = '2027-01-01'
    if bad == 'correction':
        dto['source_correction'] = dict(id='pending')
    with pytest.raises(download.WeeklyProblem):
        download._source(meta, dto, SCAN, 5 if bad == 'page' else 3)


def test_wrong_code_duplicate_and_blank_date_never_create_a_match(monkeypatch):
    dto = _card()
    rows = [dict(number=str(i), name=f'Выполнение работы {i}') for i in range(1, 7)]
    dto['rds_comparison']['rows'] = rows
    before = copy.deepcopy(dto)
    grid = [[r['number'], r['name'], '01.02.2026', '01.03.2026'] for r in rows]
    grid[0][0] = '2.'
    grid[2][2] = ''
    grid[3][3] = '31.02.2026'
    grid[4][1] = '=1+2'
    monkeypatch.setattr(calendar, '_grid', lambda *args: grid)
    buf = io.BytesIO()
    calendar.audit(dto, b'', SCAN, 3, None).save(buf)
    sheet = openpyxl.load_workbook(buf).active
    assert [sheet.cell(i, 6).value for i in range(6, 12)] == [None]*5+[rows[-1]['name']]
    assert sheet['C10'].data_type == 's'
    assert '№ 1 по названию' in sheet['G6'].value
    assert dto == before


def test_calendar_columns_preserve_name_edges_and_only_threshold_codes(monkeypatch):
    import numpy as np
    image = np.full((220, 800), 201, dtype=np.uint8)
    image[90, 30:32] = [159, 161]
    image[90, 106] = 100
    image[90, 493] = 110
    inputs = []

    def capture(crops, deadline, *, centered):
        inputs.append((centered, crops[0]))
        return ['a', 'b']

    monkeypatch.setattr(calendar, '_read', capture)
    assert calendar._columns(image, [0, 100, 500, 600, 700, 800], [0, 70, 140, 210], None) == [
        ('a',)*4, ('b',)*4]
    assert [flag for flag, crop in inputs] == [True, True, False, False]
    assert inputs[0][1][13, 18:20].tolist() == [0, 255]
    assert inputs[1][1][15, [0, -1]].tolist() == [100, 110]
    assert np.array_equal(inputs[2][1], image[78:132, 516:588])
    assert np.all(image[90, 30:32] == [159, 161])


def test_trailing_ocr_separator_cannot_hide_a_duplicate_or_invent_a_subsection():
    source = dict(number='8.1', name='Проверочная операция')
    def item(code):
        return [code, source['name'], '03.06.2026', '01.07.2026']
    assert next(calendar._review([item('8.1,')], [source]))[5] == source['name']
    for code in ('8,1', '8.1.,', '81', '8.1.1', '8.1;'):
        assert not next(calendar._review([item(code)], [source]))[5]
    assert not any(row[5] for row in calendar._review([item('8.1,'), item('8.1.')], [source]))


@pytest.mark.parametrize('size', [102, 105, 110, 111])
def test_multiline_calendar_keeps_tall_rows_aligned_and_bounded(monkeypatch, size):
    import numpy as np
    from PIL import Image
    image = np.full((300, 800), 255, dtype=np.uint8)
    heights = []

    def tsv(*args, input, **kwargs):
        height = Image.open(io.BytesIO(input)).height // 2
        heights.append(height)
        return calendar.subprocess.CompletedProcess([], 0, stdout=(
            'level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n'
            f'5\t1\t1\t1\t1\t1\t10\t{height+10}\t12\t20\t98\tSecond\n').encode())

    monkeypatch.setattr(calendar.subprocess, 'run', tsv)
    result = calendar._columns(image, [0, 100, 500, 600, 700, 800], [0, 70, 70+size, 130+size], None)
    assert result == [('',)*4, ('Second',)*4]
    assert heights == [max(95, size-10), max(95, size-6), 110, 110]
    with pytest.raises(ValueError):
        calendar._read([image[:107, :120]], None, centered=True)
