"""text.position with units, and texts drawn through ``<use>``.

A browser resolves ``x``/``y``/``dx``/``dy`` of a text like any length: percentages of the viewport, ``em`` of the
element's own font size, absolute units. The expected positions are Chromium's (``chromium_text_probes.POSITIONS``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted
from features.chromium_text_probes import POSITIONS, USED, text
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]


@pytest.mark.parametrize("body,x,y", [case for case in POSITIONS if not case[0].startswith("<svg") and 'ex"' not in case[0]])
def test_positions_with_units_as_chromium_resolves_them(convert: Convert, body: str, x: float, y: float) -> None:
    box = only_box(convert(body)[1])
    size = box.runs[0].size_pt / 0.75
    assert (box.x, box.y) == pytest.approx((x, y - ASCENT * size), abs=0.06)


def test_a_percentage_is_a_share_of_the_view_box(converter: Converter, tmp_path: Path) -> None:
    from conftest import slide_root  # noqa: PLC0415

    body, x, y = next(case for case in POSITIONS if case[0].startswith("<svg"))
    converter.convert_text(body, tmp_path / "v.pptx")
    box = only_box(slide_root(tmp_path / "v.pptx"))
    assert (box.x, box.y) == pytest.approx((x / 2, (y - ASCENT * 20) / 2), abs=0.06)   # the 800 x 600 box is drawn at 400 x 300


def test_the_ex_unit_is_half_an_em(convert: Convert) -> None:
    """Chromium: 21.13 px for 2ex of 20 px Arial (x-height 0.528 em); the face is unknown here and 0.5 em is assumed."""
    assert only_box(convert('<text x="2ex" y="50" font-size="20" font-family="Arial">Abc</text>')[1]).x == pytest.approx(21.13, abs=0.06 * 20)


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_an_anchored_text_at_a_percentage(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    box = only_box(convert(f'<text x="50%" y="50%" font-size="20" text-anchor="{anchor}">Title</text>')[1])
    assert (box.algn, box.x + edge * box.w, box.y) == (algn, pytest.approx(200, abs=0.06), pytest.approx(150 - ASCENT * 20, abs=0.06))


def test_units_from_a_style_sheet_class_in_a_group_and_under_a_transform(convert: Convert) -> None:
    body = ('<style>.t{font-size:10pt}</style><g transform="translate(20 10) scale(2)"><g font-size="30">'
            '<text class="t" x="3em" y="25%">Abc</text><text x="1em" y="2em">Def</text></g></g>')
    first, second = boxes(convert(body)[1])
    size = 10 * 4 / 3
    assert (first.x, first.y) == pytest.approx((20 + 2 * 3 * size, 10 + 2 * (75 - ASCENT * size)), abs=0.1)
    assert (second.x, second.y) == pytest.approx((20 + 2 * 30, 10 + 2 * (60 - ASCENT * 30)), abs=0.1)


def test_stacked_lines_with_units(convert: Convert) -> None:
    body = ('<text x="10%" y="20%" font-size="20"><tspan x="10%" dy="0">one</tspan><tspan x="10%" dy="1.2em">two</tspan>'
            '<tspan x="10%" dy="1.2em" font-size="30">three</tspan></text>')
    found = boxes(convert(body)[1])
    assert [(box.text, round(box.x, 1)) for box in found] == [("one", 40.0), ("two", 40.0), ("three", 40.0)]
    # Chromium: the third line's 1.2em is 36 px, the em of the tspan that carries the dy
    assert [box.y for box in found] == pytest.approx([60 - ASCENT * 20, 84 - ASCENT * 20, 120 - ASCENT * 30], abs=0.06)


# --- texts drawn through <use> (rows structure.use-*) -----------------------------------------------------

@pytest.mark.parametrize("use,x,y", [
    ('<use href="#tt" x="30" y="40"/>', 40, 90), ('<use xlink:href="#tt" x="30" y="40"/>', 40, 90),
    ('<use href="#tt" transform="translate(30,40)"/>', 40, 90), ('<use href="#tt" x="10%" y="1em"/>', 50, 66),
    ('<use href="#tt" x="30" y="40" transform="translate(100 0)"/>', 140, 90), ('<use href="#tt"/>', 10, 50),
    ('<use href="#gg" x="30" y="40"/>', 40, 90), ('<g transform="translate(5 5)"><use href="#gg" x="30" y="40"/></g>', 45, 95),
    ('<use href="#tt" transform="scale(2)" x="5" y="5"/>', 30, 110),
])
def test_a_text_drawn_through_use_is_moved_by_the_use(convert: Convert, use: str, x: float, y: float) -> None:
    box = only_box(convert(USED + use)[1])
    size = box.runs[0].size_pt / 0.75
    assert (box.text, box.x, box.y) == ("Used", pytest.approx(x, abs=0.1), pytest.approx(y - ASCENT * size, abs=0.1))


def test_every_use_draws_its_own_copy_and_inherits_from_the_use(convert: Convert) -> None:
    body = USED + '<use href="#tt" y="40" fill="#ff0000" text-anchor="middle"/><use href="#gg" y="80" font-weight="bold"/><rect width="5" height="5"/>'
    first, second = boxes(convert(body)[1])
    assert (first.text, first.runs[0].colour, first.algn, first.x + first.w / 2) == ("Used", "FF0000", "ctr", pytest.approx(10, abs=0.06))
    assert (second.text, second.runs[0].bold, second.y) == ("Used", True, pytest.approx(130 - ASCENT * 20, abs=0.06))


def test_uses_of_groups_that_use_texts_and_of_symbols(convert: Convert) -> None:
    body = ('<defs><text id="t" x="0" y="20" font-size="20">Deep</text><g id="inner"><use href="#t" x="10"/></g>'
            '<symbol id="sym"><text x="0" y="20" font-size="20">Sym</text></symbol></defs>'
            '<use href="#inner" x="100" y="30"/><use href="#sym" x="200" y="100"/>')
    found = {box.text: (box.x, box.y) for box in boxes(convert(body)[1])}
    assert found["Deep"] == pytest.approx((110, 50 - ASCENT * 20), abs=0.1)
    assert found["Sym"] == pytest.approx((200, 120 - ASCENT * 20), abs=0.1)


def test_a_use_that_refers_to_itself_or_to_nothing_is_harmless(converter: Converter, tmp_path: Path) -> None:
    body = ('<g id="loop"><text x="10" y="50" font-size="20">Once</text><use href="#loop" x="5"/></g><use href="#missing"/>'
            '<use id="self" href="#self"/>')
    assert xsd_findings(converter, tmp_path, body) == []


# --- plain user units (the frame convention: left edge = x, top = y - 0.8 em, height 1.5 em) ---------------

@pytest.mark.parametrize("x,y,size", [(100, 50, 20), (0, 0, 20), (30.5, 60.25, 20), (-20, 50, 20), (10, 80, 32), (5, 200, 10)])
def test_position_in_user_units(convert: Convert, x: float, y: float, size: int) -> None:
    box = only_box(convert(text(x=x, y=y, size=size))[1])
    assert (box.x, box.y, box.h) == pytest.approx((x, y - ASCENT * size, 1.5 * size), abs=0.06)


@pytest.mark.parametrize("attributes", ['x="30px" y="60px"', 'x="3e1" y="6e1"'])
def test_position_with_px_and_exponent_syntax(convert: Convert, attributes: str) -> None:
    box = only_box(convert(f'<text {attributes} font-size="20">Abc</text>')[1])
    assert (box.x, box.y) == pytest.approx((30, 60 - ASCENT * 20), abs=0.06)


def test_missing_x_and_y_default_to_zero(convert: Convert) -> None:
    box = only_box(convert('<text font-size="20">Abc</text>')[1])
    assert (box.x, box.y) == pytest.approx((0, -ASCENT * 20), abs=0.06)


def test_dx_and_dy_on_the_text_shift_the_anchor(convert: Convert) -> None:
    for attributes, dx, dy in (('dx="20" dy="10"', 20, 10), ('dx="2em" dy="1em"', 40, 20), ('dx="-5" dy="-5"', -5, -5)):
        box = only_box(convert(text(attributes))[1])
        assert (box.x, box.y) == pytest.approx((10 + dx, 50 + dy - ASCENT * 20), abs=0.06)


def test_text_through_a_use_with_a_transform_is_translated(convert: Convert) -> None:
    body = '<defs><text id="tt" x="10" y="50" font-size="20">Used</text></defs><use href="#tt" transform="translate(30,40)"/>'
    box = only_box(convert(body)[1])
    assert (box.x, box.y) == pytest.approx((40, 90 - ASCENT * 20), abs=0.06)


def test_text_in_a_link_in_a_switch_and_in_a_nested_svg_is_drawn_once(convert: Convert) -> None:
    assert [b.text for b in boxes(convert('<a href="http://example.com">' + text(content="Link") + "</a>")[1])] == ["Link"]
    body = '<switch><text x="10" y="50" font-size="20" systemLanguage="fr">Salut</text>' + text(content="Hi") + "</switch>"
    assert [b.text for b in boxes(convert(body)[1])] == ["Hi"]
