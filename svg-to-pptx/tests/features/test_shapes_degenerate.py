"""Rows shapes.ellipse and shapes.degenerate: radii (auto, negative, zero), shapes a browser does not render, bad point lists.

Expected values were taken from headless Chromium (see ``.superpowers/sdd/2026-12-11-acceptance-verification/geometry-fix-report.md``).
"""
from __future__ import annotations

from typing import Callable

import pytest

from conftest import Converted, shapes
from features.shapegeom import commands, corners, draws_something, frame_px, only, preset

TOL = 0.01
Convert = Callable[..., Converted]
SQUARE = '<rect width="5" height="5" fill="green"/>'  # companion, so a document whose shape is not rendered still converts


def drawn(root) -> list:
    """Shapes other than the companion square that put something on the slide."""
    return [s for s in shapes(root) if draws_something(s) and frame_px(s)[2:] != pytest.approx((5, 5), abs=TOL)]


# --- shapes.ellipse ---------------------------------------------------------------------------

@pytest.mark.parametrize("cx, cy, rx, ry", [(100, 80, 40, 20), (50, 50, 10, 30), (0.5, 0.5, 0.25, 0.75)])
def test_ellipse_is_a_preset_ellipse_on_its_bounding_box(convert: Convert, cx: float, cy: float, rx: float, ry: float) -> None:
    _, root = convert(f'<ellipse cx="{cx}" cy="{cy}" rx="{rx}" ry="{ry}" fill="red"/>')
    shape = only(root)
    assert preset(shape) == "ellipse"
    assert frame_px(shape) == pytest.approx((cx - rx, cy - ry, 2 * rx, 2 * ry), abs=TOL)


@pytest.mark.parametrize("attributes, r", [
    ('rx="40"', 40),            # SVG 2 auto: a missing radius takes the other one
    ('ry="20"', 20),
    ('rx="-3" ry="10"', 10),    # a negative radius is auto too (Chromium)
    ('rx="40" ry="-5"', 40),
])
def test_ellipse_with_one_usable_radius_is_a_circle(convert: Convert, attributes: str, r: float) -> None:
    _, root = convert(f'<ellipse cx="100" cy="80" {attributes} fill="red"/>')
    shape = only(root)
    assert preset(shape) == "ellipse"
    assert frame_px(shape) == pytest.approx((100 - r, 80 - r, 2 * r, 2 * r), abs=TOL)


@pytest.mark.parametrize("attributes", [
    '', 'rx="-3"', 'rx="0" ry="10"', 'rx="30" ry="0"',
    'rx="40" ry="auto"', 'rx="auto" ry="20"',   # `auto` written as an attribute is invalid: Chromium draws nothing (SVG 2 says auto)
    'rx="bad" ry="20"',
])
def test_ellipse_without_two_positive_radii_draws_nothing(convert: Convert, attributes: str) -> None:
    _, root = convert(f'{SQUARE}<ellipse cx="100" cy="80" {attributes} fill="red" stroke="blue" stroke-width="4"/>')
    assert drawn(root) == []


def test_ellipse_radii_in_em_and_percent_use_font_and_viewport(convert: Convert) -> None:
    """rx % of the viewport width, ry % of its height (400 x 300 here); em of the font size."""
    _, root = convert('<ellipse cx="200" cy="150" rx="10%" ry="10%" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((160, 120, 80, 60), abs=TOL)
    _, root = convert('<ellipse cx="100" cy="80" rx="2em" ry="1em" font-size="20px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((60, 60, 80, 40), abs=TOL)


# --- shapes.degenerate ------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    '<rect x="10" y="10" width="0" height="50" fill="red"/>',
    '<rect x="10" y="10" width="50" height="0" fill="red"/>',
    '<rect x="10" y="10" width="50" fill="red"/>',
    '<circle cx="50" cy="50" r="0" fill="red"/>',
    '<ellipse cx="50" cy="50" rx="0" ry="10" fill="red"/>',
    '<polygon points="10,20" fill="red"/>',
])
def test_zero_sized_shapes_without_a_stroke_cover_no_area(convert: Convert, body: str) -> None:
    _, root = convert(f'{SQUARE}{body}')
    assert drawn(root) == []


