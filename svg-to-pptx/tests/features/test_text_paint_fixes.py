"""Opacity (T7), unicode-bidi (T8), decoration colour (T11) and font-size expressions (T14) after review round 1.

Chromium's values are in ``chromium_paint_probes`` (reproduced by ``test_chromium_probes``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Optional, Tuple

import pytest
from lxml import etree

from conftest import Converted
from features.chromium_paint_probes import CALC_SIZES
from features.textkit import ASCENT, A, Box, boxes, only_box, xsd_findings
from svgpptx import ConversionWarning, Converter

Convert = Callable[..., Converted]
T = 'y="50" font-size="20" font-family="Arial"'
RLO, LRO, PDF = "\u202e", "\u202d", "\u202c"


def alphas(box: Box) -> List[Optional[int]]:
    return [run.alpha for run in box.runs]


def underline_fills(box: Box) -> List[Optional[Tuple[str, Optional[str]]]]:
    """Per run: the colour of ``a:uFill`` and its alpha, None when the underline follows the text."""
    found: List[Optional[Tuple[str, Optional[str]]]] = []
    for properties in box.element.iter(f"{A}rPr"):
        colour = properties.find(f"{A}uFill/{A}solidFill/{A}srgbClr")
        alpha = colour.find(f"{A}alpha") if colour is not None else None
        found.append(None if colour is None else (colour.get("val"), alpha.get("val") if alpha is not None else None))
    return found


# --- T7 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("declared", ['opacity="0.5"', 'style="opacity:0.5"', 'class="half"', 'opacity="50%"'])
def test_opacity_on_a_tspan_is_the_alpha_of_its_run(convert: Convert, declared: str) -> None:
    """Chromium paints the second H at half strength (probes 'opacity on a tspan', '... style', '... percentage')."""
    box = only_box(convert(f'<style>.half{{opacity:0.5}}</style><text x="10" {T} fill="#ff0000">H<tspan {declared}>H</tspan></text>')[1])
    assert (box.text, alphas(box)) == ("HH", [None, 50000])


@pytest.mark.parametrize("anchor", ["start", "middle", "end"])
def test_opacity_multiplies_down_the_tree_and_with_fill_opacity(convert: Convert, anchor: str) -> None:
    """Probe 'group opacity, fill-opacity and tspan opacity': 0.5 * 0.5 = 25 % and 0.5 * 0.5 * 0.5 = 12.5 %."""
    body = (f'<g opacity="0.5" transform="translate(5 5)"><text x="100" {T} text-anchor="{anchor}" fill="#ff0000" fill-opacity="0.5">H'
            '<tspan opacity="0.5" fill-opacity="0.5">H</tspan></text></g>')
    assert alphas(only_box(convert(body)[1])) == [25000, 12500]


def test_opacity_of_the_text_is_not_applied_twice(convert: Convert) -> None:
    """Probe 'opacity on the text and on a tspan': 50 % and 25 % (svg2ooxml writes the text's own opacity itself)."""
    box = only_box(convert(f'<text x="10" {T} fill="#ff0000" opacity="0.5">H<tspan opacity="0.5">H</tspan><tspan fill-opacity="0.2">H</tspan></text>')[1])
    assert alphas(box) == [50000, 25000, 10000]


def test_opacity_reaches_the_outline_and_every_gradient_stop(convert: Convert) -> None:
    gradient = '<linearGradient id="g"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f" stop-opacity="0.5"/></linearGradient>'
    box = only_box(convert(f'{gradient}<g opacity="0.5"><text x="10" {T} fill="url(#g)" stroke="#00ff00" stroke-opacity="0.4">Hello</text></g>')[1])
    stops = [stop.get("val") for stop in box.element.iterfind(f".//{A}rPr/{A}gradFill/{A}gsLst/{A}gs/{A}srgbClr/{A}alpha")]
    outline = box.element.find(f".//{A}rPr/{A}ln/{A}solidFill/{A}srgbClr/{A}alpha")
    assert stops == ["50000", "25000"] and outline.get("val") == "20000"


def test_a_fully_opaque_text_gets_no_alpha(convert: Convert) -> None:
    box = only_box(convert(f'<g opacity="1"><text x="10" {T} fill="#ff0000" opacity="1">H<tspan fill-opacity="100%">H</tspan></text></g>')[1])
    assert alphas(box) == [None, None]


# --- T11 ----------------------------------------------------------------------------------------------------------

def test_the_underline_keeps_the_colour_of_the_element_that_declares_it(convert: Convert) -> None:
    """Probe 'underline of the text runs under a blue tspan in the text's red'."""
    box = only_box(convert(f'<text x="10" {T} fill="#ff0000" text-decoration="underline">A<tspan fill="#0000ff">B</tspan></text>')[1])
    assert [(run.colour, run.underline) for run in box.runs] == [("FF0000", "sng"), ("0000FF", "sng")]
    assert underline_fills(box) == [None, ("FF0000", None)]


@pytest.mark.parametrize("declared", ['style="text-decoration:underline;text-decoration-color:#00ff00"', 'style="text-decoration:underline #00ff00"',
                                      'class="line"', 'text-decoration="underline" color="#00ff00" style="text-decoration-color:currentColor"'])
def test_text_decoration_color_is_ignored_as_in_chromium(convert: Convert, declared: str) -> None:
    """Probes 'text-decoration-color does nothing on SVG text', '... shorthand ...', '... currentColor ...'."""
    css = "<style>.line{text-decoration:underline;text-decoration-color:#00ff00}</style>"
    box = only_box(convert(f'{css}<text x="10" {T} fill="#ff0000" {declared}>AB</text>')[1])
    assert [(run.colour, run.underline) for run in box.runs] == [("FF0000", "sng")] and underline_fills(box) == [None]


def test_an_underline_declared_on_a_group_or_again_on_a_tspan(convert: Convert) -> None:
    """Probes 'underline declared on a group has the group's fill' and '... again on the tspan is the tspan's'."""
    group = only_box(convert(f'<g fill="#ff0000" text-decoration="underline"><text x="10" {T} fill="#0000ff">AB</text></g>')[1])
    assert underline_fills(group) == [("FF0000", None)]
    again = only_box(convert(f'<text x="10" {T} fill="#ff0000" text-decoration="underline">A<tspan fill="#0000ff" text-decoration="underline">B</tspan></text>')[1])
    assert underline_fills(again) == [None, None]


def test_a_tspan_that_adds_a_strike_takes_the_underline_over(convert: Convert) -> None:
    """Probe 'a tspan that adds a strike paints the underline it inherits in its own blue too'."""
    body = (f'<text x="10" {T} fill="#ff0000" fill-opacity="0.5" text-decoration="underline">A'
            '<tspan fill="#0000ff" fill-opacity="1" text-decoration="line-through">B</tspan></text>')
    box = only_box(convert(body)[1])
    assert [(run.underline, run.strike, run.alpha) for run in box.runs] == [("sng", None, 50000), ("sng", "sngStrike", None)]
    assert underline_fills(box) == [None, None]


def test_the_underline_has_the_opacity_of_the_element_that_declares_it(convert: Convert) -> None:
    """Probe 'the underline has the declaring element's fill-opacity': half red under an opaque blue B."""
    body = f'<text x="10" {T} fill="#ff0000" fill-opacity="0.5" text-decoration="underline">A<tspan fill="#0000ff" fill-opacity="1">B</tspan></text>'
    box = only_box(convert(body)[1])
    assert [run.alpha for run in box.runs] == [50000, None] and underline_fills(box) == [None, ("FF0000", "50000")]


# --- T8 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("declared", ['direction="rtl" unicode-bidi="bidi-override"', 'style="direction:rtl;unicode-bidi:bidi-override"',
                                      'class="back"', 'style="direction:rtl;unicode-bidi:isolate-override"'])
