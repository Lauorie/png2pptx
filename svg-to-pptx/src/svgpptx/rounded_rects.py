"""Rounded rects that a non-uniform scale turns into elliptical corners become exact paths.

svg2ooxml writes a ``roundRect`` preset whose corners are circular arcs of one radius. Under ``scale(2 1)`` (or any
transform that is not a rotation with one uniform scale) the corners of the drawn rect are ellipse arcs, which the
preset cannot be. The rect is rewritten as the equivalent ``path`` (four lines and four elliptical arcs), which
svg2ooxml transforms vertex by vertex. A rect that is only defined (``defs``, ``symbol``, ``marker``, ``clipPath``,
``mask``, ``pattern``) is judged by the transforms of the elements that place or reference it; where the content is
also scaled by a viewBox or a bounding box it is converted, since the path is correct under any transform.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List

from lxml import etree

from .geometry import IDENTITY, XLINK_HREF, Matrix, element_matrix, multiply, tag
from .lengths import fmt_number, to_user_units
from .shape_rules import corner_radii

logger = logging.getLogger(__name__)

DEFINITIONS = tuple(tag(name) for name in ("symbol", "marker", "clipPath", "mask", "pattern"))
UNITS = ("clipPathUnits", "maskContentUnits", "patternContentUnits")
GEOMETRY = ("x", "y", "width", "height", "rx", "ry")


def is_similarity(matrix: Matrix, tolerance: float = 1e-9) -> bool:
    """True for a rotation and/or mirror with one uniform scale: circles stay circles."""
    a, b, c, d = matrix[:4]
    scale = max(a * a + b * b, c * c + d * d, 1e-300)
    return abs(a * a + b * b - c * c - d * d) <= tolerance * scale and abs(a * c + b * d) <= tolerance * scale


URL_REFERENCE = re.compile(r"url\(\s*['\"]?#([^'\")\s]+)")


class _Index:
    """Who places or references what, built once per document (a scan per rect would be quadratic)."""

    def __init__(self, root: etree._Element) -> None:
        self.holders: Dict[str, List[etree._Element]] = {}
        for element in root.iter():
            if not isinstance(element.tag, str):
                continue
            for name, value in element.attrib.items():
                if name == "id":
                    continue
                found = [value[1:]] if name in ("href", XLINK_HREF) and value.startswith("#") else URL_REFERENCE.findall(value)
                for identifier in found:
                    self.holders.setdefault(identifier, []).append(element)
        self._bases: Dict[str, List[Matrix]] = {}
        self._similar: Dict[str, bool] = {}

    def bases(self, identifier: str) -> List[Matrix]:
        """The transform each holder of an id applies to what it holds (a use also moves it by x, y)."""
        if identifier not in self._bases:
            matrices = []
            for holder in self.holders.get(identifier, []):
                move = (1.0, 0.0, 0.0, 1.0, to_user_units(holder, holder.get("x"), "x") or 0.0, to_user_units(holder, holder.get("y"), "y") or 0.0)
                matrices.append(multiply(element_matrix(holder), move if holder.tag == tag("use") else IDENTITY))
            self._bases[identifier] = matrices
            self._similar[identifier] = all(is_similarity(m) for m in matrices)
        return self._bases[identifier]

    def all_similar(self, identifier: str) -> bool:
        self.bases(identifier)
        return self._similar[identifier]


def _needs_path(node: etree._Element, index: _Index) -> bool:
    """True when the rect may be drawn under a transform that is not a similarity (or that cannot be told)."""
    own = element_matrix(node)
    container = next((a for a in node.iterancestors() if a.tag in DEFINITIONS or a.tag == tag("defs")), None)
    if container is None:
        return not is_similarity(own)
    if container.tag != tag("defs") and (container.get("viewBox") or any(container.get(u) == "objectBoundingBox" for u in UNITS)):
        return True  # the content is scaled by the viewBox or the bounding box of the element it applies to
    if container.tag == tag("defs"):  # the rect itself, or a group around it, is what a use points to
        chain = [node, *node.iterancestors()]
        targets = [a.get("id") for a in chain[:chain.index(container)] if a.get("id")]
    else:
        targets = [container.get("id")] if container.get("id") else []
    for identifier in targets:
        if is_similarity(own):
            if not index.all_similar(identifier):
                return True
        elif any(not is_similarity(multiply(base, own)) for base in index.bases(identifier)):
            return True
    return False


def _path_data(x: float, y: float, w: float, h: float, rx: float, ry: float) -> str:  # noqa: PLR0917
    f = fmt_number
    arc = f"A {f(rx)} {f(ry)} 0 0 1"
    return (f"M {f(x + rx)} {f(y)} H {f(x + w - rx)} {arc} {f(x + w)} {f(y + ry)} V {f(y + h - ry)} {arc} {f(x + w - rx)} {f(y + h)} "
            f"H {f(x + rx)} {arc} {f(x)} {f(y + h - ry)} V {f(y + ry)} {arc} {f(x + rx)} {f(y)} Z")


def rounded_rects_to_paths(root: etree._Element) -> int:
    """Rewrite the rounded rects drawn under a non-similarity transform as paths. Returns rects rewritten."""
    changed = 0
    index = _Index(root)
    for node in list(root.iter(tag("rect"))):
        if node.get("rx") is None and node.get("ry") is None:
            continue
        x, y, w, h = (to_user_units(node, node.get(name) or "0", "y" if name in ("y", "height") else "x") for name in GEOMETRY[:4])
        if None in (x, y, w, h) or w <= 0 or h <= 0:
            continue
        radii = corner_radii(node, w, h)  # type: ignore[arg-type]
        if radii is None:
            continue
        if not _needs_path(node, index):
            continue
        node.tag = tag("path")
        for name in GEOMETRY:
            node.attrib.pop(name, None)
        node.set("d", _path_data(x, y, w, h, *radii))  # type: ignore[arg-type]
        for name in ("marker-start", "marker-mid", "marker-end"):
            node.set(name, "none")  # a rect has no markers; the path must not pick up inherited ones
        changed += 1
    if changed:
        logger.debug("rounded rects rewritten as paths: %d", changed)
    return changed
