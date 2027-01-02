"""Mixed booking lists at the Telegram entry point. Entirely fictitious lots."""
import datetime as dt
import pytest

import developaid_management_report as reports
import developaid_monitor as monitor
from market_search import salesroom, sales_store, sales_questions, secondary_sales
from test_the_bot_reads_the_sales_chat import _Bot, core

PROJECT = 'Лунный квартал'


def daily(day, project=PROJECT):
    items = ['- паркинг № 61, 15 кв.м. сделка до 12.03.2027',
             '- квартира № 81, 4 этаж, 57 кв.м. платное бронирование',
             '- паркинг № 62, 16 кв.м. платное бронирование']
    if day == 8:
        items[-1] += ', сделка 09.02.2027'
        items += ['- квартира № 82, 41 кв.м.', '- квартира № 83, 50 кв.м.']
    return (f'Отчёт за {day:02}.02.2027 г. {project}\nВстречи: Встречи за день - 0 '
            f'Брокер тур за день - 0 ДДУ на регистрации: 0 Текущих броней: {len(items)} '
            + ' '.join(items) + ' Текущих устных броней: 0 шт.')


def test_mixed_boundaries():
    lots = salesroom.booked_lots(daily(8).replace('сделка 09.', 'дата сделки 09.'))
    assert [lot['apartment'] for lot in lots] == ['81', '82', '83']
    assert not lots[0]['deal_day']


@pytest.mark.parametrize('fail', [False, True])
def test_five_to_three(monkeypatch, tmp_path, fail):
    bot = _Bot(monkeypatch, tmp_path)
    where = sales_store.default_dir()
    sales_store.save(where, PROJECT, {'contracting': {'rows': []}}, 'test.xlsx')
    monitor._project_dir(PROJECT)
    reports.link_sales(PROJECT, PROJECT, 'test')
    bot.authorize(PROJECT)
    calls = []

    def send(chat_id, text, **kw):
        calls.append((chat_id, text))
        if fail:
            raise RuntimeError('test transport failure')
        return {'message_id': 456}

    monkeypatch.setattr(core, '_telegram_send_message', send)
    def deliver(day, project=PROJECT):
        stamp = dt.datetime(2027, 2, day, 12, tzinfo=dt.timezone.utc)
        bot.send(daily(day, project), date=int(stamp.timestamp()))
    deliver(8)
    deliver(9, 'Другой квартал')
    assert not calls
    deliver(9)
    assert len(calls) == 1, bot.outcome
    if fail:
        assert 'не отправлен' in bot.outcome
    deliver(9)
    deliver(10)
    assert len(calls) == 1
    chat, message = calls[0]
    assert chat == bot.chat['id']
    assert '№ 82' in message and '№ 83' in message and '№ 81' not in message
    assert '№ 62' in message and '09.02' in message and '№ 61' not in message


def questions(before, after, rows=()):
    history = salesroom.append_message(None, '2027-02-08', 'test', before)
    history = salesroom.append_message(history, '2027-02-09', 'test', after)
    return sales_questions.questions(history, {'rows': list(rows)}, '2026-12-01',
                                     '2027-02-09', report_text=after)


@pytest.mark.parametrize('edit', [
    lambda s: s.replace('броней: 3', 'броней: 4'),
    lambda s: s.replace('регистрации: 0', 'регистрации: 1'),
    lambda s: s.replace('паркинг № 61', 'паркинг № 62'),
    lambda s: s.replace('16 кв.м.', '18 кв.м.'),
    lambda s: s.replace('16 кв.м.', '16 кв.м. сделка 12.02.2027'),
    lambda s: s.replace('16 кв.м.', '16 кв.м. сделка до 12.02.2027'),
])
def test_no_parking_inference_from_unreliable_list(edit):
    assert not any(q['kind'] == 'parking_date' for q in questions(daily(8), edit(daily(9))))


def test_contracts_and_deadlines():
    rows = [dict(product='Квартира', unit='корп 1 кв.82', area=41, signed='2027-02-09'),
            dict(product='Машиноместо', unit='место № 62', signed='2027-02-09')]
    found = questions(daily(8), daily(9), rows)
    assert len(found) == 1 and '№ 83' in found[0]['text']
    for changed in ('сделка до 09.', 'сделка 10.', 'бронь до 09.'):
        assert len(questions(daily(8).replace('сделка 09.', changed), daily(9))) == 2


def test_dual_project_no_implicit_routing():
    pair = dict(primary=PROJECT, secondary='Юг', aliases=[])
    assert secondary_sales.destination(pair, daily(9)) == PROJECT
    assert secondary_sales.destination(pair, daily(9, 'Юг')) == 'Юг'
    assert not secondary_sales.destination(pair, daily(9, ''))


@pytest.mark.parametrize('note', ['перенесено на 12.02.2027', 'подписание 12.02.2027', '12.02.2027'])
def test_other_date_is_not_missing(note):
    after = daily(9).replace('16 кв.м.', '16 кв.м. ' + note)
    assert not any(q['kind'] == 'parking_date' for q in questions(daily(8), after))


def test_tower_is_not_parking_number():
    row = dict(product='Машиноместо', unit='корпус 62 место № 999', signed='2027-02-09')
    assert any(q['kind'] == 'parking_date' for q in questions(daily(8), daily(9), [row]))


def test_partial_mixed_list_does_not_prove_disappearance():
    assert not questions(daily(8), daily(9).replace('броней: 3', 'броней: 5'))