def test_an_override_is_written_as_formatting_characters_around_the_logical_text(convert: Convert, declared: str) -> None:
    """Chromium draws 'fed CBA' ending at x (probes 'bidi-override rtl ...'); the stored text stays 'ABC def'."""
    result, root = convert(f'<style>.back{{direction:rtl;unicode-bidi:bidi-override}}</style><text x="200" {T} {declared}>ABC def</text>')
    box = only_box(root)
    assert box.text == f"{RLO}ABC def{PDF}" and (box.algn, box.rtl) == ("r", "1")
    assert box.x + box.w == pytest.approx(200, abs=0.06) and box.w == pytest.approx(7 * 12, abs=0.06)   # the two characters take no room
    assert ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings


@pytest.mark.parametrize("anchor,edge", [("start", 1.0), ("middle", 0.5), ("end", 0.0)])
def test_an_overridden_text_keeps_its_anchor(convert: Convert, anchor: str, edge: float) -> None:
    box = only_box(convert(f'<g transform="translate(20 0)"><text x="180" {T} text-anchor="{anchor}" style="direction:rtl;unicode-bidi:bidi-override">ABC def</text></g>')[1])
    assert box.x + box.w * edge == pytest.approx(200, abs=0.06) and box.y + ASCENT * 20 == pytest.approx(50, abs=0.06)


