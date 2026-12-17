"""Count the work a document asks for over what is drawn, not over what is written.

A ``<use>`` draws its target again, a shape draws the contents of the clip path, mask, pattern and markers it refers
to, and each of those may refer on. The counts here follow those edges: every element has a vector of its own numbers
and a list of (element, factor) pairs it draws; ``total`` adds them up over the whole graph, each element evaluated
once, without recursion (documents nest 2000 deep) and with reference cycles counting as nothing.
"""
from __future__ import annotations

import re
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from lxml import etree

from .geometry import XLINK_HREF

Vector = Tuple[int, ...]
Edge = Tuple[etree._Element, Vector]   # what is drawn, and the factor applied to each of its numbers
Edges = Callable[[etree._Element], Sequence[Edge]]
Own = Callable[[etree._Element], Vector]
CAP = 10 ** 15  # every count saturates here: far above any limit, and the numbers stay small
ITEM_SPLIT = re.compile(r"[\s,]+")   # the separators of a list attribute
URL = re.compile(r"url\(\s*['\"]?\s*#([^)'\"\s]+)")
DRAWN = frozenset("rect circle ellipse line polyline polygon path text image".split())
NOT_RENDERED = frozenset("""defs symbol clipPath mask marker pattern linearGradient radialGradient filter style title desc metadata
    script""".split())


def local(node: etree._Element) -> str:
    """The element's name without its namespace."""
    return etree.QName(node).localname


def index_ids(root: etree._Element) -> Dict[str, etree._Element]:
    """Every element that has an id (the first one wins, as in a browser)."""
    ids: Dict[str, etree._Element] = {}
    for node in root.iter():
        if isinstance(node.tag, str) and node.get("id"):
            ids.setdefault(node.get("id", ""), node)
    return ids


def href_target(node: etree._Element, ids: Dict[str, etree._Element]) -> Optional[etree._Element]:
    """The element an ``href`` / ``xlink:href`` of the form ``#id`` points at."""
    ref = (node.get(XLINK_HREF) or node.get("href") or "").strip()
    return ids.get(ref[1:]) if ref.startswith("#") else None


def url_target(value: Optional[str], ids: Dict[str, etree._Element]) -> Optional[etree._Element]:
    """The element a ``url(#id)`` in a property value points at."""
    match = URL.search(value) if value and "url(" in value else None
    return ids.get(match.group(1)) if match else None


def children(node: etree._Element) -> List[etree._Element]:
    """The child elements that are rendered where they stand."""
    return [child for child in node if isinstance(child.tag, str) and local(child) not in NOT_RENDERED]


def contents(node: etree._Element) -> List[etree._Element]:
    """Every child element of a referenced container (a clip path, mask, pattern, marker or symbol)."""
    return [child for child in node if isinstance(child.tag, str) and local(child) not in NOT_RENDERED]


def total(root: etree._Element, own: Own, edges: Edges, width: int, memo: Optional[Dict[etree._Element, Vector]] = None) -> Vector:
    """The numbers of ``root`` with everything it draws: ``own(root) + sum(factor * total(target))``.

    Args:
        root: Where counting starts.
        own: The element's own numbers (``width`` of them).
        edges: What the element draws, each with one factor per number.
        width: The length of the vectors.
        memo: Results of earlier calls with the same ``own`` and ``edges``, reused and added to.
    """
    zero = (0,) * width
    memo = {} if memo is None else memo
    active: Set[etree._Element] = set()
    pending: Dict[etree._Element, Sequence[Edge]] = {}
    stack: List[Tuple[etree._Element, bool]] = [(root, False)]
    while stack:
        node, done = stack.pop()
        if not done:
            if node in memo or node in active:
                continue
            active.add(node)
            pending[node] = edges(node)
            stack.append((node, True))
            stack.extend((target, False) for target, _ in pending[node])
            continue
        active.discard(node)
        sums = list(own(node))
        for target, factors in pending.pop(node):
            part = memo.get(target, zero)  # a target still being counted is a reference cycle: nothing
            for i in range(width):
                if part[i] and factors[i]:
                    sums[i] = min(CAP, sums[i] + factors[i] * part[i])
        memo[node] = tuple(sums)
    return memo.get(root, zero)
