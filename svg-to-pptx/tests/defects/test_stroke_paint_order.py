"""Row stroke.paint-order (pending): shapes set directly are drawn as two shapes; inherited from a group they are not. Text is reported."""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import shapes, slide_root, svg_document
from features.paintkit import fill_kind, outline, solid
from svgpptx import ConversionWarning, Converter

RECT = 'x="20" y="20" width="100" height="50"'
PAINT = 'fill="#f00" stroke="#000" stroke-width="6"'
TEXT = '<text x="20" y="60" font-size="40" fill="#fff" stroke="#000" stroke-width="6" {extra}>Halo</text>'


def run(converter: Converter, tmp_path: Path, body: str):
    target = tmp_path / "o.pptx"
    result = converter.convert_text(svg_document(body), target)
    assert result.ok, result.error_message
    return result, slide_root(target)


def stroke_below_fill(root) -> bool:
    """True when the slide holds a stroke-only shape followed by a fill-only shape (stroke painted first)."""
    below, above = shapes(root)[:2]
    return fill_kind(below) == "none" and outline(below).kind == "solid" and fill_kind(above) == "solid" and outline(above).kind == "none"


@pytest.mark.parametrize("body", [
    f'<rect {RECT} {PAINT} paint-order="stroke"/>',
    f'<rect {RECT} {PAINT} style="paint-order:stroke"/>',
    f'<style>rect{{paint-order:stroke}}</style><rect {RECT} {PAINT}/>',
    f'<rect {RECT} {PAINT} paint-order="stroke fill markers"/>',
    f'<rect {RECT} {PAINT} paint-order="markers stroke fill"/>',
    f'<circle cx="60" cy="60" r="30" {PAINT} paint-order="stroke"/>',
    f'<path d="M20 20 L100 20 L60 80 Z" {PAINT} paint-order="stroke"/>',
])
def test_a_paint_order_set_on_the_shape_becomes_a_stroke_shape_below_a_fill_shape(converter: Converter, tmp_path: Path, body: str) -> None:
    _, root = run(converter, tmp_path, body)
    assert len(shapes(root)) == 2 and stroke_below_fill(root)
    below, above = shapes(root)
    assert outline(below).width == 6.0 and outline(below).colour == (0, 0, 0) and solid(above)[0] == (255, 0, 0)


@pytest.mark.parametrize("order", ["", 'paint-order="normal"', 'paint-order="fill stroke"', 'paint-order="markers"', 'paint-order="bogus"'])
def test_the_normal_order_stays_one_shape_with_fill_and_outline(converter: Converter, tmp_path: Path, order: str) -> None:
    _, root = run(converter, tmp_path, f"<rect {RECT} {PAINT} {order}/>")
    (shape,) = shapes(root)
    assert solid(shape)[0] == (255, 0, 0) and outline(shape).width == 6.0


@pytest.mark.xfail(strict=True, reason="D-candidate: paint-order inherited from a group is ignored; the child is drawn with the stroke over the fill")
@pytest.mark.parametrize("body", [
    f'<g paint-order="stroke"><rect {RECT} {PAINT}/></g>',
    f'<g paint-order="stroke"><circle cx="60" cy="60" r="30" {PAINT}/></g>',
    f'<style>g{{paint-order:stroke}}</style><g><rect {RECT} {PAINT}/></g>',
])
def test_paint_order_inherited_from_a_group_is_applied(converter: Converter, tmp_path: Path, body: str) -> None:
    _, root = run(converter, tmp_path, body)
    assert len(shapes(root)) == 2 and stroke_below_fill(root)


@pytest.mark.parametrize("extra", ['paint-order="stroke"', 'style="paint-order:stroke"', 'paint-order="stroke fill"', 'paint-order="stroke markers"'])
def test_text_with_the_stroke_below_the_fill_is_reported(converter: Converter, tmp_path: Path, extra: str) -> None:
    """A text outline in DrawingML is painted over the fill; the halo effect cannot be made, so the document is reported."""
    result, root = run(converter, tmp_path, TEXT.format(extra=extra))
    assert result.stats["unsupported"] == ["stroke.paint-order"] and ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    run_properties = root.find(".//{http://schemas.openxmlformats.org/drawingml/2006/main}rPr")
    line = run_properties.find("{http://schemas.openxmlformats.org/drawingml/2006/main}ln")
    assert int(line.get("w")) == 6 * 9525, "still drawn: 6 px outline over the white fill, so 3 px of each glyph's fill are covered"


@pytest.mark.parametrize("body", [
    TEXT.format(extra=""), TEXT.format(extra='paint-order="normal"'), TEXT.format(extra='paint-order="fill stroke"'),
    '<text x="20" y="60" font-size="40" fill="none" stroke="#000" paint-order="stroke">Halo</text>',
    '<text x="20" y="60" font-size="40" fill="#fff" paint-order="stroke">Halo</text>',
    f'<rect {RECT} {PAINT} paint-order="stroke"/>',
])
def test_text_with_nothing_to_reorder_and_shapes_are_not_reported(converter: Converter, tmp_path: Path, body: str) -> None:
    result, _ = run(converter, tmp_path, body)
    assert result.stats["unsupported"] == []