def test_an_override_on_a_tspan_wraps_that_tspan_only(convert: Convert) -> None:
    """Probe 'override on a tspan': ab + EDC + fg."""
    box = only_box(convert(f'<text x="200" {T}>ab<tspan style="direction:rtl;unicode-bidi:bidi-override" fill="red">CDE</tspan>fg</text>')[1])
    assert [run.text for run in box.runs] == ["ab", f"{RLO}CDE{PDF}", "fg"] and (box.algn, box.rtl, box.x) == ("l", None, pytest.approx(200, abs=0.06))


def test_a_left_to_right_override_on_hebrew(convert: Convert) -> None:
    """Probe 'override ltr on Hebrew': the letters run left to right from x."""
    box = only_box(convert(f'<text x="200" {T} style="direction:ltr;unicode-bidi:bidi-override">אבג abc</text>')[1])
    assert box.text == f"{LRO}אבג abc{PDF}" and (box.algn, box.rtl, box.x) == ("l", None, pytest.approx(200, abs=0.06))


def test_embed_and_isolate_on_a_tspan_and_plaintext(convert: Convert) -> None:
    """Probes 'embed rtl on a tspan ...', 'isolate rtl ...', 'plaintext on a tspan does nothing', 'plaintext rtl ...'."""
    def stored(mode: str) -> str:
        return only_box(convert(f'<text x="200" {T}>ab<tspan style="direction:rtl;unicode-bidi:{mode}">CD.</tspan>fg</text>')[1]).text
    assert (stored("embed"), stored("isolate"), stored("plaintext")) == ("ab\u202bCD.\u202cfg", "ab\u2067CD.\u2069fg", "abCD.fg")
    plain = only_box(convert(f'<text x="200" {T} style="direction:rtl;unicode-bidi:plaintext">ABC def.</text>')[1])
    assert (plain.text, plain.algn, plain.rtl) == ("ABC def.", "r", None) and plain.x + plain.w == pytest.approx(200, abs=0.06)
    hebrew = only_box(convert(f'<text x="200" {T} style="unicode-bidi:plaintext">אבג abc.</text>')[1])
    assert (hebrew.algn, hebrew.rtl, hebrew.x) == ("l", "1", pytest.approx(200, abs=0.06))


@pytest.mark.parametrize("body", [
    f'<text x="10 60 110" {T} style="direction:rtl;unicode-bidi:bidi-override">abc</text>',
    f'<text x="10" {T}><tspan dx="0 5 5" unicode-bidi="bidi-override" direction="rtl">abc</tspan></text>',
    '<path id="p" d="M10 50H300"/><text><textPath href="#p"><tspan unicode-bidi="isolate-override" direction="rtl">abc</tspan></textPath></text>',
    f'<text x="10" {T} rotate="10" style="direction:rtl;unicode-bidi:bidi-override">abc</text>',
])
def test_an_override_on_glyphs_placed_one_by_one_is_reported(convert: Convert, body: str) -> None:
    result, _ = convert(body)
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings and "text.bidi-override" in result.stats["unsupported"]


