"""The sunlight window must receive the actual anchored layout territory."""
import copy
import math

import pytest

import main
import developaid_site_sunlight as sunlight

core = main.core


def square(x=0, y=0, size=100):
    cx, cy = sunlight.lonlat_to_mercator(37.6, 55.75)
    k = math.cos(math.radians(55.75))
    return [[cx + a / k, cy + b / k]
            for a, b in [(x, y), (x + size, y), (x + size, y + size), (x, y + size)]]


def parcel(number, ring, kind="land"):
    return {"found": True, "kind": kind, "cadastral_number": number, "contour_merc": [ring]}


def layout(x, site_sqm=10000):
    return core.site_massing_layout(x, {"site_sqm": site_sqm, "footprint_sqm": 600},
                                   [{"phase": 1, "above_gns_sqm": 3000}])


def rounded_points(rings):
    return [set((round(x, 2), round(y, 2)) for x, y in ring) for ring in rings]


def test_effective_territory_excludes_nonland_duplicate_and_nested_rings():
    outer = square()
    x = {"_land_lookup": {"results": [
        parcel("50:1:1:1", outer),
        parcel("50:1:1:2", square(20, 20, 10)),
        parcel("50:1:1:1", outer),
        parcel("50:1:1:3", square(140, 0, 20), "building"),
        parcel("50:1:1:4", square(170, 0, 20), "premise"),
    ]}}
    original = copy.deepcopy(x)
    out = layout(x)
    assert rounded_points(out["site_rings_merc"]) == rounded_points([outer])
    assert out["site_cadastral_numbers"] == ["50:1:1:1", "50:1:1:2"]
    assert x == original


def test_effective_krt_territory_does_not_claim_foreign_saved_lookup_parcels():
    krt = square()
    x = {"_krt_site": {"on": True, "rings_merc": [krt]},
         "_land_lookup": {"results": [parcel("50:1:1:99", square(300, 0))]}}
    out = layout(x)
    assert rounded_points(out["site_rings_merc"]) == rounded_points([krt])
    assert out["site_cadastral_numbers"] == []
    # It is an external land candidate even though it was in the old lookup.
    request = sunlight.normalize_request({"rings_merc": out["site_rings_merc"],
        "cadastral_numbers": out["site_cadastral_numbers"], "buildings": [], "date": "2026-04-22"})
    cad = sunlight.normalize_neighbor_parcels(x["_land_lookup"]["results"], request)
    assert cad["plots"][0]["cadastral_number"] == "50:1:1:99"


@pytest.mark.parametrize("case", ["unanchored_photo", "krt_hole", "area_mismatch", "missing", "no_site"])
def test_unmapped_layout_never_falls_back_to_raw_cadastral_geometry(case):
    x = {"_land_lookup": {"results": [parcel("50:1:1:1", square())]}}
    area = 10000
    if case == "unanchored_photo":
        x["_krt_site"] = {"on": True, "origin": "photo_outline", "area_sqm": area,
                          "shape_m": [[[0, 0], [100, 0], [100, 100], [0, 100]]]}
    elif case == "krt_hole":
        x["_krt_site"] = {"on": True, "rings_merc": [square(), square(20, 20, 10)]}
        area = 9900
    elif case == "area_mismatch":
        area = 100000
    else:
        x = {}
        if case == "no_site": area = 0
    out = layout(x, area)
    assert out["site_rings_merc"] == []
    assert out["site_cadastral_numbers"] == []
    if case != "no_site": assert out["map_note"]
