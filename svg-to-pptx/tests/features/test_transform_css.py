"""Rows transform.css-transform and transform.origin, the grammar of the transform attribute, and elliptical corners under scale.

Every expectation was taken from headless Chromium: the CSS ``transform`` property (and ``translate``/``rotate``/``scale``)
outranks the attribute, an invalid declaration is dropped, the ``transform`` attribute rejects units altogether (the
element is then drawn untransformed), ``transform-origin`` works as an attribute and in CSS, ``transform-box`` only in CSS.
"""
from __future__ import annotations

import math
from typing import Callable

import pytest

from conftest import Converted, shapes
from features.shapegeom import commands, frame_px, max_deviation, only, polyline, preset, rounded_rect_points
from features.transform_math import IDENTITY, Matrix, apply, assert_outline, compose, rect_corners, rotate, scale, skew_x, skew_y, translate

Convert = Callable[..., Converted]
BODY = 'x="20" y="10" width="100" height="40" fill="#ff0000"'

CSS_CASES = {
    "translate": ("translate(30px, 40px)", translate(30, 40)),
    "translate-one-argument": ("translate(30px)", translate(30, 0)),
    "translateX-translateY": ("translateX(30px) translateY(40px)", translate(30, 40)),
    "translate-units": ("translate(1cm, 0.5in)", translate(96 / 2.54, 48)),
    "translate-em": ("translate(1em, 0)", translate(16, 0)),
    "translate-percent": ("translate(10%, 20%)", translate(40, 60)),   # of the 400 x 300 viewport
    "rotate-deg": ("rotate(30deg)", rotate(30)),
    "rotate-negative": ("rotate(-30deg)", rotate(-30)),
    "rotate-rad": ("rotate(1rad)", rotate(math.degrees(1))),
    "rotate-turn": ("rotate(0.05turn)", rotate(18)),
    "rotate-grad": ("rotate(100grad)", rotate(90)),
    "rotate-bare-zero": ("rotate(0)", IDENTITY),
    "scale": ("scale(0.5)", scale(0.5)),
    "scale-two": ("scale(2, 0.5)", scale(2, 0.5)),
    "scaleX": ("scaleX(0.5)", scale(0.5, 1)),
    "scaleY": ("scaleY(0.5)", scale(1, 0.5)),
    "skewX": ("skewX(30deg)", skew_x(30)),
    "skewY": ("skewY(10deg)", skew_y(10)),
    "skew": ("skew(30deg, 10deg)", (1, math.tan(math.radians(10)), math.tan(math.radians(30)), 1, 0, 0)),  # skew(ax, ay): matrix(1 tan(ay) tan(ax) 1)
    "list": ("translate(10px, 20px) scale(2)", compose(translate(10, 20), scale(2))),
    "matrix": ("matrix(1.2, 0.3, -0.4, 0.9, 15, -7)", (1.2, 0.3, -0.4, 0.9, 15, -7)),
    "upper-case": ("TRANSLATE(10px,0)", translate(10, 0)),
    "none": ("none", IDENTITY),
}


def corners_of(matrix: Matrix) -> list:
    return apply(matrix, rect_corners())


@pytest.mark.parametrize("name", sorted(CSS_CASES))
def test_css_transform_in_the_style_attribute(convert: Convert, name: str) -> None:
    text, matrix = CSS_CASES[name]
    _, root = convert(f'<rect {BODY} style="transform:{text}"/>')
    assert_outline(only(root), corners_of(matrix))


@pytest.mark.parametrize("name", ["translate", "rotate-deg", "scale-two", "matrix"])
def test_css_transform_from_a_style_sheet(convert: Convert, name: str) -> None:
    text, matrix = CSS_CASES[name]
    _, root = convert(f'<style>rect.t{{transform:{text}}}</style><rect class="t" {BODY}/>')
    assert_outline(only(root), corners_of(matrix))


def test_css_transform_on_a_group_and_inside_a_nested_group(convert: Convert) -> None:
    _, root = convert(f'<g style="transform:translate(30px,40px)"><g transform="scale(0.5)"><rect {BODY}/></g></g>')
    assert_outline(only(root), corners_of(compose(translate(30, 40), scale(0.5))))


