"""Rows markers.marker-end, markers.marker-start, markers.arrowhead-shapes, markers.other-shapes and markers.inherited.

An arrowhead that is a standard shape of the line's own colour becomes a native line end (``a:tailEnd`` / ``a:headEnd``); anything else
stays a shape. Sizes and tips are compared with what headless Chromium draws and with the marker geometry of the SVG.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, Tuple

import pytest

from conftest import EMU, Converted, frame, shapes
from features.paintkit import (
    assert_vertices,
    expected_vertices,
    non_white,
    outline,
    outline_points,
    points_close,
    render,
    solid,
)

Convert = Callable[..., Converted]
Point = Tuple[float, float]
NOMINAL = {"sm": 2.0, "med": 3.0, "lg": 5.0}   # PowerPoint line-end sizes in line widths
MIN_LINE = 25400 / 9525                          # lines thinner than 2 pt are sized as if they were 2 pt
TRIANGLE = "M0 1L9 5L0 9z"                       # in a 10x10 viewBox: 9 long, 8 wide, tip at x=9


def marker(content: str, *, view: str = "0 0 10 10", ref: str = "8 5", size: float = 6, orient: str = "auto", extra: str = "") -> str:
    ref_x, ref_y = ref.split()
    return (f'<marker id="m" viewBox="{view}" refX="{ref_x}" refY="{ref_y}" markerWidth="{size}" markerHeight="{size}" '
            f'orient="{orient}" {extra}>{content}</marker>')


def arrow(colour: str = "#c00", d: str = TRIANGLE, **kwargs) -> str:
    return marker(f'<path d="{d}" fill="{colour}"/>', **kwargs)


def line(x1: float, y1: float, x2: float, y2: float, attributes: str, colour: str = "#c00", width: float = 2) -> str:
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{colour}" stroke-width="{width}" {attributes}/>'


def closest_class(size_px: float, line_width: float) -> str:
    """The PowerPoint size class whose nominal size is nearest (by ratio) to a size in px."""
    unit = max(line_width, MIN_LINE)
    return min(NOMINAL, key=lambda name: abs(math.log(size_px / (NOMINAL[name] * unit))))


def ratio(size_px: float, name: str, line_width: float) -> float:
    return size_px / (NOMINAL[name] * max(line_width, MIN_LINE))


# --- markers.marker-end ----------------------------------------------------------------------------------

@pytest.mark.parametrize("width", [1, 2, 4])
def test_marker_end_is_a_native_tail_end_of_the_marker_size_and_colour(convert: Convert, width: int) -> None:
    """Triangle 9 long x 8 wide in a 10-unit viewBox shown at 6 x line width: 5.4 and 4.8 line widths."""
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"', width=width), defs=arrow())
    (shape,) = shapes(root)
    stroke = outline(shape)
    length, across = 9 * 0.6 * width, 8 * 0.6 * width
    assert stroke.head is None and stroke.tail["type"] == "triangle"
    assert stroke.tail["len"] == closest_class(length, width) and stroke.tail["w"] == closest_class(across, width)
    assert 0.75 <= ratio(length, stroke.tail["len"], width) <= 1.35 and 0.75 <= ratio(across, stroke.tail["w"], width) <= 1.35
    assert stroke.colour == (204, 0, 0) and stroke.width == width and stroke.kind == "solid"
    assert points_close(outline_points(shape), [(50, 50), (250, 50)]), "the line itself is not shortened or moved"


def test_a_marker_larger_than_the_largest_native_size_is_capped(convert: Convert) -> None:
    """A 21.6 px long head becomes the 'lg' head, 13.3 px at a 2 px line: native line ends stop at 5 line widths (of at least 2 pt)."""
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=arrow(size=12))
    (shape,) = shapes(root)
    tail = outline(shape).tail
    assert (tail["len"], tail["w"]) == ("lg", "lg")
    assert ratio(9 * 1.2 * 2, "lg", 2) > 1.35, "the true head is 21.6 px against the 13.3 px native one"


@pytest.mark.parametrize("width", [2, 4])
def test_marker_end_tip_is_where_chromium_puts_it_up_to_the_ref_offset(convert: Convert, browser, tmp_path: Path, width: int) -> None:
    """Chromium's tip is (tip x - refX) x scale beyond the line end; the native tip sits on the end: an error of 1 marker unit x scale."""
    body, defs = line(50, 50, 250, 50, 'marker-end="url(#m)"', colour="#000", width=width), arrow("#000")
    box = non_white(render(browser, body, tmp_path, defs), (236, 20, 300, 80))
    scale = 0.6 * width
    assert box[2] == pytest.approx(250 + (9 - 8) * scale, abs=1.5)
    _, root = convert(body, defs=defs)
    (shape,) = shapes(root)
    assert outline(shape).tail is not None and points_close(outline_points(shape)[-1:], [(250, 50)])
    assert box[2] - 250 <= 0.15 * 9 * scale, "tip error stays within 15% of the head length"


