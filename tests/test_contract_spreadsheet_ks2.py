"""Fictional KS2 spreadsheets; no private workbook data or calculated formulas."""
import datetime as dt
import hashlib
import io
import json
import struct

import pytest
from openpyxl import Workbook, load_workbook

import developaid_contract_acts as acts
import developaid_contract_disk_source as disk
import developaid_contract_files as files
import developaid_contract_spreadsheet_acts as ks2
import developaid_monitor_ledgers as ledgers
from test_contract_disk_source import Client, ROW, URL, setup


def workbook(*, offset=0, contractor=ROW['contractor'], contract_date='2026-01-01',
             quantity=2, period=True, companion=True, conflict=False, row=ROW):
    book = Workbook()
    sheet = book.active
    sheet.title = 'Акт'
    for address, value in {
        'A1': 'АКТ О ПРИЕМКЕ ВЫПОЛНЕННЫХ РАБОТ',
        'A2': 'Заказчик:', 'C2': row['customer'],
        'A3': 'Подрядчик:', 'C3': contractor,
        'A4': 'Договор', 'C4': row['contract']+' от '+'.'.join(reversed(contract_date.split('-'))),
        'D6': '№ документа', 'E6': 'Дата составления', 'F6': 'Отчетный период',
        'D8': 7, 'E8': dt.datetime(2026, 2, 1),
    }.items():
        sheet[address] = value
    if period:
        sheet['F7'], sheet['G7'] = 'с', 'по'
        sheet['F8'], sheet['G8'] = dt.datetime(2026, 1, 1), dt.datetime(2026, 1, 31)
    if conflict:
        sheet['A9'], sheet['C9'] = 'Договор', ROW['contract']+' от 03.01.2026'
    # Actual labelled columns and exact vertical merges; no fixed-column guess.
    for col, value in ((1, 'Номер'), (3, 'Наименование работ'), (4, 'Единица измерения'), (5, 'Выполнено работ')):
        sheet.cell(11, col+offset, value)
    for col in (3, 4):
        sheet.merge_cells(start_row=11, start_column=col+offset,
                          end_row=12, end_column=col+offset)
    for col, value in ((1, 'по\nпорядку'), (2, 'позиции по смете'), (5, 'количество'),
                       (6, 'цена за единицу, руб., в т. ч. НДС'), (7, 'стоимость, руб., в т. ч. НДС')):
        sheet.cell(12, col+offset, value)
    for col, value in enumerate((9, '4.8', 'Монтаж учебной конструкции', 'м', quantity, 100, 200), 1):
        sheet.cell(13, col+offset, value)
    sheet.cell(14, 1+offset, 'ИТОГО по Акту')
    sheet.cell(14, 7+offset, 200)
    sheet.cell(15, 1+offset, 'в том числе НДС (22%)')
    sheet.cell(15, 7+offset, 36.07)
    if companion:
        companion_sheet = book.create_sheet('Справка')
        companion_sheet['A1'] = 'СПРАВКА О СТОИМОСТИ ВЫПОЛНЕННЫХ РАБОТ И ЗАТРАТ'
        companion_sheet['A2'], companion_sheet['B2'] = 'Всего к оплате', 999999
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def biff_workbook():
    """Small fictional BIFF8 with real merged ranges, not a renamed XLSX."""
    book = load_workbook(io.BytesIO(workbook(companion=False)))
    sheet = book.active
    def record(kind, payload=b''):
        return struct.pack('<HH', kind, len(payload)) + payload
    def bof(kind):
        return record(0x0809, struct.pack('<HHHHII', 0x0600, kind, 0x0DBB, 1996, 0, 0x0600))
    stream = bof(0x0010)
    for row in sheet:
        for cell in row:
            value = cell.value
            if value is None:
                continue
            r, c = cell.row-1, cell.column-1
            if type(value) in (int, float):
                stream += record(0x0203, struct.pack('<HHHd', r, c, 0, value))
            else:
                if isinstance(value, (dt.datetime, dt.date)):
                    value = value.strftime('%d.%m.%Y')
                stream += record(0x0204, struct.pack('<HHHHB', r, c, 0, len(value), 1)
                                 + value.encode('utf-16le'))
    merges = [(m.min_row-1, m.max_row-1, m.min_col-1, m.max_col-1)
              for m in sheet.merged_cells.ranges]
    stream += record(0x00E5, struct.pack('<H', len(merges))
                     + b''.join(struct.pack('<HHHH', *m) for m in merges)) + record(0x000A)
    title = sheet.title.encode('utf-16le')
    prefix = bof(0x0005)
    offset = len(prefix) + 4 + 8 + len(title) + 4
    return prefix + record(0x0085, struct.pack('<IBBBB', offset, 0, 0, len(sheet.title), 1)+title) \
        + record(0x000A) + stream


