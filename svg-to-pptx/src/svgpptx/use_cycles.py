"""Circular ``<use>`` references: taken out, as a browser does not draw them.

A ``<use>`` whose target contains that same use - directly, or through other uses - never ends. A browser drops
the use that closes the circle (Chromium: ``SVGUseElement::HasCycleUseReferencing``); svg2ooxml follows it until the
memory is gone when the circle fans out (fuzz case 19976: a group moved into the group its thirteen uses point at
took 24 s and 2 GiB). The uses that close a circle are found by a depth-first walk over "contains" and "uses" and
removed; the walk is repeated until none is left.
"""
from __future__ import annotations

import logging
from typing import Dict, Iterator, List, Optional, Tuple

from lxml import etree

from .complexity import TooComplexError
from .cost import href_target, index_ids, local
from .geometry import remove_element

logger = logging.getLogger(__name__)
MAX_PASSES = 50  # every pass removes at least one use; a document that needs more is not a drawing


class CircularUseError(TooComplexError):
    """The ``<use>`` references of the document are circular in a way that cannot be untangled."""


def _closing_uses(root: etree._Element) -> List[etree._Element]:
    """The uses that close a circle on one depth-first walk (without recursion)."""
    ids = index_ids(root)

    def below(node: etree._Element) -> Iterator[etree._Element]:
        if local(node) == "use":
            target = href_target(node, ids)
            if target is not None:
                yield target
        yield from (child for child in node if isinstance(child.tag, str))

    active, done = 1, 2
    state: Dict[etree._Element, int] = {root: active}
    path: List[Tuple[etree._Element, Iterator[etree._Element]]] = [(root, below(root))]
    closing: Dict[etree._Element, None] = {}
    while path:
        node, rest = path[-1]
        following: Optional[etree._Element] = next(rest, None)
        if following is None:
            state[node] = done
            path.pop()
        elif following not in state:
            state[following] = active
            path.append((following, below(following)))
        elif state[following] == active:  # back to something this walk is inside of: the nearest use on the way closes the circle
            use = next((member for member, _ in reversed(path) if local(member) == "use"), None)
            if use is not None:
                closing[use] = None
    return list(closing)


def drop_circular_uses(root: etree._Element) -> int:
    """Remove every ``<use>`` that closes a circle of references. Returns how many were removed.

    Raises:
        CircularUseError: When circles remain after ``MAX_PASSES`` passes.
    """
    removed = 0
    for _ in range(MAX_PASSES):
        closing = [use for use in _closing_uses(root) if use.getparent() is not None]
        if not closing:
            if removed:
                logger.warning("%d circular <use> references are not drawn", removed)
            return removed
        for use in closing:
            remove_element(use)
        removed += len(closing)
    raise CircularUseError("the <use> references of the SVG are circular")
