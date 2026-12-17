"""D21: NaN, infinities, overflowing and absurd numbers end in a defined result and a schema-valid package.

Chromium (checked with ``acceptance.render_chromium``) ignores an invalid ``transform``, an invalid list
(``tspan`` ``y``), a negative root size and a bad ``viewBox``; draws nothing for a shape with an invalid size or
path data; and treats a single length that overflows (``x="1e309"``) as enormous.
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import pytest
from lxml import etree

from acceptance.validate_xsd import validate
from conftest import A, P, shapes, slide_root
from features.shapegeom import frame_px
from svgpptx import ConversionResult, ConversionWarning, Converter, ErrorCode
from svgpptx.emu_limits import clamp_numbers

NS = "http://www.w3.org/2000/svg"
TOKENS = ["NaN", "inf", "-inf", "1e309", "-1e309", "1e30", "-1e30", "1e300", "99999999999999999999", "1e-400"]
ONE = "<rect x='10' y='10' width='20' height='20' fill='red'/>"
TEMPLATES = {
    "rect.x": "<rect x='{v}' y='10' width='20' height='20' fill='red'/>",
    "rect.width": "<rect x='10' y='10' width='{v}' height='20' fill='red'/>",
    "rect.stroke-width": "<rect width='20' height='20' fill='red' stroke='blue' stroke-width='{v}'/>",
    "rect.dasharray": "<rect width='20' height='20' fill='none' stroke='blue' stroke-dasharray='{v} 2'/>",
    "rect.opacity": "<rect width='20' height='20' fill='red' opacity='{v}'/>",
    "transform.translate": "<rect width='20' height='20' fill='red' transform='translate({v})'/>",
    "transform.scale": "<rect width='20' height='20' fill='red' transform='scale({v} 2)'/>",
    "transform.rotate": "<rect width='20' height='20' fill='red' transform='rotate({v})'/>",
    "transform.matrix": "<rect width='20' height='20' fill='red' transform='matrix(1 0 0 1 {v} 0)'/>",
    "css.transform": "<rect width='20' height='20' fill='red' style='transform:translate({v}px,2px)'/>",
    "circle.r": "<circle cx='50' cy='50' r='{v}' fill='red'/>",
    "ellipse.rx": "<ellipse cx='50' cy='50' rx='{v}' ry='5' fill='red'/>",
    "line.x2": "<line x1='1' y1='1' x2='{v}' y2='50' stroke='red'/>",
    "polygon": "<polygon points='1,1 {v},50 20,20' fill='red'/>",
    "path.line": "<path d='M10 10 L{v} 50 L10 90z' fill='red'/>",
    "path.arc": "<path d='M10 10 A{v} 5 0 0 1 50 50' fill='red' stroke='blue'/>",
    "text.x": "<text x='{v}' y='50' font-size='10'>hi</text>",
    "text.font-size": "<text x='5' y='50' font-size='{v}'>hi</text>",
    "text.letter-spacing": "<text x='5' y='50' font-size='10' letter-spacing='{v}'>hi</text>",
    "text.rotate": "<text x='5' y='50' font-size='10' rotate='{v}'>hi</text>",
    "text.textLength": "<text x='5' y='50' font-size='10' textLength='{v}'>hi</text>",
    "tspan.y": "<text x='5' y='50' font-size='10'>A<tspan y='{v}'>B</tspan></text>",
    "tspan.dx": "<text x='5' y='50' font-size='10'>A<tspan dx='{v}'>B</tspan></text>",
    "gradient.offset": "<defs><linearGradient id='g'><stop offset='{v}' stop-color='red'/><stop offset='1'/></linearGradient></defs><rect width='50' height='50' fill='url(#g)'/>",
    "gradient.transform": "<defs><linearGradient id='g' gradientTransform='scale({v})'><stop offset='0' stop-color='red'/><stop offset='1'/></linearGradient></defs><rect width='50' height='50' fill='url(#g)'/>",
    "use.x": "<defs><rect id='r' width='5' height='5'/></defs><use href='#r' x='{v}' y='2'/>",
    "clip.width": "<defs><clipPath id='c'><rect width='{v}' height='20'/></clipPath></defs><rect width='50' height='50' clip-path='url(#c)'/>",
    "marker.size": "<defs><marker id='m' markerWidth='{v}' markerHeight='4'><rect width='4' height='4'/></marker></defs><path d='M10 10 L50 50' stroke='red' marker-end='url(#m)'/>",
    "filter.blur": "<defs><filter id='f'><feGaussianBlur stdDeviation='{v}'/></filter></defs><rect width='50' height='50' filter='url(#f)'/>",
}
# an invalid CSS declaration is dropped by the cascade and an invalid gradientTransform is ignored: silently, as in Chromium
LENIENT_FOR_WORDS = frozenset(("css.transform", "gradient.transform"))
DEFINED = {ErrorCode.EMPTY_SVG}  # "nothing to draw" is the answer for a shape that is not drawn


def convert_to(converter: Converter, tmp_path: Path, svg: str) -> ConversionResult:
    return converter.convert_text(svg, tmp_path / "out.pptx")


def document(body: str, root: str = "viewBox='0 0 100 100'") -> str:
    return f"<svg xmlns='{NS}' xmlns:xlink='http://www.w3.org/1999/xlink' {root}>{body}</svg>"


SENTINEL = "<rect x='61' y='67' width='13' height='11' fill='#123456'/>"   # drawn after the hostile element in every document
SENTINEL_FRAME = (61.0, 67.0, 13.0, 11.0)
NOT_A_NUMBER = re.compile(r"[\"\s>](?:-?nan|-?inf(?:inity)?)[\"\s<]", re.IGNORECASE)


@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("name", sorted(TEMPLATES))
def test_a_hostile_number_ends_in_a_defined_result_and_a_valid_package(name: str, token: str, converter: Converter, tmp_path: Path) -> None:
    """Whatever the number, the rest of the drawing is converted: the shape after it arrives where it was drawn."""
    result = convert_to(converter, tmp_path, document(TEMPLATES[name].format(v=token) + SENTINEL))
    assert result.ok, (result.error_code, result.error_message)   # there is always the sentinel to draw
    assert validate(tmp_path / "out.pptx") == []
    assert frames(tmp_path).count(SENTINEL_FRAME) == 1
    with zipfile.ZipFile(tmp_path / "out.pptx") as package:
        slide = package.read("ppt/slides/slide1.xml").decode("utf-8")
    assert NOT_A_NUMBER.search(slide) is None
    fills = [node.get("val") for node in etree.fromstring(slide.encode("utf-8")).iter(f"{A}srgbClr")]
    assert "123456" in fills
    if token in ("NaN", "inf", "-inf") and name not in LENIENT_FOR_WORDS:
        counted = sum(result.stats[key] for key in ("numbers_invalid", "numbers_clamped", "shapes_invalid", "shapes_removed", "paths_truncated",
                                                    "transforms_ignored"))
        assert counted >= 1 or ConversionWarning.INVALID_GEOMETRY in result.warnings, "a number that is no number is reported"


@pytest.mark.parametrize("token", TOKENS)
@pytest.mark.parametrize("root", ["width='{v}' height='100'", "width='100' height='{v}'", "width='{v}mm' height='{v}mm'",
                                  "viewBox='0 0 {v} 100'", "viewBox='{v} {v} {v} {v}'", "viewBox='{v} 0 100 100'"])
def test_a_hostile_canvas_ends_in_a_defined_result_and_a_valid_package(root: str, token: str, converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(ONE, root.format(v=token)))
    assert result.ok or result.error_code in DEFINED, (result.error_code, result.error_message)
    if result.ok:
        assert validate(tmp_path / "out.pptx") == []


def frames(tmp_path: Path) -> List[Tuple[float, ...]]:
    return [tuple(round(v, 2) for v in frame_px(s)) for s in shapes(slide_root(tmp_path / "out.pptx"))]


def test_the_fuzz_case_a_tspan_y_that_overflows_converts(converter: Converter, tmp_path: Path) -> None:
    """Fuzz case 114: ``<tspan dy="-3" y="-1e309">`` ended in ``cannot convert float NaN to integer``."""
    result = convert_to(converter, tmp_path, document("<text x='5' y='50' font-size='14'>B<tspan dy='3' font-size='9'>1</tspan><tspan dy='-3' y='-1e309'>A</tspan></text>"))
    assert result.ok and ConversionWarning.INVALID_GEOMETRY in result.warnings and result.stats["numbers_invalid"] == 1


@pytest.mark.parametrize("transform", ["translate(1e309)", "scale(1e309)", "rotate(1e309)", "translate(NaN 5)", "matrix(1 0 0 1 inf 0)"])
def test_an_invalid_transform_is_ignored_as_a_browser_does(transform: str, converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(f"<rect x='10' y='10' width='20' height='20' transform='{transform}'/>"))
    assert result.ok and frames(tmp_path) == [(10.0, 10.0, 20.0, 20.0)] and ConversionWarning.INVALID_GEOMETRY in result.warnings


def test_a_size_that_is_not_a_number_means_the_shape_is_not_drawn(converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(ONE + "<rect width='NaN' height='5'/><circle r='NaN' cx='5' cy='5'/>"))
    assert result.ok and frames(tmp_path) == [(10.0, 10.0, 20.0, 20.0)] and ConversionWarning.INVALID_GEOMETRY in result.warnings


def test_a_length_that_overflows_is_enormous_not_invalid(converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document("<rect x='20' y='30' width='1e309' height='20' fill='red'/><circle cx='1e309' cy='5' r='3'/>"))
    assert result.ok and result.stats["numbers_clamped"] == 2
    (x, y, w, h), = frames(tmp_path)[:1]
    assert (x, y, h) == (20.0, 30.0, 20.0) and w > 1e6  # covers the slide to its right, as in Chromium
    assert validate(tmp_path / "out.pptx") == []


def test_a_path_is_drawn_up_to_the_overflowing_number(converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document("<path d='M10 10 L50 10 L1e309 90' stroke='red' fill='none'/>"))
    assert result.ok and frames(tmp_path) == [(10.0, 10.0, 40.0, 0.0)]


@pytest.mark.parametrize("root,code", [("width='0' height='50' viewBox='0 0 100 50'", ErrorCode.EMPTY_SVG),
                                       ("width='50' height='0'", ErrorCode.EMPTY_SVG), ("viewBox='0 0 0 100'", ErrorCode.EMPTY_SVG)])
def test_a_canvas_with_no_area_draws_nothing(root: str, code: ErrorCode, converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(ONE, root))
    assert not result.ok and result.error_code is code and ("zero" in result.error_message or "no area" in result.error_message)


@pytest.mark.parametrize("root", ["width='-5' height='100' viewBox='0 0 100 100'", "viewBox='0 0 -100 100' width='100' height='100'",
                                  "viewBox='0 0 100' width='100' height='100'", "viewBox='a b c d' width='100' height='100'"])
def test_an_invalid_canvas_is_ignored(root: str, converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(ONE, root))
    assert result.ok and ConversionWarning.INVALID_GEOMETRY in result.warnings and validate(tmp_path / "out.pptx") == []


def test_a_canvas_larger_than_any_slide_is_shrunk_with_its_content(converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document("<rect x='1000' y='500' width='2000' height='1000' fill='red'/>", "width='20000' height='10000'"))
    assert result.ok and result.stats["canvas_scaled"] is True and validate(tmp_path / "out.pptx") == []
    with zipfile.ZipFile(tmp_path / "out.pptx") as package:
        size = etree.fromstring(package.read("ppt/presentation.xml")).find(f"{{{P[1:-1]}}}sldSz")
    assert (int(size.get("cx")), int(size.get("cy"))) == (51206400, 25603200)
    (x, y, w, h), = frames(tmp_path)
    assert (x, y, w, h) == pytest.approx((268.8, 134.4, 537.6, 268.8), abs=0.1)  # 5376 / 20000 of the user units


def slide_size(path: Path) -> Tuple[int, int]:
    with zipfile.ZipFile(path) as package:
        size = etree.fromstring(package.read("ppt/presentation.xml")).find(f"{{{P[1:-1]}}}sldSz")
    return int(size.get("cx")), int(size.get("cy"))


@pytest.mark.parametrize("root, slide, frame", [
    # R8: svg2ooxml takes a missing width or height from the viewBox, else 800 x 600 - and so must the decision to shrink
    ("width='20000' viewBox='0 0 20000 10000'", (51206400, 25603200), (268.8, 134.4, 537.6, 268.8)),
    ("height='10000' viewBox='0 0 20000 10000'", (51206400, 25603200), (268.8, 134.4, 537.6, 268.8)),
    ("viewBox='0 0 20000 10000'", (51206400, 25603200), (268.8, 134.4, 537.6, 268.8)),
    ("width='20000' height='10000' viewBox='0 0 20000 10000'", (51206400, 25603200), (268.8, 134.4, 537.6, 268.8)),
    ("width='20000'", (51206400, 1536192), (268.8, 134.4, 537.6, 268.8)),          # height: svg2ooxml's 600
    ("height='20000'", (2048256, 51206400), (268.8, 134.4, 537.6, 268.8)),         # width: svg2ooxml's 800
    ("width='10752' viewBox='0 0 100 50'", (51206400, 914400), None),             # the height is the viewBox's 50, as svg2ooxml has it: 25 px, raised to the one inch a slide needs
])
def test_a_large_canvas_is_shrunk_whichever_of_width_and_height_is_given(root: str, slide: Tuple[int, int], frame: Optional[Tuple[float, ...]],
                                                                         converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document("<rect x='1000' y='500' width='2000' height='1000' fill='red'/>", root))
    assert result.ok and result.stats["canvas_scaled"] is True and validate(tmp_path / "out.pptx") == []
    assert slide_size(tmp_path / "out.pptx") == pytest.approx(slide, abs=2)
    if frame is not None:
        assert frames(tmp_path)[0] == pytest.approx(frame, abs=0.1)


@pytest.mark.parametrize("root", ["width='4000' viewBox='0 0 4000 3000'", "height='3000'", "width='5376'", "viewBox='0 0 5000 100'"])
def test_a_canvas_that_fits_a_slide_is_left_alone(root: str, converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(ONE, root))
    assert result.ok and result.stats["canvas_scaled"] is False


@pytest.mark.parametrize("box", ["0 0 1e-320 1e-320", "0 0 1e-39 50", "0 0 50 1e-45", "0 0 0 0"])
def test_a_nested_viewport_without_area_draws_nothing_and_harms_nothing(box: str, converter: Converter, tmp_path: Path) -> None:
    """R7: ``<svg viewBox="0 0 1e-320 1e-320">`` inside the document scaled its content by infinity (NaN in the package)."""
    inner = "<rect x='0' y='0' width='5' height='5' fill='blue'/>"
    for body in (f"<svg x='10' y='10' width='50' height='50' viewBox='{box}'>{inner}</svg>",
                 f"<defs><symbol id='s' viewBox='{box}'>{inner}</symbol></defs><use href='#s' width='50' height='50'/>",
                 f"<defs><pattern id='p' width='10' height='10' patternUnits='userSpaceOnUse' viewBox='{box}'>{inner}</pattern></defs>"
                 "<rect x='50' y='50' width='30' height='30' fill='url(#p)'/>",
                 f"<defs><marker id='m' markerWidth='4' markerHeight='4' viewBox='{box}'>{inner}</marker></defs>"
                 "<path d='M50 50 L80 80' stroke='black' marker-end='url(#m)'/>"):
        result = convert_to(converter, tmp_path, document(ONE + body))
        assert result.ok, (body, result.error_code, result.error_message)
        assert validate(tmp_path / "out.pptx") == []
        assert frames(tmp_path)[0] == (10.0, 10.0, 20.0, 20.0)
        assert "NaN" not in zipfile.ZipFile(tmp_path / "out.pptx").read("ppt/slides/slide1.xml").decode().lower().replace("name", "")


@pytest.mark.parametrize("box", ["0 0 1e-320 1e-320", "0 0 1e-39 50"])
def test_a_root_viewport_below_single_precision_has_no_area(box: str, converter: Converter, tmp_path: Path) -> None:
    result = convert_to(converter, tmp_path, document(ONE, f"viewBox='{box}'"))
    assert not result.ok and result.error_code is ErrorCode.EMPTY_SVG


def test_a_small_but_real_nested_viewport_is_drawn(converter: Converter, tmp_path: Path) -> None:
    body = "<svg x='10' y='10' width='50' height='50' viewBox='0 0 1e-3 1e-3'><rect width='5e-4' height='5e-4' fill='blue'/></svg>"
    result = convert_to(converter, tmp_path, document(body))
    assert result.ok and frames(tmp_path) == [(10.0, 10.0, 25.0, 25.0)]


def test_values_outside_the_schema_ranges_are_clamped_in_the_package() -> None:
    xml = (f'<p:sld xmlns:p="{P[1:-1]}" xmlns:a="{A[1:-1]}"><a:off x="99999999999999999999" y="-99999999999999999999"/>'
           '<a:ext cx="-5" cy="99999999999999999999"/><a:ln w="999999999"/><a:rPr sz="5" spc="1e9x"/></p:sld>').encode()
    fixed, count = clamp_numbers(xml)
    root = etree.fromstring(fixed)
    assert count == 6 and root.find(f"{A}off").attrib == {"x": "27273042316900", "y": "-27273042329600"}
    assert root.find(f"{A}ext").attrib == {"cx": "0", "cy": "27273042316900"} and root.find(f"{A}ln").get("w") == "20116800"
    assert root.find(f"{A}rPr").get("sz") == "100" and clamp_numbers(fixed) == (fixed, 0)


@pytest.mark.parametrize("style", ["0", "width", ";;:", "x:1e309;;bad", "fill:red;0;stroke-width:1e309"])
def test_a_malformed_style_attribute_does_not_fail_the_conversion(style: str, converter: Converter, tmp_path: Path) -> None:
    """Fuzz cases 92, 128, ...: ``style="0"`` made the number sanitiser try to write back a tinycss2 parse error."""
    result = convert_to(converter, tmp_path, document(f"<rect width='20' height='20' style='{style}'/>"))
    assert result.ok
