import datetime as dt
import pytest
from market_search import salesroom, secondary_sales, sales_store
from test_secondary_sales import PAIR, setup_pair


def daily(name):
    return (f"Добрый вечер!\n\nОтчёт за 12.10.2026 г. {name}\n\n"
            "Наполнение эскроу за весь период 0 Встречи за день - 1 "
            "Брокер тур за день - 0 ДДУ на регистрации: 0 Текущих броней: 0")


@pytest.mark.parametrize("flat", [False, True])
def test_explicit_heading_in_chat_and_history(flat):
    for title, target in [('СЕВЕР', 'Север'), ('Юг', 'Юг'), ('Юг Парк', 'Юг')]:
        text = daily(title)
        if flat:
            text = ' '.join(text.split())
        assert secondary_sales.destination(PAIR, text) == target
        assert salesroom.report_in_scope(text, 'Север', 'Север') == (target == 'Север')


@pytest.mark.parametrize("text", [daily(""), daily("Север / Юг"), daily("Север Юг"),
                                   daily("Иной"), "Юг " + daily("Север"),
                                   daily("Север") + daily("Юг"), daily("Север") + " " + daily("Север"),
                                   daily("Север").replace("Добрый вечер!", "Добрый вечер! Юг"),
                                   daily("Север").replace("Отчёт за 12.10.2026 г.", "Отчёт")])
def test_no_implicit_or_mixed_project(text):
    assert not secondary_sales.destination(PAIR, text)
    assert not salesroom.report_in_scope(text, "Север", "Север")


def test_telegram_entry(monkeypatch, tmp_path):
    bot, where = setup_pair(monkeypatch, tmp_path)
    stamp = int(dt.datetime(2026, 10, 12, 14, tzinfo=dt.timezone.utc).timestamp())
    for title in ["Север", "Север", "Север / Юг", "", "Иной"]:
        bot.send(daily(title), stamp)
    saved = sales_store.load(where, "Север")["sources"]["salesroom"]["data"]
    assert len(saved["messages"]) == 1
    assert saved["messages"][0]["text"] == ' '.join(daily("Север").split())
    assert not bot.said
