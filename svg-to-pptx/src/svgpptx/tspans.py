"""Simplify the structure of SVG texts before conversion.

* ``text-anchor`` is inherited, and the SVGs often set it once on a group.
  svg2ooxml only honours it on the text itself (other inherited text properties
  are fine), so centred labels come out left-aligned at their anchor.

Flattening of nested tspans and the ``dx`` gaps are in ``text_flow``.
"""
from __future__ import annotations

from typing import Optional

from lxml import etree

from .geometry import tag
from .text_fonts import inherited


def _first_inline(text: etree._Element) -> Optional[etree._Element]:
    """The innermost element that holds the first characters of a text, when that is not the text itself."""
    node = text
    while not (node.text or "").strip() and len(node) and isinstance(node[0].tag, str) and node[0].tag == tag("tspan"):
        node = node[0]
    return node if node is not text else None


def inherit_text_anchor(root: etree._Element) -> int:
    """Write on every text the ``text-anchor`` that applies to it. Returns texts changed.

    The anchor of a line is the computed value on the element that holds its first character (Chromium): a tspan's
    own value when the text starts with that tspan, else the text's, else the nearest ancestor's. ``inherit`` is
    the parent's value.
    """
    changed = 0
    for text in root.iter(tag("text")):
        first = _first_inline(text)
        anchor = inherited(first if first is not None else text, "text-anchor")
        if anchor and anchor != (text.get("text-anchor") or ""):
            text.set("text-anchor", anchor)
            changed += 1
        elif not anchor and text.get("text-anchor"):
            del text.attrib["text-anchor"]  # "inherit" with nothing to inherit: start
            changed += 1
    return changed