@pytest.mark.parametrize("body", [
    '<path d="M50 50 L150 50 L150 120" fill="none" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>',
    '<polyline points="50,50 150,50 150,120" fill="none" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>',
    '<path d="M50 150 C 50 50, 150 50, 250 50" fill="none" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>',
    '<line x1="50" y1="50" x2="150" y2="120" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>',
])
def test_marker_end_on_paths_polylines_and_lines(convert: Convert, body: str) -> None:
    _, root = convert(body, defs=arrow())
    (shape,) = shapes(root)
    assert outline(shape).tail["type"] == "triangle" and outline(shape).head is None


@pytest.mark.parametrize("reference", ['url(#m)', "url('#m')", 'url( #m )', 'url(&quot;#m&quot;)'])
def test_marker_reference_spellings(convert: Convert, reference: str) -> None:
    _, root = convert(line(50, 50, 250, 50, f'style="marker-end:{reference}"'), defs=arrow())
    assert outline(shapes(root)[0]).tail["type"] == "triangle"


def test_a_small_neighbour_of_the_arrow_is_not_mistaken_for_its_outline(convert: Convert) -> None:
    body = line(50, 50, 250, 50, 'marker-end="url(#m)"') + '<rect x="256" y="42" width="20" height="19" fill="#e8eef7" stroke="#222"/>'
    _, root = convert(body, defs=arrow())
    arrow_line, neighbour = shapes(root)
    assert outline(arrow_line).tail is not None and solid(neighbour)[0] == (0xE8, 0xEE, 0xF7)
    assert frame(neighbour) == (256 * EMU, 42 * EMU, 20 * EMU, 19 * EMU)


# --- markers.marker-start --------------------------------------------------------------------------------

@pytest.mark.parametrize("width", [1, 2, 4])
def test_marker_start_with_auto_start_reverse_is_a_native_head_end(convert: Convert, browser, tmp_path: Path, width: int) -> None:
    """The form the corpus uses: the head points away from the line, its tip a little outside the start point."""
    body, defs = line(50, 50, 250, 50, 'marker-start="url(#m)"', colour="#000", width=width), arrow("#000", orient="auto-start-reverse")
    _, root = convert(body, defs=defs)
    (shape,) = shapes(root)
    stroke = outline(shape)
    assert stroke.tail is None and stroke.head["type"] == "triangle"
    assert stroke.head["len"] == closest_class(9 * 0.6 * width, width) and stroke.head["w"] == closest_class(8 * 0.6 * width, width)
    box = non_white(render(browser, body, tmp_path, defs), (20, 20, 64, 80))
    assert box[0] == pytest.approx(50 - 0.6 * width, abs=1.5)
    assert points_close(outline_points(shape)[:1], [(50, 50)])


