"""Rows fill.solid, fill.opacity and fill.icc-color: solid colours and their opacity."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted, shapes
from features.paintkit import fill_kind, gradient, outline, render, solid

Convert = Callable[..., Converted]
BOX = 'x="10" y="10" width="100" height="50"'


def only_fill(root):
    """The single shape of a slide and its solid fill (RGB, opacity)."""
    (shape,) = shapes(root)
    return solid(shape)


# --- fill.solid ------------------------------------------------------------------------------------------

def test_the_default_fill_is_opaque_black(convert: Convert) -> None:
    _, root = convert(f"<rect {BOX}/>")
    assert only_fill(root) == ((0, 0, 0), 1.0)


def test_fill_none_is_no_fill(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="none"/>')
    (shape,) = shapes(root)
    assert fill_kind(shape) == "none"


@pytest.mark.parametrize("value, rgb", [
    ("red", (255, 0, 0)), ("RED", (255, 0, 0)), ("Red", (255, 0, 0)), ("lightgoldenrodyellow", (250, 250, 210)),
    ("rebeccapurple", (102, 51, 153)), ("#f00", (255, 0, 0)), ("#ff0000", (255, 0, 0)), ("#00F", (0, 0, 255)), ("#1a2b3c", (26, 43, 60)),
    (" #00f ", (0, 0, 255)), ("rgb(255,0,0)", (255, 0, 0)), ("rgb(10, 20, 30)", (10, 20, 30)), ("rgb(100%,0%,0%)", (255, 0, 0)),
    ("rgb(255 0 0)", (255, 0, 0)), ("rgb(300,-5,0)", (255, 0, 0)), ("hsl(0,100%,50%)", (255, 0, 0)), ("hsl(120 100% 25%)", (0, 128, 0)),
])
def test_fill_colours_by_name_hex_rgb_and_hsl(convert: Convert, value: str, rgb) -> None:
    _, root = convert(f'<rect {BOX} fill="{value}"/>')
    assert only_fill(root) == (rgb, 1.0)


def test_fill_from_the_style_attribute_beats_the_presentation_attribute(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="#f00" style="fill:#00f"/>')
    assert only_fill(root)[0] == (0, 0, 255)


@pytest.mark.parametrize("sheet, element, rgb", [
    ("rect{fill:#0f0}", f'<rect {BOX} fill="#f00"/>', (0, 255, 0)),                            # a rule beats the attribute
    ("rect{fill:#0f0}", f'<rect {BOX} style="fill:#00f"/>', (0, 0, 255)),                      # the style attribute beats the rule
    (".a{fill:#0f0}#r{fill:#00f}", f'<rect id="r" class="a" {BOX}/>', (0, 0, 255)),            # id beats class
    ("rect{fill:#0f0 !important}", f'<rect {BOX} style="fill:#00f"/>', (0, 255, 0)),           # !important beats the style attribute
    (".a{fill:#0f0}", f'<rect class="a b" {BOX}/>', (0, 255, 0)),                              # one of several classes
])
def test_fill_cascade(convert: Convert, sheet: str, element: str, rgb) -> None:
    _, root = convert(f"<style>{sheet}</style>{element}")
    assert only_fill(root)[0] == rgb


def test_fill_is_inherited_from_a_group_and_overridden_by_the_shape(convert: Convert) -> None:
    _, root = convert(f'<g fill="#f00"><rect {BOX}/><rect x="10" y="80" width="50" height="20" fill="#00f"/><rect x="80" y="80" width="20" height="20" fill="none"/></g>')
    first, second, third = shapes(root)
    assert (solid(first)[0], solid(second)[0], fill_kind(third)) == ((255, 0, 0), (0, 0, 255), "none")


def test_fill_through_use_and_its_own_fill_on_the_referenced_shape(convert: Convert) -> None:
    body = '<use href="#a" x="20" y="20" fill="#00f"/><use href="#b" x="20" y="100" fill="#00f"/>'
    defs = '<rect id="a" width="50" height="50"/><rect id="b" width="50" height="50" fill="#f00"/>'
    _, root = convert(body, defs=defs)
    inherited, own = shapes(root)
    assert (solid(inherited)[0], solid(own)[0]) == ((0, 0, 255), (255, 0, 0))


def test_an_open_path_and_a_polyline_are_filled_black_by_default(convert: Convert) -> None:
    _, root = convert('<path d="M10 10 L100 10 L100 60"/><polyline points="10,80 100,80 100,120" stroke="#000"/>')
    assert [solid(shape) for shape in shapes(root)] == [((0, 0, 0), 1.0)] * 2


@pytest.mark.parametrize("value", ["notacolour", "#12", "#ggg", ""])
def test_an_invalid_fill_is_ignored_like_a_browser_does(convert: Convert, value: str) -> None:
    """Chromium drops an invalid presentation attribute, so the inherited fill (or black) applies."""
    _, root = convert(f'<g fill="#0f0"><rect {BOX} fill="{value}"/></g><rect x="10" y="100" width="50" height="50" fill="{value}"/>')
    inherited, default = shapes(root)
    assert (solid(inherited)[0], solid(default)[0]) == ((0, 255, 0), (0, 0, 0))


# --- fill.opacity ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes, alpha", [
    ('fill-opacity="0.5"', 0.5), ('fill-opacity="50%"', 0.5), ('fill-opacity=".25"', 0.25), ('fill-opacity="0"', 0.0),
    ('fill-opacity="1"', 1.0), ('fill-opacity="1.5"', 1.0), ('fill-opacity="-1"', 0.0), ('fill-opacity="abc"', 1.0),
    ('style="fill-opacity:.25"', 0.25), ('fill-opacity="0.9" style="fill-opacity:0.2"', 0.2),
])
def test_fill_opacity_values(convert: Convert, attributes: str, alpha: float) -> None:
    _, root = convert(f'<rect {BOX} fill="#f00" {attributes}/>')
    rgb, got = only_fill(root)
    assert rgb == (255, 0, 0) and got == pytest.approx(alpha, abs=1e-5)


def test_fill_opacity_from_a_class_and_from_a_group(convert: Convert) -> None:
    body = ('<style>.faint{fill-opacity:0.4}</style><rect class="faint" x="10" y="10" width="50" height="50" fill="#f00"/>'
            '<g fill-opacity="0.5"><rect x="80" y="10" width="50" height="50" fill="#f00"/>'
            '<rect x="150" y="10" width="50" height="50" fill="#f00" fill-opacity="0.8"/></g>')
    _, root = convert(body)
    assert [solid(shape)[1] for shape in shapes(root)] == pytest.approx([0.4, 0.5, 0.8], abs=1e-5)


def test_fill_opacity_leaves_the_outline_opaque(convert: Convert) -> None:
    _, root = convert(f'<rect {BOX} fill="#f00" fill-opacity="0.3" stroke="#00f" stroke-width="4"/>')
    (shape,) = shapes(root)
    line = outline(shape)
    assert solid(shape)[1] == pytest.approx(0.3) and line.colour == (0, 0, 255) and line.alpha == 1.0 and line.width == 4.0


def test_fill_opacity_multiplies_with_the_stop_opacity_of_a_gradient(convert: Convert) -> None:
    defs = ('<linearGradient id="g"><stop offset="0" stop-color="#f00" stop-opacity="0.5"/>'
            '<stop offset="1" stop-color="#00f"/></linearGradient>')
    _, root = convert(f'<rect {BOX} fill="url(#g)" fill-opacity="0.5"/>', defs=defs)
    (shape,) = shapes(root)
    assert [stop.alpha for stop in gradient(shape).stops] == pytest.approx([0.25, 0.5])


# --- fill.icc-color --------------------------------------------------------------------------------------

def test_icc_color_declaration_is_ignored_as_chromium_ignores_it(convert: Convert, browser, tmp_path: Path) -> None:
    """Chromium treats ``#f00 icc-color(...)`` as an invalid value: the inherited fill (black by default) is painted."""
    body = (f'<rect {BOX} fill="#f00 icc-color(sRGB, 1, 0, 0)"/>'
            '<g fill="#0f0"><rect x="10" y="100" width="50" height="50" fill="#f00 icc-color(sRGB, 1, 0, 0)"/></g>')
    _, root = convert(body)
    bare, inherited = shapes(root)
    picture = render(browser, body, tmp_path)
    assert solid(bare)[0] == picture.getpixel((30, 30)) == (0, 0, 0)
    assert solid(inherited)[0] == picture.getpixel((30, 120)) == (0, 255, 0)
