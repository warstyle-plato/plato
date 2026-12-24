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
