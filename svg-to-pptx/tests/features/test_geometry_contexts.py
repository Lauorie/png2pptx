"""The geometry rules (shapes not rendered, path error recovery, CSS geometry, em, auto radii, elliptical corners) apply
wherever a shape can sit: inside ``defs`` and ``use``, a ``clipPath``, a ``marker``, and under a group transform."""
from __future__ import annotations

from typing import Callable, Tuple

import pytest
from lxml import etree

from conftest import Converted, shapes, svg_document
from features.shapegeom import commands, corners, frame_px, max_deviation, only, polyline, preset, rounded_rect_points
from svgpptx.bitmaps import BitmapConfig
from svgpptx.prepare import prepare_svg

TOL = 0.01
Convert = Callable[..., Converted]
SQUARE = '<rect width="5" height="5" fill="green"/>'
SVG = "{http://www.w3.org/2000/svg}"


def prepared(body: str, defs: str = "") -> Tuple[etree._Element, object]:
    """The SVG as svg2ooxml receives it, and the preparation statistics."""
    text, stats = prepare_svg(svg_document(body, defs=defs), BitmapConfig())
    return etree.fromstring(text.encode()), stats


def others(root) -> list:
    return [s for s in shapes(root) if frame_px(s)[2:] != pytest.approx((5, 5), abs=TOL)]


# --- defs and use -----------------------------------------------------------------------------

@pytest.mark.parametrize("definition", [
    '<rect id="a" width="-5" height="10" fill="red"/>',
    '<rect id="a" width="0" height="10" fill="red" stroke="blue"/>',
    '<circle id="a" r="-3" fill="red"/>',
    '<ellipse id="a" rx="5" ry="0" fill="red"/>',
    '<polygon id="a" points="0,0 10,0 x 10,10" fill="red"/>',
    '<path id="a" d="L10 10 L20 0" stroke="blue"/>',
    '<path id="a" d="M0 0 A5 5 0 0 1 0 0" stroke="blue"/>',
])
def test_a_definition_that_is_not_rendered_is_not_rendered_through_use(convert: Convert, definition: str) -> None:
    _, root = convert(f'{SQUARE}<use href="#a" x="30" y="30"/><use href="#a" transform="rotate(20)"/>', defs=definition)
    assert others(root) == []


