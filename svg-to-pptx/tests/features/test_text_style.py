"""Rows text.font-size, font-shorthand, font-variant, decoration, text-transform, fill-and-stroke, and hidden texts.

The styling of a text is resolved before conversion to what Chromium computes (``chromium_text_probes.STYLES`` and
``TRANSFORMS``, reproduced by ``test_chromium_probes``) and written on every run.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Optional

import pytest

from conftest import Converted
from features.chromium_text_probes import TRANSFORMS, text
from features.textkit import ASCENT, Run, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]
RECT = '<rect width="5" height="5"/>'


def first(convert: Convert, body: str) -> Run:
    return only_box(convert(body)[1]).runs[0]


# --- text.font-size ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("value,pixels", [
    (None, 16), ("xx-small", 9), ("x-small", 10), ("small", 13), ("medium", 16), ("large", 18), ("x-large", 24), ("xx-large", 32),
    ("xxx-large", 48), ("12pt", 16), ("0.25in", 24), ("20", 20), ("20px", 20), ("1.5em", 24), ("150%", 24), ("2rem", 32), ("bogus", 16), ("-5", 16),
])
def test_font_size_as_chromium_computes_it(convert: Convert, value: Optional[str], pixels: float) -> None:
    attribute = "" if value is None else f'font-size="{value}"'
    box = only_box(convert(f'<text x="10" y="50" {attribute}>Abc</text>')[1])
    assert box.runs[0].size_pt == pytest.approx(pixels * 0.75, abs=0.005)
    assert (box.y, box.h) == pytest.approx((50 - ASCENT * pixels, 1.5 * pixels), abs=0.06)   # the frame follows the size


@pytest.mark.parametrize("value,pixels", [("larger", 24), ("smaller", 16.6667), ("150%", 30), ("2em", 40), ("2rem", 32), ("bogus", 20), ("-5", 20), ("inherit", 20)])
def test_relative_font_sizes_follow_the_parent(convert: Convert, value: str, pixels: float) -> None:
    for wrapper in ('<g font-size="20">@@</g>', '<g style="font-size:20px"><g>@@</g></g>', "<style>g{font-size:15pt}</style><g>@@</g>"):
        run = first(convert, wrapper.replace("@@", f'<text x="10" y="50" font-size="{value}">Abc</text>'))
        assert run.size_pt == pytest.approx(pixels * 0.75, abs=0.006)


def test_tspan_font_sizes_are_relative_to_the_text(convert: Convert) -> None:
    content = 'A<tspan font-size="2em">B</tspan><tspan font-size="50%">C<tspan font-size="larger">D</tspan></tspan><tspan font-size="x-small">E</tspan>'
    box = only_box(convert(text("", content))[1])
    assert [(run.text, run.size_pt) for run in box.runs] == [("A", 15.0), ("B", 30.0), ("C", 7.5), ("D", 9.0), ("E", 7.5)]


def test_a_text_of_size_zero_draws_nothing(convert: Convert) -> None:
    assert boxes(convert(RECT + '<text x="10" y="50" font-size="0">Abc</text>')[1]) == []
    assert only_box(convert(text("", 'A<tspan font-size="0">B</tspan>C'))[1]).text == "AC"


# --- text.font-shorthand ----------------------------------------------------------------------------------

@pytest.mark.parametrize("body,size,bold,italic,family", [
    ('<text x="10" y="50" style="font:italic bold 24px Georgia, serif">Abc</text>', 18.0, True, True, "Georgia"),
    ('<text x="10" y="50" style="font:italic 700 24px/30px Georgia, serif">Abc</text>', 18.0, True, True, "Georgia"),
    ('<style>.f{font:italic small-caps bold 18px Courier}</style><text class="f" x="10" y="50">Abc</text>', 13.5, True, True, "Courier"),
    ('<text x="10" y="50" font-weight="bold" font-style="italic" style="font:20px Arial">Abc</text>', 15.0, False, False, "Arial"),
    ('<text x="10" y="50" style="font:20px Arial; font-weight:bold">Abc</text>', 15.0, True, False, "Arial"),
    ('<text x="10" y="50" style="font:oblique 10deg 300 large / 1.2 Verdana">Abc</text>', 13.5, False, True, "Verdana"),
    ('<g font-size="20"><text x="10" y="50" style="font:1.5em Arial">Abc</text></g>', 22.5, False, False, "Arial"),
    ('<g style="font:bold 30px Arial"><text x="10" y="50">Abc</text></g>', 22.5, True, False, "Arial"),
    ('<g font-weight="bold"><text x="10" y="50" font-size="20">A<tspan style="font:italic 10px Arial">bc</tspan></text></g>', 15.0, True, False, None),
])
def test_the_font_shorthand(convert: Convert, body: str, size: float, bold: bool, italic: bool, family: Optional[str]) -> None:
    run = first(convert, body)
    assert (run.size_pt, run.bold, run.italic) == (size, bold, italic)
    assert family is None or run.latin == family


def test_the_shorthand_on_a_tspan_resets_what_the_text_set(convert: Convert) -> None:
    box = only_box(convert('<g font-weight="bold"><text x="10" y="50" font-size="20">A<tspan style="font:italic 10px Arial">bc</tspan></text></g>')[1])
    assert [(run.text, run.size_pt, run.bold, run.italic) for run in box.runs] == [("A", 15.0, True, False), ("bc", 7.5, False, True)]


@pytest.mark.parametrize("attributes", ['font="italic bold 24px Georgia, serif"', 'font-size="16" style="font:bold Arial"', 'font-size="16" style="font:12px"'])
def test_a_font_attribute_or_an_invalid_shorthand_is_ignored_as_in_chromium(convert: Convert, attributes: str) -> None:
    run = first(convert, f'<text x="10" y="50" {attributes}>Abc</text>')
    assert (run.size_pt, run.bold, run.italic) == (12.0, False, False)


def test_small_caps_from_the_shorthand(convert: Convert) -> None:
    assert first(convert, '<text x="10" y="50" style="font:small-caps 20px Arial">Abc</text>').cap == "small"


# --- text.font-variant --------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    text('font-variant="small-caps"'), text('style="font-variant:small-caps"'), text('style="font-variant-caps:small-caps"'),
    "<style>.c{font-variant-caps:small-caps}</style>" + text('class="c"'), '<g font-variant="small-caps">' + text() + "</g>",
    '<g style="font-variant-caps:small-caps"><g>' + text() + "</g></g>", text('font-variant="petite-caps"'),
])
def test_small_caps_however_declared(convert: Convert, body: str) -> None:
    run = first(convert, body)
    assert (run.text, run.cap) == ("Abc", "small")


def test_small_caps_on_single_runs(convert: Convert) -> None:
    box = only_box(convert(text("", 'A<tspan font-variant="small-caps">b</tspan>c'))[1])
    assert [(run.text, run.cap) for run in box.runs] == [("A", None), ("b", "small"), ("c", None)]
    box = only_box(convert(text('font-variant="small-caps"', 'A<tspan font-variant="normal">b</tspan>c'))[1])
    assert [(run.text, run.cap) for run in box.runs] == [("A", "small"), ("b", None), ("c", "small")]


def test_all_small_caps_shows_every_letter_as_a_small_capital(convert: Convert) -> None:
    """DrawingML's small capitals leave capitals large: the characters are lower-cased so that all of them are drawn small."""
    for attributes in ('font-variant="all-small-caps"', 'style="font-variant-caps:all-small-caps"'):
        run = first(convert, text(attributes, "Abc DEF"))
        assert (run.text, run.cap) == ("abc def", "small")


