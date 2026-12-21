import datetime as dt

import developaid_management_report as management
import developaid_monitor as monitor
from market_search import sales_store, salesroom
from test_platon_asks_the_sales_chat import _report
from test_the_bot_reads_the_sales_chat import _Bot


def test_two_reports_same_group_same_day(monkeypatch, tmp_path):
    bot = _Bot(monkeypatch, tmp_path)
    project = 'Север Сити'
    where = sales_store.default_dir()
    for name in (project, 'Юг'):
        sales_store.save(where, name, {'contracting': {'rows': []}}, 'test.xlsx')
    monitor._project_dir(project)
    management.link_sales(project, project, 'test')
    bot.authorize(project)
    lots = [f'- квартира № {n}, башня Б, 5 этаж, 52 кв.м.' for n in (11, 12, 13)]
    def send(day, title, items):
        date = dt.datetime(2026, 10, day, 18, tzinfo=dt.timezone.utc)
        text = _report(date.strftime('%d.%m.%Y'), items).replace(' г.', ' г. ' + title + '\n')
        bot.send(text, date=int(date.timestamp()))

    send(10, 'Север Сити', lots)
    send(11, 'Север-Сити', lots)
    def saved():
        return sales_store.load(where, project)['sources']['salesroom']['data']
    before = saved()
    assert len(before['messages']) == 2
    for title in ['Север Сити / ???', 'Север Сити / 東京', 'Север Сити 東京', '???', '東京', 'ЮГ', 'Неизвестный', 'Север Сити / Юг', 'Север Сити\nЮг']:
        send(11, title, [])
        assert not bot.said
        assert saved() == before
        assert 'salesroom' not in sales_store.load(where, 'Юг')['sources']
    assert len(salesroom.booking_outcomes(saved(), [], None, '2026-10-10', '2026-10-11')['held']) == 3
    send(12, project, lots[1:])
    assert len(bot.said) == 1


def test_previous_foreign_report_cannot_create_a_departure():
    from market_search import sales_questions

    lot = '- квартира № 21, башня Б, 5 этаж, 52 кв.м.'
    mixed = None
    for day, project, lots in [(10, 'Север', []), (10, 'Юг', [lot]), (11, 'Север', [])]:
        text = _report(f'{day}.10.2026', lots).replace(' г.', f' г. {project}')
        mixed = salesroom.append_message(mixed, f'2026-10-{day}', 'Test', text)
    clean = salesroom.scoped_history(mixed, 'Север', 'Север')
    assert len(mixed['messages']) == 3 and len(clean['messages']) == 2
    assert sales_questions.questions(mixed, None, None, '2026-10-11')
    assert not sales_questions.questions(clean, None, None, '2026-10-11')


def test_project_is_in_the_heading_not_visit_notes():
    match = salesroom.report_in_scope
    text = _report('10.10.2026', [])
    assert match('ЖК «Север»\n' + text + '\nКлиент сравнивал Юг', 'Север', 'Север')
    assert not match('Юг\n' + text + '\nКлиент сравнивал Север', 'Север', 'Север')
    assert not match(text.replace(' г.', ' г. Юг'), 'Север', 'Север')
    assert not match(text.replace(' г.', ' г. Север 2'), 'Север', 'Север')


def test_two_project_headers_after_flattening():
    first = _report('11.10.2026', []).replace(' г.', ' г. Север')
    second = _report('11.10.2026', []).replace(' г.', ' г. Юг')
    for separator in ('\n', ' '):
        assert not salesroom.report_in_scope(first + separator + second, 'Север', 'Север')
        undated = second.replace('за 11.10.2026 г.', '')
        assert '11.10.2026' not in undated.split('Юг')[0]
        assert not salesroom.report_in_scope(first + separator + undated, 'Север', 'Север')
