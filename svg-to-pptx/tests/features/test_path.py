"""Path data, one command family per row: move, line, horizontal, vertical, Béziers, closepath, subpaths.

Expected points are derived from the ``d`` string by hand (absolute slide px); Béziers are compared with de Casteljau
evaluations of the SVG control points, never with converter output.
"""
from __future__ import annotations

from typing import Callable, List, Sequence, Tuple

import pytest
from lxml import etree

from conftest import Converted
from features.shapegeom import Command, Point, bezier, commands, corners, frame_px, max_deviation, names, only, polyline

TOL = 0.01
Convert = Callable[..., Converted]


def path_commands(convert: Convert, d: str) -> Tuple[etree._Element, List[Command]]:
    """Convert ``<path d>`` and return its shape and the commands of its single custom path."""
    _, root = convert(f'<path d="{d}" fill="#ff0000" stroke="#0000ff"/>')
    shape = only(root)
    (listing,) = commands(shape)
    return shape, listing


def approx_points(points: Sequence[Point], tol: float = TOL) -> list:
    return [pytest.approx(p, abs=tol) for p in points]


def segments(listing: Sequence[Command]) -> List[Tuple[str, Tuple[Point, ...]]]:
    """Every drawing command with its absolute start point prepended to its points, so curves carry all their controls."""
    out, current = [], (0.0, 0.0)
    for command in listing:
        if command.name in ("moveTo", "lnTo", "cubicBezTo", "quadBezTo"):
            out.append((command.name, (current, *command.points)))
            current = command.points[-1]
    return out


# --- path.moveto ------------------------------------------------------------------------------

def test_moveto_then_pairs_are_implicit_absolute_linetos(convert: Convert) -> None:
    """``M10 20 60 70 110 30``: move to (10,20), then two absolute linetos."""
    shape, listing = path_commands(convert, "M10 20 60 70 110 30")
    assert names(listing) == ["moveTo", "lnTo", "lnTo"]
    assert corners(listing) == approx_points([(10, 20), (60, 70), (110, 30)])
    assert frame_px(shape) == pytest.approx((10, 20, 100, 50), abs=TOL)


def test_relative_moveto_pairs_are_implicit_relative_linetos(convert: Convert) -> None:
    """The first ``m`` is absolute; ``m10 20 50 50 50 -40`` continues with relative linetos: (10,20) (60,70) (110,30)."""
    _, listing = path_commands(convert, "m10 20 50 50 50 -40")
    assert names(listing) == ["moveTo", "lnTo", "lnTo"]
    assert corners(listing) == approx_points([(10, 20), (60, 70), (110, 30)])


def test_relative_moveto_between_subpaths_is_relative_to_the_current_point(convert: Convert) -> None:
    """``M10 10 L20 10 m5 5 l10 0``: the second subpath starts at (20,10)+(5,5) = (25,15) and ends at (35,15)."""
    _, listing = path_commands(convert, "M10 10 L20 10 m5 5 l10 0")
    assert names(listing) == ["moveTo", "lnTo", "moveTo", "lnTo"]
    assert corners(listing) == approx_points([(10, 10), (20, 10), (25, 15), (35, 15)])


def test_every_moveto_starts_a_new_subpath(convert: Convert) -> None:
    """Two disjoint polylines stay two subpaths with their own start points."""
    _, listing = path_commands(convert, "M10 10 L50 10 M20 30 L60 30")
    assert names(listing) == ["moveTo", "lnTo", "moveTo", "lnTo"]
    assert corners(listing) == approx_points([(10, 10), (50, 10), (20, 30), (60, 30)])


# --- path.lineto ------------------------------------------------------------------------------

@pytest.mark.parametrize("d", ["M10 20 L60 70 L110 30", "M10 20 L60 70 110 30", "M10 20 l50 50 l50 -40", "M10 20 l50 50 50 -40",
                               "M10 20 L60 70 l50 -40", "M10,20L60,70,110,30"])
