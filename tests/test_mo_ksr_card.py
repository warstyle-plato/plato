from tests.test_mo_vri_full_page import served, full_page, core  # noqa: F401
import pytest
import io
import openpyxl


@pytest.mark.parametrize("day,price,act", [("2026-12-31",238052,"114-Р"),("2027-01-01",254672,"379-Р")])
def test_card_and_both_exports(monkeypatch, day, price, act):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")
    if day == "2027-01-01":
        with pytest.raises(core.HTTPException, match="УПКС"):
            core.vri_tep_quick("mo", "", district="Мытищи", site_area_ha=1, application_date=day)
        return
    result = core.vri_tep_quick("mo", "", district="Мытищи", site_area_ha=1, application_date=day)
    for key in ("file", "template_file"):
        book = openpyxl.load_workbook(io.BytesIO(result[key]), read_only=True)
        try:
            text = " ".join(str(v) for sheet in book for row in sheet.values for v in row)
            for item in (act, str(price), day):
                assert item in text and item in result["card"]
        finally:
            book.close()


def test_date_sent_by_page(served, monkeypatch):
    monkeypatch.setattr(core, "_MO_CALC_API_URL", "")
    with full_page(served, 1440) as (page, _, _):
        for day, price in [("2026-12-31",238052),("2027-01-01",254672),("2026-12-31",238052)]:
            with page.expect_response("**/mo/calculate") as response:
                page.evaluate("""async day=>{
                  document.getElementById('moApplicationDate').value=day;
                  await loadMoReference();
                  document.getElementById('moDistrict').value='Городской округ Мытищи';
                  document.getElementById('moArea').value='1';
                  await calculateMo('');
                }""",day)
            assert response.value.request.post_data_json["application_date"] == day
            assert response.value.json()["vri"]["market_price_rub_per_sqm"] == price
