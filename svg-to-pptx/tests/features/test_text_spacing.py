"""text.letter-spacing: CSS letter spacing becomes the DrawingML character spacing of every run.

``a:rPr spc`` is in hundredths of a point and adds space after each character, as ``letter-spacing`` does:
``spc = px * 0.75 * 100``. The pixel values are the ones Chromium lays out
(``chromium_text_probes.LETTER_SPACING``: every character of the probe starts ``i * spacing`` later).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Optional

import pytest

from conftest import Converted
from features.chromium_text_probes import LETTER_SPACING, SPACING_PER_RUN, text
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]


def spc(pixels: float, scale: float = 1.0) -> Optional[int]:
    """The ``spc`` attribute for a spacing in px (None: the attribute is absent)."""
    return round(pixels * scale * 75) or None


def spacings(convert: Convert, body: str) -> List[Optional[int]]:
    return [run.spacing for run in only_box(convert(body)[1]).runs]


@pytest.mark.parametrize("body,pixels", LETTER_SPACING)
def test_letter_spacing_as_chromium_computes_it(convert: Convert, body: str, pixels: float) -> None:
    box = only_box(convert(body)[1])
    assert (box.text, [run.spacing for run in box.runs]) == ("Abc def", [spc(pixels)])
    assert (box.x, box.y) == pytest.approx((10, 50 - ASCENT * 20), abs=0.06)


def test_each_run_has_its_own_spacing(convert: Convert) -> None:
    box = only_box(convert(SPACING_PER_RUN)[1])
    assert [(run.text, run.size_pt, run.spacing) for run in box.runs] == [("Ab", 15.0, 225), ("cd", 15.0, None), ("ef", 7.5, 750), ("gh", 15.0, 225)]


@pytest.mark.parametrize("content,expected", [
    ('A<tspan letter-spacing="4">B</tspan>C', [None, 300, None]),
    ('A<tspan letter-spacing="0.5em" font-size="10">B</tspan>C', [None, 375, None]),
    ('<tspan letter-spacing="2">A<tspan font-weight="bold">B</tspan></tspan>C', [150, 150, None]),      # inherited by a nested tspan
    ('<tspan letter-spacing="2">A<tspan letter-spacing="normal">B</tspan>C</tspan>', [150, None, 150]),  # and switched off again
    ('<tspan style="letter-spacing:2px">A</tspan><tspan class="s">B</tspan>', [150, 300]),
])
def test_letter_spacing_on_tspans(convert: Convert, content: str, expected: List[Optional[int]]) -> None:
    assert spacings(convert, "<style>.s{letter-spacing:4px}</style>" + text("", content)) == expected


def test_the_forms_of_the_official_corpus(convert: Convert) -> None:
    title = '<text x="304" y="80" text-anchor="middle" font-size="37" font-weight="700" text-rendering="geometricPrecision" letter-spacing="-0.5">Title</text>'
    box = only_box(convert(title, width=800, height=300)[1])
    assert (box.algn, box.runs[0].spacing, box.runs[0].size_pt) == ("ctr", -38, 27.75)   # -0.5 px = -0.375 pt
    assert box.x + box.w / 2 == pytest.approx(304, abs=0.06)
    label = '<text x="29" y="18" text-anchor="middle" font-size="14" font-family="Arial, sans-serif" font-weight="700" fill="#111111" letter-spacing="0.5">AB</text>'
    assert only_box(convert(label)[1]).runs[0].spacing == 38


@pytest.mark.parametrize("wrapper,scale", [('<g transform="scale(2)">@@</g>', 2.0), ('<g transform="translate(5 5) scale(0.5)">@@</g>', 0.5),
                                           ('<g transform="matrix(1.5 0 0 1.5 10 0)"><g>@@</g></g>', 1.5)])
def test_spacing_scales_with_the_text(convert: Convert, wrapper: str, scale: float) -> None:
    run = only_box(convert(wrapper.replace("@@", text('letter-spacing="3"')))[1]).runs[0]
    assert (run.size_pt, run.spacing) == (15 * scale, spc(3, scale))


def test_spacing_in_a_larger_rendered_document_and_under_rotation(convert: Convert) -> None:
    rotated = only_box(convert('<text x="50" y="150" font-size="20" letter-spacing="3" transform="rotate(-90 50 150)">Abc</text>')[1])
    assert (rotated.rot, rotated.runs[0].spacing) == (pytest.approx(270), 225)
    assert rotated.anchor_point("start", 20) == pytest.approx((50, 150), abs=0.5)


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_spacing_keeps_the_alignment_point(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    box = only_box(convert(text(f'letter-spacing="0.2em" text-anchor="{anchor}"', "Wide <tspan letter-spacing='0'>not</tspan>", x=200))[1])
    assert (box.algn, [run.spacing for run in box.runs]) == (algn, [300, None])
    assert box.x + edge * box.w == pytest.approx(200, abs=0.06)


def test_spacing_on_stacked_lines_and_sub_superscripts(convert: Convert) -> None:
    body = ('<text x="100" y="50" font-size="20" letter-spacing="2" text-anchor="middle"><tspan x="100">one</tspan>'
            '<tspan x="100" dy="24" letter-spacing="4">two</tspan></text>')
    assert [(box.text, box.runs[0].spacing) for box in boxes(convert(body)[1])] == [("one", 150), ("two", 300)]
    script = only_box(convert(text('letter-spacing="2"', 'x<tspan dy="-8" font-size="12">2</tspan>'))[1])
    assert [(run.text, run.spacing, run.baseline) for run in script.runs] == [("x", 150, None), ("2", 150, round(8 / 12 * 0.62 * 100_000))]


def test_the_ex_unit_is_taken_as_half_an_em(convert: Convert) -> None:
    # Chromium: 10.57 px for Arial at 20 px (its x-height); the converter cannot know the face and assumes 0.5 em = 10 px.
    assert only_box(convert(text('letter-spacing="1ex"'))[1]).runs[0].spacing == pytest.approx(10.57 * 75, rel=0.06)


def test_extreme_spacing_stays_inside_the_schema(converter: Converter, tmp_path: Path) -> None:
    body = text('letter-spacing="1e7"', "Abc") + text('letter-spacing="-1e7"', "Abc", y=90) + text('letter-spacing="0.3"', "A<tspan letter-spacing='9'>b</tspan>", y=130)
    assert xsd_findings(converter, tmp_path, body) == []