def test_lineto_absolute_relative_and_repeated(convert: Convert, d: str) -> None:
    """Absolute, relative, implicit-repeat and mixed spellings all reach (60,70) then (110,30)."""
    _, listing = path_commands(convert, d)
    assert names(listing) == ["moveTo", "lnTo", "lnTo"]
    assert corners(listing) == approx_points([(10, 20), (60, 70), (110, 30)])


def test_lineto_with_many_segments_keeps_every_vertex_and_never_becomes_a_curve(convert: Convert) -> None:
    """A 40-vertex zigzag keeps all vertices as straight segments."""
    points = [(10 + 8 * i, 20 + (30 if i % 2 else 0)) for i in range(40)]
    d = "M" + " L".join(f"{x} {y}" for x, y in points)
    _, listing = path_commands(convert, d)
    assert names(listing) == ["moveTo"] + ["lnTo"] * 39
    assert corners(listing) == approx_points(points)


# --- path.horizontal / path.vertical ----------------------------------------------------------

@pytest.mark.parametrize("d, expected", [
    ("M10 20 H110", [(10, 20), (110, 20)]),
    ("M10 20 h100", [(10, 20), (110, 20)]),
    ("M10 20 H50 60 70", [(10, 20), (50, 20), (60, 20), (70, 20)]),   # repeated absolute: each x replaces the last
    ("M10 20 h10 20", [(10, 20), (20, 20), (40, 20)]),                # repeated relative: offsets accumulate
    ("M10 20 h-5", [(10, 20), (5, 20)]),
    ("M10 20 L30 40 H100", [(10, 20), (30, 40), (100, 40)]),          # y comes from the current point
    ("M10 20 L30 40 h-10", [(10, 20), (30, 40), (20, 40)]),
])
def test_horizontal_lineto(convert: Convert, d: str, expected: List[Point]) -> None:
    _, listing = path_commands(convert, d)
    assert corners(listing) == approx_points(expected)
    assert set(names(listing)) == {"moveTo", "lnTo"}


@pytest.mark.parametrize("d, expected", [
    ("M10 20 V90", [(10, 20), (10, 90)]),
    ("M10 20 v70", [(10, 20), (10, 90)]),
    ("M10 20 V50 60 70", [(10, 20), (10, 50), (10, 60), (10, 70)]),
    ("M10 20 v10 20", [(10, 20), (10, 30), (10, 50)]),
    ("M10 20 v-5", [(10, 20), (10, 15)]),
    ("M10 20 L30 40 V100", [(10, 20), (30, 40), (30, 100)]),
    ("M10 20 L30 40 v-10", [(10, 20), (30, 40), (30, 30)]),
])
def test_vertical_lineto(convert: Convert, d: str, expected: List[Point]) -> None:
    _, listing = path_commands(convert, d)
    assert corners(listing) == approx_points(expected)
    assert set(names(listing)) == {"moveTo", "lnTo"}


def test_horizontal_and_vertical_make_a_closed_rectangle(convert: Convert) -> None:
    """``M10 20 H110 V70 H10 Z`` and its relative twin give the 100 x 50 rectangle at (10,20)."""
    for d in ("M10 20 H110 V70 H10 Z", "m10 20 h100 v50 h-100 z"):
        shape, listing = path_commands(convert, d)
        assert names(listing)[-1] == "close"
        assert corners(listing)[:4] == approx_points([(10, 20), (110, 20), (110, 70), (10, 70)])
        assert frame_px(shape) == pytest.approx((10, 20, 100, 50), abs=TOL)


# --- path.cubic -------------------------------------------------------------------------------

def test_cubic_keeps_its_control_points(convert: Convert) -> None:
    """``C30 0 60 0 80 20``: the cubicBezTo carries exactly the SVG control points, and the frame hugs the curve (top at y = 5)."""
    shape, listing = path_commands(convert, "M10 20 C30 0 60 0 80 20")
    assert names(listing) == ["moveTo", "cubicBezTo"]
    assert listing[1].points == tuple(approx_points([(30, 0), (60, 0), (80, 20)]))
    # y(t) = 20(1-t)^3 + 20t^3 has its minimum 5 at t = 1/2: the frame is the curve's box, not its control polygon's
    assert frame_px(shape) == pytest.approx((10, 5, 70, 15), abs=TOL)


