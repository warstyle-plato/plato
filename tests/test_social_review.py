"""Проверка от документа к двигателю без обращения к ГлавАПУ и Telegram."""
from collections import Counter
import json
import math

import pytest
import main
import normative_parameters as audit
import parking_norms as parking
from scripts import social_inputs as contract

core = main.core
review = json.loads((contract.ROOT/"docs/normative/social-review.json").read_text())
records = review["positions"]


def test_fixed_cohort():
    data = contract.build(core)
    assert len(data["inputs"]) == 362
    assert len(records) + len(review["pending"]) == 64
    assert {k for k, v in data["inputs"].items() if v[4] == "source-gap"} == set(review["pending"])
    assert Counter(v["level"] for v in records.values()) == {
        "primary":43, "reprint":10, "conflict":1}
    assert all(review["pending"].values())
    with pytest.raises(ValueError, match="mo.club_sqm_per_1000"):
        contract.accept(data)


@pytest.mark.parametrize("mistake", ["number", "date", "source", "extra", "scope"])
def test_evidence_must_survive_mutation(mistake):
    def read(path):
        body = (contract.ROOT/path).read_text()
        if path != "docs/normative/social-review.json":
            return body
        card = json.loads(body)
        if mistake == "number":
            card["positions"]["mo.object.bank.min_denominator"]["expected"] = 55
        elif mistake == "date":
            card["groups"]["mo.app10"]["since"] = "2021-12-29"
        elif mistake == "source":
            del card["evidence"]["1480/45"]
        elif mistake == "extra":
            card["pending"]["mo.extra"] = "нет данных"
        else:
            card["groups"]["mo.unassigned"]["applies"] = "любая неизвестная функция"
        return json.dumps(card)
    with pytest.raises(ValueError):
        contract.check(core, read)


@pytest.mark.parametrize("name", sorted({k.split(".")[2] for k in records if k.startswith("mo.object.")}))
def test_mo_attachment_10_all_functions(name):
    key = f"mo.object.{name}."
    low, high = [records[key + edge + "_denominator"]["expected"] for edge in ("min","max")]
    for area in (999, 1000, 1001):
        result = parking.mo_required(name, area)
        a,b = low,high
        if name == "fitness":
            assert (a,b) == (25,55)
            a,b = (25,40) if area < 1000 else (40,55)
        assert result["input_unit"] == ("seats" if name == "catering" else "total_area_sqm")
        assert (result["norm_denominator_min"],result["norm_denominator_max"]) == (a,b)
        assert (result["required_spaces_min"],result["required_spaces_max"]) == (
            math.ceil(area/b),math.ceil(area/a))
    # Выбор типа функции не доказывает применимость в конкретном здании.


def test_mo_unassigned():
    for function in ("clinic","kindergarten"):
        assert parking.mo_required(function, 51)["required_spaces"] is None
    assert [parking.mo_required("", x)["required_spaces"] for x in (49,50,51)] == [1,1,2]


