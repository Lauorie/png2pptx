"""A picture under a filter, in a symbol or under a mask is on the slide, and what was not applied is told (N12)."""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import pictures, slide_root
from svgpptx import ConversionWarning, Converter
from test_big_bitmaps import HEAD, media_hashes, noise, sha, uri

EDGE = ('<feMorphology operator="erode" radius="1"/><feGaussianBlur stdDeviation="0.6"/>'
        '<feComposite in="SourceGraphic" operator="in"/>')
SHADOW = '<feDropShadow dx="3" dy="4" stdDeviation="3" flood-opacity="0.3"/>'
IDIOM = ('<feGaussianBlur in="SourceAlpha" stdDeviation="2"/><feOffset dx="2" dy="2" result="o"/>'
         '<feMerge><feMergeNode in="o"/><feMergeNode in="SourceGraphic"/></feMerge>')


@pytest.fixture(scope="module")
def small() -> bytes:
    return noise(40, 30)          # a data: URI of a few kilobytes: svg2ooxml gets the picture itself


@pytest.fixture(scope="module")
def medium() -> bytes:
    return noise(300, 200)        # over the size from which svg2ooxml gets a stand-in


def document(primitives: str, data: bytes, on_group: bool) -> str:
    picture = f'<image x="50" y="120" width="600" height="400" {"" if on_group else "filter=\'url(#f)\'"} href="{uri(data)}"/>'
    body = f'<g filter="url(#f)">{picture}</g>' if on_group else picture
    return f'{HEAD}<defs><filter id="f">{primitives}</filter></defs><rect width="20" height="20"/>{body}</svg>'


@pytest.mark.parametrize("on_group", [False, True])
@pytest.mark.parametrize("size", ["small", "medium"])
def test_the_edge_cleaning_filter_of_the_models_files_does_not_cost_the_picture(
        converter: Converter, tmp_path: Path, request: pytest.FixtureRequest, size: str, on_group: bool) -> None:
    data = request.getfixturevalue(size)   # svg2ooxml alone: a grey 64 x 64 square in place of the picture
    result = converter.convert_text(document(EDGE, data, on_group), tmp_path / "a.pptx")
    assert result.ok and len(pictures(slide_root(tmp_path / "a.pptx"))) == 1
    assert media_hashes(tmp_path / "a.pptx") == [sha(data)], "the picture itself, not a rendering of the filter"
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    assert {"filters.feComposite", "filters.feMorphology", "filters.feGaussianBlur"} <= set(result.stats["unsupported"])


@pytest.mark.parametrize("on_group", [False, True])
@pytest.mark.parametrize("primitives", [SHADOW, IDIOM])
def test_a_shadow_on_a_picture_is_left_as_it_was_and_the_picture_is_untouched(
        converter: Converter, tmp_path: Path, medium: bytes, primitives: str, on_group: bool) -> None:
    result = converter.convert_text(document(primitives, medium, on_group), tmp_path / "a.pptx")
    assert result.ok and media_hashes(tmp_path / "a.pptx") == [sha(medium)]
    assert result.stats["bitmaps_restored"] == 1, "a stand-in went through svg2ooxml and the picture came back"
    assert [name for name in result.stats["unsupported"] if name.startswith("filters.")] == []


@pytest.mark.parametrize("primitives", ['<feColorMatrix type="saturate" values="0.2"/>', '<feGaussianBlur stdDeviation="3"/>'])
def test_a_filter_svg2ooxml_repaints_a_picture_for_is_left_to_it(converter: Converter, tmp_path: Path, medium: bytes, primitives: str) -> None:
    result = converter.convert_text(document(primitives, medium, True), tmp_path / "a.pptx")
    assert result.ok and len(pictures(slide_root(tmp_path / "a.pptx"))) == 1
    assert result.stats["bitmaps_restored"] == 0 and sha(medium) not in media_hashes(tmp_path / "a.pptx"), "repainted, as before"


def test_a_filter_on_a_group_with_shapes_is_not_touched(converter: Converter, tmp_path: Path, medium: bytes) -> None:
    body = f'<g filter="url(#f)"><rect x="5" y="5" width="50" height="50"/><image width="300" height="200" href="{uri(medium)}"/></g>'
    result = converter.convert_text(f'{HEAD}<defs><filter id="f">{EDGE}</filter></defs>{body}</svg>', tmp_path / "a.pptx")
    assert result.ok and result.stats["bitmaps_restored"] == 0 and "filters.feComposite" not in result.stats["unsupported"]


@pytest.mark.parametrize("symbol", ['<symbol id="s" viewBox="0 0 300 200">', '<symbol id="s">'])
@pytest.mark.parametrize("size", ["small", "medium"])
def test_a_picture_in_a_symbol_is_drawn(converter: Converter, tmp_path: Path, request: pytest.FixtureRequest, size: str, symbol: str) -> None:
    data = request.getfixturevalue(size)   # svg2ooxml draws the shapes of a symbol and loses its bitmaps
    body = (f'<defs>{symbol}<image width="300" height="200" href="{uri(data)}"/><rect width="30" height="20" fill="red"/></symbol></defs>'
            '<use href="#s" x="100" y="100" width="600" height="400"/>')
    result = converter.convert_text(HEAD + body + "</svg>", tmp_path / "a.pptx")
    slide = slide_root(tmp_path / "a.pptx")
    assert result.ok and len(pictures(slide)) == 1 and media_hashes(tmp_path / "a.pptx") == [sha(data)]


def test_a_large_picture_under_a_mask_converts_as_before(converter: Converter, tmp_path: Path, medium: bytes) -> None:
    body = (f'<defs><mask id="m"><rect width="800" height="600" fill="#888"/></mask></defs>'
            f'<image width="300" height="200" mask="url(#m)" href="{uri(medium)}"/>')
    result = converter.convert_text(HEAD + body + "</svg>", tmp_path / "a.pptx")
    assert result.ok and len(pictures(slide_root(tmp_path / "a.pptx"))) == 1 and result.stats["bitmaps_restored"] == 0