@pytest.mark.parametrize("body", [
    '<rect x="10" y="10" width="0" height="50" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" width="50" height="0" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" width="50" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" height="50" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" width="abc" height="50" stroke="blue" stroke-width="4"/>',
    '<rect x="10" y="10" width="auto" height="50" stroke="blue" stroke-width="4"/>',
    '<circle cx="50" cy="50" r="0" stroke="blue" stroke-width="4"/>',
    '<circle cx="50" cy="50" stroke="blue" stroke-width="4"/>',
    '<polygon points="10,20" stroke="blue" stroke-width="4"/>',
])
def test_zero_sized_shapes_with_a_stroke_draw_nothing(convert: Convert, body: str) -> None:
    """SVG 1.1 section 9.2: a zero or missing width/height disables rendering of the rect, stroke included."""
    _, root = convert(f'{SQUARE}{body}')
    assert drawn(root) == []


@pytest.mark.parametrize("attributes", ['width="-5" height="50"', 'width="50" height="-5"', 'width="-50" height="-50"'])
def test_negative_rect_size_draws_nothing(convert: Convert, attributes: str) -> None:
    """A negative width or height is an error and the rect is not rendered (SVG 1.1 section 9.2)."""
    _, root = convert(f'{SQUARE}<rect x="10" y="10" {attributes} fill="red" stroke="blue"/>')
    assert drawn(root) == []


def test_negative_radius_draws_nothing(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<circle cx="50" cy="50" r="-3" stroke="blue" fill="red"/>')
    assert drawn(root) == []


def test_a_removed_shape_leaves_its_neighbours_and_is_counted(convert: Convert) -> None:
    result, root = convert(f'{SQUARE}<rect width="-1" height="9"/><circle cx="50" cy="50" r="-1"/><rect x="20" y="20" width="9" height="9" fill="red"/>')
    assert len(shapes(root)) == 2
    assert result.stats["shapes_removed"] == 2


def test_negative_corner_radius_is_auto(convert: Convert) -> None:
    """A negative rx is treated as auto, so with ry=10 both radii are 10 (Chromium)."""
    _, root = convert('<rect x="10" y="10" width="50" height="50" rx="-5" ry="10"/>')
    assert preset(only(root)) == "roundRect"
    _, root = convert('<rect x="10" y="10" width="50" height="50" rx="-5"/>')
    assert preset(only(root)) == "rect"


def test_zero_corner_radii_give_a_plain_rect(convert: Convert) -> None:
    _, root = convert('<rect x="10" y="10" width="50" height="50" rx="0" ry="0"/>')
    assert preset(only(root)) == "rect"


@pytest.mark.parametrize("attributes", ['rx="10" ry="0"', 'rx="0" ry="10"', 'rx="10" ry="auto"', 'rx="auto" ry="10"', 'rx="10" ry="bad"'])
def test_one_zero_corner_radius_disables_rounding(convert: Convert, attributes: str) -> None:
    """A zero radius means square corners; an invalid one (the word auto as an attribute included) counts as zero in Chromium."""
    _, root = convert(f'<rect x="10" y="10" width="50" height="50" {attributes}/>')
    assert preset(only(root)) == "rect"


@pytest.mark.parametrize("tag", ["polyline", "polygon"])
def test_trailing_odd_coordinate_is_dropped(convert: Convert, tag: str) -> None:
    """``10 20 60 70 110 30 40``: the lone 40 has no partner and is ignored."""
    _, root = convert(f'<{tag} points="10 20 60 70 110 30 40" fill="red" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing)[:3] == [pytest.approx(p, abs=TOL) for p in [(10, 20), (60, 70), (110, 30)]]
    assert all(c == pytest.approx((10, 20), abs=TOL) for c in corners(listing)[3:])


@pytest.mark.parametrize("tag", ["polyline", "polygon"])
@pytest.mark.parametrize("points", ["10,20 60,70 abc 5,5 7,7", "10,20 60,70 100,20 x", "10,20 60,70 1e", "10px 20px 60px 70px",
                                    "10 20,,60 70", ",10 20 60 70"])
def test_a_bad_token_in_points_draws_nothing(convert: Convert, tag: str, points: str) -> None:
    """Chromium discards a point list with any bad token (SVG 2 would draw up to the error); the shape is not rendered."""
    _, root = convert(f'{SQUARE}<{tag} points="{points}" fill="red" stroke="blue" stroke-width="3"/>')
    assert drawn(root) == []


def test_points_with_a_trailing_comma_are_fine(convert: Convert) -> None:
    _, root = convert('<polyline points="10,20 60,70," fill="none" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((10, 20), abs=TOL), pytest.approx((60, 70), abs=TOL)]
