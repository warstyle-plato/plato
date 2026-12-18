from collections import Counter
import json
from openpyxl import Workbook
import developaid_contract_rds as rds
import developaid_contract_comparison_export as export
from developaid_monitor_page import MONITOR_PAGE
from tests import page_blocks


def test_buildings_keep_offsetting_differences_and_distinguish_plan_at_cut():
    def group(code, i, qty):
        line = dict(code=code, name='Вдавливание свай '+code, quantity=qty,
                    start='2026-01-31', finish='2026-02-01',
                    daily_plan={'2026-01-31': 1, '2026-02-01': qty-1})
        return ('8', code, line, [i])

    def row(code, qty):
        event = dict(start='2026-02-01', end='2026-02-28', quantity_kind='increment',
                     preliminary=False, physical_quantity_basis='explicit_quantity',
                     date_basis='reported_period', work_quantity=qty,
                     source=dict(file_sha256='a'*64, sheet='КС', quantity_cell=code+'1'))
        return dict(name='Вдавливание свай '+code, number=code, contract_quantity=qty,
                    fact_quantity=qty, unit='шт',
                    physical_audit=dict(state='confirmed_quantity', accepted_events=[event]))

    groups = [group('A', 0, 3), group('B', 1, 4), ('9', *group('C', 2, 6)[1:])]
    rows = [row('A', 4), row('B', 3), row('C', 5)]
    groups[2][2].update(finish='2026-03-01', daily_plan={'2026-01-31': 2, '2026-03-01': 4})
    data = rds._pile_balance(groups, rows, dict(lines=[g[2] for g in groups]), '2026-02-28')
    assert data['buildings'] == [
        dict(building='8', planned=7, fact=7, quantity=7, scheduled=7, differences=2),
        dict(building='9', planned=2, fact=5, quantity=5, scheduled=6, differences=1)]
    book = Workbook()
    export._pile_balance_sheet(book, data)
    sheet = book['Вдавливание свай']
    assert list(sheet.values)[4][:7] == ('8', 7, 7, 7, 7, 0, 2)
    assert list(sheet.values)[5][:7] == ('9', 2, 5, 6, 5, -1, 1)
    html = page_blocks.run_json('const data='+json.dumps(data)+';',
        'console.log(JSON.stringify({html:contractPileBalance(data)}));', page=MONITOR_PAGE)['html']
    assert 'групп с расхождением РДС и ГПР 2' in html
    assert 'план на дату 2 · по КС 5 шт.' in html


def test_mark_range_requires_every_mark_and_a_single_consistent_schedule():
    positions = [dict(group={'name': 'Вдавливание свай. Корпус 8'}, unit='шт', quantity=1,
                      name=f'Вдавливание свай С{n}.35-10 ГОСТ 12345-2021', number=f'1.{i}')
                 for i, n in enumerate((110, 120, 130), 1)]
    line = dict(name='Вдавливание свай С110.35-10…С130.35-10 ГОСТ 12345-2021, в т.ч бурение',
                code='A', section='Вдавливание свай Корпус 8', unit='шт.', quantity=3,
                daily_plan={'2026-03-01': 3})

    def groups(items, **change):
        return rds._pile_groups(items, {'lines': [dict(line, **change)]}, Counter(A=1), set())

    assert groups(positions)[0][-1] == [0, 1, 2]
    assert not groups(positions[1:])
    assert not groups(positions, section='Вдавливание свай Корпус 9')
    assert not groups(positions, quantity=4)
    assert not groups(positions, name=line['name'].replace('ГОСТ 12345', 'ГОСТ 12346'))
    assert not groups(positions, name='Поставка свай')


def test_no_balance_for_missing_fact_or_duplicate_source():
    line = dict(code='A', name='Вдавливание свай А', start='2026-02-01', finish='2026-02-01',
                daily_plan={'2026-02-01': 2}, quantity=2)
    event = dict(start='2026-02-01', end='2026-02-28', quantity_kind='increment',
                 preliminary=False, physical_quantity_basis='explicit_quantity',
                 date_basis='reported_period', work_quantity=1,
                 source=dict(file_sha256='a'*64, sheet='КС', quantity_cell='B1'))
    row = dict(name=line['name'], number='1', contract_quantity=1, fact_quantity=1, unit='шт',
               physical_audit=dict(state='confirmed_quantity', accepted_events=[event]))
    groups = [('8', 'A', line, [0, 1])]
    for second in (dict(row, number='2'), dict(row, number='2', fact_quantity=None)):
        assert rds._pile_balance(groups, [row, second], dict(lines=[line]), '2026-02-28') is None
