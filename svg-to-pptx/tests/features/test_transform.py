"""Single transform functions on shapes: translate, scale, rotate, skewX, skewY. Expected outlines come from independent matrix arithmetic."""
from __future__ import annotations

import pytest

from conftest import A, line_of
from features.shapegeom import (
    adjust,
    commands,
    corners,
    ellipse_points,
    frame_attributes,
    frame_px,
    max_deviation,
    only,
    polyline,
    preset,
    rounded_rect_points,
)
from features.transform_math import (
    TOL,
    TRIANGLE,
    Convert,
    apply,
    bbox,
    check_rect,
    check_triangle,
    rotate,
    scale,
    skew_x,
    skew_y,
    translate,
)

# --- transform.translate ----------------------------------------------------------------------

@pytest.mark.parametrize("text, tx, ty", [
    ("translate(30 40)", 30, 40), ("translate(30,40)", 30, 40), ("translate(30)", 30, 0), ("translate(-10.5 0)", -10.5, 0),
    ("translate(1e1 2e1)", 10, 20), ("translate(0 0)", 0, 0), ("  translate( 30 , 40 )  ", 30, 40),
])
def test_translate_moves_a_rect_and_keeps_it_a_preset_rect(convert: Convert, text: str, tx: float, ty: float) -> None:
    """translate(tx [ty]) with ty defaulting to 0: the frame moves by exactly (tx, ty), size and preset unchanged."""
    shape = check_rect(convert, f'transform="{text}"', translate(tx, ty))
    assert preset(shape) == "rect"
    assert frame_px(shape) == pytest.approx((20 + tx, 10 + ty, 100, 40), abs=TOL)


def test_translate_keeps_a_circle_a_preset_ellipse(convert: Convert) -> None:
    _, root = convert('<circle cx="100" cy="80" r="30" fill="red" transform="translate(10 20)"/>')
    shape = only(root)
    assert preset(shape) == "ellipse"
    assert frame_px(shape) == pytest.approx((80, 70, 60, 60), abs=TOL)


def test_translate_moves_every_vertex_of_a_polygon_and_a_line(convert: Convert) -> None:
    check_triangle(convert, '<g transform="translate(30 40)">{}</g>', translate(30, 40))
    _, root = convert('<line x1="10" y1="20" x2="110" y2="70" stroke="blue" transform="translate(5 -5)"/>')
    assert corners(commands(only(root))[0]) == [pytest.approx(p, abs=TOL) for p in [(15, 15), (115, 65)]]


# --- transform.scale --------------------------------------------------------------------------

@pytest.mark.parametrize("text, sx, sy", [
    ("scale(2)", 2, 2), ("scale(2 3)", 2, 3), ("scale(0.5)", 0.5, 0.5), ("scale(1 0.25)", 1, 0.25), ("scale(2,3)", 2, 3),
])
def test_positive_scale_of_a_rect_scales_position_and_size_about_the_origin(convert: Convert, text: str, sx: float, sy: float) -> None:
    shape = check_rect(convert, f'transform="{text}"', scale(sx, sy))
    assert frame_px(shape) == pytest.approx((20 * sx, 10 * sy, 100 * sx, 40 * sy), abs=TOL)


@pytest.mark.parametrize("text, sx, sy", [("scale(-1 1)", -1, 1), ("scale(1 -1)", 1, -1), ("scale(-1)", -1, -1), ("scale(-2 3)", -2, 3)])
def test_negative_scale_mirrors_the_outline(convert: Convert, text: str, sx: float, sy: float) -> None:
    """Mirroring is baked into the geometry (no flipH/flipV): an asymmetric triangle has its vertices exactly where the mirror puts them."""
    shape = check_triangle(convert, f'<g transform="{text}">{{}}</g>', scale(sx, sy))
    assert frame_attributes(shape) == {}
    check_rect(convert, f'transform="{text}"', scale(sx, sy))


def test_scale_multiplies_the_stroke_width(convert: Convert) -> None:
    """A 3 px stroke under scale(2) is 6 px wide (57150 EMU)."""
    _, root = convert('<rect x="20" y="10" width="100" height="40" fill="none" stroke="red" stroke-width="3" transform="scale(2)"/>')
    assert int(line_of(only(root)).get("w")) == 57150


def test_non_uniform_scale_stroke_is_one_averaged_width(convert: Convert) -> None:
    """Approximation: under scale(2 3) the true stroke is 6 px wide across x and 9 px across y; DrawingML has one width,
    the geometric mean 3*sqrt(6) = 7.35 px."""
    _, root = convert('<rect x="20" y="10" width="100" height="40" fill="none" stroke="red" stroke-width="3" transform="scale(2 3)"/>')
    assert int(line_of(only(root)).get("w")) / 9525 == pytest.approx(3 * 6 ** 0.5, abs=0.01)


