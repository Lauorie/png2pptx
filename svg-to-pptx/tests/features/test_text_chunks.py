"""text.tspan-positioning: characters positioned one by one with lists of x / y / dx / dy.

SVG lays such a text out in chunks; every chunk is one text frame at the chunk's position, aligned by the anchor,
with the dx inside it as character spacing and the dy as baseline shifts. The positions are Chromium's
(``chromium_text_probes.CHUNKS``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Tuple

import pytest

from conftest import Converted
from features.chromium_text_probes import CHUNKS, SCRIPTS, text
from features.textkit import ASCENT, Box, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]
ARIAL = 'font-family="Arial"'


def placed(found: List[Box]) -> List[Tuple[str, str, float, float]]:
    """Text, alignment, alignment point and top of every frame."""
    edge = {"l": 0.0, "ctr": 0.5, "r": 1.0}
    return [(box.text, box.algn, round(box.x + edge[box.algn] * box.w, 1), round(box.y, 1)) for box in found]


@pytest.mark.parametrize("anchor,algn", [("start", "l"), ("middle", "ctr"), ("end", "r")])
def test_every_absolute_x_is_a_chunk_aligned_by_the_anchor(convert: Convert, anchor: str, algn: str) -> None:
    found = boxes(convert(f'<text x="100 150 200" y="50" font-size="20" text-anchor="{anchor}" {ARIAL}>ABC</text>')[1])
    assert placed(found) == [("A", algn, 100.0, 34.0), ("B", algn, 150.0, 34.0), ("C", algn, 200.0, 34.0)]


def test_characters_without_a_position_follow_their_chunk(convert: Convert) -> None:
    """Chromium: C starts where B ends (53.34): it belongs to B's chunk, it is not a third box."""
    found = boxes(convert(f'<text x="10 40" y="50 60" font-size="20" {ARIAL}>ABC</text>')[1])
    assert placed(found) == [("A", "l", 10.0, 34.0), ("BC", "l", 40.0, 44.0)]
    found = boxes(convert(f'<text y="50" font-size="20" {ARIAL}><tspan x="10 60">AB</tspan><tspan y="80" fill="#ff0000">CD</tspan></text>')[1])
    assert placed(found) == [("A", "l", 10.0, 34.0), ("B", "l", 60.0, 34.0), ("CD", "l", 73.3, 64.0)]   # a new y alone: x stays the pen (60 + 13.34)
    assert found[2].runs[0].colour == "FF0000"


def test_dx_and_dy_lists_are_spacing_and_shifts_in_one_box(convert: Convert) -> None:
    """Chromium: A 10/50, B 28.34/53, C 46.69/56: 5 px more after A and after B, 3 px lower each."""
    box = only_box(convert(f'<text x="10" y="50" dx="0 5 5" dy="0 3 3" font-size="20" {ARIAL}>ABC</text>')[1])
    assert (box.text, box.x, box.y) == ("ABC", pytest.approx(10, abs=0.06), pytest.approx(34, abs=0.06))
    assert [(run.text, run.spacing) for run in box.runs] == [("A", 375), ("B", 375), ("C", None)]
    rises = [(run.baseline or 0) / 100_000 * run.size_pt / 0.75 for run in box.runs]
    assert rises == pytest.approx([0, -3, -6], abs=0.01)


def test_positions_that_restate_the_pen_stay_one_box(convert: Convert) -> None:
    """An SVG exported from a PDF positions every glyph; with a face whose metrics are known that is one editable frame."""
    box = only_box(convert(f'<text x="10 23.34 36.68 51.12" y="50" font-size="20" {ARIAL}>AB<tspan fill="#ff0000">CD</tspan></text>')[1])
    assert [(run.text, run.colour, run.spacing) for run in box.runs] == [("AB", None, None), ("CD", "FF0000", None)]
    kerned = only_box(convert(f'<text x="10 24.34 36.68" y="50" font-size="20" {ARIAL}>ABC</text>')[1])
    assert [(run.text, run.spacing) for run in kerned.runs] == [("A", 75), ("B", -75), ("C", None)]   # +1 px after A, -1 px after B
    unknown = boxes(convert('<text x="10 23.34 36.68" y="50" font-size="20" font-family="Papyrus">ABC</text>')[1])
    assert [box.text for box in unknown] == ["A", "B", "C"]   # no metrics: every glyph keeps its own exact position


