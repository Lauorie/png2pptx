"""Which inherited properties are in force on every shape, for counting what the shapes refer to (``complexity``).

A fill, stroke or marker is inherited: from the ancestors of a shape and, for a shape drawn through ``<use>``,
from the place where it is used. The count needs an upper bound that is cheap and close: one ``<use fill="url(#g)">``
of an icon must not put the gradient behind the 1,200 texts that stand elsewhere in the document (they were all
given the costliest value found on any ``<use>``, and an ordinary drawing was refused for it).

So the values go down the tree, and where an element is the target of uses the costliest value in force at those
uses is weighed against what its own ancestors give it. Uses inside targets of other uses settle in a few rounds;
a document whose uses do not settle (they are nested deeper than ``ROUNDS``) falls back to the old bound, the
costliest value of any use for every shape that sets none.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Optional, Sequence, Tuple

from lxml import etree

from .cost import DRAWN, href_target, local
from .geometry import tag

ROUNDS = 6
Values = Tuple[Optional[str], ...]


def _costlier(first: Optional[str], second: Optional[str], weight: Callable[[Optional[str]], int]) -> Optional[str]:
    if first is None or second is None:
        return first if second is None else second
    return first if weight(first) >= weight(second) else second


def _walk(root: etree._Element, names: Sequence[str], incoming: Dict[etree._Element, Values],
          weight: Callable[[Optional[str]], int]) -> Tuple[Dict[etree._Element, Values], Dict[etree._Element, Values]]:
    """One pass down the tree: the values on every drawn shape and on every use."""
    shapes: Dict[etree._Element, Values] = {}
    uses: Dict[etree._Element, Values] = {}
    stack: List[Tuple[etree._Element, Values]] = [(root, (None,) * len(names))]
    while stack:
        node, inherited = stack.pop()
        through = incoming.get(node)
        if through is not None:
            inherited = tuple(_costlier(inherited[i], through[i], weight) for i in range(len(names)))
        values = tuple(node.get(name, inherited[i]) for i, name in enumerate(names))
        name = local(node)
        if name in DRAWN:
            shapes[node] = values
            continue
        if name == "use":
            uses[node] = values
        stack.extend((child, values) for child in node if isinstance(child.tag, str))
    return shapes, uses


def inherited_values(root: etree._Element, names: Sequence[str], ids: Dict[str, etree._Element],
                     weight: Callable[[Optional[str]], int]) -> Dict[etree._Element, Values]:
    """For every drawn shape the value of each property in ``names`` that is in force on it (an upper bound by ``weight``).

    Args:
        root: The parsed document.
        names: The inherited properties to follow.
        ids: The elements of the document by id.
        weight: What a value costs; of several values that may apply the costliest is taken.
    """
    referring: Dict[etree._Element, List[etree._Element]] = {}
    for use in root.iter(tag("use")):
        target = href_target(use, ids)
        if target is not None:
            referring.setdefault(target, []).append(use)
    shapes, uses = _walk(root, names, {}, weight)
    if not referring:
        return shapes
    for _ in range(ROUNDS):
        incoming: Dict[etree._Element, Values] = {}
        for target, users in referring.items():
            worst: List[Optional[str]] = [None] * len(names)
            for use in users:
                values = uses.get(use)
                if values is not None:
                    worst = [_costlier(worst[i], values[i], weight) for i in range(len(names))]
            if any(value is not None for value in worst):
                incoming[target] = tuple(worst)
        shapes, settled = _walk(root, names, incoming, weight)
        if settled == uses:
            return shapes
        uses = settled
    highest: List[Optional[str]] = [None] * len(names)   # not settled: every use's value may reach every shape
    for values in uses.values():
        highest = [_costlier(highest[i], values[i], weight) for i in range(len(names))]
    return {node: tuple(value if value is not None else highest[i] for i, value in enumerate(values)) for node, values in shapes.items()}
