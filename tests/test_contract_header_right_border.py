"""A doubled border is one edge; an actual extra calendar column stays unknown.

All PDFs are generated structural fixtures. No retained contract is included.
"""
import hashlib

import pytest

import developaid_contract_documents as documents
from tests.test_contract_chart_with_dated_columns import pdf, minimal_pdf
from tests.test_contract_chart_with_month_intervals import pdf as month_pdf
from tests.test_contract_documents_are_read_from_their_tables import pymupdf


FORMS = ((pdf, 30, 550, 60, 135), (minimal_pdf, 30, 550, 60, 120),
         (month_pdf, 25, 725, 60, 100))


def border(raw, left, right, top, bottom, *, real_column=False, extension=.9, paint=True):
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        page = doc[0]
        if paint:
            page.draw_rect(pymupdf.Rect(right-.06, top, right+extension, bottom+16),
                           fill=(0, 0, 0), color=None)
        if real_column:
            page.draw_line((right+extension, top), (right+extension, bottom+16), width=.5)
        for y in (top, bottom):
            page.draw_line((left, y), (right+extension, y), width=.5)
        return doc.tobytes()


@pytest.mark.parametrize("fixture,left,right,top,bottom", FORMS)
def test_extended_horizontal_stroke_does_not_create_a_calendar_column(fixture, left, right, top, bottom):
    raw = fixture()
    expected = documents.read(raw)["schedule"]
    changed = border(raw, left, right, top, bottom)
    actual = documents.read(changed)["schedule"]
    for chart, source in ((expected, raw), (actual, changed)):
        for item in chart.get("personnel_annotations") or []:
            assert item["source"].pop("sha256") == hashlib.sha256(source).hexdigest()
    assert actual == expected
    assert not any(line["code"] == "1" and line["name"] == "2" for line in actual["lines"])


@pytest.mark.parametrize("fixture,left,right,top,bottom", FORMS)
def test_a_real_unlabelled_edge_is_kept_even_when_its_column_is_narrow(fixture, left, right, top, bottom):
    schedule = documents.read(border(fixture(), left, right, top, bottom, real_column=True))["schedule"]
    assert schedule["lines"]
    assert all(line["start"] is None and line["finish"] is None for line in schedule["lines"])
    assert any("Сроки полос не прочитаны" in warning for warning in schedule["warnings"])


@pytest.mark.parametrize("fixture,left,right,top,bottom", FORMS)
def test_a_distant_endpoint_cannot_be_snapped_into_a_complete_calendar(fixture, left, right, top, bottom):
    schedule = documents.read(border(fixture(), left, right, top, bottom, extension=2.25))["schedule"]
    assert schedule["lines"]
    assert all(line["start"] is None and line["finish"] is None for line in schedule["lines"])
    assert any("Сроки полос не прочитаны" in warning for warning in schedule["warnings"])


@pytest.mark.parametrize("fixture,left,right,top,bottom", FORMS)
def test_distance_alone_cannot_remove_an_unlabelled_column(fixture, left, right, top, bottom):
    schedule = documents.read(border(fixture(), left, right, top, bottom, paint=False))["schedule"]
    assert schedule["lines"]
    assert all(line["start"] is None and line["finish"] is None for line in schedule["lines"])
    assert any("Сроки полос не прочитаны" in warning for warning in schedule["warnings"])