@pytest.mark.parametrize('offset', [0, 3])
def test_labelled_merged_columns_and_estimate_number_have_exact_cell_lineage(offset):
    raw = workbook(offset=offset)
    result = ks2.read('Имя от 01.05.2025.xlsx', raw)
    found, = result['acts']
    act = found['act']
    position, = act['positions']
    assert found['contract'] == {'number': ROW['contract'], 'date': '2026-01-01'}
    assert (act['number'], act['date'], act['start'], act['finish']) == (
        '7', '2026-02-01', '2026-01-01', '2026-01-31')
    assert position['row'] == 9 and position['number'] == '4.8'
    assert position['unit'] == 'м' and position['quantity'] == 2
    assert act['total'] == act['table_total'] == 200  # VAT is included, not added again.
    assert position['page'] is None
    source = position['source']
    assert source['file_sha256'] == hashlib.sha256(raw).hexdigest()
    assert source['sheet'] == 'Акт' and source['row'] == 13
    assert source['cells']['number'] == ledgers._cell(2+offset, 13)
    assert source['cells']['name'] == [ledgers._cell(3+offset, 13)]
    assert source['cells']['unit'] == ledgers._cell(4+offset, 13)
    assert source['cells']['quantity'] == ledgers._cell(5+offset, 13)
    assert source['headers']['unit'] == [ledgers._cell(4+offset, 11)]
    assert source['headers']['quantity'] == [ledgers._cell(5+offset, 12)]
    assert source['uncached_formulas'] == []
    assert len(result['acts']) == 1 and result['financial_acceptance'] is False


def test_an_uncached_formula_remains_unread_and_never_becomes_zero():
    raw = workbook(quantity='=1+1')
    record = ks2.document('Акт.xlsx', raw)
    assert record['act']['positions'] == []
    unread, = record['act']['unread_positions']
    assert unread['source']['cells']['quantity'] == 'E13'
    assert unread['source']['formulas'] == {'E13': '=1+1'}
    assert 'Лист «Акт», строка 13' in record['warnings'][0]
    with pytest.raises(disk.DiskSourceProblem, match='непрочитанные позиции'):
        disk.check_ks2({'filename': 'Акт.xlsx'}, raw, ROW)


def test_an_uncached_price_formula_does_not_erase_known_quantity_or_admit_the_book():
    book = load_workbook(io.BytesIO(workbook()))
    book.active['F13'] = '=200/2'
    out = io.BytesIO(); book.save(out)
    record = ks2.document('Акт.xlsx', out.getvalue())
    position, = record['act']['positions']
    assert position['quantity'] == 2 and position['unit_price']['total'] is None
    assert position['source']['uncached_formulas'] == ['F13']
    with pytest.raises(disk.DiskSourceProblem, match='формулы без сохранённого результата'):
        disk.check_ks2({'filename': 'Акт.xlsx'}, out.getvalue(), ROW)


def test_real_biff_xls_keeps_merged_headers_and_the_estimate_position_number():
    record = ks2.document('Акт.xls', biff_workbook())
    act = record['act']
    assert (act['number'], act['date'], act['start'], act['finish']) == (
        '7', '2026-02-01', '2026-01-01', '2026-01-31')
    position, = act['positions']
    assert (position['number'], position['quantity'], position['unit']) == ('4.8', 2, 'м')
    assert position['source']['cells']['number'] == 'B13'
    assert position['source']['cells']['unit'] == 'D13'
    assert record['original_format'] == 'xls'


def test_filename_dates_and_numbers_never_override_the_labelled_act_cells():
    record = ks2.document('КС-2 №99 от 15.11.2025 за апрель 2025.xlsx', workbook())
    act = record['act']
    assert (act['number'], act['date'], act['start'], act['finish']) == (
        '7', '2026-02-01', '2026-01-01', '2026-01-31')
    assert act['source']['date']['cells']['value'] == 'E8'
    assert act['source']['start']['cells']['value'] == 'F8'


def test_conflicting_act_numbers_stay_unknown_instead_of_taking_the_last_label():
    book = load_workbook(io.BytesIO(workbook()))
    book.active['A9'], book.active['C9'] = 'Номер документа', 8
    out = io.BytesIO(); book.save(out)
    raw = out.getvalue()
    assert ks2.document('Акт.xlsx', raw)['act']['number'] is None
    with pytest.raises(disk.DiskSourceProblem, match='номер, дата'):
        disk.check_ks2({'filename': 'Акт.xlsx'}, raw, ROW)


def test_multiple_acts_in_one_book_are_not_flattened_into_one_document(setup):
    book = load_workbook(io.BytesIO(workbook(companion=False)))
    extra = book.copy_worksheet(book.active)
    extra['D8'] = 8
    out = io.BytesIO(); book.save(out)
    with pytest.raises(files.ContractFilesProblem, match='несколько актов'):
        files.store('Fixture', ROW, 'Два акта.xlsx', out.getvalue())
    assert not list(setup[1].rglob('*.xlsx'))


def test_form_labels_not_filename_or_companion_identify_a_ks2_act():
    book = Workbook()
    book.active['A1'] = 'СПРАВКА КС-3'
    out = io.BytesIO(); book.save(out)
    with pytest.raises(ks2.KS2WorkbookProblem, match='не найден акт'):
        ks2.read('КС-2.xlsx', out.getvalue())


@pytest.mark.parametrize('changes', [
    {'contractor': 'ООО «Другой учебный подрядчик»'},
    {'contract_date': '2026-01-02'},
    {'conflict': True},
])
def test_explicit_internal_identity_must_match_before_any_storage(setup, changes):
    with pytest.raises(files.ContractFilesProblem, match='договор|сторон|стороны'):
        files.store('Fixture', ROW, 'Акт.xlsx', workbook(**changes))
    assert not list(setup[1].rglob('*.xlsx')) and not list(setup[1].rglob('*.json'))


def test_missing_reporting_period_is_not_filled_from_act_or_file_date():
    raw = workbook(period=False)
    record = ks2.document('КС-2 январь 2026.xlsx', raw)
    assert record['act']['start'] is None and record['act']['finish'] is None
    with pytest.raises(disk.DiskSourceProblem, match='отчётный период'):
        disk.check_ks2({'filename': 'Акт.xlsx'}, raw, ROW)


