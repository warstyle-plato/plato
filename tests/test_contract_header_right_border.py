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


def border(raw, left, right, top, bottom, *, real_column=False, extension=.9, paint=True, opacity=1):
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        page = doc[0]
        if paint:
            page.draw_rect(pymupdf.Rect(right-.06, top, right+extension, bottom+16),
                           fill=(0, 0, 0), color=None, fill_opacity=opacity)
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


@pytest.mark.parametrize("fixture,left,right,top,bottom", FORMS)
def test_invisible_paint_cannot_corroborate_a_visible_border(fixture, left, right, top, bottom):
    schedule = documents.read(border(fixture(), left, right, top, bottom, opacity=0))["schedule"]
    assert schedule["lines"]
    assert all(line["start"] is None and line["finish"] is None for line in schedule["lines"])
    assert any("Сроки полос не прочитаны" in warning for warning in schedule["warnings"])


@pytest.mark.parametrize("fixture,left,right,top,bottom", FORMS)
def test_invisible_stroke_cannot_corroborate_visible_paint(fixture, left, right, top, bottom):
    with pymupdf.open(stream=border(fixture(), left, right, top, bottom), filetype="pdf") as doc:
        class TransparentStrokePage:
            def get_text(self, *args, **kwargs):
                return doc[0].get_text(*args, **kwargs)

            def get_drawings(self):
                drawings = doc[0].get_drawings()
                for drawing in drawings:
                    drawing["stroke_opacity"] = 0
                return drawings

        schedule = {"lines": [], "warnings": [], "corrections": []}
        assert documents._dated_bar_page(TransparentStrokePage(), 1, schedule)
        assert schedule["lines"]
        assert all(line["start"] is None and line["finish"] is None for line in schedule["lines"])
        assert any("Сроки полос не прочитаны" in warning for warning in schedule["warnings"])