def test_a_dx_back_over_a_character_starts_a_frame_of_its_own(convert: Convert) -> None:
    """Chromium: A 13.31, B 26.64, C 10, D 24.44: the chunk starts at its leftmost character, CD is drawn over AB."""
    found = boxes(convert(f'<text x="10" y="50" font-size="20" {ARIAL}>AB<tspan dx="-30">CD</tspan></text>')[1])
    assert [(box.text, round(box.x, 2)) for box in found] == [("AB", 13.32), ("CD", 10.0)]
    assert all(run.spacing is None for box in found for run in box.runs)
    for anchor, starts in (("middle", [88.32, 85.0]), ("end", [73.32, 70.0])):   # the extent 85..115 (70..100) is centred on (ends at) x
        found = boxes(convert(f'<text x="100" y="50" font-size="20" text-anchor="{anchor}" {ARIAL}>AB<tspan dx="-30">CD</tspan></text>')[1])
        assert [(box.text, box.algn, round(box.x, 2)) for box in found] == [("AB", "l", starts[0]), ("CD", "l", starts[1])]
    short = only_box(convert(f'<text x="10" y="50" font-size="20" {ARIAL}>AB<tspan dx="-10">CD</tspan></text>')[1])
    assert [(run.text, run.spacing) for run in short.runs] == [("A", None), ("B", -750), ("CD", None)]   # within B: tighter spacing


def test_a_subscript_under_a_superscript_as_the_corpus_writes_it(convert: Convert) -> None:
    """Chromium: s at 20, (1) from 27.61 raised 7, t-h from 27.77 lowered 5 (probe chunks #8)."""
    upper, lower = boxes(convert(SCRIPTS)[1])
    assert [(run.text, run.spacing) for run in upper.runs] == [("s", 75), ("(1)", None)]
    assert upper.runs[1].baseline / 100_000 * upper.runs[1].size_pt / 0.75 == pytest.approx(7, abs=0.01)
    assert (lower.text, lower.x, lower.y) == ("t-h", pytest.approx(27.77, abs=0.06), pytest.approx(105 - ASCENT * 13, abs=0.06))
    assert (lower.runs[0].size_pt, lower.runs[0].italic, lower.runs[0].baseline) == (9.75, True, None)



def test_lists_in_units_under_a_transform_and_with_styling(convert: Convert) -> None:
    body = f'<g transform="translate(20 10)" font-weight="bold"><text x="1em 50%" y="50" font-size="20" {ARIAL} fill="#0000ff">A<tspan font-style="italic">B</tspan></text></g>'
    first, second = boxes(convert(body)[1])
    assert placed([first, second]) == [("A", "l", 40.0, 44.0), ("B", "l", 220.0, 44.0)]
    assert (first.runs[0].bold, second.runs[0].bold, second.runs[0].italic, second.runs[0].colour) == (True, True, True, "0000FF")


def test_a_list_text_is_schema_valid_and_keeps_every_character(converter: Converter, tmp_path: Path) -> None:
    body = (f'<text x="10 30 50 70 90" y="20 40" dx="1 -40 3" dy="2 2" font-size="20" {ARIAL}>Hello <tspan dx="5 5" x="200">wor</tspan>ld</text>'
            + text("", 'ab<tspan dx="-100">cd</tspan>', y=200))
    assert xsd_findings(converter, tmp_path, body) == []


# --- a dx inside a line ------------------------------------------------------------------------------------

def test_a_dx_gap_is_character_spacing_on_the_character_before_it(convert: Convert) -> None:
    """Chromium starts C 30 px after the end of B (chromium_text_probes.DX_GAPS); spc adds exactly that after B."""
    box = only_box(convert(text('font-family="Arial"', 'AB<tspan dx="30">CD</tspan>'))[1])
    assert [(r.text, r.spacing) for r in box.runs] == [("A", None), ("B", 2250), ("CD", None)]
    box = only_box(convert(text('font-family="Arial"', 'AB<tspan dx="-5">CD</tspan><tspan dx="2em">E</tspan>'))[1])
    assert [(r.text, r.spacing) for r in box.runs] == [("A", None), ("B", -375), ("C", None), ("D", 3000), ("E", None)]


def test_a_dx_in_front_of_the_first_character_moves_the_text_and_a_dx_list_is_one_box(convert: Convert) -> None:
    box = only_box(convert(text('font-family="Arial" text-anchor="middle"', '<tspan dx="30">AB</tspan>CD', x=100))[1])
    assert (box.text, box.algn, box.x + box.w / 2) == ("ABCD", "ctr", pytest.approx(130, abs=0.06))
    box = only_box(convert(text('font-family="Arial" dx="5 10 15"', "ABCD"))[1])
    assert (box.x, [(r.text, r.spacing) for r in box.runs]) == (pytest.approx(15, abs=0.06), [("A", 750), ("B", 1125), ("CD", None)])
