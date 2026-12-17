"""Hostile or malformed geometry never fails a conversion, and the caller is told when input values were invalid."""
from __future__ import annotations

from typing import Callable

import pytest

from conftest import Converted, shapes
from svgpptx import ConversionWarning, unsupported

Convert = Callable[..., Converted]
SQUARE = '<rect width="5" height="5" fill="green"/>'
INVALID = ConversionWarning.INVALID_GEOMETRY


@pytest.mark.parametrize("d", [
    "M10 10 A5 5 0 0 1 10 10 L50 50",           # an arc that ends where it starts
    "M10 10 A0 0 0 0 1 10 10 L50 50",
    "M10 10 A1e999 5 0 0 1 20 20 L50 50",       # a radius that is infinite
    "M1e999 10 L50 50 A5 5 0 0 1 60 60",
    "M10 10 A5 5 0 0 1 10 10",
])
def test_a_degenerate_arc_in_a_path_with_a_fill_box_does_not_fail_the_conversion(convert: Convert, d: str) -> None:
    result, root = convert(f'{SQUARE}<path d="{d}" fill="none" stroke="blue" transform="rotate(10)" style="transform-box:fill-box"/>')
    assert result.ok and len(shapes(root)) >= 1


def test_a_detector_that_raises_is_logged_counted_and_does_not_fail_the_conversion(inprocess_converter, tmp_path, monkeypatch, caplog) -> None:
    def broken(root) -> bool:
        raise ZeroDivisionError("boom")
    monkeypatch.setattr(unsupported, "DETECTORS", {"transform.css-unresolved": broken, "shapes.geometry-expression": lambda root: True})
    result = inprocess_converter.convert_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">{SQUARE}</svg>', tmp_path / "o.pptx")
    assert result.ok
    assert result.stats["unsupported_check_errors"] == 2          # the raw pass and the post-CSS pass
    assert result.stats["unsupported"] == ["shapes.geometry-expression"]   # the other detector still ran
    assert "transform.css-unresolved failed" in caplog.text


def test_no_detector_error_is_reported_for_ordinary_documents(convert: Convert) -> None:
    result, _ = convert(SQUARE)
    assert result.stats["unsupported_check_errors"] == 0


# --- INVALID_GEOMETRY ---------------------------------------------------------------------------

@pytest.mark.parametrize("body, stat", [
    ('<path d="M10 10 L50 10 L abc 50" stroke="blue"/>', "paths_truncated"),
    ('<path d="L10 10 L50 50" stroke="blue"/>', "paths_truncated"),
    ('<polygon points="10,20 60,70 x 5,5" fill="red"/>', "shapes_invalid"),
    ('<rect width="-5" height="5" fill="red"/>', "shapes_invalid"),
    ('<rect width="abc" height="5" fill="red"/>', "shapes_invalid"),
    ('<circle r="-3" fill="red"/>', "shapes_invalid"),
    ('<ellipse rx="bad" ry="4" fill="red"/>', "shapes_invalid"),
    ('<rect width="5" height="5" fill="red" transform="rotate(30deg)"/>', "transforms_ignored"),
    ('<rect width="5" height="5" fill="red" transform="translate(10px)"/>', "transforms_ignored"),
])
def test_invalid_values_raise_the_warning_and_their_own_stat(convert: Convert, body: str, stat: str) -> None:
    result, _ = convert(f'{SQUARE}{body}')
    assert INVALID in result.warnings
    assert result.stats[stat] == 1
    assert result.to_record()["warnings"].count("invalid_geometry") == 1


@pytest.mark.parametrize("body", [
    '<rect width="0" height="5" fill="red"/>',                       # valid: a zero size disables rendering
    '<rect height="5" fill="red"/>',                                 # missing width
    '<circle r="0" fill="red"/>',
    '<ellipse rx="3" ry="0" fill="red"/>',
    '<polygon points="10,20" fill="red"/>',
    '<path d="M10 10" stroke="blue"/>',
    '<path d="M10 10 A5 5 0 0 1 10 10" stroke="blue"/>',             # a zero-length arc is valid, merely omitted
    '<path d="M10 50a40 40 0 01 80 0" stroke="blue" fill="none"/>',  # packed flags are valid
    '<rect width="5" height="5" fill="red" style="transform:rotate(30deg)"/>',
    '<rect width="5" height="5" fill="red" transform="rotate(30) translate(1,2)"/>',
    '<rect width="5" height="5" fill="red" style="width:-5px"/>',    # an invalid CSS declaration is dropped like a browser does; not a drop of the shape
    '<rect width="5" height="5" fill="red" rx="-3" ry="2"/>',
])
def test_valid_input_and_disabled_rendering_do_not_raise_the_warning(convert: Convert, body: str) -> None:
    result, _ = convert(f'{SQUARE}{body}')
    assert INVALID not in result.warnings
    assert result.stats["paths_truncated"] == result.stats["shapes_invalid"] == result.stats["transforms_ignored"] == 0


def test_a_shape_removed_only_because_its_clip_path_is_empty_is_not_counted_as_invalid(convert: Convert) -> None:
    result, _ = convert(f'{SQUARE}<rect x="9" y="9" width="9" height="9" clip-path="url(#c)"/>', defs='<clipPath id="c"><rect width="0" height="3"/></clipPath>')
    assert INVALID not in result.warnings
    assert result.stats["shapes_removed"] == 2 and result.stats["shapes_invalid"] == 0


def test_removed_transform_attributes_are_counted_apart_from_rewrites(convert: Convert) -> None:
    result, _ = convert(f'{SQUARE}<rect width="5" height="5" transform="rotate(30deg)"/><rect width="5" height="5" style="transform:rotate(30deg)"/>')
    assert result.stats["transforms_ignored"] == 1 and result.stats["transforms_rewritten"] == 2
