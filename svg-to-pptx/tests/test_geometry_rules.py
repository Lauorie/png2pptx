"""Unit tests of the geometry helpers: path-data tokenizer, path bounding box, lengths, transform grammar, CSS transforms."""
from __future__ import annotations

import math

import pytest
from lxml import etree

from features.shapegeom import arc_points
from svgpptx.lengths import parse_length, to_user_units
from svgpptx.path_bbox import path_box
from svgpptx.path_data import drop_zero_length_arcs, normalise_path_data, parse_path, points_list
from svgpptx.transforms import parse_attribute

ROOT = etree.fromstring('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><g font-size="20px"><rect id="r"/></g></svg>')


# --- path data --------------------------------------------------------------------------------

@pytest.mark.parametrize("d, kept", [
    ("M10 10 L50 10 L abc 50", "M 10 10 L 50 10"),
    ("M10 10 L50 10 X", "M 10 10 L 50 10"),
    ("M10 10 L50 10 L60", "M 10 10 L 50 10"),
    ("M10 50a40 40 0 01 80 0", "M 10 50 a 40 40 0 0 1 80 0"),
    ("M10 50A40 40 0 1190 50", "M 10 50 A 40 40 0 1 1 90 50"),
    ("M10 10 20 20 30 10", None),          # implicit lineto, nothing to fix
    ("M10,10 l1e-1 1e1", None),
    ("", None),
    ("L10 10", ""),
    ("M10 10 L50 10 Z 3", "M 10 10 L 50 10 Z"),
])
def test_normalise_path_data(d: str, kept: object) -> None:
    fix = normalise_path_data(d)
    assert (None if fix is None else fix.data) == kept


def test_implicit_commands_become_segments() -> None:
    segments = parse_path("M1 2 3 4 5 6 m7 8 9 10").segments
    assert [s.cmd for s in segments] == ["M", "L", "L", "m", "l"]


def test_zero_length_arc_uses_the_relative_current_point() -> None:
    kept, dropped = drop_zero_length_arcs(parse_path("m10 10 l5 5 a3 3 0 0 0 0 0 h5 a3 3 0 0 0 -5 0").segments)
    assert dropped == 1 and [s.cmd for s in kept] == ["m", "l", "h", "a"]


@pytest.mark.parametrize("text, expected", [("10 20 30 40", (10, 20, 30, 40)), ("1e1,2", (10, 2)), (" 1 2, ", (1, 2)), ("", ()),
                                            ("1 x", None), (",1 2", None), ("1,,2", None), ("1px 2", None), ("1e", None)])
def test_points_list(text: str, expected: object) -> None:
    assert points_list(text) == expected


# --- bounding boxes ---------------------------------------------------------------------------

@pytest.mark.parametrize("d, box", [
    ("M0 0 C0 100 100 100 100 0", (0, 0, 100, 75)),
    ("M0 0 Q50 100 100 0", (0, 0, 100, 50)),
    ("M0 0 Q50 100 100 0 T200 0", (0, 0, 200, 50)),   # T reflects: bulges up by 50 - but y negative: min y = -50
    ("M10 10 H50 V30 h-20 v-5 Z", (10, 10, 40, 20)),
    ("M0 50 A50 50 0 0 1 100 50 A50 50 0 0 1 0 50", (0, 0, 100, 100)),
    ("M10 10", (10, 10, 0, 0)),
])
def test_path_box(d: str, box: tuple) -> None:
    expected = box if "T200" not in d else (0, -50, 200, 100)
    assert path_box(d) == pytest.approx(expected, abs=1e-9)