def test_native_stage_then_explicit_apply_keeps_original_and_does_not_import_ks6(setup):
    raw = workbook()
    path = '/Экономист/Учебный подрядчик/A-12/КС-2/Акт.xlsx'
    client = Client({path: raw})
    with disk.ns.namespace('Fixture'):
        view = disk.scan('Fixture', URL, '2026-02-02', client=client)
        entry, = view['entries']
        assert entry['family'] == 'ks2' and entry['status'] == 'new'
        staged = disk.stage('Fixture', view['revision'], [entry['id']], client=client)
        ready, = staged['entries']
        assert ready['status'] == 'ready' and ready['proof']['kind'] == 'ks2'
        assert not list(setup[1].rglob('contract_documents/**/*.xlsx'))
        assert ledgers.list_snapshots('Fixture') == []
        applied = disk.apply('Fixture', staged['stage_token'])
        assert applied['entries'][0]['status'] == 'imported'
        folder = files._directory('Fixture', ROW['id'])
        sha = hashlib.sha256(raw).hexdigest()
        assert (folder/(sha+'.xlsx')).read_bytes() == raw
        assert not (folder/(sha+'.pdf')).exists()
        saved = json.loads((folder/(sha+'.json')).read_text())
        assert saved['act']['positions'][0]['number'] == '4.8'
        assert files._requires_refresh(saved) is False
        assert ledgers.list_snapshots('Fixture') == []
        assert disk.apply('Fixture', staged['stage_token'])['entries'][0]['status'] == 'already'
        listed = files.listing('Fixture', ROW['id'], '2026-02-02')
        assert listed['documents'][0]['act']['positions'][0]['source']['cells']['unit'] == 'D13'


def test_same_act_in_pdf_and_spreadsheet_is_counted_once():
    import developaid_contract_documents as documents
    from tests.test_contract_fact_dates_ks6_periods_by_acts import act_pdf
    excel = ks2.document('Акт.xlsx', workbook())
    pdf = documents.read(act_pdf(number='7', date='01.02.2026', start='01.01.2026', finish='31.01.2026',
        rows=(('9', '4.8', 'Монтаж учебной конструкции', 'м', '2', '100,00', '200,00'),), total='200,00'))
    records = [{'sha256': 'a'*64, 'filename': 'Акт.xlsx', 'uploaded_at': '2026-02-02', 'act': excel['act']},
               {'sha256': 'b'*64, 'filename': 'Акт.pdf', 'uploaded_at': '2026-02-03', 'act': pdf['act']}]
    assert len(acts.in_force(records)['copies']) == 1
    accumulated = acts.accumulated(records, '2026-02-04')
    assert sum(p['quantity'] for p in accumulated['positions']) == 2


def test_retained_spreadsheet_refresh_uses_its_original_format_and_keeps_cell_sources(setup, monkeypatch):
    import developaid_contract_documents as documents
    raw = workbook()
    saved = files.store('Fixture', ROW, 'Акт.xlsx', raw)
    folder = files._directory('Fixture', ROW['id'])
    monkeypatch.setattr(ks2, 'READER_VERSION', ks2.READER_VERSION + 1)
    monkeypatch.setattr(documents, 'read', lambda *_a, **_k: pytest.fail('spreadsheet sent to PDF reader'))
    listed = files.listing('Fixture', ROW['id'], '2026-02-02')
    record, = listed['documents']
    assert record['spreadsheet_reader'] == ks2.READER_VERSION
    assert record['act']['positions'][0]['source']['cells']['quantity'] == 'E13'
    assert (folder/(saved['sha256']+'.xlsx')).read_bytes() == raw
    assert not (folder/(saved['sha256']+'.pdf')).exists()


@pytest.mark.parametrize('version', [None, False, -1, 0, 2])
def test_invalid_or_future_spreadsheet_reader_is_refused(version):
    record = {**ks2.document('Акт.xlsx', workbook()), 'spreadsheet_reader': version}
    with pytest.raises(files.ContractFilesProblem, match='Версия разбора книги'):
        files._requires_refresh(record)


def test_excel_original_is_in_the_same_source_guard_as_pdf_originals(setup):
    import developaid_contract_gpr as gpr
    saved = files.store('Fixture', ROW, 'Акт.xlsx', workbook())
    folder = files._directory('Fixture', ROW['id'])
    before = gpr.guard([folder])
    original = folder/(saved['sha256']+'.xlsx')
    original.write_bytes(original.read_bytes()+b'changed')
    assert gpr.guard([folder]) != before


def test_a_work_description_mentioning_an_act_does_not_relabel_another_form():
    book = load_workbook(io.BytesIO(workbook(companion=False)))
    book.active['A1'] = 'НАКОПИТЕЛЬНАЯ ВЕДОМОСТЬ КС-6а'
    book.active['C13'] = 'Составление акта о приемке выполненных работ'
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(ks2.KS2WorkbookProblem, match='не найден акт'):
        ks2.document('КС-2.xlsx', out.getvalue())


