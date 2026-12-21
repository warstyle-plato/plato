import pytest

import developaid_contract_files as files


def proposal(*, change=None, record=None, duplicate='', choice=False):
    name = 'Полевые контрольные испытания грунтов сваями на стенде'
    position = dict(name=name, unit='шт', quantity=2, number='1', amount={'total': 4},
                    group=dict(name='Испытание свай. Корпус №1'))
    estimate = dict(positions=[position], scope='full')
    day = '2025-03-02'
    line = dict(code='a', name=name, unit='шт', quantity=2, section='Испытание свай Корпус1',
                daily_plan={day: 2}, start=day, finish=day, segments=[dict(start=day, finish=day)],
                dates_from=dict(start='daily_plan', finish='daily_plan'))
    line.update(change or {})
    chart = dict(lines=[line])
    if duplicate == 'position':
        estimate['positions'].append(dict(position, number='2', quantity=4))
    if duplicate == 'line':
        chart['lines'].append(dict(line, code='b', quantity=4))
    doc = dict(schedule=chart, estimates=[estimate], gpr_status='accepted', gpr_choice_event_id='test')
    doc.update(record or {})
    result = files._proposal(doc, estimate, doc)
    key = result['positions'][0]['key']
    files._daily_exact_links(doc, estimate, doc, result, {key: None} if choice else {})
    return result['positions'][0]


def test_selected_daily_operation_is_proposed():
    item = proposal()
    assert item['status'] == 'proposed'
    assert [x['code'] for x in item['lines']] == ['a']
    assert not item['suggested']


@pytest.mark.parametrize('args', [
    dict(change=dict(section='Испытание свай Корпус2')),
    dict(change=dict(section='Испытание свай Корпус1 этаж 3')),
    dict(change=dict(daily_plan={'2025-03-01': 2})),
    dict(change=dict(daily_plan={'2025-03-02': 3})),
    dict(change=dict(quantity=True)), dict(change=dict(corrected=True)),
    dict(record=dict(gpr_choice_event_id=None)), dict(record=dict(gpr_status='pending_signed_confirmation')),
    dict(record=dict(schedule_withdrawal=True)), dict(duplicate='position'), dict(duplicate='line'),
    dict(choice=True),
])
def test_ambiguous_or_unverified_operation_stays_out_of_plan(args):
    item = proposal(**args)
    assert item['status'] == 'review' and not item['lines']
