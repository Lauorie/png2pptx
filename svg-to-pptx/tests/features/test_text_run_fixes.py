"""Run properties after review round 1: nested baseline-shift (T3), opacity (T7), decoration colour (T11), capitals (T13), complex scripts (T14).

Chromium's values are in ``chromium_fix1_probes`` (reproduced by ``test_chromium_probes``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Optional

import pytest

from conftest import Converted
from features.chromium_fix1_probes import NESTED_SHIFTS, T
from features.textkit import ASCENT, A, Box, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]


def rises_px(box: Box) -> List[float]:
    """How far each run is raised above the frame's baseline, in px (``baseline`` is a share of the written size)."""
    return [round((run.baseline or 0) / 100_000 * run.size_pt / 0.75, 2) for run in box.runs]


# --- T3 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("inner,ys", NESTED_SHIFTS)
def test_a_shift_inside_a_shifted_tspan_adds_up(convert: Convert, inner: str, ys: List[float]) -> None:
    """Chromium's y of every character (probes 'nested baseline-shift'): the rise of its run is 50 - y."""
    box = only_box(convert(f'<text x="10" {T}>A{inner}</text>')[1])
    assert box.text == "ABCD" and box.y + ASCENT * 20 == pytest.approx(50, abs=0.06)
    assert rises_px(box) == pytest.approx([50 - y for y in ys], abs=0.02)


@pytest.mark.parametrize("outer", ['baseline-shift="5"', 'style="baseline-shift:5px"', 'class="up"'])
@pytest.mark.parametrize("inner", ['baseline-shift="5"', 'style="baseline-shift:5px"', 'class="up"'])
@pytest.mark.parametrize("anchor,algn", [("start", "l"), ("middle", "ctr"), ("end", "r")])
def test_nested_shifts_however_declared_and_anchored(convert: Convert, outer: str, inner: str, anchor: str, algn: str) -> None:
    body = f'<style>.up{{baseline-shift:5px}}</style><g transform="translate(20 10)"><text x="100" {T} text-anchor="{anchor}">A<tspan {outer}>B<tspan {inner}>C</tspan></tspan></text></g>'
    box = only_box(convert(body)[1])
    assert (box.algn, rises_px(box)) == (algn, pytest.approx([0, 5, 10], abs=0.02))
    assert box.y + ASCENT * 20 == pytest.approx(60, abs=0.06)


def test_a_shift_on_the_text_moves_the_line_and_a_tspan_adds_to_it(convert: Convert) -> None:
    """Chromium: A at y = 45, B at y = 40."""
    box = only_box(convert(f'<text x="10" {T} baseline-shift="5">A<tspan baseline-shift="5">B</tspan></text>')[1])
    assert box.y + ASCENT * 20 == pytest.approx(45, abs=0.06) and rises_px(box) == pytest.approx([0, 5], abs=0.02)
    stacked = only_box(convert(f'<text {T}><tspan x="10" baseline-shift="4">A<tspan baseline-shift="3">B</tspan></tspan></text>')[1])
    assert stacked.y + ASCENT * 20 == pytest.approx(46, abs=0.06) and rises_px(stacked) == pytest.approx([0, 3], abs=0.02)


# --- T13 ----------------------------------------------------------------------------------------------------------

def languages(box: Box) -> List[Optional[str]]:
    return [properties.get("lang") for properties in box.element.iter(f"{A}rPr")]


@pytest.mark.parametrize("declared", ['style="text-transform:uppercase"', 'class="up"'])
@pytest.mark.parametrize("anchor,algn", [("start", "l"), ("middle", "ctr"), ("end", "r")])
def test_uppercase_is_a_run_property_and_the_characters_stay(convert: Convert, declared: str, anchor: str, algn: str) -> None:
    """Chromium draws capitals (probe 'text-transform: uppercase draws capitals'); PowerPoint does with cap="all", and the text stays editable as typed."""
    body = f'<style>.up{{text-transform:uppercase}}</style><g transform="translate(10 0)"><text x="100" {T} text-anchor="{anchor}" {declared}>Stra\u00dfe one</text></g>'
    box = only_box(convert(body)[1])
    assert [(run.text, run.cap) for run in box.runs] == [("Stra\u00dfe one", "all")] and box.algn == algn


def test_uppercase_inherited_and_switched_off_on_a_tspan(convert: Convert) -> None:
    body = f'<g style="text-transform:uppercase"><text x="10" {T}>one <tspan style="text-transform:none">Two</tspan> three</text></g>'
    box = only_box(convert(body)[1])
    assert [(run.text, run.cap) for run in box.runs] == [("one ", "all"), ("Two", None), (" three", "all")]


def test_small_capitals_keep_their_characters_too(convert: Convert) -> None:
    box = only_box(convert(f'<text x="10" {T}>Plain <tspan font-variant="small-caps">Small Caps</tspan> <tspan style="font-variant:small-caps;text-transform:uppercase">Both</tspan></text>')[1])
    assert [(run.text, run.cap) for run in box.runs if run.text.strip()] == [("Plain ", None), ("Small Caps", "small"), ("Both", "all")]


def test_lowercase_and_capitalize_rewrite_the_characters(convert: Convert) -> None:
    """DrawingML has no property for them: the stored characters change (row text.text-transform says so)."""
    lower = only_box(convert(f'<text x="10" {T} style="text-transform:lowercase">ONE Two</text>')[1])
    capitalised = only_box(convert(f'<text x="10" {T} style="text-transform:capitalize">one two-three</text>')[1])
    assert (lower.text, lower.runs[0].cap, capitalised.text) == ("one two", None, "One Two-Three")


