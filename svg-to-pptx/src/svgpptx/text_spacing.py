"""Letter spacing of text runs and the gaps of ``dx``, as one DrawingML character spacing per run.

``a:rPr spc`` adds space after every character of a run, which is what CSS ``letter-spacing`` does, and a ``dx``
in front of a character is the same thing on the single character before it. svg2ooxml reads ``letter-spacing``
only on the ``<text>`` itself, resolves ``em`` against a fixed size and ignores tspans and groups, so the value is
computed here for every stretch of characters and written by the postprocessing (``RunPlan.spacing``).

As Chromium does: the property is inherited as a computed length; ``em`` and ``%`` refer to the font size of the
element that declares it; an invalid value is no declaration (the parent's value applies); ``normal`` is zero.
"""
from __future__ import annotations

import math
from typing import Optional

from lxml import etree

from .lengths import ABSOLUTE, DEFAULT_FONT_PX, EX_IN_EM, font_size_px, parse_length
from .text_xml import number

GAP = "data-s2p-gap"   # on a tspan written by ``text_flow``: extra space after its characters, in user units
SPACING_LIMIT = 400_000  # ST_TextPoint: hundredths of a point


def declared_spacing(node: etree._Element) -> Optional[float]:
    """The letter spacing an element declares itself, in user units; None when it declares none (or an invalid one)."""
    raw = node.get("letter-spacing")
    value = raw.strip().lower() if raw else ""
    if value in ("normal", "initial"):
        return 0.0
    parsed = parse_length(value) if value else None
    if parsed is None:
        return None
    number, unit = parsed
    if unit in ABSOLUTE:
        return number * ABSOLUTE[unit]
    if unit == "rem":
        return number * DEFAULT_FONT_PX
    relative = {"em": 1.0, "%": 0.01, "ex": EX_IN_EM}.get(unit)
    return None if relative is None else number * relative * font_size_px(node)


def letter_spacing(node: etree._Element) -> float:
    """The computed letter spacing of an element in user units (inherited from the nearest ancestor that declares one)."""
    for holder in (node, *node.iterancestors()):
        own = declared_spacing(holder) if isinstance(holder.tag, str) else None
        if own is not None:
            return own
    return 0.0


def declares_spacing(node: etree._Element) -> bool:
    """True when an element or one of its ancestors carries a ``letter-spacing`` attribute at all (svg2ooxml may have used it)."""
    return any(isinstance(holder.tag, str) and holder.get("letter-spacing") is not None for holder in (node, *node.iterancestors()))


def spacing_ratio(node: etree._Element, own_text: bool) -> Optional[float]:
    """Space to add after each character styled by an element, as a share of its font size; None when there is nothing to say.

    Args:
        node: The text or tspan that styles the characters.
        own_text: True for the element's own leading characters (a ``GAP`` applies to them only, not to its tail).
    """
    size = font_size_px(node)
    gap = 0.0
    if own_text:
        gap = number(node, GAP)
    total = letter_spacing(node) + gap
    if size <= 0 or (not total and not declares_spacing(node)):
        return None
    return total / size


def spacing_attribute(ratio: float, size_hundredths: float) -> int:
    """``spc`` for a run of the given ``sz``: hundredths of a point, within the schema's range."""
    value = ratio * size_hundredths
    if math.isnan(value):  # not a number
        return 0
    return round(max(-SPACING_LIMIT, min(SPACING_LIMIT, value)))
