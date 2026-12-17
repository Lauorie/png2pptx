"""Rows text.text-length, text.writing-mode, text.bidi and text.text-path.

Chromium's layout of every form is in ``chromium_text_probes`` (textLength, vertical text, right-to-left text, text
on a path) and is reproduced by ``test_chromium_probes``.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

import pytest

from conftest import Converted, slide_root, svg_document
from features.chromium_text_probes import ON_A_LINE, ON_AN_ARC, UP_HILL, text
from features.textkit import ASCENT, boxes, only_box, xsd_findings
from svgpptx import ConversionWarning, Converter

Convert = Callable[..., Converted]
ARIAL = 'font-family="Arial"'
NATURAL = 67.82  # the advance of "Abc def" in 20 px Arial
ARIAL_ADVANCE = {**dict.fromkeys("abdeghnopqu", 0.556), **dict.fromkeys("ijl", 0.222), "R": 0.722, "s": 0.5, "t": 0.278, "r": 0.333, " ": 0.278}


def spacing_px(box) -> list:  # type: ignore[no-untyped-def]
    return [(run.spacing or 0) / 75 for run in box.runs]


# --- text.text-length ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("length", [200, 100, 40, 67.82])
@pytest.mark.parametrize("adjust", ["", 'lengthAdjust="spacing"', 'lengthAdjust="spacingAndGlyphs"'])
def test_text_length_is_spacing_between_the_characters(convert: Convert, length: float, adjust: str) -> None:
    """Chromium: (length - natural advance) / 6 more after each of the first six characters (probe 'textLength adds spacing')."""
    box = only_box(convert(text(f'{ARIAL} textLength="{length}" {adjust}', "Abc def"))[1])
    extra = (length - NATURAL) / 6
    assert (box.text, [run.text for run in box.runs]) == ("Abc def", ["Abc de", "f"])
    assert spacing_px(box) == pytest.approx([extra, 0], abs=0.01)
    assert NATURAL + 6 * spacing_px(box)[0] == pytest.approx(length, abs=0.05)   # the drawn advance is the stated length
    assert (box.x, box.y) == pytest.approx((10, 50 - ASCENT * 20), abs=0.06)


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_a_stretched_text_keeps_its_anchor(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    box = only_box(convert(text(f'{ARIAL} textLength="200" text-anchor="{anchor}"', "Abc def", x=150))[1])
    assert (box.algn, box.x + edge * box.w) == (algn, pytest.approx(150, abs=0.06))
    assert spacing_px(box)[-1] == 0   # nothing after the last character: the anchored length is the stated one


def test_text_length_with_runs_letter_spacing_and_units(convert: Convert) -> None:
    box = only_box(convert(text(f'{ARIAL} textLength="200" letter-spacing="2"', 'Abc <tspan fill="#ff0000" font-weight="bold">def</tspan>'))[1])
    assert [(run.text, run.colour) for run in box.runs] == [("Abc ", None), ("de", "FF0000"), ("f", "FF0000")]
    bold = (0.611 + 0.556 + 0.333) * 20   # Arial Bold advances of d, e, f
    regular = (0.667 + 0.556 + 0.5 + 0.278) * 20
    assert regular + bold + 6 * spacing_px(box)[0] == pytest.approx(200, abs=0.1)
    assert spacing_px(box)[-1] == pytest.approx(2, abs=0.01)   # its own letter spacing stays
    wide = only_box(convert(f'<g transform="scale(2)">{text(f"{ARIAL} textLength=" + chr(34) + "10em" + chr(34), "Abc def")}</g>', width=800, height=300)[1])
    assert spacing_px(wide)[0] == pytest.approx(2 * (200 - NATURAL) / 6, abs=0.03)


def test_text_length_on_a_tspan_and_on_texts_it_cannot_stretch(convert: Convert) -> None:
    box = only_box(convert(text(ARIAL, 'ab <tspan textLength="100">cdef</tspan> gh'))[1])
    assert [(run.text, round(px, 2)) for run, px in zip(box.runs, spacing_px(box))] == [("ab ", 0), ("cde", 20.73), ("f", 0), (" gh", 0)]
    assert [run.spacing for run in only_box(convert(text(f'{ARIAL} textLength="50"', "A"))[1]).runs] == [None]
    assert [run.spacing for run in only_box(convert(text(f'{ARIAL} textLength="0"', "Abc"))[1]).runs] == [None]


# --- text.writing-mode ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes", ['writing-mode="tb"', 'writing-mode="tb-rl"', 'writing-mode="vertical-rl"', 'style="writing-mode:vertical-rl"',
                                        'style="writing-mode:vertical-lr"', 'class="v"'])
def test_a_vertical_text_is_a_column_from_y_centred_on_x(convert: Convert, attributes: str) -> None:
    """Chromium: the characters run down from y = 50, the column is centred on x = 100 (89..111), for -rl and -lr alike."""
    box = only_box(convert("<style>.v{writing-mode:vertical-rl}</style>" + text(f"{ARIAL} {attributes}", "Abc def", x=100))[1])
    assert (box.vert, box.text, box.algn) == ("eaVert", "Abc def", "l")
    assert (box.x + box.w / 2, box.y, box.w) == pytest.approx((100, 50, 30), abs=0.06)
    assert box.h >= NATURAL   # long enough for the line


@pytest.mark.parametrize("anchor,algn,share", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_the_anchor_of_a_vertical_text_is_along_the_column(convert: Convert, anchor: str, algn: str, share: float) -> None:
    box = only_box(convert(text(f'{ARIAL} writing-mode="vertical-rl" text-anchor="{anchor}"', "Abc def", x=100, y=150))[1])
    assert (box.algn, box.y + share * box.h, box.x + box.w / 2) == (algn, pytest.approx(150, abs=0.06), pytest.approx(100, abs=0.06))


def test_vertical_text_from_a_group_under_a_transform_and_with_runs(convert: Convert) -> None:
    body = '<g writing-mode="tb" transform="translate(50 20)">' + text(ARIAL, '中文<tspan fill="#ff0000">Ab</tspan>', x=100) + "</g>"
    box = only_box(convert(body)[1])
    assert (box.vert, [(run.text, run.colour) for run in box.runs]) == ("eaVert", [("中文", None), ("Ab", "FF0000")])
    assert (box.x + box.w / 2, box.y) == pytest.approx((150, 70), abs=0.06)


@pytest.mark.parametrize("style,vert", [("text-orientation:mixed", "eaVert"), ("text-orientation:upright", "wordArtVert"), ("text-orientation:sideways", "vert")])
def test_text_orientation_chooses_how_the_letters_stand(convert: Convert, style: str, vert: str) -> None:
    assert only_box(convert(text(f'{ARIAL} style="writing-mode:vertical-rl;{style}"', "Abc", x=100))[1]).vert == vert


@pytest.mark.parametrize("attributes", ['writing-mode="lr"', 'writing-mode="lr-tb"', 'writing-mode="horizontal-tb"', 'writing-mode="rl"', ""])
def test_horizontal_writing_modes_are_untouched(convert: Convert, attributes: str) -> None:
    box = only_box(convert(text(f"{ARIAL} {attributes}", "Abc def", x=100))[1])
    assert (box.vert, box.x, box.y) == (None, pytest.approx(100, abs=0.06), pytest.approx(50 - ASCENT * 20, abs=0.06))


# --- text.bidi ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("sample", ["שלום עולם", "مرحبا بالعالم", "Hello שלום world"])
@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
def test_hebrew_and_arabic_are_aligned_by_the_anchor_alone(convert: Convert, sample: str, anchor: str, algn: str, edge: float) -> None:
    """Chromium: in a left-to-right document a Hebrew text with anchor start begins at x (probe 'Hebrew starts at x')."""
    box = only_box(convert(text(f'{ARIAL} text-anchor="{anchor}"', sample, x=100))[1])
    assert (box.text, box.algn, box.rtl) == (sample, algn, None)
    assert box.x + edge * box.w == pytest.approx(100, abs=0.06)


@pytest.mark.parametrize("anchor,algn,edge", [("start", "r", 1.0), ("middle", "ctr", 0.5), ("end", "l", 0.0)])
def test_direction_rtl_mirrors_the_anchor(convert: Convert, anchor: str, algn: str, edge: float) -> None:
    for body in (text(f'{ARIAL} direction="rtl" text-anchor="{anchor}"', "Hello world", x=100), f'<g style="direction:rtl">{text(f"text-anchor={chr(34)}{anchor}{chr(34)}", "שלום", x=100)}</g>'):
        box = only_box(convert(body)[1])
        assert (box.algn, box.rtl) == (algn, "1")
        assert box.x + edge * box.w == pytest.approx(100, abs=0.06)


def test_right_to_left_runs_keep_their_styling_and_order(convert: Convert) -> None:
    box = only_box(convert(text(ARIAL, 'שלום <tspan fill="#ff0000" font-weight="bold">עולם</tspan> ok', x=100))[1])
    assert [(run.text, run.colour, run.bold) for run in box.runs] == [("שלום ", None, False), ("עולם", "FF0000", True), (" ok", None, False)]
    assert (box.algn, box.x) == ("l", pytest.approx(100, abs=0.06))


# --- text.text-path ----------------------------------------------------------------------------------------------

def test_text_on_a_straight_path_is_a_text_on_that_line(convert: Convert) -> None:
    """Chromium: 'Straight' centred on (105, 100), the middle of the path (probe 'text on a straight path')."""
    box = only_box(convert(ON_A_LINE)[1])
    assert (box.text, box.algn, box.rot) == ("Straight", "ctr", 0)
    assert (box.x + box.w / 2, box.y) == pytest.approx((105, 100 - ASCENT * 20), abs=0.06)
    _, root = convert(ON_A_LINE)
    assert root.find(".//{*}prstTxWarp") is None   # ordinary text, no WordArt frame


def test_text_up_a_sloping_path_is_rotated_about_its_start(convert: Convert) -> None:
    """Chromium: the first character starts at (64.14, 235.86), 20 px along the path, every glyph turned by -45 degrees."""
    box = only_box(convert(UP_HILL)[1])
    assert (box.text, box.rot) == ("Up hill", pytest.approx(315, abs=0.01))
    assert box.anchor_point("start", 20) == pytest.approx((64.14, 235.86), abs=0.1)


@pytest.mark.parametrize("path,offset,anchor,point,angle", [
    ("M10 100 H200", "0", "start", (10, 100), 0), ("M10 100 h190", "100%", "end", (200, 100), 0), ("M100 20 V200", "30", "start", (100, 50), 90),
    ("M10 10 L60 60 L110 110", "50%", "middle", (60, 60), 45), ("M200 100 L10 100", "10", "start", (190, 100), 180),
])
def test_offsets_anchors_and_directions_on_straight_paths(convert: Convert, path: str, offset: str, anchor: str, point: tuple, angle: float) -> None:
    body = f'<path id="q" d="{path}" fill="none"/><text font-size="20" {ARIAL} text-anchor="{anchor}"><textPath xlink:href="#q" startOffset="{offset}">Word</textPath></text>'
    box = only_box(convert(body)[1])
    assert box.rot == pytest.approx(angle, abs=0.01)
    assert box.anchor_point(anchor, 20) == pytest.approx(point, abs=0.1)


def test_runs_styling_and_a_transformed_path(convert: Convert) -> None:
    body = ('<defs><path id="q" d="M0 0 L100 0" transform="translate(50 80)"/></defs><text font-size="20" fill="#0000ff">'
            '<textPath href="#q" font-weight="bold">Go <tspan fill="#ff0000">red</tspan></textPath></text>')
    box = only_box(convert(body)[1])
    assert [(run.text, run.colour, run.bold) for run in box.runs] == [("Go ", "0000FF", True), ("red", "FF0000", True)]
    assert (box.x, box.y) == pytest.approx((50, 80 - ASCENT * 20), abs=0.06)


CURVED = ON_AN_ARC


# Chromium for CURVED (probe 'text on an arc'): where each glyph starts on the arc and how far it is turned
ARC_GLYPHS = {"H": (51.77, 89.41, -48.8), "R": (59.83, 81.56, -30.3), "I": (64.89, 78.72, -23.7), "T": (66.9, 77.78, -18.4),
              "A": (71.1, 76.35, -10.3), "G": (76.3, 75.36, -0.9), "W": (90.05, 76.58, 22.5), "L": (101.3, 82.44, 41.0), "K": (104.72, 85.39, 49.1)}


def test_text_on_an_arc_is_cut_into_straight_pieces_along_the_arc(convert: Convert) -> None:
    """Every piece starts where Chromium starts its first glyph and is turned like the glyphs it holds."""
    pieces = boxes(convert(CURVED)[1])
    assert "".join(piece.text for piece in pieces) == "HERITAGE WALK"   # in order; the space stays in the stored text
    assert 2 <= len(pieces) <= 8 and all(piece.algn == "l" for piece in pieces)
    starts = {piece.text[0]: piece for piece in pieces}
    for letter, (x, y, turn) in ARC_GLYPHS.items():
        if letter in starts:
            piece = starts[letter]
            assert piece.anchor_point("start", 8) == pytest.approx((x, y), abs=0.5), letter
            assert turn - 5 <= (piece.rot + 180) % 360 - 180 <= turn + 8 * len(piece.text), letter   # the chord under its glyphs
    assert len(set(starts) & set(ARC_GLYPHS)) >= 3


@pytest.mark.parametrize("radius,size", [(35, 8), (100, 10), (300, 12), (25, 5)])
def test_no_piece_leaves_the_curve_by_more_than_the_tolerance(convert: Convert, radius: int, size: int) -> None:
    """The baseline of a piece lies half way into the rise of the circle over its chord, which is at most 0.16 em: the circle leaves it by 0.08 em at most."""
    body = (f'<path id="c" d="M {200 - radius} 200 A {radius} {radius} 0 0 1 {200 + radius} 200" fill="none"/>'
            f'<text font-size="{size}" font-family="Arial"><textPath href="#c" startOffset="5%">Round and round it goes</textPath></text>')
    pieces = boxes(convert(body)[1])
    assert "".join(piece.text for piece in pieces) == "Round and round it goes"
    for piece in pieces:
        x, y = piece.anchor_point("start", size)
        assert math.hypot(x - 200, y - 200) == pytest.approx(radius, abs=0.08 * size + 0.05)   # level with its first glyph, within the tolerance of the circle
        length = sum(ARIAL_ADVANCE[c] for c in piece.text.rstrip()) * size
        assert radius - math.sqrt(max(0.0, radius ** 2 - (length / 2) ** 2)) <= 0.16 * size + 0.4   # the rise over the chord: twice the tolerance
    gentle = boxes(convert(body.replace("Round and round it goes", "ab"))[1])
    assert len(pieces) > 1 and [piece.text for piece in gentle] == ["ab"]   # few pieces where the curve allows


@pytest.mark.parametrize("anchor,offset,first", [("start", "0", 0.0), ("middle", "50%", 0.5), ("end", "100%", 1.0)])
def test_offset_and_anchor_on_a_curve(convert: Convert, anchor: str, offset: str, first: float) -> None:
    body = (f'<path id="c" d="M 100 200 A 100 100 0 0 1 300 200" fill="none"/><text font-size="10" font-family="Arial" text-anchor="{anchor}">'
            f'<textPath xlink:href="#c" startOffset="{offset}">HHHH</textPath></text>')
    piece = boxes(convert(body)[1])[0]
    x, y = piece.anchor_point("start", 10)
    along = math.pi * 100 * first - first * 4 * 7.22   # the half circle is 314.16 long; HHHH is 28.9 wide
    assert (x, y) == pytest.approx((200 - 100 * math.cos(along / 100), 200 - 100 * math.sin(along / 100)), abs=0.08 * 10 + 0.15)   # level with the glyph, within the tolerance


def test_pieces_keep_runs_styling_and_other_curves(convert: Convert) -> None:
    body = ('<path id="c" d="M10 100 Q100 0 190 100" fill="none"/><g fill="#0000ff"><text font-size="12" font-family="Arial">'
            '<textPath href="#c" font-weight="bold">Bent <tspan fill="#ff0000">red</tspan> text</textPath></text></g>')
    runs = [run for piece in boxes(convert(body)[1]) for run in piece.runs]
    assert "".join(run.text for run in runs) == "Bent red text"
    assert {run.colour for run in runs if run.text.strip() and run.text.strip() in "red"} == {"FF0000"}
    assert {run.colour for run in runs if run.text.strip() and run.text.strip() not in "red"} == {"0000FF"} and all(run.bold for run in runs)
    corner = boxes(convert('<path id="c" d="M10 100 L100 100 L100 10"/><text font-size="12"><textPath href="#c" startOffset="50">Around the corner</textPath></text>')[1])
    assert len(corner) >= 2 and {round(piece.rot) for piece in corner} >= {0, 270}


@pytest.mark.parametrize("body", [ON_A_LINE, UP_HILL, CURVED])
def test_text_on_a_path_is_ordinary_text_and_raises_no_warning(converter: Converter, tmp_path: Path, body: str) -> None:
    result = converter.convert_text(svg_document(body), tmp_path / "s.pptx")
    assert ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings
    assert slide_root(tmp_path / "s.pptx").find(".//{*}prstTxWarp") is None


def test_the_output_is_schema_valid(converter: Converter, tmp_path: Path) -> None:
    body = (text(f'{ARIAL} textLength="1e6"', "Abc") + text('writing-mode="tb" text-anchor="end" textLength="90"', "竖排 text", x=200)
            + text('direction="rtl" letter-spacing="2"', "שלום world", y=120) + CURVED + UP_HILL.replace('id="p"', 'id="p2"').replace("#p", "#p2"))
    assert xsd_findings(converter, tmp_path, body) == []


# --- right-to-left characters stay in logical order ---------------------------------------------------------

def test_hebrew_and_arabic_characters_are_kept_in_logical_order(convert: Convert) -> None:
    for sample in ("שלום עולם", "مرحبا بالعالم", "Hello שלום world"):
        assert only_box(convert(text(content=sample))[1]).text == sample


def test_a_centred_right_to_left_text_is_centred_on_x(convert: Convert) -> None:
    box = only_box(convert(text('text-anchor="middle"', "مرحبا بالعالم", x=100))[1])
    assert box.algn == "ctr" and box.x + box.w / 2 == pytest.approx(100, abs=0.06)


def test_a_latin_text_with_a_hebrew_word_stays_left_to_right(convert: Convert) -> None:
    box = only_box(convert(text(content="Hello שלום world", x=100))[1])
    assert (box.algn, box.rtl, box.x) == ("l", None, pytest.approx(100, abs=0.06))
