"""Rows text.anchor, text.tspan-lines, text.rotation, text.transformed, text.line-height, text.inline-size.

DrawingML numbers (px = EMU / 9525): a text becomes one ``wrap="none"`` frame with zero insets, anchored at the top
(``anchor="t"``) and aligned by ``a:pPr algn``. The frame's alignment edge sits on the SVG x, its top edge
``0.8 em`` above the SVG baseline y (Chromium's own text box for Arial starts 0.9 em above the baseline, so rendered ink
can sit up to 0.1 em lower than in the browser; rendered ink position is not verified in PowerPoint).
"""
from __future__ import annotations

import math
from typing import Callable

import pytest

from conftest import Converted
from features.textkit import ASCENT, LINE_HEIGHT, Box, boxes, only_box, px
from features.transform_math import apply, compose, rotate, skew_x, translate

TOL = 0.06
Convert = Callable[..., Converted]
ALGN = {"start": "l", "middle": "ctr", "end": "r"}


def edge(box: Box, anchor: str) -> float:
    """The x of the frame's alignment edge: left, centre or right."""
    return {"start": box.x, "middle": box.x + box.w / 2, "end": box.x + box.w}[anchor]


def check_anchor(box: Box, anchor: str, x: float = 100.0, y: float = 50.0, size_px: float = 20.0) -> None:
    """Alignment word, alignment edge on x, frame top 0.8 em above the baseline, frame 1.5 em high, no wrapping, no insets."""
    assert box.algn == ALGN[anchor]
    assert edge(box, anchor) == pytest.approx(x, abs=TOL)
    assert box.y == pytest.approx(y - ASCENT * size_px, abs=TOL)
    assert box.h == pytest.approx(LINE_HEIGHT * size_px, abs=TOL)
    assert (box.wrap, box.anchor, box.insets, box.rot) == ("none", "t", (0, 0, 0, 0), 0)


# --- text.anchor ------------------------------------------------------------------------------------

@pytest.mark.parametrize("anchor", ["start", "middle", "end"])
def test_text_anchor_attribute(convert: Convert, anchor: str) -> None:
    _, root = convert(f'<text x="100" y="50" font-size="20" text-anchor="{anchor}">Hello</text>')
    check_anchor(only_box(root), anchor)
    assert only_box(root).runs[0].size_pt == 15.0  # 20 px


def test_default_anchor_is_start(convert: Convert) -> None:
    _, root = convert('<text x="100" y="50" font-size="20">Hello</text>')
    check_anchor(only_box(root), "start")


@pytest.mark.parametrize("anchor", ["start", "middle", "end"])
def test_text_anchor_in_the_style_attribute(convert: Convert, anchor: str) -> None:
    _, root = convert(f'<text x="100" y="50" font-size="20" style="text-anchor:{anchor}">Hello</text>')
    check_anchor(only_box(root), anchor)


@pytest.mark.parametrize("anchor", ["start", "middle", "end"])
def test_text_anchor_from_a_style_sheet_class(convert: Convert, anchor: str) -> None:
    _, root = convert(f'<style>.a{{text-anchor:{anchor}}}</style><text class="a" x="100" y="50" font-size="20">Hello</text>')
    check_anchor(only_box(root), anchor)


@pytest.mark.parametrize("anchor", ["middle", "end"])
def test_text_anchor_inherited_from_a_group(convert: Convert, anchor: str) -> None:
    _, root = convert(f'<g text-anchor="{anchor}"><text x="100" y="50" font-size="20">Hello</text></g>')
    check_anchor(only_box(root), anchor)


def test_text_anchor_inherited_through_nested_groups_and_a_nested_svg(convert: Convert) -> None:
    _, root = convert('<g text-anchor="middle"><g><svg x="0" y="0" width="400" height="300"><text x="100" y="50" font-size="20">Deep</text></svg></g></g>')
    check_anchor(only_box(root), "middle")


def test_text_anchor_inherited_from_a_group_style_property(convert: Convert) -> None:
    _, root = convert('<g style="text-anchor:end"><text x="100" y="50" font-size="20">Hello</text></g>')
    check_anchor(only_box(root), "end")


def test_the_texts_own_anchor_beats_the_groups(convert: Convert) -> None:
    _, root = convert('<g text-anchor="end"><text x="100" y="50" font-size="20" text-anchor="start">Own</text></g>')
    check_anchor(only_box(root), "start")


