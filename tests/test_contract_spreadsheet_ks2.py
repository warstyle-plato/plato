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
