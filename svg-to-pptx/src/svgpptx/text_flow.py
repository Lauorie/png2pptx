"""Rewrite the inline tspans of a text as a flat list, and its ``dx`` offsets as gaps.

svg2ooxml mishandles tspans nested in tspans and tspans with ``dx`` (formulas such as
``e<tspan dy="-8">-(<tspan font-style="italic">x</tspan>...)``): parts vanish or land elsewhere, and a ``dx``
list turns the text into one frame per glyph at made-up advances. A text whose tspans are all inline is rewritten
as plain sibling tspans carrying the same styling. A ``dx`` in front of a character becomes extra space after the
character before it (``text_spacing.GAP`` on a tspan of its own, written as character spacing after conversion);
in front of the first character it moves the whole text, as it does in a browser.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, List, Optional

from lxml import etree

from .geometry import length, tag
from .lengths import fmt_number, to_user_units
from .text_graphemes import clusters
from .text_spacing import GAP
from .text_tree import is_drawn
from .text_xml import attributes, drop_attribute

POSITIONING = ("x", "y", "dx", "dy", "rotate", "id")
_LISTS = ("x", "y", "dy")


@dataclass(frozen=True)
class Segment:
    """A stretch of characters with one styling."""

    styling: Optional[Dict[str, str]]  # attributes of the tspan to write; None for characters of the text itself
    characters: str
    dy: Optional[str] = None           # vertical shift to apply before it
    gap: float = 0.0                   # extra space after its last character, in user units


@dataclass
class _Frame:
    """One ``dx`` list in force and how many of its element's characters have been seen."""

    values: List[float]
    seen: int = 0


def _values(node: etree._Element, name: str) -> List[str]:
    return (node.get(name) or "").replace(",", " ").split()


def is_inline(text: etree._Element) -> bool:
    """True when a text holds only tspans that continue the line: none with ``x``/``y``/``rotate`` or a list of ``dy``."""
    if text.get("rotate") or any(len(_values(text, name)) > 1 for name in _LISTS):
        return False
    for node in text.iterdescendants():
        if not is_drawn(node):
            continue
        if node.tag != tag("tspan") or node.get("x") or node.get("y") or node.get("rotate") or len(_values(node, "dy")) > 1:
            return False
    return True


def _needs_rewrite(text: etree._Element) -> bool:
    spans = [node for node in text.iterdescendants() if node.tag == tag("tspan")]
    return len(_values(text, "dx")) > 1 or any(len(span) or span.get("dx") for span in spans)


class _Collector:
    """Walks a text and gathers its segments.

    ``frames`` are the ``dx`` lists in force, innermost last, each with the number of its characters already seen.
    """

    def __init__(self) -> None:
        self.segments: List[Segment] = []
        self.pending_dy: List[str] = []
        self.lead = 0.0   # dx in front of the first character

    def _take_dy(self) -> Optional[str]:
        if not self.pending_dy:
            return None
        numbers = [length(value) for value in self.pending_dy]  # plain numbers add up; anything else is passed on as written
        known = [value for value in numbers if value is not None]
        dy = f"{sum(known):g}" if len(known) == len(numbers) else self.pending_dy[-1]
        self.pending_dy.clear()
        return dy

    def _emit(self, styling: Optional[Dict[str, str]], characters: Optional[str], frames: List[_Frame]) -> None:
        """Add the characters of one slot, cut wherever a ``dx`` applies."""
        current = ""
        for character in characters or "":
            gap = next((frame.values[frame.seen] for frame in reversed(frames) if frame.seen < len(frame.values)), 0.0)
            for frame in frames:
                frame.seen += 1
            if gap:
                if current:
                    self.segments.append(Segment(styling, current, self._take_dy()))
                    current = ""
                self._attach(gap)
            current += character
        if current:
            self.segments.append(Segment(styling, current, self._take_dy()))

    def _attach(self, gap: float) -> None:
        """Put a gap after the last character collected so far (or in front of the text when there is none)."""
        if not self.segments:
            self.lead += gap
            return
        last = self.segments[-1]
        final = clusters(last.characters)[-1]  # the gap goes after the last character: its whole grapheme cluster
        if len(last.characters) > len(final):
            self.segments[-1] = replace(last, characters=last.characters[:-len(final)])
            self.segments.append(Segment(last.styling, final, None, gap))
        else:
            self.segments[-1] = replace(last, gap=last.gap + gap)

    def walk(self, node: etree._Element, styling: Optional[Dict[str, str]], frames: List[_Frame]) -> None:
        """Collect a text or tspan: its own characters, its children, and the characters after each child."""
        offsets = [to_user_units(node, value) or 0.0 for value in _values(node, "dx")]
        if offsets:
            frames = [*frames, _Frame(offsets)]
        if node.tag == tag("tspan") and node.get("dy"):
            self.pending_dy.append(str(node.get("dy")))
        self._emit(styling, node.text, frames)
        for child in node:
            if child.tag == tag("tspan"):
                inherited = {**(styling or {}), **{key: value for key, value in attributes(child).items() if key not in POSITIONING}}
                self.walk(child, inherited, frames)
            self._emit(styling, child.tail, frames)


def flatten_tspans(root: etree._Element) -> int:
    """Flatten nested and ``dx``-shifted inline tspans into plain sibling tspans. Returns texts rewritten."""
    rewritten = 0
    for text in root.iter(tag("text")):
        if not is_inline(text) or not _needs_rewrite(text):
            continue
        collector = _Collector()
        collector.walk(text, None, [])
        for child in list(text):
            text.remove(child)
        text.text = None
        previous: Optional[etree._Element] = None
        for segment in collector.segments:
            if segment.styling is None and not segment.gap and not segment.dy:
                if previous is None:
                    text.text = (text.text or "") + segment.characters
                else:
                    previous.tail = (previous.tail or "") + segment.characters
                continue
            previous = etree.SubElement(text, tag("tspan"), segment.styling or {})
            if segment.dy:
                previous.set("dy", segment.dy)
            if segment.gap:
                previous.set(GAP, fmt_number(segment.gap))
            previous.text = segment.characters
        drop_attribute(text, "dx")  # every dx is a gap now; the one in front of the first character moves the text
        if collector.lead:
            start = to_user_units(text, text.get("x")) if text.get("x") is not None else 0.0
            if start is None:
                text.set("dx", fmt_number(collector.lead))  # an x this module cannot read: leave the shift to the converter
            else:
                text.set("x", fmt_number(start + collector.lead))  # svg2ooxml scatters a text that has both dx and tspans
        rewritten += 1
    return rewritten
