"""Marker rows still pending: what works today (plain tests) and what does not (strict xfail, "D-candidate").

Rows: markers.marker-mid, markers.shorthand, markers.orient, markers.sizing, markers.on-curves, markers.overflow. The last block lists defects
found next to rows kept ``approximate`` / ``supported`` (missing marker, display:none content, opacity, use, oversized markers).
Expected positions are marker-space vertices mapped to the page (see ``paintkit.expected_vertices``); orientation and tips were checked in Chromium.
"""
from __future__ import annotations

import math
from typing import Callable, List, Sequence, Tuple

import pytest

from conftest import Converted, shapes
from features.paintkit import expected_vertices, has_vertices, outline, solid

Convert = Callable[..., Converted]
Point = Tuple[float, float]
TRI: List[Point] = [(0, 1), (9, 5), (0, 9)]
GREEN_TRIANGLE = '<path d="M0 1L9 5L0 9z" fill="#c00"/>'


def marker(content: str, ref: str = "8 5", orient: str = "auto", size: float = 6, view: str = "0 0 10 10", extra: str = "") -> str:
    ref_x, ref_y = ref.split()
    return (f'<marker id="m" viewBox="{view}" refX="{ref_x}" refY="{ref_y}" markerWidth="{size}" markerHeight="{size}" orient="{orient}" {extra}>'
            f'{content}</marker>')


def line(x1: float, y1: float, x2: float, y2: float, attributes: str, colour: str = "#c00", width: float = 2) -> str:
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{colour}" stroke-width="{width}" {attributes}/>'


def polyline(points: str, attributes: str, width: float = 2) -> str:
    return f'<polyline points="{points}" fill="none" stroke="#c00" stroke-width="{width}" {attributes}/>'


def any_shape_has(root, expected: Sequence[Point], tolerance: float = 0.05) -> bool:
    return any(has_vertices(shape, expected, tolerance) for shape in shapes(root) if shape.find(".//{*}custGeom") is not None)


# --- markers.marker-mid ------------------------------------------------------------------------------------

