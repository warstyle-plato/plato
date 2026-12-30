"""Single executive scenario, no replacement of the canonical work tail."""
import copy
from developaid_gpr_work_forecast import executive_summary


def test_primary_weighted_scope_and_contribution_with_individual_tail():
    raw = dict(cut='2026-12-23',source_sha256='a'*64,profile_revision=3,finish='2029-05-17',
        forecast_text='Индивидуальный прогноз',forecast_label='Оценка учтённых работ',
        plan_finish='2027-09-30',delta_days=595,plan_text='План',delta_text='Отставание',
        weighted_construction_forecast=dict(cut='2026-12-23',source_sha256='a'*64,profile_revision=3,
            finish='2028-04-21',target='2027-09-30',at_target=.979,note='Покрытие известно.',
            known_weight=100,groups=[
                dict(object='К3',group='ВИС',weight=10,at_target=.79,finish='2028-04-21',
                     earned_date='2026-10-01',plan_finish='2027-09-15'),
                dict(object='К1',group='Монолит',weight=90,at_target=1.,finish=None)]))
    before = copy.deepcopy(raw)
    result = executive_summary(raw)
    assert result['finish']=='2028-04-21'
    assert result['tail_finish']=='2029-05-17'
    assert result['forecast_label']=='Взвешенный прогноз СМР (условный)'
    assert result['delta_days'] is None and result['plan_finish'] is None
    assert result['method']=='conditional'
    assert '30.09.2027: 97,9% известного веса; остаётся 2,1%' in result['forecast_text']
    assert 'Последняя группа сценария: К3 / ВИС' in result['forecast_text']
    assert 'К3 / ВИС 2,1%' in result['forecast_text']
    assert '17.05.2029' in result['forecast_text'] and 'не прогноз РНВ' in result['forecast_text']
    assert raw==before
    for key,value in [('cut','2026-12-22'),('source_sha256','b'*64),('profile_revision',4)]:
        other=copy.deepcopy(raw);other['weighted_construction_forecast'][key]=value
        assert executive_summary(other)==other


def test_zero_fact_past_start_is_a_duration_scenario_not_an_executive_date():
    from developaid_schedule_weighted_forecast import calculate
    row = dict(id='parallel', weight=1, start='2026-02-20', end='2027-06-20',
               progress=0, source_date='2026-12-17', object='К1', group='Благоустройство')
    for cut, date in [('2026-12-24', '2028-04-22'), ('2026-12-29', '2028-04-27')]:
        w = calculate([row], cut, target='2027-09-30')
        assert w['finish'] == date and '485' in w['start_warning']
        raw = dict(cut=cut, finish='2029-05-17', weighted_construction_forecast=w)
        result = executive_summary(raw)
        assert result['finish'] is None and result['tail_finish'] == raw['finish']
        assert '.'.join(reversed(date.split('-'))) in result['forecast_help']
        assert 'Благоустройство' in result['forecast_text']
        for change in (dict(start='2027-03-15'), dict(progress=.25)):
            changed = calculate([dict(row, **change)], cut)
            assert not changed['start_warning']
            assert executive_summary(dict(raw, weighted_construction_forecast=changed))['finish'] == changed['finish']


def test_zero_fact_report_retains_risk_and_separate_rnv():
    from test_gpr_exec_independent_mo import fixture
    import developaid_management_report as report
    value = fixture()
    w = value['gantt']['readiness']['weighted_construction_forecast']
    w['start_warning'] = 'Нужна дата начала.'
    summary = report._report_gpr_summary(value)
    assert summary['finish'] is None
    tiles = {t['gpr_role']:t for t in report.tiles(value) if t.get('gpr_role')}
    assert tiles['forecast']['value'] == 'Не определено'
    assert tiles['tail_risk']['value'] == '17.05.2029'
    body = report._gantt_html(value)
    assert 'data-project-forecast=""' in body
    assert 'Сценарий полного переноса до 21.04.2028' in body
    assert report._executive_schedule(value)['rnv_forecast'] is None