def test_start_and_end_markers_on_one_line(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-start="url(#m)" marker-end="url(#m)"'), defs=arrow(orient="auto-start-reverse"))
    (shape,) = shapes(root)
    stroke = outline(shape)
    assert stroke.head["type"] == stroke.tail["type"] == "triangle" and stroke.head == stroke.tail


def test_marker_start_on_a_polyline_is_at_its_first_point(convert: Convert) -> None:
    body = '<polyline points="50,50 150,50 150,120" fill="none" stroke="#c00" stroke-width="2" marker-start="url(#m)"/>'
    _, root = convert(body, defs=arrow(orient="auto-start-reverse"))
    (shape,) = shapes(root)
    assert outline(shape).head["type"] == "triangle" and outline(shape).tail is None
    assert points_close(outline_points(shape)[:1], [(50, 50)])


# --- markers.arrowhead-shapes ----------------------------------------------------------------------------

SHAPES = [  # name, marker content, native type, head length and width in marker units
    ("triangle", f'<path d="{TRIANGLE}" fill="#c00"/>', "triangle", 9, 8),
    ("stealth", '<path d="M0 0L10 5L0 10L3 5z" fill="#c00"/>', "stealth", 10, 10),
    ("open arrow", '<path d="M1 1L9 5L1 9" fill="none" stroke="#c00" stroke-width="1.5"/>', "arrow", 8, 8),
    ("oval", '<circle cx="5" cy="5" r="4" fill="#c00"/>', "oval", 8, 8),
    ("diamond", '<path d="M0 5L5 1L10 5L5 9z" fill="#c00"/>', "diamond", 10, 8),
]


@pytest.mark.parametrize("width", [1, 2, 4])
@pytest.mark.parametrize("name, content, kind, length, across", SHAPES, ids=[s[0] for s in SHAPES])
def test_standard_arrowhead_shapes_become_the_native_type_with_a_bounded_size_error(convert: Convert, name, content, kind, length, across, width) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"', width=width), defs=marker(content, ref="5 5"))
    (shape,) = shapes(root)
    tail = outline(shape).tail
    assert tail["type"] == kind, name
    assert tail["len"] == closest_class(length * 0.6 * width, width) and tail["w"] == closest_class(across * 0.6 * width, width)
    assert 0.75 <= ratio(length * 0.6 * width, tail["len"], width) <= 1.35 and 0.75 <= ratio(across * 0.6 * width, tail["w"], width) <= 1.35


def test_a_marker_in_a_different_viewbox_scale_is_sized_by_that_scale(convert: Convert) -> None:
    """viewBox 0 0 14 14 at markerWidth 5: 5/14 per unit; the 14-unit triangle is 5 line widths long."""
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"', width=4), defs=marker('<path d="M0 0L14 7L0 14z" fill="#c00"/>', view="0 0 14 14", ref="9 7", size=5))
    tail = outline(shapes(root)[0]).tail
    assert tail == {"type": "triangle", "w": "lg", "len": "lg"}


# --- markers.other-shapes --------------------------------------------------------------------------------

@pytest.mark.parametrize("x1, y1, x2, y2", [(50, 50, 250, 50), (50, 50, 250, 150), (50, 150, 50, 50), (250, 50, 50, 50), (50, 50, 150, 200)])
def test_an_arrowhead_of_another_colour_stays_a_shape_exactly_at_the_end_of_the_line(convert: Convert, x1, y1, x2, y2) -> None:
    """Black head on a red line: 9 x 8 units at 1.2 px/unit, tip 1.2 px past the end, turned along the line."""
    _, root = convert(line(x1, y1, x2, y2, 'marker-end="url(#m)"'), defs=arrow("#000"))
    stroke_line, head = shapes(root)
    assert outline(stroke_line).tail is None and outline(stroke_line).head is None
    assert solid(head)[0] == (0, 0, 0) and outline(head).kind == "none"
    assert_vertices(head, expected_vertices([(0, 1), (9, 5), (0, 9)], (x2, y2), math.atan2(y2 - y1, x2 - x1), 1.2))


def test_the_start_marker_of_another_colour_follows_auto_and_auto_start_reverse(convert: Convert) -> None:
    for orient, angle in (("auto", 0.0), ("auto-start-reverse", math.pi)):
        _, root = convert(line(50, 50, 250, 50, 'marker-start="url(#m)"'), defs=arrow("#000", orient=orient))
        head = shapes(root)[1]
        assert_vertices(head, expected_vertices([(0, 1), (9, 5), (0, 9)], (50, 50), angle, 1.2)), orient


def test_both_ends_of_another_colour_are_kept_in_place(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-start="url(#m)" marker-end="url(#m)"'), defs=arrow("#000", orient="auto-start-reverse"))
    _, first, second = shapes(root)
    for head in (first, second):
        try:
            assert_vertices(head, expected_vertices([(0, 1), (9, 5), (0, 9)], (250, 50), 0.0, 1.2))
        except AssertionError:
            assert_vertices(head, expected_vertices([(0, 1), (9, 5), (0, 9)], (50, 50), math.pi, 1.2))


@pytest.mark.parametrize("content, points, colour", [
    ('<rect x="4" y="0" width="2" height="10" fill="#00f"/>', [(4, 0), (6, 0), (6, 10), (4, 10)], (0, 0, 255)),
    ('<path d="M0 0L10 5L0 10z" fill="#080"/>', [(0, 0), (10, 5), (0, 10)], (0, 136, 0)),
])
def test_a_bar_or_another_drawing_keeps_its_own_colour_and_geometry(convert: Convert, content, points, colour) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=marker(content, ref="5 5"))
    stroke_line, head = shapes(root)
    assert outline(stroke_line).tail is None and solid(head)[0] == colour
    assert_vertices(head, expected_vertices(points, (250, 50), 0.0, 1.2, ref=(5, 5)))


def test_a_circle_marker_is_a_shape_whose_extent_is_the_circle(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=marker('<circle cx="5" cy="5" r="3" fill="#00f"/>', ref="5 5"))
    _, head = shapes(root)
    xs = [x for x, _ in outline_points(head)]
    ys = [y for _, y in outline_points(head)]
    assert (min(xs), max(xs), min(ys), max(ys)) == pytest.approx((246.4, 253.6, 46.4, 53.6), abs=0.05) and solid(head)[0] == (0, 0, 255)


def test_an_arrow_with_a_second_part_keeps_both_parts(convert: Convert) -> None:
    content = f'<path d="{TRIANGLE}" fill="#000"/><circle cx="2" cy="5" r="1.5" fill="#fff"/>'
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=marker(content))
    _, triangle, dot = shapes(root)
    assert solid(triangle)[0] == (0, 0, 0) and solid(dot)[0] == (255, 255, 255)
    xs = [x for x, _ in outline_points(dot)]
    assert (min(xs) + max(xs)) / 2 == pytest.approx(250 + (2 - 8) * 1.2, abs=0.05)