def test_css_transform_outranks_the_attribute_and_none_cancels_it(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} transform="translate(50,50)" style="transform:translate(10px,10px)"/>')
    assert_outline(only(root), corners_of(translate(10, 10)))
    _, root = convert(f'<rect {BODY} transform="translate(50,50)" style="transform:none"/>')
    assert_outline(only(root), corners_of(IDENTITY))


@pytest.mark.parametrize("value", ["rotate(30)", "translate(10px,10)", "translate(10px),scale(.5)", "matrix(1,0,0,1,10)",
                                   "matrix(1,0,0,1,10px,0)", "scale(0.5) none", "bogus(1)"])
def test_an_invalid_css_transform_is_dropped_and_the_attribute_stays(convert: Convert, value: str) -> None:
    """Bare numbers are not CSS lengths or angles; the browser ignores the declaration."""
    _, root = convert(f'<rect {BODY} transform="translate(10,10)" style="transform:{value}"/>')
    assert_outline(only(root), corners_of(translate(10, 10)))


@pytest.mark.parametrize("style, matrix", [
    ("translate:30px 40px", translate(30, 40)),
    ("rotate:30deg", rotate(30)),
    ("scale:0.5", scale(0.5)),
    ("scale:50% 25%", scale(0.5, 0.25)),
    ("translate:10px 10px;transform:translate(10px,10px) scale(.5)", compose(translate(10, 10), translate(10, 10), scale(0.5))),
    ("translate:10px 0;rotate:90deg;scale:0.5", compose(translate(10, 0), rotate(90), scale(0.5))),   # order: translate, rotate, scale
])
def test_individual_transform_properties(convert: Convert, style: str, matrix: Matrix) -> None:
    _, root = convert(f'<rect {BODY} style="{style}"/>')
    assert_outline(only(root), corners_of(matrix))


def test_individual_properties_apply_before_the_transform_attribute(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} transform="scale(2)" style="translate:10px 5px"/>')
    assert_outline(only(root), corners_of(compose(translate(10, 5), scale(2))))


def test_a_css_transform_is_counted_and_leaves_no_style(convert: Convert) -> None:
    result, _ = convert(f'<rect {BODY} style="transform:rotate(30deg)"/>')
    assert result.stats["transforms_rewritten"] == 1
    result, _ = convert(f'<rect {BODY} transform="rotate(30)"/>')
    assert result.stats["transforms_rewritten"] == 0   # a valid attribute reaches svg2ooxml as written


# --- the transform attribute has no units (transform.rotate / transform.skewX grammar) ------------

@pytest.mark.parametrize("text", ["rotate(30deg)", "skewX(30deg)", "rotate(1rad)", "rotate(0.25turn)", "rotate(100grad)",
                                  "translate(10px,20px)", "translate(10%,0)", "rotate(30) skewX(30deg)", "Rotate(30)", "rotate(30 10)"])
def test_the_transform_attribute_rejects_css_units_and_the_element_is_drawn_untransformed(convert: Convert, text: str) -> None:
    """SVG 1.1 section 7.4 has numbers only; Chromium drops the whole attribute for anything else (svg2ooxml read the angle as degrees)."""
    _, root = convert(f'<rect {BODY} transform="{text}"/>')
    assert_outline(only(root), corners_of(IDENTITY))


@pytest.mark.parametrize("text, matrix", [("rotate(30)", rotate(30)), ("skewX(30)", skew_x(30)), ("translate(10-20)", translate(10, -20)),
                                          ("translate (10,20) , scale(2)", compose(translate(10, 20), scale(2)))])
def test_the_transform_attribute_grammar(convert: Convert, text: str, matrix: Matrix) -> None:
    _, root = convert(f'<rect {BODY} transform="{text}"/>')
    assert_outline(only(root), corners_of(matrix))


# --- transform.origin ---------------------------------------------------------------------------

@pytest.mark.parametrize("carrier", ['style="transform-origin:70px 30px"', 'transform-origin="70px 30px"', 'transform-origin="70 30"'])
def test_transform_origin_shifts_the_centre_of_a_transform_attribute(convert: Convert, carrier: str) -> None:
    _, root = convert(f'<rect {BODY} transform="rotate(90)" {carrier}/>')
    assert_outline(only(root), corners_of(rotate(90, 70, 30)))


