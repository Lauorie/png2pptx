"""text.dominant-baseline, text.alignment-baseline, text.baseline-shift: where the baseline of a text and of its runs is.

A DrawingML text has one alphabetic baseline, so the baseline of the whole text is folded into the frame's position
and a run that leaves it carries ``a:rPr baseline``. The expected offsets are the ones Chromium draws
(``chromium_text_probes.BASELINE_FACES`` and ``INLINE_RISES``, reproduced by ``test_chromium_probes``).
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Optional

import pytest

from conftest import Converted
from features.chromium_text_probes import ALPHABETIC, BASELINE_FACES, INLINE_RISES, inline, text
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import Converter

Convert = Callable[..., Converted]
SHRINK = 0.62  # the share of its nominal size at which a renderer draws a shifted run (svgpptx.text_runs.SCRIPT_AUTO_SHRINK)
FAMILIES = {"Arial": "Arial, Helvetica, sans-serif", "Times New Roman": "Georgia, serif", "Courier New": "Menlo, Consolas, monospace"}
CASES = [(family, value, em) for family, _, table in BASELINE_FACES for value, em in table.items()]


def baseline(rise_px: float, size_px: float = 20) -> Optional[int]:
    """``a:rPr baseline`` for a rise in px: a share of the nominal size, which is the real one divided by ``SHRINK``."""
    return round(rise_px / size_px * SHRINK * 100_000) or None


def top(convert: Convert, body: str) -> float:
    return only_box(convert(body)[1]).y


# --- text.dominant-baseline -----------------------------------------------------------------------------

@pytest.mark.parametrize("family,value,em", CASES)
def test_dominant_baseline_moves_the_text_as_chromium_does(convert: Convert, family: str, value: str, em: float) -> None:
    box = only_box(convert(text(f'font-family="{family}" dominant-baseline="{value}"'))[1])
    assert (box.x, box.y) == pytest.approx((10, 50 + em * 20 - ASCENT * 20), abs=0.06)
    assert [run.baseline for run in box.runs] == [None]


@pytest.mark.parametrize("value", ALPHABETIC)
def test_values_that_keep_the_alphabetic_baseline(convert: Convert, value: str) -> None:
    assert top(convert, text(f'font-family="Arial" dominant-baseline="{value}"')) == pytest.approx(50 - ASCENT * 20, abs=0.06)


@pytest.mark.parametrize("family,value,em", [case for case in CASES if case[1] in ("central", "middle", "hanging")])
def test_the_metrics_follow_the_kind_of_the_family_list(convert: Convert, family: str, value: str, em: float) -> None:
    """The first family may be any face; its kind (the generic at the end of the list, or the name) picks the metrics."""
    assert top(convert, text(f'font-family="{FAMILIES[family]}" dominant-baseline="{value}"')) == pytest.approx(50 + em * 20 - ASCENT * 20, abs=0.06)


@pytest.mark.parametrize("body", [
    text('font-family="Arial" style="dominant-baseline:central"'),
    "<style>.c{dominant-baseline:central}</style>" + text('font-family="Arial" class="c"'),
    '<g dominant-baseline="central">' + text('font-family="Arial"') + "</g>",
    '<g style="dominant-baseline:central" font-family="Arial"><g>' + text() + "</g></g>",
    text('font-family="Arial" alignment-baseline="central"'),
    text('font-family="Arial" dominant-baseline="hanging" alignment-baseline="central"'),   # the alignment baseline wins on the element
    text('font-family="Arial"', '<tspan dominant-baseline="central">Abc</tspan>'),
])
def test_however_the_baseline_is_declared(convert: Convert, body: str) -> None:
    box = only_box(convert(body)[1])
    assert (box.text, box.y) == ("Abc", pytest.approx(50 + 0.35 * 20 - ASCENT * 20, abs=0.06))
    assert [run.baseline for run in box.runs] == [None] * len(box.runs)


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_the_anchor_is_untouched(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    box = only_box(convert(text(f'font-family="Arial" dominant-baseline="hanging" text-anchor="{anchor}"', x=120))[1])
    assert (box.algn, box.x + edge * box.w, box.y) == (algn, pytest.approx(120, abs=0.06), pytest.approx(50 + 0.72 * 20 - ASCENT * 20, abs=0.06))


def test_under_a_scale_and_a_translation(convert: Convert) -> None:
    body = '<g transform="translate(30 10) scale(2)">' + text('font-family="Arial" dominant-baseline="central"') + "</g>"
    box = only_box(convert(body, width=400, height=300)[1])
    assert (box.x, box.y) == pytest.approx((50, 10 + 2 * (50 + 7 - ASCENT * 20)), abs=0.1)


@pytest.mark.parametrize("anchor", ["start", "middle", "end"])
def test_a_rotated_axis_label_on_its_central_baseline(convert: Convert, anchor: str) -> None:
    """rotate(-90): the text's own downward direction points right, so a central baseline moves the label 0.35 em to the right."""
    label = f'<text x="64" y="147" text-anchor="{anchor}" dominant-baseline="central" font-size="12" font-family="Arial" transform="rotate(-90 64 147)">Accuracy</text>'
    box = only_box(convert(label, width=300, height=300)[1])
    assert box.rot == pytest.approx(270, abs=0.001)
    assert box.anchor_point(anchor, 12) == pytest.approx((64 + 0.35 * 12, 147), abs=0.1)
    plain = only_box(convert(label.replace('dominant-baseline="central" ', ""), width=300, height=300)[1])
    assert box.x - plain.x == pytest.approx(0.35 * 12, abs=0.06) and box.y == pytest.approx(plain.y, abs=0.06)


