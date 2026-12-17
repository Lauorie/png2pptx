"""CSS/SVG lengths in user units: absolute and font-relative units, percentages, the viewport and the font size.

svg2ooxml reads ``em`` as a fixed 12 px and a percentage radius as a share of the width, where a browser uses the
element's font size (16 px by default) and the viewport's normalised diagonal. The shape rules resolve such lengths
here, so the converter only sees plain numbers.
"""
from __future__ import annotations

import math
import re
from typing import Mapping, Optional, Tuple

from lxml import etree

from .geometry import finite_float, tag

LENGTH = re.compile(r"^\s*([-+]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?)\s*([a-zA-Z]*|%)\s*$")
ABSOLUTE: Mapping[str, float] = {"": 1.0, "px": 1.0, "pt": 4.0 / 3.0, "pc": 16.0, "in": 96.0, "cm": 96.0 / 2.54, "mm": 96.0 / 25.4,
                                 "q": 96.0 / 101.6}
FONT_RELATIVE = ("em", "rem")
DEFAULT_FONT_PX = 16.0  # a browser's default font size, the root of every em
EX_IN_EM = 0.5  # the x-height belongs to the face (Arial 0.53 em, Times New Roman 0.45 em); half an em is assumed
FONT_KEYWORDS: Mapping[str, float] = {"xx-small": 9.0, "x-small": 10.0, "small": 13.0, "medium": 16.0, "large": 18.0,
                                      "x-large": 24.0, "xx-large": 32.0, "xxx-large": 48.0}


def parse_length(text: Optional[str]) -> Optional[Tuple[float, str]]:
    """Split a length into its number and lower-case unit (``%`` included); None when it is not one."""
    match = LENGTH.match(text) if text is not None else None
    if not match:
        return None
    number = float(match.group(1))
    return (number, match.group(2).lower()) if math.isfinite(number) else None  # 1e309 overflows: invalid


def font_size_px(node: etree._Element) -> float:
    """The computed font size of an element in px (inherited, ``em`` and ``%`` relative to the parent's)."""
    chain = [node, *node.iterancestors()]
    size = DEFAULT_FONT_PX
    for element in reversed(chain):
        value = (element.get("font-size") or "").strip().lower()
        if not value or value == "inherit":
            continue
        if value in FONT_KEYWORDS:
            size = FONT_KEYWORDS[value]
        elif value == "larger":
            size *= 1.2
        elif value == "smaller":
            size /= 1.2
        else:
            parsed = parse_length(value)
            if parsed is None:
                continue
            number, unit = parsed
            if number < 0:
                continue  # invalid: the inherited size stays
            if unit == "%":
                size = size * number / 100.0
            elif unit in ABSOLUTE:
                size = number * ABSOLUTE[unit]
            elif unit == "em":
                size = size * number
            elif unit == "rem":
                size = DEFAULT_FONT_PX * number
            elif unit == "ex":
                size = size * number * EX_IN_EM
    return size


def viewport_box(node: etree._Element) -> Optional[Tuple[float, float, float, float]]:
    """x, y, width, height of the viewport an element's percentages refer to: the nearest ``svg`` ancestor's viewBox, else its size."""
    for element in [node, *node.iterancestors()]:
        if element.tag != tag("svg"):
            continue
        try:
            numbers = [finite_float(v) for v in re.split(r"[\s,]+", (element.get("viewBox") or "").strip()) if v]
        except ValueError:
            numbers = []
        if len(numbers) == 4 and numbers[2] > 0 and numbers[3] > 0:
            return numbers[0], numbers[1], numbers[2], numbers[3]
        width, height = (parse_length(element.get(key)) for key in ("width", "height"))
        if width and height and width[1] in ABSOLUTE and height[1] in ABSOLUTE and width[0] > 0 and height[0] > 0:
            return 0.0, 0.0, width[0] * ABSOLUTE[width[1]], height[0] * ABSOLUTE[height[1]]
    return None


def viewport(node: etree._Element) -> Optional[Tuple[float, float]]:
    """Width and height of the viewport percentages refer to."""
    box = viewport_box(node)
    return None if box is None else (box[2], box[3])


def to_user_units(node: etree._Element, text: Optional[str], axis: str = "x") -> Optional[float]:
    """A length in user units; ``axis`` is ``x``/``y`` (share of the viewport's width/height) or ``xy`` (normalised diagonal).

    Returns None when the text is not a length this module resolves (``auto``, ``calc()``, ``ex``, garbage, or a
    percentage without a known viewport).
    """
    parsed = parse_length(text)
    if parsed is None:
        return None
    number, unit = parsed
    if unit in ABSOLUTE:
        return number * ABSOLUTE[unit]
    if unit == "em":
        return number * font_size_px(node)
    if unit == "rem":
        return number * DEFAULT_FONT_PX
    if unit == "%":
        port = viewport(node)
        if port is None:
            return None
        base = {"x": port[0], "y": port[1], "xy": math.sqrt((port[0] ** 2 + port[1] ** 2) / 2.0)}[axis]
        return number * base / 100.0
    return None


def needs_resolving(text: Optional[str], axis_percent_ok: bool = True) -> bool:
    """True when svg2ooxml would misread the length: font-relative units, or a percentage that is not a plain share."""
    parsed = parse_length(text)
    if parsed is None:
        return False
    return parsed[1] in FONT_RELATIVE or (parsed[1] == "%" and not axis_percent_ok)


def fmt_number(value: float) -> str:
    """A number as attribute text: shortest round-trip form, no trailing ``.0``."""
    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text
