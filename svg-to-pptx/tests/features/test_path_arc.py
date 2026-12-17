"""Path arcs (A/a): the converter draws them as cubic Béziers; every case is compared with the exact SVG arc of F.6.5/F.6.6."""
from __future__ import annotations

from typing import Callable, Sequence, Tuple

import pytest

from conftest import Converted
from features.shapegeom import Point, arc_points, commands, corners, max_deviation, names, only, polyline

Convert = Callable[..., Converted]
Arc = Tuple[Point, float, float, float, int, int, Point]  # start, rx, ry, x-axis-rotation, large-arc, sweep, end


def _outline(convert: Convert, d: str) -> Tuple[Sequence[Point], Sequence[str]]:
    _, root = convert(f'<path d="{d}" fill="none" stroke="#0000ff"/>')
    (listing,) = commands(only(root))
    (ring,) = polyline(listing)
    return ring, names(listing)


def _d(arc: Arc, relative: bool = False) -> str:
    (x1, y1), rx, ry, phi, large, sweep, (x2, y2) = arc
    return f"M{x1} {y1} " + (f"a{rx} {ry} {phi} {large} {sweep} {x2 - x1} {y2 - y1}" if relative else f"A{rx} {ry} {phi} {large} {sweep} {x2} {y2}")


CASES = {
    "semicircle-sweep1": ((10, 50), 40, 40, 0, 0, 1, (90, 50)),
    "semicircle-sweep0": ((10, 50), 40, 40, 0, 0, 0, (90, 50)),
    "quarter": ((10, 50), 40, 40, 0, 0, 1, (50, 10)),
    "three-quarters-sweep1": ((10, 50), 40, 40, 0, 1, 1, (50, 10)),
    "three-quarters-sweep0": ((10, 50), 40, 40, 0, 1, 0, (50, 10)),
    "quarter-sweep0": ((10, 50), 40, 40, 0, 0, 0, (50, 10)),
    "ellipse": ((20, 60), 50, 25, 0, 0, 1, (80, 40)),
    "rotated-ellipse": ((20, 60), 50, 25, 20, 0, 1, (80, 40)),
    "rotated-ellipse-large": ((20, 60), 50, 25, 20, 1, 1, (80, 40)),
    "rotated-ellipse-large-sweep0": ((10, 10), 60, 20, 45, 1, 0, (100, 80)),
    "rotation-over-360": ((10, 50), 40, 40, 370, 0, 1, (90, 50)),
    "negative-rotation": ((20, 60), 50, 25, -30, 0, 1, (80, 40)),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_arc_is_within_a_few_hundredths_of_a_pixel_of_the_true_arc(convert: Convert, case: str) -> None:
    """Quarter-ellipse Béziers deviate by at most 2.7e-4 of the radius (< 0.017 px here); bound 0.03 px against the exact arc."""
    arc = CASES[case]
    ring, kinds = _outline(convert, _d(arc))
    assert set(kinds) == {"moveTo", "cubicBezTo"}
    assert max_deviation(ring, arc_points(*arc)) <= 0.03


@pytest.mark.parametrize("case", ["semicircle-sweep1", "three-quarters-sweep1", "rotated-ellipse-large"])
def test_relative_arc_equals_absolute_arc(convert: Convert, case: str) -> None:
    """``a`` takes its end point relative to the current point; the outline is the same as for ``A``."""
    arc = CASES[case]
    relative, _ = _outline(convert, _d(arc, relative=True))
    assert max_deviation(relative, arc_points(*arc)) <= 0.03


def test_arc_ends_exactly_at_its_end_point(convert: Convert) -> None:
    """The last point of the Bézier chain is the SVG end point, whatever the flags."""
    for arc in CASES.values():
        ring, _ = _outline(convert, _d(arc))
        assert ring[0] == pytest.approx(arc[0], abs=0.01)
        assert ring[-1] == pytest.approx(arc[6], abs=0.01)


@pytest.mark.parametrize("rx, ry, bound", [(20, 20, 0.03), (1, 1, 0.03), (0.001, 0.001, 0.03), (5, 40, 0.2)])
def test_radii_too_small_are_scaled_up_until_the_arc_just_fits(convert: Convert, rx: float, ry: float, bound: float) -> None:
    """With radii that cannot span the chord (10,50)-(90,50) the arc becomes the half ellipse of the scaled radii (F.6.6).

    The bound is 3e-4 of the scaled radius (5,40 scales to 40,320: 0.1 px).
    """
    arc: Arc = ((10, 50), rx, ry, 0, 0, 1, (90, 50))
    ring, _ = _outline(convert, _d(arc))
    assert max_deviation(ring, arc_points(*arc)) <= bound


def test_rotated_radii_too_small_are_scaled_up(convert: Convert) -> None:
    arc: Arc = ((10, 50), 30, 10, 30, 0, 1, (90, 50))
    ring, _ = _outline(convert, _d(arc))
    assert max_deviation(ring, arc_points(*arc)) <= 0.03


def test_negative_radii_are_taken_by_absolute_value(convert: Convert) -> None:
    """SVG 1.1 F.6.2: rx=-40 behaves like rx=40."""
    arc: Arc = ((10, 50), 40, 40, 0, 0, 1, (90, 50))
    ring, _ = _outline(convert, "M10 50 A-40 -40 0 0 1 90 50")
    assert max_deviation(ring, arc_points(*arc)) <= 0.03


@pytest.mark.parametrize("radii", ["0 20", "20 0", "0 0"])
def test_zero_radius_draws_a_straight_line_to_the_end_point(convert: Convert, radii: str) -> None:
    """A zero radius turns the arc into a lineto: the outline is the segment (10,50)-(90,50), however it is encoded."""
    ring, _ = _outline(convert, f"M10 50 A{radii} 0 0 1 90 50")
    assert max_deviation(ring, [(10, 50), (90, 50)]) <= 0.001
    assert ring[-1] == pytest.approx((90, 50), abs=0.01)


def test_repeated_arcs_after_one_command_letter(convert: Convert) -> None:
    """``A40 40 0 0 1 50 10 40 40 0 0 1 90 50`` is two arcs; the second starts where the first ended."""
    ring, _ = _outline(convert, "M10 50 A40 40 0 0 1 50 10 40 40 0 0 1 90 50")
    truth = list(arc_points((10, 50), 40, 40, 0, 0, 1, (50, 10))) + list(arc_points((50, 10), 40, 40, 0, 0, 1, (90, 50)))
    assert max_deviation(ring, truth) <= 0.03


def test_arc_between_lines_keeps_the_line_vertices(convert: Convert) -> None:
    """``M10 10 L50 10 A20 20 0 0 1 70 30 L70 60``: the lines keep their end points around the arc."""
    _, root = convert('<path d="M10 10 L50 10 A20 20 0 0 1 70 30 L70 60" fill="none" stroke="#0000ff"/>')
    (listing,) = commands(only(root))
    assert corners(listing)[0] == pytest.approx((10, 10), abs=0.01)
    assert corners(listing)[1] == pytest.approx((50, 10), abs=0.01)
    assert corners(listing)[-1] == pytest.approx((70, 60), abs=0.01)
    (ring,) = polyline(listing)
    truth = [(10, 10), (50, 10)] + list(arc_points((50, 10), 20, 20, 0, 0, 1, (70, 30))) + [(70, 60)]
    assert max_deviation(ring, truth) <= 0.03


def test_large_arc_error_stays_relative_to_the_radius(convert: Convert) -> None:
    """A radius-400 arc deviates by the same 3e-4 relative amount (< 0.15 px), not by a fixed pixel count."""
    arc: Arc = ((10, 50), 400, 400, 0, 0, 1, (300, 250))
    ring, _ = _outline(convert, _d(arc))
    assert max_deviation(ring, arc_points(*arc)) <= 0.15