def test_css_transform_about_an_origin(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} style="transform:rotate(90deg);transform-origin:70px 30px"/>')
    assert_outline(only(root), corners_of(rotate(90, 70, 30)))


def test_css_origin_outranks_the_attribute_and_a_group_origin_is_not_inherited(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} transform="rotate(90)" transform-origin="0 0" style="transform-origin:70px 30px"/>')
    assert_outline(only(root), corners_of(rotate(90, 70, 30)))
    _, root = convert(f'<g style="transform-origin:70px 30px"><rect {BODY} transform="translate(5,5)"/></g>')
    assert_outline(only(root), corners_of(translate(5, 5)))


def test_an_origin_without_a_transform_does_nothing(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} transform-origin="70 30"/>')
    assert_outline(only(root), corners_of(IDENTITY))


@pytest.mark.parametrize("origin, point", [
    ("50% 50%", (200, 150)),              # the default box is the viewport (view-box), 400 x 300
    ("center", (200, 150)),
    ("right bottom", (400, 300)),
    ("bottom right", (400, 300)),
    ("left", (0, 150)),
    ("25% 10px", (100, 10)),
    ("1em 2em", (16, 32)),
    ("70px 30px 0", (70, 30)),            # the z value does not matter in 2D
])
def test_transform_origin_values_in_the_default_box(convert: Convert, origin: str, point: tuple) -> None:
    _, root = convert(f'<rect {BODY} transform="rotate(30)" style="transform-origin:{origin}"/>')
    assert_outline(only(root), corners_of(rotate(30, *point)))


@pytest.mark.parametrize("box, origin, point", [
    ("fill-box", "center", (70, 30)),
    ("fill-box", "0 0", (20, 10)),
    ("fill-box", "right bottom", (120, 50)),
    ("fill-box", "bottom", (70, 50)),
    ("fill-box", "10px", (30, 30)),
    ("content-box", "center", (70, 30)),
    ("view-box", "center", (200, 150)),
])
def test_transform_box_of_a_rect(convert: Convert, box: str, origin: str, point: tuple) -> None:
    _, root = convert(f'<rect {BODY} transform="rotate(90)" style="transform-box:{box};transform-origin:{origin}"/>')
    assert_outline(only(root), corners_of(rotate(90, *point)))


def test_stroke_box_includes_half_the_stroke_width(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} stroke="blue" stroke-width="10" transform="rotate(90)" style="transform-box:stroke-box;transform-origin:left top"/>')
    assert_outline(only(root), corners_of(rotate(90, 15, 5)))


def test_transform_box_of_other_shapes(convert: Convert) -> None:
    _, root = convert('<polygon points="20,10 120,10 60,50" fill="red" transform="rotate(90)" style="transform-box:fill-box;transform-origin:25% 75%"/>')
    assert_outline(only(root), apply(rotate(90, 45, 40), [(20, 10), (120, 10), (60, 50)]))
    # the origin decides where the circle ends up: rotating 90 degrees about the box corner (70, 70) moves its centre from (100, 100) to (40, 100)
    _, root = convert('<circle cx="100" cy="100" r="30" fill="red" transform="rotate(90)" style="transform-box:fill-box;transform-origin:0 0"/>')
    assert frame_px(only(root)) == pytest.approx((10, 70, 60, 60), abs=0.2)
    _, root = convert('<path d="M20 100 L100 100 L60 60 Z" fill="red" transform="rotate(180)" style="transform-box:fill-box;transform-origin:center"/>')
    assert_outline(only(root), apply(rotate(180, 60, 80), [(20, 100), (100, 100), (60, 60)]))


def test_transform_box_percent_translate_refers_to_the_box(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} style="transform-box:fill-box;transform:translate(50%,0)"/>')
    assert_outline(only(root), corners_of(translate(50, 0)))


# --- transform.scale: rounded corners ------------------------------------------------------------

