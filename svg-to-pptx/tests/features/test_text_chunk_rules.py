"""text.tspan-positioning / text.anchor / text.combining after review round 1: anchors per chunk (T2), grapheme clusters (T9), one frame rule (T14).

Chromium's positions are in ``chromium_fix1_probes`` (reproduced by ``test_chromium_probes``).
"""
from __future__ import annotations

from typing import Callable, List, Tuple

import pytest

from conftest import Converted
from features.chromium_fix1_probes import (ACCENT_DX, ACCENT_DY, ACCENT_X, ANCHOR_LIST, ANCHOR_MIXED, ANCHOR_PER_TSPAN, ANCHOR_TAIL, DY_FAR, E_ACUTE,
                                           FAMILY, JAMO, SELECTOR_X, SURROGATE_X, T, THAI_X, Y_FAR, Y_LIST, Y_MIDDLE)
from features.textkit import Box, boxes, only_box
from svgpptx.text_chunks import FRAME_RULE
from svgpptx.text_graphemes import clusters

Convert = Callable[..., Converted]
EDGE = {"l": 0.0, "ctr": 0.5, "r": 1.0}


def placed(found: List[Box]) -> List[Tuple[str, str, float, float]]:
    """Text, alignment, alignment point and top of every frame."""
    return [(box.text, box.algn, round(box.x + EDGE[box.algn] * box.w, 1), round(box.y, 1)) for box in found]


def rises_px(box: Box) -> List[float]:
    return [round((run.baseline or 0) / 100_000 * run.size_pt / 0.75, 2) for run in box.runs]


# --- T2 -----------------------------------------------------------------------------------------------------------

def test_a_line_takes_the_anchor_of_its_own_tspan_not_of_the_first(convert: Convert) -> None:
    """Chromium: 'Title' is centred on 200 (181.48..218.52), 'left line' starts at 10 on y = 80."""
    assert placed(boxes(convert(ANCHOR_PER_TSPAN)[1])) == [("Title", "ctr", 200.0, 34.0), ("left line", "l", 10.0, 64.0)]


@pytest.mark.parametrize("declared", ['text-anchor="middle"', 'style="text-anchor:middle"', 'class="m"'])
@pytest.mark.parametrize("wrap", ["{}", '<g transform="translate(20 10)">{}</g>', '<g text-anchor="end">{}</g>'])
def test_the_anchor_of_a_tspan_however_declared(convert: Convert, declared: str, wrap: str) -> None:
    body = f'<text x="10" {T}><tspan x="200" {declared}>Title</tspan><tspan x="10" dy="30">left line</tspan></text>'
    dx, dy = (20, 10) if "translate" in wrap else (0, 0)
    second = ("left line", "r", 10.0 + dx, 64.0 + dy) if "end" in wrap else ("left line", "l", 10.0 + dx, 64.0 + dy)   # the group's anchor is inherited
    assert placed(boxes(convert("<style>.m{text-anchor:middle}</style>" + wrap.format(body))[1])) == [("Title", "ctr", 200.0 + dx, 34.0 + dy), second]


@pytest.mark.parametrize("first,second,algns", [("start", "end", ("l", "r")), ("middle", "start", ("ctr", "l")), ("end", "middle", ("r", "ctr"))])
def test_every_pair_of_anchors_on_stacked_lines(convert: Convert, first: str, second: str, algns: Tuple[str, str]) -> None:
    body = f'<text {T}><tspan x="150" text-anchor="{first}">one</tspan><tspan x="250" dy="30" text-anchor="{second}">two</tspan></text>'
    assert placed(boxes(convert(body)[1])) == [("one", algns[0], 150.0, 34.0), ("two", algns[1], 250.0, 64.0)]


def test_chunks_of_an_x_list_take_the_anchor_of_their_own_element(convert: Convert) -> None:
    """Chromium: A is centred on 10 and BC on 200; 'ab' ends at 100, c and d are centred on 200 and 300."""
    assert placed(boxes(convert(ANCHOR_LIST)[1])) == [("A", "ctr", 10.0, 34.0), ("BC", "ctr", 200.0, 34.0)]
    assert placed(boxes(convert(ANCHOR_MIXED)[1])) == [("ab", "r", 100.0, 34.0), ("c", "ctr", 200.0, 34.0), ("d", "ctr", 300.0, 34.0)]


def test_a_chunk_is_aligned_by_the_element_of_its_first_character(convert: Convert) -> None:
    """Chromium: a ends at 0; 'cd' and the 'e' after the tspan are one chunk centred on 200; f ends at 300 (the text's anchor)."""
    assert placed(boxes(convert(ANCHOR_TAIL)[1])) == [("a", "r", 0.0, 34.0), ("cde", "ctr", 200.0, 34.0), ("f", "r", 300.0, 34.0)]


# --- T9 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("characters,expected", [
    ("ẹ́ab", ["ẹ́", "a", "b"]), ("a\U0001F468‍\U0001F469‍\U0001F467b", ["a", "\U0001F468‍\U0001F469‍\U0001F467", "b"]),
    ("☺️x", ["☺️", "x"]), ("\U0001F44D\U0001F3FDx", ["\U0001F44D\U0001F3FD", "x"]), ("\U0001F1EB\U0001F1F7\U0001F1E9\U0001F1EA", ["\U0001F1EB\U0001F1F7", "\U0001F1E9\U0001F1EA"]),
    ("한한", ["한", "한"]), ("\U0001D4D0b", ["\U0001D4D0", "b"]), ("กิ่ข", ["กิ่", "ข"]),
    ("ل‍ا", ["ل‍", "ا"]), ("abc", ["a", "b", "c"]), ("", []),
])
def test_grapheme_clusters(characters: str, expected: List[str]) -> None:
    assert clusters(characters) == expected and "".join(clusters(characters)) == characters


