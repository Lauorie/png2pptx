"""Numbers a browser rejects or that no slide can hold: ``NaN``, ``inf``, ``1e309`` and absurd magnitudes.

svg2ooxml reads numbers with ``float()`` (which accepts ``nan``/``inf`` and overflows to infinity) and writes them
as integers, so such a value ends a conversion with a ``ValueError``/``OverflowError`` or a package that
violates the schema. Chromium (the reference renderer) treats them as follows, and so does this module:

* a number that is not a number (``NaN``, ``inf``, ``Infinity``) makes its attribute invalid: it is ignored and the
  attribute's default applies (a ``rect`` without a usable ``width`` is not drawn);
* in a list attribute (``tspan`` ``x``/``y``/``dx``/``dy``/``rotate``, ``stroke-dasharray``, ``viewBox``) a number
  that overflows invalidates the whole list;
* a single length that overflows (``x="1e309"``, ``width="1e309"``) is simply enormous: it is clamped to
  ``+-LIMIT`` (a thousand million user units, far outside any slide), so a shape that far away is off the slide and
  a rect that wide covers it;
* paths, ``points`` and ``transform`` are read by ``path_data`` and ``transforms``, which treat an overflowing
  number as an error in the data.
Every attribute changed is counted (``NumberStats.invalid``, reported as the ``invalid_geometry`` warning).
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

import tinycss2
from lxml import etree

from .geometry import tag

logger = logging.getLogger(__name__)
LIMIT = 1.0e9
SINGLE = frozenset("""
    x y width height cx cy r rx ry x1 y1 x2 y2 fx fy fr refX refY markerWidth markerHeight font-size stroke-width
    stroke-miterlimit stroke-dashoffset letter-spacing word-spacing textLength offset opacity fill-opacity
    stroke-opacity stop-opacity flood-opacity baseline-shift startOffset radius
""".split())
# Attributes that size work, not geometry: svg2ooxml rasterises a blur with a kernel of this many pixels, runs
# feTurbulence this many octaves and builds an order x order convolution matrix. Above the cap they are clamped.
CAPS = {"stdDeviation": 500.0, "numOctaves": 16.0, "order": 32.0}
LISTS = frozenset("viewBox stroke-dasharray dx dy rotate".split())
TEXT_LISTS = frozenset("x y".split())  # lists on text elements, single lengths elsewhere
TEXT_ELEMENTS = frozenset(tag(name) for name in ("text", "tspan", "tref", "altGlyph"))
NUMBER = re.compile(r"(?<![\w.])[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
WORD = re.compile(r"(?<![\w.])[-+]?(?:nan|inf|infinity)(?![\w.])", re.IGNORECASE)


@dataclass(frozen=True)
class NumberStats:
    """What ``sanitise_numbers`` did."""

    invalid: int = 0   # attributes (and style declarations) removed for a number that is not a number or overflows in a list
    clamped: int = 0   # single lengths clamped to ``+-LIMIT``


def _clamp(value: str, is_list: bool, limit: float = LIMIT) -> Tuple[Optional[str], int]:
    """The value with absurd numbers clamped; (None, 0) when the whole value is invalid; and the clamps made."""
    if WORD.search(value):
        return None, 0
    out: List[str] = []
    last, clamps = 0, 0
    for match in NUMBER.finditer(value):
        number = float(match.group())
        if math.isfinite(number) and abs(number) <= limit:
            continue
        if is_list and not math.isfinite(number):
            return None, 0
        out.append(value[last:match.start()])
        out.append(format(math.copysign(limit, number), ".10g"))
        last, clamps = match.end(), clamps + 1
    out.append(value[last:])
    return "".join(out), clamps


def _is_list(node: etree._Element, name: str) -> bool:
    return name in LISTS or (name in TEXT_LISTS and node.tag in TEXT_ELEMENTS)


def _sanitise_style(node: etree._Element) -> Tuple[int, int]:
    """The same rules for the numeric declarations of a ``style`` attribute. Returns (invalid, clamped)."""
    invalid = clamped = 0
    kept: List[str] = []
    for item in tinycss2.parse_declaration_list(node.get("style") or "", skip_comments=True, skip_whitespace=True):
        if item.type == "error":
            continue  # a malformed declaration: a browser ignores it, and tinycss2 cannot write it back
        if item.type != "declaration" or item.lower_name not in SINGLE | LISTS | CAPS.keys():
            kept.append(item.serialize())
            continue
        value, clamps = _clamp(tinycss2.serialize(item.value), item.lower_name in LISTS, CAPS.get(item.lower_name, LIMIT))
        if value is None:
            invalid += 1
            continue
        clamped += clamps
        kept.append(f"{item.lower_name}:{value}" if clamps else item.serialize())
    if invalid or clamped:
        if kept:
            node.set("style", ";".join(kept))
        else:
            node.attrib.pop("style", None)
    return invalid, clamped


def sanitise_numbers(root: etree._Element) -> NumberStats:
    """Apply the rules of this module to every numeric attribute and ``style`` declaration of a document."""
    invalid = clamped = 0
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        for name in [name for name in node.attrib if name in SINGLE or name in LISTS or name in CAPS]:
            value, clamps = _clamp(node.get(name, ""), _is_list(node, name), CAPS.get(name, LIMIT))
            if value is None:
                del node.attrib[name]
                invalid += 1
            elif clamps:
                node.set(name, value)
                clamped += clamps
        if node.get("style"):
            more_invalid, more_clamped = _sanitise_style(node)
            invalid, clamped = invalid + more_invalid, clamped + more_clamped
    if invalid or clamped:
        logger.warning("numbers: %d invalid values removed, %d absurd values clamped", invalid, clamped)
    return NumberStats(invalid, clamped)
