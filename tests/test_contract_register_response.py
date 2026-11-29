"""Only typed engine witnesses leave the browser DTO; native evidence survives."""
from __future__ import annotations

import copy
import io
import json

import openpyxl
import pytest

import developaid_contract_correction as correction
import developaid_contract_ownership as ownership
import developaid_contract_register_response as response
import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
import developaid_monitor_contracts as contracts
import developaid_monitor_ledgers as ledgers
from test_monitor_cumulative_api import api, core, poll, post
from test_monitor_cumulative_ledgers import archive, book
from test_contract_register_result_budget import OWNER, PARAMS, PROFILE, terminal


PROJECT = 'Synthetic register response size'
CUT = '2026-11-29'


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def with_witness():
    return {'schema': 'ks6-annual-source-components-v1',
            'basis': 'labelled_annual_work_material_columns', 'split': True,
            'year': 2026, 'work': 0, 'material': 500,
            'work_cell': 'Q9', 'material_cell': 'P9',
            'source': {'file_sha256': 'a'*64, 'snapshot_id': '2026-11-22-'+'b'*64}}


def removed_paths(value, path=()):
    result = {}
    if isinstance(value, dict):
        for key, item in value.items():
            if (key == 'reported_component_amounts' and isinstance(item, dict)
                    and item.get('schema') == 'ks6-annual-source-components-v1'
                    and item.get('basis') == 'labelled_annual_work_material_columns'):
                result[path+(key,)] = item
            else:
                result.update(removed_paths(item, path+(key,)))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            result.update(removed_paths(item, path+(index,)))
    return result


def restored(projected, original):
    result = copy.deepcopy(projected)
    for path, witness in removed_paths(original).items():
        parent = result
        for step in path[:-1]:
            parent = parent[step]
        parent[path[-1]] = copy.deepcopy(witness)
    return result


def native_book(card, version, count=32):
    workbook = openpyxl.load_workbook(io.BytesIO(book(split=True)))
    sheet = workbook.active
    sheet['B3'] = 'Synthetic-'+str(card)
    first = [sheet.cell(9, column).value for column in range(1, 20)]
    sheet.delete_rows(9, sheet.max_row)
    for index in range(count):
        values = first.copy()
        values[:3] = [index+1, str(index+1)+'.1', 'Монтаж каркаса позиции '+str(index+1)]
        values[8] = values[14] = version
        sheet.append(values)
    result = io.BytesIO()
    workbook.save(result)
    return result.getvalue()


def populate():
    for version, day in enumerate(('2026-11-01', '2026-11-08', '2026-11-15', '2026-11-22'), 1):
        ledgers.store_archive(PROJECT, archive([
            (f'Work-{card}.xlsx', native_book(card, version)) for card in range(2)]), day, 'Synthetic.zip')


def test_projection_is_lossless_except_typed_engine_witnesses_and_never_mutates_inputs():
    observed = {'position': '6.1.1', 'completed_quantity': 0, 'completed_amount': None,
                'source': {'file_sha256': 'a'*64, 'row': 31},
                'reported_component_amounts': with_witness(),
                'periods': [{'quantity': 0, 'amount': None, 'date_end': '2026-11-18'}]}
    observed['history_sources'] = [{'view': copy.deepcopy(observed), 'source_date': '2026-11-18'}]
    raw = {'id': 'a'*64, 'physical_items': [observed], 'source_date': '2026-11-22'}
    guard = {'roles': {'execution_token': correction.execution_token(raw)},
             'read_guard': 'b'*64, 'input_guard': {'inventory': 'c'*64}}
    register = {'rows': [{'id': 'd'*64, 'source_correction': guard,
                         'schedule_control': {'planned': 600, 'fact': 0, 'deviation': -600},
                         'raw_observations': [raw]}], 'raw_rows': [raw],
                'raw_source_rows': [raw], 'raw_source_order': [raw['id']],
                'logical_ownership': {'read_guard': 'e'*64}}
    before = copy.deepcopy(register)
    projected = response.project(register)
    assert register == before
    assert restored(projected, register) == register
    assert len(removed_paths(register)) == 6 and not removed_paths(projected)
    assert correction.execution_token(projected['raw_rows'][0]) == correction.execution_token(raw)
    assert projected['rows'][0]['source_correction'] is guard
    assert projected['rows'][0]['schedule_control'] is register['rows'][0]['schedule_control']


@pytest.mark.parametrize('witness', [None, 0, 'raw text', {},
    {'schema': 'future-v2', 'basis': 'labelled_annual_work_material_columns'},
    {'schema': 'ks6-annual-source-components-v1', 'basis': 'unknown'},
    {'schema': 'ks6-annual-source-components-v1'}])
def test_unknown_witness_schemas_and_values_are_preserved(witness):
    register = {'physical_items': [{'reported_component_amounts': witness}]}
    assert response.project(register) is register