@pytest.mark.parametrize("start, rx, ry, phi, large, sweep, end", [
    ((10, 50), 40, 20, 30, 0, 1, (90, 60)), ((10, 50), 40, 20, 30, 1, 0, (90, 60)), ((0, 0), 10, 30, 75, 1, 1, (20, 5)),
    ((0, 0), 5, 5, 0, 0, 1, (30, 0)),   # radii too small: scaled up
])
def test_path_box_of_arcs_matches_sampling(  # noqa: PLR0917
    start: tuple, rx: float, ry: float, phi: float, large: int, sweep: int, end: tuple) -> None:
    d = f"M{start[0]} {start[1]} A{rx} {ry} {phi} {large} {sweep} {end[0]} {end[1]}"
    sampled = arc_points(start, rx, ry, phi, large, sweep, end, steps=20000)
    xs, ys = [p[0] for p in sampled], [p[1] for p in sampled]
    assert path_box(d) == pytest.approx((min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)), abs=1e-3)


# --- lengths ----------------------------------------------------------------------------------

@pytest.mark.parametrize("text, axis, expected", [
    ("10", "x", 10), ("10px", "x", 10), ("1in", "x", 96), ("12pt", "x", 16), ("25.4mm", "x", 96), ("2em", "x", 40), ("1.5rem", "x", 24),
    ("10%", "x", 40), ("10%", "y", 30), ("10%", "xy", 35.35533905932738), ("1e1", "x", 10),
])
def test_to_user_units(text: str, axis: str, expected: float) -> None:
    node = ROOT.find(".//{*}rect")
    assert to_user_units(node, text, axis) == pytest.approx(expected)


@pytest.mark.parametrize("text", ["auto", "calc(1px)", "10ex", "10vw", "", "px", "1 2"])
def test_lengths_that_are_not_resolved_here(text: str) -> None:
    assert to_user_units(ROOT.find(".//{*}rect"), text, "x") is None
    assert parse_length(text) is None or parse_length(text)[1] not in ("", "px", "em", "%")


# --- the transform attribute grammar ----------------------------------------------------------

@pytest.mark.parametrize("text", ["rotate(30deg)", "translate(10px)", "translate(10%)", "Rotate(30)", "rotate(30) foo(1)", "translate(10,20,30)",
                                  "matrix(1 0 0 1 10)", "rotate(30 10)", "scale(2 2 2)", "translate(5", "rotate(1rad)", "translate(1) ;"])
def test_invalid_transform_attributes(text: str) -> None:
    assert parse_attribute(text) is None


@pytest.mark.parametrize("text, matrix", [
    ("", (1, 0, 0, 1, 0, 0)), ("  translate (10,20)  ", (1, 0, 0, 1, 10, 20)), ("translate(10-20)", (1, 0, 0, 1, 10, -20)),
    ("translate(1e1,+2)", (1, 0, 0, 1, 10, 2)), ("translate(1 2), scale(2)", (2, 0, 0, 2, 1, 2)),
    ("scale(.5) translate(100,0)", (0.5, 0, 0, 0.5, 50, 0)),
    ("rotate(90)", (math.cos(math.pi / 2), 1, -1, math.cos(math.pi / 2), 0, 0)),
])
def test_valid_transform_attributes(text: str, matrix: tuple) -> None:
    assert parse_attribute(text) == pytest.approx(matrix, abs=1e-12)


# --- degenerate input to the bounding box (a crash here used to fail the conversion) ---------------

@pytest.mark.parametrize("d, box", [
    ("M10 10 A5 5 0 0 1 10 10 L50 50", (10, 10, 40, 40)),          # zero-length arc: omitted
    ("M10 10 A0 5 0 0 1 20 30", (10, 10, 10, 20)),                  # zero radius: a line
    ("M10 10 A5 5 0 0 1 10 10", (10, 10, 0, 0)),
    ("M0 0 A1 1 0 0 1 100 0", (0, -50, 100, 50)),                    # radii too small are scaled up: the upper half circle of radius 50
    ("M0 0 A1 1 0 1 0 100 0", (0, 0, 100, 50)),
    ("M0 0 L1e999 10 L20 30", (0, 0, 0, 0)),                        # a number that overflows is an error in the data: drawn up to it (D21, as Chromium)
])
def test_path_box_survives_degenerate_arcs_and_non_finite_numbers(d: str, box: tuple) -> None:
    assert path_box(d) == pytest.approx(box, abs=1e-6)
