"""Row shapes.geometry-properties, and the font-relative and percentage lengths of shapes.rect / shapes.circle.

SVG 2 geometry properties (x, y, width, height, cx, cy, r, rx, ry, d) given in CSS override the attribute of the same
name. The rules checked here were taken from headless Chromium.
"""
from __future__ import annotations

import math
from typing import Callable

import pytest

from conftest import Converted, shapes
from features.shapegeom import adjust, commands, corners, draws_something, frame_px, only, preset

TOL = 0.01
Convert = Callable[..., Converted]
SQUARE = '<rect width="5" height="5" fill="green"/>'


def other_than_square(root) -> list:
    return [s for s in shapes(root) if frame_px(s)[2:] != pytest.approx((5, 5), abs=TOL)]


# --- shapes.geometry-properties ---------------------------------------------------------------

def test_rect_geometry_from_the_style_attribute(convert: Convert) -> None:
    _, root = convert('<rect style="x:10px;y:20px;width:100px;height:50px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((10, 20, 100, 50), abs=TOL)


def test_circle_geometry_from_a_style_sheet(convert: Convert) -> None:
    _, root = convert('<style>circle{cx:100px;cy:80px;r:30px}</style><circle fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((70, 50, 60, 60), abs=TOL)


def test_ellipse_geometry_from_the_style_attribute(convert: Convert) -> None:
    _, root = convert('<ellipse style="cx:100px;cy:80px;rx:40px;ry:20px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((60, 60, 80, 40), abs=TOL)


def test_rounded_corners_from_a_style_sheet(convert: Convert) -> None:
    _, root = convert('<style>rect{rx:10px}</style><rect x="10" y="20" width="100" height="50" fill="red"/>')
    shape = only(root)
    assert (preset(shape), adjust(shape)) == ("roundRect", 20000)


def test_style_width_overrides_the_attribute(convert: Convert) -> None:
    _, root = convert('<rect x="10" y="20" width="100" height="50" style="width:200px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((10, 20, 200, 50), abs=TOL)


def test_the_style_attribute_outranks_a_style_sheet(convert: Convert) -> None:
    _, root = convert('<style>rect{width:300px}</style><rect height="50" style="width:120px" fill="red"/>')
    assert frame_px(only(root))[2] == pytest.approx(120, abs=TOL)


def test_a_bare_number_is_a_length_in_px(convert: Convert) -> None:
    _, root = convert('<rect height="50" style="width:100;x:50" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((50, 0, 100, 50), abs=TOL)


def test_the_path_data_property(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path style="d:path(\'M10 10 L50 10 L50 50 Z\')" fill="red"/>')
    (triangle,) = other_than_square(root)
    assert frame_px(triangle) == pytest.approx((10, 10, 40, 40), abs=TOL)


def test_the_path_data_property_outranks_the_attribute(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 10 L90 10 L90 90 Z" style="d:path(\'M10 10 L50 10 L50 50 Z\')" fill="red"/>')
    (triangle,) = other_than_square(root)
    assert frame_px(triangle) == pytest.approx((10, 10, 40, 40), abs=TOL)


def test_path_data_none_draws_nothing(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<path d="M10 10 L90 10 L90 90 Z" style="d:none" fill="red"/>')
    assert other_than_square(root) == []


@pytest.mark.parametrize("style", ["d:path('M10 10 L abc')", "d:garbage", "d:path(evenodd, 'M10 10 L90 10 L90 90 Z')"])
def test_an_invalid_path_data_declaration_is_dropped(convert: Convert, style: str) -> None:
    """Chromium keeps the attribute when ``d`` in CSS is invalid (it also rejects the ``evenodd`` form)."""
    _, root = convert(f'{SQUARE}<path d="M10 10 L50 10 L50 50 Z" style="{style}" fill="red"/>')
    (triangle,) = other_than_square(root)
    assert frame_px(triangle) == pytest.approx((10, 10, 40, 40), abs=TOL)


@pytest.mark.parametrize("style, expected", [
    ("width:-5px", (10, 10, 50, 50)),   # negative: invalid CSS, the attribute stays
    ("width:bad", (10, 10, 50, 50)),
    ("height:-1px;width:80px", (10, 10, 80, 50)),
])
def test_an_invalid_declaration_is_dropped(convert: Convert, style: str, expected: tuple) -> None:
    _, root = convert(f'<rect x="10" y="10" width="50" height="50" style="{style}" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx(expected, abs=TOL)


def test_a_negative_radius_in_css_is_dropped(convert: Convert) -> None:
    _, root = convert('<circle cx="50" cy="50" r="10" style="r:-3px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((40, 40, 20, 20), abs=TOL)


@pytest.mark.parametrize("tag, attributes, style", [
    ("circle", 'cx="50" cy="50" r="10"', "x:100px;width:80px;rx:30px"),
    ("rect", 'x="10" y="10" width="50" height="50"', "cx:100px;r:30px;d:path('M0 0 L9 9')"),
    ("ellipse", 'cx="50" cy="50" rx="10" ry="20"', "r:30px;x:90px"),
])
def test_a_property_the_element_does_not_have_is_ignored(convert: Convert, tag: str, attributes: str, style: str) -> None:
    _, root = convert(f'<{tag} {attributes} style="{style}" fill="red"/>')
    plain = convert(f'<{tag} {attributes} fill="red"/>')[1]
    assert frame_px(only(root)) == pytest.approx(frame_px(only(plain)), abs=TOL)


def test_css_auto_width_is_a_zero_size_and_css_auto_radius_follows_the_other(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}<rect x="10" y="10" width="50" height="50" style="width:auto" fill="red" stroke="blue"/>')
    assert other_than_square(root) == []
    _, root = convert('<rect x="10" y="10" width="100" height="50" style="rx:auto" ry="10" fill="red"/>')
    shape = only(root)
    assert (preset(shape), adjust(shape)) == ("roundRect", 20000)
    _, root = convert('<ellipse cx="100" cy="80" style="rx:40px;ry:auto" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((60, 40, 80, 80), abs=TOL)


def test_css_geometry_in_a_group_with_a_transform(convert: Convert) -> None:
    _, root = convert('<g transform="translate(100 50)"><rect style="width:40px;height:30px" fill="red"/></g>')
    assert frame_px(only(root)) == pytest.approx((100, 50, 40, 30), abs=TOL)


def test_css_geometry_inside_defs_and_use(convert: Convert) -> None:
    _, root = convert('<use href="#a" x="30" y="40"/>', defs='<rect id="a" style="width:20px;height:10px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((30, 40, 20, 10), abs=TOL)


# --- font-relative and percentage lengths -----------------------------------------------------

@pytest.mark.parametrize("body, expected", [
    ('<rect width="2em" height="1em" font-size="20px" fill="red"/>', (0, 0, 40, 20)),
    ('<g font-size="20px"><rect width="2em" height="1em" fill="red"/></g>', (0, 0, 40, 20)),
    ('<g font-size="20px"><rect width="2em" height="1.5em" font-size="150%" fill="red"/></g>', (0, 0, 60, 45)),  # 150% of 20 = 30
    ('<g font-size="10px"><g font-size="2em"><rect width="1em" height="1em" fill="red"/></g></g>', (0, 0, 20, 20)),
    ('<rect width="2em" height="1em" fill="red"/>', (0, 0, 32, 16)),   # a browser's default font size is 16 px
    ('<rect width="2rem" height="1rem" font-size="20px" fill="red"/>', (0, 0, 32, 16)),
    ('<rect x="1em" y="2em" width="10" height="10" font-size="10pt" fill="red"/>', (13.3333, 26.6667, 10, 10)),
])
def test_em_follows_the_font_size(convert: Convert, body: str, expected: tuple) -> None:
    _, root = convert(body)
    assert frame_px(only(root)) == pytest.approx(expected, abs=TOL)


def test_circle_radius_percentage_uses_the_normalised_diagonal(convert: Convert) -> None:
    """10% of sqrt((400^2 + 300^2) / 2) = 353.55 px, whatever the viewport's aspect ratio."""
    _, root = convert('<circle cx="100" cy="100" r="10%" fill="red"/>')
    assert frame_px(only(root))[2] == pytest.approx(2 * 0.1 * math.sqrt((400**2 + 300**2) / 2), abs=TOL)


def test_circle_radius_in_em_and_centre_in_em(convert: Convert) -> None:
    _, root = convert('<circle cx="2em" cy="1em" r="1.5em" font-size="20px" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((10, -10, 60, 60), abs=TOL)


def test_rounded_corners_in_em_and_percent(convert: Convert) -> None:
    """rx % of the viewport width (400), ry % of its height (300)."""
    _, root = convert('<rect x="10" y="10" width="100" height="100" rx="1em" font-size="20px" fill="red"/>')
    shape = only(root)
    assert (preset(shape), adjust(shape)) == ("roundRect", 20000)
    _, root = convert('<rect x="10" y="10" width="100" height="100" rx="5%" ry="5%" fill="red"/>')
    (listing,) = commands(only(root))
    assert [c.name for c in listing].count("cubicBezTo") == 4   # 20 x 15 px: unequal radii, elliptical corners


def test_line_ends_in_em(convert: Convert) -> None:
    _, root = convert('<line x1="1em" y1="0" x2="3em" y2="2em" font-size="10px" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((10, 0), abs=TOL), pytest.approx((30, 20), abs=TOL)]
    assert draws_something(only(root))


# --- image and use ------------------------------------------------------------------------------

def _image(extra: str) -> str:
    from PIL import Image  # noqa: PLC0415

    from conftest import data_uri  # noqa: PLC0415
    return f'<image href="{data_uri(Image.new("RGB", (40, 20), (255, 0, 0)))}" {extra}/>'


def _picture_frame(root) -> tuple:
    from conftest import pictures  # noqa: PLC0415
    (picture,) = pictures(root)
    return frame_px(picture)


def test_image_geometry_from_the_style_attribute(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}{_image("style=\'x:30px;y:20px;width:80px;height:40px\' preserveAspectRatio=\'none\'")}')
    assert _picture_frame(root) == pytest.approx((30, 20, 80, 40), abs=0.2)


def test_image_geometry_from_a_style_sheet_in_em(convert: Convert) -> None:
    _, root = convert(f'{SQUARE}{_image("class=\'i\' font-size=\'20px\' preserveAspectRatio=\'none\'")}', defs="<style>.i{x:1em;y:10px;width:4em;height:2em}</style>")
    assert _picture_frame(root) == pytest.approx((20, 10, 80, 40), abs=0.2)


def test_css_auto_on_an_image_is_reported_and_the_image_keeps_its_attributes(convert: Convert) -> None:
    """Chromium sizes ``width:auto`` from the image's ratio; that needs the bitmap's size here, so it is reported, not applied."""
    result, root = convert(f'{SQUARE}{_image("x=\'10\' y=\'10\' width=\'100\' height=\'50\' style=\'width:auto\'")}')
    assert result.stats["unsupported"] == ["shapes.geometry-expression"]
    assert _picture_frame(root)[2:] == pytest.approx((100, 50), abs=0.2)  # drawn, not deleted


def test_use_position_from_css_and_em(convert: Convert) -> None:
    _, root = convert('<use href="#a" style="x:50px;y:2em" font-size="10px"/>', defs='<rect id="a" width="20" height="10" fill="red"/>')
    assert frame_px(only(root)) == pytest.approx((50, 20, 20, 10), abs=TOL)