def test_scale_of_a_circle_keeps_a_preset_ellipse_when_uniform(convert: Convert) -> None:
    _, root = convert('<circle cx="100" cy="80" r="30" fill="red" transform="scale(2)"/>')
    shape = only(root)
    assert preset(shape) == "ellipse"
    assert frame_px(shape) == pytest.approx((140, 100, 120, 120), abs=TOL)


def test_non_uniform_scale_of_a_circle_is_a_bezier_ellipse_within_bound(convert: Convert) -> None:
    """scale(2 1) turns the circle into the 120 x 60 ellipse centred at (200, 80); the Bézier outline is within 0.02 px of it."""
    _, root = convert('<circle cx="100" cy="80" r="30" fill="red" transform="scale(2 1)"/>')
    shape = only(root)
    assert frame_px(shape) == pytest.approx((140, 50, 120, 60), abs=TOL)
    (ring,) = polyline(commands(shape)[0])
    assert max_deviation(ring, ellipse_points(200, 80, 60, 30)) <= 0.02


def test_uniform_scale_of_a_rounded_rect_stays_a_round_rect(convert: Convert) -> None:
    _, root = convert('<rect x="20" y="10" width="100" height="40" rx="10" fill="red" transform="scale(2)"/>')
    shape = only(root)
    assert preset(shape) == "roundRect" and adjust(shape) == 25000   # 20 / min(200, 80)


# --- transform.rotate -------------------------------------------------------------------------

@pytest.mark.parametrize("text, matrix", [
    ("rotate(30)", rotate(30)), ("rotate(-45)", rotate(-45)), ("rotate(90)", rotate(90)), ("rotate(180)", rotate(180)),
    ("rotate(400)", rotate(400)), ("rotate(0)", rotate(0)), ("rotate(30 70 30)", rotate(30, 70, 30)),
    ("rotate(90 70 30)", rotate(90, 70, 30)), ("rotate(-45, 70, 30)", rotate(-45, 70, 30)), ("rotate(30 0 0)", rotate(30)),
    ("rotate(45 200 150)", rotate(45, 200, 150)),
])
def test_rotate_of_a_rect_puts_every_corner_where_the_rotation_does(convert: Convert, text: str, matrix) -> None:
    """The rotation is baked into a custom path of the four rotated corners (no a:xfrm rot); expected corners from rotation matrices."""
    check_rect(convert, f'transform="{text}"', matrix)


def test_rotate_of_a_rect_is_baked_into_a_custom_path_without_rot(convert: Convert) -> None:
    """What is produced: custGeom with moveTo + 3 lnTo (+ closing lnTo) + close, and no rot/flip attribute."""
    _, root = convert('<rect x="20" y="10" width="100" height="40" fill="red" transform="rotate(30)"/>')
    shape = only(root)
    assert preset(shape) is None and frame_attributes(shape) == {}
    assert [c.name for c in commands(shape)[0]][-1] == "close"
    # frame = bounding box of the rotated corners
    assert frame_px(shape) == pytest.approx(bbox(apply(rotate(30), [(20, 10), (120, 10), (120, 50), (20, 50)])), abs=TOL)


def test_rotate_about_a_point_keeps_that_point_fixed(convert: Convert) -> None:
    """The centre (70,30) of the rect is the rotation centre: the rotated outline's frame is centred on it for 90 degrees."""
    _, root = convert('<rect x="20" y="10" width="100" height="40" fill="red" transform="rotate(90 70 30)"/>')
    x, y, w, h = frame_px(only(root))
    assert (x + w / 2, y + h / 2) == pytest.approx((70, 30), abs=TOL)
    assert (w, h) == pytest.approx((40, 100), abs=TOL)


def test_rotate_of_a_circle_stays_a_preset_ellipse(convert: Convert) -> None:
    """The group rotation moves the circle centre (50,50) to (18.30, 68.30); radius and preset are unchanged."""
    _, root = convert('<g transform="rotate(30)"><circle cx="50" cy="50" r="10" fill="red"/></g>')
    cx, cy = apply(rotate(30), [(50, 50)])[0]
    shape = only(root)
    assert preset(shape) == "ellipse" and frame_px(shape) == pytest.approx((cx - 10, cy - 10, 20, 20), abs=TOL)


