"""Polygons and polylines inside a clip path or mask: written as paths.

svg2ooxml 0.8.2 cannot convert them there: ``core/traversal/bridges/resvg_clip_mask_shapes.py:129`` (``_poly_segments``)
calls ``normalize_path_to_segments(..., close_path=...)``, and that function
(``common/geometry/paths/resvg_bridge.py:56``) has no such parameter, so every ``<clipPath>`` or ``<mask>`` that
holds a ``<polygon>`` or ``<polyline>`` - referenced or not - ends the conversion with a ``TypeError`` (fuzz cases
1689 and 15117). The same outline as a ``<path>`` takes the route that works: ``M x y L ...`` and, for a polygon, ``Z``.
A polygon or polyline that a ``<use>`` inside the clip path points at is replaced where it stands for the same reason.
"""
from __future__ import annotations

import logging
from typing import Set

from lxml import etree

from .cost import href_target, index_ids, local
from .geometry import tag
from .lengths import fmt_number
from .path_data import points_list

logger = logging.getLogger(__name__)
CONTAINERS = (tag("clipPath"), tag("mask"))
POLY = (tag("polygon"), tag("polyline"))


def _as_path(node: etree._Element) -> None:
    """Rewrite one polygon or polyline in place as a path; one whose points cannot be read draws nothing, as an empty path."""
    values = points_list(node.get("points") or "") or ()
    pairs = list(zip(values[0::2], values[1::2]))
    data = ""
    if len(pairs) >= 2:
        data = "M" + " L".join(f"{fmt_number(x)} {fmt_number(y)}" for x, y in pairs) + (" Z" if node.tag == tag("polygon") else "")
    node.tag = tag("path")
    if node.get("points") is not None:
        del node.attrib["points"]
    node.set("d", data)


def polys_in_clips_to_paths(root: etree._Element) -> int:
    """Write every polygon and polyline a clip path or mask draws as a path. Returns how many were rewritten."""
    ids = index_ids(root)
    found: Set[etree._Element] = set()
    pending = [node for container in root.iter(*CONTAINERS) for node in container.iter() if isinstance(node.tag, str)]
    seen: Set[etree._Element] = set()
    while pending:
        node = pending.pop()
        if node in seen:
            continue
        seen.add(node)
        if node.tag in POLY:
            found.add(node)
        elif local(node) == "use":
            target = href_target(node, ids)
            if target is not None:
                pending.extend(inner for inner in target.iter() if isinstance(inner.tag, str))
    for node in found:
        _as_path(node)
    if found:
        logger.info("%d polygons and polylines inside clip paths and masks written as paths", len(found))
    return len(found)
