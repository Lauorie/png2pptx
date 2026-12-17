"""Baselines of SVG text: ``dominant-baseline``, ``alignment-baseline``, ``baseline-shift`` and the ``dy`` of inline tspans.

A DrawingML paragraph has one alphabetic baseline; a run can be raised or lowered from it (``a:rPr baseline``, a
percentage of the font size). So

* what moves a whole text (the baseline its ``y`` refers to, a ``baseline-shift`` on the text itself) is folded
  into ``y`` here, and the properties are removed (svg2ooxml knows three of the baselines, at other offsets);
* what moves single runs (a ``dy`` that adds up along the line, ``baseline-shift``, ``alignment-baseline`` or
  ``dominant-baseline`` on a tspan, a run of another size in a text on a non-alphabetic baseline) becomes the
  exact rise of that run, written on the tspan as ``SHIFT`` and after conversion as its ``baseline``.

The offsets are Chromium's (``tests/features/chromium_text_probes.py``): it places each run by the metrics of its
own font, rounded ascent and descent. The face is not known here, so the metrics are those of the kind of the
``font-family`` list (Arial, Times New Roman and Courier New metrics): ``BASELINES``.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import List, Mapping, Optional, Tuple

from lxml import etree

from .geometry import tag
from .lengths import ABSOLUTE, DEFAULT_FONT_PX, fmt_number, font_size_px, parse_length, to_user_units
from .text_fonts import family_kind, inherited
from .text_tree import positions_glyphs, texts
from .text_xml import drop_attribute

SHIFT = "data-s2p-shift"  # on a tspan: how far its characters are raised above the text's baseline, in user units
# How far below its alphabetic position a run sits for each baseline, in em of its own font size (Chromium).
_SANS = {"middle": 0.264, "central": 0.35, "hanging": 0.72, "mathematical": 0.45, "text-before-edge": 0.9, "text-after-edge": -0.2,
         "ideographic": -0.2}
BASELINES: Mapping[str, Mapping[str, float]] = MappingProxyType({
    "sans-serif": MappingProxyType(_SANS),
    "serif": MappingProxyType({**_SANS, "middle": 0.223}),
    "monospace": MappingProxyType({"middle": 0.264, "central": 0.275, "hanging": 0.68, "mathematical": 0.425, "text-before-edge": 0.85,
                                   "text-after-edge": -0.3, "ideographic": -0.3}),
})
# baseline-shift: sub / super move by half the font's height (ascent + descent), as Chromium does.
HALF_HEIGHT: Mapping[str, float] = MappingProxyType({"sans-serif": 0.55, "serif": 0.55, "monospace": 0.575})
EPSILON = 1e-6
_ALIASES = {"before-edge": "text-before-edge", "after-edge": "text-after-edge"}


@dataclass(frozen=True)
class BaselineStats:
    """What ``resolve_baselines`` changed."""

    texts_moved: int = 0   # texts whose y was corrected for their baseline
    runs_shifted: int = 0  # tspans given a rise of their own
    rewritten: int = 0     # texts whose baseline properties were taken away from the converter


def _kind(node: etree._Element) -> str:
    kind = family_kind(inherited(node, "font-family"))
    return kind if kind in BASELINES else "sans-serif"


def _lowered(node: etree._Element, own_only: bool = False) -> float:
    """How far the characters styled by an element sit below their alphabetic position, in user units.

    ``alignment-baseline`` counts on the element itself, ``dominant-baseline`` is inherited.
    """
    value = (node.get("alignment-baseline") or "").strip().lower()
    if value in ("", "auto", "baseline", "inherit"):
        value = ((node.get("dominant-baseline") if own_only else inherited(node, "dominant-baseline")) or "").strip().lower()
    em = BASELINES[_kind(node)].get(_ALIASES.get(value, value), 0.0)
    return em * font_size_px(node)


def raised(node: etree._Element) -> float:
    """The ``baseline-shift`` an element declares itself, in user units upwards."""
    value = (node.get("baseline-shift") or "").strip().lower()
    size = font_size_px(node)
    if value in ("sub", "super"):
        return HALF_HEIGHT[_kind(node)] * size * (1.0 if value == "super" else -1.0)
    parsed = parse_length(value) if value else None
    if parsed is None:
        return 0.0
    number, unit = parsed
    if unit in ABSOLUTE:
        return number * ABSOLUTE[unit]
    relative = {"em": size, "%": size / 100.0, "rem": DEFAULT_FONT_PX}.get(unit)
    return number * relative if relative is not None else 0.0


def accumulate_baseline_shifts(root: etree._Element) -> int:
    """Write on every tspan nested in shifted tspans the sum of the shifts, in user units. Returns tspans rewritten.

    A ``baseline-shift`` moves the baseline its children sit on, so a shift inside a shifted tspan adds to it
    (Chromium: 5 inside 5 is 10). The later steps flatten nested tspans, where the inner value would replace the outer.
    """
    changed = 0
    for text in texts(root):
        own = {node: raised(node) for node in text.iterdescendants() if isinstance(node.tag, str) and node.get("baseline-shift")}
        for node, shift in own.items():
            outer = 0.0
            for ancestor in node.iterancestors():
                if ancestor is text:
                    break
                outer += own.get(ancestor, 0.0)
            if abs(outer) > EPSILON:
                node.set("baseline-shift", fmt_number(shift + outer))
                changed += 1
    return changed


def rebase_shifts(line: etree._Element) -> None:
    """After a shifted tspan has become a text of its own: take its shift out of the sums its inner tspans carry."""
    outer = raised(line)
    if abs(outer) <= EPSILON:
        return
    for node in line.iterdescendants():
        if isinstance(node.tag, str) and node.get("baseline-shift"):
            node.set("baseline-shift", fmt_number(raised(node) - outer))


def _flat(text: etree._Element) -> bool:
    """True when the children of a text are plain inline tspans (what ``text_flow`` leaves of an inline text)."""
    children = [child for child in text if isinstance(child.tag, str)]
    return bool(children) and not any(child.tag != tag("tspan") or child.get("x") or child.get("y") or len(child) for child in children)


def _offsets(text: etree._Element) -> Optional[List[float]]:
    """The ``dy`` of every inline tspan in user units (None when one cannot be read)."""
    offsets = [to_user_units(child, child.get("dy")) if child.get("dy") else 0.0 for child in text]
    return None if any(offset is None for offset in offsets) else [offset or 0.0 for offset in offsets]


def _rises(text: etree._Element, offsets: List[float], text_lowered: float) -> List[Tuple[etree._Element, float]]:
    """Every inline run of a text with its rise above the text's baseline (the tspans lose the properties read)."""
    rises: List[Tuple[etree._Element, float]] = []
    down = 0.0
    for child, offset in zip(list(text), offsets, strict=True):
        down += offset
        rise = -down + raised(child) + text_lowered - _lowered(child)
        for name in ("dy", "baseline-shift", "alignment-baseline", "dominant-baseline"):
            drop_attribute(child, name)
        if (child.text or "").strip():
            rises.append((child, rise))
        if abs(down) > EPSILON and (child.tail or "").strip():
            # The characters after the tspan stay where its dy left the line (a dy is not undone at the end tag).
            after = etree.Element(tag("tspan"))
            after.text, after.tail, child.tail = child.tail, None, None
            child.addnext(after)
            rises.append((after, -down))
        elif (child.tail or "").strip():
            rises.append((text, 0.0))
    return rises


