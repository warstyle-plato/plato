
from datetime import date

from lxml import html
from openpyxl import Workbook

import developaid_management_report as report
import developaid_monthly_budget as budget


MONTH = "2026-12-01"
CUTOFF = date(2026, 12, 12)


def _payment_sheet(path, subcontractor_heading="Субподрядчик"):
    wb = Workbook()
    sheet = wb.active
    sheet.title = "Реестр платежей"
    for column, heading in {
        "B": "Контрагент", "C": "Договор", "G": "Код ССР",
        "I": "Дата платежа", "J": "Оплачено", "K": "Источник",
        "L": subcontractor_heading, "M": "Номер договора", "N": "Аванс/выполнение/ГУ",
    }.items():
        sheet[f"{column}9"] = heading

    rows = [
        ("Учебный генподрядчик", "2.2.1", date(2026, 12, 1), 100, 'Суб <А>', "С-1"),
        ("Учебный генподрядчик", "2.2.1", date(2026, 12, 2), 20, 'суб <А>', "с-1"),
        ("Учебный генподрядчик", "2.2.1", date(2026, 12, 3), 30, None, None),
        ("Прямой подрядчик", "2.2.1", date(2026, 12, 4), 70, None, None),
        ("Учебный генподрядчик", "2.2.1", date(2026, 12, 13), 500, "После среза", "С-2"),
        ("Учебный генподрядчик", "2.2.1", date(2026, 11, 30), 600, "До месяца", "С-3"),
        ("Учебный генподрядчик", "1.1", date(2026, 12, 3), 800, "За пределами строк сводки", "С-4"),
    ]
    for row_index, (payee, code, day, value, subcontractor, contract) in enumerate(rows, 10):
        for column, field in {
            "B": payee, "C": "Основной-1", "G": code, "I": day, "J": value,
            "K": "собственные", "L": subcontractor, "M": contract,
        }.items():
            sheet[f"{column}{row_index}"] = field
    wb.save(path)


def test_native_rss_subcontractor_drilldown_keeps_month_totals(tmp_path):
    source = tmp_path / "rss.xlsx"
    _payment_sheet(source)
    rows = budget._recipients(source, MONTH, CUTOFF)
    assert [(row["name"], row["amount"]) for row in rows] == [
        ("Учебный генподрядчик", 150), ("Прямой подрядчик", 70),
    ]
    assert rows[0]["allocation"] == [{"name": "Суб <А>", "contract": "С-1", "amount": 120}]
    assert rows[0]["unallocated_count"] == 1
    assert rows[0]["unallocated_amount"] == 30
    assert not rows[1]["allocation"]
    assert sum(row["amount"] for row in rows) == sum(
        row["amount"] for row in budget._month_rows(source, MONTH, CUTOFF)
    ) == 220
    assert budget._recipients(source, MONTH, CUTOFF, top=1) == rows[:1]
    result = report._budget_depth_html({"month": MONTH, "recipients": rows}, CUTOFF)
    dom = html.fragment_fromstring(result, create_parent="div")
    summary, = dom.xpath('.//details/summary')
    assert summary.text == "Субподрядчики по РСС"
    lines = dom.xpath('.//details/ul/li/text()')
    assert lines == ["Суб <А> · договор С-1 · 120 ₽", "Без расшифровки в РСС · 30 ₽"]
    assert "Расшифровки по субподрядчикам в РСС нет." in dom.text_content()
    assert "Итого по 2 крупнейшим" in dom.text_content()
    assert dom.xpath('.//table/tr[last()]/td[last()]/b/text()') == ["220 ₽"]
    assert "не подтверждают отдельные переводы" in dom.text_content()
    assert "Суб &lt;А&gt;" in result


def test_unrecognized_allocation_heading_is_not_used_to_infer_subcontractor(tmp_path):
    source = tmp_path / "unknown-heading.xlsx"
    _payment_sheet(source, "Заметки")
    row = budget._recipients(source, MONTH, CUTOFF, top=1)[0]
    assert row["name"] == "Учебный генподрядчик"
    assert row["allocation"] == []
    assert row["unallocated_amount"] == row["amount"] == 150