def test_a_text_without_override_is_not_reported(convert: Convert) -> None:
    result, _ = convert(f'<text x="10 60 110" {T} unicode-bidi="embed">abc</text><text x="10" {T} unicode-bidi="bidi-override">abc</text>')
    assert "text.bidi-override" not in result.stats.get("unsupported", ())


# --- T14: font-size expressions -----------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes,size", CALC_SIZES)
def test_a_font_size_expression_is_evaluated(convert: Convert, attributes: str, size: Optional[float]) -> None:
    """Chromium's computed size (probes 'font-size expression ...'); an invalid expression leaves the inherited 20 px."""
    result, root = convert(f'<g font-size="20"><text x="10" y="100" {attributes}>H</text></g>')
    expected = 20 if size is None else size
    box = only_box(root)
    assert box.runs[0].size_pt == pytest.approx(expected * 0.75, abs=0.01) and box.y == pytest.approx(100 - ASCENT * expected, abs=0.06)
    assert "text.font-size-expression" not in result.stats.get("unsupported", ())


@pytest.mark.parametrize("where", ["text", "tspan", "class", "group"])
def test_an_expression_wherever_it_is_declared(convert: Convert, where: str) -> None:
    expression = "calc(10px + 1em)"
    body = {
        "text": f'<g font-size="20"><text x="10" y="100" font-size="50" style="font-size:{expression}">H</text></g>',   # em: the parent's size
        "tspan": f'<text x="10" y="100" font-size="20"><tspan style="font-size:{expression}">H</tspan></text>',
        "class": f'<style>.big{{font-size:{expression}}}</style><g font-size="20"><text x="10" y="100" class="big">H</text></g>',
        "group": f'<g font-size="20"><g style="font-size:{expression}" transform="translate(0 0)"><text x="10" y="100">H</text></g></g>',
    }[where]
    assert only_box(convert(body)[1]).runs[0].size_pt == pytest.approx(30 * 0.75, abs=0.01)


@pytest.mark.parametrize("expression", ["calc(10px + 1vw)", "calc(1vh * 3)", "var(--size)", "calc(var(--size) + 2px)"])
def test_an_expression_only_a_browser_can_evaluate_is_reported(convert: Convert, expression: str) -> None:
    result, root = convert(f'<g font-size="20"><text x="10" y="100" style="font-size:{expression}">H</text></g>')
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings and "text.font-size-expression" in result.stats["unsupported"]
    assert only_box(root).runs[0].size_pt == pytest.approx(15, abs=0.01)   # the inherited size, not svg2ooxml's 12 pt default


def test_the_new_run_properties_are_schema_valid(converter: Converter, tmp_path: Path) -> None:
    body = (f'<linearGradient id="g"><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f" stop-opacity="0.5"/></linearGradient>'
            f'<g opacity="0.5"><text x="10" {T} fill="#ff0000" stroke="#00f" stroke-opacity="0.3" text-decoration="underline">A<tspan fill="#0000ff" opacity="0.5">B</tspan></text>'
            f'<text x="10" y="90" fill="url(#g)" opacity="0.4">Grad</text></g>'
            f'<text x="200" y="130" style="direction:rtl;unicode-bidi:bidi-override">ABC <tspan unicode-bidi="isolate" direction="ltr">x.</tspan></text>'
            f'<text x="10" y="170" style="font-size:calc(1em + 4px)">calc</text>')
    assert xsd_findings(converter, tmp_path, body) == []


def test_frames_of_these_texts_stay_single(convert: Convert) -> None:
    root = convert(f'<text x="10" {T} opacity="0.5" text-decoration="underline">a<tspan opacity="0.5">b</tspan></text>')[1]
    assert len(boxes(root)) == 1 and isinstance(root, etree._Element)
