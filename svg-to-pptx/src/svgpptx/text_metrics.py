"""Advance widths of characters, for the few text steps that must know how long a piece of text is.

The converter has no fonts. A browser lays the corpus texts out in Arial, Helvetica or Times New Roman (or the
metric-compatible Liberation faces), so the widths of those faces are tabulated: printable ASCII for regular and bold
sans-serif and serif, and the Latin, Greek and mathematical characters the corpus uses. Monospace faces advance
0.6 em, East Asian characters 1 em, anything else the average of the face. A width from this table is exact for
those faces (Chromium's own advances, ``tests/features/chromium_text_probes.py``) and an estimate for any other.
"""
from __future__ import annotations

import unicodedata
from types import MappingProxyType
from typing import Mapping, Tuple

from lxml import etree

from .lengths import font_size_px
from .text_fonts import EAST_ASIAN, family_kind, inherited, split_families

# thousandths of an em for U+0020..U+007E (Liberation Sans / Serif = Arial / Times New Roman metrics)
_ASCII: Mapping[str, Tuple[int, ...]] = MappingProxyType({
    "sans-serif": (278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584),
    "sans-serif bold": (278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584),
    "serif": (250, 333, 408, 500, 500, 833, 778, 180, 333, 333, 500, 564, 250, 333, 250, 278, 500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 278, 278, 564, 564, 564, 444, 921, 722, 667, 667, 722, 611, 556, 722, 722, 333, 389, 722, 611, 889, 722, 722, 556, 722, 667, 556, 611, 722, 722, 944, 722, 722, 611, 333, 278, 333, 469, 500, 333, 444, 500, 444, 500, 444, 333, 500, 500, 278, 278, 500, 278, 778, 500, 500, 500, 500, 333, 389, 278, 500, 500, 722, 500, 500, 444, 480, 200, 480, 541),
    "serif bold": (250, 333, 555, 500, 500, 1000, 833, 278, 333, 333, 500, 570, 250, 333, 250, 278, 500, 500, 500, 500, 500, 500, 500, 500, 500, 500, 333, 333, 570, 570, 570, 500, 930, 722, 667, 722, 722, 667, 611, 778, 778, 389, 500, 778, 667, 944, 722, 778, 611, 778, 722, 556, 667, 722, 722, 1000, 722, 722, 667, 333, 278, 333, 581, 500, 333, 500, 556, 444, 556, 444, 333, 500, 556, 278, 333, 556, 278, 833, 556, 500, 556, 556, 444, 389, 333, 556, 500, 722, 500, 500, 444, 394, 220, 394, 520),
})
_OTHER: Mapping[str, int] = MappingProxyType({"\\xa0": 278, "\u2013": 556, "\u2014": 1000, "\u2212": 584, "\xb7": 333, "\u2022": 350, "\u2026": 1000, "\xd7": 584, "\xb1": 549, "\xb0": 400, "\xe9": 556, "\xfc": 556, "\xdc": 722, "\xdf": 611, "\xf1": 556, "\u20ac": 556, "\xa3": 556, "\u2019": 222, "\u201c": 333, "\u201d": 333, "\u03b1": 578, "\u03b2": 575, "\u03b3": 500, "\u03b4": 557, "\u03b5": 446, "\u03b8": 556, "\u03bb": 500, "\u03bc": 576, "\u03c0": 690, "\u03c3": 617, "\u03c6": 648, "\u03c9": 781, "\u0394": 668, "\u03a3": 618, "\u03a9": 748, "\u2192": 1000, "\u2190": 1000, "\u2191": 500, "\u2193": 500, "\u2264": 549, "\u2265": 549, "\u2260": 549, "\u2248": 549, "\u221e": 713, "\u2211": 713, "\u2208": 750, "\u221a": 549})
MONOSPACE, EAST_ASIAN_ADVANCE, UNKNOWN = 600, 1000, 556


_KNOWN_FACES = ("arial", "helvetica", "liberation sans", "arimo", "times new roman", "times", "liberation serif", "tinos", "courier new",
                "courier", "liberation mono", "cousine")


def metrics_known(node: etree._Element) -> bool:
    """True when the first font family of an element is one of the faces whose metrics are tabulated here."""
    names = split_families(inherited(node, "font-family"))
    return bool(names) and names[0].strip().lower() in _KNOWN_FACES


def _bold(node: etree._Element) -> bool:
    weight = (inherited(node, "font-weight") or "").strip().lower()
    return weight in ("bold", "bolder") or (weight.isdigit() and int(weight) >= 600)


def _no_advance(character: str) -> bool:
    """True for a code point that takes no room of its own: combining marks, joiners, variation selectors, format controls."""
    return unicodedata.category(character) in ("Mn", "Me", "Cf")


def advance(characters: str, node: etree._Element) -> float:
    """The advance of a string in user units, in the font of the element that styles it (letter spacing not included)."""
    kind = family_kind(inherited(node, "font-family"))
    if kind == "monospace":
        units = sum(0 if _no_advance(c) else (EAST_ASIAN_ADVANCE if EAST_ASIAN.match(c) else MONOSPACE) for c in characters)
        return units / 1000.0 * font_size_px(node)
    table = _ASCII[("serif" if kind == "serif" else "sans-serif") + (" bold" if _bold(node) else "")]
    units = 0
    for character in characters:
        code = ord(character)
        if 32 <= code <= 126:
            units += table[code - 32]
        elif _no_advance(character):
            continue
        elif EAST_ASIAN.match(character):
            units += EAST_ASIAN_ADVANCE
        else:
            units += _OTHER.get(character, UNKNOWN)
    return units / 1000.0 * font_size_px(node)