def test_a_mid_marker_on_a_line_without_interior_vertices_draws_nothing(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-mid="url(#m)"'), defs=marker(GREEN_TRIANGLE))
    (shape,) = shapes(root)
    assert outline(shape).head is None and outline(shape).tail is None


@pytest.mark.parametrize("points, centres", [("50,50 150,100 250,50", [(150, 100)]), ("50,50 120,100 190,50 260,100", [(120, 100), (190, 50)])])
def test_a_mid_marker_sits_on_every_interior_vertex(convert: Convert, points: str, centres) -> None:
    """A 3.6 px-radius circle (r 3 x 1.2) centred on each vertex."""
    circle = marker('<circle cx="5" cy="5" r="3" fill="#00f"/>', ref="5 5")
    _, root = convert(polyline(points, 'marker-mid="url(#m)"'), defs=circle)
    found = shapes(root)
    assert len(found) == 1 + len(centres)
    for head, (cx, cy) in zip(found[1:], centres, strict=True):
        assert solid(head)[0] == (0, 0, 255)
        assert has_vertices(head, [(cx - 3.6, cy), (cx + 3.6, cy), (cx, cy - 3.6), (cx, cy + 3.6)], 0.2)


@pytest.mark.xfail(strict=True, reason="D-candidate: a mid marker shape is stroked like its line (2 px outline around the 7.2 px circle); marker content does not inherit the line's stroke")
def test_a_mid_marker_has_no_outline_of_its_own(convert: Convert) -> None:
    circle = marker('<circle cx="5" cy="5" r="3" fill="#00f"/>', ref="5 5")
    _, root = convert(polyline("50,50 150,100 250,50", 'marker-mid="url(#m)"'), defs=circle)
    assert outline(shapes(root)[1]).kind == "none"


@pytest.mark.xfail(strict=True, reason="D-candidate: a mid arrow is turned a quarter turn (tip up at a vertex whose bisector points right)")
@pytest.mark.parametrize("points, vertex, angle", [("50,50 150,100 250,50", (150, 100), 0.0),
                                                   ("50,150 150,100 250,150", (150, 100), 0.0),
                                                   ("50,50 150,50 150,150", (150, 50), math.pi / 4)])
def test_a_mid_arrow_points_along_the_bisector_of_the_two_segments(convert: Convert, points: str, vertex, angle: float) -> None:
    _, root = convert(polyline(points, 'marker-mid="url(#m)"'), defs=marker('<path d="M0 1L9 5L0 9z" fill="#000"/>'))
    assert any_shape_has(root, expected_vertices(TRI, vertex, angle, 1.2))


# --- markers.shorthand -------------------------------------------------------------------------------------

def test_the_marker_attribute_is_not_a_presentation_attribute_and_draws_nothing(convert: Convert) -> None:
    """``marker`` works only as a CSS property; as an attribute Chromium ignores it (checked: no pixel changes)."""
    _, root = convert(polyline("50,50 150,100 250,50", 'marker="url(#m)"'), defs=marker(GREEN_TRIANGLE, orient="auto-start-reverse"))
    (shape,) = shapes(root)
    assert outline(shape).head is None and outline(shape).tail is None


@pytest.mark.xfail(strict=True, reason="D-candidate: the marker shorthand in style (style=\"marker:url(#m)\") is dropped; Chromium draws start, mid and end markers")
def test_the_marker_shorthand_in_style_sets_start_mid_and_end(convert: Convert) -> None:
    _, root = convert(polyline("50,50 150,100 250,50", 'style="marker:url(#m)"'), defs=marker(GREEN_TRIANGLE, orient="auto-start-reverse"))
    found = shapes(root)
    stroke = outline(found[0])
    assert stroke.head is not None and stroke.tail is not None and len(found) == 2, "native start and end plus the mid marker"


@pytest.mark.xfail(strict=True, reason="D-candidate: the marker shorthand in a style sheet is dropped")
def test_the_marker_shorthand_in_a_style_sheet(convert: Convert) -> None:
    body = '<style>.e{marker:url(#m)}</style>' + polyline("50,50 250,50", 'class="e"')
    _, root = convert(body, defs=marker(GREEN_TRIANGLE, orient="auto-start-reverse"))
    stroke = outline(shapes(root)[0])
    assert stroke.head is not None and stroke.tail is not None


# --- markers.orient ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("orient, end, start", [("auto", (250, 150), (50, 50)), ("auto-start-reverse", (250, 150), (50, 50))])
def test_auto_orientation_of_an_end_marker_follows_the_line_with_the_native_end(convert: Convert, orient: str, end, start) -> None:
    _, root = convert(line(*start, *end, 'marker-end="url(#m)"'), defs=marker(GREEN_TRIANGLE, orient=orient))
    (shape,) = shapes(root)
    assert outline(shape).tail["type"] == "triangle", "a native line end always follows the line"


@pytest.mark.xfail(strict=True, reason="D-candidate: a fixed orient (0, 90, ...) or none is ignored for a marker of the line's colour: the native end follows the line instead of keeping the angle")
@pytest.mark.parametrize("orient, angle", [("0", 0.0), ("90", math.pi / 2), ("-45", -math.pi / 4), ("", 0.0)], ids=["0", "90", "-45", "absent"])
def test_a_fixed_angle_is_kept(convert: Convert, orient: str, angle: float) -> None:
    extra = "" if orient else "x=\"\""
    attribute = f'orient="{orient}"' if orient else ""
    content = f'<marker id="m" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" {attribute} {extra}>{GREEN_TRIANGLE}</marker>'
    _, root = convert(line(50, 50, 250, 150, 'marker-end="url(#m)"'), defs=content)
    assert any_shape_has(root, expected_vertices(TRI, (250, 150), angle, 1.2))


@pytest.mark.xfail(strict=True, reason="D-candidate: marker-start with orient=auto becomes a native head end, which points away from the line; the SVG arrow points along the line, into it")
def test_marker_start_with_plain_auto_points_along_the_line(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-start="url(#m)"'), defs=marker(GREEN_TRIANGLE, orient="auto"))
    assert any_shape_has(root, expected_vertices(TRI, (50, 50), 0.0, 1.2))


def test_a_start_marker_of_another_colour_with_plain_auto_is_kept_pointing_into_the_line(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-start="url(#m)"'), defs=marker('<path d="M0 1L9 5L0 9z" fill="#000"/>', orient="auto"))
    assert any_shape_has(root, expected_vertices(TRI, (50, 50), 0.0, 1.2))


# --- markers.sizing ----------------------------------------------------------------------------------------

def test_without_a_viewbox_the_marker_is_clipped_to_the_default_3_by_3_units(convert: Convert) -> None:
    """No viewBox, markerWidth/Height 3 (default), markerUnits strokeWidth: 1 unit = 2 px; the clip keeps x <= 3 and y <= 3."""
    content = '<marker id="m" refX="0" refY="0" orient="auto"><path d="M0 1L9 5L0 9z" fill="#000"/></marker>'
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=content)
    clipped = [(0, 1), (3, 1 + 4 * 3 / 9), (3, 3), (0, 3)]
    assert any_shape_has(root, expected_vertices(clipped, (250, 50), 0.0, 2.0, ref=(0, 0)))


@pytest.mark.xfail(strict=True, reason="D-candidate: refX/refY are lost when the marker becomes a native end: the tip is always put on the line end, so refX=0 leaves the arrow 9 units short of where SVG draws it, refY=0 leaves it centred instead of 6 px off the line")
@pytest.mark.parametrize("ref", ["0 5", "8 0", "4 8"])
def test_the_reference_point_places_the_marker(convert: Convert, ref: str) -> None:
    ref_x, ref_y = (float(v) for v in ref.split())
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=marker('<path d="M0 1L9 5L0 9z" fill="#c00"/>', ref=ref))
    assert any_shape_has(root, expected_vertices(TRI, (250, 50), 0.0, 1.2, ref=(ref_x, ref_y)))


def test_preserve_aspect_ratio_none_stretches_a_marker_that_stays_a_shape(convert: Convert) -> None:
    """viewBox 10 x 10 into markerWidth 3 x markerHeight 6 (units of the 2 px line): 0.6 px per unit across x, 1.2 px along y."""
    content = ('<marker id="m" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="3" markerHeight="6" preserveAspectRatio="none" orient="auto">'
               '<path d="M0 1L9 5L0 9z" fill="#000"/></marker>')
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=content)
    stretched = [((x - 8) * 0.6, (y - 5) * 1.2) for x, y in TRI]
    assert any(has_vertices(shape, [(250 + x, 50 + y) for x, y in stretched], 0.05) for shape in shapes(root))


