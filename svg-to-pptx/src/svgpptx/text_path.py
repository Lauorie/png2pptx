"""Text on a path (``<textPath>``): the geometry of the path, and texts on straight paths.

DrawingML text runs along a straight baseline. A text on a straight path is therefore exact: it becomes an ordinary
text at the point of the path its ``startOffset`` names, rotated to the path's direction, aligned by its anchor
(``text_path_pieces.rewrite_text_paths``). Curved paths become straight pieces (``text_path_pieces``); where the
characters lie is worked out in ``text_path_layout``. svg2ooxml on its own puts a "WordArt" frame at the origin of
the slide.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple

from lxml import etree

from .geometry import XLINK_HREF, apply, parse_transform, tag
from .path_data import Segment, parse_path
from .text_tree import is_drawn

Point = Tuple[float, float]
STEPS = 128             # samples per curve segment (a polyline this fine leaves a circle by 0.008 % of its radius)
STRAIGHT_TOLERANCE = 0.01  # share of the path's length a point may lie off the chord for the path to count as straight


def _cubic(p0: Point, p1: Point, p2: Point, p3: Point) -> List[Point]:
    points = []
    for step in range(1, STEPS + 1):
        t = step / STEPS
        u = 1.0 - t
        points.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0],
                       u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return points


def _arc(start: Point, rx: float, ry: float, phi_deg: float, large: bool, sweep: bool, end: Point) -> List[Point]:  # noqa: PLR0917
    """Points along an elliptical arc (SVG 1.1 F.6.5: endpoint to centre parameterisation)."""
    rx, ry = abs(rx), abs(ry)
    if start == end or rx == 0 or ry == 0:
        return [end]
    phi = math.radians(phi_deg)
    cos_phi, sin_phi = math.cos(phi), math.sin(phi)
    dx, dy = (start[0] - end[0]) / 2.0, (start[1] - end[1]) / 2.0
    x1, y1 = cos_phi * dx + sin_phi * dy, -sin_phi * dx + cos_phi * dy
    scale = (x1 / rx) ** 2 + (y1 / ry) ** 2
    if scale > 1.0:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    numerator = max(0.0, rx * rx * ry * ry - rx * rx * y1 * y1 - ry * ry * x1 * x1)
    denominator = rx * rx * y1 * y1 + ry * ry * x1 * x1
    factor = (-1.0 if large == sweep else 1.0) * math.sqrt(numerator / denominator) if denominator else 0.0
    cx1, cy1 = factor * rx * y1 / ry, -factor * ry * x1 / rx
    cx = cos_phi * cx1 - sin_phi * cy1 + (start[0] + end[0]) / 2.0
    cy = sin_phi * cx1 + cos_phi * cy1 + (start[1] + end[1]) / 2.0
    theta = math.atan2((y1 - cy1) / ry, (x1 - cx1) / rx)
    delta = math.atan2((-y1 - cy1) / ry, (-x1 - cx1) / rx) - theta
    if sweep and delta < 0:
        delta += 2 * math.pi
    elif not sweep and delta > 0:
        delta -= 2 * math.pi
    points = []
    for step in range(1, STEPS + 1):
        angle = theta + delta * step / STEPS
        ex, ey = rx * math.cos(angle), ry * math.sin(angle)
        points.append((cos_phi * ex - sin_phi * ey + cx, sin_phi * ex + cos_phi * ey + cy))
    return points


def polyline(segments: Tuple[Segment, ...]) -> List[Point]:
    """The first subpath of a path as a polyline."""
    points: List[Point] = []
    current = start = (0.0, 0.0)
    control: Optional[Point] = None
    for segment in segments:
        kind, a, relative = segment.cmd.upper(), segment.args, segment.cmd.islower()
        ox, oy = current if relative else (0.0, 0.0)
        previous, control = control, None
        if kind == "M":
            if points:
                break  # text runs along the first subpath here
            current = start = (ox + a[0], oy + a[1])
            points.append(current)
            continue
        if kind == "Z":
            new = [start]
        elif kind == "L":
            new = [(ox + a[0], oy + a[1])]
        elif kind == "H":
            new = [((ox + a[0]) if relative else a[0], current[1])]
        elif kind == "V":
            new = [(current[0], (oy + a[0]) if relative else a[0])]
        elif kind in "CS":
            first = (ox + a[0], oy + a[1]) if kind == "C" else ((2 * current[0] - previous[0], 2 * current[1] - previous[1]) if previous else current)
            control = (ox + a[-4], oy + a[-3])
            new = _cubic(current, first, control, (ox + a[-2], oy + a[-1]))
        elif kind in "QT":
            quad = (ox + a[0], oy + a[1]) if kind == "Q" else ((2 * current[0] - previous[0], 2 * current[1] - previous[1]) if previous else current)
            end = (ox + a[-2], oy + a[-1])
            control = quad
            new = _cubic(current, (current[0] + 2 / 3 * (quad[0] - current[0]), current[1] + 2 / 3 * (quad[1] - current[1])),
                         (end[0] + 2 / 3 * (quad[0] - end[0]), end[1] + 2 / 3 * (quad[1] - end[1])), end)
        else:  # A
            new = _arc(current, a[0], a[1], a[2], bool(a[3]), bool(a[4]), (ox + a[5], oy + a[6]))
        points += new
        current = points[-1]
    return [point for point in points if math.isfinite(point[0]) and math.isfinite(point[1])]


def path_length(points: List[Point]) -> float:
    """The length of a polyline."""
    return sum(math.dist(a, b) for a, b in zip(points, points[1:], strict=False))


def is_straight(points: List[Point]) -> bool:
    """True when every point lies on the line from the first to the last and the path never turns back."""
    if len(points) < 2:
        return True
    (x0, y0), (x1, y1) = points[0], points[-1]
    chord = math.hypot(x1 - x0, y1 - y0)
    total = path_length(points)
    if chord == 0 or total > chord * (1 + STRAIGHT_TOLERANCE):
        return total == 0
    return all(abs((x - x0) * (y1 - y0) - (y - y0) * (x1 - x0)) / chord <= STRAIGHT_TOLERANCE * chord for x, y in points)


def point_at(points: List[Point], distance: float) -> Tuple[Point, float]:
    """The point at a distance along a polyline and the direction there in degrees (extrapolated beyond its ends)."""
    travelled = 0.0
    spans = [(a, b, math.dist(a, b)) for a, b in zip(points, points[1:], strict=False) if math.dist(a, b) > 0]
    for index, (a, b, span) in enumerate(spans):
        if distance <= travelled + span or index == len(spans) - 1:
            share = (distance - travelled) / span
            return (a[0] + (b[0] - a[0]) * share, a[1] + (b[1] - a[1]) * share), math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        travelled += span
    return points[0], 0.0


def path_points(text_path: etree._Element, root: etree._Element) -> Optional[List[Point]]:
    """The polyline a ``textPath`` runs along, in the text's coordinates; None when it names no usable path.

    The path is taken with its own ``transform`` but without those of its ancestors: it is drawn in the user space of
    the text (Chromium: a path inside ``<g transform="translate(100 50)">`` puts its text where the bare path would).
    """
    data, matrix = text_path.get("path"), None
    if data is None:
        reference = (text_path.get("href") or text_path.get(XLINK_HREF) or "").strip()
        target = next((node for node in root.iter(tag("path")) if node.get("id") == reference[1:]), None) if reference.startswith("#") else None
        if target is None:
            return None
        data, matrix = target.get("d") or "", parse_transform(target.get("transform"))  # the path's own transform only (SVG, Chromium)
    points = polyline(parse_path(data).segments)
    if matrix is not None:
        points = [apply(matrix, x, y) for x, y in points]
    return points if len(points) >= 2 and path_length(points) > 0 else None


def single_text_path(text: etree._Element) -> Optional[etree._Element]:
    """The ``textPath`` of a text that holds nothing else, or None."""
    children = [child for child in text if isinstance(child.tag, str) and is_drawn(child)]
    if len(children) != 1 or children[0].tag != tag("textPath") or (text.text or "").strip() or (children[0].tail or "").strip():
        return None
    return children[0]
