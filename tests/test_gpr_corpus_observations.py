"""Synthetic workbook through the Monitor upload, review and executive summary."""
import base64
import datetime as dt
import io

import pytest
from openpyxl import load_workbook

import developaid_management_report as report
import developaid_monitor as monitor
import developaid_schedule_gpr_forecast as forecast
from developaid_gpr_summary import gpr_summary
from test_monitor_cumulative_api import api, post
from test_readiness_date_only_projection import PROJECT, site, save_profile

NOV = '2026-11-19'
DEC = '2026-12-17'
CHECK = 'schedule-fact/corpus'


def workbook(site, *, december=True, duplicate=False):
    wb = load_workbook(io.BytesIO(site['raw']))
    ws = wb['ГПР']
    ws['E5'] = .8 if december else .4
    if december:
        ws['F5'] = '15.11.2026'
        ws['E6'] = None
        ws['H6'] = 0
        if duplicate:
            ws.append([c.value for c in ws[5]])
        ws.insert_cols(8)
        ws['H3'] = 'Срок по договору'
        ws['H5'] = '01.08.2027'
    stream = io.BytesIO()
    wb.save(stream)
    return stream.getvalue()


def upload(client, site, day, raw):
    site['clock'][0] = dt.datetime.fromisoformat(day + 'T12:00:00+00:00')
    reply = post(client, 'schedule-fact', project=PROJECT, taken_at=day,
                 content_base64=base64.b64encode(raw).decode(),
                 expected_source_sha256=site['parent']['source_sha256'])
    assert reply.status_code == 200, reply.text
    return reply.json()


def request(review, day):
    return dict(project=PROJECT, snapshot=review['snapshot'], file_sha=review['file'],
                plan_sha=review['plan'], revision=review['revision'], fact_day=day)


def apply(client, args):
    preview = post(client, CHECK, **args)
    assert preview.status_code == 200, preview.text
    token = preview.json()['token']
    assert token
    result = post(client, CHECK, **args, token=token)
    assert result.json()['applied'], result.text
    return token


def test_confirmed_corpus_readings_reach_both_surfaces_without_rebasing(api, site):
    client, _ = api
    save_profile(site)
    before = monitor.build(PROJECT, NOV)['schedule']
    original = upload(client, site, NOV, workbook(site, december=False))
    assert original['review']['stale'] == 1
    apply(client, request(original['review'], NOV))
    november = monitor.build(PROJECT, NOV)['schedule']['readiness']
    assert november['project']['progress'] == pytest.approx(.475)
    raw = workbook(site)
    pending = upload(client, site, DEC, raw)
    assert 'старой датой' in pending['message']
    args = request(pending['review'], DEC)
    assert post(client, CHECK, **dict(args, fact_day='')).status_code == 400
    assert post(client, CHECK, **dict(args, fact_day='2026-11-06')).json()['token'] == ''
    assert post(client, CHECK, **dict(args, fact_day='2026-12-18')).status_code == 400
    assert post(client, CHECK, **args, key='invalid').status_code in (401, 403)
    assert post(client, CHECK, **args, token='bad').status_code == 409
    assert monitor.build(PROJECT, DEC)['schedule']['readiness']['project']['progress'] == pytest.approx(.475)
    token = apply(client, args)
    assert post(client, CHECK, **args, token=token).json()['duplicate']
    assert upload(client, site, DEC, raw)['duplicate']
    assert len(list((site['root'] / 'corpus_observations').glob('*.json'))) == 2
    assert monitor.build(PROJECT, NOV)['schedule']['readiness'] == november
    current = monitor.build(PROJECT, DEC)['schedule']
    assert before['approved_plan'] == current['approved_plan']
    assert [(r['id'], r['plan_start'], r['plan_finish']) for r in current['rows']] == [
        (r['id'], r['plan_start'], r['plan_finish']) for r in before['rows']]
    assert current['readiness']['profile_sha256'] == november['profile_sha256']
    points = forecast.history(PROJECT, dt.date.fromisoformat(DEC))
    assert points['corpus:ГПР!H6'][-1][1] == 0
    assert points['corpus:ГПР!E6'][-1][1] == .5
    summary = gpr_summary(current['readiness'], DEC)
    assert summary['progress'] == pytest.approx(.575)
    built = report.build(PROJECT, 'week', DEC)
    assert built['gantt']['readiness'] == current['readiness']
    assert report.tiles(built)[0]['value'] == summary['value']
    weighted = current['readiness']['weighted_construction_forecast']
    assert weighted['source_sha256'] == current['approved_plan']['source_sha256']
    assert weighted['fact'] == pytest.approx(.575)
    assert weighted['state'] == 'partial'
    assert current['work_forecast']['summary']['weighted_construction_forecast'] == weighted
    cards = report.tiles(built)
    assert any(tile.get('gpr_role') == 'forecast' and tile['label']=='Взвешенный прогноз СМР (условный)' for tile in cards)
    assert any(tile.get('gpr_role') == 'tail_risk' for tile in cards)
    displayed = report._report_gpr_summary(built)
    assert displayed['finish'] == weighted['finish']
    assert displayed['tail_finish'] == current['work_forecast']['summary']['finish']
    assert report._executive_schedule(built)['rnv_forecast'] is None