def test_the_same_marker_in_the_line_colour_becomes_a_native_end_of_the_nearest_sizes(convert: Convert) -> None:
    content = ('<marker id="m" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="3" markerHeight="6" preserveAspectRatio="none" orient="auto">'
               '<path d="M0 1L9 5L0 9z" fill="#c00"/></marker>')
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=content)
    assert outline(shapes(root)[0]).tail == {"type": "triangle", "w": "med", "len": "sm"}, "5.4 px long, 9.6 px wide at a 2.67 px unit"


# --- markers.on-curves -------------------------------------------------------------------------------------

@pytest.mark.parametrize("d", ["M50 150 C 50 50, 150 50, 250 50", "M50 50 C 150 50, 250 50, 250 150", "M50 50 Q 150 0, 250 100", "M50 100 A 100 100 0 0 1 250 100"])
def test_a_native_end_on_the_end_of_an_open_curve(convert: Convert, d: str) -> None:
    """The native end follows the curve's own end tangent, which is what orient=auto asks for."""
    _, root = convert(f'<path d="{d}" fill="none" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>', defs=marker(GREEN_TRIANGLE))
    (shape,) = shapes(root)
    assert outline(shape).tail["type"] == "triangle" and outline(shape).head is None


@pytest.mark.xfail(strict=True, reason="D-candidate: the end marker of a closed path or polygon is drawn at the first vertex turned 45 degrees the wrong way (and a native tail is added); SVG turns it along the bisector, -67.5 degrees here")
@pytest.mark.parametrize("shape", ['<polygon points="50,50 150,50 150,150"', '<path d="M50 50 L150 50 L150 150 Z"'], ids=["polygon", "closed path"])
def test_the_end_marker_of_a_closed_contour_is_at_its_start_along_the_bisector(convert: Convert, shape: str) -> None:
    angle = math.atan2(-math.sqrt(0.5), 1 - math.sqrt(0.5))
    _, root = convert(f'{shape} fill="none" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>', defs=marker('<path d="M0 1L9 5L0 9z" fill="#000"/>'))
    assert any_shape_has(root, expected_vertices(TRI, (50, 50), angle, 1.2))
    assert outline(shapes(root)[0]).tail is None


