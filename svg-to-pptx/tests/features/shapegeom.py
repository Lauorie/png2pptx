"""Read the geometry of converted shapes back out of a slide, in SVG pixels, for the geometry feature tests.

Everything is expressed in user units of an SVG sized in px (9525 EMU per px), resolved through any
``p:grpSp`` the shape sits in, so a test compares numbers with what the SVG says without caring how
the converter nested the shapes.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np
from lxml import etree

from conftest import A, P, shapes

EMU = 9525.0
Point = Tuple[float, float]
Ring = List[Point]


@dataclass(frozen=True)
class Command:
    """One DrawingML path command with its points in slide px."""

    name: str
    points: Tuple[Point, ...]


def _child_int(parent: etree._Element, name: str, *attributes: str) -> Tuple[float, ...]:
    node = parent.find(f"{A}{name}")
    return tuple(float(node.get(a)) for a in attributes)


def _group_maps(shape: etree._Element) -> List[Tuple[Point, Point, Point, Point]]:
    """(off, ext, chOff, chExt) of the enclosing groups, innermost first (the slide's own root group is identity)."""
    maps = []
    for parent in shape.iterancestors(f"{P}grpSp"):
        xfrm = parent.find(f"{P}grpSpPr/{A}xfrm")
        maps.append((_child_int(xfrm, "off", "x", "y"), _child_int(xfrm, "ext", "cx", "cy"),
                     _child_int(xfrm, "chOff", "x", "y"), _child_int(xfrm, "chExt", "cx", "cy")))
    return maps


def _to_slide(shape: etree._Element, x: float, y: float) -> Point:
    """A point in a shape's own coordinate space (EMU) mapped up through its groups to the slide."""
    for (ox, oy), (ex, ey), (cx, cy), (cw, ch) in _group_maps(shape):
        x, y = ox + (x - cx) * ex / cw, oy + (y - cy) * ey / ch
    return x, y


def xfrm_of(shape: etree._Element) -> etree._Element:
    """The ``a:xfrm`` of a shape."""
    node = shape.find(f"{P}spPr/{A}xfrm")
    assert node is not None, "shape has no a:xfrm"
    return node


def frame_px(shape: etree._Element) -> Tuple[float, float, float, float]:
    """(x, y, width, height) of a shape's frame in slide px, groups resolved."""
    xfrm = xfrm_of(shape)
    (ox, oy), (ew, eh) = _child_int(xfrm, "off", "x", "y"), _child_int(xfrm, "ext", "cx", "cy")
    x0, y0 = _to_slide(shape, ox, oy)
    x1, y1 = _to_slide(shape, ox + ew, oy + eh)
    return x0 / EMU, y0 / EMU, (x1 - x0) / EMU, (y1 - y0) / EMU


def preset(shape: etree._Element) -> Optional[str]:
    """The ``prst`` of the shape's preset geometry, None for a custom geometry."""
    node = shape.find(f"{P}spPr/{A}prstGeom")
    return None if node is None else node.get("prst")


def adjust(shape: etree._Element, name: str = "adj") -> int:
    """A preset guide value (``val N``)."""
    for guide in shape.iter(f"{A}gd"):
        if guide.get("name") == name:
            return int(guide.get("fmla").split()[1])
    raise AssertionError(f"no guide {name}")


def commands(shape: etree._Element) -> List[List[Command]]:
    """The path commands of a custom geometry, one list per ``a:path``, points in slide px."""
    paths = []
    for path in shape.iter(f"{A}path"):
        width, height = float(path.get("w")), float(path.get("h"))
        xfrm = xfrm_of(shape)
        (ox, oy), (ew, eh) = _child_int(xfrm, "off", "x", "y"), _child_int(xfrm, "ext", "cx", "cy")
        sx, sy = (ew / width if width else 1.0), (eh / height if height else 1.0)
        listing = []
        for command in path:
            name = etree.QName(command).localname
            points = tuple(tuple(v / EMU for v in _to_slide(shape, ox + float(p.get("x")) * sx, oy + float(p.get("y")) * sy))
                           for p in command.findall(f"{A}pt"))
            listing.append(Command(name, points))  # type: ignore[arg-type]
        paths.append(listing)
    return paths


def names(listing: Sequence[Command]) -> List[str]:
    """The command names of one path, in order."""
    return [c.name for c in listing]


def corners(listing: Sequence[Command]) -> List[Point]:
    """The end point of every move/line command (the vertices of a polygon path)."""
    return [c.points[-1] for c in listing if c.name in ("moveTo", "lnTo")]


def polyline(listing: Sequence[Command], samples: int = 400) -> List[Ring]:
    """The outline of a custom path as dense point lists, one per subpath (Béziers sampled at ``samples`` steps)."""
    rings: List[Ring] = []
    current: Ring = []
    for command in listing:
        if command.name == "moveTo":
            if current:
                rings.append(current)
            current = [command.points[0]]
        elif command.name == "lnTo":
            current.append(command.points[0])
        elif command.name == "cubicBezTo":
            p0, (p1, p2, p3) = current[-1], command.points
            for i in range(1, samples + 1):
                t = i / samples
                u = 1 - t
                current.append((u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                                u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]))
        elif command.name == "close" and current:
            current.append(current[0])
    if current:
        rings.append(current)
    return rings


