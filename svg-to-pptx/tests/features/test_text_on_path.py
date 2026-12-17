"""text.text-path after review round 1: offsets of the text (T4), side (T5), characters off the path (T6), pieces of whole words (T10).

Chromium's glyph positions are in ``chromium_fix1_probes`` ("textPath ..." probes).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable, List

import pytest

from conftest import Converted, svg_document
from features.chromium_fix1_probes import ARC, ARC_LABEL, LINE, LONG, SHORT_LINE, UNKERNED_LABEL, UNKERNED_STARTS, on_path
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import ConversionWarning, Converter

Convert = Callable[..., Converted]
ARIAL = {**dict.fromkeys("abdeghnopqu", 0.556), **dict.fromkeys("ijl", 0.222), **dict.fromkeys("ckxyz", 0.5), "T": 0.611, "t": 0.278, "r": 0.333, "s": 0.5,
         "f": 0.278, "m": 0.833, "w": 0.722, "v": 0.5, " ": 0.278}


# --- T4 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes,x,y", [('dy="-10"', 50, 90), ('dx="20" dy="5"', 70, 105), ('x="30" y="77"', 80, 100), ('dy="0.5em"', 50, 110),
                                            ('style="fill:#ff0000" dy="-10"', 50, 90), ('dx="10 99" dy="-10 99"', 60, 90)])
def test_dx_dy_and_x_of_the_text_move_a_text_on_a_line(convert: Convert, attributes: str, x: float, y: float) -> None:
    """Chromium: dy lifts the text off the path, dx and x move it along; y is ignored (probes 'textPath: ...')."""
    box = only_box(convert(on_path(LINE, attributes))[1])
    assert (box.text, box.rot) == ("Abc def", 0) and (box.x, box.y + ASCENT * 20) == pytest.approx((x, y), abs=0.06)


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_the_offsets_keep_the_anchor_and_follow_a_transform(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    body = f'<g transform="translate(10 20)">{on_path(LINE, "dx=" + chr(34) + "20" + chr(34) + " dy=" + chr(34) + "5" + chr(34), f"startOffset=" + chr(34) + "100" + chr(34) + f" text-anchor=" + chr(34) + anchor + chr(34))}</g>'
    box = only_box(convert(body)[1])
    assert (box.algn, box.x + edge * box.w, box.y + ASCENT * 20) == (algn, pytest.approx(50 + 100 + 20 + 10, abs=0.06), pytest.approx(125, abs=0.06))


def test_offsets_on_the_textpath_itself_are_ignored_and_those_of_a_tspan_inside_count(convert: Convert) -> None:
    """Chromium: dx / dy on the textPath do nothing; a tspan's dx is a gap in front of it and its dy lowers what follows (c at 82.25, y = 105)."""
    box = only_box(convert(on_path(LINE, "", 'dx="5" dy="-10"'))[1])
    assert (box.x, box.y + ASCENT * 20) == pytest.approx((50, 100), abs=0.06)
    inner = only_box(convert(on_path(LINE, content='ab<tspan dy="5" dx="10">cd</tspan>ef'))[1])
    assert [(run.text, run.spacing) for run in inner.runs] == [("a", None), ("b", 750), ("cd", None), ("ef", None)]
    assert [round((run.baseline or 0) / 100_000 * run.size_pt / 0.75, 2) for run in inner.runs] == [0, 0, -5, -5]


def test_dy_on_a_curve_is_at_right_angles_to_it_and_dx_runs_along_it(convert: Convert) -> None:
    """Chromium: with dy = -5 the first glyph starts at (54.85, 199.81), 5 px outside the arc; with dx = 15 at (60.64, 185.04)."""
    lifted = boxes(convert(on_path(ARC, 'dy="-5"'))[1])[0]
    x, y = lifted.anchor_point("start", 20)
    assert math.hypot(x - 200, y - 200) == pytest.approx(145, abs=1.7) and (x, y) == pytest.approx((54.85, 199.81), abs=1.7)   # 0.08 em of 20 px
    moved = boxes(convert(on_path(ARC, 'dx="15"'))[1])[0]
    assert moved.anchor_point("start", 20) == pytest.approx((60.64, 185.04), abs=1.7)


