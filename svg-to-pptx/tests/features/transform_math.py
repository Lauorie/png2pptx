"""Independent affine arithmetic and assertions for the transform feature tests (never reads converter output to derive an expectation)."""
from __future__ import annotations

import math
from typing import Callable, List, Sequence, Tuple

import pytest
from lxml import etree

from conftest import Converted
from features.shapegeom import Point, commands, corners, frame_attributes, frame_px, only, preset

TOL = 0.01
Matrix = Tuple[float, float, float, float, float, float]
Convert = Callable[..., Converted]
RECT = (20.0, 10.0, 100.0, 40.0)  # x, y, width, height of the rectangle most tests transform
TRIANGLE: List[Point] = [(10.0, 10.0), (90.0, 10.0), (10.0, 50.0)]  # asymmetric, so a mirror or a rotation cannot go unnoticed
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mul(m: Matrix, n: Matrix) -> Matrix:
    """The matrix that applies ``n`` first and then ``m`` (the SVG product ``m n``)."""
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2, a1 * c2 + c1 * d2, b1 * c2 + d1 * d2, a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def compose(*ms: Matrix) -> Matrix:
    """A transform list written left to right: ``compose(T, R)`` is ``translate(..) rotate(..)``."""
    result = IDENTITY
    for m in ms:
        result = mul(result, m)
    return result


def translate(tx: float, ty: float = 0.0) -> Matrix:
    return (1.0, 0.0, 0.0, 1.0, tx, ty)


def scale(sx: float, sy: float | None = None) -> Matrix:
    return (sx, 0.0, 0.0, sx if sy is None else sy, 0.0, 0.0)


def rotate(angle: float, cx: float = 0.0, cy: float = 0.0) -> Matrix:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return compose(translate(cx, cy), (c, s, -s, c, 0.0, 0.0), translate(-cx, -cy))


def skew_x(angle: float) -> Matrix:
    return (1.0, 0.0, math.tan(math.radians(angle)), 1.0, 0.0, 0.0)


def skew_y(angle: float) -> Matrix:
    return (1.0, math.tan(math.radians(angle)), 0.0, 1.0, 0.0, 0.0)


def apply(m: Matrix, points: Sequence[Point]) -> List[Point]:
    a, b, c, d, e, f = m
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in points]


def rect_corners(rect: Tuple[float, float, float, float] = RECT) -> List[Point]:
    x, y, w, h = rect
    return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]


def bbox(points: Sequence[Point]) -> Tuple[float, float, float, float]:
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def assert_outline(shape: etree._Element, expected: Sequence[Point]) -> None:
    """The shape is either a preset rectangle on the expected points' bounding box, or a custom path through them in source order."""
    if preset(shape) == "rect":
        assert frame_px(shape) == pytest.approx(bbox(expected), abs=TOL)
        assert frame_attributes(shape) == {}
        return
    assert preset(shape) is None, preset(shape)
    (listing,) = commands(shape)
    assert corners(listing)[:len(expected)] == [pytest.approx(p, abs=TOL) for p in expected]


def check_rect(convert: Convert, attributes: str, matrix: Matrix, extra: str = "") -> etree._Element:
    """Convert ``<rect transform=...>`` and compare its outline with the SVG rectangle mapped by ``matrix``."""
    x, y, w, h = RECT
    _, root = convert(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#ff0000" {extra} {attributes}/>')
    shape = only(root)
    assert_outline(shape, apply(matrix, rect_corners()))
    return shape


def check_triangle(convert: Convert, wrapper: str, matrix: Matrix) -> etree._Element:
    """Convert a polygon inside ``wrapper`` (a ``{}`` template) and compare with the triangle mapped by ``matrix``."""
    points = " ".join(f"{x},{y}" for x, y in TRIANGLE)
    _, root = convert(wrapper.format(f'<polygon points="{points}" fill="#ff0000"/>'))
    shape = only(root)
    assert_outline(shape, apply(matrix, TRIANGLE))
    return shape