@pytest.mark.parametrize("d", ["M10 20 c20 -20 50 -20 70 0", "M10 20 C30 0 60 0 80 20", "m10 20 c20-20 50-20 70 0"])
def test_cubic_relative_equals_absolute(convert: Convert, d: str) -> None:
    _, listing = path_commands(convert, d)
    assert listing[1].points == tuple(approx_points([(30, 0), (60, 0), (80, 20)]))


def test_cubic_repeated_implicitly_and_relative_to_the_new_current_point(convert: Convert) -> None:
    """Two curves from one ``c``: the second starts at (80,20), so its relative controls are offset from there."""
    _, listing = path_commands(convert, "M10 20 c20 -20 50 -20 70 0 10 10 20 10 30 0")
    assert names(listing) == ["moveTo", "cubicBezTo", "cubicBezTo"]
    assert listing[2].points == tuple(approx_points([(90, 30), (100, 30), (110, 20)]))


def test_cubic_outline_is_the_true_curve(convert: Convert) -> None:
    """Dense sampling of the output matches the SVG cubic to far below a pixel."""
    controls = [(10, 20), (30, 0), (60, 0), (80, 20)]
    _, listing = path_commands(convert, "M10 20 C30 0 60 0 80 20")
    (ring,) = polyline(listing)
    assert max_deviation(ring, bezier(controls)) <= 0.001


# --- path.smooth-cubic ------------------------------------------------------------------------

def test_smooth_cubic_reflects_the_previous_second_control_point(convert: Convert) -> None:
    """After ``C30 0 60 0 80 20`` the reflected first control is 2*(80,20)-(60,0) = (100,40)."""
    _, listing = path_commands(convert, "M10 20 C30 0 60 0 80 20 S130 40 150 20")
    assert names(listing) == ["moveTo", "cubicBezTo", "cubicBezTo"]
    assert listing[2].points == tuple(approx_points([(100, 40), (130, 40), (150, 20)]))


def test_smooth_cubic_relative_and_repeated(convert: Convert) -> None:
    """``s`` is relative to the current point; a repeated ``s`` reflects again: second reflected control = 2*(150,20)-(130,40) = (170,0)."""
    _, listing = path_commands(convert, "M10 20 C30 0 60 0 80 20 s50 20 70 0 s50 -20 70 0")
    assert listing[2].points == tuple(approx_points([(100, 40), (130, 40), (150, 20)]))
    assert listing[3].points == tuple(approx_points([(170, 0), (200, 0), (220, 20)]))


@pytest.mark.parametrize("d, start", [("M10 20 L40 20 S70 0 90 20", (40, 20)), ("M10 20 S70 0 90 20", (10, 20))])
def test_smooth_cubic_without_a_previous_cubic_uses_the_current_point(convert: Convert, d: str, start: Point) -> None:
    """After a lineto (or a bare moveto) the first control point is the current point itself."""
    _, listing = path_commands(convert, d)
    assert listing[-1].name == "cubicBezTo"
    assert listing[-1].points == tuple(approx_points([start, (70, 0), (90, 20)]))


def test_smooth_cubic_outline_is_the_true_curve(convert: Convert) -> None:
    _, listing = path_commands(convert, "M10 20 C30 0 60 0 80 20 S130 40 150 20")
    (ring,) = polyline(listing)
    truth = bezier([(10, 20), (30, 0), (60, 0), (80, 20)]) + bezier([(80, 20), (100, 40), (130, 40), (150, 20)])
    assert max_deviation(ring, truth) <= 0.001


# --- path.quadratic / path.smooth-quadratic ---------------------------------------------------