def resolve_baselines(root: etree._Element) -> BaselineStats:
    """Fold the baseline of every text into its ``y`` and turn the vertical offsets of inline tspans into rises.

    When the first characters of a text are in a raised or lowered tspan, the line is where they are and the other
    runs rise relative to it. Texts that place single glyphs (lists of positions, ``rotate``) and texts whose ``y``
    cannot be read are left to the converter.
    """
    moved = shifted = rewritten = 0
    for text in texts(root):
        y = to_user_units(text, text.get("y"), "y") if text.get("y") is not None else 0.0
        if positions_glyphs(text) or y is None:
            continue
        offsets = _offsets(text) if _flat(text) else None
        lowered = _lowered(text)
        delta = lowered - raised(text)
        rises = _rises(text, offsets, lowered) if offsets is not None else []
        if rises and not (text.text or "").strip():
            delta -= rises[0][1]
            rises = [(node, rise - rises[0][1]) for node, rise in rises]
        for node, rise in rises:
            if node is not text and abs(rise) > EPSILON:
                node.set(SHIFT, fmt_number(rise))
                shifted += 1
        if abs(delta) > EPSILON:
            text.set("y", fmt_number(y + delta))
            moved += 1
        declared = [name for name in ("alignment-baseline", "baseline-shift") if drop_attribute(text, name)]
        if (inherited(text, "dominant-baseline") or "alphabetic") != "alphabetic":
            text.set("dominant-baseline", "alphabetic")  # folded into y: the converter must not shift again
            declared.append("dominant-baseline")
        rewritten += bool(declared or rises)
    return BaselineStats(moved, shifted, rewritten)


def rise_percent(rise: float, size: float, shrink: float) -> Optional[int]:
    """``a:rPr baseline`` (thousandths of a percent) for a rise in user units of a run of the given font size.

    A renderer draws a shifted run at ``shrink`` times its nominal size, and the percentage refers to the nominal
    size, which is written larger by ``1 / shrink`` (``text_runs``).
    """
    if size <= 0:
        return None
    value = round(max(-4.0, min(4.0, rise / size * shrink)) * 100_000)
    return value or None