# --- T5 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("declared", ['side="right"', 'side="RIGHT"', 'side=" right "'])
def test_side_right_runs_from_the_end_of_the_path_upside_down(convert: Convert, declared: str) -> None:
    """Chromium: the first glyph starts at the path's end (350, 100) and every glyph is turned by 180 degrees."""
    box = only_box(convert(on_path(LINE, "", declared))[1])
    assert box.text == "Abc def" and box.rot == pytest.approx(180, abs=0.01)
    assert box.anchor_point("start", 20) == pytest.approx((350, 100), abs=0.06)


@pytest.mark.parametrize("anchor,point", [("start", 200), ("middle", 200), ("end", 200)])
def test_side_right_with_an_offset_and_an_anchor(convert: Convert, anchor: str, point: float) -> None:
    """Chromium (middle, offset 50): the glyphs run from 333.92 to 266.08, centred 50 from the end; here 150 from the end."""
    box = only_box(convert(on_path(LINE, "", f'side="right" startOffset="150" text-anchor="{anchor}"'))[1])
    assert box.anchor_point(anchor, 20) == pytest.approx((point, 100), abs=0.06) and box.rot == pytest.approx(180, abs=0.01)


def test_side_right_on_an_arc_and_side_left(convert: Convert) -> None:
    """Chromium: on the arc the text starts at its end (340.16, 200.05) and runs back over the top."""
    first = boxes(convert(on_path(ARC, "", 'side="right"'))[1])[0]
    assert first.anchor_point("start", 20) == pytest.approx((340.16, 200.05), abs=1.7) and 240 < first.rot < 270
    left = boxes(convert(on_path(ARC, "", 'side="left"'))[1])[0]
    assert left.anchor_point("start", 20) == pytest.approx((60, 200), abs=1.7)


# --- T6 -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path_attributes,content,drawn,clipped,x", [
    ("", LONG, "The quick b", 16, 50.0), ('startOffset="-20"', "The quick", "e quick", 2, 53.34),
    ('text-anchor="middle" startOffset="50%"', "The quick brown fox", "quick brow", 7, 50.51),
    ('text-anchor="end" startOffset="100%"', "The quick brown fox", "k brown fox", 7, 47.69), ('side="right"', LONG, "The quick b", 16, 150.0),
])
def test_characters_off_the_path_are_left_out_and_reported(converter: Converter, tmp_path: Path, path_attributes: str, content: str, drawn: str,
                                                           clipped: int, x: float) -> None:
    """Chromium draws a glyph only while its midpoint is on the path (the x of every other glyph is 0 in the probes)."""
    result = converter.convert_text(svg_document(on_path(SHORT_LINE, "", path_attributes, content)), tmp_path / "c.pptx")
    from conftest import slide_root  # noqa: PLC0415
    box = only_box(slide_root(tmp_path / "c.pptx"))
    assert box.text == drawn and box.anchor_point("start", 20)[0] == pytest.approx(x, abs=0.1)
    assert ConversionWarning.TEXT_CLIPPED in result.warnings and result.stats["text_clipped"] == clipped
    assert ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings


def test_clipping_on_a_curve_under_a_transform_and_no_warning_when_everything_fits(converter: Converter, tmp_path: Path) -> None:
    """Chromium draws 'The quick br' of the text that starts half way along a quarter circle."""
    quarter = '<path id="p" d="M60 200 A140 140 0 0 1 200 60" fill="none"/>'
    body = f'<g transform="translate(5 5)">{on_path(quarter, "", "startOffset=" + chr(34) + "50%" + chr(34), LONG)}</g>'
    result = converter.convert_text(svg_document(body), tmp_path / "q.pptx")
    from conftest import slide_root  # noqa: PLC0415
    assert "".join(box.text for box in boxes(slide_root(tmp_path / "q.pptx"))) == "The quick br"
    assert (ConversionWarning.TEXT_CLIPPED in result.warnings, result.stats["text_clipped"]) == (True, 15)
    fits = converter.convert_text(svg_document(ARC_LABEL), tmp_path / "f.pptx")
    assert ConversionWarning.TEXT_CLIPPED not in fits.warnings and fits.stats["text_clipped"] == 0
    nothing = converter.convert_text(svg_document(on_path(SHORT_LINE, "", 'startOffset="500"', "Gone") + '<rect width="5" height="5"/>'), tmp_path / "n.pptx")
    assert nothing.ok and nothing.stats["text_clipped"] == 4 and boxes(slide_root(tmp_path / "n.pptx")) == []


