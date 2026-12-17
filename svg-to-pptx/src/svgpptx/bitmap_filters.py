"""Filters on bitmaps: svg2ooxml cannot apply them, and for some it destroys the picture; they are dropped and reported.

Measured on svg2ooxml 0.8.2 (a 200 x 150 and a 900 x 700 PNG, the filter on the ``<image>`` and on a group around it):

* a drop shadow in any spelling (``feDropShadow``; ``feGaussianBlur`` + ``feOffset`` + ``feMerge``; ``feOffset``,
  ``feFlood`` + ``feMerge``): the picture is placed as it is, the shadow is not drawn. Left alone;
* ``feColorMatrix`` / ``feComponentTransfer``, and a ``feGaussianBlur`` alone on a group: svg2ooxml repaints the
  picture. Left alone;
* a chain with ``feComposite`` - the edge-cleaning idiom of the model's files, ``feMorphology`` +
  ``feGaussianBlur`` + ``feComposite in="SourceGraphic" operator="in"`` - : the picture is replaced by a grey
  64 x 64 square. A chain with anything else was not measured and is treated the same way.

So a filter that applies to a bitmap alone (set on the ``<image>``, or on a group that draws nothing but bitmaps)
and is not of the first two kinds is removed: the picture is drawn at full quality without the filter, and the
primitives that were not applied are reported as unsupported features (``filters.feComposite`` ...).
``placed_untouched`` tells ``bitmap_swap`` which bitmaps svg2ooxml will not repaint for a filter that is left.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

from lxml import etree

from .geometry import tag

logger = logging.getLogger(__name__)
SHADOW = frozenset({"feDropShadow", "feOffset", "feFlood", "feMerge", "feMergeNode", "feGaussianBlur"})
REPAINTED = frozenset({"feColorMatrix", "feComponentTransfer", "feFuncR", "feFuncG", "feFuncB", "feFuncA", "feGaussianBlur"})
CONTAINERS = frozenset(tag(name) for name in ("g", "a", "svg", "switch"))
REFERENCE = re.compile(r"url\(\s*['\"]?#([^)'\"\s]+)['\"]?\s*\)")


def _primitives(node: etree._Element) -> FrozenSet[str]:
    return frozenset(etree.QName(child).localname for child in node.iter() if isinstance(child.tag, str) and child is not node)


def _is_shadow(primitives: FrozenSet[str]) -> bool:
    """True for the chains svg2ooxml answers by placing the picture untouched."""
    if not primitives or not primitives <= SHADOW:
        return False
    return "feGaussianBlur" not in primitives or "feMerge" in primitives or "feOffset" in primitives


def _only_bitmaps(node: etree._Element) -> bool:
    """True for an image, or a group whose every leaf is an image."""
    if node.tag == tag("image"):
        return True
    if node.tag not in CONTAINERS or len(node) == 0:
        return False
    return all(isinstance(child.tag, str) and _only_bitmaps(child) for child in node)


def _chains(root: etree._Element) -> Dict[str, FrozenSet[str]]:
    return {str(node.get("id")): _primitives(node) for node in root.iter(tag("filter")) if node.get("id")}


def _chain(node: etree._Element, chains: Dict[str, FrozenSet[str]]) -> Optional[FrozenSet[str]]:
    """The primitives of the filter set on an element; None when it is no reference to a filter of the document."""
    match = REFERENCE.search(node.get("filter") or "")
    return chains.get(match.group(1)) if match else None


def placed_untouched(root: etree._Element) -> Set[etree._Element]:
    """The images under a filter that svg2ooxml places as they are: every filter above them is a shadow on bitmaps alone."""
    chains = _chains(root)
    verdicts: Dict[etree._Element, bool] = {}
    for holder in root.iter():
        if isinstance(holder.tag, str) and holder.get("filter") and (holder.get("filter") or "").strip() != "none":
            primitives = _chain(holder, chains)
            verdicts[holder] = primitives is not None and _is_shadow(primitives) and _only_bitmaps(holder)
    fine: Set[etree._Element] = set()
    for image in root.iter(tag("image")):
        above = [node for node in (image, *image.iterancestors()) if node in verdicts]
        if above and all(verdicts[node] for node in above):
            fine.add(image)
    return fine


def drop_bitmap_filters(root: etree._Element) -> Tuple[int, Tuple[str, ...]]:
    """Remove the filters svg2ooxml would ruin a bitmap with (see the module).

    Args:
        root: The document, its style sheets resolved to attributes and its bitmaps' uses inlined; changed in place.

    Returns:
        The number of filters removed and the feature ids of the primitives that are not applied.
    """
    chains = _chains(root)
    removed = 0
    lost: Set[str] = set()
    holders: List[etree._Element] = [node for node in root.iter() if isinstance(node.tag, str) and node.get("filter")]
    for node in holders:
        primitives = _chain(node, chains)
        if primitives is None or not _only_bitmaps(node) or _is_shadow(primitives) or (primitives and primitives <= REPAINTED):
            continue  # a filter that does not exist draws nothing; the others svg2ooxml answers without ruining the picture
        del node.attrib["filter"]
        removed += 1
        lost.update(f"filters.{name}" for name in (primitives or ()) if name.startswith("fe") and not name.startswith("feFunc")
                    and name != "feMergeNode")
    if removed:
        logger.warning("%d filters on bitmaps are not applied (the pictures are drawn without them): %s", removed, ", ".join(sorted(lost)))
    return removed, tuple(sorted(lost))