def test_non_uniform_scale_of_a_rounded_rect_makes_elliptical_corners(convert: Convert) -> None:
    """``scale(2 1)`` turns the 10 px corners into 20 x 10 px ellipse arcs (a roundRect preset cannot do that)."""
    result, root = convert('<rect x="20" y="10" width="100" height="40" rx="10" fill="red" transform="scale(2 1)"/>')
    (ring,) = polyline(commands(only(root))[0])
    assert max_deviation(ring, rounded_rect_points(40, 10, 200, 40, 20, 10)) <= 0.03
    assert result.stats["rects_as_paths"] == 1


@pytest.mark.parametrize("transform, scales", [("scale(1 3)", (1, 3)), ("scale(0.5 2)", (0.5, 2)), ("scale(-2 1)", (-2, 1))])
def test_elliptical_corners_follow_the_scale(convert: Convert, transform: str, scales: tuple) -> None:
    _, root = convert(f'<rect x="20" y="10" width="100" height="40" rx="8" ry="6" fill="red" transform="{transform}"/>')
    sx, sy = scales
    (ring,) = polyline(commands(only(root))[0])
    truth = [(sx * x, sy * y) for x, y in rounded_rect_points(20, 10, 100, 40, 8, 6)]
    assert max_deviation(ring, truth) <= 0.05


def test_skewed_rounded_rect_follows_the_shear(convert: Convert) -> None:
    _, root = convert('<rect x="20" y="10" width="100" height="40" rx="10" fill="red" transform="skewX(30)"/>')
    (ring,) = polyline(commands(only(root))[0])
    t = math.tan(math.radians(30))
    truth = [(x + t * y, y) for x, y in rounded_rect_points(20, 10, 100, 40, 10, 10)]
    assert max_deviation(ring, truth) <= 0.05


def test_uniform_scale_keeps_the_preset_and_a_rotation_keeps_circular_corners(convert: Convert) -> None:
    """A similarity needs no elliptical path: scale(2) stays a roundRect preset, rotate(30) scale(2) is baked into a custom
    geometry (svg2ooxml does that for any rotation) whose corners are still circles of radius 20."""
    result, root = convert('<rect x="20" y="10" width="100" height="40" rx="10" fill="red" transform="scale(2)"/>')
    assert preset(only(root)) == "roundRect" and result.stats["rects_as_paths"] == 0
    result, root = convert('<rect x="20" y="10" width="100" height="40" rx="10" fill="red" transform="rotate(30) scale(2)"/>')
    assert result.stats["rects_as_paths"] == 0
    (ring,) = polyline(commands(only(root))[0])
    truth = apply(compose(rotate(30), scale(2)), rounded_rect_points(20, 10, 100, 40, 10, 10))
    assert max_deviation(ring, truth) <= 0.1


# --- the reference box with an offset viewBox, and the default origin of a fill-box --------------------

RECT_A = 'x="-10" y="-10" width="20" height="40" fill="#ff0000"'   # in a viewBox of -100 -100 200 200 (slide px = user + 100)


def _offset_view(converter, tmp_path, body: str):
    from conftest import slide_root  # noqa: PLC0415
    target = tmp_path / "o.pptx"
    result = converter.convert_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="-100 -100 200 200" width="200" height="200">'
                                    f'<rect x="-100" y="-100" width="3" height="3" fill="#008000"/>{body}</svg>', target)
    assert result.ok, result.error_message
    return [s for s in shapes(slide_root(target)) if frame_px(s)[2] != pytest.approx(3, abs=0.01)][0]


@pytest.mark.parametrize("origin, point", [
    ("0px 0px", (0, 0)),         # the view-box reference box starts at the user-space origin, not at the viewBox corner
    ("center", (100, 100)),      # Chromium, probes chromium_probes.py: the origin box is (0, 0, viewBox width, viewBox height)
    ("right bottom", (200, 200)),
    ("50% 25%", (100, 50)),
    ("left top", (0, 0)),
])
def test_view_box_origin_ignores_the_viewbox_offset(converter, tmp_path, origin: str, point: tuple) -> None:
    shape = _offset_view(converter, tmp_path, f'<rect {RECT_A} transform="scale(0.5)" style="transform-origin:{origin}"/>')
    expected = apply(compose(translate(*point), scale(0.5), translate(-point[0], -point[1])), rect_corners((-10, -10, 20, 40)))
    assert_outline(shape, [(x + 100, y + 100) for x, y in expected])


