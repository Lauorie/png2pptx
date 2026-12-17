"""Rows path.number-syntax and path.error-recovery, and the zero-length arc of path.arc.

Path data is read like Chromium reads it: up to the first error, arc flags need no separator, data must start with a
moveto, a number after ``Z`` is an error, ``10.`` is not a number (a digit must follow the dot), a comma may not follow
a command letter. A zero-length arc is omitted (SVG 1.1 F.6.2).
"""
from __future__ import annotations

from typing import Callable, List

import pytest

from conftest import Converted, shapes
from features.shapegeom import Point, arc_points, commands, corners, frame_px, max_deviation, only, polyline

TOL = 0.01
Convert = Callable[..., Converted]
SQUARE = '<rect width="5" height="5" fill="#008000"/>'  # companion so a document whose path draws nothing still converts


def _corners(convert: Convert, d: str) -> List[Point]:
    _, root = convert(f'{SQUARE}<path d="{d}" fill="#ff0000" stroke="#0000ff"/>')
    drawn = [s for s in shapes(root) if frame_px(s)[2] != pytest.approx(5, abs=TOL) or frame_px(s)[3] != pytest.approx(5, abs=TOL)]
    assert len(drawn) == 1
    (listing,) = commands(drawn[0])
    return corners(listing)


def _near(points: List[Point]) -> list:
    return [pytest.approx(p, abs=TOL) for p in points]


# --- path.number-syntax -----------------------------------------------------------------------

