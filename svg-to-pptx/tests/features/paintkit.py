"""Read the paint of converted shapes (fills, outlines, line ends) back as plain numbers, and render the SVG in Chromium.

Everything is in SVG pixels of a 9525-EMU-per-px slide. The helpers only read; expected values are always written in the
tests from the SVG (or, for pictures, taken from headless Chromium, the reference renderer).
"""
from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pytest
from lxml import etree
from PIL import Image

from conftest import A, P, shapes, svg_document
from features.shapegeom import _to_slide as to_slide

EMU = 9525.0
FULL = 100000.0  # DrawingML percentages are 1/1000 of a percent
Point = Tuple[float, float]
Colour = Tuple[int, int, int]


@dataclass(frozen=True)
class Stop:
    """One ``a:gs``: position in [0, 1], RGB and opacity in [0, 1]."""

    pos: float
    rgb: Colour
    alpha: float


@dataclass(frozen=True)
class Gradient:
    """An ``a:gradFill``: its stops and the direction/focus."""

    stops: Tuple[Stop, ...]
    angle: Optional[float]  # degrees clockwise from +x (y down), None for a path gradient
    scaled: bool
    path: Optional[str]
    focus: Optional[Tuple[float, float, float, float]]  # fillToRect l, t, r, b as fractions


@dataclass(frozen=True)
class Outline:
    """An ``a:ln``."""

    width: Optional[float]  # px; None when ``w`` is absent
    cap: Optional[str]
    join: Optional[str]  # miter / round / bevel
    miter_limit: Optional[int]  # the raw ``lim`` attribute
    dashes: Tuple[Tuple[float, float], ...]  # (dash, gap) in px
    preset_dash: Optional[str]
    colour: Optional[Colour]
    alpha: Optional[float]
    kind: str  # solid / gradient / pattern / none / absent
    head: Optional[Dict[str, str]]
    tail: Optional[Dict[str, str]]


def hex_rgb(value: str) -> Colour:
    """``'FF8000'`` as ``(255, 128, 0)``."""
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _colour(holder: etree._Element) -> Tuple[Colour, float]:
    node = holder.find(f"{A}srgbClr")
    assert node is not None, "colour is not an srgbClr"
    alpha = node.find(f"{A}alpha")
    return hex_rgb(node.get("val")), (int(alpha.get("val")) / FULL if alpha is not None else 1.0)


def properties(shape: etree._Element) -> etree._Element:
    """The ``p:spPr`` of a shape."""
    node = shape.find(f"{P}spPr")
    assert node is not None
    return node


def fill_kind(shape: etree._Element) -> str:
    """solid / gradient / pattern / none / absent: what the shape's own fill is."""
    for name, kind in (("solidFill", "solid"), ("gradFill", "gradient"), ("pattFill", "pattern"), ("noFill", "none"), ("blipFill", "picture")):
        if properties(shape).find(f"{A}{name}") is not None:
            return kind
    return "absent"


def solid(shape: etree._Element) -> Tuple[Colour, float]:
    """RGB and opacity of a solid fill."""
    node = properties(shape).find(f"{A}solidFill")
    assert node is not None, f"fill is {fill_kind(shape)}, not solid"
    return _colour(node)


def read_gradient(node: etree._Element) -> Gradient:
    """Parse an ``a:gradFill`` element."""
    stops = tuple(Stop(int(gs.get("pos")) / FULL, *_colour(gs)) for gs in node.findall(f"{A}gsLst/{A}gs"))
    lin, path = node.find(f"{A}lin"), node.find(f"{A}path")
    focus = None
    if path is not None and path.find(f"{A}fillToRect") is not None:
        rect = path.find(f"{A}fillToRect")
        focus = tuple(int(rect.get(k) or 0) / FULL for k in ("l", "t", "r", "b"))
    return Gradient(stops, int(lin.get("ang") or 0) / 60000.0 if lin is not None else None,
                    lin is not None and lin.get("scaled") == "1", path.get("path") if path is not None else None, focus)


def gradient(shape: etree._Element) -> Gradient:
    """The gradient fill of a shape."""
    node = properties(shape).find(f"{A}gradFill")
    assert node is not None, f"fill is {fill_kind(shape)}, not a gradient"
    return read_gradient(node)


def outline(shape: etree._Element) -> Outline:
    """The outline of a shape."""
    ln = properties(shape).find(f"{A}ln")
    if ln is None:
        return Outline(None, None, None, None, (), None, None, None, "absent", None, None)
    width = int(ln.get("w")) / EMU if ln.get("w") is not None else None
    kind, colour, alpha = "none", None, None
    if ln.find(f"{A}solidFill") is not None:
        kind = "solid"
        colour, alpha = _colour(ln.find(f"{A}solidFill"))
    elif ln.find(f"{A}gradFill") is not None:
        kind = "gradient"
    elif ln.find(f"{A}pattFill") is not None:
        kind = "pattern"
    join = next((name for name in ("miter", "round", "bevel") if ln.find(f"{A}{name}") is not None), None)
    miter = ln.find(f"{A}miter")
    unit = (width or 1.0) / 100000.0
    dashes = tuple((int(ds.get("d")) * unit, int(ds.get("sp")) * unit) for ds in ln.findall(f"{A}custDash/{A}ds"))
    preset = ln.find(f"{A}prstDash")
    head, tail = ln.find(f"{A}headEnd"), ln.find(f"{A}tailEnd")
    return Outline(width, ln.get("cap"), join, int(miter.get("lim")) if miter is not None and miter.get("lim") else None, dashes,
                   preset.get("val") if preset is not None else None, colour, alpha, kind,
                   dict(head.attrib) if head is not None else None, dict(tail.attrib) if tail is not None else None)