def test_grodno_independent_scenario():
    # Сценарий обычного МКД. Земельный участок и фактические условия отдельно.
    site = review["sites"]["grodno"]
    assert len(site["unresolved"]) == 4
    values = {k:v[0] for k,v in site["legal_inputs"].items()}
    area = 12420.408
    business = 1097.712
    assert [parking.moscow_k1_for_distance(x)["value"] for x in (1199,1200,1201)] == [.75,.9,.9]
    assert parking.moscow_k2_for_district("Можайский",False)["value"] == values["msk.k2.Можайский.0"]
    n = math.ceil(area/values["msk.sqm_per_person"])
    permanent = math.ceil(area/(33 * values["msk.household"]) * values["msk.per_flat"])
    expected = [n,math.ceil(n*44/1000),math.ceil(n*90/1000),permanent,math.ceil(permanent*.1),
                math.ceil(business/90*.75*.7),math.ceil(area/22100)+min(4,math.ceil(business/450)),
                math.ceil(n*19/1000)]
    assert expected == [377,17,34,144,15,7,4,8]
    result = audit.grodno(core, site["as_of"])
    assert [result[k] for k in ("population","required_kindergarten_places","required_school_places",
        "parking_permanent","parking_guest","parking_attached","parking_short_stop",
        "required_clinic_capacity")] == expected
    # Доли для компенсации проверяются по исходным ячейкам, до суммирования.
    book = core.vri_tep_quick("msk", site["cad"], rates_at=site["as_of"], analysis={
        "territory":{"area_ha":.5808,"district":"Можайский","cadastral_quarter":"77:07:0008006"},
        "coefficients":{"rail":.75,"business_outside_ttc":.7,"rent":.1161,"base_cost_zh_high":186939.25}})
    rows,_ = core._row_map(core._xlsx_read_tables(book["file"])["ТЭП"])
    assert [core._row_num(rows,k) for k in ("32","33","34")] == [8,5,3]


def test_solmanovo_minimum_and_project():
    site = review["sites"]["solmanovo"]
    _, s = audit.solmanovo(core)
    school = s["school"]
    minimum = math.ceil(2335*109/1000)
    assert site["school"] == dict(raw=school["required_places"], minimum=minimum,
        step=s["norms"]["school_places_step"], project=school["places"], delta=school["places"]-minimum)
    assert minimum == 255 and school["places"] == 275
    assert core.mo_social_program(65361, {"school_places_step":1})["school"]["places"] == 255
    assert s["budget_compensation"] == {"hospital_beds":14.01,"ambulance_cars":.234,"fire_cars":.467}
    assert s["jobs"]["required"] == 1167.5
    objects = {x["label"]:x["gba_sqm"] for x in s["public_premises"]}
    assert [objects[x] for x in ("Торговые объекты","Бытовое обслуживание","Общественное питание",
        "Спортивные залы","Бассейн","Аптека","Отделение полиции")] == [4644.31,763.54,560.4,247.51,34.88,60,45]
    rows = {r["id"]:r for r in audit.regional(core, {}, site["as_of"])}
    assert all(str(x) in rows["mo_base_education"]["detail"] for x in (255,275,"+20"))
    for k, actual, comparison in [("mo.mfc",16.34,27),("mo.club",350.25,35.025)]:
        assert rows[k]["actual"] == actual
        assert rows[k]["expected"] == comparison
        assert rows[k]["status"] == audit.UNKNOWN and not rows[k]["confirmed"]


def test_mozhaysky_moves_on_23_july_not_before():
    site = review["sites"]["grodno"]
    for day, zone, outputs in [("2025-07-22",2,[24,47]),("2025-07-23",1,[17,34]),
                               ("2026-12-20",1,[17,34])]:
        assert contract.district_education(site, day, 377, prior_materials=False) == (zone,outputs)
    for day in (None, "2025-04-27", "2026-12-21"):
        assert contract.district_education(site, day, 377, prior_materials=False) is None
    assert contract.district_education(site, "2025-07-23", 377) is None
    assert contract.district_education(site, "2025-07-23", 377, prior_materials=True) is None
    assert not core.district_zone_two("Можайский")


def test_club_owner_book_formula_is_not_its_label():
    import openpyxl
    source = review["evidence"]["mytishchi"]
    path = contract.ROOT / source["file"]
    formulas = openpyxl.load_workbook(path, read_only=True)
    cached = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = formulas[source["sheet"]]
        values = cached[source["sheet"]]
        assert sheet["C24"].value == "учреждения клубного типа"
        assert sheet[source["label"]].value == "15 кв.м общ.пл"
        assert sheet[source["formula"]].value == "=L2*0.15"
        assert values["L2"].value == 7143
        assert values["G24"].value == pytest.approx(7143 * .15)
        assert values["G24"].value / 7143 * 1000 == pytest.approx(core.MO_NORMS_DEFAULT["club_sqm_per_1000"])
        assert values[source["adopted"]].value == 1200
        assert formulas["раб места"]["D12"].value == "=соц!I24"
        assert cached["раб места"]["E12"].value == 20
    finally:
        formulas.close()
        cached.close()


