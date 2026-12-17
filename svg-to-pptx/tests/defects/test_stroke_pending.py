"""Stroke rows still pending: what works today (plain tests) and what does not (strict xfail, "D-candidate").

Rows: stroke.paint, stroke.width, stroke.dasharray, stroke.dashoffset, stroke.linecap, stroke.linejoin, stroke.miterlimit, stroke.path-length.
One defect (D-S1) touches several of them: a stroke inherited from a group is lost or its style ignored as soon as the element sets
its own stroke-width, stroke-linecap, stroke-linejoin or stroke-dasharray (also in the unmodified svg2ooxml 0.8.2).
"""
from __future__ import annotations

import math
from typing import Callable

import pytest

from conftest import Converted, shapes
from features.paintkit import dash_disagreement, outline

Convert = Callable[..., Converted]
PATH = 'd="M20 50 L200 50 L200 120" fill="none"'
DIAGONAL = math.sqrt((400**2 + 300**2) / 2)  # the length a percentage refers to in a 400 x 300 viewport


def stroked(convert: Convert, attributes: str, body: str = "", defs: str = ""):
    """Outline of one path carrying ``attributes`` (stroke #000, width 4 unless they say otherwise)."""
    base = "".join(f' {name}="{value}"' for name, value in (("stroke", "#000"), ("stroke-width", "4")) if f" {name}=" not in f" {attributes}")
    _, root = convert(f"{body}<path {PATH}{base} {attributes}/>", defs=defs)
    return outline(shapes(root)[-1])


# --- stroke.paint ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes, kind, colour", [
    ('stroke="#f00"', "solid", (255, 0, 0)), ('stroke="rgb(0,0,255)"', "solid", (0, 0, 255)), ('stroke="none"', "none", None),
    ('stroke="red" style="stroke:#00f"', "solid", (0, 0, 255)), ('stroke="currentColor" color="#0a0"', "solid", (0, 170, 0)),
])
def test_stroke_paint_without_an_explicit_width(convert: Convert, attributes: str, kind: str, colour) -> None:
    _, root = convert(f"<path {PATH} {attributes}/>")
    line = outline(shapes(root)[0])
    assert (line.kind, line.colour) == (kind, colour)


def test_no_stroke_attribute_means_no_outline(convert: Convert) -> None:
    _, root = convert(f"<path {PATH}/>")
    assert outline(shapes(root)[0]).kind == "none"


def test_stroke_is_inherited_from_a_group_and_a_child_can_replace_or_remove_it(convert: Convert) -> None:
    body = ('<g stroke="#f00" fill="none"><path d="M10 10 L100 10"/><path d="M10 30 L100 30" stroke="#00f"/><path d="M10 50 L100 50" stroke="none"/></g>')
    _, root = convert(body)
    assert [(outline(s).kind, outline(s).colour) for s in shapes(root)] == [("solid", (255, 0, 0)), ("solid", (0, 0, 255)), ("none", None)]


@pytest.mark.xfail(strict=True, reason="D-candidate: stroke=\"currentColor\" together with an explicit stroke-width drops the stroke altogether (works without a width)")
@pytest.mark.parametrize("attributes", ['stroke="currentColor" color="#0a0" stroke-width="4"', 'stroke="currentColor" stroke-width="2"'])
def test_current_color_stroke_with_a_width(convert: Convert, attributes: str) -> None:
    line = stroked(convert, attributes)
    assert line.kind == "solid" and line.colour in ((0, 170, 0), (0, 0, 0))


@pytest.mark.xfail(strict=True, reason="D-candidate: stroke=\"transparent\" without a stroke-width is painted opaque black (with a width the stroke is dropped, by the currentColor defect below)")
def test_a_transparent_stroke_paints_nothing(convert: Convert) -> None:
    _, root = convert(f'<path {PATH} stroke="transparent"/>')
    line = outline(shapes(root)[0])
    assert line.kind == "none" or line.alpha == 0.0


