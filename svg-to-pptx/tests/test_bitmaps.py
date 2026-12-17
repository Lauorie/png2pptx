"""Embedded bitmaps: transparency, cropping, fitting, transforms, size and safety."""
from __future__ import annotations

import pytest
from conftest import data_uri, frame, media, pictures, slide_root, svg_document
from PIL import Image, ImageDraw

from svgpptx import ConversionWarning


def stripes(width: int = 600, height: int = 200) -> Image.Image:
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    for index, colour in enumerate(("red", "orange", "yellow", "green", "blue", "purple")):
        draw.rectangle((index * width // 6, 0, (index + 1) * width // 6 - 1, height), fill=colour)
    return image


def convert_file(converter, tmp_path, body, **kw):
    target = tmp_path / "out.pptx"
    result = converter.convert_text(svg_document(body, **kw), target)
    assert result.ok, result.error_message
    return result, target


def test_transparency_of_an_embedded_png_is_kept(converter, tmp_path):
    image = Image.new("RGBA", (40, 40), (255, 0, 0, 0))
    ImageDraw.Draw(image).ellipse((5, 5, 35, 35), fill=(255, 0, 0, 255))
    _, target = convert_file(converter, tmp_path, f'<image href="{data_uri(image)}" x="10" y="10" width="40" height="40"/>')
    stored = media(target)[0]
    assert stored.mode == "RGBA" and stored.getpixel((0, 0))[3] == 0


def test_slice_fitting_crops_the_bitmap_to_the_box(converter, tmp_path):
    body = f'<image href="{data_uri(stripes())}" x="20" y="20" width="100" height="100" preserveAspectRatio="xMidYMid slice"/>'
    _, target = convert_file(converter, tmp_path, body)
    stored = media(target)[0]
    assert abs(stored.width / stored.height - 1.0) < 0.05, "a 3:1 bitmap sliced into a square box must be stored square"
    assert stored.convert("RGB").getpixel((2, stored.height // 2)) != (255, 0, 0), "the outer stripes are cut away"


def test_meet_fitting_keeps_the_aspect_ratio_inside_the_box(converter, tmp_path):
    body = f'<image href="{data_uri(stripes())}" x="20" y="20" width="100" height="100"/>'
    _, target = convert_file(converter, tmp_path, body)
    _, _, width, height = frame(pictures(slide_root(target))[0])
    assert abs(width / height - 3.0) < 0.05, "the picture must not be stretched to the square box"


def test_rectangular_clip_path_crops_the_bitmap(converter, tmp_path):
    body = (f'<clipPath id="c"><rect x="0" y="0" width="100" height="100"/></clipPath>'
            f'<image href="{data_uri(stripes())}" x="0" y="0" width="300" height="100" preserveAspectRatio="none" clip-path="url(#c)"/>')
    _, target = convert_file(converter, tmp_path, body)
    stored = media(target)[0]
    assert abs(stored.width / stored.height - 1.0) < 0.05
    assert frame(pictures(slide_root(target))[0])[2] == pytest.approx(100 * 9525, rel=0.02)


def test_bitmap_placed_through_use_is_drawn(converter, tmp_path):
    body = (f'<image id="i" href="{data_uri(stripes(60, 20))}" x="0" y="0" width="60" height="20"/>'
            '<use href="#i" x="100" y="100"/>')
    _, target = convert_file(converter, tmp_path, body)
    assert len(pictures(slide_root(target))) == 2


def test_skewed_bitmap_is_baked_with_transparent_corners(converter, tmp_path):
    body = f'<g transform="translate(50,50) skewY(20)"><image href="{data_uri(stripes(120, 60))}" width="120" height="60" preserveAspectRatio="none"/></g>'
    result, target = convert_file(converter, tmp_path, body)
    stored = media(target)[0]
    assert result.stats["images_baked"] == 1
    assert stored.mode == "RGBA" and stored.getpixel((stored.width - 1, 0))[3] == 0


def test_oversized_bitmap_is_resampled_to_its_display_size(converter, tmp_path):
    body = f'<image href="{data_uri(Image.effect_noise((3000, 3000), 60).convert("RGB"))}" x="0" y="0" width="100" height="100"/>'
    _, target = convert_file(converter, tmp_path, body)
    assert max(media(target)[0].size) <= 400


def test_image_that_is_not_embedded_is_dropped_with_a_warning(converter, tmp_path):
    secret = tmp_path / "secret.png"
    Image.new("RGB", (20, 20), "red").save(secret)
    body = (f'<rect width="10" height="10" fill="#000"/><image href="{secret}" x="0" y="0" width="20" height="20"/>'
            f'<image href="file://{secret}" x="30" y="0" width="20" height="20"/>')
    result, target = convert_file(converter, tmp_path, body)
    assert media(target) == []
    assert ConversionWarning.EXTERNAL_IMAGES_DROPPED in result.warnings


def test_unreadable_embedded_bitmap_is_reported_as_a_warning(converter, tmp_path):
    body = '<rect width="10" height="10" fill="#000"/><image href="data:image/png;base64,AAAA" x="0" y="0" width="20" height="20"/>'
    result, _ = convert_file(converter, tmp_path, body)
    assert ConversionWarning.UNREADABLE_BITMAPS in result.warnings