def test_precedence_id_over_class_over_attribute(convert: Convert) -> None:
    body = '<style>.a{text-anchor:middle} #t{text-anchor:end}</style><text id="t" class="a" x="100" y="50" font-size="20">Id</text>'
    check_anchor(only_box(convert(body)[1]), "end")
    body = '<style>text{text-anchor:middle}</style><text text-anchor="end" x="100" y="50" font-size="20">Rule</text>'
    check_anchor(only_box(convert(body)[1]), "middle")  # a style rule outranks the presentation attribute
    body = '<text text-anchor="end" style="text-anchor:middle" x="100" y="50" font-size="20">Style</text>'
    check_anchor(only_box(convert(body)[1]), "middle")


def test_a_style_rule_on_the_text_beats_the_anchor_inherited_from_a_group(convert: Convert) -> None:
    _, root = convert('<style>text{text-anchor:middle}</style><g text-anchor="end"><text x="100" y="50" font-size="20">Rule</text></g>')
    check_anchor(only_box(root), "middle")


def test_anchor_keywords_are_case_insensitive_and_invalid_ones_fall_back_to_start(convert: Convert) -> None:
    check_anchor(only_box(convert('<text x="100" y="50" font-size="20" text-anchor="MIDDLE">Hello</text>')[1]), "middle")
    check_anchor(only_box(convert('<text x="100" y="50" font-size="20" text-anchor="bogus">Hello</text>')[1]), "start")


@pytest.mark.parametrize("anchor", ["start", "middle", "end"])
def test_stacked_lines_each_keep_the_anchor(convert: Convert, anchor: str) -> None:
    body = f'<text x="100" y="50" font-size="20" text-anchor="{anchor}"><tspan x="100" dy="0">Line one</tspan><tspan x="100" dy="24">Second</tspan></text>'
    first, second = boxes(convert(body)[1])
    check_anchor(first, anchor)
    check_anchor(second, anchor, y=74)


def test_anchor_under_a_translated_group_is_in_slide_coordinates(convert: Convert) -> None:
    _, root = convert('<g transform="translate(30,40)"><text x="100" y="50" font-size="20" text-anchor="middle">Hello</text></g>')
    check_anchor(only_box(root), "middle", x=130, y=90)


# --- text.tspan-lines -------------------------------------------------------------------------------

def test_lines_stacked_with_x_and_dy_are_one_box_per_line(convert: Convert) -> None:
    body = '<text x="100" y="50" font-size="20">L1<tspan x="100" dy="24">Line two</tspan><tspan x="100" dy="24">Third</tspan></text>'
    lines = boxes(convert(body)[1])
    assert [box.text for box in lines] == ["L1", "Line two", "Third"]
    for box, y in zip(lines, (50, 74, 98), strict=True):
        check_anchor(box, "start", y=y)


def test_stacked_lines_with_dy_in_em_use_the_font_size(convert: Convert) -> None:
    body = '<text x="100" y="50" font-size="20"><tspan x="100" dy="0">A</tspan><tspan x="100" dy="1.5em">B</tspan></text>'
    first, second = boxes(convert(body)[1])
    check_anchor(second, "start", y=80)  # 1.5 em of 20 px = 30 px