def test_ambiguous_names_and_newer_manual_fact(api, site):
    client, _ = api
    pending = upload(client, site, DEC, workbook(site, duplicate=True))
    args = request(pending['review'], DEC)
    assert {row['id'] for row in pending['review']['items']} == {'corpus:ГПР!H6'}
    token = post(client, CHECK, **args).json()['token']
    assert token
    monitor.store_work_fact(PROJECT, [{'id': 'corpus:ГПР!H6', 'progress': .7}], DEC,
                            expected_source_sha256=args['plan_sha'])
    assert post(client, CHECK, **args, token=token).status_code == 409
    assert not post(client, CHECK, **dict(args, fact_day=NOV)).json()['token']
    assert forecast.history(PROJECT, dt.date.fromisoformat(DEC))['corpus:ГПР!H6'][-1][1:] == (.7, 'manual')


def test_upload_requires_explicit_date_and_second_click(api, site):
    from browser import chromium_or_skip, serve
    from playwright.sync_api import expect, sync_playwright
    from test_monitor_cumulative_api import KEY, core

    save_profile(site)
    site['clock'][0] = dt.datetime.fromisoformat(DEC + 'T12:00:00+00:00')
    chrome = chromium_or_skip()
    with serve(core.app, 18974) as base, sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chrome))
        try:
            page = browser.new_page()
            page.set_default_timeout(7000)
            page.add_init_script(f"localStorage.setItem('plato_projects_key','{KEY}')")
            page.goto(base + '/monitor', wait_until='domcontentloaded')
            if not page.is_visible('#gprFactBtn'):
                page.click('#dataTab')
            page.fill('#project', PROJECT)
            page.fill('#cut', DEC)
            page.set_input_files('#gprFact', dict(name='example.xlsx', mimeType='application/octet-stream',
                                                   buffer=workbook(site)))
            page.click('#gprFactBtn')
            expect(page.locator('#gprFactMsg')).to_contain_text('старой датой')
            expect(page.locator('#corpusFactDay')).to_have_value('')
            expect(page.locator('#corpusFactApply')).to_be_hidden()
            page.fill('#corpusFactDay', DEC)
            page.click('#corpusFactCheck')
            expect(page.locator('#corpusFactApply')).to_be_visible()
            assert not (site['root'] / 'corpus_observations').exists()
            page.click('#corpusFactApply')
            expect(page.locator('#gprFactMsg')).to_contain_text('Применено показаний')
            from test_gpr_fact_by_packages import _packages_book
            weekly = site['root'] / 'schedule_fact' / (DEC + '.xlsx')
            weekly.parent.mkdir(exist_ok=True)
            raw = _packages_book()
            weekly.write_bytes(raw)
            page.on('dialog', lambda dialog: dialog.accept())
            page.click('#gprWithdrawBtn')
            expect(page.locator('#gprWithdrawChoices [data-kind=weekly]')).to_be_visible()
            page.click('#gprWithdrawChoices [data-kind=corpus]')
            expect(page.locator('#gprFactMsg')).to_contain_text('отозван')
            assert weekly.read_bytes() == raw
        finally:
            browser.close()