@pytest.mark.parametrize("angle", [30, 90, -60])
def test_rotate_of_an_ellipse_is_a_bezier_ellipse_within_bound(convert: Convert, angle: float) -> None:
    """Approximation: the rotated ellipse is a custom path of four cubic Béziers, within 0.02 px of the true rotated ellipse."""
    _, root = convert(f'<ellipse cx="100" cy="80" rx="40" ry="20" fill="red" transform="rotate({angle} 100 80)"/>')
    shape = only(root)
    truth = apply(rotate(angle, 100, 80), ellipse_points(100, 80, 40, 20))
    (ring,) = polyline(commands(shape)[0])
    assert max_deviation(ring, truth) <= 0.02
    assert frame_px(shape) == pytest.approx(bbox(truth), abs=0.02)


def test_rotate_of_a_rounded_rect_keeps_its_corners_within_bound(convert: Convert) -> None:
    """rx=5 under rotate(45 70 30): four lines and four Bézier corners, within 0.03 px of the rotated rounded rectangle."""
    _, root = convert('<rect x="20" y="10" width="100" height="40" rx="5" fill="red" transform="rotate(45 70 30)"/>')
    truth = apply(rotate(45, 70, 30), rounded_rect_points(20, 10, 100, 40, 5, 5))
    (ring,) = polyline(commands(only(root))[0])
    assert max_deviation(ring, truth) <= 0.03


def test_rotate_of_a_line_and_a_polygon(convert: Convert) -> None:
    _, root = convert('<line x1="10" y1="20" x2="110" y2="70" stroke="blue" transform="rotate(90)"/>')
    assert corners(commands(only(root))[0]) == [pytest.approx(p, abs=TOL) for p in apply(rotate(90), [(10, 20), (110, 70)])]
    check_triangle(convert, '<g transform="rotate(-30 50 50)">{}</g>', rotate(-30, 50, 50))


def test_rotate_keeps_the_stroke_width(convert: Convert) -> None:
    _, root = convert('<rect x="20" y="10" width="100" height="40" fill="none" stroke="red" stroke-width="3" transform="rotate(30)"/>')
    assert int(line_of(only(root)).get("w")) == 28575
    assert line_of(only(root)).find(f"{A}solidFill") is not None


# --- transform.skewX / transform.skewY --------------------------------------------------------

@pytest.mark.parametrize("text, matrix", [
    ("skewX(30)", skew_x(30)), ("skewX(-20)", skew_x(-20)), ("skewX(45)", skew_x(45)), ("skewX(0)", skew_x(0)),
])
def test_skew_x_shifts_x_by_y_times_tan_of_the_angle(convert: Convert, text: str, matrix) -> None:
    """x' = x + y tan(a): the baked polygon has the sheared corners; horizontal edges stay horizontal."""
    shape = check_rect(convert, f'transform="{text}"', matrix)
    if text != "skewX(0)":
        assert preset(shape) is None
    check_triangle(convert, f'<g transform="{text}">{{}}</g>', matrix)


@pytest.mark.parametrize("text, matrix", [
    ("skewY(20)", skew_y(20)), ("skewY(-30)", skew_y(-30)), ("skewY(45)", skew_y(45)), ("skewY(0)", skew_y(0)),
])
def test_skew_y_shifts_y_by_x_times_tan_of_the_angle(convert: Convert, text: str, matrix) -> None:
    check_rect(convert, f'transform="{text}"', matrix)
    check_triangle(convert, f'<g transform="{text}">{{}}</g>', matrix)


@pytest.mark.parametrize("text, matrix", [("skewX(30)", skew_x(30)), ("skewY(20)", skew_y(20))])
def test_skewed_ellipse_is_a_bezier_ellipse_within_bound(convert: Convert, text: str, matrix) -> None:
    """Approximation: a skewed ellipse is four cubic Béziers whose outline is within 0.02 px of the sheared ellipse."""
    _, root = convert(f'<ellipse cx="100" cy="80" rx="40" ry="20" fill="red" transform="{text}"/>')
    (ring,) = polyline(commands(only(root))[0])
    assert max_deviation(ring, apply(matrix, ellipse_points(100, 80, 40, 20))) <= 0.02


def test_skew_of_a_triangle_is_exact_not_refitted(convert: Convert) -> None:
    """A skewed polygon keeps straight edges: only moveTo/lnTo/close appear."""
    _, root = convert('<polygon points="10,10 90,10 10,50" fill="red" transform="skewX(30)"/>')
    assert {c.name for c in commands(only(root))[0]} <= {"moveTo", "lnTo", "close"}
    assert TRIANGLE  # the vertices themselves are checked in test_skew_x_shifts_x_by_y_times_tan_of_the_angle