def test_a_marker_scaled_by_the_stroke_width_follows_a_thicker_line(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"', width=4), defs=arrow("#000"))
    assert_vertices(shapes(root)[1], expected_vertices([(0, 1), (9, 5), (0, 9)], (250, 50), 0.0, 2.4))


def test_user_space_markers_are_sized_by_the_marker_not_the_line(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"', width=4), defs=arrow("#000", size=12, extra='markerUnits="userSpaceOnUse"'))
    assert_vertices(shapes(root)[1], expected_vertices([(0, 1), (9, 5), (0, 9)], (250, 50), 0.0, 1.2))


# --- markers.inherited -----------------------------------------------------------------------------------

STROKE = 'stroke="#c00" stroke-width="2" fill="none"'
TWO = '<line x1="50" y1="50" x2="250" y2="50"/><line x1="50" y1="90" x2="250" y2="90"/>'


@pytest.mark.parametrize("body", [
    f'<g {STROKE} marker-end="url(#m)">{TWO}</g>',
    f'<g {STROKE} style="marker-end:url(#m)">{TWO}</g>',
    f'<style>.e{{marker-end:url(#m)}}</style><g {STROKE} class="e">{TWO}</g>',
    f'<style>line{{marker-end:url(#m)}}</style><g {STROKE}>{TWO}</g>',
    f'<g marker-end="url(#m)"><g {STROKE}>{TWO}</g></g>',
    f'<g {STROKE}>{TWO.replace("/>", " marker-end=\"url(#m)\"/>")}</g>',
])
def test_a_marker_set_on_a_group_or_through_css_reaches_every_line(convert: Convert, body: str) -> None:
    _, root = convert(body, defs=arrow())
    found = shapes(root)
    assert len(found) == 2 and [outline(shape).tail["type"] for shape in found] == ["triangle", "triangle"]
    assert [outline(shape).head for shape in found] == [None, None]
    assert points_close([outline_points(shape)[-1] for shape in found], [(250, 50), (250, 90)])


def test_a_marker_start_set_on_a_group_reaches_the_start_of_every_line(convert: Convert) -> None:
    _, root = convert(f'<g {STROKE} marker-start="url(#m)">{TWO}</g>', defs=arrow(orient="auto-start-reverse"))
    assert [outline(shape).head["type"] for shape in shapes(root)] == ["triangle", "triangle"]
    assert [outline(shape).tail for shape in shapes(root)] == [None, None]


def test_a_child_can_switch_an_inherited_marker_off_or_replace_it(convert: Convert) -> None:
    two = arrow() + '<marker id="n" viewBox="0 0 10 10" refX="5" refY="5" markerWidth="6" markerHeight="6" orient="auto"><circle cx="5" cy="5" r="4" fill="#c00"/></marker>'
    body = (f'<g {STROKE} marker-end="url(#m)"><line x1="50" y1="50" x2="250" y2="50" marker-end="none"/>'
            '<line x1="50" y1="90" x2="250" y2="90" marker-end="url(#n)"/><line x1="50" y1="130" x2="250" y2="130"/></g>')
    _, root = convert(body, defs=two)
    off, oval, plain = shapes(root)
    assert outline(off).tail is None and outline(oval).tail["type"] == "oval" and outline(plain).tail["type"] == "triangle"


def test_a_group_transform_scales_the_marker_with_the_line(convert: Convert) -> None:
    body = '<g transform="translate(10,10) scale(2)"><line x1="20" y1="20" x2="120" y2="20" stroke="#000" stroke-width="2" fill="none" marker-end="url(#m)"/></g>'
    _, root = convert(body, defs=arrow("#000"))
    (shape,) = shapes(root)
    stroke = outline(shape)
    assert stroke.width == 4.0 and stroke.tail["len"] == closest_class(9 * 0.6 * 4, 4) and points_close(outline_points(shape)[-1:], [(250, 50)])