@pytest.mark.parametrize("attributes", ['font-variant-caps="small-caps"', 'font-variant="normal"', 'style="font-variant-caps:normal"'])
def test_no_small_caps(convert: Convert, attributes: str) -> None:
    assert first(convert, text(attributes)).cap is None


# --- text.decoration ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("body,underline,strike", [
    (text('text-decoration="underline"'), "sng", None), (text('text-decoration="line-through"'), None, "sngStrike"),
    (text('text-decoration="underline line-through"'), "sng", "sngStrike"), (text('style="text-decoration:underline"'), "sng", None),
    (text('style="text-decoration-line:underline"'), "sng", None), (text('style="text-decoration-line:line-through"'), None, "sngStrike"),
    ("<style>.u{text-decoration-line:underline line-through}</style>" + text('class="u"'), "sng", "sngStrike"),
    ('<g text-decoration="underline">' + text() + "</g>", "sng", None), ('<g style="text-decoration:underline"><g>' + text() + "</g></g>", "sng", None),
    ('<g text-decoration="underline">' + text('text-decoration="line-through"') + "</g>", "sng", "sngStrike"),
    ('<g text-decoration="underline">' + text('text-decoration="none"') + "</g>", "sng", None),   # a decoration cannot be undone inside
    (text('text-decoration="none"'), None, None), (text('text-decoration="blink"'), None, None), (text('text-decoration-line="underline"'), None, None),
    (text('style="text-decoration:underline wavy"'), "wavy", None), (text('style="text-decoration:underline double"'), "dbl", None),
    (text('style="text-decoration-line:underline;text-decoration-style:dotted"'), "dotted", None),
    (text('style="text-decoration:underline dashed"'), "dash", None),
])
def test_decoration_lines(convert: Convert, body: str, underline: Optional[str], strike: Optional[str]) -> None:
    run = first(convert, body)
    assert (run.underline, run.strike) == (underline, strike)


