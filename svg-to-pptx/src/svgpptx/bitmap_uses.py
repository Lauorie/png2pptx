"""Write the uses of bitmaps out: a ``<use>`` of a bitmap, or of a group or symbol that holds one, becomes a copy of its target.

Every bitmap is then an element of its own that the bitmap pass can crop, resample and bake where it is drawn, and
a bitmap inside a ``<symbol>`` is drawn at all (svg2ooxml draws the shapes of a symbol and loses its bitmaps).
"""
from __future__ import annotations

import copy

from lxml import etree

from .geometry import XLINK_HREF, length, tag
from .text_uses import symbol_instance


def inline_image_uses(root: etree._Element) -> int:
    """Replace each ``<use>`` of a group or bitmap that holds a bitmap by a copy of its target.

    A ``<use x y transform>`` is equivalent to a group with ``transform`` followed by
    ``translate(x, y)`` around the target, which is what is written.
    """
    targets = {node.get("id"): node for node in root.iter(tag("image"), tag("g"), tag("symbol")) if node.get("id")}
    inlined = 0
    for use in list(root.iter(tag("use"))):
        reference = (use.get("href") or use.get(XLINK_HREF) or "").strip()
        target = targets.get(reference[1:]) if reference.startswith("#") else None
        parent = use.getparent()
        if target is None or parent is None:
            continue
        if target.tag != tag("image") and next(target.iter(tag("image")), None) is None:
            continue
        if any(ancestor is target for ancestor in use.iterancestors()):
            continue
        x, y = length(use.get("x"), 0.0), length(use.get("y"), 0.0)
        if x is None or y is None:
            continue
        if target.tag == tag("symbol"):  # svg2ooxml draws the shapes of a symbol but not its bitmaps
            instance = symbol_instance(use, target)
            if instance is not None:
                parent.replace(use, instance)
                inlined += 1
            continue
        group = etree.Element(tag("g"))
        for key, value in use.attrib.items():
            if key not in ("href", XLINK_HREF, "x", "y", "width", "height", "transform"):
                group.set(key, value)
        transform = (use.get("transform") or "") + (f" translate({x:g}, {y:g})" if x or y else "")
        if transform.strip():
            group.set("transform", transform.strip())
        clone = copy.deepcopy(target)
        clone.tail = None
        for node in clone.iter():
            node.attrib.pop("id", None)  # the copy must not duplicate ids
        group.append(clone)
        group.tail = use.tail
        parent.replace(use, group)
        inlined += 1
    return inlined
