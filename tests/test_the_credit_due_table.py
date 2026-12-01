"""Погашение НКЛ: когда возникают обязательства и хватит ли на них эскроу.

Владелец, 27.10.2026 (ТЗ через «Контроль очерёдности PR»):
- обязательства — прямо из графиков договоров (доля × полный лимит), без модели
  выборок; ожидаемое увеличение лимита («Потребность в допфинансировании
  банка» сводки) — по графику и на условиях НКЛ 2025;
- проценты — в двух сценариях эскроу: по нынешнему темпу и по плану финмодели,
  с платой за лимит и накопленным за отсрочку; над таблицей — «Проценты сверх
  долга: X по темпу, Y по плану (разница Z)» и «хватает до … / первый недостаток»;
- по каждой дате словами: «гасим X (долг Y + проценты Z). На эскроу … будет W.
  Хватает / Не хватает N: их нужно внести из своих денег, иначе банк вправе
  объявить дефолт»; нарастающим итогом: остаток эскроу переходит дальше,
  внесённое своё учитывается; итог — «Всего своих денег понадобится S … (S0 без
  увеличения лимита)».

Запуск: python3 -m pytest tests/test_the_credit_due_table.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import developaid_credit_sources as sources  # noqa: E402
import developaid_management_report as report  # noqa: E402
from market_search import contracting  # noqa: E402
from test_credit_repayment_from_loaded_data import (  # noqa: E402,F401
    M, PROJECT, _isolated, _project)

SCHEDULE = [("2027-09-30", 0.61 * 5485.689), ("2027-12-30", 0.07 * 5485.689),
            ("2028-03-30", 0.07 * 5485.689), ("2028-06-30", 0.07 * 5485.689),
            ("2028-09-30", 0.08 * 5485.689), ("2028-12-30", 0.08 * 5485.689),
            ("2029-03-30", 0.02 * 5485.689 + 0.23 * 1125), ("2029-06-30", 0.39 * 1125),
            ("2029-09-30", 0.38 * 1125)]


def _built(monkeypatch):
    _project()
    monkeypatch.setattr(report, "_monitor_view", lambda p, e: {"dashboard": {
        "funding": {"known": False, "reason": "нет"},
        "schedule": {"approved_finish": "2027-09-30"}}})
    return report.build(PROJECT, "week", "2026-10-18")


def test_obligations_come_from_the_contract_schedules(monkeypatch):
    """Доля × полный лимит по графикам НКЛ 2025 и НКЛ 2026: 6 610,7 млн ₽."""
    due = _built(monkeypatch)["credit_due"]
    assert due["state"] == "ok"
    assert [(row["date"], row["principal"]) for row in due["rows"]] == [
        (day, pytest.approx(amount * M)) for day, amount in SCHEDULE]
    assert due["rows"][0]["principal"] == pytest.approx(3346.27 * M, abs=0.01 * M)
    assert due["principal_total"] == pytest.approx(6610.689 * M)
    # В примере потребности по модели нет — увеличения лимита нет, и сказано почему.
    assert due["extra"] == 0.0 and due["extra_reason"]


def test_interest_in_two_escrow_scenarios_comes_from_the_forecast(monkeypatch):
    built = _built(monkeypatch)
    due = built["credit_due"]
    # По темпу — все проценты, плата и отложенное базового прогноза раздела, ни
    # одной не потеряно и не задвоено.
    base = built["credit"]["base"]["rows"]
    assert due["interest_total"]["pace"] == pytest.approx(
        sum(row["interest_and_fees"] for row in base))
    # По плану финмодели — тот же расчёт с рядом эскроу финмодели: эскроу
    # другое, значит и ставка по покрытию, и проценты другие.
    assert due["interest_total"]["fm"] is not None
    assert due["interest_total"]["fm"] != pytest.approx(due["interest_total"]["pace"])
    # Эскроу к дате — тот же прогноз, что «Эскроу по кварталам», и тот же ряд плана.
    escrow = built["funding"]["escrow"]
    first = due["rows"][0]
    assert first["escrow"]["pace"] == pytest.approx(
        contracting.keeping_at(escrow["queues"][0], "2027-09"))
    assert first["escrow"]["fm"] == pytest.approx(
        contracting.plan_on(escrow["plan_escrow"], "2027-09"))
    pace, fm = due["interest_total"]["pace"], due["interest_total"]["fm"]
    assert report.credit_interest_line(due) == (
        f"Проценты сверх основного долга: {report._rub(pace)} по нынешнему темпу продаж, "
        f"{report._rub(fm)} по плану финмодели (разница {report._rub(abs(pace - fm))}).")


def test_own_money_carries_the_escrow_over():
    """Эскроу 100 к первой дате, платежи 60, 60, 10: остаток 40 идёт на второй
    платёж (своих 20), третий — целиком своими (10). Сверка каждой даты
    отдельно с полным эскроу ошибочно сказала бы «хватает» трижды."""
    rows = [{"principal": amount, "principal_base": amount,
             "interest": {"pace": 0.0}, "interest_base": {"pace": 0.0},
             "escrow": {"pace": 100.0}, "money": {"pace": 100.0},
             "total": {}, "left": {}, "own": {}}
            for amount in (60.0, 60.0, 10.0)]
    report._own_money(rows, "pace")
    assert [row["left"]["pace"] for row in rows] == [100.0, 40.0, 0.0]
    assert [row["own"]["pace"] for row in rows] == [0.0, 20.0, 10.0]


def _with_the_increase(built, reconciliation=None):
    funding = dict(built["funding"], limit={
        "known": True, "approved": 9000 * M, "need_basis": "model",
        "deficit_ladder": {"total": 2400 * M}})
    if reconciliation is not None:
        funding['limit']['reconciliation'] = reconciliation
    linked = (report.sales_link(PROJECT) or {}).get("sales_project") or ""
    plan = report._credit_on_plan(PROJECT, linked, None, report._date(built["end"]),
                                  {"schedule": {"approved_finish": "2027-09-30"}},
                                  {"credit": built["credit"], "funding": funding})
    return report.credit_due(built["credit"], funding, plan)


def test_the_limit_increase_is_on_the_first_loan_schedule(monkeypatch):
    built = _built(monkeypatch)
    plain, due = built["credit_due"], _with_the_increase(built)
    # Сумма — «Потребность в допфинансировании банка» сводки; график — НКЛ 2025.
    assert due["extra"] == pytest.approx(2400 * M)
    assert due["rows"][0]["principal_extra"] == pytest.approx(0.61 * 2400 * M)
    assert due["principal_total"] == pytest.approx((6610.689 + 2400) * M)
    # Без увеличения — ровно прежний расчёт.
    assert due["own_total"]["pace_base"] == pytest.approx(plain["own_total"]["pace"])
    assert due["interest_base_total"]["pace"] == pytest.approx(plain["interest_total"]["pace"])
    # Проценты увеличения — как у НКЛ 2025, в той же доле к её лимиту, но без
    # отложенного до даты РСС: тогда увеличения ещё не было.
    rows = built["credit"]["base"]["rows"]
    nkl = sum(report._loan_interest(row["loans"].get("nkl2025")) for row in rows)
    past = built["credit"]["opening_deferred"]["nkl2025"]
    assert past > 0
    assert due["interest_total"]["pace"] - due["interest_base_total"]["pace"] == \
        pytest.approx((nkl - past) * 2400 / 5485.689)
    own = due["own_total"]
    assert own["pace"] > own["pace_base"]
    assert report.credit_lines(due)[-1] == (
        f"За весь срок, по 30.09.2029, своих денег понадобится {report._rub(own['pace'])} по "
        f"нынешнему темпу / "
        f"{report._rub(own['fm'])} по плану ФМ, пик — {report._day(due['peak'])}; это с "
        f"учётом увеличения лимита на 2,40 млрд ₽ ({report._rub(own['pace_base'])} без него).")
    page = report._credit_due_html(due)
    assert 'data-financing="base"' in page and 'data-financing="extra"' in page
    assert page.count("<table class='credit-due'>") == 2
    assert "условия приняты как у НКЛ 2025" in page


def test_each_date_in_the_owner_words_and_the_same_lines_everywhere(monkeypatch):
    built = _built(monkeypatch)
    due = built["credit_due"]
    first = due["rows"][0]
    assert first["own"]["pace"] > 0.5  # в примере эскроу не хватает
    lines = report.credit_lines(due)
    assert len(lines) == len(due["rows"]) + 1
    assert lines[0] == (
        f"30.09.2027 гасим {report._rub(first['total']['pace'])} (долг "
        f"{report._rub(first['principal'])} + проценты {report._rub(first['interest']['pace'])})."
        f" На эскроу к этой дате скорее всего будет {report._rub(first['escrow']['pace'])} (по "
        f"нынешнему темпу; по плану ФМ было бы {report._rub(first['escrow']['fm'])}). Не "
        f"хватает {report._rub(first['own']['pace'])}: их нужно внести из своих денег, иначе "
        "банк вправе объявить дефолт.")
    verdict, main = report.credit_verdict(due), report.credit_main(due)
    assert verdict.startswith("Первый недостаток — 30.09.2027: не хватает ")
    assert "дефолт" in main and main.startswith("30.09.2027 гасим ")
    assert main.endswith(lines[-1])

    page = report.render_html(built)
    section = page[page.index("id='block-credit'"):]
    section = section[:section.index("<h2", 1)]
    # Две строки над таблицей, таблица — две группы (наш прогноз и план ФМ), текст
    # по датам и одна строка допущений.
    table = section.index("<table class='credit-due'>")
    assert section.index(report.credit_interest_line(due)) < table
    assert section.index(verdict) < table
    for head in ("Наш прогноз (нынешний темп продаж)", "План финмодели"):
        assert f">{head}</th>" in section, head
    assert section.count("<th>Не хватает</th>") == 2
    assert section.count("<th>Нарастающим итогом</th>") == 2
    for line in lines:
        assert line in section
    assert "<details class='credit-more'><summary>Как посчитано" in section
    for word in ("выписка банка", "не загружены", "загрузите", "Статус не определён"):
        assert word not in section.split("<details")[0], word
    # «Главное» и сообщение — первая дата и итог; «Финансирование» и плитка — вывод.
    found = {item["topic"]: item for item in built["findings"]}
    assert found["Погашение кредитов"]["text"] == main
    assert f"Погашение кредитов: {main}" in report.render_text(built)
    assert f"Хватит ли эскроу на платежи по НКЛ с процентами: {verdict}" in page
    tiles = {item["label"]: item for item in report.tiles(built)}
    # Плитка — первый платёж, к вводу, а не сумма за весь срок (владелец, 28.10.2026:
    # «бредовое число и пояснение» на «не хватает 6,88 млрд — первый раз 30.09.2027»).
    tile = tiles["Хватит ли эскроу на погашение кредита"]
    first = due["rows"][0]
    assert tile["value"] == f"не хватает {report._rub(first['own']['pace'])}"
    assert tile["note"].startswith("По действующим НКЛ, без увеличения лимита. ")
    assert due["extra_reason"] in tile["note"]
    assert (
        f"30.09.2027 по графикам НКЛ платёж {report._rub(first['total']['pace'])} (долг "
        f"{report._rub(first['principal'])} и проценты {report._rub(first['interest']['pace'])}), "
        f"на эскроу к этой дате {report._rub(first['escrow']['pace'])} по нашему прогнозу.") \
        in tile["note"]
    assert report._rub(due["own_total"]["pace"]) not in tile["note"]
    # Сумма за весь срок — под таблицей, с подписью, из чего она сложена.
    assert "Это не нехватка к вводу" in page


def test_the_tile_names_the_increase_and_compares_the_same_first_date(monkeypatch):
    built = _built(monkeypatch)
    due = _with_the_increase(built)
    built["credit_due"] = due
    first = due["rows"][0]
    tile = next(item for item in report.tiles(built)
                if item["label"] == "Хватит ли эскроу на погашение кредита")
    assert tile["value"] == f"не хватает {report._rub(first['own']['pace'])}"
    assert tile["note"].startswith(
        f"С учётом расчётного увеличения лимита банка на {report._rub(due['extra'])}. ")
    assert f"Условия увеличения приняты как у {due['first_short']}" in tile["note"]
    assert "это допущение расчёта" in tile["note"]
    assert ("Без увеличения лимита к этой же дате по нашему прогнозу не хватает "
            f"{report._rub(first['own']['pace_base'])}.") in tile["note"]
    assert report._rub(due["own_total"]["pace_base"]) not in tile["note"]
    assert tile["note"] in report.render_html(built)


@pytest.mark.parametrize("base,interest,expected", [
    (0.0, 18.0, "эскроу хватает."),
    (None, 18.0, "результат не посчитан."),
    (32.0, None, "не хватает 32 ₽ (без процентов: они не посчитаны)."),
])
def test_the_tile_preserves_zero_missing_and_unknown_interest(base, interest, expected):
    block = {"extra": 240.0, "first_short": "Тестовая НКЛ", "rows": [{
        "date": "2033-06-30", "principal": 360.0,
        "interest": {"pace": 48.0}, "interest_base": {"pace": interest},
        "total": {"pace": 408.0}, "escrow": {"pace": 200.0},
        "own": {"pace": 208.0, "pace_base": base, "fm": None},
    }]}
    note = report._first_due_words(block)
    assert note.endswith("Без увеличения лимита к этой же дате по нашему прогнозу " + expected)


def test_a_project_without_credit_terms_says_why(monkeypatch):
    monkeypatch.setattr(report, "_monitor_view", lambda p, e: {"dashboard": {
        "funding": {"known": False, "reason": "нет"}, "schedule": {}}})
    built = report.build("Другой проект", "week", "2026-10-18")
    assert built["credit_due"]["state"] == "missing"
    assert built["credit_due"]["reason"] == built["credit"]["reason"]
    assert "Условия кредитов проекта «Другой проект» в системе не заведены" in \
        report.render_html(built)


def test_the_plan_scenario_raises_the_escrow_to_the_plan_only():
    """Эскроу по плану финмодели: после даты РСС — до плана каждого месяца, после
    раскрытия ряд не читается (он уже гасит кредит), выше плана — не вниз."""
    plan = {"series": {"2026-11": 50 * M, "2026-12": 120 * M, "2027-01": 200 * M,
                       "2027-02": 30 * M}, "cut": "2027-01"}
    got = sources._plan_forecast(plan, 80 * M, "2026-10-18", "2027-03-31")
    assert [(item["date"], item["amount"]) for item in got["contracts"]] == [
        ("2026-12-31", pytest.approx(40 * M)), ("2027-01-31", pytest.approx(80 * M))]
    assert got["sales"] == []


def test_without_interest_the_debt_and_escrow_are_still_told(monkeypatch):
    """Прод 27.10.2026, «Кутузов Сити»: «Хватит ли эскроу на платежи по НКЛ, не
    посчитано: не посчитаны проценты». Владелец: «Нет якобы данных» — графики
    НКЛ и эскроу известны. Без процентов сводка считает долг против эскроу,
    говорит «без процентов» и называет причину из пропусков прогноза. (Саму
    причину на проде — поздний ряд ставки финмодели — чинит модуль кредитов.)"""
    built = _built(monkeypatch)
    for row in built["credit"]["base"]["rows"]:
        row["interest_and_fees"] = None
    gap = "Нет ключевой ставки на 01.05.2025 — проценты не рассчитаны."
    built["credit"]["base"]["gaps"] = [gap]
    due = report.credit_due(built["credit"], built["funding"], None)
    built["credit_due"] = due
    first = due["rows"][0]
    assert first["interest"]["pace"] is None
    reason = due["interest_reason"]["pace"]
    assert reason == gap.rstrip(".")
    # Долг и эскроу посчитаны: недостаток — по долгу, без процентов.
    assert first["own"]["pace"] == pytest.approx(
        max(0.0, first["principal"] - first["escrow"]["pace"]))
    verdict = report.credit_verdict(due)
    assert "не посчитано" not in verdict
    assert verdict.endswith(f" — без процентов: их не посчитали ({reason}).")
    main = report.credit_main(due)
    assert main.startswith(f"30.09.2027 гасим основной долг {report._rub(first['principal'])} и "
                           "проценты (их не посчитали), на эскроу к этой дате скорее всего будет ")
    assert report.credit_interest_line(due) == \
        f"Проценты сверх основного долга не посчитаны: {reason}."
    tiles = {item["label"]: item for item in report.tiles(built)}
    tile = tiles["Хватит ли эскроу на погашение кредита"]
    assert tile["value"] != "нет данных" and "проценты не посчитаны" in tile["note"]
    # Причины в пропусках нет — сводка всё равно называет дату пустых процентов.
    built["credit"]["base"]["gaps"] = []
    assert report.credit_due(built["credit"], built["funding"], None)["interest_reason"][
        "pace"] == "в прогнозе кредитов нет процентов на " + report._day(
            built["credit"]["base"]["rows"][0]["date"])


def test_the_table_shows_both_shortfalls_and_their_running_totals(monkeypatch):
    """«Нагляднее… сколько не хватает по ФМ и сколько по нашему прогнозу и
    накопленный итог» (владелец, 28.10.2026): в каждой группе — «Не хватает» к
    дате и «Нарастающим итогом»; последняя нарастающая сумма — итог своих денег;
    недостаток выделен."""
    import re

    due = _built(monkeypatch)["credit_due"]
    page = report._credit_due_html(due)
    table = page[page.index("<table class='credit-due'>"):page.index("</table>")]
    lines = re.findall(r"<tr>(.*?)</tr>", table)
    body = [line for line in lines if line.startswith("<td>")]
    assert len(body) == len(due["rows"])
    running = {"pace": 0.0, "fm": 0.0}
    for row, line in zip(due["rows"], body):
        cells = re.findall(r"<td[^>]*>(.*?)</td>", line)
        for key in running:
            running[key] += row["own"][key]
        shown = [cell for cell in cells if cell]
        assert report._nb(running["pace"]) in shown or running["pace"] <= 0.5
        assert report._nb(running["fm"]) in shown or running["fm"] <= 0.5
    assert running["pace"] == pytest.approx(due["own_total"]["pace"])
    assert running["fm"] == pytest.approx(due["own_total"]["fm"])
    # Недостаток — красным, «хватает» — зелёным.
    assert "<td class='short'>" + report._nb(due["rows"][0]["own"]["pace"]) + "</td>" in table


def test_sales_after_commissioning_pay_the_loans_too(monkeypatch):
    """«Продажи после РНВ почему-то не учтены… По ФМ точно план есть после
    ввода» (владелец, 28.10.2026). После ввода эскроу не растёт, но продажи
    идут: деньги от них прибавляются к эскроу и тоже гасят НКЛ. По нашему
    прогнозу — нынешний темп, пока не распродан остаток; по плану финмодели —
    её помесячный план после месяца раскрытия."""
    built = _built(monkeypatch)
    funding = built["funding"]
    basis = funding["escrow"]["queues"][0]
    monkeypatch.setitem(basis, "sales_pace", 100 * M)
    monkeypatch.setitem(basis, "data_month", "2026-10")
    span = 11                                   # ноябрь 2026 — сентябрь 2027, до ввода
    sales = {"state": "ok", "pool": {"total": {"pool_amount": 9000 * M + span * 100 * M,
                                               "sold_amount": 8500 * M}},
             "fm_by_month": {"2027-09": 999 * M, "2027-10": 200 * M, "2027-11": 200 * M,
                             "2027-12": 200 * M, "2028-01": 300 * M}}
    plain = report.credit_due(built["credit"], funding, None)
    due = report.credit_due(built["credit"], funding, None, sales)
    after = due["sales_after"]
    # Остаток к продаже: 9 000 + 11 × 100 − 8 500 − 11 × 100 (до ввода) = 500 млн.
    assert after["pace"]["cap"] == pytest.approx(500 * M)
    rows = {row["date"]: row for row in due["rows"]}
    first, december = rows["2027-09-30"], rows["2027-12-30"]
    assert first["after"]["pace"] == 0 and first["money"]["pace"] == first["escrow"]["pace"]
    # Октябрь — декабрь 2027 по 100 млн; к марту 2028 — весь остаток 500 млн.
    assert december["after"]["pace"] == pytest.approx(300 * M)
    assert rows["2028-03-30"]["after"]["pace"] == pytest.approx(500 * M)
    assert rows["2029-09-30"]["after"]["pace"] == pytest.approx(500 * M)
    # План ФМ — после месяца ввода (сентябрь 2027 уже в ряде эскроу).
    assert december["after"]["fm"] == pytest.approx(600 * M)
    assert rows["2028-03-30"]["after"]["fm"] == pytest.approx(900 * M)
    # Деньги от продаж уменьшают свои деньги ровно на учтённые продажи.
    assert plain["own_total"]["pace"] - due["own_total"]["pace"] == pytest.approx(500 * M)
    page = report._credit_due_html(due)
    assert "<th>Эскроу и продажи к дате</th>" in page
    assert ("После ввода к ним прибавляются деньги от продаж: по нашему прогнозу — 100,0 млн ₽ "
            "в месяц, пока не распродан остаток 500,0 млн ₽; по плану финмодели — по её "
            "графику, 900,0 млн ₽ к 30.09.2029.") in page
    assert "остаток эскроу и продажи после ввода" in " ".join(report.credit_lines(due))


def test_both_financing_variants_show_every_date_and_their_own_cumulative_gap(monkeypatch):
    import copy
    import re
    due = _with_the_increase(_built(monkeypatch))
    before = copy.deepcopy(due)
    page = report._credit_due_html(due)
    for name, suffix in [('base', '_base'), ('extra', '')]:
        section = page.split('data-financing="'+name+'"', 1)[1].split('</section>', 1)[0]
        table = section.split("<table class='credit-due'>",1)[1].split('</table>',1)[0]
        lines = [line for line in re.findall(r'<tr>(.*?)</tr>', table) if line.startswith('<td>')]
        assert len(lines) == len(due['rows'])
        running = {'pace': 0., 'fm': 0.}
        for row, line in zip(due['rows'], lines):
            assert report._day(row['date']) in line
            cells = re.findall(r'<td[^>]*>(.*?)</td>', line)
            for key, offset in [('pace', 2), ('fm', 6)]:
                gap = row['own'][key+suffix]
                running[key] += gap
                assert cells[offset+2] == (report._nb(gap) if gap > .5 else 'хватает')
                assert cells[offset+3] == (report._nb(running[key]) if running[key] > .5 else '—')
            assert running['pace'] <= due['own_total']['pace'+suffix]+.01
        assert running['pace'] == pytest.approx(due['own_total']['pace'+suffix])
        assert running['fm'] == pytest.approx(due['own_total']['fm'+suffix])
    assert due == before


def test_current_funding_reconciliation_supplies_the_extra_amount(monkeypatch):
    built = _built(monkeypatch)
    due = _with_the_increase(built, {'calculated_additional': 1700*M, 'confirmed_additional': None,
                                   'budget': 9000*M, 'primary_source_gate': 'BLOCKED'})
    assert due['extra'] == 1700*M  # not the obsolete 2400M ladder
    assert due['extra_known'] and 'допущение' in due['extra_note']
    assert due['rows'][0]['principal_extra'] == pytest.approx(.61*1700*M)
    assert due['own_total']['pace_base'] == pytest.approx(built['credit_due']['own_total']['pace'])
    assert '1,70 млрд' in report._credit_due_html(due)


@pytest.mark.parametrize('amount', [None, True, float('nan'), -1])
def test_unknown_extra_never_falls_back_to_an_old_amount_or_claims_zero_need(monkeypatch, amount):
    due = _with_the_increase(_built(monkeypatch), {'budget':9000*M, 'calculated_additional':amount})
    assert not due['extra_known']
    section = report._credit_due_html(due).split('data-financing="extra"',1)[1].split('</section>',1)[0]
    assert 'Не рассчитано' in section and 'хватает' not in section
    assert '<table' not in section


@pytest.mark.parametrize('bridge',[{}, [], 'invalid'])
def test_present_but_invalid_reconciliation_never_revives_the_old_ladder(monkeypatch, bridge):
    due = _with_the_increase(_built(monkeypatch), bridge)
    assert not due['extra_known'] and due['extra'] == 0
    section = report._credit_due_html(due).split('data-financing="extra"',1)[1].split('</section>',1)[0]
    assert 'Не рассчитано' in section


def test_known_zero_extra_keeps_both_explicit_variants(monkeypatch):
    due = _with_the_increase(_built(monkeypatch), {'budget':9000*M, 'calculated_additional':0.})
    assert due['extra_known'] and due['extra'] == 0
    page = report._credit_due_html(due)
    assert page.count("<table class='credit-due'>") == 2
    assert 'Не рассчитано' not in page


@pytest.mark.parametrize('width', [390,1440])
def test_financing_comparison_is_visible_in_html_and_a4_pdf(monkeypatch, tmp_path, width):
    import io
    from playwright.sync_api import sync_playwright, expect
    from pypdf import PdfReader
    from browser import chromium_or_skip
    built = _built(monkeypatch)
    due = _with_the_increase(built, {'budget':9000*M, 'calculated_additional':1700*M})
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=str(chromium_or_skip()))
        page = browser.new_page(viewport={'width':width,'height':960})
        page.set_content('<meta charset="utf-8"><style>'+report.REPORT_STYLE+'</style>'+report._credit_due_html(due))
        for name in ['base','extra']:
            host = page.locator('[data-financing="'+name+'"]')
            expect(host.locator('h3')).to_be_visible()
            expect(host.locator('.credit-due')).to_be_visible()
            assert host.locator('.credit-due tr').count() == len(due['rows'])+3
        assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.screenshot(path=str(tmp_path/f'credit-variants-{width}.png'),full_page=True)
        raw = page.pdf(format='A4',print_background=True)
        (tmp_path/f'credit-variants-{width}.pdf').write_bytes(raw)
        text = ' '.join(' '.join((p.extract_text() or '').split()) for p in PdfReader(io.BytesIO(raw)).pages)
        assert 'Без допфинансирования' in text and 'С допфинансированием' in text
        assert '1,70 млрд' in text
        for key in ['pace','fm','pace_base','fm_base']:
            assert report._rub(due['own_total'][key]) in text
        browser.close()
