"""Texts drawn through ``<use>``.

svg2ooxml instantiates a ``<use>`` itself, but for text it drops the ``x``/``y`` of the use, and a group that holds
a text comes out without the text. A ``<use x y transform>`` is by definition a group with ``transform`` followed by
``translate(x, y)`` around a copy of its target, so that group is written here for every use whose target is a text
or holds one; the converter then sees ordinary texts. Everything else stays a ``<use>``.

A ``<symbol>`` is a viewport of its own: the ``width``/``height`` of the use (else the symbol's, else 100 %) give its
size, the symbol's ``x``/``y`` move it, and its ``viewBox`` is fitted into it as ``preserveAspectRatio`` says
(``symbol_matrix``; every form agrees with Chromium, ``tests/features/chromium_fix1_probes.py``). Unless the symbol
says ``overflow: visible`` a browser clips at the viewport: a text that starts outside it is not drawn and is removed.

The copies are bounded (``Limits.max_inlined_elements``): a chain of a thousand groups that each use the one before
is a megabyte of copies from a 40 KB file. What is over the bound stays a ``<use>`` and is judged as one.
"""
from __future__ import annotations

import copy
import logging
import re
from typing import Dict, Optional, Tuple

from lxml import etree

from .geometry import XLINK_HREF, tag
from .lengths import fmt_number, parse_length, to_user_units
from .limits import DEFAULT_LIMITS, Limits
from .text_xml import drop_attribute

logger = logging.getLogger(__name__)
MAX_ROUNDS = 8       # a use may point at a group whose own uses point at texts
MAX_COPIES = 2_000   # texts instantiated per document: beyond this the uses are left to the converter
_NOT_COPIED = ("href", XLINK_HREF, "x", "y", "width", "height", "transform", "id")
_CONTAINERS = ("g", "symbol", "a", "switch")
_VIEWPORT = ("viewBox", "preserveAspectRatio", "x", "y", "width", "height", "overflow")
_ALIGN = re.compile(r"^x(Min|Mid|Max)Y(Min|Mid|Max)$")
_SHARE = {"Min": 0.0, "Mid": 0.5, "Max": 1.0}
Viewport = Tuple[float, float, float, float, float, float]  # scale x, scale y, shift x, shift y, width, height


def _target(use: etree._Element, targets: Dict[str, etree._Element]) -> Optional[etree._Element]:
    reference = (use.get("href") or use.get(XLINK_HREF) or "").strip()
    return targets.get(reference[1:]) if reference.startswith("#") else None


def _instantiable(target: etree._Element) -> bool:
    """True for a text, or a container that holds one (or a use that may lead to one)."""
    if target.tag == tag("text"):
        return True
    if target.tag not in {tag(name) for name in _CONTAINERS}:
        return False
    return next(target.iter(tag("text")), None) is not None or next(target.iter(tag("use")), None) is not None


def _size(use: etree._Element, symbol: etree._Element, name: str) -> Optional[float]:
    """Width or height of the viewport a use gives a symbol: the use's, else the symbol's, else all of the outer viewport."""
    axis = "x" if name == "width" else "y"
    for holder in (use, symbol):
        value = (holder.get(name) or "").strip()
        if value and value.lower() != "auto":
            size = to_user_units(use, value, axis)
            if size is not None and size > 0:
                return size
    return to_user_units(use, "100%", axis)


def _view_box(symbol: etree._Element) -> Optional[Tuple[float, float, float, float]]:
    try:
        numbers = [float(part) for part in re.split(r"[\s,]+", (symbol.get("viewBox") or "").strip()) if part]
    except ValueError:
        return None
    if len(numbers) != 4 or numbers[2] <= 0 or numbers[3] <= 0 or not all(abs(number) < 1e12 for number in numbers):
        return None
    return numbers[0], numbers[1], numbers[2], numbers[3]


def symbol_matrix(use: etree._Element, symbol: etree._Element) -> Optional[Viewport]:
    """How a symbol's coordinates map into the coordinates of the use that draws it, and the size of its viewport.

    Returns None when the viewport's size cannot be read (a percentage without an outer viewport).
    """
    width, height = _size(use, symbol, "width"), _size(use, symbol, "height")
    if width is None or height is None:
        return None
    offset = [to_user_units(symbol, symbol.get(name), name) or 0.0 if symbol.get(name) else 0.0 for name in ("x", "y")]
    box = _view_box(symbol)
    if box is None:
        return 1.0, 1.0, offset[0], offset[1], width, height
    scale_x, scale_y = width / box[2], height / box[3]
    words = (symbol.get("preserveAspectRatio") or "xMidYMid meet").split()
    words = words[1:] if words and words[0] == "defer" else words
    align = _ALIGN.match(words[0]) if words else None
    shift_x = shift_y = 0.0
    if not (words and words[0] == "none"):
        slice_ = len(words) > 1 and words[1] == "slice"
        scale_x = scale_y = max(scale_x, scale_y) if slice_ else min(scale_x, scale_y)
        share = (_SHARE[align.group(1)], _SHARE[align.group(2)]) if align else (0.5, 0.5)
        shift_x, shift_y = (width - box[2] * scale_x) * share[0], (height - box[3] * scale_y) * share[1]
    return scale_x, scale_y, offset[0] + shift_x - box[0] * scale_x, offset[1] + shift_y - box[1] * scale_y, width, height


