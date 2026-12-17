"""Raised and lowered runs written as dy, which every renderer here lays out alike.

cairosvg ignores baseline-shift, while svgpptx turns it into the run's DrawingML baseline: a sub- or superscript
would be judged on the baseline and shown off it. Each tspan that declares a baseline-shift gets the same rise as
a dy pair instead (down on the tspan, back up on what follows), by svgpptx's rule (text_baseline.raised, as
Chromium does), and its baseline-shift is overridden in its inline style.
"""
from __future__ import annotations

import re
from typing import Optional

from lxml import etree

from .fonts import MONO, SVG, css_value, font_size_of, own_value

# sub / super: half the font's height (ascent + descent), in em of the run's own size.
HALF_HEIGHT = {"monospace": 0.575, "other": 0.55}
ABSOLUTE = {"px": 1.0, "": 1.0, "pt": 4 / 3, "pc": 16.0, "in": 96.0, "cm": 96 / 2.54, "mm": 96 / 25.4}


def _rise(el, css: str) -> float:
    """How far a tspan's own baseline-shift raises it, in user units."""
    value = (own_value(el, css, "baseline-shift") or "").strip().lower()
    size = font_size_of(el, css)
    if value in ("sub", "super"):
        half = HALF_HEIGHT["monospace" if MONO.search(css_value(el, css, "font-family") or "") else "other"]
        return half * size * (1.0 if value == "super" else -1.0)
    m = re.fullmatch(r"([-+]?(?:\d+\.?\d*|\.\d+))\s*([a-z%]*)", value)
    if not m:
        return 0.0
    number, unit = float(m.group(1)), m.group(2)
    if unit in ABSOLUTE:
        return number * ABSOLUTE[unit]
    return number * {"em": size, "%": size / 100}.get(unit, 0.0)


def _dy(el) -> float:
    found = re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", el.get("dy") or "")
    return float(found[0]) if found else 0.0


def _shift(el, by: float) -> None:
    total = _dy(el) + by
    if abs(total) > 1e-6:
        el.set("dy", f"{total:.3g}")
    else:
        el.attrib.pop("dy", None)


def _overridden(el) -> None:
    style = re.sub(r"(?:^|;)\s*baseline-shift\s*:[^;]*", "", el.get("style") or "").strip("; ")
    el.set("style", "; ".join(p for p in (style, "baseline-shift:baseline") if p))
    el.attrib.pop("baseline-shift", None)


def explicit_shifts(root, css: str) -> int:
    """Rewrite every tspan's baseline-shift as dy; returns the tspans rewritten."""
    changed = 0
    for text in root.iter(f"{{{SVG}}}text"):
        for t in list(text.iterchildren(f"{{{SVG}}}tspan")):
            rise = _rise(t, css)
            if abs(rise) < 1e-6:
                continue
            _shift(t, -rise)
            _overridden(t)
            changed += 1
            after: Optional[etree._Element] = t.getnext()
            if (t.tail or "").strip():
                back = etree.Element(f"{{{SVG}}}tspan")
                back.text, t.tail = t.tail, None
                t.addnext(back)
                after = back
            if after is not None and after.tag == f"{{{SVG}}}tspan":
                _shift(after, rise)
    return changed