def test_decoration_on_single_runs_and_inherited_by_runs(convert: Convert) -> None:
    box = only_box(convert(text("", 'A<tspan text-decoration="underline">B<tspan text-decoration="line-through">C</tspan></tspan>D'))[1])
    assert [(run.text, run.underline, run.strike) for run in box.runs] == [("A", None, None), ("B", "sng", None), ("C", "sng", "sngStrike"), ("D", None, None)]
    box = only_box(convert(text('text-decoration="underline"', 'A<tspan text-decoration="none">B</tspan>'))[1])
    assert [run.underline for run in box.runs] == ["sng", "sng"]


def test_the_colour_of_an_underline(convert: Convert) -> None:
    """The line has the fill of the declaring element; a colour given for the line is ignored, as Chromium ignores it on SVG text
    (``chromium_paint_probes``: 'text-decoration-color does nothing on SVG text'). More in ``test_text_paint_fixes``."""
    _, root = convert(text('fill="#000000" style="text-decoration:underline double blue"') + text('style="text-decoration:underline;text-decoration-color:#ff0000"', y=90))
    assert [shape.find(".//{*}rPr/{*}uFill") for shape in root.iter("{*}sp")] == [None, None]
    assert [box.runs[0].underline for box in boxes(root)] == ["dbl", "sng"]


# --- text.text-transform ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("value,source,shown", TRANSFORMS)
def test_text_transform_rewrites_the_characters(convert: Convert, value: str, source: str, shown: str) -> None:
    for body in (text(f'style="text-transform:{value}"', source), f"<style>.t{{text-transform:{value}}}</style>" + text('class="t"', source),
                 f'<g style="text-transform:{value}"><g>' + text("", source) + "</g></g>"):
        box = only_box(convert(body)[1])
        if value == "uppercase":   # a run property: the characters stay as typed (review round 1, T13)
            assert (box.text, [run.cap for run in box.runs]) == (source, ["all"])
        else:
            assert (box.text, [run.cap for run in box.runs]) == (shown, [None])


def test_text_transform_on_runs_and_across_them(convert: Convert) -> None:
    box = only_box(convert(text("", 'ab <tspan style="text-transform:uppercase">cd</tspan> ef'))[1])
    assert [(run.text, run.cap) for run in box.runs] == [("ab ", None), ("cd", "all"), (" ef", None)]
    box = only_box(convert(text('style="text-transform:capitalize"', 'one tw<tspan font-weight="bold">o three</tspan> four'))[1])
    assert [run.text for run in box.runs] == ["One Tw", "o Three", " Four"]   # a word that continues in the next run is not capitalised again
    box = only_box(convert(text('style="text-transform:uppercase"', 'ab<tspan style="text-transform:none">cd</tspan>'))[1])
    assert [(run.text, run.cap) for run in box.runs] == [("ab", "all"), ("cd", None)]


