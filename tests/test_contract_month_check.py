import developaid_contract_rds as r
from developaid_contract_comparison_export import _month_quantity_sheet
from openpyxl import Workbook

def test_months_reconcile_same_month_several_cells():
    e=dict(date_basis='reported_period',start='2025-12-01',end='2025-12-31',work_quantity=12,quantity_kind='increment',id='a')
    def data(*events):
        return r._month_quantities(dict(state='confirmed_quantity',accepted_events=list(events)),15)
    second=dict(e,id='b',work_quantity=3)
    assert data(e,second)=={'2025-12':15}
    for change in (dict(id='a'),dict(preliminary=True),dict(start='2025-11-01'),dict(start='2025-12-31',end='2025-12-01'),dict(work_quantity=0),dict(quantity_kind='total'),dict(work_quantity=4)):
        assert not data(e,dict(second,**change))

def test_month_sheet_keeps_separate_annexes_and_unknown_quantity():
    book=Workbook()
    def source(annex,fact):
        return dict(number='2.1',name='Облицовка',unit='м²',fact_quantity=fact,
            month_check=dict(annex=annex,code='2',months=['2025-10'],volumes={'2025-11':fact} if fact else {}))
    _month_quantity_sheet(book,[source('1',3),source('2',None)])
    sheet=book['ГПР и КС по месяцам']
    assert sheet.max_row==5
    assert sheet['A2'].value=='1' and sheet['A3'].value=='2'
    assert sheet['I2'].value==3 and sheet['H2'].value is None and sheet['I3'].value is None
    assert sheet['H3'].value is None


def test_month_label_distinguishes_installation_and_removal_without_assigning_days():
    edition = dict(number='3', date='2026-03-05')
    estimate = dict(annex='1', scope='full', edition=edition)
    line = dict(code='2', name='Монтаж и демонтаж', date_precision='month', duration_printed=2,
                month_cells=[dict(month='2025-12', label='монтаж'), dict(month='2026-03', label='демонтаж')])
    schedule = dict(month_columns=['2025-12', '2026-01', '2026-02', '2026-03'],
                    source_identity={'edition': edition}, lines=[line])
    position = dict(number='2.1', group=dict(number='2', name=line['name']))
    for action, month in [('Монтаж', '2025-12'), ('Демонтаж', '2026-03')]:
        detail = {}
        note = r._month_scope(dict(position, name=action+' узла'), schedule, estimate, {}, detail)
        assert detail['months'] == [month] and 'Точные даты позиции не установлены' in note
    assert not r._month_scope(dict(position, name='Поставка'), schedule, estimate, {}, {})
    assert not r._month_scope(dict(position, name='Монтаж'), schedule, dict(estimate, edition={}), {}, {})
    assert not r._month_scope(dict(position, name='Монтаж'), dict(schedule, lines=[line, line]), estimate, {}, {})
    assert not r._month_scope(dict(position, name='Монтаж', group=dict(number='2', name='Монтаж')),
                              schedule, estimate, {}, {})
