"""Rows shapes.geometry-expression and transform.css-unresolved: CSS values that cannot be resolved here are reported.

Each case must give UNSUPPORTED_FEATURE with the row id in ``stats["unsupported"]``, leave the rest of the drawing intact
(the companion square) and rasterise nothing.
"""
from __future__ import annotations

import pytest

from conftest import A, pictures, shapes, slide_root, svg_document
from svgpptx import ConversionWarning

SQUARE = '<rect x="300" y="200" width="20" height="20" fill="#008000"/>'


def _convert(converter, tmp_path, body: str, defs: str = ""):
    target = tmp_path / "o.pptx"
    result = converter.convert_text(svg_document(body, defs=defs), target)
    assert result.ok, result.error_message
    root = slide_root(target)
    return result, root


@pytest.mark.parametrize("body, defs", [
    ('<rect x="10" y="10" height="50" style="width:calc(10px + 20px)" fill="red"/>', ""),
    ('<rect x="10" y="10" height="50" style="--w:30px;width:var(--w)" fill="red"/>', ""),
    ('<rect x="10" y="10" height="50" style="width:10ex" fill="red"/>', ""),
    ('<rect x="10" y="10" height="50" style="width:10vw" fill="red"/>', ""),
    ('<circle cx="50" cy="50" style="r:min(10px, 20px)" fill="red"/>', ""),
    ('<rect x="10" y="10" width="40" height="40" style="rx:inherit" fill="red"/>', ""),
    ('<rect class="w" x="10" y="10" height="50" fill="red"/>', "<style>.w{width:calc(1px + 2px)}</style>"),
])
def test_geometry_expressions_are_reported(converter, tmp_path, body: str, defs: str) -> None:
    result, root = _convert(converter, tmp_path, SQUARE + body, defs)
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    assert result.stats["unsupported"] == ["shapes.geometry-expression"]
    assert any(s.find(f".//{A}srgbClr[@val='008000']") is not None for s in shapes(root))   # the rest is intact
    assert pictures(root) == []


@pytest.mark.parametrize("body, defs", [
    ('<rect width="50" height="50" style="transform:perspective(100px) rotateY(30deg)" fill="red"/>', ""),
    ('<rect width="50" height="50" style="transform:matrix3d(1,0,0,0.01,0,1,0,0,0,0,1,0,0,0,0,1)" fill="red"/>', ""),   # a perspective part
    ('<rect width="50" height="50" style="transform:rotateX(20deg) perspective(300px)" fill="red"/>', ""),
    ('<rect width="50" height="50" style="transform:translate(calc(1px + 2px),0)" fill="red"/>', ""),
    ('<rect width="50" height="50" style="transform:translate(10vw,0)" fill="red"/>', ""),
    ('<rect width="50" height="50" transform="rotate(90)" style="transform-origin:calc(1px + 2px) 0" fill="red"/>', ""),
    ('<g transform="rotate(90)" style="transform-box:fill-box;transform-origin:center"><rect width="50" height="50" fill="red"/></g>', ""),
    ('<text x="10" y="40" transform="rotate(90)" style="transform-box:fill-box">a</text>', ""),
])
def test_unresolvable_transforms_are_reported(converter, tmp_path, body: str, defs: str) -> None:
    result, root = _convert(converter, tmp_path, SQUARE + body, defs)
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    assert result.stats["unsupported"] == ["transform.css-unresolved"]
    assert any(s.find(f".//{A}srgbClr[@val='008000']") is not None for s in shapes(root))
    assert pictures(root) == []


@pytest.mark.parametrize("body", [
    '<rect x="10" y="10" width="40" height="40" style="width:30px;transform:rotate(30deg);transform-origin:10px 10px" fill="red"/>',
    '<rect x="10" y="10" width="40" height="40" style="rx:auto;width:3em;translate:1px 2px;rotate:30deg;scale:50%" fill="red"/>',
    '<g style="transform-box:view-box;transform:translate(5px,5px)"><rect width="9" height="9" fill="red"/></g>',  # the default box needs no bbox
])
def test_resolvable_properties_are_not_reported(converter, tmp_path, body: str) -> None:
    result, _ = _convert(converter, tmp_path, SQUARE + body)
    assert result.stats["unsupported"] == []


@pytest.mark.parametrize("body", [
    '<rect width="calc(10px + 20px)" height="50" fill="red"/>',
    '<rect width="30" height="50" rx="var(--r)" fill="red"/>',
    '<circle cx="50" cy="50" r="calc(10px + 5px)" fill="red"/>',
    '<rect x="calc(10px + 20px)" width="20" height="50" fill="red"/>',
    '<ellipse cx="50" cy="50" rx="clamp(5px, 10px, 20px)" ry="4" fill="red"/>',
])
def test_calc_and_var_in_geometry_attributes_are_reported(converter, tmp_path, body: str) -> None:
    result, _ = _convert(converter, tmp_path, SQUARE + body, "")
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