def test_spreadsheet_acts_do_not_override_ks6_or_fill_its_unknown_position():
    import copy
    import developaid_contract_fact as fact
    from tests.test_contract_ks6a_unknown_execution import known, unread, two_lines
    book = load_workbook(io.BytesIO(workbook(companion=False)))
    sheet = book.active
    sheet.insert_rows(14)
    for address, value in {'B13': '1', 'C13': 'Монтаж', 'D13': 'м2', 'E13': 100,
        'F13': 100, 'G13': 10000, 'A14': 10, 'B14': '2', 'C14': 'Вторая работа',
        'D14': 'м2', 'E14': 100, 'F14': 100, 'G14': 10000, 'G15': 20000}.items():
        sheet[address] = value
    out = io.BytesIO(); book.save(out); raw = out.getvalue()
    parsed = ks2.document('Учебный акт.xlsx', raw)
    record = {**parsed, 'filename': 'Учебный акт.xlsx', 'sha256': hashlib.sha256(raw).hexdigest()}
    performed = acts.accumulated([record], '2026-11-19')
    assert [position['quantity'] for position in performed['positions']] == [100, 100]
    found = fact.acts({'physical_items': [known(number='1', quantity=15), unread(number='2')]})
    before = copy.deepcopy(found)
    edition = two_lines()
    result = fact.build([edition], edition['sha256'], found, '2026-11-19', performed)
    assert result['source'] == 'ks6a' and result['total'] is None and result['known_total'] == 1500
    observed, = result['rds_positions']
    assert observed['index'] == 0 and observed['work_quantity'] == 15
    assert result['rds_unread'][0]['index'] == 1
    assert all(source['source'].get('file_sha256') != record['sha256'] for source in observed['sources'])
    assert found == before


def test_legacy_missing_act_start_remains_unknown():
    import developaid_contract_fact as fact
    parsed = ks2.document('Учебный акт.xlsx', workbook())
    parsed['act']['start'] = None
    parsed['act']['source'].pop('start')
    record = {**parsed, 'filename': 'Учебный акт.xlsx', 'sha256': 'a'*64}
    performed = acts.accumulated([record], '2026-02-02')
    assert performed['positions'][0]['parts'][0]['start'] is None
    assert fact.from_acts(performed)[0]['start'] is None
    legacy = dict(performed['positions'][0]['parts'][0])
    legacy.pop('start')
    performed['positions'][0]['parts'] = [legacy]
    assert fact.from_acts(performed)[0]['start'] is None


@pytest.mark.parametrize('has_start', [False, True])
def test_printed_start_does_not_change_period_end_cutoff_or_edition_pricing(has_start):
    import copy
    import developaid_contract_fact as fact
    from tests.test_contract_ks6a_primary_fact import EDITION
    book = load_workbook(io.BytesIO(workbook(companion=False)))
    for address, value in {'B13': '1', 'C13': 'Монтаж', 'D13': 'м2',
        'F8': dt.datetime(2026, 1, 1) if has_start else None}.items():
        book.active[address] = value
    out = io.BytesIO(); book.save(out); raw = out.getvalue()
    parsed = ks2.document('Учебный акт.xlsx', raw)
    record = {**parsed, 'filename': 'Учебный акт.xlsx', 'sha256': hashlib.sha256(raw).hexdigest()}
    prior, current = copy.deepcopy(EDITION), copy.deepcopy(EDITION)
    current.update(sha256='b'*64, date='2026-01-15', title='Новая редакция')
    position = current['estimates'][0]['positions'][0]
    position['unit_price'] = {'work': 500, 'material': 0, 'total': 500}
    position['amount'] = {'work': 50000, 'material': 0, 'total': 50000}
    performed = acts.accumulated([record], '2026-01-31')
    result = fact.build([prior, current], current['sha256'], None, '2026-01-31', performed)
    assert result['source'] == 'ks2' and result['total'] == 1000
    assert result['positions'][0]['edition'] == 'Новая редакция'
    observed, = result['rds_positions']
    event, = observed['reporting_events']
    assert event['end'] == '2026-01-31'
    assert event['start'] == ('2026-01-01' if has_start else None)
    assert event['date_basis'] == ('reported_period' if has_start else 'document_observation')
    before_end = acts.accumulated([record], '2026-01-30')
    assert before_end['positions'] == [] and before_end['later'] == 1
    earlier = fact.build([prior, current], current['sha256'], None, '2026-01-30', before_end)
    assert earlier['total'] is None and earlier['rds_positions'] == []


def test_spreadsheet_source_comment_is_bounded_and_does_not_invent_lineage():
    import copy
    import developaid_contract_rds as rds
    source = {'filename': 'Учебный акт.xlsx', 'sheet': 'Акт', 'row': 13,
              'file_sha256': 'a'*64, 'sha256': 'a'*64, 'cells': {'quantity': 'E13'}}
    evidence = {'source': source, 'start': '2026-01-01', 'end': '2026-01-31'}
    for changes in ({'sha256': 'b'*64}, {'cells': {'quantity': 'E14'}}, {'sheet': ''}):
        assert rds._spreadsheet_fact_sources([{**evidence, 'source': {**source, **changes}}]) == ''
    many = [{**copy.deepcopy(evidence), 'source': {**source, 'filename': 'Учебный акт '+str(i)+'.xlsx'}}
            for i in range(200)]
    before = copy.deepcopy(many)
    comment = rds._spreadsheet_fact_sources(many)
    assert len(comment) < 12500 and 'Дополнительные источники сохранены' in comment
    assert 'Учебный акт 0.xlsx' in comment and many == before


@pytest.mark.parametrize('name', ['КС-2.xlsx', 'Акт.xlsx', 'КС-2.xls'])
def test_disk_routes_by_sheet_and_preserves_original(setup, name):
    raw = biff_workbook() if name.endswith('.xls') else workbook()
    client = Client({'/Экономист/Учебный подрядчик/A-12/КС-2/'+name: raw})
    with disk.ns.namespace('Fixture'):
        view = disk.scan('Fixture', URL, '2026-02-02', client=client)
        entry, = view['entries']
        staged = disk.stage('Fixture', view['revision'], [entry['id']], client=client)
        ready, = staged['entries']
        assert ready['status'] == 'ready' and ready['proof']['kind'] == 'ks2'
        assert disk.apply('Fixture', staged['stage_token'])['entries'][0]['status'] == 'imported'
        original = hashlib.sha256(raw).hexdigest()+'.'+name.split('.')[-1]
        assert (files._directory('Fixture', ROW['id'])/original).read_bytes() == raw


