"""Fill rows still pending: what works today (plain tests) and what does not (strict xfail, "D-candidate").

Rows: fill.color-syntax, fill.currentcolor, fill.rule, fill.group-opacity, fill.gradient-userspace, fill.radial-gradient,
fill.gradient-stops, fill.gradient-spread, fill.gradient-transform, fill.paint-fallback, fill.context-paint.
When a defect is fixed its xfail turns into a failure (strict); move the row's tests to ``tests/features`` and list them in the row.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import A, Converted, shapes
from features.paintkit import (
    Gradient,
    disagreement,
    fill_kind,
    gradient,
    grid,
    outline,
    render,
    solid,
)

Convert = Callable[..., Converted]
BOX = 'x="10" y="10" width="100" height="50"'
RED_BLUE = '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'
WIDE = (10, 10, 200, 100)


def lg(attributes: str = "", stops: str = RED_BLUE, ident: str = "g") -> str:
    return f'<linearGradient id="{ident}" {attributes}>{stops}</linearGradient>'


def rg(attributes: str = "", stops: str = RED_BLUE) -> str:
    return f'<radialGradient id="g" {attributes}>{stops}</radialGradient>'


WIDE_RECT = '<rect x="10" y="10" width="200" height="100" fill="url(#g)"/>'


def only_gradient(convert: Convert, defs: str, body: str = WIDE_RECT) -> Gradient:
    _, root = convert(body, defs=defs)
    return gradient(shapes(root)[0])


# --- fill.color-syntax -------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, rgb", [("hsl(240 100% 50%)", (0, 0, 255)), ("hsla(120, 100%, 25%, 1)", (0, 128, 0)), ("oklch(0.6 0.2 30)", (0xDE, 0x3E, 0x2D))])
def test_hsl_and_oklch_are_converted(convert: Convert, value: str, rgb) -> None:
    _, root = convert(f'<rect {BOX} fill="{value}"/>')
    assert solid(shapes(root)[0]) == (rgb, 1.0)


@pytest.mark.xfail(strict=True, reason="D-candidate: the alpha of #rgba, #rrggbbaa, rgba(), rgb(/ a), hsla() is dropped (colour painted opaque)")
@pytest.mark.parametrize("value, alpha", [("#f008", 0x88 / 255), ("#ff000080", 0x80 / 255), ("rgba(255,0,0,0.5)", 0.5), ("rgba(255,0,0,50%)", 0.5),
                                          ("rgb(255 0 0 / 50%)", 0.5), ("hsla(0,100%,50%,0.25)", 0.25)])
def test_the_alpha_of_a_colour_is_kept(convert: Convert, value: str, alpha: float) -> None:
    """Chromium paints (255,127,127) over white for the 0.5 forms."""
    _, root = convert(f'<rect {BOX} fill="{value}"/>')
    assert solid(shapes(root)[0])[1] == pytest.approx(alpha, abs=0.005)


@pytest.mark.xfail(strict=True, reason="D-candidate: fill=\"transparent\" is painted opaque black")
def test_transparent_paints_nothing(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="transparent"/>')
    (shape,) = shapes(root)
    assert fill_kind(shape) == "none" or (fill_kind(shape) == "solid" and solid(shape)[1] == 0.0)


@pytest.mark.xfail(strict=True, reason="D-candidate: hwb(), lab(), color(srgb ...) are not read; the shape turns black")
@pytest.mark.parametrize("value, rgb", [("hwb(0 0% 0%)", (255, 0, 0)), ("lab(50% 40 59)", (191, 87, 2)), ("color(srgb 1 0 0)", (255, 0, 0))])
def test_css_color_4_functions(convert: Convert, value: str, rgb) -> None:
    """Expected values are what Chromium paints."""
    _, root = convert(f'<rect {BOX} fill="{value}"/>')
    got, _ = solid(shapes(root)[0])
    assert max(abs(a - b) for a, b in zip(got, rgb, strict=True)) <= 2


# --- fill.currentcolor -------------------------------------------------------------------------------------

@pytest.mark.parametrize("body, rgb", [
    (f'<g color="#0a0"><rect {BOX} fill="currentColor"/></g>', (0, 170, 0)),
    (f'<g color="#0a0"><rect {BOX} fill="currentcolor"/></g>', (0, 170, 0)),
    (f'<g color="#0a0"><rect {BOX} style="fill:currentColor"/></g>', (0, 170, 0)),
    (f'<rect {BOX} fill="currentColor" color="rgb(0,0,255)"/>', (0, 0, 255)),
    (f'<style>.a{{color:#00f;fill:currentColor}}</style><rect class="a" {BOX}/>', (0, 0, 255)),
    (f'<g color="#0a0"><rect {BOX} fill="currentColor" color="#00f"/></g>', (0, 0, 255)),
    (f'<rect {BOX} fill="currentColor"/>', (0, 0, 0)),
])
def test_current_color_resolves_to_the_color_property(convert: Convert, body: str, rgb) -> None:
    _, root = convert(body)
    assert solid(shapes(root)[0])[0] == rgb


@pytest.mark.xfail(strict=True, reason="D-candidate: fill=currentColor set on a group is resolved with the group's color; Chromium keeps the keyword and uses each child's own color")
def test_the_keyword_is_inherited_not_its_value(convert: Convert) -> None:
    _, root = convert(f'<g color="#0a0" fill="currentColor"><rect {BOX} color="#00f"/></g>')
    assert solid(shapes(root)[0])[0] == (0, 0, 255)


# --- fill.rule ---------------------------------------------------------------------------------------------

def subpaths(shape) -> int:
    return len(shape.findall(f".//{A}path/{A}moveTo"))


@pytest.mark.parametrize("attributes, count", [('fill-rule="evenodd"', 2), ('style="fill-rule:evenodd"', 2)])
def test_even_odd_keeps_the_nested_contours_as_subpaths_of_one_path(convert: Convert, attributes: str, count: int) -> None:
    """DrawingML fills a path with several contours even-odd, which is exactly fill-rule evenodd."""
    _, root = convert(f'<path d="M10 10 H110 V110 H10 Z M30 30 H90 V90 H30 Z" fill="#f00" {attributes}/>')
    (shape,) = shapes(root)
    assert subpaths(shape) == count and len(shape.findall(f".//{A}path")) == 1


def test_a_hole_wound_the_other_way_is_a_hole_under_nonzero(convert: Convert) -> None:
    _, root = convert('<path d="M10 10 H110 V110 H10 Z M30 30 V90 H90 V30 Z" fill="#f00"/>')
    (shape,) = shapes(root)
    assert subpaths(shape) == 2


@pytest.mark.xfail(strict=True, reason="D-candidate: nonzero fill of a contour wound the same way inside another, or of a self-crossing contour, is drawn even-odd (a hole) with no warning; Chromium fills it")
@pytest.mark.parametrize("d, kind", [("M10 10 H110 V110 H10 Z M30 30 H90 V90 H30 Z", "nested same winding"),
                                     ("M50 10 L90 140 L10 60 L90 60 L10 140 Z", "pentagram")], ids=["nested", "pentagram"])
def test_nonzero_is_not_silently_turned_into_even_odd(convert: Convert, d: str, kind: str) -> None:
    """The inner contour must stay filled (merged away or split into separate shapes) or the document must be reported under fill.rule."""
    result, root = convert(f'<path d="{d}" fill="#f00"/>')
    found = shapes(root)
    assert len(found) > 1 or "fill.rule" in result.stats["unsupported"] or (kind == "nested same winding" and subpaths(found[0]) == 1)


# --- fill.group-opacity ------------------------------------------------------------------------------------

def alphas(root):
    return [(solid(shape)[1], outline(shape).alpha) for shape in shapes(root)]


def test_opacity_on_a_shape_scales_fill_and_outline_and_multiplies_with_the_other_opacities(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="#f00" stroke="#00f" stroke-width="4" opacity="0.5"/>'
                      f'<rect x="10" y="100" width="50" height="50" fill="#f00" fill-opacity="0.5" stroke="#00f" stroke-width="4" stroke-opacity="0.4" opacity="0.5"/>')
    assert alphas(root) == [pytest.approx((0.5, 0.5)), pytest.approx((0.25, 0.2))]


def test_group_opacity_is_applied_to_every_child_of_a_flat_group(convert: Convert) -> None:
    body = ('<g opacity="0.5"><rect x="10" y="10" width="50" height="50" fill="#f00"/>'
            '<rect x="80" y="10" width="50" height="50" fill="#f00" opacity="0.5"/>'
            '<rect x="150" y="10" width="50" height="50" fill="#f00" fill-opacity="0.8"/></g><g opacity="0"><rect x="10" y="100" width="50" height="50"/></g>')
    _, root = convert(body)
    assert [a for a, _ in alphas(root)] == pytest.approx([0.5, 0.25, 0.4, 0.0])


def test_overlapping_children_of_a_group_are_blended_one_by_one_with_a_bounded_error(convert: Convert, browser, tmp_path: Path) -> None:
    """SVG composites the group as one picture; here each child has its own alpha, so only the overlap differs (<= 64/255 at 0.5)."""
    body = ('<g opacity="0.5"><rect x="10" y="10" width="100" height="50" fill="#f00"/>'
            '<rect x="60" y="30" width="100" height="50" fill="#00f"/></g>')
    _, root = convert(body)
    red, blue = shapes(root)
    reference = render(browser, body, tmp_path)

    def native(point) -> tuple:
        pixel = (255, 255, 255)
        for shape, (x0, y0, x1, y1) in ((red, (10, 10, 110, 60)), (blue, (60, 30, 160, 80))):
            if x0 <= point[0] < x1 and y0 <= point[1] < y1:
                rgb, alpha = solid(shape)
                pixel = tuple(round(c * alpha + p * (1 - alpha)) for c, p in zip(rgb, pixel, strict=True))
        return pixel

    error = {name: max(abs(a - b) for a, b in zip(native(p), reference.getpixel(p), strict=True)) for name, p in
             (("overlap", (80, 45)), ("red", (30, 20)), ("blue", (140, 70)))}
    assert error["red"] <= 2 and error["blue"] <= 2 and 60 <= error["overlap"] <= 66


@pytest.mark.xfail(strict=True, reason="D-candidate: the opacity of a group is lost when the group contains another <g> (its shapes are painted opaque or at the inner opacity only)")
@pytest.mark.parametrize("body, expected", [
    ('<g opacity="0.5"><rect x="10" y="10" width="50" height="50" fill="#f00"/><g><rect x="80" y="10" width="50" height="50" fill="#f00"/></g></g>', [0.5, 0.5]),
    ('<g opacity="0.5"><g opacity="0.5"><rect x="10" y="10" width="50" height="50" fill="#f00"/></g></g>', [0.25]),
    ('<g opacity="0.5"><g transform="translate(5,5)"><rect x="10" y="10" width="50" height="50" fill="#f00"/></g></g>', [0.5]),
])
def test_group_opacity_survives_a_nested_group(convert: Convert, body: str, expected) -> None:
    _, root = convert(body)
    assert [a for a, _ in alphas(root)] == pytest.approx(expected)


# --- fill.gradient-userspace -------------------------------------------------------------------------------

@pytest.mark.parametrize("vector, angle", [('x1="10" y1="10" x2="210" y2="10"', 0), ('x1="10" y1="10" x2="10" y2="110"', 90), ('x1="210" y1="10" x2="10" y2="10"', 180)])
def test_a_user_space_vector_spanning_the_box_gives_the_box_gradient(convert: Convert, browser, tmp_path: Path, vector: str, angle: int) -> None:
    defs = lg(f'gradientUnits="userSpaceOnUse" {vector}')
    grad = only_gradient(convert, defs)
    assert grad.angle == pytest.approx(angle)
    assert disagreement(grad, WIDE, render(browser, WIDE_RECT, tmp_path, defs), grid(*WIDE)) <= 6


@pytest.mark.xfail(strict=True, reason="D-candidate: a user-space vector shorter than the shape is stretched over the whole shape instead of padding the end colours")
@pytest.mark.parametrize("vector", ['x1="10" y1="10" x2="110" y2="10"', 'x1="60" y1="10" x2="160" y2="10"', 'x1="10" y1="40" x2="10" y2="80"'])
def test_a_user_space_vector_shorter_than_the_shape_pads_the_ends(convert: Convert, browser, tmp_path: Path, vector: str) -> None:
    defs = lg(f'gradientUnits="userSpaceOnUse" {vector}')
    grad = only_gradient(convert, defs)
    assert disagreement(grad, WIDE, render(browser, WIDE_RECT, tmp_path, defs), grid(*WIDE)) <= 8


# --- fill.radial-gradient ----------------------------------------------------------------------------------

def test_a_radial_gradient_is_a_circle_path_with_its_stops(convert: Convert) -> None:
    grad = only_gradient(convert, rg('cx="0.5" cy="0.5" r="0.5"'))
    assert grad.path == "circle" and [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]


@pytest.mark.xfail(strict=True, reason="D-candidate: cx/cy/r are written as an inset rectangle (circle's bounding box) instead of the focus point (cx, cy); off-centre gradients start at the wrong place")
@pytest.mark.parametrize("attributes, focus", [('cx="40%" cy="35%" r="65%"', (0.4, 0.35, 0.6, 0.65)), ('cx="0.2" cy="0.2" r="0.5"', (0.2, 0.2, 0.8, 0.8)),
                                               ('cx="0.5" cy="0.5" r="0.5"', (0.5, 0.5, 0.5, 0.5))])
def test_the_radial_centre_is_the_focus_point(convert: Convert, attributes: str, focus) -> None:
    """DrawingML: a path gradient starts at the fillToRect, a point when l+r and t+b leave no room (50000 each = the centre)."""
    assert only_gradient(convert, rg(attributes)).focus == pytest.approx(focus, abs=0.005)


@pytest.mark.xfail(strict=True, reason="D-candidate: r=\"0\" paints a gradient; SVG paints the last stop colour everywhere")
def test_a_zero_radius_paints_the_last_stop(convert: Convert) -> None:
    grad = only_gradient(convert, rg('r="0"'))
    assert {s.rgb for s in grad.stops} == {(0, 0, 255)}


# --- fill.gradient-stops -----------------------------------------------------------------------------------

@pytest.mark.parametrize("stops, expected", [
    ('<stop offset="-1" stop-color="red"/><stop offset="2" stop-color="blue"/>', [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]),
    ('<stop offset="25%" stop-color="red"/><stop offset="0.75" stop-color="blue"/>', [(0.25, (255, 0, 0)), (0.75, (0, 0, 255))]),
    ('<stop stop-color="red"/><stop offset="1" stop-color="blue"/>', [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]),
    ('<stop offset="0.5" stop-color="red"/><stop offset="0.5" stop-color="blue"/>', [(0.5, (255, 0, 0)), (0.5, (0, 0, 255))]),
    ('<stop offset="0" style="stop-color:#f00"/><stop offset="1" style="stop-color:rgb(0,0,255)"/>', [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]),
])
def test_stop_offsets_and_colours(convert: Convert, stops: str, expected) -> None:
    assert [(s.pos, s.rgb) for s in only_gradient(convert, lg("", stops)).stops] == expected


def test_stop_opacity_from_attribute_style_and_class(convert: Convert) -> None:
    defs = ('<style>.s{stop-color:#ff0;stop-opacity:0.25}</style><linearGradient id="g"><stop offset="0" stop-color="#f00" stop-opacity="0.5"/>'
            '<stop offset="0.5" style="stop-color:#0f0;stop-opacity:.75"/><stop offset="1" class="s"/></linearGradient>')
    stops = only_gradient(convert, defs).stops
    assert [(s.rgb, s.alpha) for s in stops] == [((255, 0, 0), 0.5), ((0, 255, 0), 0.75), ((255, 255, 0), 0.25)]


@pytest.mark.xfail(strict=True, reason="D-candidate: stops are sorted by offset; SVG raises an out-of-order offset to the previous one (0, .5, .3, 1 -> 0, .5, .5, 1)")
def test_an_offset_below_its_predecessor_is_raised_to_it(convert: Convert) -> None:
    stops = ('<stop offset="0" stop-color="red"/><stop offset="0.5" stop-color="green"/><stop offset="0.3" stop-color="blue"/>'
             '<stop offset="1" stop-color="#fff"/>')
    got = [(s.pos, s.rgb) for s in only_gradient(convert, lg("", stops)).stops]
    assert got == [(0.0, (255, 0, 0)), (0.5, (0, 128, 0)), (0.5, (0, 0, 255)), (1.0, (255, 255, 255))]


@pytest.mark.xfail(strict=True, reason="D-candidate: a gradient without stops paints a theme colour (schemeClr phClr); SVG paints nothing")
def test_a_gradient_without_stops_paints_nothing(convert: Convert) -> None:
    _, root = convert(WIDE_RECT, defs=lg("", ""))
    assert fill_kind(shapes(root)[0]) == "none"


@pytest.mark.xfail(strict=True, reason="D-candidate: stop-color=currentColor ignores the color of the gradient (black); Chromium uses it")
def test_a_stop_colour_of_current_color_uses_the_color_property(convert: Convert) -> None:
    defs = '<linearGradient id="g" color="#0a0"><stop offset="0" stop-color="currentColor"/><stop offset="1" stop-color="#00f"/></linearGradient>'
    assert only_gradient(convert, defs).stops[0].rgb == (0, 170, 0)


@pytest.mark.xfail(strict=True, reason="D-candidate: a zero-length vector (x1=x2, y1=y2) paints a gradient; SVG paints the last stop colour")
def test_a_zero_length_vector_paints_the_last_stop(convert: Convert) -> None:
    grad = only_gradient(convert, lg('x1="0.5" x2="0.5"'))
    assert {s.rgb for s in grad.stops} == {(0, 0, 255)}


# --- fill.gradient-spread ----------------------------------------------------------------------------------

def test_spread_has_no_effect_when_the_vector_spans_the_box(convert: Convert, browser, tmp_path: Path) -> None:
    for spread in ("pad", "reflect", "repeat"):
        defs = lg(f'spreadMethod="{spread}"')
        grad = only_gradient(convert, defs)
        assert disagreement(grad, WIDE, render(browser, WIDE_RECT, tmp_path, defs), grid(*WIDE)) <= 6, spread


@pytest.mark.xfail(strict=True, reason="D-candidate: reflect/repeat are ignored; a short vector's gradient is stretched over the shape (DrawingML can tile with tileRect/flip or repeat the stops)")
@pytest.mark.parametrize("spread", ["reflect", "repeat"])
def test_a_short_vector_reflects_or_repeats(convert: Convert, browser, tmp_path: Path, spread: str) -> None:
    defs = lg(f'gradientUnits="userSpaceOnUse" x1="10" y1="10" x2="60" y2="10" spreadMethod="{spread}"')
    grad = only_gradient(convert, defs)
    assert disagreement(grad, WIDE, render(browser, WIDE_RECT, tmp_path, defs), grid(*WIDE)) <= 8


# --- fill.gradient-transform -------------------------------------------------------------------------------

def test_an_identity_or_absent_transform_changes_nothing(convert: Convert) -> None:
    assert only_gradient(convert, lg('gradientTransform="translate(0,0)"')).angle == pytest.approx(0)


@pytest.mark.xfail(strict=True, reason="D-candidate: gradientTransform is ignored (rotate(90) leaves the horizontal gradient horizontal)")
@pytest.mark.parametrize("transform", ["rotate(90 0.5 0.5)", "rotate(45 0.5 0.5)", "translate(0.5,0)", "scale(0.5 1)"])
def test_the_gradient_transform_moves_the_gradient(convert: Convert, browser, tmp_path: Path, transform: str) -> None:
    box = (10, 10, 100, 100)
    body = '<rect x="10" y="10" width="100" height="100" fill="url(#g)"/>'
    defs = lg(f'x1="0" y1="0" x2="1" y2="0" gradientTransform="{transform}"')
    _, root = convert(body, defs=defs)
    assert disagreement(gradient(shapes(root)[0]), box, render(browser, body, tmp_path, defs), grid(*box)) <= 10


# --- fill.paint-fallback -----------------------------------------------------------------------------------

def test_a_fallback_after_an_existing_server_is_not_used(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="url(#g) #0f0"/>', defs=lg())
    assert fill_kind(shapes(root)[0]) == "gradient"


@pytest.mark.parametrize("fill", ["url(#missing)", "url(#missing) none"])
def test_a_missing_server_without_a_usable_fallback_paints_nothing(convert: Convert, fill: str) -> None:
    _, root = convert(f'<rect {BOX} fill="{fill}"/>')
    assert fill_kind(shapes(root)[0]) == "none"


@pytest.mark.xfail(strict=True, reason="D-candidate: the fallback colour of a missing paint server is ignored (shape drawn without fill); Chromium paints the fallback")
@pytest.mark.parametrize("fill, rgb", [("url(#missing) #0f0", (0, 255, 0)), ("url(#missing) red", (255, 0, 0)), ("url('#missing') rgb(0,0,255)", (0, 0, 255))])
def test_a_missing_server_with_a_fallback_paints_the_fallback(convert: Convert, fill: str, rgb) -> None:
    _, root = convert(f'<rect {BOX} fill="{fill}"/>')
    assert solid(shapes(root)[0])[0] == rgb


# --- fill.context-paint ------------------------------------------------------------------------------------

def _marker_line(content: str, line_attributes: str) -> tuple:
    marker = f'<marker id="m" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">{content}</marker>'
    return f'<path d="M50 50 L250 50" {line_attributes} marker-end="url(#m)"/>', marker


def test_context_stroke_and_context_fill_in_a_marker_take_the_paint_of_the_line(convert: Convert) -> None:
    body, defs = _marker_line('<path d="M0 1L9 5L0 9z" fill="context-stroke"/>', 'fill="none" stroke="#c00" stroke-width="2"')
    _, root = convert(body, defs=defs)
    (shape,) = shapes(root)
    assert outline(shape).tail["type"] == "triangle" and outline(shape).colour == (204, 0, 0)
    body, defs = _marker_line('<path d="M0 1L9 5L0 9z" fill="context-fill"/>', 'fill="#0a0" stroke="#c00" stroke-width="2"')
    _, root = convert(body, defs=defs)
    head = shapes(root)[1]
    assert solid(head)[0] == (0, 170, 0)


@pytest.mark.xfail(strict=True, reason="D-candidate: stroke=\"context-stroke\" inside a marker is painted black; Chromium uses the line's stroke colour")
def test_a_context_stroke_outline_of_a_marker_shape(convert: Convert) -> None:
    body, defs = _marker_line('<path d="M0 1L9 5L0 9z" fill="#0a0" stroke="context-stroke"/>', 'fill="none" stroke="#c00" stroke-width="2"')
    _, root = convert(body, defs=defs)
    assert outline(shapes(root)[1]).colour == (204, 0, 0)


@pytest.mark.xfail(strict=True, reason="D-candidate: context-fill on a shape that is no marker is painted black; Chromium paints nothing")
def test_context_fill_outside_a_marker_is_none(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="context-fill"/>')
    assert fill_kind(shapes(root)[0]) == "none"

