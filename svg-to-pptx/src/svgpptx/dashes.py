"""Strokes whose dash pattern would explode: drawn solid instead.

svg2ooxml writes a dashed path of many segments as an EMF in which every dash is materialised: a path of a thousand
segments with ``stroke-dasharray="0.05 0.05"`` needs more than 2 GB. It reads the pattern its own way, which the
estimate here follows: the absolute value of every entry, zero entries dropped, ``N%`` as N user units, ``em`` as
12 px, absolute units converted. The pattern in force comes from the shape, from its ancestors, or - for a shape
drawn through ``<use>`` - from the ``<use>`` and its ancestors (svg2ooxml lets that one win even over the shape's
own). A stroke that would be cut into more than ``Limits.max_dashes`` dashes is drawn solid (``dashes_dropped``;
at that density the dashes are hair-thin anyway): on the shape, and on a ``<use>`` whose pattern is too dense for
the longest outline drawn through it. A pattern a browser rejects
(a negative entry, an unreadable one) is removed, as the browser ignores it.
"""
from __future__ import annotations

import logging
import math
from typing import Dict, List, Optional, Set, Tuple

from lxml import etree

from .cost import ITEM_SPLIT, href_target, index_ids, local
from .geometry import tag
from .lengths import ABSOLUTE, parse_length, to_user_units
from .limits import DEFAULT_LIMITS, Limits
from .path_data import _end_point, parse_path, points_list

logger = logging.getLogger(__name__)
SHAPES = frozenset("rect circle ellipse line polyline polygon path".split())
DASHARRAY = "stroke-dasharray"
SVG2OOXML_EM = 12.0   # svg2ooxml resolves dash lengths against a fixed 12 px font (``common/dash_patterns.py``)
RELATIVE = {"%": 1.0, "em": SVG2OOXML_EM, "rem": SVG2OOXML_EM, "ex": SVG2OOXML_EM / 2, "ch": SVG2OOXML_EM / 2}


def _entries(value: str) -> Optional[List[float]]:
    """The entries of a dash pattern as svg2ooxml reads them; None when a browser rejects the pattern."""
    if value.strip().lower() in ("", "none", "inherit"):
        return []
    entries: List[float] = []
    for part in ITEM_SPLIT.split(value.strip()):
        parsed = parse_length(part) if part else None
        if parsed is None or parsed[0] < 0:
            return None
        number, unit = parsed
        entries.append(number * ABSOLUTE.get(unit, RELATIVE.get(unit, 1.0)))
    return entries


def dash_period(value: str) -> Tuple[float, int]:
    """(length one repetition covers, dashes and gaps in it) as svg2ooxml lays the pattern out; (0, 0) for no dashes."""
    used = [entry for entry in (_entries(value) or []) if entry > 0 and math.isfinite(entry)]
    if len(used) % 2:
        used += used
    return sum(used), len(used)


def outline_length(node: etree._Element) -> float:
    """An upper estimate of the length of a shape's outline in its own user units."""
    name = local(node)

    def num(key: str) -> float:
        axis = "y" if key in ("height", "y1", "y2", "ry") else "x"
        return (to_user_units(node, node.get(key), axis) if node.get(key) is not None else 0.0) or 0.0

    if name == "rect":
        return 2 * (abs(num("width")) + abs(num("height")))
    if name in ("circle", "ellipse"):
        rx, ry = (num("r"), num("r")) if name == "circle" else (num("rx"), num("ry"))
        return 2 * math.pi * max(abs(rx), abs(ry))
    if name == "line":
        return math.hypot(num("x2") - num("x1"), num("y2") - num("y1"))
    if name in ("polyline", "polygon"):
        values = points_list(node.get("points") or "") or ()
        pairs = list(zip(values[0::2], values[1::2]))
        return sum(math.dist(a, b) for a, b in zip(pairs, pairs[1:])) + (math.dist(pairs[-1], pairs[0]) if len(pairs) > 1 else 0.0)
    total, current, start = 0.0, (0.0, 0.0), (0.0, 0.0)
    for segment in parse_path(node.get("d") or "").segments:
        if segment.cmd in "Zz":
            total, current = total + math.dist(current, start), start
            continue
        end = _end_point(segment, current)
        reach = max((abs(v) for v in segment.args[:2]), default=0.0) if segment.cmd in "Aa" else 0.0
        total += (0.0 if segment.cmd in "Mm" else _spread(segment, current, end)) + 2 * reach
        current = end
        if segment.cmd in "Mm":
            start = end
    return total