def test_stacked_lines_with_y_and_with_negative_dy(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20"><tspan x="10" y="50">A</tspan><tspan x="30" y="80">B</tspan><tspan x="50" dy="-10">C</tspan></text>'
    a, b, c = boxes(convert(body)[1])
    check_anchor(a, "start", x=10, y=50)
    check_anchor(b, "start", x=30, y=80)
    check_anchor(c, "start", x=50, y=70)


def test_stacked_lines_inherit_text_styling_and_override_it(convert: Convert) -> None:
    body = ('<text x="100" y="50" font-size="20" fill="#0000ff">L1<tspan x="100" dy="24">Two</tspan>'
            '<tspan x="100" dy="24" fill="#ff0000" font-weight="bold" font-size="30">Three</tspan></text>')
    one, two, three = boxes(convert(body)[1])
    assert [(r.runs[0].colour, r.runs[0].bold, r.runs[0].size_pt) for r in (one, two, three)] == [
        ("0000FF", False, 15.0), ("0000FF", False, 15.0), ("FF0000", True, 22.5)]
    check_anchor(three, "start", y=98, size_px=30)


def test_stacked_lines_with_the_font_size_inherited_from_a_group_or_a_style_sheet(convert: Convert) -> None:
    for body in ('<g font-size="20"><text x="100" y="50">A<tspan x="100" dy="1.2em">B</tspan></text></g>',
                 '<style>.t{font-size:20px}</style><text class="t" x="100" y="50">A<tspan x="100" dy="1.2em">B</tspan></text>'):
        first, second = boxes(convert(body)[1])
        check_anchor(first, "start")
        check_anchor(second, "start", y=74)


def test_an_inline_styled_span_inside_a_stacked_line_stays_one_box_of_runs(convert: Convert) -> None:
    body = ('<text x="100" y="50" font-size="20">First<tspan x="100" dy="24">Sec<tspan font-style="italic" fill="#ff0000">ond</tspan> line</tspan></text>')
    first, second = boxes(convert(body)[1])
    assert [(r.text, r.italic, r.colour) for r in second.runs] == [("Sec", False, None), ("ond", True, "FF0000"), (" line", False, None)]
    check_anchor(second, "start", y=74)


def test_a_blank_line_leaves_a_gap_and_is_not_drawn(convert: Convert) -> None:
    body = '<text x="100" y="50" font-size="20"><tspan x="100" dy="0">A</tspan><tspan x="100" dy="24"> </tspan><tspan x="100" dy="24">C</tspan></text>'
    first, third = boxes(convert(body)[1])
    check_anchor(first, "start")
    check_anchor(third, "start", y=98)


def test_indented_source_lines_do_not_add_characters(convert: Convert) -> None:
    body = '<text x="100" y="50" font-size="20">A\n   <tspan x="100" dy="24">B</tspan>\n   <tspan x="100" dy="24">C</tspan>\n</text>'
    assert [box.text for box in boxes(convert(body)[1])] == ["A", "B", "C"]


# --- text.rotation ----------------------------------------------------------------------------------

def check_rotation(box: Box, angle: float, expected_anchor: tuple, anchor: str = "start", size_px: float = 20.0) -> None:
    """The frame carries the clockwise angle and the SVG anchor point lands where the transform puts it."""
    assert box.rot == pytest.approx(angle % 360.0, abs=0.001)
    x, y = box.anchor_point(anchor, size_px)
    assert (x, y) == pytest.approx(expected_anchor, abs=0.1)


@pytest.mark.parametrize("angle,cx,cy", [(-90, 100, 150), (30, 100, 150), (90, 50, 60), (180, 200, 120), (45, 0, 0)])
def test_rotation_about_a_point_keeps_the_anchor_where_the_transform_puts_it(convert: Convert, angle: float, cx: float, cy: float) -> None:
    _, root = convert(f'<text x="100" y="150" font-size="20" transform="rotate({angle} {cx} {cy})">Hello</text>')
    (anchor,) = apply(rotate(angle, cx, cy), [(100, 150)])
    check_rotation(only_box(root), angle, anchor)


@pytest.mark.parametrize("anchor", ["middle", "end"])
def test_rotation_keeps_the_text_anchor(convert: Convert, anchor: str) -> None:
    _, root = convert(f'<text x="100" y="150" font-size="20" text-anchor="{anchor}" transform="rotate(-90 100 150)">Hello</text>')
    check_rotation(only_box(root), -90, (100, 150), anchor)
    assert only_box(root).algn == ALGN[anchor]


def test_rotation_written_as_translate_then_rotate(convert: Convert) -> None:
    _, root = convert('<text x="0" y="0" font-size="20" transform="translate(100,150) rotate(30)">Hello</text>')
    check_rotation(only_box(root), 30, (100, 150))


def test_rotation_set_on_a_group(convert: Convert) -> None:
    _, root = convert('<g transform="rotate(45 200 150)"><text x="200" y="150" font-size="20" text-anchor="middle">Hello</text></g>')
    check_rotation(only_box(root), 45, (200, 150), "middle")


def test_rotation_of_a_text_inside_a_translated_and_rotated_group(convert: Convert) -> None:
    _, root = convert('<g transform="translate(50 20) rotate(-90)"><text x="30" y="40" font-size="20">Hello</text></g>')
    (anchor,) = apply(compose(translate(50, 20), rotate(-90)), [(30, 40)])
    check_rotation(only_box(root), -90, anchor)


def test_rotated_axis_label_with_central_baseline_like_the_corpus(convert: Convert) -> None:
    """The shape of the y-axis labels of the corpus figures: rotate(-90), middle anchor, dominant-baseline central."""
    _, root = convert('<text x="264" y="147" text-anchor="middle" dominant-baseline="central" font-size="12" transform="rotate(-90 264 147)">Accuracy</text>')
    box = only_box(root)
    assert box.rot == pytest.approx(270.0, abs=0.001)
    assert box.algn == "ctr"
    # the text runs upwards: the frame is centred on the anchor along the text direction (the vertical centre of the frame is y=147)
    assert box.centre[1] == pytest.approx(147, abs=0.1)


def test_rotated_text_keeps_its_runs_and_leaves_no_internal_tag(convert: Convert) -> None:
    body = ('<text x="100" y="150" font-size="20" transform="rotate(-90 100 150)">A<tspan fill="#ff0000" font-style="italic">B</tspan> C</text>')
    box = only_box(convert(body)[1])
    assert [(r.text, r.italic, r.colour) for r in box.runs] == [("A", False, None), ("B", True, "FF0000"), (" C", False, None)]
    descriptions = [node.get("descr") for node in box.element.iter() if node.get("descr") is not None]
    assert descriptions == []
    assert "s2p-rot" not in "".join(run.text for run in box.runs)


def test_a_rotation_below_half_a_degree_is_not_applied(convert: Convert) -> None:
    _, root = convert('<text x="100" y="150" font-size="20" transform="rotate(0.2 100 150)">Hello</text>')
    box = only_box(root)
    assert box.rot == 0.0
    assert box.x == pytest.approx(100, abs=TOL)


# --- text.transformed (approximate) -----------------------------------------------------------------

def test_translate_moves_the_box(convert: Convert) -> None:
    _, root = convert('<text x="10" y="50" font-size="20" transform="translate(40 20)">Hello</text>')
    check_anchor(only_box(root), "start", x=50, y=70)


def test_uniform_scale_scales_font_size_and_position_exactly(convert: Convert) -> None:
    _, root = convert('<text x="10" y="50" font-size="20" transform="scale(2)">Hello</text>')
    box = only_box(root)
    assert box.runs[0].size_pt == pytest.approx(30.0, abs=0.01)  # 40 px
    check_anchor(box, "start", x=20, y=100, size_px=40)


def test_non_uniform_scale_uses_the_geometric_mean_size_and_bounds_the_error(convert: Convert) -> None:
    _, root = convert('<text x="10" y="50" font-size="20" transform="scale(2 3)">Hello</text>')
    box = only_box(root)
    size = box.runs[0].size_pt
    assert size == pytest.approx(15.0 * math.sqrt(2 * 3), abs=0.01)
    check_anchor(box, "start", x=20, y=150, size_px=px(size))
    # the glyphs cannot be stretched: relative to the browser (sx=2, sy=3) they are 22 % too wide and 18 % too short
    assert px(size) / 20 / 2 == pytest.approx(1.2247, abs=0.001)
    assert px(size) / 20 / 3 == pytest.approx(0.8165, abs=0.001)
    assert max(abs(px(size) / 20 / 2 - 1), abs(px(size) / 20 / 3 - 1)) < 0.25


def test_skew_keeps_the_anchor_and_loses_the_shear(convert: Convert) -> None:
    _, root = convert('<text x="10" y="50" font-size="20" transform="skewX(30)">Hello</text>')
    box = only_box(root)
    (anchor,) = apply(skew_x(30), [(10, 50)])
    assert box.rot == 0.0  # no shear is written, the box stays upright
    assert box.anchor_point("start", 20) == pytest.approx(anchor, abs=0.1)
    # error bound: a glyph top (0.72 em above the baseline) should lean right by tan(30 deg) * 0.72 em = 8.3 px
    assert math.tan(math.radians(30)) * 0.72 * 20 < 8.4


def test_matrix_with_shear_becomes_a_rotation_and_a_mean_size(convert: Convert) -> None:
    _, root = convert('<text x="10" y="50" font-size="20" transform="matrix(1 0.2 -0.2 1 30 10)">Hello</text>')
    box = only_box(root)
    angle = math.degrees(math.atan2(0.2, 1.0))
    assert box.rot == pytest.approx(angle, abs=0.01)
    assert box.runs[0].size_pt == pytest.approx(15.0 * math.sqrt(1 * 1 - (-0.2) * 0.2), abs=0.02)  # sqrt(|det|)
    (anchor,) = apply((1, 0.2, -0.2, 1, 30, 10), [(10, 50)])
    assert box.anchor_point("start", px(box.runs[0].size_pt)) == pytest.approx(anchor, abs=0.1)


# --- text.line-height / text.inline-size ------------------------------------------------------------

def test_line_height_has_no_effect_on_separately_positioned_lines(convert: Convert) -> None:
    body = '<text x="100" y="50" font-size="20" style="line-height:50px">a<tspan x="100" dy="1.2em">second</tspan></text>'
    first, second = boxes(convert(body)[1])
    check_anchor(first, "start")
    check_anchor(second, "start", y=74)  # Chromium: line-height does not move SVG 1.1 text either


def test_inline_size_is_ignored_like_the_reference_and_the_text_stays_one_line(convert: Convert) -> None:
    long_text = "This is a long wrapped text that should wrap in several lines"
    _, root = convert(f'<text x="100" y="50" font-size="20" style="inline-size:100px">{long_text}</text>')
    box = only_box(root)
    assert box.text == long_text
    assert (box.wrap, box.lines) == ("none", 1)
    check_anchor(box, "start")
