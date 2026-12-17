"""Rows fill.linear-gradient, fill.gradient-href and fill.color-interpolation.

A DrawingML linear gradient is evaluated with ``paintkit`` (stop interpolation along the angle, scaled=0) and compared with
what headless Chromium paints for the same SVG.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted, shapes
from features.paintkit import (
    Gradient,
    disagreement,
    fill_kind,
    gradient,
    grid,
    max_difference,
    over_white,
    render,
    stop_colour,
)

Convert = Callable[..., Converted]
RED_BLUE = '<stop offset="0" stop-color="#ff0000"/><stop offset="1" stop-color="#0000ff"/>'


def lg(attributes: str = "", stops: str = RED_BLUE, ident: str = "g") -> str:
    return f'<linearGradient id="{ident}" {attributes}>{stops}</linearGradient>'


def rect(x: int = 10, y: int = 10, w: int = 200, h: int = 100, fill: str = "url(#g)") -> str:
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}"/>'


def converted_gradient(convert: Convert, body: str, defs: str) -> Gradient:
    _, root = convert(body, defs=defs)
    return gradient(shapes(root)[0])


# --- fill.linear-gradient --------------------------------------------------------------------------------

@pytest.mark.parametrize("vector, angle", [
    ('x1="0" y1="0" x2="1" y2="0"', 0), ('x1="0" y1="0" x2="0" y2="1"', 90), ('x1="1" y1="0" x2="0" y2="0"', 180),
    ('x1="0" y1="1" x2="0" y2="0"', 270), ('x1="0%" y1="0%" x2="100%" y2="0%"', 0), ('x1="0%" y1="0%" x2="0%" y2="100%"', 90),
    ('', 0), ('x2="0" y2="1"', 90), ('x1="0.2" x2="0.8"', 0),
])
def test_axis_aligned_vectors_give_the_angle_and_the_end_stops(convert: Convert, vector: str, angle: int) -> None:
    grad = converted_gradient(convert, rect(), lg(vector))
    assert grad.angle == pytest.approx(angle) and grad.path is None
    assert [(s.pos, s.rgb, s.alpha) for s in grad.stops] == [(0.0, (255, 0, 0), 1.0), (1.0, (0, 0, 255), 1.0)]


@pytest.mark.parametrize("vector", ['x1="0" y1="0" x2="1" y2="0"', 'x1="0" y1="0" x2="0" y2="1"', 'x1="1" y1="0" x2="0" y2="0"',
                                    'x1="0" y1="1" x2="0" y2="0"', 'x1="0" y1="0" x2="1" y2="1"'])
def test_the_gradient_looks_like_chromiums_on_a_square_and_on_a_wide_box_when_axis_aligned(convert: Convert, browser, tmp_path: Path, vector: str) -> None:
    box = (10, 10, 100, 100) if "y2=\"1\"" in vector and "x2=\"1\"" in vector else (10, 10, 200, 100)
    body, defs = rect(*box), lg(vector)
    picture = render(browser, body, tmp_path, defs)
    assert disagreement(converted_gradient(convert, body, defs), box, picture, grid(*box)) <= 6


def test_the_stops_keep_their_positions_colours_and_opacities(convert: Convert, browser, tmp_path: Path) -> None:
    stops = ('<stop offset="0" stop-color="red"/><stop offset="30%" stop-color="#00ff00" stop-opacity="0.5"/>'
             '<stop offset="1" stop-color="rgb(0,0,255)"/>')
    body, defs = rect(), lg('x1="0" y1="0" x2="1" y2="0"', stops)
    grad = converted_gradient(convert, body, defs)
    assert [(s.pos, s.rgb, s.alpha) for s in grad.stops] == [(0.0, (255, 0, 0), 1.0), (0.3, (0, 255, 0), 0.5), (1.0, (0, 0, 255), 1.0)]
    assert disagreement(grad, (10, 10, 200, 100), render(browser, body, tmp_path, defs), grid(10, 10, 200, 100)) <= 6


def test_gradients_the_way_the_corpus_writes_them(convert: Convert) -> None:
    """A rounded card with a vertical two-stop gradient, as in banana3_official_images__image*.svg."""
    defs = lg('x1="0" y1="0" x2="0" y2="1"', '<stop offset="0%" stop-color="#c6ddf2"/><stop offset="100%" stop-color="#9dc3e6"/>')
    _, root = convert('<rect x="20" y="20" width="150" height="80" rx="12" fill="url(#g)" stroke="#2f5597" stroke-width="2"/>', defs=defs)
    grad = gradient(shapes(root)[0])
    assert grad.angle == pytest.approx(90)
    assert [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (0xC6, 0xDD, 0xF2)), (1.0, (0x9D, 0xC3, 0xE6))]


def test_a_gradient_on_other_shapes_and_given_by_css(convert: Convert) -> None:
    defs = lg('x1="0" y1="0" x2="0" y2="1"')
    body = ('<circle cx="60" cy="60" r="40" style="fill:url(#g)"/><style>.p{fill:url(#g)}</style>'
            '<path class="p" d="M150 20 L250 20 L200 100 Z"/><polygon points="10,150 110,150 60,250" fill="url(#g)"/>')
    _, root = convert(body, defs=defs)
    got = shapes(root)
    assert [fill_kind(s) for s in got] == ["gradient"] * 3
    assert [gradient(s).angle for s in got] == pytest.approx([90, 90, 90])


def test_a_gradient_defined_after_its_use_and_inside_a_group_still_applies(convert: Convert) -> None:
    body = rect() + '<g><defs>' + lg('x1="0" y1="0" x2="0" y2="1"') + '</defs></g>'
    _, root = convert(body)
    assert gradient(shapes(root)[0]).angle == pytest.approx(90)


def test_a_single_stop_gradient_paints_that_colour_everywhere(convert: Convert) -> None:
    grad = converted_gradient(convert, rect(), lg("", '<stop offset="0" stop-color="#ff0000"/>'))
    assert {s.rgb for s in grad.stops} == {(255, 0, 0)} and {s.alpha for s in grad.stops} == {1.0}


def test_a_diagonal_gradient_on_a_wide_box_is_approximate(convert: Convert, browser, tmp_path: Path) -> None:
    """(0,0)->(1,1) on 200x100: SVG's isolines are perpendicular in the box (colour = (x/200+y/100)/2); 45 deg is true in the page."""
    box, vector = (10, 10, 200, 100), 'x1="0" y1="0" x2="1" y2="1"'
    body, defs = rect(), lg(vector)
    grad = converted_gradient(convert, body, defs)
    assert grad.angle == pytest.approx(45) and not grad.scaled
    worst = disagreement(grad, box, render(browser, body, tmp_path, defs), grid(*box))
    assert 20 <= worst <= 100, f"measured {worst}/255: the 2:1 box makes the true isolines steeper than 45 deg"


