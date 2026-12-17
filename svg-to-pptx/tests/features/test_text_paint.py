"""The plain forms of text.font-size, font-variant, decoration and fill-and-stroke: units, colours, opacity, outlines.

The forms a browser resolves differently from svg2ooxml (keywords, shorthands, ``currentColor``, hidden texts ...)
are in ``test_text_style.py``.
"""
from __future__ import annotations

from typing import Callable

import pytest

from conftest import Converted
from features.chromium_text_probes import text
from features.textkit import Run, boxes, only_box

Convert = Callable[..., Converted]


def run(convert: Convert, attributes: str = "", content: str = "Abc", wrapper: str = "@@"):
    return only_box(convert(wrapper.replace("@@", text(attributes, content)))[1]).runs[0]


@pytest.mark.parametrize("value,points", [("20px", 15.0), ("15pt", 15.0), ("2em", 24.0), ("150%", 18.0), ("1.5rem", 18.0), ("2mm", 5.67),
                                          ("1in", 72.0), ("12.5", 9.38), ("20", 15.0)])
def test_font_size_units(convert: Convert, value: str, points: float) -> None:
    box = only_box(convert(f'<text x="10" y="50" font-size="{value}">Abc</text>')[1])
    assert box.runs[0].size_pt == pytest.approx(points, abs=0.01)


def test_font_size_inherited_from_a_group_set_by_style_and_by_a_style_sheet(convert: Convert) -> None:
    assert only_box(convert('<g font-size="30"><text x="10" y="50">A</text></g>')[1]).runs[0].size_pt == 22.5
    assert only_box(convert('<g font-size="30"><text x="10" y="50" font-size="50%">A</text></g>')[1]).runs[0].size_pt == 11.25
    assert only_box(convert('<text x="10" y="50" style="font-size:18px">A</text>')[1]).runs[0].size_pt == 13.5
    assert only_box(convert('<style>text{font-size:24px}</style><text x="10" y="50">A</text>')[1]).runs[0].size_pt == 18.0


@pytest.mark.parametrize("attributes,cap", [('font-variant="small-caps"', "small"), ('style="font-variant:small-caps"', "small"),
                                            ('font-variant="normal"', None)])
def test_font_variant_shorthand_property(convert: Convert, attributes: str, cap: str) -> None:
    assert run(convert, attributes).cap == cap


@pytest.mark.parametrize("attributes,underline,strike", [
    ('text-decoration="underline"', "sng", None), ('text-decoration="line-through"', None, "sngStrike"),
    ('text-decoration="underline line-through"', "sng", "sngStrike"), ('text-decoration="none"', None, None),
    ('style="text-decoration:underline"', "sng", None), ('style="text-decoration: underline double blue"', "dbl", None),
    ('text-decoration="blink"', None, None),
])
def test_text_decoration_on_the_text(convert: Convert, attributes: str, underline: str, strike: str) -> None:
    result = run(convert, attributes)
    assert (result.underline, result.strike) == (underline, strike)


def test_decoration_on_the_text_reaches_its_tspans(convert: Convert) -> None:
    box = only_box(convert(text('text-decoration="underline"', "A<tspan>B</tspan>"))[1])
    assert [r.underline for r in box.runs] == ["sng", "sng"]


@pytest.mark.parametrize("fill,colour", [("red", "FF0000"), ("#0f0", "00FF00"), ("#336699", "336699"), ("rgb(255,0,0)", "FF0000")])
def test_solid_fill_colours(convert: Convert, fill: str, colour: str) -> None:
    assert run(convert, f'fill="{fill}"').colour == colour


def test_fill_from_style_style_sheet_group_and_tspan_override(convert: Convert) -> None:
    assert run(convert, 'style="fill:red"').colour == "FF0000"
    assert run(convert, "", wrapper="<style>text{fill:#123456}</style>@@").colour == "123456"
    body = '<g fill="green"><text x="10" y="50" font-size="20">A<tspan fill="red">B</tspan></text></g>'
    assert [r.colour for r in only_box(convert(body)[1]).runs] == ["008000", "FF0000"]


def test_fill_opacity_and_opacity_become_alpha(convert: Convert) -> None:
    assert run(convert, 'fill="red" fill-opacity="0.5"').alpha == 50000
    assert run(convert, 'fill="red" opacity="0.5"').alpha == 50000


def test_gradient_fill_is_a_native_text_gradient(convert: Convert) -> None:
    defs = '<defs><linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient></defs>'
    result = run(convert, 'fill="url(#g)"', wrapper=defs + "@@")
    assert result.has_gradient


def test_stroke_becomes_a_run_outline_with_width_colour_and_opacity(convert: Convert) -> None:
    result = run(convert, 'fill="red" stroke="blue" stroke-width="2" stroke-opacity="0.5"')
    assert (result.colour, result.outline_colour, result.outline_px) == ("FF0000", "0000FF", 2.0)


def test_stroke_none_on_a_tspan_removes_the_outline_of_that_run(convert: Convert) -> None:
    box = only_box(convert(text('stroke="blue" stroke-width="2"', 'A<tspan stroke="none">B</tspan>'))[1])
    assert [r.outline_colour for r in box.runs] == ["0000FF", None]