def test_a_truncated_path_is_drawn_up_to_the_error_through_use(convert: Convert) -> None:
    result, root = convert('<use href="#p" x="30" y="40"/>', defs='<path id="p" d="M10 10 L50 10 L abc 50" fill="none" stroke="blue"/>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((40, 50), abs=TOL), pytest.approx((80, 50), abs=TOL)]
    assert result.stats["paths_truncated"] == 1


def test_css_geometry_and_em_in_a_used_definition(convert: Convert) -> None:
    _, root = convert('<use href="#a" x="30" y="40"/>', defs='<g font-size="10px"><rect id="a" style="width:2em;height:10px" fill="red"/></g>')
    assert frame_px(only(root)) == pytest.approx((30, 40, 20, 10), abs=TOL)


def test_a_rounded_rect_in_defs_used_under_a_non_uniform_scale_gets_elliptical_corners(convert: Convert) -> None:
    _, root = convert('<use href="#r" transform="scale(2 1)"/>', defs='<rect id="r" x="10" y="10" width="100" height="40" rx="10" fill="red"/>')
    (ring,) = polyline(commands(only(root))[0])
    assert max_deviation(ring, rounded_rect_points(20, 10, 200, 40, 20, 10)) <= 0.03


def test_a_rounded_rect_in_defs_used_with_a_plain_translation_stays_a_preset(convert: Convert) -> None:
    _, root = convert('<use href="#r" x="30" y="30"/>', defs='<rect id="r" x="10" y="10" width="100" height="40" rx="10" fill="red"/>')
    assert preset(only(root)) == "roundRect"


# --- clip paths -------------------------------------------------------------------------------

def test_geometry_rules_apply_inside_a_clip_path() -> None:
    root, _ = prepared('<rect width="100" height="100" fill="red" clip-path="url(#c)"/>',
                       '<clipPath id="c"><rect style="x:10px;y:10px;width:3em;height:30px;rx:5px" font-size="10px"/>'
                       '<path d="M0 0 L5 0 L x"/></clipPath>')
    rect, path = root.find(f".//{SVG}clipPath/{SVG}rect"), root.find(f".//{SVG}clipPath/{SVG}path")
    assert (rect.get("x"), rect.get("width"), rect.get("rx"), rect.get("style")) == ("10px", "30", "5px", None)
    assert path.get("d") == "M 0 0 L 5 0"


def test_a_clip_path_left_without_geometry_clips_everything(convert: Convert) -> None:
    """svg2ooxml ignores an empty clip path and would show the element; a browser shows nothing."""
    result, root = convert(f'{SQUARE}<rect x="20" y="20" width="50" height="50" fill="red" clip-path="url(#c)"/>'
                           f'<g clip-path="url(#c)"><circle cx="50" cy="50" r="9" fill="blue"/></g>',
                           defs='<clipPath id="c"><rect width="-4" height="10"/><circle r="0"/></clipPath>')
    assert others(root) == []
    assert result.stats["shapes_removed"] == 4  # the two clip children and the two clipped elements


def test_a_clip_path_keeps_working_when_only_one_child_is_removed(convert: Convert) -> None:
    root, stats = prepared('<rect x="20" y="20" width="50" height="50" fill="red" clip-path="url(#c)"/>',
                           '<clipPath id="c"><rect width="-4" height="10"/><rect x="30" y="30" width="10" height="10"/></clipPath>')
    assert root.find(f".//{SVG}rect[@clip-path]") is not None
    assert len(root.findall(f".//{SVG}clipPath/{SVG}rect")) == 1 and stats.shapes_removed == 1


# --- markers ----------------------------------------------------------------------------------

def test_geometry_rules_apply_to_a_marker_path() -> None:
    root, stats = prepared('<path d="M10 10 L90 10" stroke="blue" marker-end="url(#m)"/>',
                           '<marker id="m" markerWidth="10" markerHeight="10" refX="5" refY="5">'
                           '<path d="M0 5a5 5 0 01 10 0 A2 2 0 0 1 10 5 L 8 x"/></marker>')
    assert root.find(f".//{SVG}marker/{SVG}path").get("d") == "M 0 5 a 5 5 0 0 1 10 0"  # packed flags read, zero-length arc left out, cut at x
    assert stats.paths_truncated == 1


# --- group transforms -------------------------------------------------------------------------

def test_a_truncated_path_under_a_group_transform_is_placed_by_the_transform(convert: Convert) -> None:
    _, root = convert('<g transform="translate(100 50) scale(2)"><path d="M10 10 L50 10 L abc" fill="none" stroke="blue"/></g>')
    (listing,) = commands(only(root))
    assert corners(listing) == [pytest.approx((120, 70), abs=TOL), pytest.approx((200, 70), abs=TOL)]


def test_em_under_a_scaled_group(convert: Convert) -> None:
    _, root = convert('<g transform="scale(2)" font-size="10px"><rect width="2em" height="1em" fill="red"/></g>')
    assert frame_px(only(root)) == pytest.approx((0, 0, 40, 20), abs=TOL)


def test_a_rounded_rect_in_a_non_uniformly_scaled_group_gets_elliptical_corners(convert: Convert) -> None:
    _, root = convert('<g transform="scale(2 1)"><rect x="10" y="10" width="100" height="40" rx="10" fill="red"/></g>')
    (ring,) = polyline(commands(only(root))[0])
    assert max_deviation(ring, rounded_rect_points(20, 10, 200, 40, 20, 10)) <= 0.03


def test_a_removed_shape_inside_a_transformed_group_leaves_the_group_intact(convert: Convert) -> None:
    _, root = convert('<g transform="translate(40 40)"><rect width="-1" height="5"/><rect width="10" height="5" fill="red"/></g>')
    assert frame_px(only(root)) == pytest.approx((40, 40, 10, 5), abs=TOL)


# --- cost ---------------------------------------------------------------------------------------

def test_preparation_cost_does_not_grow_with_rounded_rects_times_elements(monkeypatch: pytest.MonkeyPatch) -> None:
    """800 rounded rects in defs placed by uses, among 20,000 elements: the referencer index is built once (a scan per rect took 30 s)."""
    import time  # noqa: PLC0415
    monkeypatch.setattr("svgpptx.prepare.check_complexity", lambda *args: None)
    monkeypatch.setattr("svgpptx.prepare.check_drawn", lambda *args: None)  # 19,200 shapes are over the converter's limit (D22); this measures prepare alone
    monkeypatch.setattr("svgpptx.prepare.check_references", lambda *args: None)  # which counts the drawn shapes too, with those of markers
    defs = "".join(f'<rect id="r{i}" x="1" y="1" width="30" height="12" rx="3" fill="red"/>' for i in range(800))
    body = "".join(f'<use href="#r{i}" x="{i % 40 * 9}" y="{i // 40 * 9}"/>' for i in range(800))
    body += "".join(f'<circle cx="{i % 100}" cy="{i // 100}" r="1" fill="blue"/>' for i in range(18400))
    started = time.perf_counter()
    root, stats = prepared(body, defs)
    elapsed = time.perf_counter() - started
    assert len(root.findall(f".//{SVG}rect")) == 800 and stats.rects_as_paths == 0
    assert elapsed < 6.0, f"{elapsed:.1f} s"
