"""Declared annual temporal observations are not physical source aliases."""
import copy
import hashlib
import io

import openpyxl
import pytest

import developaid_contract_detail_history as history
import developaid_contract_period_stream as stream
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
import developaid_monitor_statement_sources as statements
from tests.test_contracts_from_cumulative_headers import archive, ks
from tests.test_contracts_archive_union import grown

CUT = '2026-06-30'


def native(payload, filename, day):
    raw = archive([(filename, payload)])
    ledger, = ledgers.parse_archive(raw)['ledgers']
    ledger.update(source_date=day, archive_snapshot_id=day+'-'+hashlib.sha256(raw).hexdigest())
    return ledger


def changed(payload, cells):
    book = openpyxl.load_workbook(io.BytesIO(payload))
    try:
        for cell, value in cells.items():
            book.active[cell] = value
        out = io.BytesIO(); book.save(out)
        return out.getvalue()
    finally:
        book.close()


def pair():
    return [native(ks(), 'Old.xlsx', '2026-03-01'),
            native(grown(), 'Correction.xlsx', '2026-04-01')]


def evaluate(books):
    before = copy.deepcopy(books)
    sources = [(ledger, [contracts._physical(item, ledger, CUT) for item in ledger['items']])
               for ledger in books]
    families = statements.statement_family_map(sources)
    result = history.compose(sources, CUT, statement_families=families)
    assert books == before
    assert statements.statement_family_map(sources) == families
    return contracts._cumulative_money(result['items'], [])[0], result, families


def test_complete_dated_revision_selects_once_and_retains_both_original_origins():
    books = pair()
    money, result, families = evaluate(books)
    assert money == 500 and not families and not result.get('source_selection')
    item = next(item for item in result['items'] if item['position'] == '1.1')
    assert {entry['file_sha256'] for entry in item['history_sources']} == {
        book['file_sha256'] for book in books}
    assert len(item['history_sources']) == 2
    assert [period['amount'] for period in item['periods']] == [200, 300]
    assert sum(period['amount'] for period in item['periods']) == 500
    assert {period['selected_source']['file_sha256'] for period in item['periods']} == {books[1]['file_sha256']}


def test_nonzero_correction_replaces_exact_period_observations_without_adding_old_values():
    corrected = changed(ks(), {'I9':250, 'J9':250, 'L9':350, 'M9':600, 'O9':600})
    books = [native(ks(), 'Old.xlsx', '2026-03-01'),
             native(corrected, 'Nonzero-correction.xlsx', '2026-04-01')]
    money, result, _ = evaluate(books)
    assert money == 600
    item = next(item for item in result['items'] if item['position'] == '1.1')
    assert [period['amount'] for period in item['periods']] == [250, 350]
    assert len(item['history_sources']) == 2


@pytest.mark.parametrize('cell,value', [('D9','м³'), ('C9','«Устройство стены»')])
def test_only_existing_complete_unit_and_name_normalization_is_used(cell, value):
    books = [native(ks(), 'Old.xlsx', '2026-03-01'),
             native(changed(ks(), {cell:value}), 'Canonical.xlsx', '2026-04-01')]
    money, result, families = evaluate(books)
    assert money == 400 and not families and not result.get('source_selection')
    assert len(next(item for item in result['items'] if item['position']=='1.1')['history_sources']) == 2


def test_partial_calendar_revision_preserves_omitted_old_period():
    books = [native(ks(), 'Full.xlsx', '2026-03-01'),
             native(ks(period='jan'), 'January.xlsx', '2026-04-01')]
    money, result, families = evaluate(books)
    assert money == 400 and not families
    item = next(item for item in result['items'] if item['position']=='1.1')
    assert {period['date_end'] for period in item['periods']} == {'2026-01-31','2026-02-28'}
    assert {period['selected_source']['file_sha256'] for period in item['periods']} == {
        book['file_sha256'] for book in books}