def combined_act(*, offset=0, reference='По договору', wrong=False, serial=None):
    book = load_workbook(io.BytesIO(workbook(offset=offset)))
    sheet = book.active
    sheet.merge_cells(start_row=11, start_column=5+offset, end_row=11, end_column=7+offset)
    sheet.cell(11, 8+offset, reference)
    sheet.cell(12, 8+offset, 'кол-во')
    sheet.cell(12, 9+offset, 'стоимость, руб.')
    sheet.cell(13, 8+offset, 700)
    sheet.cell(13, 9+offset, 90000)
    sheet.cell(13, 1+offset).value = serial
    if wrong:
        sheet.cell(12, 7+offset).value = 'остаток'
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize('offset,reference', [(0,'По договору'), (2,'Сметный расчёт'), (0,'Сметный объём')])
def test_act_uses_only_labelled_current_values_with_reference_columns(offset, reference):
    raw = combined_act(offset=offset, reference=reference)
    act = ks2.document('Combined.xlsx', raw)['act']
    assert len(act['positions']) == 1
    position = act['positions'][0]
    assert position['number'] == '4.8' and position['quantity'] == 2
    assert position['source']['row_basis'] == 'worksheet_row'
    assert position['source']['row'] == 13
    assert position['source']['cells']['quantity'] == ('G13' if offset else 'E13')
    assert position['amount']['total'] == act['total'] == 200
    assert not act['unread_positions']


def test_combined_act_rejects_mislabeled_cost_and_retains_size_bound(monkeypatch):
    with pytest.raises(ks2.KS2WorkbookProblem, match='графы'):
        ks2.document('Combined.xlsx', combined_act(wrong=True))
    monkeypatch.setattr(ks2, 'MAX_PREVIEW_BYTES', 300)
    with pytest.raises(ks2.KS2WorkbookProblem, match='размер'):
        ks2.document('Combined.xlsx', combined_act(serial=3))


@pytest.mark.parametrize('quantity,cost', [(7,None), (None,0), (0,0)])
def test_no_serial_preserves_incomplete_line_or_explicit_zero(quantity, cost):
    book = load_workbook(io.BytesIO(combined_act()))
    sheet = book.active
    sheet.insert_rows(14)
    for col, value in enumerate((None, '4.9', 'Дополнительная позиция', 'м', quantity, 100, cost), 1):
        sheet.cell(14, col, value)
    out = io.BytesIO()
    book.save(out)
    act = ks2.document('Combined.xlsx', out.getvalue())['act']
    rows = act['positions'] if quantity == cost == 0 else act['unread_positions']
    found = next(x for x in rows if x['number'] == '4.9')
    assert found['source']['row'] == 14
    if quantity == cost == 0:
        assert found['quantity'] == found['amount']['total'] == 0


def test_combined_group_without_serial_needs_numbered_child():
    book = load_workbook(io.BytesIO(combined_act()))
    sheet = book.active
    sheet.insert_rows(13)
    for col, value in enumerate((None, '4', 'Группа', None, 0, None, 0), 1):
        sheet.cell(13, col, value)
    for number, expected in [('4.8', 0), ('5.8', 1)]:
        sheet['B14'] = number
        out = io.BytesIO()
        book.save(out)
        act = ks2.document('Combined.xlsx', out.getvalue())['act']
        assert len(act['unread_positions']) == expected
        assert len(act['positions']) == 1


def test_current_act_section_without_serial_disambiguates_identical_numbers():
    import developaid_contract_fact as fact
    book = load_workbook(io.BytesIO(combined_act()))
    sheet = book.active
    sheet.insert_rows(13)
    for col, value in enumerate((None, '-', 'Раздел 2. Сети', None, 0, None, 0), 1):
        sheet.cell(13, col, value)
    out = io.BytesIO()
    book.save(out)
    act = ks2.document('Combined.xlsx', out.getvalue())['act']
    p = act['positions'][0]
    assert p['section'] == 'Раздел 2. Сети'
    assert p['source']['current_act_group'] == 'E11'
    row = {**p, 'act_section': p['section']}
    wrong = {**p, 'section': 'Раздел 1. Сети'}
    correct = {**p, 'unit': 'м.'}
    estimates = [{'positions': [wrong, correct]}]
    assert fact.match(row, estimates) == (0, 1, 'number')
    for change in ({'unit': 'м2'}, {'act_section': ''}, {'name': 'Другая работа'}):
        assert isinstance(fact.match({**row, **change}, estimates), str)
    estimates[0]['positions'].append(correct)
    assert isinstance(fact.match(row, estimates), str)
    estimates[0]['positions'] = [correct]
    estimates[0]['structure'] = [{**correct, 'source_only_unknown': True}]
    assert isinstance(fact.match(row, estimates), str)