def test_late_confirmation_does_not_change_previous_cuts(api, site):
    client, _ = api
    save_profile(site)
    pending = upload(client, site, NOV, workbook(site, december=False))
    args = request(pending['review'], NOV)
    previous = monitor.build(PROJECT, NOV)['schedule']['readiness']
    site['clock'][0] = dt.datetime.fromisoformat(DEC + 'T12:00:00+00:00')
    assert post(client, CHECK, **dict(args, revision=args['revision'] + 1)).status_code == 409
    apply(client, args)
    assert monitor.build(PROJECT, NOV)['schedule']['readiness'] == previous
    points = forecast.history(PROJECT, dt.date.fromisoformat(DEC))
    assert points['corpus:ГПР!E5'][-1] == (dt.date.fromisoformat(NOV), .4, 'weekly_gpr')
    repeated = upload(client, site, DEC, workbook(site, december=False))
    assert repeated.get('duplicate') or not post(client, CHECK, **request(repeated['review'], NOV)).json()['token']


def test_late_december_measurement_uses_utc_cut_on_both_screens(api, site):
    client, _ = api
    save_profile(site)
    event = upload(client, site, DEC, workbook(site))['review']
    old = monitor.build(PROJECT, DEC)['schedule']['readiness']
    # At 00:01 Moscow time the default cut in both pages is still Dec 17 UTC.
    site['clock'][0] = dt.datetime.fromisoformat('2026-12-17T21:01:00+00:00')
    args = request(event, DEC)
    preview = post(client, CHECK, **args).json()
    assert preview['review']['visible_from'] == DEC
    site['clock'][0] = dt.datetime.fromisoformat('2026-12-18T00:01:00+00:00')
    assert post(client, CHECK, **args, token=preview['token']).status_code == 409
    apply(client, args)
    for cut in (DEC, '2026-12-18'):
        state = monitor.build(PROJECT, cut)['schedule']['readiness']
        built = report.build(PROJECT, 'week', cut)
        assert built['gantt']['readiness'] == state
        assert report.tiles(built)[0]['value'] == gpr_summary(state, cut)['value']
        if cut == DEC:
            assert state == old
        else:
            assert state['project']['progress'] == pytest.approx(.575)
            assert DEC in state['project']['source_dates']
            assert cut not in state['project']['source_dates']


def approve_next(raw, day):
    import developaid_schedule_versions as versions
    current = monitor._working_baseline_state(PROJECT)
    return monitor.approve_schedule_version(
        PROJECT, raw, day, expected_previous_sha256=current['source_sha256'],
        expected_source_sha256=versions.digest(raw), baseline_scope='remaining_work')


