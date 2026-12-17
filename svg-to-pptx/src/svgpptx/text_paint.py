"""How opaque a stretch of text is painted, and in which colour its underline.

* ``opacity`` is not inherited, it multiplies: a run is painted with the product of the ``opacity`` of its own
  element and of every ancestor, times its (inherited) ``fill-opacity`` or ``stroke-opacity`` (Chromium:
  ``opacity="0.5"`` on a tspan inside a text with ``opacity="0.5"`` paints 25 %). svg2ooxml applies the text's own
  ``opacity`` only; the product is written by the postprocessing as ``a:alpha`` in place of whatever it wrote, so
  nothing is applied twice.
* A decoration line is painted with the fill of the nearest element that declares a ``text-decoration``, not with
  the fill of the run it crosses, and ``text-decoration-color`` has no effect on SVG text (Chromium,
  ``tests/features/chromium_fix1_probes.py``).
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

import tinycss2.color4
from lxml import etree

from .text_fonts import inherited

FULL = 100_000  # a:alpha counts thousandths of a per cent


def unit_interval(value: Optional[str], default: float = 1.0) -> float:
    """An opacity as CSS reads it: a number or a percentage, clamped to 0..1; ``default`` for anything else."""
    text = (value or "").strip()
    try:
        number = float(text[:-1]) / 100.0 if text.endswith("%") else float(text)
    except ValueError:
        return default
    if math.isnan(number):
        return default
    return max(0.0, min(1.0, number))


def group_opacity(node: etree._Element) -> float:
    """The product of the ``opacity`` of an element and all its ancestors."""
    total = 1.0
    for holder in (node, *node.iterancestors()):
        if isinstance(holder.tag, str) and holder.get("opacity") is not None:
            total *= unit_interval(holder.get("opacity"))
    return total


def paint_alpha(node: etree._Element, name: str = "fill") -> Optional[int]:
    """``a:alpha`` of the fill (or ``stroke``) of the characters an element styles; None when they are fully opaque."""
    total = group_opacity(node) * unit_interval(inherited(node, f"{name}-opacity"))
    return None if total >= 1.0 - 1e-9 else round(total * FULL)


def rgb(value: Optional[str]) -> Optional[Tuple[str, float]]:
    """A colour as ``RRGGBB`` and its alpha; None for ``none``, a paint server, ``currentColor`` or anything unreadable."""
    parsed = tinycss2.color4.parse_color(value or "")
    if parsed is None or parsed == "currentcolor" or parsed.space not in ("srgb", "hsl", "hwb"):
        return None
    red, green, blue = (round(max(0.0, min(1.0, channel)) * 255) for channel in parsed.to("srgb").coordinates)
    return f"{red:02X}{green:02X}{blue:02X}", 1.0 if parsed.alpha is None else float(parsed.alpha)


def fill_colour(node: etree._Element) -> Optional[str]:
    """The solid fill colour of an element as ``RRGGBB`` (black when nothing sets one); None when it is not a plain colour."""
    value = inherited(node, "fill")
    found = rgb(value if value is not None else "black")
    return found[0] if found else None
