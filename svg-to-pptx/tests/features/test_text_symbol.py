"""T1: a text inside a ``<symbol>`` appears where Chromium draws it through ``<use>`` (viewBox, preserveAspectRatio, x / y, nesting).

Chromium paints every form of ``chromium_fix1_probes.SYMBOLS`` exactly where it paints the same text under the
stated matrix (both renderings are recorded there); the frame must sit where that matrix puts the text.
"""
from __future__ import annotations

from typing import Callable, Tuple

import pytest

from conftest import Converted
from features.chromium_fix1_probes import CLIPPED_SYMBOL, NESTED_SYMBOLS, OVERFLOWING_SYMBOL, SYMBOLS, symbol_body
from features.textkit import ASCENT, boxes, only_box, px
from svgpptx import ConversionWarning

Convert = Callable[..., Converted]


@pytest.mark.parametrize("name,attributes,at,use,matrix", [case[:5] for case in SYMBOLS], ids=[case[0] for case in SYMBOLS])
def test_a_text_in_a_symbol_is_placed_by_the_symbols_viewport(convert: Convert, name: str, attributes: str, at: Tuple[float, float], use: str,
                                                              matrix: Tuple[float, float, float, float]) -> None:
    result, root = convert(symbol_body(attributes, at, use))[:2]
    box = only_box(root)   # once: the symbol itself draws nothing
    scale_x, scale_y, shift_x, shift_y = matrix
    size = 16 * (scale_x * scale_y) ** 0.5   # a non-uniform scale gives the geometric mean (row text.transformed)
    assert box.text == "Hi" and px(box.runs[0].size_pt) == pytest.approx(size, abs=0.01)
    assert box.x == pytest.approx(at[0] * scale_x + shift_x, abs=0.06)
    assert box.y + ASCENT * size == pytest.approx(at[1] * scale_y + shift_y, abs=0.06)
    assert ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings


@pytest.mark.parametrize("anchor,algn,edge", [("start", "l", 0.0), ("middle", "ctr", 0.5), ("end", "r", 1.0)])
@pytest.mark.parametrize("where", ["text", "tspan", "style", "use"])
def test_the_text_keeps_its_anchor_and_styling_inside_a_symbol(convert: Convert, anchor: str, algn: str, edge: float, where: str) -> None:
    text = {"text": f'<text x="50" y="30" text-anchor="{anchor}" fill="#ff0000">Hi</text>',
            "tspan": f'<text y="30" fill="#ff0000"><tspan x="50" text-anchor="{anchor}">Hi</tspan></text>',
            "style": f'<text x="50" y="30" style="text-anchor:{anchor};fill:#ff0000">Hi</text>',
            "use": '<text x="50" y="30" fill="#ff0000">Hi</text>'}[where]
    use = f'<use href="#s" x="10" width="200" height="100" {"text-anchor=" + chr(34) + anchor + chr(34) if where == "use" else ""}/>'
    box = only_box(convert(f'<symbol id="s" viewBox="0 0 100 50">{text}</symbol><g transform="translate(0 20)">{use}</g>')[1])
    assert (box.algn, box.runs[0].colour) == (algn, "FF0000")
    assert (box.x + edge * box.w, box.y + ASCENT * 32) == pytest.approx((110, 80), abs=0.06)


def test_nested_symbols_two_uses_and_the_shapes_beside_the_text(convert: Convert) -> None:
    """Chromium paints the nested form like scale(2) translate(20 10): the text starts at (60, 80), 32 px high."""
    box = only_box(convert(NESTED_SYMBOLS)[1])
    assert (box.x, box.y + ASCENT * 32, px(box.runs[0].size_pt)) == pytest.approx((60, 80, 32), abs=0.06)
    twice = boxes(convert('<symbol id="s" viewBox="0 0 100 50"><rect width="100" height="50" fill="#00ff00"/><text x="10" y="30">Hi</text></symbol>'
                          '<use href="#s" width="100" height="50"/><use href="#s" x="200" y="100" width="200" height="100"/>')[1])
    assert [(round(found.x, 1), round(found.y + ASCENT * px(found.runs[0].size_pt), 1)) for found in twice] == [(10.0, 30.0), (220.0, 160.0)]


def test_a_symbol_clips_what_starts_outside_its_viewport_and_draws_nothing_by_itself(convert: Convert, converter, tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Chromium paints nothing for a text at x = 110 of a 100 wide viewBox, and paints it with overflow="visible"."""
    assert boxes(convert(CLIPPED_SYMBOL + '<rect width="5" height="5"/>')[1]) == []
    shown = only_box(convert(OVERFLOWING_SYMBOL)[1])
    assert (shown.x, shown.y + ASCENT * 32) == pytest.approx((220, 60), abs=0.06)
    unused = '<symbol id="s"><text x="10" y="30">Never</text></symbol><rect width="5" height="5"/>'
    assert boxes(convert(unused)[1]) == []   # svg2ooxml drew the text of a symbol nobody uses
