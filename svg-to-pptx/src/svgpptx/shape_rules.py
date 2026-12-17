"""Which shapes a browser draws, and with what geometry: the rules svg2ooxml gets wrong, applied to the SVG tree.

Every rule below was checked against Chromium (the reference renderer); where it differs from the SVG text that is said.

* ``rect`` with a width or height that is missing, invalid, zero or negative is not rendered (SVG 1.1 section 9.2: a
  negative value is an error, zero disables rendering). ``circle`` with a missing, invalid, zero or negative ``r`` too.
* ``rx``/``ry`` (rect corners, ellipse radii): missing or negative is ``auto`` (SVG 2: it takes the other radius; both
  auto gives 0), an invalid string (including the word ``auto`` written as an attribute) is 0. A zero radius disables
  the rounding of a rect, and an ellipse with a zero radius is not rendered.
* ``polyline``/``polygon`` whose ``points`` contain anything but numbers draw nothing (SVG 2 would draw up to the
  error; Chromium discards the list).
* ``path`` data is read up to the first error, see ``path_data``.
* ``em``/``rem`` lengths use the element's font size and a ``%`` radius the viewport's normalised diagonal.
Elements that are not rendered are removed; a clip path left without geometry hides what it clips.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Optional, Set, Tuple

from lxml import etree

from .geometry import remove_element, tag
from .lengths import fmt_number, needs_resolving, parse_length, to_user_units
from .path_data import normalise_path_data, points_list

logger = logging.getLogger(__name__)

URL = re.compile(r"url\(\s*['\"]?#([^'\")\s]+)")
DRAWING = ("rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "use", "image")
State = Tuple[str, Optional[float]]  # ("ok", value) | ("missing"|"invalid"|"unresolved", None)


@dataclass(frozen=True)
class ShapeStats:
    """What ``apply_shape_rules`` did."""

    removed: int = 0       # shapes (and elements clipped by an emptied clip path) that are not rendered, taken out
    truncated: int = 0     # paths cut at an error in their data
    rewritten: int = 0     # attributes changed
    invalid: int = 0       # of the removed shapes, those dropped for an INVALID value (bad token, negative size), not a valid zero size


class _Pass:
    """One run over a document; collects the counts and the clip paths that lost children."""

    def __init__(self) -> None:
        self.removed = self.truncated = self.rewritten = self.invalid = 0
        self.clips: Set[etree._Element] = set()

    def remove(self, node: etree._Element, invalid: bool = False) -> None:
        self.invalid += invalid
        self.clips.update(a for a in node.iterancestors(tag("clipPath")))
        remove_element(node)
        self.removed += 1

    def set(self, node: etree._Element, name: str, value: Optional[float]) -> None:
        if value is None:
            node.attrib.pop(name, None)
        else:
            node.set(name, fmt_number(value))
        self.rewritten += 1


def _read(node: etree._Element, name: str, axis: str) -> State:
    """An attribute length in user units, or why it has none."""
    text = node.get(name)
    if text is None:
        return ("missing", None)
    if "(" in text:
        return ("unresolved", None)
    if parse_length(text) is None:
        return ("invalid", None)
    value = to_user_units(node, text, axis)
    return ("ok", value) if value is not None else ("unresolved", None)


def _plain(text: Optional[str]) -> bool:
    """True for a missing attribute or a non-negative number in px, which svg2ooxml reads as a browser does."""
    parsed = parse_length(text) if text is not None else (0.0, "")
    return parsed is not None and parsed[1] in ("", "px") and parsed[0] >= 0


def _fix_lengths(node: etree._Element, names: Tuple[Tuple[str, str], ...], run: _Pass) -> None:
    """Write font-relative lengths as user units."""
    for name, axis in names:
        text = node.get(name)
        if needs_resolving(text):
            value = to_user_units(node, text, axis)
            if value is not None:
                run.set(node, name, value)


def _bad(node: etree._Element, names: Tuple[Tuple[str, str], ...], negative: bool = True) -> bool:
    """True when a length is invalid (unparsable, or negative where a negative size is an error)."""
    for name, axis in names:
        state, value = _read(node, name, axis)
        if state == "invalid" or (negative and state == "ok" and value is not None and value < 0):
            return True
    return False


def _size(node: etree._Element, names: Tuple[Tuple[str, str], ...]) -> Optional[bool]:
    """True when every named size is positive, False when one is not (not rendered), None when it cannot be told."""
    for name, axis in names:
        state, value = _read(node, name, axis)
        if state == "unresolved":
            return None
        if state in ("missing", "invalid") or value is None or value <= 0:
            return False
    return True


def _radius(node: etree._Element, name: str, axis: str) -> Tuple[Optional[float], bool, bool]:
    """(value or None for auto, irregular, unresolved) of an ``rx``/``ry`` attribute."""
    state, value = _read(node, name, axis)
    if state == "unresolved":
        return None, False, True
    if state == "missing":
        return None, False, False
    if state == "invalid":
        return 0.0, True, False
    return (None if value is not None and value < 0 else value), not _plain(node.get(name)), False


def _radii(node: etree._Element) -> Optional[Tuple[float, float, bool, bool]]:
    """(rx, ry, irregular, any radius given) with ``auto`` resolved; None when a radius cannot be resolved."""
    (rx, odd_x, bad_x), (ry, odd_y, bad_y) = _radius(node, "rx", "x"), _radius(node, "ry", "y")
    if bad_x or bad_y:
        return None
    given = node.get("rx") is not None or node.get("ry") is not None
    rx_final = rx if rx is not None else (ry if ry is not None else 0.0)
    ry_final = ry if ry is not None else (rx if rx is not None else 0.0)
    return rx_final, ry_final, odd_x or odd_y or (rx_final == 0) != (ry_final == 0), given


def corner_radii(node: etree._Element, width: float, height: float) -> Optional[Tuple[float, float]]:
    """The corner radii a rect is drawn with (clamped to half its sides), or None when its corners are square."""
    radii = _radii(node)
    if radii is None:
        return None
    rx, ry = min(radii[0], width / 2), min(radii[1], height / 2)
    return (rx, ry) if rx > 0 and ry > 0 else None


def _rect(node: etree._Element, run: _Pass) -> None:
    drawn = _size(node, (("width", "x"), ("height", "y")))
    if drawn is False:
        run.remove(node, _bad(node, (("width", "x"), ("height", "y"))))
        return
    _fix_lengths(node, (("x", "x"), ("y", "y"), ("width", "x"), ("height", "y")), run)
    radii = _radii(node)
    if radii is None or not radii[3] or not radii[2]:
        return
    rx, ry = radii[0], radii[1]
    if rx == 0 or ry == 0:
        run.set(node, "rx", None)
        run.set(node, "ry", None)
    else:
        run.set(node, "rx", rx)
        run.set(node, "ry", ry)


def _circle(node: etree._Element, run: _Pass) -> None:
    state, value = _read(node, "r", "xy")
    if state in ("missing", "invalid") or (state == "ok" and (value is None or value <= 0)):
        run.remove(node, _bad(node, (("r", "xy"),)))
        return
    _fix_lengths(node, (("cx", "x"), ("cy", "y")), run)
    parsed = parse_length(node.get("r"))
    if value is not None and parsed is not None and parsed[1] in ("em", "rem", "%"):
        run.set(node, "r", value)


def _ellipse(node: etree._Element, run: _Pass) -> None:
    radii = _radii(node)
    if radii is None:
        return
    rx, ry, irregular, _ = radii
    if rx <= 0 or ry <= 0:
        run.remove(node, _bad(node, (("rx", "x"), ("ry", "y")), negative=False))
        return
    _fix_lengths(node, (("cx", "x"), ("cy", "y")), run)
    if irregular or node.get("rx") is None or node.get("ry") is None:
        run.set(node, "rx", rx)
        run.set(node, "ry", ry)


def _line(node: etree._Element, run: _Pass) -> None:
    _fix_lengths(node, (("x1", "x"), ("x2", "x"), ("y1", "y"), ("y2", "y")), run)


def _placed(node: etree._Element, run: _Pass) -> None:
    """``image`` and ``use``: font-relative position and size become user units."""
    _fix_lengths(node, (("x", "x"), ("y", "y"), ("width", "x"), ("height", "y")), run)


def _points(node: etree._Element, run: _Pass) -> None:
    if node.get("points") is not None and points_list(node.get("points") or "") is None:
        run.remove(node, invalid=True)


def _path(node: etree._Element, run: _Pass) -> None:
    fix = normalise_path_data(node.get("d") or "")
    if fix is None:
        return
    node.set("d", "" if fix.empty else fix.data)
    if fix.empty:
        run.clips.update(node.iterancestors(tag("clipPath")))
    run.rewritten += 1
    run.truncated += fix.truncated
    logger.debug("path data rewritten: truncated=%s arcs_dropped=%d", fix.truncated, fix.arcs_dropped)


def _draws(element: etree._Element) -> bool:
    """True when an element can put something into a clip region."""
    name = etree.QName(element).localname if isinstance(element.tag, str) else ""
    if name == "path":
        return bool((element.get("d") or "").strip())
    return name in DRAWING


def _drop_emptied_clips(root: etree._Element, run: _Pass) -> None:
    """An element clipped by a clip path with no geometry left shows nothing (a browser clips everything)."""
    emptied = {clip.get("id") for clip in run.clips if clip.get("id") and not any(_draws(e) for e in clip.iterdescendants())}
    if not emptied:
        return
    for node in list(root.iter()):
        match = URL.search(node.get("clip-path") or "") if isinstance(node.tag, str) else None
        if match and match.group(1) in emptied and node.getparent() is not None:
            run.remove(node)


def apply_shape_rules(root: etree._Element) -> ShapeStats:
    """Apply the rules to every shape of a document, definitions included."""
    run = _Pass()
    handlers = {tag("rect"): _rect, tag("circle"): _circle, tag("ellipse"): _ellipse, tag("polyline"): _points,
                tag("polygon"): _points, tag("path"): _path, tag("line"): _line,
                tag("image"): _placed, tag("use"): _placed}
    for node in list(root.iter(*handlers)):
        if node.getparent() is not None:
            handlers[node.tag](node, run)
    _drop_emptied_clips(root, run)
    return ShapeStats(run.removed, run.truncated, run.rewritten, run.invalid)
