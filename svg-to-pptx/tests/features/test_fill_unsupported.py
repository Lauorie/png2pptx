"""Rows fill.pattern and fill.mesh-gradient: paint servers DrawingML cannot express are reported, never dropped silently."""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import shapes, slide_root, svg_document
from features.paintkit import fill_kind, outline
from svgpptx import ConversionWarning, Converter

TILE = '<pattern id="p" width="10" height="10" patternUnits="userSpaceOnUse"><circle cx="5" cy="5" r="3" fill="#f00"/></pattern>'
MESH = ('<meshgradient id="m" x="10" y="10"><meshrow><meshpatch><stop path="c 10,0 20,0 30,0" stop-color="red"/>'
        '<stop path="c 0,10 0,20 0,30" stop-color="blue"/><stop path="c -10,0 -20,0 -30,0" stop-color="green"/>'
        '<stop path="c 0,-10 0,-20 0,-30" stop-color="yellow"/></meshpatch></meshrow></meshgradient>')
BOX = 'x="10" y="10" width="100" height="50"'


def run(converter: Converter, tmp_path: Path, body: str, defs: str = ""):
    target = tmp_path / "o.pptx"
    result = converter.convert_text(svg_document(body, defs=defs), target)
    assert result.ok, result.error_message
    return result, slide_root(target)


# --- fill.pattern ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    f'<rect {BOX} fill="url(#p)"/>',
    f'<rect {BOX} style="fill:url(#p)"/>',
    f'<style>.t{{fill:url(#p)}}</style><rect class="t" {BOX}/>',
    f"<rect {BOX} fill=\"url('#p')\"/>",
    f'<rect {BOX} fill="url(#p) #0f0"/>',
    '<path d="M10 10 L100 10 L100 60" fill="none" stroke="url(#p)" stroke-width="6"/>',
    '<g fill="url(#p)"><circle cx="50" cy="50" r="20"/></g>',
])
def test_a_pattern_fill_or_stroke_is_reported_and_the_shape_is_still_drawn(converter: Converter, tmp_path: Path, body: str) -> None:
    """The tile is replaced by a preset hatch (its drawing, units and transform are lost), so the document is flagged."""
    result, root = run(converter, tmp_path, body, TILE)
    assert result.stats["unsupported"] == ["fill.pattern"]
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings and result.to_record()["warnings"] == ["unsupported_feature"]
    (shape,) = shapes(root)
    assert fill_kind(shape) == "pattern" or outline(shape).kind == "pattern"


@pytest.mark.parametrize("body, defs", [
    (f'<rect {BOX} fill="#f00"/>', TILE),  # defined but never used
    (f'<rect {BOX} fill="url(#g)"/>', '<linearGradient id="g"><stop offset="0" stop-color="red"/><stop offset="1" stop-color="blue"/></linearGradient>' + TILE),
    (f'<rect {BOX} fill="url(#missing)"/>', TILE),
])
def test_a_pattern_that_paints_nothing_is_not_reported(converter: Converter, tmp_path: Path, body: str, defs: str) -> None:
    result, _ = run(converter, tmp_path, body, defs)
    assert result.stats["unsupported"] == [] and ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings


# --- fill.mesh-gradient -------------------------------------------------------------------------------------

def test_a_mesh_gradient_is_dropped_with_a_warning(converter: Converter, tmp_path: Path) -> None:
    """Chromium paints nothing for it either; the converter draws the shape without fill and says so."""
    result, root = run(converter, tmp_path, f'<rect {BOX} fill="url(#m)" stroke="#000"/>', MESH)
    assert result.stats["unsupported"] == ["fill.mesh-gradient"]
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    (shape,) = shapes(root)
    assert fill_kind(shape) == "none" and outline(shape).kind == "solid"


def test_documents_without_either_construct_report_nothing(converter: Converter, tmp_path: Path) -> None:
    result, _ = run(converter, tmp_path, f'<rect {BOX} fill="#f00" stroke="#000"/>')
    assert result.stats["unsupported"] == []
