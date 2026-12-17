"""Walk the characters of an SVG ``<text>`` in reading order, with the element that styles each stretch."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, List, Optional

from lxml import etree

from .geometry import tag

XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_NOT_DRAWN = ("title", "desc", "metadata")
_LIST = ("x", "y", "dx", "dy")


@dataclass(frozen=True)
class Slot:
    """One stretch of characters: ``holder.text`` or ``holder.tail``, styled by ``styled``."""

    holder: etree._Element
    name: str               # "text" or "tail"
    styled: etree._Element  # the text, tspan or textPath whose properties apply to these characters

    @property
    def characters(self) -> str:
        """The characters held here ('' when there are none)."""
        return getattr(self.holder, self.name) or ""

    def write(self, characters: Optional[str]) -> None:
        """Replace the characters held here."""
        setattr(self.holder, self.name, characters or None)


def is_drawn(node: etree._Element) -> bool:
    """False for comments, processing instructions and the descriptive children whose characters are never drawn."""
    return isinstance(node.tag, str) and node.tag not in {tag(name) for name in _NOT_DRAWN}


def _walk(node: etree._Element, found: List[Slot]) -> None:
    found.append(Slot(node, "text", node))
    for child in node:
        if is_drawn(child):
            _walk(child, found)
        found.append(Slot(child, "tail", node))


def slots(text: etree._Element) -> List[Slot]:
    """Every stretch of characters of a text in reading order (those of ``title``/``desc`` children are left out)."""
    found: List[Slot] = []
    _walk(text, found)
    return found


def texts(root: etree._Element) -> Iterator[etree._Element]:
    """Every outermost ``<text>`` of a document (a snapshot: the tree may be changed while iterating)."""
    return iter([node for node in root.iter(tag("text")) if not any(a.tag == tag("text") for a in node.iterancestors())])


def positions_glyphs(text: etree._Element) -> bool:
    """True when a text places single glyphs: a list of several ``x``/``y``/``dx``/``dy`` values, or ``rotate``.

    svg2ooxml turns such a text into one frame per glyph (or a picture), so nothing may be written between its characters.
    """
    for node in text.iter():
        if not isinstance(node.tag, str):
            continue
        if node.get("rotate") or any(len((node.get(name) or "").replace(",", " ").split()) > 1 for name in _LIST):
            return True
    return False