def test_solmanovo_club_stress_does_not_overwrite_default():
    from decimal import Decimal
    card = review["sites"]["solmanovo"]["club"]
    act = review["evidence"]["60-ПП"]
    amendment = " ".join((contract.ROOT / act["file"]).read_text().split())
    assert "в абзаце третьем подпункта 1 пункта 5.22 цифры «10-20» заменить цифрой «15»" in amendment
    assert card["recommendation"][0] == records["mo.club_sqm_per_1000"]["expected"] == 15
    original = core.mo_social_program(65361)
    for name in ("model", "recommendation"):
        rate = card[name][0]
        s = original if name == "model" else core.mo_social_program(65361, {"club_sqm_per_1000": rate})
        assert s["population"] == 2335
        assert s["norms"]["club_sqm_per_1000"] == rate
        exact = Decimal(s["population"] * rate) / 1000
        club = next(r["gba_sqm"] for r in s["public_premises"] if r["label"] == "Учреждения клубного типа")
        jobs = s["jobs"]
        count = next(r["jobs"] for r in jobs["rows"] if r["label"] == "Досуговый центр")
        assert count == math.ceil(exact / 60)
        assert [rate, float(exact), club, count, jobs["from_objects"], jobs["deficit"],
                s["office_sqm"], s["public_premises_sqm"]] == card[name]
        for k in ("school", "parking", "budget_compensation"):
            assert s[k] == original[k]
    assert core.mo_social_program(65361) == original


@pytest.mark.parametrize("day,club,mfc", [
    (None,None,None), ("2025-01-28",None,None), ("2025-01-29",35.025,None),
    ("2025-02-18",35.025,None), ("2025-02-19",35.025,27)])
def test_club_and_mfc_have_separate_dates(day, club, mfc):
    rows = {r["id"]: r for r in audit.regional(core, {}, day)}
    for key, expected in (("mo.club",club), ("mo.mfc",mfc)):
        assert rows[key]["expected"] == expected
        assert rows[key]["status"] == audit.UNKNOWN and not rows[key]["confirmed"]
    assert ("Рекомендация" in rows["mo.club"]["detail"]) == (club is not None)


def test_medical_622_conditional_values():
    data = review["evidence"]["622/28"]
    assert data["url"] == review["groups"]["mo.medical"]["url"] == "https://mosreg.ru/download/document/1080053"
    assert "622/28" in review["groups"]["mo.medical"]["proof"]
    source = data["values"]
    assert source["clinic_urban"] == [14.75, 3]
    assert source["pharmacy_range"] == [60, 70]
    assert source["clinic_site_per_100"] == .1
    assert source["clinic_site_min"] == .3
    for key, expected in [("clinic_visits_per_1000",sum(source["clinic_urban"])),
                          ("clinic_site_ha",source["clinic_site_min"]),
                          ("pharmacy_sqm",source["pharmacy_range"][0])]:
        assert records["mo."+key]["level"] == "primary"
        assert core.MO_NORMS_DEFAULT[key] == expected


def test_club_and_jobs_primary_scans_preserve_conflict_status():
    assert review["evidence"]["60-ПП"]["mosreg_visual_review"]["url"] == "https://mosreg.ru/download/document/1315958"
    assert review["evidence"]["369-ПП"]["mosreg_visual_review"]["url"] == "https://mosreg.ru/download/document/1353921"
    assert records["mo.club_sqm_per_1000"]["level"] == "conflict"
    assert records["mo.club_sqm_per_1000"]["expected"] == 15
    assert core.MO_NORMS_DEFAULT["club_sqm_per_1000"] == 150
