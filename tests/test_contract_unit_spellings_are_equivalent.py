"""Whole-unit aliases preserve quantities, identities, unknowns and source text."""
import copy
import io

import openpyxl
import pytest

import developaid_contract_comparison_export as export
import developaid_contract_fact as fact
import developaid_contract_schedule_links as links
from developaid_contract_detail_history import compose, normalize_unit
from tests.test_contract_detail_history import period, source as detail_source, view
from tests.test_contract_rds_projection import card, edition
from tests.test_statement_union import row, source, union


def estimate(unit='шт', *, number='1.1', name='Монтаж оборудования'):
    return [{'scope':'full','positions':[{'number':number,'name':name,'unit':unit,'quantity':2}]}]


@pytest.mark.parametrize('left,right', [
    ('шт.', 'шт'), ('ШТ.', 'шт'), ('  шт.  ', 'шт'), ('шт.', 'штук'),
    ('компл.', 'компл.'), ('комп.', 'комп.'), ('ед.', 'ед.'),
])
def test_only_known_whole_unit_spellings_match_without_changing_sources(left, right):
    act = {'number':'1.1','name':'Монтаж оборудования','unit':left,'quantity':2}
    estimates = estimate(right)
    before = copy.deepcopy((act, estimates))
    assert fact.match(act, estimates) == (0,0,'number')
    assert normalize_unit(left) == normalize_unit(right)
    assert normalize_unit(normalize_unit(left)) == normalize_unit(left)
    assert (act, estimates) == before


@pytest.mark.parametrize('left,right', [
    ('100 шт.', 'шт'), ('тыс. шт.', 'шт'), ('1000 шт', 'шт.'),
    ('шт./м', 'шт'), ('шт/м', 'шт'), ('шт.-час', 'шт'), ('шт..', 'шт'),
    ('усл. шт.', 'шт'), ('компл.', 'шт'), ('комп.', 'компл.'),
    ('ед.', 'шт'), ('ед.', 'ед'), ('руб.', 'руб'), ('р.', 'руб.'),
    ('м.', 'м'), ('т.', 'т'), ('кг', 'т'), ('условная.ед.', 'условнаяед'),
])
def test_factors_compounds_currency_and_unknown_punctuation_are_not_guessed(left, right):
    assert normalize_unit(left) != normalize_unit(right)
    reason = fact.match({'number':'1.1','name':'Монтаж оборудования','unit':left}, estimate(right))
    assert isinstance(reason, str) and 'измеряется' in reason


def test_a_matching_unit_does_not_disambiguate_repeated_number_or_conflicting_name():
    act = {'number':'1.1','name':'Монтаж оборудования','unit':'шт.'}
    repeated = estimate() + estimate()
    assert isinstance(fact.match(act, repeated), str)
    conflicting = [{'positions':[*estimate()[0]['positions'],
        {'number':'2','name':'Другой монтаж','unit':'шт','quantity':2}]}]
    reason = fact.match({**act,'name':'Другой монтаж'}, conflicting)
    assert isinstance(reason, str) and 'Номер указывает' in reason
    assert isinstance(fact.match({**act,'number':'','name':'Нераспознанная работа'}, estimate()), str)


def test_dated_detail_history_accepts_the_same_unit_and_never_adds_source_copies():
    older = detail_source('2026-04-01', view(period(1), unit='шт'))
    newer = detail_source('2026-05-01', view(period(2, 200), unit='шт.'), sha='b')
    inputs = [older, newer]
    before = copy.deepcopy(inputs)
    item, = compose(inputs, '2026-12-31')['items']
    assert item['detail_history_state'] == 'known'
    assert item['completed_amount'] == 300 and item['completed_quantity'] == 2
    assert item['planned_amount'] == 1000
    copied = detail_source('2026-05-01', view(period(1), unit='шт.'), sha='b')
    duplicate, = compose([older, copied], '2026-12-31')['items']
    assert duplicate['completed_amount'] == 100 and duplicate['completed_quantity'] == 1
    assert len(duplicate['history_sources']) == 2 and inputs == before


def test_statement_union_counts_one_plan_and_one_copy_after_whole_unit_normalization():
    values = row(source(2025, 'Old.xlsx', done=200, unit='шт'),
                 source(2026, 'New.xlsx', done=300, unit='шт.'))
    result = union(values)
    assert result['planned'] == 1000 and result['completed'] == 500 and result['ratio'] == .5
    copied = union(row(source(name='Original.xlsx', unit='шт'), source(name='Copy.xlsx', unit='шт.')))
    assert copied['planned'] == 1000 and copied['completed'] == 200 and copied['duplicate_count'] == 1
    incompatible = union(row(source(2025, 'Old.xlsx', unit='шт'),
                             source(2026, 'New.xlsx', unit='100 шт.')))
    assert incompatible['ratio'] is None and incompatible['problems'][0]['code'] == 'unit_changed'


@pytest.mark.parametrize('quantity', [0,20,None])
@pytest.mark.parametrize('statement_unit,rds_unit', [('шт.','шт'),('шт','шт.')])
def test_native_rds_fact_keeps_numeric_zero_negative_variance_and_unknown_separate(quantity, statement_unit, rds_unit):
    current = edition()
    position = current['estimates'][0]['positions'][0]
    position['unit'] = rds_unit
    binding = current['estimates'][0]['links']['positions'][0]
    binding.update(key=links.position_key(position), unit=rds_unit)
    physical = {'position':position['number'],'name':position['name'],'unit':statement_unit,
        'plan_quantity':100,'completed_quantity':quantity,'reported_completed_quantity':quantity,
        'periods':[{'quantity':quantity,'amount':None if quantity is None else quantity*100,
                   'material_quantity':0,'work_amount':None if quantity is None else quantity*100,
                   'material_amount':0,'amount_split':True,'date_start':'2026-01-01','date_end':'2026-02-01'}]}
    before = copy.deepcopy(physical)
    found = fact.acts({'physical_items':[physical]})
    cached = card([current], found)
    table = cached['rds_comparison']
    result = table['rows'][0]
    assert physical == before and result['unit'] == rds_unit
    if quantity is None:
        assert result['fact_quantity'] is None and result['fact'] is None
        assert result['quantity_deviation'] is None and result['deviation'] is None
    else:
        assert result['fact_quantity'] == quantity and result['fact'] == quantity*100
        assert result['quantity_deviation'] == pytest.approx(quantity-result['plan_quantity'])
        assert result['deviation'] == pytest.approx(quantity*100-result['planned'])
        if quantity == 0:
            assert result['fact_quantity_ratio'] == 0 and result['quantity_deviation'] < 0 and result['deviation'] < 0
    raw = export.workbook({'layout':export.LAYOUT,'project':'Fixture','cut':table['cut']}, table, table['rows'])
    sheet = openpyxl.load_workbook(io.BytesIO(raw), data_only=True).active
    excel_row = next(index for index, values in enumerate(sheet.values,1) if values[0] == position['number'])
    assert sheet.cell(excel_row,3).value == rds_unit
    for field in ('fact_quantity','fact_quantity_ratio','quantity_deviation'):
        value = sheet.cell(excel_row,export.COLUMN_INDEX[field]).value
        assert value == pytest.approx(result[field]) if result[field] is not None else value is None
    assert sheet.cell(excel_row,export.COLUMN_INDEX['combined_fact']).value == result['fact']