def _spread(segment: object, current: Tuple[float, float], end: Tuple[float, float]) -> float:
    """The chord plus what a curve's control points add to it (the control polygon is an upper bound)."""
    args = segment.args  # type: ignore[attr-defined]
    relative = segment.cmd.islower()  # type: ignore[attr-defined]
    points = [current]
    if segment.cmd in "CcSsQq":  # type: ignore[attr-defined]
        for i in range(0, len(args) - 2, 2):
            points.append((current[0] + args[i], current[1] + args[i + 1]) if relative else (args[i], args[i + 1]))
    points.append(end)
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _drop_invalid(root: etree._Element) -> int:
    """Remove the patterns a browser rejects (it then uses the inherited one); svg2ooxml would read them as dashes."""
    removed = 0
    for node in root.iter():
        if isinstance(node.tag, str) and node.get(DASHARRAY) is not None and _entries(node.get(DASHARRAY, "")) is None:
            del node.attrib[DASHARRAY]
            removed += 1
    return removed


def _holder(node: etree._Element) -> Optional[etree._Element]:
    """The element whose dash pattern is in force at ``node``: itself or its nearest ancestor that sets one."""
    return next((n for n in (node, *node.iterancestors()) if n.get(DASHARRAY) is not None), None)


class _Reach:
    """The longest outline drawn by an element, ``<use>`` followed (memoised, without recursion, cycles ending)."""

    def __init__(self, root: etree._Element) -> None:
        self._ids = index_ids(root)
        self._longest: Dict[etree._Element, float] = {}

    def _below(self, node: etree._Element) -> List[etree._Element]:
        if local(node) in SHAPES:
            return []
        if local(node) == "use":
            target = href_target(node, self._ids)
            return [] if target is None else [target]
        return [child for child in node if isinstance(child.tag, str)]

    def longest(self, start: etree._Element) -> float:
        active: Set[etree._Element] = set()
        stack: List[Tuple[etree._Element, bool]] = [(start, False)]
        while stack:
            node, visited = stack.pop()
            if visited:
                active.discard(node)
                own = outline_length(node) if local(node) in SHAPES else 0.0
                self._longest[node] = max([own, *(self._longest.get(below, 0.0) for below in self._below(node))])
            elif node not in self._longest and node not in active:
                active.add(node)
                stack.append((node, True))
                stack.extend((below, False) for below in self._below(node))
        return self._longest.get(start, 0.0)


def _too_dense(outline: float, pattern: str, limits: Limits) -> bool:
    period, pieces = dash_period(pattern)  # dashes and outline share the shape's user space
    return period > 0 and outline / period * pieces > limits.max_dashes


def limit_dashes(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> int:
    """Draw solid every stroke a dash pattern would cut into more than ``limits.max_dashes`` dashes.

    Returns:
        How many patterns were taken out: too dense, or invalid (which a browser ignores too).
    """
    ignored = _drop_invalid(root)
    dropped = 0
    reach = _Reach(root)
    for node in root.iter(*(tag(name) for name in (*SHAPES, "use"))):
        holder = _holder(node)
        if holder is not None and _too_dense(reach.longest(node), holder.get(DASHARRAY, ""), limits):
            node.set(DASHARRAY, "none")
            dropped += 1
    if dropped:
        logger.warning("%d strokes with too many dashes drawn solid", dropped)
    return dropped + ignored