def _drop_clipped(clone: etree._Element, port: Viewport, origin: Tuple[float, float]) -> int:
    """Remove the texts of a symbol that start outside its viewport (a browser clips them away). Returns texts removed."""
    scale_x, scale_y, shift_x, shift_y, width, height = port
    removed = 0
    for text in list(clone.iter(tag("text"))):
        parent = text.getparent()
        placed = [parse_length((text.get(name) or "0").replace(",", " ").split()[0]) if (text.get(name) or "0").strip() else None for name in ("x", "y")]
        plain = all(node.get("transform") is None for node in [text, *text.iterancestors()] if node is not clone and clone in [node, *node.iterancestors()])
        known = [value for value in placed if value is not None and value[1] in ("", "px")]
        if parent is None or not plain or len(known) != len(placed):
            continue  # under a transform of its own or in a unit this step does not resolve: kept
        x, y = known[0][0] * scale_x + shift_x - origin[0], known[1][0] * scale_y + shift_y - origin[1]
        size = 16.0 * max(scale_x, scale_y)
        if x > width or y - size > height or y < 0 or (x < 0 and (text.get("text-anchor") or "start") == "start" and x < -width):
            parent.remove(text)
            removed += 1
    return removed


def symbol_instance(use: etree._Element, target: etree._Element) -> Optional[etree._Element]:
    """The group a use stands for, or None when its offset cannot be read."""
    x = to_user_units(use, use.get("x"), "x") if use.get("x") is not None else 0.0
    y = to_user_units(use, use.get("y"), "y") if use.get("y") is not None else 0.0
    if x is None or y is None:
        return None
    port = symbol_matrix(use, target) if target.tag == tag("symbol") else None
    if target.tag == tag("symbol") and port is None:
        return None
    group = etree.Element(tag("g"))
    for key, value in use.attrib.items():
        if key not in _NOT_COPIED:
            group.set(key, value)
    transform = ((use.get("transform") or "") + (f" translate({fmt_number(x)}, {fmt_number(y)})" if x or y else "")).strip()
    if transform:
        group.set("transform", transform)
    clone = copy.deepcopy(target)
    clone.tail = None
    if port is not None:
        clone.tag = tag("g")
        hidden = (clone.get("overflow") or "hidden").strip().lower() not in ("visible", "auto")
        own = (to_user_units(target, target.get("x"), "x") or 0.0 if target.get("x") else 0.0,
               to_user_units(target, target.get("y"), "y") or 0.0 if target.get("y") else 0.0)
        for name in _VIEWPORT:
            drop_attribute(clone, name)
        if port[:4] != (1.0, 1.0, 0.0, 0.0):
            mapping = f"translate({fmt_number(port[2])}, {fmt_number(port[3])}) scale({fmt_number(port[0])}, {fmt_number(port[1])})"
            clone.set("transform", f"{mapping} {clone.get('transform')}" if clone.get("transform") else mapping)
        if hidden:
            _drop_clipped(clone, port, own)
    for node in clone.iter():
        drop_attribute(node, "id")  # the copy must not duplicate ids
    group.append(clone)
    group.tail = use.tail
    return group


def inline_text_uses(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> int:
    """Replace every ``<use>`` of a text, or of a group that holds text, by a group around a copy of the target.

    Returns:
        The number of uses replaced.
    """
    replaced = copied = 0
    for _ in range(MAX_ROUNDS):
        targets = {str(node.get("id")): node for node in root.iter() if isinstance(node.tag, str) and node.get("id")}
        changed = 0
        for use in list(root.iter(tag("use"))):
            target, parent = _target(use, targets), use.getparent()
            if target is None or parent is None or not _instantiable(target):
                continue
            if target is use or any(ancestor is target for ancestor in use.iterancestors()):
                continue  # a use inside its own target would never end
            if target.tag != tag("text") and next(target.iter(tag("text")), None) is None and not any(
                    (inner := _target(nested, targets)) is not None and _instantiable(inner) for nested in target.iter(tag("use"))):
                continue
            if replaced + changed >= MAX_COPIES:
                logger.warning("more than %d texts drawn through <use>: the rest is left to the converter", MAX_COPIES)
                return replaced + changed + _drop_symbol_texts(root)
            copied += sum(1 for _ in target.iter())
            if copied > limits.max_inlined_elements:
                logger.warning("texts drawn through <use> need more than %d copied elements: the rest is left to the converter",
                               limits.max_inlined_elements)
                return replaced + changed + _drop_symbol_texts(root)
            group = symbol_instance(use, target)
            if group is None:
                continue
            parent.replace(use, group)
            changed += 1
        replaced += changed
        if not changed:
            break
    return replaced + _drop_symbol_texts(root)


def _drop_symbol_texts(root: etree._Element) -> int:
    """Remove the texts left inside ``<symbol>`` elements: a symbol is drawn through a use only (svg2ooxml draws its text in place)."""
    removed = 0
    for symbol in root.iter(tag("symbol")):
        for text in list(symbol.iter(tag("text"))):
            parent = text.getparent()
            if parent is not None:
                parent.remove(text)
                removed += 1
    return removed