def max_deviation(found: Sequence[Point], truth: Sequence[Point]) -> float:
    """Largest distance from any point of ``found`` to the polyline ``truth`` and the other way round (symmetric Hausdorff, px)."""
    a, b = np.asarray(found, dtype=float), np.asarray(truth, dtype=float)

    def one_way(points: np.ndarray, line: np.ndarray) -> float:
        start, end = line[:-1][None, :, :], line[1:][None, :, :]
        d = end - start
        length2 = np.maximum((d**2).sum(-1), 1e-18)
        t = np.clip(((points[:, None, :] - start) * d).sum(-1) / length2, 0, 1)
        nearest = start + t[..., None] * d
        return float(np.sqrt(((points[:, None, :] - nearest) ** 2).sum(-1)).min(axis=1).max())
    return max(one_way(a, b), one_way(b, a))


def arc_points(start: Point, rx: float, ry: float, phi_deg: float, large: int, sweep: int, end: Point, steps: int = 400) -> Ring:  # noqa: PLR0917
    """The true SVG elliptical arc (SVG 1.1 F.6.5/F.6.6), sampled, computed independently of the converter."""
    (x1, y1), (x2, y2) = start, end
    rx, ry, phi = abs(rx), abs(ry), math.radians(phi_deg % 360)
    cos, sin = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cos * dx + sin * dy, -sin * dx + cos * dy
    lam = x1p**2 / rx**2 + y1p**2 / ry**2
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx**2 * ry**2 - rx**2 * y1p**2 - ry**2 * x1p**2
    den = rx**2 * y1p**2 + ry**2 * x1p**2
    coef = (-1 if large == sweep else 1) * math.sqrt(max(num / den, 0.0))
    cxp, cyp = coef * rx * y1p / ry, -coef * ry * x1p / rx
    cx, cy = cos * cxp - sin * cyp + (x1 + x2) / 2, sin * cxp + cos * cyp + (y1 + y2) / 2

    def angle(ux: float, uy: float, vx: float, vy: float) -> float:
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
    theta = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    delta = angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and delta > 0:
        delta -= 2 * math.pi
    elif sweep and delta < 0:
        delta += 2 * math.pi
    points = []
    for i in range(steps + 1):
        a = theta + delta * i / steps
        points.append((cx + rx * math.cos(a) * cos - ry * math.sin(a) * sin, cy + rx * math.cos(a) * sin + ry * math.sin(a) * cos))
    return points


def ellipse_points(cx: float, cy: float, rx: float, ry: float, steps: int = 720) -> Ring:
    """The true ellipse outline, sampled."""
    return [(cx + rx * math.cos(2 * math.pi * i / steps), cy + ry * math.sin(2 * math.pi * i / steps)) for i in range(steps + 1)]


def affine(matrix: Sequence[float], points: Sequence[Point]) -> Ring:
    """Apply an SVG ``matrix(a b c d e f)`` to points."""
    a, b, c, d, e, f = matrix
    return [(a * x + c * y + e, b * x + d * y + f) for x, y in points]


def only(root: etree._Element) -> etree._Element:
    """The single shape of a slide."""
    found = shapes(root)
    assert len(found) == 1, f"expected one shape, got {len(found)}"
    return found[0]


def rounded_rect_points(x: float, y: float, w: float, h: float, rx: float, ry: float, steps: int = 200) -> Ring:  # noqa: PLR0917
    """The true outline of a rounded rectangle (corner radii already clamped), sampled, clockwise from the top edge."""
    points: Ring = [(x + rx, y)]
    for cx, cy, start in ((x + w - rx, y + ry, -90), (x + w - rx, y + h - ry, 0), (x + rx, y + h - ry, 90), (x + rx, y + ry, 180)):
        for i in range(steps + 1):
            a = math.radians(start + 90 * i / steps)
            points.append((cx + rx * math.cos(a), cy + ry * math.sin(a)))
    points.append(points[0])
    return points


def frame_attributes(shape: etree._Element) -> dict:
    """The attributes of the shape's ``a:xfrm`` (``rot``, ``flipH``, ``flipV`` when present)."""
    return dict(xfrm_of(shape).attrib)


def draws_something(shape: etree._Element) -> bool:
    """Whether a shape puts any pixel on the slide: a filled frame with area, or an outline that is not switched off."""
    _, _, width, height = frame_px(shape)
    pr = shape.find(f"{P}spPr")
    filled = pr.find(f"{A}noFill") is None and (pr.find(f"{A}solidFill") is not None or pr.find(f"{A}gradFill") is not None)
    outline = pr.find(f"{A}ln")
    stroked = outline is not None and outline.find(f"{A}noFill") is None and len(outline) > 0
    return (filled and width > 0.001 and height > 0.001) or stroked


def bezier(controls: Sequence[Point], steps: int = 400) -> Ring:
    """Points of the true quadratic (3 controls) or cubic (4 controls) Bézier curve, by de Casteljau."""
    out: Ring = []
    for i in range(steps + 1):
        t = i / steps
        level = [tuple(p) for p in controls]
        while len(level) > 1:
            level = [((1 - t) * a[0] + t * b[0], (1 - t) * a[1] + t * b[1]) for a, b in zip(level, level[1:], strict=False)]
        out.append(level[0])
    return out
