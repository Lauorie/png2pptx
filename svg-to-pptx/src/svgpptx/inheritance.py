"""What an inherited property of a merged group becomes on its children (``nesting`` merges wrapper groups).

A child that sets a property itself keeps its own value - unless that value is relative to the inherited one, as
``font-size="50%"`` (half the parent's size), ``1.5em``, ``larger`` or ``font-weight="bolder"`` are: once the
group is gone the parent is a different element. A percentage or ``em`` font size is multiplied out against the
group's; the keywords, ``ex`` and anything computed (``calc()``, ``var()``) keep the group. A group value given
in font-relative units (``stroke-width="0.1em"``) is computed against the *group's* font size and inherited as
that length, so it is only handed to children that have the group's font size.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from lxml import etree

from .lengths import ABSOLUTE, fmt_number, parse_length

FONT_RELATIVE = re.compile(r"(?<![\w.#])(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[-+]?[0-9]+)?(?:em|ex|ch|cap|ic|lh|%)(?![\w])", re.IGNORECASE)
COMPUTED = re.compile(r"\b(?:calc|var|min|max|clamp|attr|env)\(", re.IGNORECASE)
RELATIVE_KEYWORDS = {"font-size": frozenset(("larger", "smaller")), "font-weight": frozenset(("bolder", "lighter")),
                     "font-stretch": frozenset(("narrower", "wider"))}
FACTOR_UNITS = {"%": 0.01, "em": 1.0}
KEEP_GROUP: Tuple[bool, Optional[str]] = (False, None)
KEEP_OWN: Tuple[bool, Optional[str]] = (True, None)


def pushed_down(name: str, value: str, child: etree._Element) -> Tuple[bool, Optional[str]]:
    """What a child's attribute ``name`` must become when its parent group, which sets ``value``, is merged away.

    Returns:
        (False, None) when the group must stay; otherwise (True, text) with the text to set on the child, or
        (True, None) when the child's own value stands.
    """
    own = child.get(name)
    if own is None or own.strip().lower() == "inherit":
        if name != "font-size" and FONT_RELATIVE.search(value) and child.get("font-size") is not None:
            return KEEP_GROUP  # the length was computed against the group's font size; this child has another
        return (False, None) if COMPUTED.search(value) and child.get("font-size") is not None else (True, value)
    text = own.strip().lower()
    if text in RELATIVE_KEYWORDS.get(name, ()) or COMPUTED.search(text):
        return KEEP_GROUP
    if name != "font-size":
        return KEEP_OWN
    parsed = parse_length(text)
    if parsed is None or parsed[1] in ABSOLUTE or parsed[1] == "rem":
        return KEEP_OWN  # an absolute size (or a keyword such as ``medium``, or one relative to the root)
    if parsed[1] not in FACTOR_UNITS:
        return KEEP_GROUP  # ex, ch ...: relative to the parent's font in a way only a font can tell
    factor = parsed[0] * FACTOR_UNITS[parsed[1]]
    base = parse_length(value)
    if base is None:
        return KEEP_GROUP  # the group's size is a keyword
    if base[1] in ABSOLUTE:
        return True, f"{fmt_number(base[0] * ABSOLUTE[base[1]] * factor)}px"
    if base[1] in FACTOR_UNITS:
        return True, f"{fmt_number(base[0] * factor)}{base[1]}"
    return KEEP_GROUP
