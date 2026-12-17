"""Basic shapes: rect, rounded rect, circle, line, polyline, polygon. Geometry is checked in SVG px against numbers derived from the SVG."""
from __future__ import annotations

import math
from typing import Callable

import pytest
from lxml import etree

from conftest import A, Converted, P, line_of
from features.shapegeom import (
    adjust,
    commands,
    corners,
    frame_attributes,
    frame_px,
    max_deviation,
    names,
    only,
    polyline,
    preset,
    rounded_rect_points,
)

TOL = 0.01  # px; one EMU is 0.0001 px, so this only allows for rounding of EMU values
Convert = Callable[..., Converted]


# --- rect ------------------------------------------------------------------------------------

@pytest.mark.parametrize("x, y, w, h", [(10, 20, 100, 50), (0, 0, 400, 200), (123.5, 7.25, 33.5, 18.75), (5, 5, 1, 1)])
def test_rect_is_a_preset_rect_with_the_svg_frame(convert: Convert, x: float, y: float, w: float, h: float) -> None:
    """A plain rect becomes ``prst=rect`` whose offset and extent are x, y, width, height."""
    _, root = convert(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#336699"/>')
    shape = only(root)
    assert preset(shape) == "rect"
    assert frame_px(shape) == pytest.approx((x, y, w, h), abs=TOL)
    assert frame_attributes(shape) == {}  # no rotation, no flip


def test_rect_offset_and_extent_are_exact_emu(convert: Convert) -> None:
    """9525 EMU per px: the XML numbers themselves, not only the px reading."""
    _, root = convert('<rect x="10" y="20" width="100" height="50"/>')
    xfrm = only(root).find(f"{P}spPr/{A}xfrm")
    assert (xfrm.find(f"{A}off").get("x"), xfrm.find(f"{A}off").get("y")) == ("95250", "190500")
    assert (xfrm.find(f"{A}ext").get("cx"), xfrm.find(f"{A}ext").get("cy")) == ("952500", "476250")


def test_rect_without_x_and_y_starts_at_the_origin(convert: Convert) -> None:
    """Missing x and y default to 0."""
    _, root = convert('<rect width="100" height="50"/>')
    assert frame_px(only(root)) == pytest.approx((0, 0, 100, 50), abs=TOL)


UNITS = [("px", 1.0), ("pt", 96 / 72), ("mm", 96 / 25.4), ("cm", 96 / 2.54), ("in", 96.0)]


@pytest.mark.parametrize("unit, factor", UNITS)
def test_rect_lengths_in_absolute_units(convert: Convert, unit: str, factor: float) -> None:
    """px, pt, mm, cm and in convert at 96 px per inch."""
    _, root = convert(f'<rect x="10{unit}" y="5{unit}" width="20{unit}" height="8{unit}"/>')
    assert frame_px(only(root)) == pytest.approx((10 * factor, 5 * factor, 20 * factor, 8 * factor), abs=TOL)


def test_rect_percentages_refer_to_the_viewport(convert: Convert) -> None:
    """x and width are percentages of the viewport width (400), y and height of its height (300)."""
    _, root = convert('<rect x="10%" y="10%" width="50%" height="50%"/>')
    assert frame_px(only(root)) == pytest.approx((40, 30, 200, 150), abs=TOL)


@pytest.mark.parametrize("x, w", [("1e1", "+100"), (" 10 ", "100.5px"), (".5e2", "1.5E1")])
def test_rect_number_spellings(convert: Convert, x: str, w: str) -> None:
    """Exponents, signs, padding and a px suffix are read as numbers."""
    values = {"1e1": 10.0, " 10 ": 10.0, ".5e2": 50.0, "+100": 100.0, "100.5px": 100.5, "1.5E1": 15.0}
    _, root = convert(f'<rect x="{x}" y="0" width="{w}" height="10"/>')
    assert frame_px(only(root)) == pytest.approx((values[x], 0, values[w], 10), abs=TOL)


# --- rounded rect -----------------------------------------------------------------------------

@pytest.mark.parametrize("attributes, expected_adj", [
    ('rx="10" ry="10"', 20000),   # 10 / min(100, 50)
    ('rx="5" ry="5"', 10000),
    ('rx="25" ry="25"', 50000),
    ('rx="10"', 20000),           # ry copies rx
    ('ry="10"', 20000),           # rx copies ry
    ('rx="10px"', 20000),
])
def test_equal_corner_radii_are_a_round_rect_preset(convert: Convert, attributes: str, expected_adj: int) -> None:
    """Circular corners become ``roundRect`` with adj = radius / min(width, height) in 1/100000."""
    _, root = convert(f'<rect x="10" y="20" width="100" height="50" {attributes}/>')
    shape = only(root)
    assert preset(shape) == "roundRect"
    assert adjust(shape) == expected_adj
    assert frame_px(shape) == pytest.approx((10, 20, 100, 50), abs=TOL)


def test_radius_beyond_half_the_side_is_clamped_to_a_pill(convert: Convert) -> None:
    """On a square 50 px rect, rx=100 clamps to 25 for both radii: a round rect at the 50000 maximum."""
    _, root = convert('<rect x="0" y="0" width="50" height="50" rx="100"/>')
    shape = only(root)
    assert (preset(shape), adjust(shape)) == ("roundRect", 50000)


@pytest.mark.parametrize("attributes, rx, ry", [
    ('rx="10" ry="20"', 10, 20),    # unequal radii
    ('rx="80"', 50, 25),            # rx only: ry copies 80, then rx clamps to w/2 = 50 and ry to h/2 = 25
    ('rx="40" ry="40"', 40, 25),    # only ry is clamped
    ('rx="80" ry="10"', 50, 10),    # only rx is clamped
    ('ry="80"', 50, 25),
])
def test_unequal_corner_radii_become_bezier_corners_within_bound(convert: Convert, attributes: str, rx: float, ry: float) -> None:
    """Elliptical corners are a custom path of lines and cubic Béziers on the rect's frame; it stays within 0.02 px of the true outline."""
    _, root = convert(f'<rect x="10" y="20" width="100" height="50" {attributes}/>')
    shape = only(root)
    assert preset(shape) is None
    assert frame_px(shape) == pytest.approx((10, 20, 100, 50), abs=TOL)
    (listing,) = commands(shape)
    assert names(listing).count("cubicBezTo") == 4 and names(listing)[-1] == "close"
    (ring,) = polyline(listing)
    assert max_deviation(ring, rounded_rect_points(10, 20, 100, 50, rx, ry)) <= 0.02


def test_rounded_rect_edges_start_where_the_corners_end(convert: Convert) -> None:
    """The straight edges of rx=10 ry=20 sit at 10 px and 20 px from the frame sides."""
    _, root = convert('<rect x="10" y="20" width="100" height="100" rx="10" ry="20"/>')
    (listing,) = commands(only(root))
    first = listing[0]
    assert first.name == "moveTo" and first.points[0] == pytest.approx((20, 20), abs=TOL)  # top edge starts rx in from the left
    assert listing[1].points[0] == pytest.approx((100, 20), abs=TOL)  # and ends rx before the right side


# --- circle -----------------------------------------------------------------------------------

@pytest.mark.parametrize("cx, cy, r", [(100, 80, 30), (200, 150, 0.5), (12.5, 40.25, 7.75)])
def test_circle_is_a_preset_ellipse_on_its_bounding_box(convert: Convert, cx: float, cy: float, r: float) -> None:
    """The frame is (cx-r, cy-r, 2r, 2r) of ``prst=ellipse``."""
    _, root = convert(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="red"/>')
    shape = only(root)
    assert preset(shape) == "ellipse"
    assert frame_px(shape) == pytest.approx((cx - r, cy - r, 2 * r, 2 * r), abs=TOL)
    assert frame_attributes(shape) == {}


def test_circle_without_centre_is_centred_on_the_origin(convert: Convert) -> None:
    """cx and cy default to 0."""
    _, root = convert('<circle r="10"/>')
    assert frame_px(only(root)) == pytest.approx((-10, -10, 20, 20), abs=TOL)


@pytest.mark.parametrize("unit, factor", UNITS)
def test_circle_lengths_in_absolute_units(convert: Convert, unit: str, factor: float) -> None:
    """cx, cy and r accept the absolute units."""
    _, root = convert(f'<circle cx="30{unit}" cy="20{unit}" r="5{unit}"/>')
    assert frame_px(only(root)) == pytest.approx((25 * factor, 15 * factor, 10 * factor, 10 * factor), abs=TOL)


def test_circle_centre_percentages_refer_to_the_viewport(convert: Convert) -> None:
    """cx is a percentage of the width (400), cy of the height (300)."""
    _, root = convert('<circle cx="50%" cy="50%" r="10"/>')
    assert frame_px(only(root)) == pytest.approx((190, 140, 20, 20), abs=TOL)


# --- line -------------------------------------------------------------------------------------

def _stroke_width_px(shape: etree._Element) -> float:
    return int(line_of(shape).get("w")) / 9525


@pytest.mark.parametrize("x1, y1, x2, y2", [
    (10, 20, 110, 70), (110, 70, 10, 20), (10, 70, 110, 20), (110, 20, 10, 70),   # every diagonal direction
    (10, 20, 110, 20), (10, 20, 10, 80), (110, 20, 10, 20),                          # horizontal and vertical
])
def test_line_is_a_custom_path_from_the_first_to_the_second_point(convert: Convert, x1: float, y1: float, x2: float, y2: float) -> None:
    """A line is ``moveTo(x1,y1) lnTo(x2,y2)``, in that order, in a frame that is the points' bounding box."""
    _, root = convert(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#0000ff" stroke-width="2"/>')
    shape = only(root)
    (listing,) = commands(shape)
    assert names(listing)[:2] == ["moveTo", "lnTo"]
    assert corners(listing)[0] == pytest.approx((x1, y1), abs=TOL)
    assert corners(listing)[1] == pytest.approx((x2, y2), abs=TOL)
    fx, fy, fw, fh = frame_px(shape)
    assert (fx, fy) == pytest.approx((min(x1, x2), min(y1, y2)), abs=TOL)
    assert (fw, fh) == pytest.approx((abs(x2 - x1), abs(y2 - y1)), abs=TOL)  # a flat line has a 1 EMU extent
    assert _stroke_width_px(shape) == pytest.approx(2, abs=TOL)
    assert line_of(shape).find(f"{A}solidFill/{A}srgbClr").get("val") == "0000FF"


def test_line_defaults_start_at_the_origin(convert: Convert) -> None:
    """Missing x1, y1 default to 0."""
    _, root = convert('<line x2="50" y2="40" stroke="black"/>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((0, 0), abs=TOL), pytest.approx((50, 40), abs=TOL)]


def test_line_lengths_in_units(convert: Convert) -> None:
    """mm, pt and % coordinates: x1=1mm y1=1pt x2=10% y2=20."""
    _, root = convert('<line x1="1mm" y1="1pt" x2="10%" y2="20" stroke="black"/>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((96 / 25.4, 96 / 72), abs=TOL), pytest.approx((40, 20), abs=TOL)]


def test_line_without_a_stroke_draws_nothing_visible(convert: Convert) -> None:
    """A line has no fill area; with no stroke its outline is switched off."""
    _, root = convert('<line x1="10" y1="20" x2="110" y2="70"/>')
    assert line_of(only(root)).find(f"{A}noFill") is not None


# --- polyline and polygon ---------------------------------------------------------------------

POINTS = [(10.0, 20.0), (60.0, 70.0), (110.0, 30.0)]
SPELLINGS = ["10,20 60,70 110,30", "10 20 60 70 110 30", "10,20,60,70,110,30", "  10 , 20   60 , 70\n110 , 30  ", "10,20\t60,70\n110,30"]


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_polyline_is_an_open_path_through_its_points(convert: Convert, spelling: str) -> None:
    """moveTo the first point, lnTo each further one, no close; separators may be commas, spaces or both."""
    _, root = convert(f'<polyline points="{spelling}" fill="none" stroke="blue"/>')
    shape = only(root)
    (listing,) = commands(shape)
    assert names(listing) == ["moveTo", "lnTo", "lnTo"]
    assert corners(listing) == [pytest.approx(p, abs=TOL) for p in POINTS]
    assert frame_px(shape) == pytest.approx((10, 20, 100, 50), abs=TOL)


def test_polyline_with_a_fill_stays_open(convert: Convert) -> None:
    """A filled polyline is not closed by the converter (the fill closes it implicitly, as in SVG)."""
    _, root = convert('<polyline points="10,20 60,70 110,30" fill="red"/>')
    (listing,) = commands(only(root))
    assert "close" not in names(listing)


def test_polyline_of_two_points_is_a_line(convert: Convert) -> None:
    """Two points give one segment."""
    _, root = convert('<polyline points="10,20 60,70" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert names(listing) == ["moveTo", "lnTo"]
    assert corners(listing) == [pytest.approx((10, 20), abs=TOL), pytest.approx((60, 70), abs=TOL)]


@pytest.mark.parametrize("spelling", SPELLINGS)
def test_polygon_is_a_closed_path_through_its_points(convert: Convert, spelling: str) -> None:
    """moveTo, lnTo for the others, then close; any lnTo back to the start leaves the outline unchanged."""
    _, root = convert(f'<polygon points="{spelling}" fill="red" stroke="blue"/>')
    shape = only(root)
    (listing,) = commands(shape)
    assert names(listing)[0] == "moveTo" and names(listing)[-1] == "close" and names(listing).count("moveTo") == 1
    assert corners(listing)[:3] == [pytest.approx(p, abs=TOL) for p in POINTS]
    assert all(c == pytest.approx(POINTS[0], abs=TOL) for c in corners(listing)[3:])
    assert frame_px(shape) == pytest.approx((10, 20, 100, 50), abs=TOL)


@pytest.mark.parametrize("tag", ["polyline", "polygon"])
def test_point_lists_use_the_compact_number_syntax(convert: Convert, tag: str) -> None:
    """``10-20 60.5.5 1e1,30`` is (10,-20) (60.5,0.5) (10,30)."""
    _, root = convert(f'<{tag} points="10-20 60.5.5 1e1,30" fill="red" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing)[:3] == [pytest.approx(p, abs=TOL) for p in [(10, -20), (60.5, 0.5), (10, 30)]]


def test_polygon_of_two_points_is_a_closed_line(convert: Convert) -> None:
    """Two points: the segment out and back, closed."""
    _, root = convert('<polygon points="10,20 60,70" fill="red" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert names(listing)[-1] == "close"
    assert corners(listing)[:2] == [pytest.approx((10, 20), abs=TOL), pytest.approx((60, 70), abs=TOL)]


def test_polygon_with_many_points_keeps_every_vertex(convert: Convert) -> None:
    """A regular 12-gon of radius 50 around (100, 100): all twelve vertices, in order, within TOL."""
    vertices = [(100 + 50 * math.cos(2 * math.pi * i / 12), 100 + 50 * math.sin(2 * math.pi * i / 12)) for i in range(12)]
    text = " ".join(f"{x:.4f},{y:.4f}" for x, y in vertices)
    _, root = convert(f'<polygon points="{text}" fill="red"/>')
    (listing,) = commands(only(root))
    assert corners(listing)[:12] == [pytest.approx(v, abs=TOL) for v in vertices]
    assert names(listing).count("cubicBezTo") == 0