def line_gradient(shape: etree._Element) -> Gradient:
    """The gradient of a shape's outline."""
    node = properties(shape).find(f"{A}ln/{A}gradFill")
    assert node is not None, "outline is not a gradient"
    return read_gradient(node)


# --- colour of a DrawingML gradient at a point -----------------------------------------------------------

def stop_colour(stops: Sequence[Stop], t: float) -> Tuple[Colour, float]:
    """Interpolated RGB and opacity at ``t`` along the stops (pad outside the first and last)."""
    ordered = sorted(stops, key=lambda stop: stop.pos)
    if t <= ordered[0].pos:
        return ordered[0].rgb, ordered[0].alpha
    for before, after in zip(ordered, ordered[1:], strict=False):
        if t <= after.pos:
            span = after.pos - before.pos
            f = 0.0 if span <= 0 else (t - before.pos) / span
            rgb = tuple(round(a + (b - a) * f) for a, b in zip(before.rgb, after.rgb, strict=True))
            return rgb, before.alpha + (after.alpha - before.alpha) * f  # type: ignore[return-value]
    return ordered[-1].rgb, ordered[-1].alpha


def linear_parameter(grad: Gradient, width: float, height: float, x: float, y: float) -> float:
    """Position along a linear DrawingML gradient (0..1) of a point inside a ``width`` x ``height`` box, ``x``/``y`` from its corner."""
    assert grad.angle is not None
    theta = math.radians(grad.angle)
    if grad.scaled:  # the angle is stretched with the box
        theta = math.atan2(math.sin(theta) * height, math.cos(theta) * width)
    length = abs(width * math.cos(theta)) + abs(height * math.sin(theta))
    return ((x - width / 2) * math.cos(theta) + (y - height / 2) * math.sin(theta)) / length + 0.5


def over_white(rgb: Colour, alpha: float) -> Colour:
    """A colour composited on a white page."""
    return tuple(round(c * alpha + 255 * (1 - alpha)) for c in rgb)  # type: ignore[return-value]


def max_difference(a: Colour, b: Colour) -> int:
    """Largest channel difference."""
    return max(abs(x - y) for x, y in zip(a, b, strict=True))


def grid(x: int, y: int, w: int, h: int) -> List[Tuple[int, int]]:
    """Sample points well inside a box."""
    return [(x + round(w * fx), y + round(h * fy)) for fx in (0.1, 0.3, 0.5, 0.7, 0.9) for fy in (0.1, 0.5, 0.9)]


def disagreement(grad: Gradient, box: Tuple[int, int, int, int], picture: Image.Image, points: Sequence[Tuple[int, int]]) -> int:
    """Largest channel difference between the DrawingML gradient and Chromium's picture over some points."""
    x, y, w, h = box
    worst = 0
    for px, py in points:
        rgb, alpha = stop_colour(grad.stops, linear_parameter(grad, w, h, px - x, py - y))
        worst = max(worst, max_difference(over_white(rgb, alpha), picture.getpixel((px, py))))
    return worst



# --- outlines of line ends and dashes -------------------------------------------------------------------

def outline_points(shape: etree._Element) -> List[Point]:
    """Vertices of a shape's first custom path in slide px, with the shape's rotation applied and its groups resolved."""
    xfrm = properties(shape).find(f"{A}xfrm")
    off, ext, path = xfrm.find(f"{A}off"), xfrm.find(f"{A}ext"), properties(shape).find(f".//{A}path")
    ox, oy, cx, cy = (float(off.get("x")), float(off.get("y")), float(ext.get("cx")), float(ext.get("cy")))
    sx = cx / float(path.get("w")) if float(path.get("w") or 0) else 1.0
    sy = cy / float(path.get("h")) if float(path.get("h") or 0) else 1.0
    angle = math.radians(int(xfrm.get("rot") or 0) / 60000.0)
    centre = (ox + cx / 2, oy + cy / 2)
    out: List[Point] = []
    for pt in path.iter(f"{A}pt"):
        x, y = ox + float(pt.get("x")) * sx - centre[0], oy + float(pt.get("y")) * sy - centre[1]
        out.append(to_slide(shape, centre[0] + x * math.cos(angle) - y * math.sin(angle), centre[1] + x * math.sin(angle) + y * math.cos(angle)))
    return [(x / EMU, y / EMU) for x, y in out]