def test_every_line_of_a_stacked_text_and_a_text_without_y(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20" font-family="Arial" dominant-baseline="hanging"><tspan x="10">one</tspan><tspan x="10" dy="1.2em">two</tspan></text>'
    assert [(box.text, box.y) for box in boxes(convert(body)[1])] == [("one", pytest.approx(48.4, abs=0.06)), ("two", pytest.approx(72.4, abs=0.06))]
    assert top(convert, '<text x="10" font-size="20" font-family="Arial" dominant-baseline="text-before-edge">Top</text>') == pytest.approx(18 - ASCENT * 20, abs=0.06)


def test_a_smaller_run_on_a_central_baseline_is_centred_on_it(convert: Convert) -> None:
    box = only_box(convert(text('font-family="Arial" dominant-baseline="central"', 'A<tspan font-size="10">B</tspan>C'))[1])
    assert box.y == pytest.approx(50 + 7 - ASCENT * 20, abs=0.06)
    assert [(run.text, run.baseline) for run in box.runs] == [("A", None), ("B", baseline(3.5, 10)), ("C", None)]  # 0.35 em of 20 - 0.35 em of 10


# --- text.alignment-baseline, text.baseline-shift: runs --------------------------------------------------

@pytest.mark.parametrize("attributes,rise,after", INLINE_RISES)
def test_the_rise_of_an_inline_run(convert: Convert, attributes: str, rise: float, after: float) -> None:
    size = 10 if 'font-size="10"' in attributes else 20
    box = only_box(convert(inline(attributes))[1])
    assert [(run.text, run.baseline) for run in box.runs] == [("A", None), ("B", baseline(rise, size)), ("C", baseline(after))]
    assert (box.x, box.y, box.lines) == (pytest.approx(10, abs=0.06), pytest.approx(50 - ASCENT * 20, abs=0.06), 1)


def test_a_raised_run_is_written_larger_by_what_a_renderer_shrinks_it(convert: Convert) -> None:
    """Drawn size = written size x 0.62 if the renderer shrinks a shifted run by that share (LibreOffice, by eye; PowerPoint not verified)."""
    box = only_box(convert(text("", 'x<tspan baseline-shift="super" font-size="12">2</tspan>'))[1])
    assert [run.size_pt for run in box.runs] == [15.0, 14.52]
    assert box.runs[1].size_pt * SHRINK == pytest.approx(12 * 0.75, abs=0.01)


@pytest.mark.parametrize("body,expected", [
    ('<g baseline-shift="super">' + text("", "A<tspan>B</tspan>") + "</g>", [None, None]),                       # not inherited
    (text('style="baseline-shift:super"', "A<tspan>B</tspan>"), [None, None]),                                    # on the text: the line moves
    ("<style>.up{baseline-shift:6px}</style>" + text("", 'A<tspan class="up">B</tspan>'), [None, baseline(6)]),
    (text("", 'A<tspan style="baseline-shift:-0.25em">B</tspan>'), [None, baseline(-5)]),
    (text("", 'A<tspan baseline-shift="3pt">B</tspan>'), [None, baseline(4)]),
    (text("", 'A<tspan baseline-shift="bogus">B</tspan>'), [None, None]),
])
def test_baseline_shift_however_it_is_declared(convert: Convert, body: str, expected: List[Optional[int]]) -> None:
    assert [run.baseline for run in only_box(convert(body)[1]).runs] == expected


def test_baseline_shift_on_the_text_moves_the_line(convert: Convert) -> None:
    assert top(convert, text('font-family="Arial" baseline-shift="super"')) == pytest.approx(50 - 11 - ASCENT * 20, abs=0.06)
    assert top(convert, text('font-family="Arial" baseline-shift="-4"')) == pytest.approx(50 + 4 - ASCENT * 20, abs=0.06)


def test_a_dy_on_the_first_characters_moves_the_line_and_later_ones_are_runs(convert: Convert) -> None:
    box = only_box(convert(text("", '<tspan dy="5">AB</tspan>C<tspan dy="-9">D</tspan>'))[1])
    assert (box.text, box.y) == ("ABCD", pytest.approx(55 - ASCENT * 20, abs=0.06))
    assert [(run.text, run.baseline) for run in box.runs if run.baseline] == [("D", baseline(9))]


def test_the_characters_after_a_dy_tspan_stay_shifted_as_in_a_browser(convert: Convert) -> None:
    """Chromium draws ' end' 5 px lower too: a dy is not undone at the end tag (probe 'inline rise dy=...')."""
    box = only_box(convert(text("", 'E<tspan dy="5" font-size="12">2</tspan> end'))[1])
    assert [(run.text, run.baseline) for run in box.runs] == [("E", None), ("2", baseline(-5, 12)), (" end", baseline(-5))]


def test_runs_keep_anchor_rotation_and_scale(convert: Convert) -> None:
    body = '<g transform="scale(2)">' + text('text-anchor="middle"', 'x<tspan baseline-shift="super" font-size="12">2</tspan>', x=60) + "</g>"
    box = only_box(convert(body, width=400, height=300)[1])
    assert (box.algn, box.x + box.w / 2) == ("ctr", pytest.approx(120, abs=0.1))
    assert [(run.text, run.baseline) for run in box.runs] == [("x", None), ("2", baseline(6.6, 12))]   # a ratio: the scale cancels
    turned = only_box(convert('<text x="50" y="150" font-size="20" transform="rotate(-90 50 150)">x<tspan dy="-6" font-size="12">2</tspan></text>')[1])
    assert (turned.rot, [run.baseline for run in turned.runs]) == (pytest.approx(270), [None, baseline(6, 12)])


def test_the_output_is_schema_valid(converter: Converter, tmp_path: Path) -> None:
    body = (text('dominant-baseline="central"', 'A<tspan baseline-shift="900%">B</tspan><tspan baseline-shift="-1e9">C</tspan>')
            + text('alignment-baseline="hanging"', 'D<tspan dy="-4">E</tspan> f', y=120))
    assert xsd_findings(converter, tmp_path, body) == []
