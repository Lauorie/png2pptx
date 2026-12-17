"""Rows stroke.opacity, stroke.vector-effect and stroke.gradient."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted, shapes
from features.paintkit import (
    line_gradient,
    linear_parameter,
    max_difference,
    outline,
    over_white,
    render,
    solid,
    stop_colour,
)

Convert = Callable[..., Converted]
PATH = 'd="M20 50 L200 50 L200 120" fill="none"'


def stroked(convert: Convert, attributes: str, body: str = "", defs: str = ""):
    """Outline of the one path ``PATH`` carrying ``attributes`` (default stroke #000, width 4)."""
    has = lambda name: f" {name}=" in f" {attributes}"  # noqa: E731
    base = "".join(f' {name}="{value}"' for name, value in (("stroke", "#000"), ("stroke-width", "4")) if not has(name))
    _, root = convert(f"{body}<path {PATH}{base} {attributes}/>", defs=defs)
    return outline(shapes(root)[-1])


# --- stroke.opacity --------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes, alpha", [
    ('stroke-opacity="0.5"', 0.5), ('stroke-opacity="50%"', 0.5), ('stroke-opacity=".3"', 0.3), ('stroke-opacity="0"', 0.0),
    ('stroke-opacity="2"', 1.0), ('stroke-opacity="-1"', 0.0), ('stroke-opacity="x"', 1.0), ('style="stroke-opacity:.25"', 0.25),
    ('stroke-opacity="1" style="stroke-opacity:.4"', 0.4), ('opacity="0.5"', 0.5), ('opacity="0.5" stroke-opacity="0.5"', 0.25),
])
def test_stroke_opacity(convert: Convert, attributes: str, alpha: float) -> None:
    line = stroked(convert, f'stroke="#f00" {attributes}')
    assert line.colour == (255, 0, 0) and line.alpha == pytest.approx(alpha, abs=1e-5)


def test_stroke_opacity_inherited_from_a_group_and_from_a_class(convert: Convert) -> None:
    body = ('<style>.s{stroke-opacity:0.2}</style><g stroke="#f00" stroke-width="3" stroke-opacity="0.6" fill="none">'
            '<path d="M10 10 L100 10"/><path class="s" d="M10 40 L100 40"/></g>')
    _, root = convert(body)
    assert [outline(shape).alpha for shape in shapes(root)] == pytest.approx([0.6, 0.2])


def test_stroke_opacity_leaves_the_fill_opaque(convert: Convert) -> None:
    _, root = convert('<rect x="10" y="10" width="100" height="50" fill="#f00" stroke="#00f" stroke-width="4" stroke-opacity="0.3"/>')
    (shape,) = shapes(root)
    assert solid(shape) == ((255, 0, 0), 1.0) and outline(shape).alpha == pytest.approx(0.3)


# --- stroke.vector-effect --------------------------------------------------------------------------------

@pytest.mark.parametrize("transform, plain, fixed", [
    ("scale(2)", 4.0, 2.0), ("scale(3 1)", None, 2.0), ("rotate(30)", 2.0, 2.0), ("scale(2) scale(1.5)", 6.0, 2.0), ("translate(5,5)", 2.0, 2.0),
])
def test_non_scaling_stroke_keeps_the_width_in_page_pixels(convert: Convert, transform: str, plain: float, fixed: float) -> None:
    path = 'd="M20 50 L200 50 L200 120" fill="none" stroke="#000" stroke-width="2"'
    _, root = convert(f'<g transform="{transform}"><path {path} vector-effect="non-scaling-stroke"/></g>')
    assert outline(shapes(root)[0]).width == pytest.approx(fixed, abs=1e-3)
    _, root = convert(f'<g transform="{transform}"><path {path}/></g>')
    width = outline(shapes(root)[0]).width
    assert width != pytest.approx(fixed) if transform.startswith("scale") else width == pytest.approx(fixed, abs=1e-3)
    if plain is not None:
        assert width == pytest.approx(plain, abs=1e-3)


@pytest.mark.parametrize("how", ['vector-effect="non-scaling-stroke"', 'style="vector-effect:non-scaling-stroke"', 'class="n"'])
def test_non_scaling_stroke_by_attribute_style_and_class_also_keeps_the_dashes(convert: Convert, how: str) -> None:
    body = (f'<style>.n{{vector-effect:non-scaling-stroke}}</style><g transform="scale(2)"><circle cx="40" cy="40" r="20" fill="none" '
            f'stroke="#000" stroke-width="2" stroke-dasharray="5 3" {how}/></g>')
    _, root = convert(body)
    line = outline(shapes(root)[0])
    assert line.width == pytest.approx(2.0) and [v for dash in line.dashes for v in dash] == pytest.approx([5.0, 3.0], abs=1e-3)