@pytest.mark.parametrize('change', ['moved', 'ambiguous', 'other_corpus', 'other_stage', 'newer'])
def test_confirmed_measurement_after_seventh_plan_revision(api, site, change):
    from test_readiness_date_only_projection import changed
    client, _ = api
    for revision in range(2, 8):
        raw = changed(site['raw'], [('ГПР', 'A1', str(revision))])
        assert approve_next(raw, '2026-11-14')['revision'] == revision
    site['parent'] = monitor._working_baseline_state(PROJECT)
    site['cfg']['full_source_sha256'] = site['parent']['source_sha256']
    save_profile(site)
    pending = upload(client, site, DEC, workbook(site))
    apply(client, request(pending['review'], DEC))
    historical = monitor.build(PROJECT, DEC)['schedule']['readiness']
    assert historical['project']['progress'] == pytest.approx(.575)
    cut = '2026-12-18'
    site['clock'][0] = dt.datetime.fromisoformat(cut + 'T09:00:00+00:00')
    wb = load_workbook(io.BytesIO(raw))
    ws = wb['ГПР']
    ws['F5'] = '10.11.2026'
    if change == 'ambiguous':
        ws.append([c.value for c in ws[5]])
    if change == 'other_corpus':
        ws['E2'] = 'КОРПУС 3'
    if change == 'other_stage':
        ws['C5'] = 'Новая стадия'
    if change == 'newer':
        ws['E3'], ws['E5'] = 'Факт 18.12.2026', .95
    ws.insert_cols(5)
    stream = io.BytesIO()
    wb.save(stream)
    assert approve_next(stream.getvalue(), cut)['revision'] == 8
    assert monitor.build(PROJECT, DEC)['schedule']['readiness'] == historical
    assert report.build(PROJECT, 'week', DEC)['gantt']['readiness'] == historical
    assert monitor._working_baseline_state(PROJECT)['revision'] == 8
    points = forecast.history(PROJECT, dt.date.fromisoformat(cut))
    assert points['corpus:ГПР!I6'][-1] == (dt.date.fromisoformat(DEC), 0, 'weekly_gpr')
    if change == 'moved':
        assert points['corpus:ГПР!F5'][-1] == (dt.date.fromisoformat(DEC), .8, 'weekly_gpr')
    elif change == 'newer':
        assert points['corpus:ГПР!F5'][-1][1] == .95
    else:
        assert all(p[2] != 'weekly_gpr' for p in points['corpus:ГПР!F5'])


def test_date_only_revision_keeps_confirmed_readings_in_both_summaries(api, site):
    import developaid_gpr_source_prepare as prepare
    client, _ = api
    save_profile(site)
    event = upload(client, site, DEC, workbook(site))['review']
    apply(client, request(event, DEC))
    original = monitor.build(PROJECT, DEC)['schedule']['readiness']
    cut = '2026-12-18'
    site['clock'][0] = dt.datetime.fromisoformat(cut + 'T09:00:00+00:00')
    raw = prepare.prepare(PROJECT, event['plan'], expected_active_sha256=event['plan'],
                          expected_revision=event['revision'], corrections=[{
                              'cell': 'F5', 'expected_raw': '01.11.2026',
                              'value': '10.11.2026', 'note': 'Synthetic date change'}])['data']
    approve_next(raw, cut)
    for day in (DEC, cut):
        state = monitor.build(PROJECT, day)['schedule']['readiness']
        built = report.build(PROJECT, 'week', day)
        assert state['profile_sha256'] == original['profile_sha256']
        assert state['project']['progress'] == original['project']['progress']
        assert built['gantt']['readiness'] == state
        assert report.tiles(built)[0]['value'] == gpr_summary(original, DEC)['value']


def test_reappearing_task_does_not_inherit_discontinued_fact(api, site):
    from test_readiness_date_only_projection import changed
    client, _ = api
    raw = workbook(site)
    event = upload(client, site, DEC, raw)['review']
    apply(client, request(event, DEC))
    approve_next(changed(site['raw'], [('ГПР', 'B5', 'Other task')]), DEC)
    approve_next(changed(site['raw'], [('ГПР', 'A1', 'Restored row')]), DEC)
    points = forecast.history(PROJECT, dt.date.fromisoformat(DEC))
    assert points['corpus:ГПР!E5'][-1][2] == 'approved_gpr'
    assert points['corpus:ГПР!H6'][-1][2] == 'weekly_gpr'
    assert upload(client, site, DEC, raw)['duplicate']


@pytest.mark.parametrize('bad', [{}, {'revision': [], 'unexpected': True}])
def test_corpus_write_gate_precedes_payload_validation(api, bad):
    client, root = api
    assert post(client, CHECK, key='invalid', **bad).status_code in (401, 403)
    assert post(client, CHECK, **bad).status_code == 422
    assert not (root / 'monitor').exists()