def _elevated(p0: Point, q: Point, p1: Point) -> Tuple[Point, Point, Point]:
    """The exact cubic form of a quadratic: controls at 2/3 of the way from each end to the quadratic control point."""
    return ((p0[0] + 2 / 3 * (q[0] - p0[0]), p0[1] + 2 / 3 * (q[1] - p0[1])),
            (p1[0] + 2 / 3 * (q[0] - p1[0]), p1[1] + 2 / 3 * (q[1] - p1[1])), p1)


@pytest.mark.parametrize("d", ["M10 20 Q60 -20 110 20", "m10 20 q50 -40 100 0"])
def test_quadratic_becomes_the_exact_cubic(convert: Convert, d: str) -> None:
    """DrawingML paths are written with cubics; the elevation of ``Q60 -20 110 20`` is exact, so the curve is unchanged."""
    _, listing = path_commands(convert, d)
    assert names(listing) == ["moveTo", "cubicBezTo"]
    assert listing[1].points == tuple(approx_points(_elevated((10, 20), (60, -20), (110, 20))))
    (ring,) = polyline(listing)
    assert max_deviation(ring, bezier([(10, 20), (60, -20), (110, 20)])) <= 0.001


def test_quadratic_repeated_implicitly(convert: Convert) -> None:
    """``Q60 -20 110 20 160 60 210 20``: two quadratics, the second from (110,20) with control (160,60)."""
    _, listing = path_commands(convert, "M10 20 Q60 -20 110 20 160 60 210 20")
    assert names(listing) == ["moveTo", "cubicBezTo", "cubicBezTo"]
    assert listing[2].points == tuple(approx_points(_elevated((110, 20), (160, 60), (210, 20))))


@pytest.mark.parametrize("d", ["M10 20 Q60 -20 110 20 T210 20", "m10 20 q50 -40 100 0 t100 0"])
def test_smooth_quadratic_reflects_the_previous_control_point(convert: Convert, d: str) -> None:
    """T reuses 2*(110,20)-(60,-20) = (160,60) as its control point."""
    _, listing = path_commands(convert, d)
    assert names(listing) == ["moveTo", "cubicBezTo", "cubicBezTo"]
    assert listing[2].points == tuple(approx_points(_elevated((110, 20), (160, 60), (210, 20))))
    (ring,) = polyline(listing)
    truth = bezier([(10, 20), (60, -20), (110, 20)]) + bezier([(110, 20), (160, 60), (210, 20)])
    assert max_deviation(ring, truth) <= 0.001


def test_smooth_quadratic_chain_alternates_sides(convert: Convert) -> None:
    """``Q35 0 60 20 T110 20 T160 20`` reflects (35,0) -> (85,40) -> (135,0)."""
    _, listing = path_commands(convert, "M10 20 Q35 0 60 20 T110 20 T160 20")
    assert listing[2].points == tuple(approx_points(_elevated((60, 20), (85, 40), (110, 20))))
    assert listing[3].points == tuple(approx_points(_elevated((110, 20), (135, 0), (160, 20))))


def test_smooth_quadratic_without_a_previous_quadratic_is_a_straight_segment(convert: Convert) -> None:
    """With no Q before it, the control point is the current point: the curve is the straight line (10,20)-(110,20)."""
    _, listing = path_commands(convert, "M10 20 T110 20")
    (ring,) = polyline(listing)
    assert max_deviation(ring, [(10, 20), (110, 20)]) <= 0.001


def test_smooth_quadratic_after_a_cubic_does_not_reflect_the_cubic_control(convert: Convert) -> None:
    """Only a preceding Q/T counts: after a cubic the T control point is the current point, so the segment is straight."""
    _, listing = path_commands(convert, "M10 20 C30 0 60 0 80 20 T150 20")
    (ring,) = polyline(listing)
    straight = [p for p in ring if p[0] >= 80 - TOL]
    assert max_deviation(straight, [(80, 20), (150, 20)]) <= 0.001