@pytest.mark.xfail(strict=True, reason="D-candidate: the alpha of rgba()/#rrggbbaa/hsla() strokes is dropped (stroke painted opaque)")
@pytest.mark.parametrize("value", ["rgba(0,0,255,0.5)", "#0000ff80", "hsla(240,100%,50%,0.5)"])
def test_the_alpha_of_a_stroke_colour(convert: Convert, value: str) -> None:
    assert stroked(convert, f'stroke="{value}"').alpha == pytest.approx(0.5, abs=0.01)


@pytest.mark.xfail(strict=True, reason="D-candidate: the fallback colour of a missing stroke paint server is ignored; Chromium strokes with it")
def test_a_missing_stroke_server_with_a_fallback(convert: Convert) -> None:
    assert stroked(convert, 'stroke="url(#missing) #0f0"').colour == (0, 255, 0)


# --- stroke.width ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, px", [("4", 4.0), ("2px", 2.0), ("1.5pt", 2.0), ("1mm", 1000 / 27.0 * 0.0 + 3.7795275), ("0.1in", 9.6), ("2em", 32.0),
                                       (".5", 0.5), ("abc", 1.0), ("-2", 1.0)])
def test_stroke_width_units_and_invalid_values(convert: Convert, value: str, px: float) -> None:
    """em is 16 px here; an invalid or negative width falls back to the default 1 px."""
    _, root = convert(f'<path {PATH} stroke="#000" stroke-width="{value}"/>')
    assert outline(shapes(root)[0]).width == pytest.approx(px, abs=0.01)


def test_stroke_width_default_is_one_pixel_and_scales_with_the_group(convert: Convert) -> None:
    _, root = convert(f'<path {PATH} stroke="#000"/><g transform="scale(2)"><path {PATH} stroke="#000" stroke-width="2"/></g>')
    assert [outline(s).width for s in shapes(root)] == pytest.approx([1.0, 4.0])


def test_a_non_uniform_scale_gives_one_width_the_geometric_mean_of_the_scales(convert: Convert) -> None:
    """DrawingML has one width; SVG strokes 6 px across a vertical run and 2 px across a horizontal one for scale(3 1)."""
    _, root = convert(f'<g transform="scale(3 1)"><path {PATH} stroke="#000" stroke-width="2"/></g>')
    assert outline(shapes(root)[0]).width == pytest.approx(2 * math.sqrt(3), abs=0.01)


@pytest.mark.xfail(strict=True, reason="D-candidate: stroke-width 0 becomes a 1 EMU outline (a hairline in PowerPoint); SVG draws no stroke")
def test_a_zero_width_stroke_is_no_stroke(convert: Convert) -> None:
    _, root = convert(f'<path {PATH} stroke="#000" stroke-width="0"/>')
    assert outline(shapes(root)[0]).kind == "none"


@pytest.mark.xfail(strict=True, reason="D-candidate: stroke-width in % is read as a plain number of pixels (5% gives 5 px); the reference is the normalised viewport diagonal")
def test_a_percentage_width_refers_to_the_viewport_diagonal(convert: Convert) -> None:
    _, root = convert(f'<path {PATH} stroke="#000" stroke-width="5%"/>')
    assert outline(shapes(root)[0]).width == pytest.approx(0.05 * DIAGONAL, abs=0.05)


# --- stroke.dasharray --------------------------------------------------------------------------------------

@pytest.mark.parametrize("array", ["4 2", "4,2", "4", "4 2 1", "10 4 2 4", "3,2", "2mm 1mm", "5 5 5 5 5 5 5 5 5 5 5 5", "6 3.5"])
def test_dash_lists_including_odd_counts_and_other_separators(convert: Convert, array: str) -> None:
    line = stroked(convert, f'stroke-dasharray="{array}"')
    lengths = [float(v) if not v.endswith("mm") else float(v[:-2]) * 96 / 25.4 for v in array.replace(",", " ").split()]
    assert dash_disagreement(line.dashes, lengths, 0) == []