@pytest.mark.parametrize("body,frames", [
    (ACCENT_X, [("é", 20.0), ("ab", 100.0)]),                            # Chromium: the accent's x = 60 is skipped
    (SELECTOR_X, [("a", 20.0), ("☺️", 60.0), ("bc", 140.0)]),
    (SURROGATE_X, [("a", 20.0), ("\U0001D4D0", 60.0), ("b", 100.0), ("c", 140.0)]),
    (THAI_X, [("a", 20.0), ("กิ่", 60.0), ("bc", 180.0)]),
    (f'<text x="20 60 100 140 180 220 260 300" {T}>a{FAMILY}bc</text>', [("a", 20.0), ("\U0001F468‍\U0001F469‍\U0001F467", 60.0), ("b", 260.0), ("c", 300.0)]),
    (f'<text x="20 60 100 140 180" {T}>a{JAMO}bc</text>', [("a", 20.0), ("한", 60.0), ("bc", 180.0)]),
    (f'<text {T}><tspan x="20 60 100">{E_ACUTE}ab</tspan></text>', [("é", 20.0), ("ab", 100.0)]),
    (f'<g transform="translate(5 0)"><text x="20 60 100" {T} style="fill:#ff0000">{E_ACUTE}ab</text></g>', [("é", 25.0), ("ab", 105.0)]),
])
def test_a_cluster_is_never_split_by_a_position_list(convert: Convert, body: str, frames: List[Tuple[str, float]]) -> None:
    """No frame holds a lone accent, joiner or half an emoji; the cluster sits on the position of its first code point."""
    assert [(box.text, round(box.x, 1)) for box in boxes(convert(body)[1])] == frames


@pytest.mark.parametrize("anchor,algn", [("middle", "ctr"), ("end", "r")])
def test_an_anchored_cluster(convert: Convert, anchor: str, algn: str) -> None:
    found = boxes(convert(f'<text x="50 0 150" {T} text-anchor="{anchor}">{E_ACUTE}ab</text>')[1])
    assert placed(found) == [("e\u0301", algn, 50.0, 34.0), ("ab", algn, 150.0, 34.0)]


def test_the_offsets_of_an_accent_move_the_next_letter(convert: Convert) -> None:
    """Chromium: dx="0 10 20 30" puts a 30 px after the accented e (10 + 20) and b 30 px after a; dy likewise (3 + 4, then 5)."""
    box = only_box(convert(ACCENT_DX)[1])
    assert [(run.text, run.spacing) for run in box.runs] == [("é", 2250), ("a", 2250), ("b", None)]
    box = only_box(convert(ACCENT_DY)[1])
    assert [run.text for run in box.runs] == ["é", "a", "b"] and rises_px(box) == pytest.approx([0, -7, -12], abs=0.01)


# --- T14: the frame rule --------------------------------------------------------------------------------------------

def test_a_y_list_is_a_baseline_shift_in_one_frame_like_a_dy_list(convert: Convert) -> None:
    """Chromium: a, b, c at x = 20, 31.12, 42.25 and y = 50, 60, 70: the pen runs on, so it is one frame (as dy="0 10 10" is)."""
    by_y, by_dy = only_box(convert(Y_LIST)[1]), only_box(convert(f'<text x="20" dy="0 10 10" {T}>abc</text>')[1])
    for box in (by_y, by_dy):
        assert (box.text, box.algn, round(box.x, 1), round(box.y, 1)) == ("abc", "l", 20.0, 34.0)
        assert rises_px(box) == pytest.approx([0, -10, -20], abs=0.01)
    both = only_box(convert(f'<text x="20 31.12 42.24" y="50 60 70" font-size="20" font-family="Arial">abc</text>')[1])
    assert (both.text, rises_px(both)) == ("abc", pytest.approx([0, -10, -20], abs=0.01))


def test_a_vertical_move_of_more_than_an_em_is_a_new_line_for_y_and_dy_alike(convert: Convert) -> None:
    """Chromium: y="50 90" draws 'bc' from x = 31.12 on y = 90; dy="0 10 20 30" puts c at (42.25, 80) and d at (52.25, 110)."""
    assert placed(boxes(convert(Y_FAR)[1])) == [("a", "l", 20.0, 34.0), ("bc", "l", 31.1, 74.0)]
    found = boxes(convert(DY_FAR)[1])
    assert placed(found) == [("ab", "l", 20.0, 34.0), ("c", "l", 42.2, 64.0), ("d", "l", 52.2, 94.0)]
    assert rises_px(found[0]) == pytest.approx([0, -10], abs=0.01)


def test_where_the_pen_is_unknown_every_position_keeps_its_frame(convert: Convert) -> None:
    """Middle-anchored (Chromium centres only the first chunk) or a face without metrics: one frame per positioned character."""
    assert [box.text for box in boxes(convert(Y_MIDDLE)[1])] == ["a", "b", "c"]
    assert [box.text for box in boxes(convert('<text x="20" y="50 60 70" font-size="20" font-family="Papyrus">abc</text>')[1])] == ["a", "b", "c"]
    assert "new frame" in FRAME_RULE
