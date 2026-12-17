"""text.whitespace-collapse, text.xml-space-preserve, text.white-space-css and the space characters of text.characters-alphabetic.

The expected characters are what a browser lays out; ``chromium_text_probes.WHITE_SPACE`` holds every case with the
characters written out by hand from the CSS white-space rules, and ``tests/test_chromium_probes.py`` checks that
Chromium counts exactly that many characters for each.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted
from features.chromium_text_probes import WHITE_SPACE, text
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]
CSS = [case for case in WHITE_SPACE if "white-space" in case[0]]
SPACE_CHARACTERS = [case for case in WHITE_SPACE if case not in CSS and not case[1].isascii()]
PRESERVE = [case for case in WHITE_SPACE if case not in CSS + SPACE_CHARACTERS and "xml:space" in case[0]]
COLLAPSING = [case for case in WHITE_SPACE if case not in CSS + SPACE_CHARACTERS + PRESERVE]


def test_the_cases_are_all_used() -> None:
    assert len(COLLAPSING) + len(PRESERVE) + len(CSS) + len(SPACE_CHARACTERS) == len(WHITE_SPACE)
    assert min(len(COLLAPSING), len(PRESERVE), len(CSS), len(SPACE_CHARACTERS)) >= 3


@pytest.mark.parametrize("body,shown", COLLAPSING)
def test_default_white_space_collapses_as_in_a_browser(convert: Convert, body: str, shown: str) -> None:
    box = only_box(convert(body)[1])
    assert (box.text, box.lines) == (shown, 1)


@pytest.mark.parametrize("body,shown", PRESERVE)
def test_xml_space_preserve_keeps_every_space_on_one_line(convert: Convert, body: str, shown: str) -> None:
    box = only_box(convert(body)[1])
    assert (box.text, box.lines) == (shown, 1)


@pytest.mark.parametrize("body,shown", CSS)
def test_css_white_space_decides_before_xml_space(convert: Convert, body: str, shown: str) -> None:
    box = only_box(convert(body)[1])
    assert (box.text, box.lines) == (shown, 1)


@pytest.mark.parametrize("body,shown", SPACE_CHARACTERS)
def test_no_break_and_other_unicode_spaces_are_characters(convert: Convert, body: str, shown: str) -> None:
    assert only_box(convert(body)[1]).text == shown


@pytest.mark.parametrize("source,shown", [
    ("a   b\n   c  ", "a b c"), ("  lead   trail  ", "lead trail"), ("a\tb", "a b"), ("\n  indented\n  ", "indented"), ("one\r\ntwo", "one two"),
])
def test_default_white_space_is_collapsed_and_trimmed(convert: Convert, source: str, shown: str) -> None:
    box = only_box(convert(text(content=source))[1])
    assert box.text == shown
    assert (box.x, box.y) == pytest.approx((10, 50 - ASCENT * 20), abs=0.06)


def test_the_runs_keep_their_own_spaces_and_styling(convert: Convert) -> None:
    box = only_box(convert(text("", 'a <tspan font-weight="bold"> b </tspan> c <tspan font-style="italic">d</tspan>'))[1])
    assert [(run.text, run.bold, run.italic) for run in box.runs] == [("a ", False, False), ("b ", True, False), ("c ", False, False), ("d", False, True)]


def test_nested_tspans_keep_the_space_after_the_inner_one_with_each_size(convert: Convert) -> None:
    box = only_box(convert(text("", 'Pre <tspan font-size="30">mid <tspan font-size="10">inner</tspan> back</tspan> post'))[1])
    assert [(run.text, run.size_pt) for run in box.runs] == [("Pre ", 15.0), ("mid ", 22.5), ("inner", 7.5), (" back", 22.5), (" post", 15.0)]


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_spaces_do_not_move_the_alignment_point(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    for attributes, source, shown in (("", "  two   words  ", "two words"), ('xml:space="preserve"', "  two   words  ", "  two   words  ")):
        box = only_box(convert(text(f'{attributes} text-anchor="{anchor}"', source, x=200))[1])
        assert (box.text, box.algn) == (shown, algn)
        assert box.x + edge * box.w == pytest.approx(200, abs=0.06)
        assert box.w == pytest.approx(0.6 * 20 * len(shown), abs=0.06)


def test_white_space_under_a_transform_and_in_stacked_lines(convert: Convert) -> None:
    rotated = only_box(convert('<text x="50" y="150" font-size="20" transform="rotate(-90 50 150)">  a   b  </text>')[1])
    assert (rotated.text, rotated.rot) == ("a b", pytest.approx(270))
    body = ('<text x="100" y="50" font-size="20" text-anchor="middle">\n  <tspan x="100">first   line </tspan>\n'
            '  <tspan x="100" dy="24"> second <tspan font-weight="bold">bold</tspan> end</tspan>\n</text>')
    found = boxes(convert(body)[1])
    assert [box.text for box in found] == ["first line", "second bold end"]  # line ends are trimmed (a browser keeps half a space there)
    assert [box.x + box.w / 2 for box in found] == pytest.approx([100, 100], abs=0.06)


def test_title_and_desc_inside_text_are_not_drawn(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20"><title>tip</title>Abc<desc>d</desc><tspan>e<title>t2</title></tspan></text>')[1])
    assert box.text == "Abce"
    assert (box.x, box.y) == pytest.approx((10, 50 - ASCENT * 20), abs=0.06)


def test_a_zero_width_space_and_a_soft_hyphen_are_kept(convert: Convert) -> None:
    assert only_box(convert(text(content="A​B­C"))[1]).text == "A​B­C"


def test_the_reserved_noncharacters_of_the_converter_survive_in_user_text(convert: Convert) -> None:
    sample = "a﷐b﷑c﷒d ﷐"
    assert only_box(convert(text(content=sample))[1]).text == sample


def test_protected_spaces_leave_valid_drawingml_without_attributes_on_a_t(converter: Converter, tmp_path: Path) -> None:
    body = text('xml:space="preserve"', "  lead <tspan> in </tspan> trail  ") + text("", "A  B C", y=90)
    assert xsd_findings(converter, tmp_path, body) == []


def test_white_space_only_texts_draw_nothing(convert: Convert) -> None:
    body = '<rect width="5" height="5"/>' + text('xml:space="preserve"', "   ") + text("", " \n ", y=90) + text("", "kept", y=130)
    assert [box.text for box in boxes(convert(body)[1])] == ["kept"]