# --- fill.gradient-href ----------------------------------------------------------------------------------

def test_href_takes_the_stops_and_the_vector_of_the_referenced_gradient(convert: Convert) -> None:
    defs = lg('href="#base"', "", "g") + lg('x1="0" y1="0" x2="0" y2="1"', RED_BLUE, "base")
    grad = converted_gradient(convert, rect(), defs)
    assert grad.angle == pytest.approx(90) and [s.rgb for s in grad.stops] == [(255, 0, 0), (0, 0, 255)]


def test_xlink_href_works_like_href(convert: Convert) -> None:
    defs = lg('xlink:href="#base"', "", "g") + lg('x1="0" y1="0" x2="0" y2="1"', RED_BLUE, "base")
    assert converted_gradient(convert, rect(), defs).angle == pytest.approx(90)


def test_own_attributes_beat_the_inherited_ones_but_stops_come_from_the_base(convert: Convert) -> None:
    defs = lg('href="#base" x1="0" y1="0" x2="1" y2="0"', "", "g") + lg('x1="0" y1="0" x2="0" y2="1"', RED_BLUE, "base")
    grad = converted_gradient(convert, rect(), defs)
    assert grad.angle == pytest.approx(0) and [s.rgb for s in grad.stops] == [(255, 0, 0), (0, 0, 255)]


def test_own_stops_beat_the_inherited_ones(convert: Convert) -> None:
    own = '<stop offset="0" stop-color="#00ff00"/><stop offset="1" stop-color="#0000ff"/>'
    defs = lg('href="#base" x1="0" y1="0" x2="0" y2="1"', own, "g") + lg("", RED_BLUE, "base")
    grad = converted_gradient(convert, rect(), defs)
    assert [s.rgb for s in grad.stops] == [(0, 255, 0), (0, 0, 255)] and grad.angle == pytest.approx(90)


def test_a_chain_of_two_references_resolves_to_the_last_stops(convert: Convert) -> None:
    defs = lg('href="#mid"', "", "g") + lg('href="#base" y2="1" x2="0"', "", "mid") + lg("", RED_BLUE, "base")
    grad = converted_gradient(convert, rect(), defs)
    assert grad.angle == pytest.approx(90) and [s.rgb for s in grad.stops] == [(255, 0, 0), (0, 0, 255)]


def test_a_reference_cycle_does_not_stop_the_conversion(convert: Convert) -> None:
    defs = lg('href="#b"', RED_BLUE, "g") + lg('href="#g"', "", "b")
    _, root = convert(rect(), defs=defs)
    assert len(shapes(root)) == 1


# --- fill.color-interpolation ----------------------------------------------------------------------------

def test_linear_rgb_interpolation_is_not_applied_and_the_difference_is_bounded(convert: Convert, browser, tmp_path: Path) -> None:
    """Chromium interpolates in linearRGB when asked; the converter writes the two sRGB stops (the mid colour differs by ~60/255)."""
    body, defs = rect(), lg('color-interpolation="linearRGB"')
    grad = converted_gradient(convert, body, defs)
    assert [(s.pos, s.rgb) for s in grad.stops] == [(0.0, (255, 0, 0)), (1.0, (0, 0, 255))]
    picture = render(browser, body, tmp_path, defs)
    assert max_difference(picture.getpixel((11, 60)), (255, 0, 0)) <= 30 and max_difference(picture.getpixel((208, 60)), (0, 0, 255)) <= 30
    middle = max_difference(over_white(*stop_colour(grad.stops, 0.5)), picture.getpixel((110, 60)))
    assert 40 <= middle <= 80
