"""``unicode-bidi``: the order in which a browser lays out the characters of an element.

DrawingML has no property that forces the direction of a run: ``a:pPr rtl`` is the direction of the paragraph and
nothing in ``a:rPr`` overrides the bidirectional algorithm. Unicode has: the explicit formatting characters of
UAX #9, which every application that implements the algorithm obeys and which CSS defines ``unicode-bidi`` by.
So the property is written the way plain text writes it, around the characters of the element:

==================  =========================  ==========================
``unicode-bidi``    ``direction: ltr``         ``direction: rtl``
==================  =========================  ==========================
``bidi-override``   LRO U+202D ... PDF U+202C  RLO U+202E ... PDF U+202C
``isolate-override``  the same as ``bidi-override`` (see below)
``embed``           LRE U+202A ... PDF         RLE U+202B ... PDF
``isolate``         LRI U+2066 ... PDI U+2069  RLI U+2067 ... PDI U+2069
==================  =========================  ==========================

The stored text stays in logical order ("ABC def" reads "ABC def" in the outline and to a screen reader, and is
drawn "fed CBA" as in Chromium); the formatting characters are invisible and are deleted like any character.

* ``isolate-override`` is written as an override without the isolate: Chromium lays both out alike in every probe
  (``tests/features/chromium_fix1_probes.py``), and an override inside an isolate needs two more characters that
  older layout engines do not know.
* On the ``<text>`` element itself ``embed`` and ``isolate`` say nothing new (its ``direction`` is the direction of
  the paragraph); ``plaintext`` takes the direction of the paragraph from the first strong character instead
  (``text_encode.paragraph_plan``), and does nothing on a tspan (Chromium).
* A text whose glyphs are placed one by one (lists of ``x`` / ``y`` / ``dx`` / ``dy``, ``rotate``, a path) is cut
  into frames in logical order before this step; an override there is not interpreted: detector
  ``text.bidi-override``.
"""
from __future__ import annotations

import logging
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from lxml import etree

from .geometry import tag
from .text_fonts import inherited
from .text_xml import drop_attribute

logger = logging.getLogger(__name__)

UNICODE_BIDI = "unicode-bidi"
PDF, PDI = "\u202c", "\u2069"
# (unicode-bidi, right to left) -> the character that opens the stretch and the one that closes it
CONTROLS: Mapping[Tuple[str, bool], Tuple[str, str]] = MappingProxyType({
    ("bidi-override", False): ("\u202d", PDF), ("bidi-override", True): ("\u202e", PDF),
    ("isolate-override", False): ("\u202d", PDF), ("isolate-override", True): ("\u202e", PDF),
    ("embed", False): ("\u202a", PDF), ("embed", True): ("\u202b", PDF),
    ("isolate", False): ("\u2066", PDI), ("isolate", True): ("\u2067", PDI),
})
OVERRIDES = ("bidi-override", "isolate-override")
_STRONG_RTL = ("R", "AL")
_STRONG = ("L",) + _STRONG_RTL
_INLINE = (tag("tspan"), tag("a"))
_TEXT = tag("text")


def bidi_mode(node: etree._Element) -> str:
    """The ``unicode-bidi`` an element declares itself (the property is not inherited), lower case; ``normal`` by default."""
    return (node.get(UNICODE_BIDI) or "normal").strip().lower()


def right_to_left(node: etree._Element) -> bool:
    """True when the ``direction`` in force on an element is ``rtl``."""
    return (inherited(node, "direction") or "ltr").strip().lower() == "rtl"


def first_strong_is_rtl(characters: str) -> Optional[bool]:
    """The direction of the first character with a strong direction; None when there is none (UAX #9 rules P2 and P3)."""
    import unicodedata  # noqa: PLC0415 - only texts with unicode-bidi: plaintext get here

    for character in characters:
        kind = unicodedata.bidirectional(character)
        if kind in _STRONG:
            return kind in _STRONG_RTL
    return None


def _wrap(node: etree._Element, opening: str, closing: str) -> None:
    """Put the two characters around everything an element holds."""
    node.text = opening + (node.text or "")
    children = [child for child in node if isinstance(child.tag, str)]
    if children:
        children[-1].tail = (children[-1].tail or "") + closing
    else:
        node.text += closing


def write_bidi_controls(root: etree._Element) -> int:
    """Write ``unicode-bidi`` as Unicode formatting characters and remove the property.

    Runs after every step that cuts a text into several (so a pair of characters is never torn apart), and before
    the marks are written. Returns the number of elements whose characters were wrapped.
    """
    wrapped = 0
    for text in root.iter(_TEXT):
        for node in text.iter(_TEXT, *_INLINE):
            mode = bidi_mode(node)
            controls = CONTROLS.get((mode, right_to_left(node)))
            holds = any(part.strip() for part in node.itertext())
            if controls is not None and holds and (node is not text or mode in OVERRIDES):
                _wrap(node, *controls)
                wrapped += 1
            if node is not text or mode != "plaintext":
                drop_attribute(node, UNICODE_BIDI)  # svg2ooxml drops a text that carries it; plaintext is read by the paragraph plan
    if wrapped:
        logger.debug("unicode-bidi: %d elements wrapped in formatting characters", wrapped)
    return wrapped


def overrides_placed_glyphs(root: etree._Element, mode_of: object = None) -> bool:
    """True when an override applies inside a text whose glyphs are placed one by one or on a path (detector ``text.bidi-override``).

    Args:
        root: The parsed SVG.
        mode_of: ``(element) -> unicode-bidi value or None``; by default the attribute.
    """
    read = mode_of if callable(mode_of) else (lambda node: node.get(UNICODE_BIDI))
    for text in root.iter(_TEXT):
        nodes = [node for node in text.iter() if isinstance(node.tag, str)]
        if not any((read(node) or "").strip().lower() in OVERRIDES for node in nodes):
            continue
        placed = any(len((node.get(name) or "").replace(",", " ").split()) > 1 for node in nodes for name in ("x", "y", "dx", "dy"))
        if placed or any(node.get("rotate") for node in nodes) or any(etree.QName(node).localname == "textPath" for node in nodes):
            return True
    return False