def points_close(got: Sequence[Point], expected: Sequence[Point], tolerance: float = 0.01) -> bool:
    """Whether two point lists agree one by one within ``tolerance`` px."""
    return len(got) == len(expected) and all(math.hypot(a[0] - b[0], a[1] - b[1]) <= tolerance for a, b in zip(got, expected, strict=True))


def dash_pattern_on(dashes: Sequence[Tuple[float, float]], distance: float) -> bool:
    """Whether the cyclic DrawingML dash list (px) is drawing at ``distance`` along the line."""
    total = sum(d + s for d, s in dashes)
    if total <= 0:
        return True  # no dash list: a solid line
    position = distance % total
    for dash, gap in dashes:
        if position < dash and dash > 0.001:  # a 1/1000 % dash is the converter's way of writing "zero length"
            return True
        position -= dash
        if position < gap:
            return False
        position -= gap
    return False


def svg_dash_on(array: Sequence[float], offset: float, distance: float) -> bool:
    """Whether an SVG ``stroke-dasharray`` (odd counts repeated) with ``stroke-dashoffset`` is drawing at ``distance``."""
    items = list(array) * (2 if len(array) % 2 else 1)
    total = sum(items)
    position = (distance + offset) % total
    for index, length in enumerate(items):
        if position < length:
            return index % 2 == 0
        position -= length
    return True


def dash_disagreement(dashes: Sequence[Tuple[float, float]], array: Sequence[float], offset: float, length: float = 120.0,
                      guard: float = 0.05) -> List[float]:
    """Distances along a line where the DrawingML dashes and the SVG dashes disagree (ignoring ``guard`` px around an edge)."""
    bad = []
    for step in range(int(length * 20)):
        d = step / 20.0
        near = any(svg_dash_on(array, offset, d + e) != svg_dash_on(array, offset, d) or dash_pattern_on(dashes, d + e) != dash_pattern_on(dashes, d)
                   for e in (-guard, guard))
        if not near and dash_pattern_on(dashes, d) != svg_dash_on(array, offset, d):
            bad.append(d)
    return bad


def expected_vertices(points: Sequence[Point], end: Point, angle: float, scale: float, ref: Point = (8, 5)) -> List[Point]:
    """Where marker-space vertices land: ``end`` + rotation by ``angle`` of ((x, y) - ref) x ``scale``."""
    out = []
    for mx, my in points:
        x, y = (mx - ref[0]) * scale, (my - ref[1]) * scale
        out.append((end[0] + x * math.cos(angle) - y * math.sin(angle), end[1] + x * math.sin(angle) + y * math.cos(angle)))
    return out


def has_vertices(shape: etree._Element, expected: Sequence[Point], tolerance: float = 0.05) -> bool:
    """Whether every expected vertex has a vertex of the shape's first custom path within ``tolerance`` px."""
    got = outline_points(shape)
    return bool(got) and all(min(math.hypot(v[0] - x, v[1] - y) for x, y in got) <= tolerance for v in expected)


def assert_vertices(shape: etree._Element, expected: Sequence[Point], tolerance: float = 0.05) -> None:
    """Assert :func:`has_vertices`, showing the vertices on failure."""
    got = outline_points(shape)
    for vertex in expected:
        assert min(math.hypot(vertex[0] - x, vertex[1] - y) for x, y in got) <= tolerance, (vertex, got)


# --- Chromium ---------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def browser() -> Iterator[object]:
    """A headless Chromium shared by the tests of one module."""
    from acceptance.render_chromium import chromium  # noqa: PLC0415 - only the tests that render need a browser

    with chromium() as shared:
        yield shared


def render(browser: object, body: str, tmp_path: Path, defs: str = "", width: int = 400, height: int = 300) -> Image.Image:
    """The SVG as headless Chromium draws it, one SVG px per picture pixel (``width`` is the longer edge)."""
    from acceptance.render_chromium import render_svg  # noqa: PLC0415

    assert max(width, height) == width, "pass the longer edge as width"
    source = tmp_path / "ref.svg"
    source.write_text(svg_document(body, width, height, defs), encoding="utf-8")
    target = tmp_path / "ref.png"
    render_svg(source, target, width, browser)  # type: ignore[arg-type]
    return Image.open(target).convert("RGB")


def non_white(image: Image.Image, box: Optional[Tuple[int, int, int, int]] = None) -> Optional[Tuple[int, int, int, int]]:
    """Bounding box (x0, y0, x1, y1), end exclusive, of the pixels that are not (almost) white, optionally inside ``box``."""
    pixels = np.array(image).astype(int)
    mask = pixels.sum(axis=2) < 745
    if box is not None:
        window = np.zeros_like(mask)
        window[box[1]:box[3], box[0]:box[2]] = True
        mask &= window
    if not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def all_shapes(root: etree._Element) -> List[etree._Element]:
    """Shapes of a slide in document order (alias kept next to the readers for the tests of this group)."""
    return shapes(root)