@pytest.mark.parametrize("attributes", ["", 'stroke-dasharray="none"', 'stroke-dasharray="0"', 'stroke-dasharray="0 0"'])
def test_solid_lines(convert: Convert, attributes: str) -> None:
    assert stroked(convert, attributes).dashes == ()


def test_dashes_follow_the_style_attribute_and_do_not_depend_on_the_width(convert: Convert) -> None:
    for width in (1, 2, 6):
        line = stroked(convert, f'stroke-width="{width}" stroke-dasharray="4 2" style="stroke-dasharray:10 5"')
        assert dash_disagreement(line.dashes, [10, 5], 0) == [], width


@pytest.mark.xfail(strict=True, reason="D-candidate: zero entries are dropped from the list (4 0 -> 4 4, 0 4 -> 4 4); SVG draws a solid line for 4 0 and nothing for 0 4 with butt caps")
@pytest.mark.parametrize("array", ["4 0", "0 4", "4 0 2 3"])
def test_zero_length_dashes_and_gaps(convert: Convert, array: str) -> None:
    line = stroked(convert, f'stroke-dasharray="{array}"')
    assert dash_disagreement(line.dashes, [float(v) for v in array.split()], 0) == []


@pytest.mark.parametrize("array", ["-1 2", "4 -2"])
def test_a_negative_dash_makes_the_list_invalid(convert: Convert, array: str) -> None:
    """svg2ooxml uses a negative entry as its absolute value; SVG ignores the whole list (solid line). Fixed by ``dashes._drop_invalid`` (R1)."""
    assert stroked(convert, f'stroke-dasharray="{array}"').dashes == ()


@pytest.mark.xfail(strict=True, reason="D-candidate: a percentage dash is read as a plain number (10% -> 10 px); the reference is the normalised viewport diagonal (35.4 px)")
def test_percentage_dashes(convert: Convert) -> None:
    line = stroked(convert, 'stroke-dasharray="10%"')
    assert dash_disagreement(line.dashes, [0.1 * DIAGONAL], 0) == []


@pytest.mark.xfail(strict=True, reason="D-candidate: dash lengths are not scaled by a transform (scale(2) draws 6 3 as 6 px / 3 px of a 4 px line instead of 12 / 6)")
def test_dashes_scale_with_the_transform(convert: Convert) -> None:
    _, root = convert(f'<g transform="scale(2)"><path {PATH} stroke="#000" stroke-width="2" stroke-dasharray="6 3"/></g>')
    line = outline(shapes(root)[0])
    assert line.width == pytest.approx(4.0) and dash_disagreement(line.dashes, [12, 6], 0) == []


# --- stroke.linecap ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes, cap", [
    ("", "flat"), ('stroke-linecap="butt"', "flat"), ('stroke-linecap="round"', "rnd"), ('stroke-linecap="square"', "sq"),
    ('stroke-linecap="bogus"', "flat"), ('style="stroke-linecap:round"', "rnd"), ('stroke-linecap="butt" style="stroke-linecap:square"', "sq"),
])
def test_linecap(convert: Convert, attributes: str, cap: str) -> None:
    assert stroked(convert, attributes).cap == cap


def test_linecap_inherited_from_a_group_and_from_a_class(convert: Convert) -> None:
    body = ('<style>.r{stroke-linecap:round}</style><g stroke="#000" stroke-width="3" stroke-linecap="square" fill="none"><path d="M10 10 L100 10"/>'
            '<path class="r" stroke="#000" d="M10 40 L100 40"/></g>')
    _, root = convert(body)
    assert [outline(shape).cap for shape in shapes(root)] == ["sq", "rnd"]