def test_text_transform_as_an_attribute_is_ignored_as_in_chromium(convert: Convert) -> None:
    assert only_box(convert(text('text-transform="uppercase"', "Abc def"))[1]).text == "Abc def"


def test_a_transformed_centred_text_stays_centred(convert: Convert) -> None:
    box = only_box(convert(text('style="text-transform:uppercase" text-anchor="middle"', "straße", x=200))[1])
    assert (box.text, box.runs[0].cap, box.algn, box.x + box.w / 2) == ("straße", "all", "ctr", pytest.approx(200, abs=0.06))


# --- text.fill-and-stroke -------------------------------------------------------------------------------------------

def test_outlined_text_has_no_fill(convert: Convert) -> None:
    for body in (text('fill="none" stroke="#0000ff" stroke-width="1"'), '<g fill="none" stroke="#0000ff">' + text() + "</g>",
                 text('style="fill:none;stroke:#0000ff"'), text('fill="transparent" stroke="#0000ff"')):
        run = first(convert, body)
        assert (run.no_fill, run.colour, run.outline_colour) == (True, None, "0000FF")


def test_a_filled_run_inside_an_outlined_text_and_the_reverse(convert: Convert) -> None:
    box = only_box(convert(text('fill="none" stroke="#0000ff"', 'Out<tspan fill="#ff0000">in</tspan>'))[1])
    assert [(run.text, run.no_fill, run.colour) for run in box.runs] == [("Out", True, None), ("in", False, "FF0000")]
    box = only_box(convert(text('fill="#ff0000" stroke="#0000ff"', 'In<tspan fill="none">out</tspan>'))[1])
    assert [(run.text, run.no_fill, run.colour) for run in box.runs] == [("In", False, "FF0000"), ("out", True, None)]


@pytest.mark.parametrize("fill", ["none", "transparent", "rgba(0,0,0,0)"])
def test_a_text_without_fill_and_stroke_is_not_drawn_black(convert: Convert, fill: str) -> None:
    run = first(convert, RECT + text(f'fill="{fill}"'))
    assert run.no_fill or run.alpha == 0


@pytest.mark.parametrize("body,colour", [
    (text('fill="currentColor" color="#0000ff"'), "0000FF"), ('<g color="blue">' + text('fill="currentColor"') + "</g>", "0000FF"),
    ('<g style="color:#ff0000"><g>' + text('style="fill:currentColor"') + "</g></g>", "FF0000"), (text('fill="currentColor"'), "000000"),
    ('<g color="green" fill="currentColor">' + text('color="red"') + "</g>", "FF0000"),   # the keyword is inherited, not the group's colour
    ('<g color="green" fill="currentColor">' + text() + "</g>", "008000"),
])
def test_fill_current_color(convert: Convert, body: str, colour: str) -> None:
    assert first(convert, body).colour == colour


def test_current_color_on_a_run_and_as_a_stroke(convert: Convert) -> None:
    box = only_box(convert(text('color="#00ff00"', 'A<tspan fill="currentColor">B</tspan><tspan color="#ff0000" fill="currentColor" stroke="currentColor">C</tspan>'))[1])
    assert [(run.text, run.colour, run.outline_colour) for run in box.runs] == [("A", None, None), ("B", "00FF00", None), ("C", "FF0000", "FF0000")]   # A: the default black, not written


@pytest.mark.parametrize("fill,colour,alpha", [("rgba(255,0,0,0.5)", "FF0000", 50000), ("#00ff0080", "00FF00", 50196), ("hsla(240,100%,50%,0.25)", "0000FF", 25000),
                                               ("rgb(0 0 255 / 40%)", "0000FF", 40000)])
