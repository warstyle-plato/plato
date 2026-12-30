import pytest
import developaid_management_report as report
from market_search import salesroom, sales_store
from test_the_report_follows_bookings_to_deals import _report, DEALS


@pytest.mark.parametrize("tail", ["", "неизвестно", "3", "2 квартира № 22", "0 квартира № 22", "0 уточняется"])
def test_unknown_is_not_zero(tail):
    text = "Текущих броней: " + tail
    assert salesroom.booked_lots(text) is None
    read = salesroom.append_message(None, "2026-10-20", "", _report("21"))
    read = salesroom.append_message(read, "2026-10-21", "", text)
    assert "нет полного" in salesroom.booking_coverage(read, "2026-10-21")
    outcome = salesroom.booking_outcomes(read, [], None, "2026-10-19", "2026-10-21")
    assert outcome["latest"] == "2026-10-20" and not outcome["period"]
    assert outcome["held"][0]["apartment"] == "21"


def test_warning_in_both_outputs():
    from test_management_report_analytics import _full
    read = salesroom.append_message(None, "2026-10-20", "", _report("21"))
    read = salesroom.append_message(read, "2026-10-22", "", _report())
    assert not salesroom.booking_coverage(read, "2026-10-22")
    assert "Предыдущего" in salesroom.booking_coverage(None, "2026-10-21")
    sales_store.save(sales_store.default_dir(), "Север", {
        "contracting": {"rows": DEALS}, "salesroom": read}, "test.xlsx")
    block = report.sales("Север", "week", "2026-10-21")
    assert "Последний список от 20.10.2026" in block["booking_warning"]
    built = _full()
    built["sales"] = block
    for page in (report.render_text(built), report.render_html(built)):
        assert block["booking_warning"] in page
        assert "На 20.10.2026 в списке" in page
        assert "Сейчас в списке" not in page


@pytest.mark.parametrize('correction', ['2 квартира № 23 квартира № 23',
                                         '2 квартира № 23', '2 паркинг № 1 паркинг № 1'])
def test_partial_revision_invalidates_earlier_zero(correction):
    read = salesroom.append_message(None, '2026-10-20', '', _report('23', '24'))
    read = salesroom.append_message(read, '2026-10-21', '', _report())
    read = salesroom.append_message(read, '2026-10-21', '', 'Текущих броней: ' + correction)
    assert 'нет полного' in salesroom.booking_coverage(read, '2026-10-21')
    outcome = salesroom.booking_outcomes(read, [], None, '2026-10-19', '2026-10-21')
    assert outcome['latest'] == '2026-10-20' and len(outcome['held']) == 2