# --- stroke.linejoin ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes, join", [
    ("", "miter"), ('stroke-linejoin="miter"', "miter"), ('stroke-linejoin="round"', "round"), ('stroke-linejoin="bevel"', "bevel"),
    ('stroke-linejoin="miter-clip"', "miter"), ('stroke-linejoin="arcs"', "miter"), ('stroke-linejoin="bogus"', "miter"),
    ('style="stroke-linejoin:bevel"', "bevel"), ('stroke-linejoin="round" style="stroke-linejoin:bevel"', "bevel"),
])
def test_linejoin_kind(convert: Convert, attributes: str, join: str) -> None:
    """SVG 2 ``miter-clip`` and ``arcs`` fall back to miter (Chromium draws both like miter here)."""
    assert stroked(convert, attributes).join == join


def test_linejoin_on_shapes_with_their_own_stroke(convert: Convert) -> None:
    body = ('<style>.b{stroke-linejoin:bevel}</style><rect x="10" y="10" width="50" height="30" fill="none" stroke="#000" stroke-width="3" stroke-linejoin="round"/>'
            '<polygon points="80,10 130,10 105,50" fill="none" stroke="#000" stroke-width="3" class="b"/>')
    _, root = convert(body)
    assert [outline(shape).join for shape in shapes(root)] == ["round", "bevel"]


# --- stroke.dashoffset -------------------------------------------------------------------------------------

@pytest.mark.parametrize("array, offset", [
    ("8 4", 0), ("8 4", 3), ("8 4", -3), ("8 4", 10), ("8 4", 30), ("8 4", -30), ("8 4", 12), ("8 4", 0.5), ("4", 1), ("4 2 1", 2), ("4 2 1", -1.5),
    ("6,3", 4), ("10 4 2 4", 11), ("10 4 2 4", -7),
])
def test_dash_offset_shifts_the_pattern(convert: Convert, array: str, offset: float) -> None:
    """The dash list is compared with the SVG rule (pattern started ``offset`` units in) along 120 px of the line."""
    line = stroked(convert, f'stroke-dasharray="{array}" stroke-dashoffset="{offset}"')
    assert dash_disagreement(line.dashes, [float(v) for v in array.replace(",", " ").split()], offset) == []


def test_dash_offset_from_a_style_and_for_any_stroke_width(convert: Convert) -> None:
    assert dash_disagreement(stroked(convert, 'stroke-dasharray="8 4" style="stroke-dashoffset:5px"').dashes, [8, 4], 5) == []
    for width in (1, 2, 6):
        line = stroked(convert, f'stroke-width="{width}" stroke-dasharray="8 4" stroke-dashoffset="3"')
        assert dash_disagreement(line.dashes, [8, 4], 3) == [], width


# --- stroke.miterlimit -------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes", ['stroke-linejoin="round"', 'stroke-linejoin="bevel"'])
def test_round_and_bevel_joins_carry_no_limit(convert: Convert, attributes: str) -> None:
    assert stroked(convert, attributes).miter_limit is None


@pytest.mark.xfail(strict=True, reason="D-candidate: a:miter lim is written as limit x 1000 (miterlimit 4 -> 4000, i.e. 4%); ST_PositivePercentage wants limit x 100000 (400000 = 400%, PowerPoint's own default is 800000)")
@pytest.mark.parametrize("attributes, limit", [("", 4), ('stroke-miterlimit="2"', 2), ('stroke-miterlimit="10"', 10), ('stroke-miterlimit="1.5"', 1.5),
                                               ('style="stroke-miterlimit:6"', 6), ('stroke-miterlimit="0.5"', 4)], ids=["default", "2", "10", "1.5", "style 6", "invalid"])
def test_the_miter_limit_is_written_in_thousandths_of_a_percent(convert: Convert, attributes: str, limit: float) -> None:
    """Below 1 the value is invalid and the default 4 applies (as in Chromium)."""
    assert stroked(convert, f'stroke-linejoin="miter" {attributes}').miter_limit == round(limit * 100000)