def test_document_calculation_keeps_witness_and_independent_component_zero(tmp_path, monkeypatch):
    from test_contract_ks6_reporting_zero import statement_card
    from test_contract_money_components import witness

    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    native, _ = statement_card(cash_zero=True, source_change=witness)
    before = copy.deepcopy(native)
    monkeypatch.setattr(core, '_monitor_cumulative_execute_raw', lambda *args: native)
    result = core._monitor_cumulative_execute('documents', {'project': PROJECT, 'cut': CUT})
    assert result == before
    assert removed_paths(result)
    components = result['rds_comparison']['rows'][0]['money_components']
    assert components['work']['fact'] == components['material']['fact'] == 0
    assert components['work']['basis'] == 'annual_source_component_zero'


def test_native_api_projects_only_after_source_seal_and_preserves_source_models(api, monkeypatch):
    client, _ = api
    populate()
    originals = {path.name: path.read_bytes() for path in ledgers._root(PROJECT).glob('*.zip')}
    captured = []
    native_project = response.project

    def after_seal(value):
        assert ownership._CONTEXT.get() is None
        captured.append(copy.deepcopy(value))
        # Recursive calls inside project use this wrapper too; only intercept
        # the single public projection, then restore the native implementation.
        monkeypatch.setattr(response, 'project', native_project)
        return native_project(value)

    monkeypatch.setattr(response, 'project', after_seal)
    admission = post(client, 'contracts/build', project=PROJECT, cut=CUT, ticket='f'*32, chunked=True)
    assert admission.status_code == 202
    result = poll(client, 'f'*32)
    assert result.status_code == 200
    projected = result.json()['register']
    assert len(captured) == 1 and len(captured[0]['rows']) == 2
    assert len(removed_paths(captured[0])) == 320
    assert not removed_paths(projected)
    assert restored(projected, captured[0]) == captured[0]
    assert len(encoded(projected)) < len(encoded(captured[0]))*.85
    source_register = contracts.build(PROJECT, CUT)
    for native, browser in zip(source_register['rows'], projected['rows']):
        assert native['id'] == browser['id']
        assert correction.execution_token(native) == correction.execution_token(browser)
        assert correction.price_token(native) == correction.price_token(browser)
    assert removed_paths(source_register)
    assert {path.name: path.read_bytes() for path in ledgers._root(PROJECT).glob('*.zip')} == originals


def test_native_history_response_over_64_mib_fits_without_raising_transport_budget(tmp_path, monkeypatch):
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path/'monitor')
    populate()
    # Capture the actual encoded view immediately before its presentation
    # projection, then repeat native raw folders to cross the real Store cap.
    captured = []
    native_project = response.project

    def capture(value):
        captured.append(value)
        monkeypatch.setattr(response, 'project', native_project)
        return native_project(value)

    monkeypatch.setattr(response, 'project', capture)
    assert core._monitor_cumulative_execute('view', {'project': PROJECT, 'cut': CUT})['ok']
    native = captured[0]
    count = jobs.MAX_EXTENDED_RESULT_BYTES//len(encoded(native))+2
    full = dict(native, rows=native['rows']*count)
    assert len(encoded({'ok': True, 'register': full})) > jobs.MAX_EXTENDED_RESULT_BYTES
    projected = response.project(full)
    payload = {'ok': True, 'register': projected}
    assert jobs.MAX_RESULT_BYTES < len(encoded(payload)) < jobs.MAX_EXTENDED_RESULT_BYTES
    store = jobs.Store(tmp_path/'jobs')
    ticket = store.start(OWNER, PROFILE, PARAMS, lambda: payload,
                         result_limit_bytes=jobs.MAX_EXTENDED_RESULT_BYTES)['ticket']
    assert terminal(store, ticket) == {'pending': False, 'ticket': ticket, **payload}
    assert store._meta(ticket)['result_limit_bytes'] == 64*1024*1024
    assert all(len(item['history_sources']) == 4 for row in projected['rows'] for item in row['physical_items'])
    assert all(len(row['physical_items']) == 32 for row in projected['rows'])
    assert restored(response.project(native), native) == native


@pytest.mark.parametrize('width', [390, 1440])
def test_native_page_keeps_register_and_original_physical_source_display_identical(width):
    from tests.test_monitor_cumulative_controls import browser_page, CONTRACT

    with browser_page(width) as (page, responses, errors):
        original = copy.deepcopy(responses.data)
        original['rows'][0]['physical_items'][0]['reported_component_amounts'] = with_witness()
        responses.data = original
        page.locator('#contractsTab').click()
        row = page.locator(f'tr[data-contract-id="{CONTRACT}"]')
        row.wait_for()
        register_html = page.locator('#contractsRows').inner_html()
        row.locator('.contract-open').click()
        page.locator('#contractPhysicalSources > summary').click()
        page.locator('#contractRecordSources > summary').click()
        physical_html = page.locator('.contract-physical').inner_html()
        page.locator('#contractDialogClose').click()
        responses.data = response.project(original)
        page.locator('#contractsRefresh').click()
        row.wait_for()
        assert page.locator('#contractsRows').inner_html() == register_html
        row.locator('.contract-open').click()
        page.locator('#contractPhysicalSources > summary').click()
        page.locator('#contractRecordSources > summary').click()
        assert page.locator('.contract-physical').inner_html() == physical_html
        assert not errors
