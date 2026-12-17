"""Rows text.tspan-inline-style, text.sub-superscript-dy, text.font-family, text.font-weight, text.font-style, text.alt-glyph.

One SVG ``text`` with inline tspans is one DrawingML text frame whose ``a:r`` runs carry the styling: ``sz`` in hundredths
of a point (px x 0.75), ``b``/``i`` flags, ``solidFill`` colour, ``latin`` typeface. Glyph rendering in PowerPoint is not verified here.
"""
from __future__ import annotations

from typing import Callable, List, Tuple

import pytest

from conftest import Converted
from features.textkit import Box, boxes, only_box, px

Convert = Callable[..., Converted]
RunKey = Tuple[str, float, bool, bool, str]


def summary(box: Box) -> List[RunKey]:
    """(text, size pt, bold, italic, colour) of every run."""
    return [(r.text, r.size_pt, r.bold, r.italic, r.colour) for r in box.runs]


def first_run(convert: Convert, attributes: str, content: str = "Abc", wrapper: str = "@@") -> "object":
    _, root = convert(wrapper.replace("@@", f'<text x="10" y="50" font-size="20" {attributes}>{content}</text>'))
    return only_box(root).runs[0]


# --- text.tspan-inline-style ------------------------------------------------------------------------

def test_inline_tspans_with_own_fill_weight_style_and_size_are_runs_of_one_box(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20">Pre <tspan fill="#ff0000" font-weight="bold" font-style="italic" font-size="30">mid</tspan> post</text>'
    box = only_box(convert(body)[1])
    assert box.lines == 1
    assert summary(box) == [("Pre ", 15.0, False, False, None), ("mid", 22.5, True, True, "FF0000"), (" post", 15.0, False, False, None)]


def test_nested_tspans_resolve_style_down_the_nesting(convert: Convert) -> None:
    body = ('<text x="10" y="50" font-size="20">Pre <tspan fill="#ff0000" font-weight="bold" font-style="italic" font-size="30">'
            'mid <tspan fill="#008000" font-size="10">inner</tspan> back</tspan></text>')
    box = only_box(convert(body)[1])
    assert summary(box) == [("Pre ", 15.0, False, False, None), ("mid ", 22.5, True, True, "FF0000"),
                            ("inner", 7.5, True, True, "008000"), (" back", 22.5, True, True, "FF0000")]


def test_three_levels_of_nesting_keep_every_character_in_order(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20"><tspan>a<tspan font-style="italic">b<tspan font-weight="bold">c</tspan>d</tspan>e</tspan></text>'
    box = only_box(convert(body)[1])
    assert [(r.text, r.italic, r.bold) for r in box.runs] == [("a", False, False), ("b", True, False), ("c", True, True), ("d", True, False), ("e", False, False)]


def test_tspan_size_in_percent_is_relative_to_the_parent(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20">A<tspan font-size="50%">B</tspan><tspan font-size="150%">C</tspan></text>'
    assert [r.size_pt for r in only_box(convert(body)[1]).runs] == [15.0, 7.5, 22.5]


def test_tspan_styling_from_the_style_attribute_and_a_class(convert: Convert) -> None:
    body = ('<style>.hot{fill:#ff0000;font-weight:700}</style>'
            '<text x="10" y="50" font-size="20">A<tspan style="fill:#0000ff;font-style:italic">B</tspan><tspan class="hot">C</tspan></text>')
    assert summary(only_box(convert(body)[1])) == [("A", 15.0, False, False, None), ("B", 15.0, False, True, "0000FF"), ("C", 15.0, True, False, "FF0000")]


def test_text_styling_is_inherited_by_tspans_and_can_be_switched_off(convert: Convert) -> None:
    body = '<g font-weight="bold" fill="#336699"><text x="10" y="50" font-size="20">A<tspan font-weight="normal">B</tspan><tspan fill="#ff0000">C</tspan></text></g>'
    assert summary(only_box(convert(body)[1])) == [("A", 15.0, True, False, "336699"), ("B", 15.0, False, False, "336699"), ("C", 15.0, True, False, "FF0000")]


def test_tspan_font_family_is_a_run_property(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20" font-family="Arial">A<tspan font-family="Courier New">B</tspan></text>')[1])
    assert [(r.text, r.latin) for r in box.runs] == [("A", "Arial"), ("B", "Courier New")]


def test_runs_of_a_centred_text_stay_in_one_centred_box(convert: Convert) -> None:
    box = only_box(convert('<text x="100" y="50" font-size="20" text-anchor="middle">A<tspan font-weight="bold">B</tspan>C</text>')[1])
    assert (box.algn, box.lines) == ("ctr", 1)
    assert box.x + box.w / 2 == pytest.approx(100, abs=0.06)
    assert box.text == "ABC"


# --- text.sub-superscript-dy: a dy inside a line is the exact rise of the run -------------------------
# Chromium's positions for these are in chromium_text_probes.INLINE_RISES; more baselines in test_text_baseline.py.

SHRINK = 0.62  # a renderer draws a shifted run at this share of its nominal size (svgpptx.text_runs.SCRIPT_AUTO_SHRINK)


def rise(pixels: float, size: float = 20) -> int:
    """``a:rPr baseline`` of a run of the given px size raised by some px: a share of the nominal size, real / SHRINK."""
    return round(pixels / size * SHRINK * 100_000)


def test_a_dy_shifted_tspan_is_a_native_subscript_run_in_one_box(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20">E<tspan dy="5" font-size="12">2</tspan></text>')[1])
    assert [(r.text, r.baseline) for r in box.runs] == [("E", None), ("2", rise(-5, 12))]
    assert box.lines == 1


def test_a_negative_dy_is_a_superscript_and_a_later_dy_that_shifts_back_is_plain_again(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20">x<tspan dy="-6" font-size="12">2</tspan><tspan dy="6"> + y</tspan></text>')[1])
    assert [(r.text, r.baseline) for r in box.runs] == [("x", None), ("2", rise(6, 12)), (" + y", None)]


def test_dy_adds_up_along_the_text(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20">a<tspan dy="5">b</tspan><tspan dy="-5">c</tspan><tspan dy="-5">d</tspan></text>')[1])
    assert [(r.text, r.baseline) for r in box.runs] == [("a", None), ("b", rise(-5)), ("c", None), ("d", rise(5))]


def test_dy_in_em_is_relative_to_the_font_size(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20">a<tspan dy="0.3em">b</tspan></text>')[1])
    assert [(r.text, r.baseline) for r in box.runs] == [("a", None), ("b", rise(-6))]
    box = only_box(convert('<text x="10" y="50" font-size="20">a<tspan dy="0.5em" font-size="10">b</tspan></text>')[1])
    assert [(r.text, r.baseline) for r in box.runs] == [("a", None), ("b", rise(-5, 10))]   # the em of the tspan


def test_script_run_size_compensates_the_renderers_automatic_shrink_within_five_percent(convert: Convert) -> None:
    """The run is written larger by 1/0.62 because PowerPoint and LibreOffice shrink a baseline-shifted run; ink size is not verified."""
    box = only_box(convert('<text x="10" y="50" font-size="20">E<tspan dy="5" font-size="12">2</tspan></text>')[1])
    written = box.runs[1].size_pt
    assert written == 14.52
    assert written * SHRINK == pytest.approx(12 * 0.75, abs=0.01)  # drawn at the SVG's 9 pt if the renderer shrinks by 0.62
    assert box.runs[0].size_pt == 15.0


@pytest.mark.parametrize("dy", [1, 5, 12, -1, -12, 0.4, -30])
def test_the_shift_is_the_dy_itself(convert: Convert, dy: float) -> None:
    """baseline x nominal size = the dy: the run moves by what the SVG says (it was a fixed -25 % / +30 % before)."""
    box = only_box(convert(f'<text x="10" y="50" font-size="20">a<tspan dy="{dy}">b</tspan></text>')[1])
    run = box.runs[1]
    assert run.baseline == rise(-dy)
    assert run.baseline / 100_000 * px(run.size_pt) == pytest.approx(-dy, abs=0.01)


def test_the_alignment_of_a_text_with_a_script_run_is_kept(convert: Convert) -> None:
    box = only_box(convert('<text x="100" y="50" font-size="20" text-anchor="middle">E<tspan dy="5" font-size="12">2</tspan> end</text>')[1])
    assert (box.algn, box.lines) == ("ctr", 1)
    assert box.x + box.w / 2 == pytest.approx(100, abs=0.06)
    assert box.y == pytest.approx(50 - 0.8 * 20, abs=0.06)


def test_a_script_run_between_plain_text_keeps_the_formula_in_order(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20">e<tspan dy="-8" font-size="14">-(<tspan font-style="italic">x</tspan>/2)</tspan><tspan dy="8">!</tspan></text>'
    box = only_box(convert(body)[1])
    assert box.text == "e-(x/2)!"
    assert [(r.text, r.baseline) for r in box.runs] == [("e", None), ("-(", rise(8, 14)), ("x", rise(8, 14)), ("/2)", rise(8, 14)), ("!", None)]


# --- text.font-family (approximate: first family only) ----------------------------------------------

@pytest.mark.parametrize("family,typeface", [
    ("Helvetica, Arial, sans-serif", "Helvetica"),
    ("'Times New Roman', serif", "Times New Roman"),
    ("&quot;Open Sans&quot;, sans-serif", "Open Sans"),
    ("Inter, 'Helvetica Neue', Arial, sans-serif", "Inter"),
    ("NoSuchFontXYZ", "NoSuchFontXYZ"),
    ("Georgia", "Georgia"),
    ("system-ui, Arial", "system-ui"),
])
def test_the_first_family_of_the_list_becomes_the_latin_typeface(convert: Convert, family: str, typeface: str) -> None:
    assert first_run(convert, f'font-family="{family}"').latin == typeface


@pytest.mark.parametrize("family,typeface", [("serif", "Times New Roman"), ("sans-serif", "Arial"), ("monospace", "Courier New"),
                                             ("cursive", "Comic Sans MS"), ("fantasy", "Impact")])
def test_a_generic_family_maps_to_a_common_font(convert: Convert, family: str, typeface: str) -> None:
    assert first_run(convert, f'font-family="{family}"').latin == typeface


def test_font_family_from_style_attribute_style_sheet_and_group(convert: Convert) -> None:
    assert first_run(convert, 'style="font-family:Georgia,serif"').latin == "Georgia"
    assert first_run(convert, "", wrapper='<style>text{font-family:Courier New}</style>@@').latin == "Courier New"
    assert first_run(convert, "", wrapper='<g font-family="Georgia">@@</g>').latin == "Georgia"


def test_a_text_without_font_family_names_no_typeface(convert: Convert) -> None:
    """The slide theme's font applies (Arial in this package); the browser would use its serif default."""
    assert first_run(convert, "").latin is None


# --- text.font-weight (approximate: DrawingML has a bold flag only) ---------------------------------

@pytest.mark.parametrize("weight,bold", [("normal", False), ("bold", True), ("bolder", True), ("lighter", False), ("100", False), ("300", False),
                                         ("400", False), ("500", False), ("600", True), ("700", True), ("900", True), ("1000", True), ("junk", False)])
def test_font_weight_becomes_the_bold_flag(convert: Convert, weight: str, bold: bool) -> None:
    assert first_run(convert, f'font-weight="{weight}"').bold is bold


def test_font_weight_from_style_attribute_style_sheet_and_group(convert: Convert) -> None:
    assert first_run(convert, 'style="font-weight:bold"').bold
    assert first_run(convert, 'class="b"', wrapper="<style>.b{font-weight:700}</style>@@").bold
    assert first_run(convert, "", wrapper='<g font-weight="bold">@@</g>').bold


def test_relative_weights_follow_the_parent(convert: Convert) -> None:
    body = '<g font-weight="bold"><text x="10" y="50" font-size="20">A<tspan font-weight="bolder">B</tspan><tspan font-weight="lighter">C</tspan><tspan font-weight="normal">D</tspan></text></g>'
    assert [r.bold for r in only_box(convert(body)[1]).runs] == [True, True, False, False]


def test_weight_quantisation_error_is_at_most_three_steps(convert: Convert) -> None:
    """Weights are quantised to regular (400) or bold (700): the largest distance to the nearest of the two is 300 (weight 100)."""
    targets = {w: (700 if first_run(convert, f'font-weight="{w}"').bold else 400) for w in range(100, 1000, 100)}
    assert max(abs(w - t) for w, t in targets.items()) == 300


def test_semi_bold_weight_is_bold_in_a_style_sheet_too(convert: Convert) -> None:
    assert first_run(convert, 'class="s"', wrapper="<style>.s{font-weight:600}</style>@@").bold


# --- text.font-style --------------------------------------------------------------------------------

@pytest.mark.parametrize("value,italic", [("italic", True), ("oblique", True), ("normal", False)])
def test_font_style_becomes_the_italic_flag(convert: Convert, value: str, italic: bool) -> None:
    assert first_run(convert, f'font-style="{value}"').italic is italic


def test_font_style_from_style_attribute_style_sheet_and_group_and_overridden_by_a_tspan(convert: Convert) -> None:
    assert first_run(convert, 'style="font-style:italic"').italic
    assert first_run(convert, 'class="i"', wrapper="<style>.i{font-style:italic}</style>@@").italic
    body = '<g font-style="italic"><text x="10" y="50" font-size="20">A<tspan font-style="normal">B</tspan></text></g>'
    assert [r.italic for r in only_box(convert(body)[1]).runs] == [True, False]


# --- text.alt-glyph (approximate: the element's characters, no alternate glyph) ---------------------

def test_alt_glyph_content_is_drawn_as_an_ordinary_run(convert: Convert) -> None:
    box = only_box(convert('<text x="100" y="50" font-size="20">A<altGlyph glyphRef="x">B</altGlyph>C</text>')[1])
    assert box.text == "ABC"
    assert box.lines == 1
    assert box.x == pytest.approx(100, abs=0.06)
    assert px(box.runs[1].size_pt) == pytest.approx(20, abs=0.01)


def test_a_text_made_only_of_an_alt_glyph_keeps_its_characters(convert: Convert) -> None:
    assert only_box(convert('<text x="10" y="50" font-size="20"><altGlyph glyphRef="x">B</altGlyph></text>')[1]).text == "B"
    assert len(boxes(convert('<text x="10" y="50" font-size="20"><altGlyph glyphRef="x">B</altGlyph></text>')[1])) == 1