@pytest.mark.parametrize("d, expected", [
    ("M0-1.5.5.5", [(0, -1.5), (0.5, 0.5)]),                       # sign and second dot start a new number
    ("M10-5L20-5", [(10, -5), (20, -5)]),
    ("M.5.5.5.5", [(0.5, 0.5), (0.5, 0.5)]),
    ("M1e1,2E+1 l.5.5", [(10, 20), (10.5, 20.5)]),                  # exponents, comma separator, relative implicit
    ("M10 10 l1e-1 1e1", [(10, 10), (10.1, 20)]),
    ("M 10,10 L 20,20, 30,10", [(10, 10), (20, 20), (30, 10)]),    # trailing comma before a repeated pair
    ("M10 10\n\tL20\n20", [(10, 10), (20, 20)]),                    # any white space separates
    ("M10,10h5.5.5", [(10, 10), (15.5, 10), (16, 10)]),
    ("M-10-10L-3-2", [(-10, -10), (-3, -2)]),
    ("M+10+10L+20+20", [(10, 10), (20, 20)]),
])
def test_compact_numbers_and_separators(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


def test_repeated_implicit_commands_of_every_kind(convert: Convert) -> None:
    """One letter, many argument sets: M (then lineto), L, H, V, C, Q all repeat."""
    assert _corners(convert, "M10 10 20 20 30 10 H40 50 V20 30")[:6] == _near(
        [(10, 10), (20, 20), (30, 10), (40, 10), (50, 10), (50, 20)])


@pytest.mark.parametrize("d, arc", [
    ("M10 50a40 40 0 01 80 0", ((10, 50), 40, 40, 0, 0, 1, (90, 50))),
    ("M10 50A40 40 0 0190 50", ((10, 50), 40, 40, 0, 0, 1, (90, 50))),
    ("M10 50a40 40 0 11 40-40", ((10, 50), 40, 40, 0, 1, 1, (50, 10))),
    ("M10 50a40 40 0 10 40-40", ((10, 50), 40, 40, 0, 1, 0, (50, 10))),
])
def test_arc_flags_without_separators(convert: Convert, d: str, arc: tuple) -> None:
    _, root = convert(f'{SQUARE}<path d="{d}" fill="none" stroke="#0000ff"/>')
    (target,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    (ring,) = polyline(commands(target)[0])
    assert max_deviation(ring, arc_points(*arc)) <= 0.03


def test_arc_with_separated_flags_and_a_compact_end_point(convert: Convert) -> None:
    """``a40,40,0,1,1,40-40``: commas between the flags, and ``40-40`` as the pair (40, -40)."""
    _, root = convert(f'{SQUARE}<path d="M10 50a40,40,0,1,1,40-40" fill="none" stroke="#0000ff"/>')
    (target,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    (ring,) = polyline(commands(target)[0])
    assert max_deviation(ring, arc_points((10, 50), 40, 40, 0, 1, 1, (50, 10))) <= 0.03


# --- path.error-recovery ----------------------------------------------------------------------

@pytest.mark.parametrize("d, expected", [
    ("M10 10 L50 10 L60", [(10, 10), (50, 10)]),             # an incomplete pair ends the data
    ("M10 10 L50 10 50", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 L50 50 z q", [(10, 10), (50, 10), (50, 50), (10, 10)]),  # a command letter without arguments
])
def test_data_up_to_an_incomplete_argument_list_is_drawn(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


@pytest.mark.parametrize("d, expected", [
    ("M10 10 L50 10 L abc 50", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 X 50 50", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 L50 50 1e L1 1", [(10, 10), (50, 10), (50, 50)]),
])
def test_data_up_to_a_bad_token_is_drawn(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


def test_path_not_starting_with_moveto_draws_nothing(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="L10 10 L50 50" fill="none" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1


def test_invalid_arc_flag_ends_the_data(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 10 L50 10 A 10 10 0 2 1 60 60" fill="none" stroke="#0000ff"/>')
    (target,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    assert [c.name for c in commands(target)[0]] == ["moveTo", "lnTo"]


@pytest.mark.parametrize("attrs", ['d=""', 'd="   "', '', 'd="M10 10"', 'd="Z"'])
def test_empty_or_missing_data_draws_nothing(convert: Convert, attrs: str) -> None:
    """Only the companion square is on the slide."""
    _, root = convert(f'{SQUARE}<path {attrs} fill="#ff0000" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1
    assert only(root) is not None


# --- path.arc: zero-length arcs -----------------------------------------------------------------


@pytest.mark.parametrize("d", [
    "M10 50 A40 40 0 0 1 10 50",
    "M10 50 a40 40 0 1 0 0 0",
    "M10 50 A40 40 30 0 1 10.0000000001 50",        # equal within float precision, as Chromium treats it
])
def test_arc_with_equal_end_points_alone_draws_nothing(convert: Convert, d: str) -> None:
    _, root = convert(f'{SQUARE}<path d="{d}" fill="red" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1  # only the companion: no spurious half circle


def test_zero_length_arc_in_a_second_subpath_leaves_the_first_alone(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 50 L60 50 L60 90 Z M20 20 A5 5 0 0 1 20 20" fill="red"/>')
    (triangle,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    assert frame_px(triangle) == pytest.approx((10, 50, 50, 40), abs=TOL)


def test_zero_length_arc_between_lines_is_left_out(convert: Convert) -> None:
    assert _corners(convert, "M10 50 L60 50 A40 40 0 0 1 60 50 L60 90 a3 3 0 0 0 0 0 L10 90") == _near(
        [(10, 50), (60, 50), (60, 90), (10, 90)])


def test_zero_length_arc_after_closepath_compares_with_the_subpath_start(convert: Convert) -> None:
    """After Z the current point is the subpath start, so ``A .. 10 50`` at that point is zero-length."""
    assert _corners(convert, "M10 50 L60 50 L60 90 Z A40 40 0 0 1 10 50 L10 10")[:5] == _near(
        [(10, 50), (60, 50), (60, 90), (10, 50), (10, 10)])


def test_arc_ending_elsewhere_is_kept(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 50 A40 40 0 0 1 10.01 50" fill="none" stroke="#0000ff"/>')
    assert len(shapes(root)) == 2


# --- more of the grammar ----------------------------------------------------------------------

@pytest.mark.parametrize("d", ["M10. 10. L50. 10.", "M,10 10 L50 50", "M10 10 L,50 10", "L10 10 L50 50", "10 10 L50 50",
                               "  x10 10", "M10 10 50"])
def test_data_without_a_drawable_segment_draws_nothing(convert: Convert, d: str) -> None:
    """``10.`` reads as 10 followed by a stray dot, a comma may not follow a letter, data must start with a moveto."""
    _, root = convert(f'{SQUARE}<path d="{d}" fill="none" stroke="#0000ff"/>')
    assert len(shapes(root)) == 1


@pytest.mark.parametrize("d, expected", [
    ("M10 10 L50 10 L50 50 Z 20 20", [(10, 10), (50, 10), (50, 50), (10, 10)]),   # a number after Z is an error
    ("M10 10 L50 10 L50,,50", [(10, 10), (50, 10)]),                                # a second comma
    ("M10 10 L50 10 A 10 10 0 1.5 1 60 60", [(10, 10), (50, 10)]),                  # flag must be one character 0 or 1
    ("M10 10 L50 10 A 10 10 0 0.5 1 60 60", [(10, 10), (50, 10)]),
    ("M10 10 L50 10 e5 5", [(10, 10), (50, 10)]),
    ("M10 10 L50 10, L50 50", [(10, 10), (50, 10), (50, 50)]),                      # a comma before a command letter is fine
    ("M10 10 L50 10 L5e1 50", [(10, 10), (50, 10), (50, 50)]),
])
def test_grammar_edges_follow_the_browser(convert: Convert, d: str, expected: List[Point]) -> None:
    assert _corners(convert, d)[:len(expected)] == _near(expected)


def test_a_filled_path_with_an_error_is_filled_up_to_it(convert: Convert) -> None:
    """``M10 10 L50 10 L50 50 X`` is the triangle, filled and implicitly closed."""
    _, root = convert(f'{SQUARE}<path d="M10 10 L50 10 L50 50 X" fill="#ff0000"/>')
    (triangle,) = [s for s in shapes(root) if frame_px(s)[2] > 6]
    assert frame_px(triangle) == pytest.approx((10, 10, 40, 40), abs=TOL)


def test_a_truncated_path_is_counted_and_a_good_one_is_not(convert: Convert) -> None:
    result, _ = convert(f'{SQUARE}<path d="M10 10 L50 10 L abc" stroke="blue"/><path d="M10 20 L50 20" stroke="blue"/>')
    assert result.stats["paths_truncated"] == 1
    result, _ = convert(f'{SQUARE}<path d="M10 50a40 40 0 01 80 0" stroke="blue" fill="none"/>')
    assert result.stats["paths_truncated"] == 0  # packed flags are read, not an error


def test_path_data_written_the_ordinary_way_reaches_svg2ooxml_unchanged(convert: Convert) -> None:
    result, _ = convert(f'{SQUARE}<path d="M10 50 a40 40 0 0 1 80 0 L90 90 Z" stroke="blue" fill="none"/>')
    assert result.stats["geometry_rewritten"] == 0


# --- zero-length arcs: only end points equal in float32 are dropped (Chromium) --------------------

def _f32(value: float) -> float:
    import struct  # noqa: PLC0415
    return struct.unpack("f", struct.pack("f", value))[0]


@pytest.mark.parametrize("x", [10, 100, 1500, 15000])
@pytest.mark.parametrize("offset", [0.001, 0.0001])
def test_full_circle_as_one_arc_with_a_tiny_offset_end_point(convert: Convert, x: float, offset: float) -> None:
    """The ``M x y A r r 0 1 1 x-0.001 y Z`` idiom: Chromium (probes ``chromium_probes.py``) paints the circle unless the two
    end points are the same float32 (x=15000 with 0.0001 is the one dropped here). The offset must not be judged with an absolute tolerance."""
    _, root = convert(f'{SQUARE}<g transform="translate({100 - x} -200)"><path d="M{x} 300 A40 40 0 1 1 {x - offset} 300 Z" fill="red"/></g>',
                      width=200, height=200)
    painted = [s for s in shapes(root) if frame_px(s)[2] > 6]
    if _f32(x - offset) == _f32(x):
        assert painted == []
    else:
        (circle,) = painted
        assert frame_px(circle) == pytest.approx((60, 100, 80, 80), abs=0.3)


def test_only_float32_equal_end_points_are_dropped_in_a_relative_arc(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<g transform="translate(-1400 -200)"><path d="M1500 300 a40 40 0 1 1 -0.001 0 z" fill="red"/></g>', width=200, height=200)
    assert len([s for s in shapes(root) if frame_px(s)[2] > 6]) == 1
