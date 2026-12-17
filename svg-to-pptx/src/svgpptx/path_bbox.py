"""Exact bounding box of path data (fill only, no stroke): curve extrema and elliptical-arc extrema."""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from .geometry import Box
from .path_data import Segment, parse_path

Point = Tuple[float, float]


def _cubic_extrema(p0: float, p1: float, p2: float, p3: float) -> List[float]:
    """Parameters in (0, 1) where one coordinate of a cubic Bézier has a zero derivative."""
    a, b, c = -p0 + 3 * p1 - 3 * p2 + p3, 2 * (p0 - 2 * p1 + p2), p1 - p0
    if abs(a) < 1e-12:
        roots = [-c / b] if abs(b) > 1e-12 else []
    else:
        disc = b * b - 4 * a * c
        roots = [] if disc < 0 else [(-b + s * math.sqrt(disc)) / (2 * a) for s in (1, -1)]
    return [t for t in roots if 0 < t < 1]


def _cubic_points(p0: Point, p1: Point, p2: Point, p3: Point) -> List[Point]:
    points = [p0, p3]
    for axis in (0, 1):
        for t in _cubic_extrema(p0[axis], p1[axis], p2[axis], p3[axis]):
            u = 1 - t
            points.append(tuple(u**3 * p0[i] + 3 * u * u * t * p1[i] + 3 * u * t * t * p2[i] + t**3 * p3[i] for i in (0, 1)))
    return points


def _arc_points(start: Point, rx: float, ry: float, phi_deg: float, large: bool, sweep: bool, end: Point) -> List[Point]:  # noqa: PLR0917
    """End points and axis extrema of an elliptical arc (SVG 1.1 F.6.5, with the radii scaled up when too small)."""
    rx, ry = abs(rx), abs(ry)
    if start == end:
        return [start]  # a zero-length arc is omitted (F.6.2)
    if rx == 0 or ry == 0 or not all(map(math.isfinite, (rx, ry, phi_deg, *start, *end))):
        return [start, end]
    phi = math.radians(phi_deg % 360)
    cos, sin = math.cos(phi), math.sin(phi)
    dx, dy = (start[0] - end[0]) / 2, (start[1] - end[1]) / 2
    x1, y1 = cos * dx + sin * dy, -sin * dx + cos * dy
    scale = x1 * x1 / (rx * rx) + y1 * y1 / (ry * ry)
    if scale > 1:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    num = rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1
    den = rx * rx * y1 * y1 + ry * ry * x1 * x1
    coef = math.sqrt(max(0.0, num / den)) * (-1 if large == sweep else 1) if den > 0 else 0.0
    cxp, cyp = coef * rx * y1 / ry, -coef * ry * x1 / rx
    cx, cy = cos * cxp - sin * cyp + (start[0] + end[0]) / 2, sin * cxp + cos * cyp + (start[1] + end[1]) / 2
    theta = math.atan2((y1 - cyp) / ry, (x1 - cxp) / rx)
    delta = math.atan2((-y1 - cyp) / ry, (-x1 - cxp) / rx) - theta
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    points = [start, end]
    for angle in (math.atan2(-ry * sin, rx * cos), math.atan2(ry * cos, rx * sin)):  # d/dtheta of x, of y
        for candidate in (angle, angle + math.pi):
            offset = (candidate - theta) % (2 * math.pi) if delta >= 0 else -((theta - candidate) % (2 * math.pi))
            if abs(offset) <= abs(delta):
                x = cx + rx * math.cos(candidate) * cos - ry * math.sin(candidate) * sin
                y = cy + rx * math.cos(candidate) * sin + ry * math.sin(candidate) * cos
                points.append((x, y))
    return points


def segments_box(segments: Tuple[Segment, ...]) -> Optional[Box]:
    """The x/y/width/height of the geometry the segments draw; None when it draws no point."""
    points: List[Point] = []
    current = start = (0.0, 0.0)
    last_control: Optional[Point] = None
    last_kind = ""
    for segment in segments:
        kind, a, rel = segment.cmd.upper(), segment.args, segment.cmd.islower()
        ox, oy = current if rel else (0.0, 0.0)
        control: Optional[Point] = None
        if kind == "Z":
            current = start
        elif kind == "M":
            current = start = (ox + a[0], oy + a[1])
            points.append(current)
        elif kind in "LT":
            end = (ox + a[0], oy + a[1])
            if kind == "T":
                control = _reflect(current, last_control if last_kind in "QT" else None)
                points += _cubic_points(*_quad_to_cubic(current, control, end))
            points.append(end)
            current = end
        elif kind in "HV":
            end = (ox + a[0] if rel else a[0], current[1]) if kind == "H" else (current[0], oy + a[0] if rel else a[0])
            points.append(end)
            current = end
        elif kind in "CS":
            c1 = (ox + a[0], oy + a[1]) if kind == "C" else _reflect(current, last_control if last_kind in "CS" else None)
            c2, end = (ox + a[-4], oy + a[-3]), (ox + a[-2], oy + a[-1])
            points += _cubic_points(current, c1, c2, end)
            control, current = c2, end
        elif kind == "Q":
            control, end = (ox + a[0], oy + a[1]), (ox + a[2], oy + a[3])
            points += _cubic_points(*_quad_to_cubic(current, control, end))
            current = end
        else:  # A
            end = (ox + a[5], oy + a[6])
            points += _arc_points(current, a[0], a[1], a[2], bool(a[3]), bool(a[4]), end)
            current = end
        last_control, last_kind = control, kind
    points = [p for p in points if math.isfinite(p[0]) and math.isfinite(p[1])]  # 1e999 and the like
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _reflect(current: Point, control: Optional[Point]) -> Point:
    return current if control is None else (2 * current[0] - control[0], 2 * current[1] - control[1])


def _quad_to_cubic(p0: Point, control: Point, p2: Point) -> Tuple[Point, Point, Point, Point]:
    return (p0, (p0[0] + 2 / 3 * (control[0] - p0[0]), p0[1] + 2 / 3 * (control[1] - p0[1])),
            (p2[0] + 2 / 3 * (control[0] - p2[0]), p2[1] + 2 / 3 * (control[1] - p2[1])), p2)


def path_box(data: str) -> Optional[Box]:
    """Bounding box of path data read like a browser does (up to the first error)."""
    return segments_box(parse_path(data).segments)