@pytest.mark.parametrize('kind', [
    'added_zero_row', 'renumbered_zero_row', 'changed_plan_quantity', 'changed_plan_amount',
    'changed_plan_component', 'different_unit', 'different_form', 'different_source_profile',
    'filled_scope', 'changed_section', 'changed_money_basis', 'swapped_row_bases',
    'duplicate_operation', 'changed_period_label', 'partially_undated_native_axis',
    'zero_undated_original_period', 'future_original_overlap', 'cross_year_axis',
    'invalid_sha', 'contradictory_same_sha', 'period_origin_conflict',
    'incomplete', 'unknown_dates', 'bool_year', 'bool_plan',
])
def test_whole_definition_origin_and_full_original_axis_fail_closed(kind):
    books = pair(); new = books[1]; item = new['items'][0]
    if kind == 'added_zero_row':
        extra = copy.deepcopy(new['items'][1]); extra['position']='9.9'; extra['source']['row']=31
        for period in extra['periods']: period['source']['row']=31
        new['items'].append(extra)
    elif kind == 'renumbered_zero_row': new['items'][1]['position']='OTHER'
    elif kind == 'changed_plan_quantity': item['plan_quantity'] += 1
    elif kind == 'changed_plan_amount': item['planned_amount'] += 1
    elif kind == 'changed_plan_component': item['planned_work_amount']=123.
    elif kind == 'different_unit': item['unit']='шт'
    elif kind == 'different_form': new['document_form']='independent_act'
    elif kind == 'different_source_profile': new['source_profile']='other-native-profile'
    elif kind == 'filled_scope': new['object_scope']='Корпус Б'
    elif kind == 'changed_section': item['section_path']=[{'position':'A','name':'Other system','source':{'row':8,'cell':'C8'}}]
    elif kind == 'changed_money_basis': item['completed_amount_basis']='including_vat'
    elif kind == 'swapped_row_bases':
        for book, bases in zip(books, [('with_vat','without_vat'),('without_vat','with_vat')]):
            for row, basis in zip(book['items'], bases): row['completed_amount_basis']=basis
    elif kind == 'duplicate_operation':
        extra=copy.deepcopy(item);extra['source']['row']=31
        for period in extra['periods']:period['source']['row']=31
        new['items'].append(extra)
    elif kind == 'changed_period_label': item['periods'][0]['label']='Renamed original interval'
    elif kind == 'partially_undated_native_axis':
        new = native(changed(grown(), {'H7':'Январь без напечатанных дат'}), 'Undated.xlsx', '2026-04-01')
        books[1]=new
    elif kind == 'zero_undated_original_period':
        new['items'][1]['periods'][0].update(date_start=None,date_end=None)
    elif kind == 'future_original_overlap':
        for index, book in enumerate(books):
            period=copy.deepcopy(book['items'][0]['periods'][0])
            period.update(label='Future A' if index==0 else 'Future B',date_start='2026-12-15',date_end='2026-12-20')
            book['items'][0]['periods'].append(period)
    elif kind == 'cross_year_axis': item['periods'][0]['date_start']='2025-12-31'
    elif kind == 'invalid_sha': new['file_sha256']='not-a-sha'
    elif kind == 'contradictory_same_sha': new['file_sha256']=books[0]['file_sha256']
    elif kind == 'period_origin_conflict': item['periods'][0]['source']['file_sha256']='f'*64
    elif kind == 'incomplete': new['source_complete']=False
    elif kind == 'unknown_dates': new['period_dates_known']=False
    elif kind == 'bool_year': new['period_year']=True
    elif kind == 'bool_plan': item['plan_quantity']=True
    money, result, _ = evaluate(books)
    assert money is None, kind
    assert result['source_selection']['state']=='unknown', kind
    if kind == 'contradictory_same_sha':
        assert result['source_selection']['reason_code']=='contradictory_native_parse'
        assert len(result['source_selection']['per_source'])==2


def test_equal_day_contradictory_period_values_remain_unknown_after_temporal_qualification():
    books=pair();books[1]['source_date']=books[0]['source_date']
    money, result, families=evaluate(books)
    assert money is None and not families
    item=next(item for item in result['items'] if item['position']=='1.1')
    assert 'conflict' in item['detail_history_problems'] and len(item['history_sources'])==2


def test_signatures_are_computed_once_per_original_ledger_not_per_pair(monkeypatch):
    books=pair()+[native(ks(period='jan'),'Partial.xlsx','2026-05-01')]
    original=stream._annual_observation;seen=[]
    def measured(ledger, intervals):
        seen.append(id(ledger))
        return original(ledger, intervals)
    monkeypatch.setattr(stream,'_annual_observation',measured)
    money, _, _=evaluate(books)
    assert money==500 and seen==[id(ledger) for ledger in books]


def test_prior_v8_result_is_rejected_without_restamping_a_retained_dto():
    import main
    import developaid_contract_control as control
    import developaid_management_report_jobs as jobs
    previous = {'ok':True, 'register':{'rows':[]},
                'contract_calculation_revision':'contract-gpr-source-material-components-v8'}
    before = copy.deepcopy(previous)
    assert control.CALCULATION_REVISION != previous['contract_calculation_revision']
    with pytest.raises(jobs.JobProblem) as refused:
        main.core._monitor_contract_gpr_current(previous)
    assert (refused.value.status, refused.value.code) == (409, 'calculation_changed')
    assert previous == before


@pytest.mark.parametrize('invalid',[float('inf'),float('-inf'),float('nan')])
def test_annual_predicate_rejects_nonfinite_plan_before_building_a_definition(invalid):
    # Nonfinite numbers cannot be native JSON sources; the normal source hash
    # rejects them before composition. Exercise this predicate's own gate only.
    ledger=pair()[1]
    ledger['items'][0]['planned_amount']=invalid
    assert stream._annual_observation(ledger, stream._original_intervals(ledger)) is None
    assert ledger['items'][0]['planned_amount'] is invalid
