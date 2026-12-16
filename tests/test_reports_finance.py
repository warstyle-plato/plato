"""Saved FM results keep source identity, units, missingness and viewer ACL."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import time

from fastapi.testclient import TestClient
import openpyxl
import pytest

import developaid_management_report_jobs as jobs
import developaid_monitor as monitor
import developaid_monitor_dashboard as dashboard
import developaid_reports_finance as finance
from tests.test_reports_executive import client, login, VIEW
from tests.test_the_monitor_takes_the_finmodel_as_its_finance_book import _finmodel


def book(*, duplicate=False, missing=False, blank=False, no_percent=False, duplicate_header=False):
    wb = openpyxl.load_workbook(io.BytesIO(_finmodel()))
    ws = wb['cf_1_new']
    for row, (_, label, _, kind) in enumerate(finance.KPI, 100):
        ws.cell(row, 4, label)
        ws.cell(row, 9, -15.25 if kind == 'money' else .1725)
        ws.cell(row, 10, 9999)  # FACT and PLAN must never substitute TOTAL.
        ws.cell(row, 11, 8888)
        ws.cell(row, 9).number_format = '0.00%' if kind == 'percent' and not no_percent else '0.00'
    if duplicate:
        ws.cell(110, 4, 'ЧИСТАЯ ПРИБЫЛЬ'); ws.cell(110, 9, 123)
    if missing:
        ws['I101'] = '=SUM(I8:I9)'  # No cached value: must not be calculated.
    if blank:
        ws['I101'] = None
    if duplicate_header:
        ws['L6'] = 'ИТОГО'
    out = io.BytesIO(); wb.save(out); wb.close()
    return out.getvalue()


def native(tmp_path, raw):
    path = tmp_path / 'finance.xlsx'; path.write_bytes(raw)
    return dashboard._read_finance_baseline(path)


def test_saved_totals_use_native_units_and_keep_negative_and_separate_equity(tmp_path):
    raw = book()
    baseline = native(tmp_path, raw)
    metrics = {m['key']: m for m in finance.saved_metrics(raw, baseline)}
    assert len(metrics) == 6
    assert metrics['profit']['value'] == -15250
    assert metrics['receipts']['value'] == -15250
    assert metrics['irr_project']['value'] == .1725
    assert metrics['irr_equity']['value'] == .1725
    assert metrics['irr_project']['source_label'] != metrics['irr_equity']['source_label']
    assert metrics['npv_project']['source_label'] != metrics['npv_equity']['source_label']
    budget = {'label': 'Утверждённый бюджет', 'value': 'NATIVE_BUDGET', 'note': 'NATIVE_SCOPE'}
    rendered = finance.render(list(metrics.values()), budget)
    assert 'NATIVE_BUDGET' in rendered and 'NATIVE_SCOPE' in rendered
    assert 'Плановый итог, не фактические продажи' in rendered


@pytest.mark.parametrize('change,key', [('duplicate','profit'),('missing','profit'),('blank','profit'),('no_percent','irr_project')])
def test_ambiguous_uncached_or_untyped_values_are_not_zero(tmp_path, change, key):
    raw = book(**{change: True})
    metrics = {m['key']: m for m in finance.saved_metrics(raw, native(tmp_path, raw))}
    assert metrics[key]['value'] is None
    assert metrics[key]['reason']
    rendered = finance.render(list(metrics.values()), {'label':'Бюджет','value':'source'})
    assert 'Нет данных' in rendered


def test_header_or_unit_ambiguity_does_not_choose_a_column_or_scale(tmp_path):
    good = native(tmp_path, book())
    assert finance.saved_metrics(book(duplicate_header=True), good) == []
    bad = copy.deepcopy(good)
    bad['budget_composition']['unit_evidence']['state'] = 'ambiguous'
    assert finance.saved_metrics(book(), bad) == []


def source(monkeypatch, tmp_path, raw):
    monkeypatch.setattr(monitor, '_SNAPSHOT_DIR', tmp_path / 'monitor')
    path = dashboard._finance_file('Учебный проект')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    path.with_name('finance_meta.json').write_text(json.dumps({
        'file_name':'Example.xlsx', 'taken_at':'2026-10-01', 'uploaded_at':'2026-10-02',
        'source_sha256':digest}))
    return digest, path


def test_original_download_is_bound_to_displayed_source_and_cut(monkeypatch, tmp_path):
    raw = book(); digest, path = source(monkeypatch, tmp_path, raw)
    captured, provenance = finance._capture('Учебный проект', digest, '2026-12-05')
    result = {'project':'Учебный проект','date':'2026-12-05',
              'finance_model':{'download_available':True,'source':provenance}}
    assert captured == raw and finance.file_for_result(result) == raw
    with pytest.raises(jobs.JobProblem):
        finance._capture('Учебный проект', digest, '2026-09-30')
    metadata_path = path.with_name('finance_meta.json')
    metadata = json.loads(metadata_path.read_text())
    metadata_path.write_text(json.dumps(dict(metadata, money_unit={'unit':'млн руб.'})))
    with pytest.raises(jobs.JobProblem):
        finance.file_for_result(result)
    metadata_path.write_text(json.dumps(metadata))
    path.write_bytes(book(missing=True))
    with pytest.raises(jobs.JobProblem) as exc:
        finance.file_for_result(result)
    assert exc.value.status == 409 and exc.value.code == 'source_changed'


def test_snapshot_refuses_mixed_budget_versions_and_future_model(monkeypatch, tmp_path):
    raw=book(); digest,path=source(monkeypatch,tmp_path,raw)
    baseline=native(tmp_path,raw)
    monkeypatch.setattr(dashboard,'_finance_for_cut',lambda *args:baseline)
    with pytest.raises(jobs.JobProblem):
        finance.snapshot('Учебный проект','2026-12-05',{
            'funding':{'limit':{'budget_composition':{'source_sha256':'0'*64}}}})
    report_comp = copy.deepcopy(baseline['budget_composition'])
    report_comp['unit_scale'] = 1.
    with pytest.raises(jobs.JobProblem):
        finance.snapshot('Учебный проект','2026-12-05',{
            'funding':{'limit':{'budget_composition':report_comp}}})
    pin = finance.source_pin('Учебный проект')
    meta = path.with_name('finance_meta.json')
    meta.write_text(json.dumps(dict(json.loads(meta.read_text()), money_unit={'unit':'млн руб.'})))
    with pytest.raises(jobs.JobProblem):
        finance.snapshot('Учебный проект','2026-12-05',{},expected_pin=pin)
    monkeypatch.setattr(dashboard,'_finance_for_cut',lambda *args:{'known':False,'raw_saved_baseline':baseline})
    assert not finance.snapshot('Учебный проект','2026-09-30',{})['download_available']


def test_viewer_download_needs_owned_ready_ticket_and_live_session(client, monkeypatch, tmp_path):
    import developaid_reports_executive as executive
    raw=book(); digest,path=source(monkeypatch,tmp_path,raw)
    _,provenance=finance._capture('Учебный проект',digest,'2026-12-05')
    login(client)
    monkeypatch.setattr(executive.ledgers,'validate_snapshot_job_context',lambda c:None)
    # Use the ordinary CORE admission and owner-bound saved reference. A
    # manually injected legacy jobs.Store payload is deliberately rejected.
    monkeypatch.setattr(executive.management,'build',lambda project,period,date,**kwargs:{
        'project':project,'end':date,'kind':period,'built':{'at':'2026-12-05T12:00+03:00'}})
    monkeypatch.setattr(executive.presentation,'sections',lambda report:{
        key:{'state':'ok','html':'<p>Generated '+key+'</p>'} for key in ('report','gpr','budget','sales')})
    started=client.post('/reports/api/snapshot',json={
        'project':'Учебный проект','date':'2026-12-05','period':'week'})
    assert started.status_code==202,started.text
    ticket=started.json()['ticket']
    deadline=time.monotonic()+5
    ready=client.post('/reports/api/result',json={'ticket':ticket})
    while ready.status_code==202 and time.monotonic()<deadline:
        time.sleep(.01)
        ready=client.post('/reports/api/result',json={'ticket':ticket})
    assert ready.status_code==200,ready.text
    assert ready.json()['finance_model']['source']==provenance
    assert ready.json()['finance_model']['download_available'] is True
    response=client.post('/reports/api/finance/file',json={'ticket':ticket})
    assert response.status_code==200 and response.content==raw
    assert 'no-store' in response.headers['cache-control']
    assert response.headers['content-disposition']=='attachment; filename="Finmodel.xlsx"'
    identity=executive.access.require(client.cookies.get(executive.access.COOKIE))
    legacy_store=jobs.Store(executive.access.directory()/'jobs')
    legacy=legacy_store.start(identity['owner'],executive.PROFILE,{},lambda:{
        'project':'Учебный проект','date':'2026-12-05',
        'finance_model':{'download_available':True,'source':provenance}})
    deadline=time.monotonic()+3
    while legacy_store.poll(legacy['ticket'],identity['owner'],executive.PROFILE)['pending'] and time.monotonic()<deadline:
        time.sleep(.01)
    assert client.post('/reports/api/finance/file',json={'ticket':legacy['ticket']}).status_code==409
    assert client.post('/reports/api/finance/file',json={'ticket':ticket,'path':'/etc/passwd'}).status_code==422
    assert client.post('/reports/api/finance/file',json={'ticket':ticket},headers={'Origin':'https://other.invalid'}).status_code==403
    other=TestClient(client.app,base_url='https://testserver')
    login(other)
    assert other.post('/reports/api/finance/file',json={'ticket':ticket}).status_code==404
    path.write_bytes(book(missing=True))
    assert client.post('/reports/api/finance/file',json={'ticket':ticket}).status_code==409
    client.post('/reports/api/logout')
    assert client.post('/reports/api/finance/file',json={'ticket':ticket}).status_code==401