@pytest.mark.parametrize('other', [None, 'Раздел 2. Другой корпус'])
def test_combined_acts_never_inherit_section_from_another_act(other):
    import developaid_contract_fact as fact
    records = []
    for n, section in enumerate(('Раздел 2. Сети', other), 1):
        book = load_workbook(io.BytesIO(combined_act()))
        sheet = book.active
        sheet['D8'] = n
        if section:
            sheet.insert_rows(13)
            sheet['C13'] = section
        out = io.BytesIO()
        book.save(out)
        record = ks2.document('Combined.xlsx', out.getvalue())
        record['sha256'] = hashlib.sha256(out.getvalue()).hexdigest()
        records.append(record)
    performed = acts.accumulated(records, '2026-03-01')
    assert len(performed['positions']) == 2
    inputs = fact.from_acts(performed)
    assert len(inputs) == 2
    target = [{'positions': [records[0]['act']['positions'][0]]}]
    assert sum(isinstance(fact.match(x, target), tuple) for x in inputs) == 1


def test_blocked_book_can_show_separate_act_volumes_without_promoting_fact():
    import copy
    import developaid_contract_rds as rds
    book = load_workbook(io.BytesIO(combined_act()))
    sheet = book.active
    sheet.insert_rows(13)
    sheet['C13'] = 'Раздел 2. Сети'
    out = io.BytesIO()
    book.save(out)
    record = ks2.document('Combined.xlsx', out.getvalue())
    record['sha256'] = hashlib.sha256(out.getvalue()).hexdigest()
    cut = '2026-03-01'
    performed = acts.accumulated([record], cut)
    fact = dict(cut=cut, source=None, source_incomplete=True, note='Проверьте выбор',
                act_evidence=performed['evidence'])
    listed = dict(fact=fact, performed=performed)
    document = dict(sha256='a'*64, estimates=[dict(positions=record['act']['positions'])])
    current = dict(estimate_sha256=document['sha256'], date='2026-01-01')
    original = copy.deepcopy(listed)
    def review():
        return rds._act_volume_review(listed, current, document, cut)
    item = review()[0]['items'][0]
    assert (item['cell'], item['quantity'], item['review']) == ('E14', 2, '')
    assert listed == original
    fact['source'] = 'ks6a'
    assert review() is None
    fact['source'] = None
    current['date'] = '2026-01-10'
    assert review() is None
    current['date'] = '2026-01-01'
    part = performed['positions'][0]['parts'][0]
    for bad_cell in ('E15', 'F14'):
        part['source']['cells']['quantity'] = bad_cell
        assert review() is None
    part['source']['cells']['quantity'] = 'E14'
    performed['positions'][0]['parts'].append(copy.deepcopy(part))
    assert review() is None


def _variant_header(*, wide=False, extra=None, label='позиции по расчёту'):
    book = load_workbook(io.BytesIO(workbook()))
    sheet = book.active
    if wide:
        sheet.unmerge_cells('D11:D12')
        sheet.move_range('E11:G15', cols=1)
        sheet.merge_cells('D11:E12')
        sheet.merge_cells('F11:H11')
        sheet['K12'] = 'исправлена нумерация по порядку'
        sheet['E13'] = extra
        sheet['C16'], sheet['E16'] = 'ДАВАЛЬЧЕСКИЙ МАТЕРИАЛ', 'Кол-во'
        sheet['E17'] = 999
    else:
        sheet.merge_cells('E11:G11')
        sheet['B12'] = label
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


@pytest.mark.parametrize('wide', [False, True])
def test_printed_estimate_and_wide_unit_headers_keep_actual_cells(wide):
    act = ks2.document('Act.xlsx', _variant_header(wide=wide))['act']
    position, = act['positions']
    assert position['number'] == '4.8' and position['quantity'] == 2
    assert position['unit'] == 'м' and position['amount']['total'] == act['total'] == 200
    assert not act['unread_positions']
    source = position['source']
    assert source['headers']['unit'] == ['D11']
    assert source['headers']['number'] == ['B12']
    assert source['cells']['quantity'] == ('F13' if wide else 'E13')
    assert 'current_act_group' not in source


def test_new_header_variants_do_not_guess_extra_values_or_reference_numbers():
    with pytest.raises(ks2.KS2WorkbookProblem, match='вне подтверждённых'):
        ks2.document('Act.xlsx', _variant_header(wide=True, extra=7))
    with pytest.raises(ks2.KS2WorkbookProblem, match='не распознаны'):
        ks2.document('Act.xlsx', _variant_header(label='позиции по накладной'))


@pytest.mark.parametrize('subtotal,amount', [('Итого по разделу', 200), ('Итого', None)])
def test_wide_unit_conflict_after_subtotal_blocks_the_act(subtotal, amount):
    book = load_workbook(io.BytesIO(_variant_header(wide=True)))
    sheet = book.active
    sheet.insert_rows(14, 2)
    sheet['A14'], sheet['H14'] = subtotal, amount
    for col, value in enumerate((10, '4.9', 'Монтаж трубы', 'м', 'шт', 3, 10, 30), 1):
        sheet.cell(15, col, value)
    sheet['H16'] = 230
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(ks2.KS2WorkbookProblem, match='вне подтверждённых'):
        ks2.document('Act.xlsx', out.getvalue())