@pytest.mark.parametrize('weekly', [False, True])
def test_withdraw_exact_corpus_observation(api, site, weekly):
    import json
    client, _ = api
    save_profile(site)
    original = upload(client, site, NOV, workbook(site, december=False))
    apply(client, request(original['review'], NOV))
    pending = upload(client, site, DEC, workbook(site))
    args = request(pending['review'], DEC)
    root = site['root']
    source = root / 'gpr_corpus' / (DEC + '.json')
    archived = source.read_bytes()
    xlsx = root / 'schedule_fact' / (DEC + '.xlsx')
    if weekly:
        from test_gpr_fact_by_packages import _packages_book
        xlsx.parent.mkdir(exist_ok=True)
        weekly_bytes = _packages_book()
        xlsx.write_bytes(weekly_bytes)

    def progress(day):
        value = monitor.build(PROJECT, day)['schedule']['readiness']
        built = report.build(PROJECT, 'week', day)
        assert built['gantt']['readiness'] == value
        assert report.tiles(built)[0]['value'] == gpr_summary(value, day)['value']
        return value['project']['progress']

    tomorrow = '2026-12-18'
    before = progress(tomorrow)
    token = apply(client, args)
    accepted = progress(DEC)
    assert accepted != before
    site['clock'][0] = dt.datetime.fromisoformat(tomorrow + 'T12:00:00+00:00')
    route = 'schedule-fact/withdraw'
    params = dict(project=PROJECT, taken_at=DEC)
    assert post(client, route, **params).status_code == 409
    choices = post(client, route, **params, preview=True).json()['choices']
    assert len(choices) == 1 + weekly
    target, = [row for row in choices if row['kind'] == 'corpus']
    cmd = dict(params, kind='corpus', source_id=target['source_id'])
    assert post(client, route, key='invalid', **cmd).status_code in (401, 403)
    assert post(client, route, **dict(cmd, kind='weekly')).status_code == 409
    assert post(client, route, **dict(cmd, source_id='0'*64)).status_code == 409
    assert progress(tomorrow) == accepted
    assert post(client, route, **cmd).json()['withdrawn']
    assert post(client, route, **cmd).status_code == 409
    assert progress(tomorrow) == before
    assert progress(DEC) == accepted
    assert source.read_bytes() == archived
    assert post(client, CHECK, **args, token=token).status_code == 409
    corrected = dict(args, fact_day='2026-12-16')
    apply(client, corrected)
    assert progress(tomorrow) == accepted
    assert progress(DEC) == accepted
    assert post(client, route, **cmd).status_code == 409
    events = [json.loads(p.read_text()) for p in (root / 'corpus_observations').glob('*.json')]
    withdrawal, = [e for e in events if e.get('action') == 'withdraw']
    assert withdrawal['source_id'] == target['source_id'] and withdrawal['author']
    assert withdrawal['visible_from'] == tomorrow
    assert len(events) == 4
    if weekly:
        assert xlsx.read_bytes() == weekly_bytes
    else:
        assert not xlsx.exists()


def test_same_day_reapproval_requires_fresh_preview(api, site):
    client, _ = api
    save_profile(site)
    raw = workbook(site)
    args = request(upload(client, site, DEC, raw)['review'], DEC)
    old = apply(client, args)
    params = dict(project=PROJECT, taken_at=DEC)
    route = 'schedule-fact/withdraw'
    choice, = post(client, route, **params, preview=True).json()['choices']
    cmd = dict(params, kind='corpus', source_id=choice['source_id'])
    assert post(client, route, **cmd).json()['withdrawn']
    assert post(client, CHECK, **args, token=old).status_code == 409
    assert upload(client, site, DEC, raw)['can_review']
    assert apply(client, args) != old
    assert post(client, route, **cmd).status_code == 409
    assert upload(client, site, DEC, raw)['duplicate']
