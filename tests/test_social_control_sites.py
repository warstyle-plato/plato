"""Ожидания из ответа ГлавАПУ и OCR официальных выпусков, без сети."""
import hashlib
import io
import json
from math import ceil
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

import main
import normative_parameters as audit
import normatives_registry as registry
import parking_norms

HERE = Path(__file__).parent
core = main.core


def test_grodno_api_and_xlsx():
    geo = json.loads((HERE / "mo_grodno_analysis.json").read_text())
    snap = json.loads((HERE / "social_grodno_snapshot.json").read_text())
    district = geo["district"]["properties"]["name"]
    row, = snap["transportK2ByDistrict"]
    zone, = snap["socialZoneByDistrict"]
    assert district == row["districtName"] == zone["districtName"] == "Можайский"
    assert not geo["insideTTC"] and zone["zone"] == 1 and not core.district_zone_two(district)
    p, s = snap["parkingNorms"], snap["socialNorms"]
    k1 = geo["rail_transport_availability"]["coeff_rail"]
    k2 = geo["transport_coeff_business_activity"]["coeff_ba_outside_ttc"]
    assert k1 == p["k1_under_1200m"] == .75
    assert k2 == row["coeffBaOutsideTtc"] == parking_norms.moscow_k2_for_district(district, False)["value"] == .7
    assert s["housing_mkd_m2_per_person"] == 33
    assert [p[k] for k in ("permanent_residents_per_flat","permanent_flat_base_d","guest_share_of_permanent")] == [2.1,.8,.1]
    living, commercial = 20328*.94, 20328*.06*.9
    area = living*.65
    residents = ceil(area/s["housing_mkd_m2_per_person"])
    permanent = ceil(area/(s["housing_mkd_m2_per_person"]*p["permanent_residents_per_flat"])*p["permanent_flat_base_d"])
    expected = [residents,ceil(residents*s["doo_zone1"]/1000),ceil(residents*s["school_zone1"]/1000),
                permanent,ceil(permanent*p["guest_share_of_permanent"]),ceil(commercial/p["on_site_vpp"]*k1*k2)]
    assert expected == [377,17,34,144,15,7]
    response = TestClient(core.app).post("/tep/derived", json=dict(apartment_area_sqm=area,
        residential_living_spp_sqm=living, nonresidential_np_sqm=commercial, k1=k1, k2=k2))
    assert response.status_code == 200
    assert [response.json()[k] for k in ("population","kindergarten_places","school_places",
            "parking_permanent","parking_guest","parking_onsite")] == expected
    book = audit.grodno(core, "2026-12-20")
    assert [book[k] for k in ("population","required_kindergarten_places","required_school_places",
            "parking_permanent","parking_guest","parking_attached")] == expected


def test_solmanovo_against_primary_text():
    entry = next(e for e in registry._load_registry() if e["id"]=="mo-713-30")
    def ocr(number):
        act = next(a for a in entry["amendment_chain"] if a["number"]==number)
        return " ".join((HERE.parent/act["text_file"]).read_text().split())
    divider = int(re.search(r"границах квартала, жилого района, населенного пункта определяется как сумма площадей квартир, деленная на (\d+)",ocr("762/18"))[1])
    assert "в абзаце втором пункта 5.3 слова «, а население апартаментов" in ocr("53-ПП")
    assert divider == 28
    replacements = dict(re.findall(r"цифры «(\d+)» заменить цифрами «(\d+)»",ocr("1420-ПП").split("в пункте 5.18:")[1]))
    kindergarten, school = int(replacements["65"]), int(replacements["135"])
    text = ocr("774-ПП").split("«5.12.")[1]
    share, cars = map(int,re.search(r"составляет (\d+)% от уровня автомобилизации — (\d+) автомобилей",text).groups())
    temporary = int(re.search(r"не менее — (\d+) автомобилей на 1000",text)[1])
    assert [kindergarten,school,share,cars,temporary] == [50,109,90,356,30]
    n = ceil(65361/divider)
    expected = [n,ceil(n*kindergarten/1000),ceil(n*school/1000),ceil(n*share*cars/100000),ceil(n*temporary/1000)]
    assert expected == [2335,117,255,749,71]
    _, actual = audit.solmanovo(core)
    assert [actual["population"],actual["kindergarten"]["places"],ceil(actual["school"]["required_places"]),
            actual["parking"]["permanent_spaces"],actual["parking"]["temporary_spaces"]] == expected
    assert actual["school"]["places"] == 275
    no_step = core.mo_social_program(65361, {"school_places_step":1})
    assert no_step["school"]["places"] == 255


@pytest.mark.parametrize("broken", [False,True])
def test_registered_pdf_fallback_needs_matching_bytes(monkeypatch, broken):
    entry = next(e for e in registry._load_registry() if e["id"]=="mo-713-30")
    payload = b"%PDF-isolated-fixture"
    for a in entry["amendment_chain"]:
        a["sha256"] = hashlib.sha256(payload).hexdigest()
    def fetch(url, **kwargs):
        if not url.startswith("http://publication.pravo.gov.ru/file/pdf?"):
            raise TimeoutError()
        return io.BytesIO(payload + (b"!" if broken else b""))
    monkeypatch.setattr(audit.urllib.request, "urlopen", fetch)
    facts = dict(result="ok",parking_proof=audit.parking_proof(entry),verified_pdf=audit.mo_publications(entry))
    result = audit.regional(core, {"mo-713-30":facts}, "2026-12-20")
    for key in ("mo_residents","mo_base_education","mo_permanent","mo_temp"):
        row = next(r for r in result if r["id"]==key)
        assert row["status"] == (audit.UNKNOWN if broken else audit.MATCH)
        assert not row["confirmed"]
