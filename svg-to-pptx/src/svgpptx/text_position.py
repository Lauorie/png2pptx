"""Positions of SVG texts in plain user units.

svg2ooxml reads ``x``, ``y``, ``dx`` and ``dy`` of a text as bare numbers: ``50%`` is 50 px, ``2em`` is 2 px. A
browser resolves a percentage against the viewport, ``em`` against the font size of the element that carries the
attribute, and the absolute units as CSS does (``tests/features/chromium_text_probes.py``). The values are rewritten
here, every later text step reads plain numbers, and a single ``dx``/``dy`` on the text itself is folded into its
``x``/``y``.
"""
from __future__ import annotations

from typing import List, Optional

from lxml import etree

from .geometry import tag
from .lengths import EX_IN_EM, fmt_number, parse_length, to_user_units
from .text_tree import texts

_POSITIONS = (("x", "x"), ("y", "y"), ("dx", "x"), ("dy", "y"))
_POSITIONED = ("text", "tspan", "tref", "textPath", "altGlyph")


def _resolve(node: etree._Element, value: str, axis: str) -> Optional[float]:
    """One coordinate in user units (None when it is no length)."""
    parsed = parse_length(value)
    if parsed is not None and parsed[1] == "ex":
        return to_user_units(node, f"{parsed[0] * EX_IN_EM!r}em", axis)
    return to_user_units(node, value, axis)


def _values(node: etree._Element, name: str) -> List[str]:
    return (node.get(name) or "").replace(",", " ").split()


def _rewrite(node: etree._Element) -> int:
    """Write the position attributes of one element in user units. Returns attributes changed."""
    changed = 0
    for name, axis in _POSITIONS:
        written = _values(node, name)
        if not written:
            continue
        resolved = [_resolve(node, value, axis) for value in written]
        if any(number is None for number in resolved):
            continue  # not lengths: left as written, the converter decides
        text = " ".join(fmt_number(number) for number in resolved if number is not None)
        if text != (node.get(name) or "").strip():
            node.set(name, text)
            changed += 1
    return changed


def _fold(text: etree._Element) -> int:
    """Add a single ``dx``/``dy`` of the text element to its ``x``/``y``. Returns attributes folded."""
    folded = 0
    for offset, position in (("dx", "x"), ("dy", "y")):
        moves, places = _values(text, offset), _values(text, position)
        if len(moves) != 1 or len(places) > 1:
            continue
        try:
            total = float(moves[0]) + (float(places[0]) if places else 0.0)
        except ValueError:
            continue
        text.set(position, fmt_number(total))
        del text.attrib[offset]
        folded += 1
    return folded


def resolve_text_positions(root: etree._Element) -> int:
    """Rewrite the positions of every text and tspan in user units. Returns attributes changed."""
    positioned = {tag(name) for name in _POSITIONED}
    changed = 0
    for text in texts(root):
        for node in text.iter():
            if node.tag in positioned:
                changed += _rewrite(node)
        changed += _fold(text)
    return changed