# --- T10 ----------------------------------------------------------------------------------------------------------

def test_a_label_on_a_gentle_arc_is_cut_between_its_words_and_keeps_its_spaces(convert: Convert) -> None:
    """Three frames of whole words (it was Text|alon|g an|arc, stored 'Textalong anarc'); each starts where Chromium starts that word."""
    assert [piece.text for piece in boxes(convert(ARC_LABEL)[1])] == ["Text ", "along ", "an arc"]
    pieces = boxes(convert(UNKERNED_LABEL)[1])
    assert [piece.text for piece in pieces] == ["bent ", "along ", "an arc"]
    for piece in pieces:
        assert piece.anchor_point("start", 20) == pytest.approx(UNKERNED_STARTS[piece.text], abs=1.7), piece.text   # within 0.08 em of the curve


def test_the_path_is_taken_in_the_user_space_of_the_text(convert: Convert) -> None:
    """Chromium: the path's own transform counts, its ancestors' do not (the text starts at (60, 130)); a group around both moves both."""
    body = ('<g transform="translate(100 50)"><path id="p" d="M50 100 H350" fill="none" transform="translate(0 30)"/></g>'
            '<text font-size="20" font-family="Arial"><textPath href="#p" startOffset="10">Abc def</textPath></text>')
    box = only_box(convert(body)[1])
    assert (box.x, box.y + ASCENT * 20) == pytest.approx((60, 130), abs=0.06)
    both = only_box(convert(f'<g transform="translate(10 20)">{on_path(LINE, "", "startOffset=" + chr(34) + "100" + chr(34))}</g>')[1])
    assert (both.x, both.y + ASCENT * 20) == pytest.approx((160, 120), abs=0.06)


def _sagitta(radius: float, chord: float) -> float:
    return radius - math.sqrt(max(0.0, radius ** 2 - (chord / 2) ** 2))


@pytest.mark.parametrize("radius", [60, 140, 400])
@pytest.mark.parametrize("size", [12, 20, 36])
def test_pieces_are_whole_words_wherever_the_words_fit_their_chord(convert: Convert, radius: int, size: int) -> None:
    """A word is cut only when the path rises more than 0.16 em over its chord; the stored text is the label, spaces included."""
    label = "text on a curve stays in words"
    body = (f'<path id="p" d="M {450 - radius} 450 A {radius} {radius} 0 1 1 {450 + radius} 450" fill="none"/>'
            f'<text font-size="{size}" font-family="Arial"><textPath href="#p">{label}</textPath></text>')
    result, root = convert(body, width=900, height=900)[:2]
    pieces: List[str] = [piece.text for piece in boxes(root)]
    drawn = "".join(pieces)
    assert label.startswith(drawn) and (drawn == label or ConversionWarning.TEXT_CLIPPED in result.warnings)
    for word in drawn.split():
        width = sum(ARIAL[c] for c in word) * size
        if _sagitta(radius, width) <= 0.14 * size and word in label.split():   # rises less than 0.16 em over its chord, with a margin: never cut
            assert any(word in piece.split() for piece in pieces), (word, pieces)
    assert all(not piece.startswith(" ") for piece in pieces) and all(piece.strip() for piece in pieces)
    assert len(pieces) <= len(drawn.replace(" ", ""))   # and never more frames than characters


def test_a_word_too_long_for_one_chord_is_cut_between_grapheme_clusters(convert: Convert) -> None:
    body = on_path('<path id="p" d="M150 200 A50 50 0 0 1 250 200" fill="none"/>', content="re&#x301;sume&#x301;s a&#x1F468;&#x200D;&#x1F469;&#x200D;&#x1F467;b")
    pieces = [piece.text for piece in boxes(convert(body)[1])]
    assert "".join(pieces) == "résumés a\U0001F468‍\U0001F469‍\U0001F467b" and len(pieces) > 2
    assert not any(piece[0] in "́‍" or piece.rstrip()[-1] == "‍" for piece in pieces)


def test_the_new_forms_are_schema_valid(converter: Converter, tmp_path: Path) -> None:
    body = (on_path(ARC, 'dy="-5"', 'side="right"', LONG) + on_path(SHORT_LINE.replace('id="p"', 'id="q"'), 'dx="5"', "", LONG).replace("#p", "#q"))
    assert xsd_findings(converter, tmp_path, body) == []