# --- markers.overflow --------------------------------------------------------------------------------------

def test_the_default_overflow_clips_the_marker_to_its_viewbox(convert: Convert) -> None:
    """Content reaching x=20 in a 10-unit viewBox is cut at x=10: the tip of the triangle is gone."""
    content = marker('<path d="M0 1L20 5L0 9z" fill="#000"/>')
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=content)
    assert any_shape_has(root, expected_vertices([(0, 1), (10, 3), (10, 7), (0, 9)], (250, 50), 0.0, 1.2))


def test_overflow_visible_shows_the_whole_marker_of_another_colour(convert: Convert) -> None:
    content = marker('<path d="M0 1L20 5L0 9z" fill="#000"/>', extra='overflow="visible"')
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=content)
    assert any_shape_has(root, expected_vertices([(0, 1), (20, 5), (0, 9)], (250, 50), 0.0, 1.2))


@pytest.mark.xfail(strict=True, reason="D-candidate: overflow=visible is ignored for a marker in the line's colour: it is replaced by a standard native head ending on the line end, 12 units short of where SVG puts the tip")
def test_overflow_visible_shows_the_whole_marker_in_the_line_colour(convert: Convert) -> None:
    content = marker('<path d="M0 1L20 5L0 9z" fill="#c00"/>', extra='overflow="visible"')
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=content)
    assert any_shape_has(root, expected_vertices([(0, 1), (20, 5), (0, 9)], (250, 50), 0.0, 1.2))


# --- defects beside rows kept supported / approximate -------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="D-candidate: a reference to a marker that does not exist still draws a native arrow (default triangle); the SVG draws none")
def test_a_missing_marker_draws_nothing(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#missing)"'))
    (shape,) = shapes(root)
    assert outline(shape).tail is None and outline(shape).head is None


def test_a_marker_reference_with_a_trailing_keyword_draws_nothing(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#nope) none"'))
    assert outline(shapes(root)[0]).tail is None


@pytest.mark.xfail(strict=True, reason="D-candidate: display:none on the content of a marker is ignored (the arrow is drawn); Chromium draws nothing")
def test_marker_content_with_display_none_draws_nothing(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=marker('<path d="M0 1L9 5L0 9z" fill="#c00" display="none"/>'))
    assert outline(shapes(root)[0]).tail is None


@pytest.mark.xfail(strict=True, reason="D-candidate: the fill-opacity of marker content is lost: a half transparent arrow in the line's colour becomes an opaque native head")
def test_a_translucent_arrow_is_not_an_opaque_native_head(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"'), defs=marker('<path d="M0 1L9 5L0 9z" fill="#c00" fill-opacity="0.5"/>'))
    found = shapes(root)
    assert outline(found[0]).tail is None and len(found) == 2 and solid(found[1])[1] == pytest.approx(0.5)


@pytest.mark.xfail(strict=True, reason="D-candidate: the marker of a line reached through <use> is lost (no arrow)")
def test_a_marker_on_a_line_drawn_through_use(convert: Convert) -> None:
    body = '<use href="#l" x="50" y="60"/>'
    defs = marker(GREEN_TRIANGLE) + '<line id="l" x1="0" y1="0" x2="200" y2="0" stroke="#c00" stroke-width="2" marker-end="url(#m)"/>'
    _, root = convert(body, defs=defs)
    assert outline(shapes(root)[0]).tail is not None


@pytest.mark.xfail(strict=True, reason="D-candidate: a marker longer than 12 line widths (21.6 px on a 1.5 px line) is neither a native end nor a clean shape: the native tail is kept and a second, reversed arrow outline is drawn")
def test_an_oversized_marker_gives_exactly_one_arrow(convert: Convert) -> None:
    _, root = convert(line(50, 50, 250, 50, 'marker-end="url(#m)"', width=1.5), defs=marker(GREEN_TRIANGLE, size=16))
    found = shapes(root)
    native = outline(found[0]).tail is not None
    drawn = len(found) - 1
    assert (native and drawn == 0) or (not native and drawn == 1 and any_shape_has(root, expected_vertices(TRI, (250, 50), 0.0, 1.6 * 1.5)))