def test_non_scaling_stroke_is_not_inherited_and_none_switches_it_off(convert: Convert) -> None:
    path = 'd="M20 50 L200 50" fill="none" stroke="#000" stroke-width="2"'
    _, root = convert(f'<g transform="scale(2)" vector-effect="non-scaling-stroke"><path {path}/></g>'
                      f'<g transform="scale(2)"><path {path} vector-effect="none"/></g>')
    assert [outline(shape).width for shape in shapes(root)] == pytest.approx([4.0, 4.0])


# --- stroke.gradient -------------------------------------------------------------------------------------

STOPS = '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'


@pytest.mark.parametrize("vector, angle", [('x1="0" y1="0" x2="1" y2="0"', 0), ('x1="0" y1="0" x2="0" y2="1"', 90), ('x1="1" y1="0" x2="0" y2="0"', 180)])
def test_a_gradient_stroke_is_a_gradient_fill_of_the_outline(convert: Convert, vector: str, angle: int) -> None:
    _, root = convert(f'<path {PATH} stroke="url(#g)" stroke-width="6"/>', defs=f'<linearGradient id="g" {vector}>{STOPS}</linearGradient>')
    (shape,) = shapes(root)
    line = outline(shape)
    grad = line_gradient(shape)
    assert line.kind == "gradient" and line.width == 6.0
    assert grad.angle == pytest.approx(angle) and [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]


def test_a_gradient_stroke_looks_like_chromiums(convert: Convert, browser, tmp_path: Path) -> None:
    body, defs = f'<path {PATH} stroke="url(#g)" stroke-width="8"/>', f'<linearGradient id="g">{STOPS}</linearGradient>'
    _, root = convert(body, defs=defs)
    grad = line_gradient(shapes(root)[0])
    picture = render(browser, body, tmp_path, defs)
    worst = 0
    for x in (30, 60, 110, 160, 190):  # points on the horizontal run; the box of the path is 180 x 70 from (20, 50)
        rgb, alpha = stop_colour(grad.stops, linear_parameter(grad, 180, 70, x - 20, 50 - 50))
        worst = max(worst, max_difference(over_white(rgb, alpha), picture.getpixel((x, 50))))
    assert worst <= 8


def test_stroke_opacity_is_carried_into_every_stop_of_a_gradient_stroke(convert: Convert) -> None:
    _, root = convert(f'<path {PATH} stroke="url(#g)" stroke-width="6" stroke-opacity="0.5"/>', defs=f'<linearGradient id="g">{STOPS}</linearGradient>')
    assert [s.alpha for s in line_gradient(shapes(root)[0]).stops] == pytest.approx([0.5, 0.5])


def test_user_space_gradient_stroke_covering_the_box_keeps_its_direction(convert: Convert) -> None:
    defs = f'<linearGradient id="g" gradientUnits="userSpaceOnUse" x1="20" y1="0" x2="200" y2="0">{STOPS}</linearGradient>'
    _, root = convert(f'<path {PATH} stroke="url(#g)" stroke-width="6" stroke-dasharray="6 3"/>', defs=defs)
    line = outline(shapes(root)[0])
    assert line.kind == "gradient" and line_gradient(shapes(root)[0]).angle == pytest.approx(0) and [v for dash in line.dashes for v in dash] == pytest.approx([6.0, 3.0], abs=1e-3)


def test_a_pattern_stroke_is_a_preset_hatch_and_is_reported(convert: Convert, converter, tmp_path: Path) -> None:
    """The tile cannot be kept; the outline gets a preset ``pattFill`` and the document is reported under fill.pattern."""
    from conftest import svg_document  # noqa: PLC0415

    pattern = '<pattern id="p" width="10" height="10" patternUnits="userSpaceOnUse"><rect width="5" height="5" fill="#f00"/></pattern>'
    result = converter.convert_text(svg_document(f'<path {PATH} stroke="url(#p)" stroke-width="6"/>', defs=pattern), tmp_path / "o.pptx")
    assert result.ok and "fill.pattern" in result.stats["unsupported"]
    _, root = convert(f'<path {PATH} stroke="url(#p)" stroke-width="6"/>', defs=pattern)
    assert outline(shapes(root)[0]).kind == "pattern"

