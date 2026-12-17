"""The model's large files convert: 100 to 150 MB, nearly all of it embedded pictures (N11).

Measured on the development machine with the default pool (``timeout 200 bin/capped -m 4G``, noise pictures of
2048 x 1152): 100 MB in 6.5 s with a worker peak of 479 MB, 150 MB in 9.7 s / 672 MB, 250 MB in 15.7 s / 1053 MB.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from conftest import pictures, slide_root, text_of, text_shapes
from svgpptx import Converter, ConverterConfig, ErrorCode
from test_big_bitmaps import HEAD, noise, uri

MIB = 1024 * 1024


@pytest.fixture(scope="module")
def large(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """151 MB: a title, and 16 pictures of 2048 x 1152 placed the three ways the model writes them, each with a caption."""
    pieces = [HEAD, '<defs><clipPath id="c"><rect width="300" height="170" rx="8"/></clipPath></defs>',
              '<text x="40" y="50" font-size="30">Qualitative results</text>']
    for number in range(16):
        reference = uri(noise(2048, 1152, "RGB", "JPEG" if number % 4 == 3 else "PNG", seed=number), "jpeg" if number % 4 == 3 else "png")
        x, y = 40 + (number % 5) * 310, 80 + (number // 5) * 240
        if number % 3 == 0:
            pieces.append(f'<defs><g id="p{number}"><image width="2048" height="1152" href="{reference}"/></g></defs>'
                          f'<use href="#p{number}" transform="translate({x} {y}) scale(0.1465)"/>')
        elif number % 3 == 1:
            pieces.append(f'<g transform="translate({x} {y})" clip-path="url(#c)"><image width="300" height="170" '
                          f'preserveAspectRatio="xMidYMid slice" xlink:href="{reference}"/></g>')
        else:
            pieces.append(f'<image x="{x}" y="{y}" width="300" height="170" preserveAspectRatio="none" href="{reference}"/>')
        pieces.append(f'<text x="{x + 4}" y="{y + 190}" font-size="12">sample {number}</text>')
    path = tmp_path_factory.mktemp("large") / "large.svg"
    path.write_text("".join(pieces) + "</svg>", encoding="utf-8")
    assert 140_000_000 < path.stat().st_size < 170_000_000
    return path


def test_a_file_of_150_megabytes_of_pictures_converts_well_inside_the_deadline(converter: Converter, large: Path, tmp_path: Path) -> None:
    started = time.monotonic()
    result = converter.convert_file(large, tmp_path / "a.pptx")   # the default limits: 30 s, 2 GiB for the worker
    elapsed = time.monotonic() - started
    assert result.ok, (result.error_code, result.error_message)
    assert elapsed < 20.0, f"{elapsed:.1f} s; 9.7 s when this was written"
    slide = slide_root(tmp_path / "a.pptx")
    assert len(pictures(slide)) == 16 and result.stats["pictures"] == 16
    assert [text_of(shape) for shape in text_shapes(slide)] == ["Qualitative results", *(f"sample {number}" for number in range(16))]


def test_the_size_limit_is_256_mib_and_a_larger_file_is_refused_unread_with_both_sizes(converter: Converter, tmp_path: Path) -> None:
    assert ConverterConfig().max_svg_bytes == 256 * MIB
    huge = tmp_path / "huge.svg"
    with huge.open("wb") as stream:
        stream.truncate(256 * MIB + 1)    # a hole: nothing is written, and nothing must be read
    started = time.monotonic()
    result = converter.convert_file(huge, tmp_path / "a.pptx")
    assert result.error_code is ErrorCode.INPUT_TOO_LARGE and time.monotonic() - started < 1.0
    assert str(256 * MIB + 1) in (result.error_message or "") and str(256 * MIB) in (result.error_message or "")
    assert "max_svg_bytes" in (result.error_message or "")