# --- stroke.path-length ------------------------------------------------------------------------------------

@pytest.mark.xfail(strict=True, reason="D-candidate: pathLength is ignored; the dashes stay in user units (10 5) instead of being scaled by length/pathLength (here 2.5)")
@pytest.mark.parametrize("attributes, array, offset", [('pathLength="100" stroke-dasharray="10 5"', [25, 12.5], 0),
                                                       ('pathLength="100" stroke-dasharray="10 5" stroke-dashoffset="4"', [25, 12.5], 10),
                                                       ('pathLength="500" stroke-dasharray="10 5"', [5, 2.5], 0)])
def test_path_length_scales_the_dashes(convert: Convert, attributes: str, array, offset: float) -> None:
    """The path is 180 + 70 = 250 user units long."""
    assert dash_disagreement(stroked(convert, attributes).dashes, array, offset) == []


# --- D-S1: stroke properties of an element whose stroke comes from a group ----------------------------------

@pytest.mark.xfail(strict=True, reason="D-candidate D-S1: <g stroke=#000><path stroke-width=3/> draws no stroke at all (also in raw svc2ooxml); the same with the width given by CSS")
@pytest.mark.parametrize("group, child", [
    ('stroke="#000"', 'stroke-width="3"'), ('stroke="#000" stroke-width="3"', 'stroke-width="6"'), ('stroke="#000"', 'style="stroke-width:3"'),
    ('stroke="#000"', 'stroke-width="3" stroke-linecap="round"'),
])
def test_a_child_width_with_the_stroke_inherited(convert: Convert, group: str, child: str) -> None:
    _, root = convert(f'<g {group}><path d="M10 10 L100 10 L100 60" fill="none" {child}/></g>')
    line = outline(shapes(root)[0])
    assert line.kind == "solid" and line.width in (3.0, 6.0)


@pytest.mark.xfail(strict=True, reason="D-candidate D-S1: with the stroke inherited from a group, a child's own stroke-linecap / linejoin / dasharray / dashoffset are ignored (the group's, or none, apply)")
@pytest.mark.parametrize("group, child, check", [
    ('stroke="#000" stroke-linecap="square"', 'stroke-linecap="round"', lambda line: line.cap == "rnd"),
    ('stroke="#000"', 'stroke-linecap="round"', lambda line: line.cap == "rnd"),
    ('stroke="#000" stroke-linejoin="round"', 'stroke-linejoin="bevel"', lambda line: line.join == "bevel"),
    ('stroke="#000"', 'stroke-linejoin="bevel"', lambda line: line.join == "bevel"),
    ('stroke="#000" stroke-dasharray="6 3"', 'stroke-dasharray="2 1"', lambda line: dash_disagreement(line.dashes, [2, 1], 0) == []),
    ('stroke="#000"', 'stroke-dasharray="2 1"', lambda line: dash_disagreement(line.dashes, [2, 1], 0) == []),
    ('stroke="#000" stroke-dasharray="8 4"', 'stroke-dashoffset="3"', lambda line: dash_disagreement(line.dashes, [8, 4], 3) == []),
])
def test_a_child_stroke_style_with_the_stroke_inherited(convert: Convert, group: str, child: str, check) -> None:
    _, root = convert(f'<g {group}><path d="M10 10 L100 10 L100 60" fill="none" {child}/></g>')
    assert check(outline(shapes(root)[0]))


@pytest.mark.xfail(strict=True, reason="D-candidate D-S1: an element that sets its own stroke colour loses the stroke-width of its group (3 px becomes the default 1 px)")
def test_the_group_width_reaches_a_child_with_its_own_stroke_colour(convert: Convert) -> None:
    _, root = convert('<g stroke="#000" stroke-width="3" fill="none"><path d="M10 10 L100 10" stroke="#f00"/></g>')
    assert outline(shapes(root)[0]).width == 3.0