def test_compact_preview_keeps_all_evidence_at_the_exact_utf8_limit(monkeypatch):
    raw = combined_act()
    preview = ks2.read('Акт.xlsx', raw)
    encoded = json.dumps(preview, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
    assert len(encoded) < len(json.dumps(preview, ensure_ascii=False).encode())
    monkeypatch.setattr(ks2, 'MAX_PREVIEW_BYTES', len(encoded))
    assert ks2.read('Акт.xlsx', raw) == preview
    monkeypatch.setattr(ks2, 'MAX_PREVIEW_BYTES', len(encoded)-1)
    with pytest.raises(ks2.KS2WorkbookProblem, match='размер'):
        ks2.read('Акт.xlsx', raw)


@pytest.mark.parametrize('unit,ending', [('п.м.', ''), ('пог. м', ' - - -'), ('п.м.', ' - - -')])
def test_combined_linear_metres_preserve_building_and_unique_section(unit, ending):
    import developaid_contract_fact as fact
    heading = 'Раздел 3. Сети. Корпус 2'
    row = dict(number='3.2', name='Монтаж трубы', unit=unit, act_section=heading,
               source=dict(current_act_group='E11', sheet='Акт'))
    target = dict(number='3.2', name='Монтаж трубы', unit='пог. м', section=heading+ending)
    other = dict(target, section='Раздел 3. Сети. Корпус 1'+ending)
    def match(*positions):
        return fact.match(row, [dict(positions=positions)])
    assert match(other, target) == (0, 1, 'number')
    assert isinstance(match(other), str)
    assert isinstance(match(target, dict(target, section=heading)), str)
    for change in (dict(section=heading+' - - 0'), dict(unit='100 пог. м'),
                   dict(unit='п.м./ч'), dict(name='Монтаж арматуры'), dict(number='3.3')):
        assert isinstance(match(dict(target, **change)), str)


@pytest.mark.parametrize('form', ['ответственностью', 'отвественностью'])
def test_spreadsheet_two_explicit_contractor_names_must_both_match(form):
    value = f'Общество с ограниченной {form} "Учебный подрядчик" (ООО «Учебный подрядчик»)'
    record = ks2.document('КС-2.xlsx', workbook(contractor=value))
    ks2.require_identity(record, ROW)
    assert record['spreadsheet_identity']['contractor'] == value
    for wrong in (dict(ROW, contract_date='2026-01-03'), dict(ROW, customer='ООО «Другой»'),
                  dict(ROW, contract='B-12'), dict(ROW, contractor='ООО «Иной»')):
        with pytest.raises(ks2.KS2WorkbookProblem):
            ks2.require_identity(record, wrong)
    for conflict in (value.replace('"Учебный подрядчик"', '"Иной"'),
                     value.replace('«Учебный подрядчик»', '«Иной»'), value + ' / филиал'):
        other = ks2.document('КС-2.xlsx', workbook(contractor=conflict))
        with pytest.raises(ks2.KS2WorkbookProblem):
            ks2.require_identity(other, ROW)


def _split_book(broken=None):
    book = load_workbook(io.BytesIO(workbook()))
    sheet = book.active
    for col, title in enumerate(('Кол-во материалов', 'Кол-во СМР',
            'Цена материалов за ед. изм., с НДС, руб.', 'Цена СМР за ед. изм., с НДС, руб.',
            'Стоимость материалов, с НДС, руб.', 'Стоимость СМР, с НДС, руб.',
            'Общая стоимость, с НДС, руб.'), 5):
        sheet.cell(11, col).value = title
        sheet.merge_cells(start_row=11, end_row=12, start_column=col, end_column=col)
    sheet['L11'] = 'Сметный расчет'
    sheet.merge_cells('L11:R11')
    for col, text in enumerate(('Кол-во', 'Цена материалов', 'Цена СМР', 'Цена',
                                'Стоимость материалов', 'Стоимость СМР', 'Общая стоимость'), 12):
        sheet.cell(12, col).value = text
    for col, val in enumerate((3, 2, 20, 70, 60, 140, 200, 30, 20, 70, 90, 600, 2100, 2700), 5):
        sheet.cell(13, col).value = val
    sheet['G14'], sheet['K14'], sheet['R14'], sheet['S14'] = None, 200, 2700, 2500
    sheet['I14'], sheet['J14'] = 60, 140
    if broken == 'merge':
        sheet.unmerge_cells('L11:R11')
    if broken == 'label':
        sheet['K11'] = 'Остаток'
    if broken == 'blank':
        sheet['K14'] = None
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def test_split_work_act_never_uses_estimate_or_remaining_balance():
    act = ks2.document('Combined.xlsx', _split_book())['act']
    pos, = act['positions']
    assert (pos['quantity_material'], pos['quantity']) == (3, 2)
    assert pos['amount'] == dict(material=60, work=140, total=200)
    assert pos['source']['cells']['money'] == ['G13', 'H13', 'I13', 'J13', 'K13']
    assert act['total'] == act['table_total'] == 200
    assert ks2.document('Combined.xlsx', _split_book('blank'))['act']['total'] is None


@pytest.mark.parametrize('bad', ['merge', 'label'])
def test_split_work_act_rejects_unclear_boundary(bad):
    with pytest.raises(ks2.KS2WorkbookProblem):
        ks2.document('Combined.xlsx', _split_book(bad))


@pytest.mark.parametrize('label', ['Итого по странице', 'Всего работ:', 'Итого по акту'])
def test_split_book_cannot_end_before_last_position(label):
    book = load_workbook(io.BytesIO(_split_book()))
    sheet = book.active
    sheet.insert_rows(14, 2)
    sheet['A14'], sheet['K14'] = label, 200
    for col in range(1, 12):
        sheet.cell(15, col).value = sheet.cell(13, col).value
    sheet['A15'], sheet['K16'] = 10, 400
    out = io.BytesIO()
    book.save(out)
    with pytest.raises(ks2.KS2WorkbookProblem):
        ks2.document('Combined.xlsx', out.getvalue())


@pytest.mark.parametrize('work,price,amount,basis', [
    ('-', 100, 200, 'material'), (None, 100, 200, 'work'), (0, 100, 200, 'work'),
    ('-', 100, 300, 'work'), ('-', 0, 200, 'work'),
    ('-', 100, 200.01, 'material'), ('-', 100, 200.02, 'work'),
])
@pytest.mark.parametrize('title', ['Количество', 'Количество СМР', 'Кол-во работ', 'Количество по смете'])
def test_single_quantity_with_explicit_material_cost_and_work_dashes(work, price, amount, basis, title):
    book = load_workbook(io.BytesIO(workbook()))
    sheet = book.active
    sheet['E11'] = title
    if title != 'Количество':
        basis = 'work'
    sheet.merge_cells('E11:E12')
    for col, label in [(6, 'Стоимость ед. изм. с НДС, руб.'), (8, 'Стоимость всего с НДС, руб.')]:
        sheet.cell(11, col).value = label
        sheet.merge_cells(start_row=11, end_row=11, start_column=col, end_column=col+1)
        sheet.cell(12, col).value = 'материалы, оборудование, инвентарь, (МТР)'
        sheet.cell(12, col+1).value = 'СМР/ПНР'
    sheet['F13'], sheet['G13'], sheet['H13'], sheet['I13'] = price, work, amount, work
    sheet['G14'], sheet['H14'] = None, amount
    out = io.BytesIO()
    book.save(out)
    act = ks2.document('delivery.xlsx', out.getvalue())['act']
    pos, = act['positions']
    assert pos['quantity_basis'] == basis and pos['quantity'] == 2
    assert pos['quantity_material'] == (2 if basis == 'material' else None)
    assert pos['amount']['total'] == amount


def test_document_compacts_repeated_combined_source_without_losing_cells(monkeypatch):
    book = load_workbook(io.BytesIO(combined_act(serial=9)))
    sheet = book.active
    sheet.insert_rows(14, 30)
    for i in range(14, 44):
        for col, v in enumerate((i, f'5.{i}', 'Тестовая труба', 'м', 0, 100, 0), 1):
            sheet.cell(i, col, v)
    out = io.BytesIO()
    book.save(out)
    name, raw = 'Combined.xlsx', out.getvalue()
    full = ks2.read(name, raw)
    original = ks2.document(name, raw)
    compact = ks2._compact_preview(full)

    def size(obj):
        return len(json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode())

    assert size(full) > size(compact) >= size(full) / 2
    monkeypatch.setattr(ks2, 'MAX_PREVIEW_BYTES', size(compact))
    with pytest.raises(ks2.KS2WorkbookProblem, match='размер'):
        ks2.read(name, raw)
    restored = ks2.document(name, raw)
    assert restored == original
    rows = restored['act']['positions']
    assert len(rows) == 31 and rows[-1]['source']['cells']['quantity'] == 'E43'
    rows[-1]['source']['headers']['quantity'].clear()
    assert rows[0]['source']['headers']['quantity']
    monkeypatch.setattr(ks2, 'MAX_PREVIEW_BYTES', size(compact)-1)
    with pytest.raises(ks2.KS2WorkbookProblem, match='размер'):
        ks2.document(name, raw)


@pytest.mark.parametrize('variant', ['pair', 'blank', 'conflict', 'duplicate', 'other_column', 'formula'])
def test_act_agreement_is_only_a_reference(variant):
    book = load_workbook(io.BytesIO(workbook()))
    sheet = book.worksheets[0]
    sheet['B9'], sheet['B10'] = 'Дополнительное соглашение', 'Дата'
    sheet['D9'], sheet['D10'] = 8, dt.datetime(2026, 1, 14)
    if variant == 'blank':
        sheet['D9'] = None
    elif variant == 'conflict':
        sheet['E9'] = 9
    elif variant == 'duplicate':
        sheet['A5'] = 'Дополнительное соглашение'
    elif variant == 'other_column':
        sheet['E10'], sheet['D10'] = sheet['D10'].value, None
    elif variant == 'formula':
        sheet['D9'] = '=4+4'
    out = io.BytesIO()
    book.save(out)
    doc = ks2.document('act.xlsx', out.getvalue())
    assert doc['agreement'] is None
    assert doc['act']['number'] == '7'
    expected = {'number': '8', 'date': '2026-01-14', 'cells': {'number': 'D9', 'date': 'D10'}}
    assert doc['act'].get('agreement_reference') == (expected if variant == 'pair' else None)


def test_retained_cost_review_only_in_card_with_verified_original(setup):
    raw = _split_book()
    saved = files.store('Fixture', ROW, 'Акт.xlsx', raw)
    folder = files._directory('Fixture', ROW['id'])
    path = folder / (saved['sha256']+'.json')
    old = json.loads(path.read_bytes())
    assert ks2.distant_cost_row(old) is None
    act = old['act']
    position, = act['positions']
    source = position['source']
    source.pop('current_act_group')
    source['cells']['money'] = ['P13', 'Q13', 'R13']
    position['amount']['total'] = act['total'] = act['table_total'] = 2700
    metadata = json.dumps(old).encode()
    path.write_bytes(metadata)
    for _ in range(2):
        view = files.listing('Fixture', ROW['id'], '2026-02-02')
        item, = view['documents']
        warning = item['warnings'][0]
        assert all(token in warning for token in ('2 700,00 ₽', '200,00 ₽', 'R13', 'K13'))
        assert item['act'] == act
        assert path.read_bytes() == metadata
    assert ks2.compare_retained_cost(old, raw+b'changed') is None
    position['amount']['total'] = 200
    assert ks2.compare_retained_cost(old, raw) is None
    position['amount']['total'] = 2700
    act['number'] = 'other'
    assert ks2.compare_retained_cost(old, raw) is None