def test_a_fill_with_an_alpha_channel(convert: Convert, fill: str, colour: str, alpha: int) -> None:
    run = first(convert, text(f'fill="{fill}"'))
    assert (run.colour, run.alpha) == (colour, pytest.approx(alpha, abs=1))
    run = first(convert, text(f'fill="{fill}" fill-opacity="0.5"'))
    assert run.alpha == pytest.approx(alpha / 2, abs=1)


# --- texts that are not displayed (rows nonrendered.*), anchors and slants ------------------------------------------------

@pytest.mark.parametrize("body", [
    text('visibility="hidden"'), text('display="none"'), text('style="display:none"'), text('visibility="collapse"'),
    '<g visibility="hidden">' + text() + "</g>", '<g style="display:none"><g>' + text() + "</g></g>", "<style>.h{visibility:hidden}</style>" + text('class="h"'),
    text("", '<tspan visibility="hidden">all</tspan>'),
])
def test_a_hidden_text_is_not_drawn(convert: Convert, body: str) -> None:
    assert boxes(convert(RECT + body)[1]) == []


def test_visible_inside_hidden_is_drawn(convert: Convert) -> None:
    assert only_box(convert('<g visibility="hidden">' + text('visibility="visible"') + "</g>")[1]).text == "Abc"


def test_a_hidden_run_keeps_its_room_and_a_run_that_is_not_displayed_takes_none(convert: Convert) -> None:
    box = only_box(convert(text('stroke="#ff0000"', 'A<tspan visibility="hidden">B</tspan>C'))[1])
    assert [(run.text, run.no_fill, run.outline_colour) for run in box.runs] == [("A", False, "FF0000"), ("B", True, None), ("C", False, "FF0000")]
    assert only_box(convert(text("", 'A<tspan display="none">B</tspan>C'))[1]).text == "AC"
    box = only_box(convert(text('visibility="hidden"', 'A<tspan visibility="visible">B</tspan>C'))[1])
    assert [(run.text, run.no_fill) for run in box.runs] == [("A", True), ("B", False), ("C", True)]


@pytest.mark.parametrize("body,algn,edge", [
    ('<g text-anchor="end"><text x="100" y="50" font-size="20" text-anchor="inherit">Hello</text></g>', "r", 1.0),
    ('<text x="100" y="50" font-size="20" text-anchor="inherit">Hello</text>', "l", 0.0),
    ('<text x="100" y="50" font-size="20"><tspan text-anchor="middle">Hello</tspan></text>', "ctr", 0.5),
    ('<g text-anchor="end"><text x="100" y="50" font-size="20"><tspan x="100" text-anchor="middle">Hello</tspan></text></g>', "ctr", 0.5),
    ('<g style="text-anchor:middle"><g><text x="100" y="50" font-size="20">Hello</text></g></g>', "ctr", 0.5),
])
def test_the_anchor_that_applies_to_the_first_character(convert: Convert, body: str, algn: str, edge: float) -> None:
    box = only_box(convert(body)[1])
    assert (box.algn, box.x + edge * box.w) == (algn, pytest.approx(100, abs=0.06))


@pytest.mark.parametrize("style,italic", [("oblique 10deg", True), ("oblique", True), ("italic", True), ("oblique -8deg", True), ("oblique 0deg", False), ("normal", False)])
def test_oblique_is_italic(convert: Convert, style: str, italic: bool) -> None:
    assert first(convert, text(f'font-style="{style}"')).italic is italic
    assert first(convert, text(f'style="font-style:{style}"')).italic is italic


def test_the_output_is_schema_valid(converter: Converter, tmp_path: Path) -> None:
    body = (text('style="text-decoration:underline wavy red;font:small-caps 12px Arial" fill="none" stroke="blue"', 'A<tspan visibility="hidden">B</tspan>')
            + text('fill="rgba(1,2,3,0.5)" text-decoration="line-through"', "C<tspan text-decoration='underline'>d</tspan>", y=100))
    assert xsd_findings(converter, tmp_path, body) == []