def test_the_default_origin_of_a_fill_box_is_its_top_left_corner(converter, tmp_path) -> None:
    shape = _offset_view(converter, tmp_path, '<rect x="-10" y="0" width="20" height="40" fill="#ff0000" transform="rotate(90)" style="transform-box:fill-box"/>')
    expected = apply(rotate(90, -10, 0), rect_corners((-10, 0, 20, 40)))
    assert_outline(shape, [(x + 100, y + 100) for x, y in expected])


def test_the_default_origin_of_a_stroke_box_is_its_outer_corner(converter, tmp_path) -> None:
    shape = _offset_view(converter, tmp_path, '<rect x="-10" y="0" width="20" height="40" stroke="#0000ff" stroke-width="10" fill="#ff0000" '
                                              'transform="rotate(90)" style="transform-box:stroke-box"/>')
    expected = apply(rotate(90, -15, -5), rect_corners((-10, 0, 20, 40)))
    assert_outline(shape, [(x + 100, y + 100) for x, y in expected])


def test_percent_translate_refers_to_the_viewbox_size_in_an_offset_viewbox(converter, tmp_path) -> None:
    shape = _offset_view(converter, tmp_path, f'<rect {RECT_A} style="transform:translate(10%,0)"/>')
    assert_outline(shape, [(x + 100 + 20, y + 100) for x, y in rect_corners((-10, -10, 20, 40))])


# --- 3D functions without perspective: Chromium draws their xy projection ---------------------------

@pytest.mark.parametrize("value, matrix", [
    ("translate3d(30px,40px,0)", translate(30, 40)),
    ("translate3d(30px,40px,50px)", translate(30, 40)),            # z moves nothing on the plane
    ("translateZ(10px)", IDENTITY),
    ("scale3d(0.5,0.5,1)", scale(0.5)),
    ("scale3d(0.5,0.5,2)", scale(0.5)),
    ("scaleZ(3)", IDENTITY),
    ("rotateZ(10deg)", rotate(10)),
    ("rotate3d(0,0,1,10deg)", rotate(10)),
    ("rotate3d(0,0,2,10deg)", rotate(10)),                         # the axis is normalised
    ("rotate3d(0,0,-1,10deg)", rotate(-10)),
    ("rotateX(60deg)", scale(1, 0.5)),                             # y squeezed by cos 60 (Chromium paints 20,5-120,25)
    ("rotateY(60deg)", scale(0.5, 1)),
    ("matrix3d(1.2,0.3,0,0,-0.4,0.9,0,0,0,0,1,0,15,-7,0,1)", (1.2, 0.3, -0.4, 0.9, 15, -7)),
    ("translate(5px,5px) rotateX(0deg) scale(2)", compose(translate(5, 5), scale(2))),
])
def test_3d_functions_without_perspective_are_their_2d_projection(convert: Convert, value: str, matrix: Matrix) -> None:
    _, root = convert(f'<rect {BODY} style="transform:{value}"/>')
    assert_outline(only(root), corners_of(matrix))


@pytest.mark.parametrize("style, painted", [   # painted bounding boxes (x0, y0, x1, y1) from Chromium, see chromium_probes.py
    ("transform:rotateX(60deg) rotateY(30deg)", (17, 13, 104, 77)),
    ("transform:rotate3d(1,1,0,40deg) translate3d(10px,5px,30px)", (41, 3, 135, 51)),
    ("translate:10px 20px 30px;rotate:x 40deg;scale:1 1 2", (30, 27, 130, 59)),
    ("rotate:0 1 0 50deg", (12, 10, 78, 50)),
    ("rotate:z 30deg", (0, 18, 99, 104)),
])
def test_combined_3d_rotations_match_what_chromium_paints(convert: Convert, style: str, painted: tuple) -> None:
    _, root = convert(f'<rect {BODY} style="{style}"/>')
    x, y, w, h = frame_px(only(root))
    assert (max(x, 0), max(y, 0), x + w, y + h) == pytest.approx(painted, abs=1.6)


def test_individual_3d_forms(convert: Convert) -> None:
    _, root = convert(f'<rect {BODY} style="translate:30px 40px 5px;rotate:z 10deg"/>')
    assert_outline(only(root), corners_of(compose(translate(30, 40), rotate(10))))