def test_turkish_is_handled_by_language(convert: Convert) -> None:
    """A capitalised run names its language so the application capitalises i as the language does; rewritten characters follow it here."""
    upper = only_box(convert(f'<text x="10" {T} xml:lang="tr" style="text-transform:uppercase">diyarbak\u0131r</text>')[1])
    assert (upper.text, upper.runs[0].cap, languages(upper)) == ("diyarbak\u0131r", "all", ["tr"])
    inherited = only_box(convert(f'<g xml:lang="tr"><text x="10" {T} style="text-transform:uppercase">i<tspan xml:lang="en" fill="red">i</tspan></text></g>')[1])
    assert languages(inherited) == ["tr", "en"]   # from a group and per tspan (svg2ooxml reads the text's own attribute only)
    assert languages(only_box(convert(f'<g xml:lang="tr"><text x="10" {T}>plain</text></g>')[1])) == [None]   # only runs drawn in capitals need it
    lower = only_box(convert(f'<g xml:lang="tr-TR"><text x="10" {T} style="text-transform:lowercase">DI\u0130</text></g>')[1])
    capitalised = only_box(convert(f'<text x="10" {T} lang="az" style="text-transform:capitalize">izmir ile</text>')[1])
    english = only_box(convert(f'<text x="10" {T} style="text-transform:capitalize">izmir</text>')[1])
    assert (lower.text, capitalised.text, english.text) == ("d\u0131i", "\u0130zmir \u0130le", "Izmir")


# --- T14: complex scripts -----------------------------------------------------------------------------------------

def complex_faces(box: Box) -> List[Optional[str]]:
    found = []
    for properties in box.element.iter(f"{A}rPr"):
        face = properties.find(f"{A}cs")
        found.append(face.get("typeface") if face is not None else None)
    return found


@pytest.mark.parametrize("characters,family,face", [
    ("\u0645\u0631\u062d\u0628\u0627", "Noto Sans Arabic, sans-serif", "Noto Sans Arabic"),    # Arabic: the first real face of the list
    ("\u05e9\u05dc\u05d5\u05dd", "sans-serif", "Arial"),                                         # Hebrew, a generic family
    ("\u05e9\u05dc\u05d5\u05dd", "serif", "Times New Roman"),
    ("\u0e44\u0e17\u0e22", "sans-serif", "Leelawadee UI"),                                        # Thai
    ("\u0939\u093f\u0928\u094d\u0926\u0940", "SimSun, sans-serif", "Nirmala UI"),              # Devanagari: an East Asian face is no face for it
    ("abc \u0645\u0631 abc", "Tahoma", "Tahoma"),                                                  # mixed with Latin in one run
])
def test_a_run_with_a_complex_script_names_its_typeface(convert: Convert, characters: str, family: str, face: str) -> None:
    box = only_box(convert(f'<text x="10" {T.replace("Arial", family)}>{characters}</text>')[1])
    assert box.text == characters and complex_faces(box) == [face]


def test_only_the_runs_that_hold_such_characters_get_it(convert: Convert) -> None:
    body = '<g font-family="Tahoma"><text x="10" y="50" font-size="20">abc <tspan fill="red">\u05e9\u05dc\u05d5\u05dd</tspan> def</text><text x="10" y="90">\u05e9\u05dc</text></g>'
    first, second = sorted(boxes(convert(body)[1]), key=lambda box: box.y)
    assert complex_faces(first) == [None, "Tahoma", None] and complex_faces(second) == ["Tahoma"]
    assert complex_faces(only_box(convert('<text x="10" y="50">\u05e9\u05dc</text>')[1])) == [None]   # no family: the theme's faces


def test_capitals_and_complex_script_faces_are_schema_valid(converter: Converter, tmp_path: Path) -> None:
    body = (f'<text x="10" {T} xml:lang="tr" style="text-transform:uppercase">one <tspan font-variant="small-caps">two</tspan></text>'
            f'<text x="10" y="90" font-family="Tahoma">\u0645\u0631\u062d\u0628\u0627 <tspan fill="red">\u0e44\u0e17\u0e22</tspan></text>')
    assert xsd_findings(converter, tmp_path, body) == []


# --- T14: the width of a frame ------------------------------------------------------------------------------------

@pytest.mark.parametrize("content,characters,boundaries", [("abcdefg", 7, 0), ("a b c d", 7, 0), ('ab<tspan fill="red">cde</tspan>fg', 7, 2)])
def test_the_frame_is_an_estimate_of_six_tenths_of_an_em_per_character(convert: Convert, content: str, characters: int, boundaries: int) -> None:
    """svg2ooxml's estimate: 0.6 em per stored character, spaces included, and per run boundary; the anchored edge is exact.

    Chromium's "a b c d" at 20 px Arial advances 60.05 px (a space is 5.56 px, not 12): the frame is wider than the
    ink, by 6.4 px for every space. With wrap="none" nothing is laid out by that width; only the edge on x matters.
    """
    box = only_box(convert(f'<text x="100" {T}>{content}</text>')[1])
    assert box.x == pytest.approx(100, abs=0.06) and box.w == pytest.approx(12 * (characters + boundaries), abs=0.06)


def test_preserved_spaces_are_counted_like_any_character(convert: Convert) -> None:
    preserved = only_box(convert(f'<text x="100" {T} xml:space="preserve" text-anchor="end">a   b  </text>')[1])
    assert preserved.text == "a   b  " and preserved.w == pytest.approx(7 * 12, abs=0.06) and preserved.x + preserved.w == pytest.approx(100, abs=0.06)
