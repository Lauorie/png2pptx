"""Styling of SVG texts that svg2ooxml misreads, resolved to what it understands before conversion.

Everything is rewritten as Chromium computes it (``tests/features/chromium_text_probes.py``):

* ``display: none`` texts and tspans are removed; a text of which nothing is visible is removed too, a hidden tspan
  inside a visible text keeps its room (``HIDDEN``, written as an unfilled run);
* ``font-size`` is written in px on every text (16 px when nothing sets it) and on every tspan that sets one:
  keywords, ``em``, ``%``, ``larger`` / ``smaller`` and absolute units; invalid values inherit;
* ``font-style: oblique <angle>`` is italic;
* ``fill`` / ``stroke``: ``currentColor`` is the inherited ``color``; a colour with an alpha channel becomes the
  opaque colour and an opacity; ``transparent`` is ``none``;
* ``text-transform: uppercase`` and small capitals are run properties (``a:rPr cap="all"`` / ``"small"``): the stored
  characters stay as written; ``lowercase`` and ``capitalize`` have no DrawingML counterpart and rewrite them;
* decorations are painted on everything inside the element that declares them, also inside a group: the lines that
  apply to each element are written as ``DECORATION`` for the run plans.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import tinycss2.color4
from lxml import etree

from .css_font import DECORATION_COLOUR, DECORATION_STYLE, TEXT_TRANSFORM
from .geometry import tag
from .lengths import fmt_number, font_size_px
from .text_fonts import inherited
from .text_paint import rgb, unit_interval
from .text_tree import slots, texts
from .text_xml import drop_attribute

logger = logging.getLogger(__name__)
HIDDEN = "data-s2p-hidden"          # "1": the characters are laid out but not painted; "0": painted inside a hidden parent
CAPS = "data-s2p-caps"                # "all": drawn in capitals; "small": in small capitals; "none": neither, inside a text that is
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
DECORATION = "data-s2p-decoration"  # the lines painted on an element: "underline", "line-through", both, or "none"
_LINES = ("underline", "line-through", "overline")
_LINE_STYLES = ("solid", "double", "dotted", "dashed", "wavy")
_SMALL_CAPS = ("small-caps", "all-small-caps", "petite-caps", "all-petite-caps")
_INLINE = ("tspan", "a", "textPath", "tref", "altGlyph")


@dataclass(frozen=True)
class StyleStats:
    """What ``normalise_text_styles`` changed."""

    removed: int = 0     # texts and tspans that are not displayed
    rewritten: int = 0   # attributes written in the form the converter reads
    transformed: int = 0  # stretches of characters whose case was changed


def _displayed(node: etree._Element) -> bool:
    return (node.get("display") or "").strip().lower() != "none"


def _visible(node: etree._Element) -> bool:
    return (inherited(node, "visibility") or "visible").strip().lower() not in ("hidden", "collapse")


def _drop(node: etree._Element) -> None:
    """Remove an element, keeping the characters after it."""
    parent = node.getparent()
    if parent is None:
        return
    previous = node.getprevious()
    if node.tail:
        if previous is not None:
            previous.tail = (previous.tail or "") + node.tail
        else:
            parent.text = (parent.text or "") + node.tail
    parent.remove(node)


def _colour(value: str) -> Optional[Tuple[int, int, int, float]]:
    """An sRGB colour as 0-255 channels and alpha; None for ``currentColor``, other colour spaces and anything unreadable."""
    parsed = tinycss2.color4.parse_color(value)
    if parsed is None or parsed == "currentcolor" or parsed.space not in ("srgb", "hsl", "hwb"):
        return None
    red, green, blue = (round(max(0.0, min(1.0, channel)) * 255) for channel in parsed.to("srgb").coordinates)
    return red, green, blue, 1.0 if parsed.alpha is None else float(parsed.alpha)


def _is_current(value: Optional[str]) -> bool:
    return (value or "").strip().lower() == "currentcolor"


def _paint(node: etree._Element, name: str, is_text: bool) -> int:
    """Write ``fill`` or ``stroke`` of one element without ``currentColor`` and without an alpha channel.

    ``currentColor`` is inherited as the keyword: an element that sets ``color`` under a ``currentColor`` paint is
    painted in its own colour.
    """
    value = (node.get(name) or "").strip()
    if not value and (is_text or node.get("color") is not None) and _is_current(inherited(node, name)):
        value = "currentColor"
    if not value or value.lower() in ("none", "inherit") or value.lower().startswith("url("):
        return 0
    if value.lower() == "transparent":
        node.set(name, "none")
        return 1
    colour = _colour(inherited(node, "color") or "black") or (0, 0, 0, 1.0) if _is_current(value) else _colour(value)
    if colour is None or (colour[3] >= 1.0 and not _is_current(value)):
        return 0  # an opaque colour (or nothing this module can read): as written
    red, green, blue, alpha = colour
    node.set(name, f"#{red:02x}{green:02x}{blue:02x}")
    if alpha < 1.0:
        try:
            own = float(node.get(f"{name}-opacity") or 1.0)
        except ValueError:
            own = 1.0
        node.set(f"{name}-opacity", fmt_number(max(0.0, min(1.0, own)) * alpha))
    return 1


_DOTTED_I = ("tr", "az")  # languages whose i keeps its dot in capitals and whose I has none in small letters


def _lower(characters: str, language: str) -> str:
    if language in _DOTTED_I:
        characters = characters.replace("I\u0307", "i").replace("\u0130", "i").replace("I", "\u0131")
    return characters.lower()


def _upper_initial(character: str, language: str) -> str:
    return "\u0130" if character == "i" and language in _DOTTED_I else character.upper()


def _language_of(node: etree._Element) -> str:
    """The primary language subtag in force on an element, lower case ('' when none is declared)."""
    for holder in (node, *node.iterancestors()):
        value = (holder.get(XML_LANG) or holder.get("lang") or "") if isinstance(holder.tag, str) else ""
        if value.strip():
            return value.strip().split("-")[0].lower()
    return ""


def _transform_characters(text: etree._Element) -> int:
    """Apply ``text-transform: lowercase | capitalize`` to the characters of a text.

    DrawingML has no lower-case or capitalise property, so these two rewrite the stored characters (by the rules of
    the element's language for the dotted and dotless i of Turkish and Azerbaijani). ``uppercase`` and small
    capitals do not: they are run properties (``CAPS``) and the characters stay as the author wrote them. The one
    exception is ``font-variant: all-small-caps``: ``cap="small"`` draws capitals at full height, so its capitals
    are stored as small letters.
    """
    changed, starts_word = 0, True
    for slot in slots(text):
        characters = slot.characters
        if not characters:
            continue
        mode = (inherited(slot.styled, TEXT_TRANSFORM) or "none").lower()
        language = _language_of(slot.styled)
        written = characters
        if mode == "lowercase":
            written = _lower(characters, language)
        if mode == "capitalize":
            out: List[str] = []
            for character in characters:
                if character.isalnum() or character in "_'\u2019":
                    out.append(_upper_initial(character, language) if starts_word and character.isalpha() else character)
                    starts_word = False
                else:
                    out.append(character)
                    starts_word = True
            written = "".join(out)
        else:
            starts_word = not (characters[-1].isalnum() or characters[-1] in "_'\u2019")
        if _all_small(slot.styled):
            written = _lower(written, language)  # DrawingML's small capitals leave capitals tall: every letter small needs small letters
        if written != characters:
            slot.write(written)
            changed += 1
    return changed


def _all_small(node: etree._Element) -> bool:
    values = (inherited(node, "font-variant") or "").lower().split()
    return any(value in ("all-small-caps", "all-petite-caps") for value in values)


def _decoration(node: etree._Element) -> Dict[str, str]:
    """The decoration an element declares itself: its lines, and the style and colour of the line when given."""
    tokens = (node.get("text-decoration") or "").replace(",", " ").split()
    lines = [token.lower() for token in tokens if token.lower() in _LINES]
    found: Dict[str, str] = {"lines": " ".join(lines)} if lines else {}
    if not lines:
        return found
    style = next((token.lower() for token in tokens if token.lower() in _LINE_STYLES), (node.get(DECORATION_STYLE) or "").lower())
    if style in _LINE_STYLES and style != "solid":
        found["style"] = style
    # The lines are painted with the fill of the element that declares them (text-decoration-color does nothing on SVG text).
    paint = rgb(inherited(node, "fill") if inherited(node, "fill") is not None else "black")
    if paint is not None:
        found["colour"] = paint[0]
        found["alpha"] = fmt_number(round(paint[1] * unit_interval(inherited(node, "fill-opacity")), 4))
    return found


def _decorate(text: etree._Element) -> int:
    """Write on the text and its tspans the decoration lines painted on them (declared there or further out)."""
    outer: Dict[str, str] = {}
    for ancestor in reversed(list(text.iterancestors())):
        outer = _merged(outer, _decoration(ancestor))
    written = 0
    stack: List[Tuple[etree._Element, Dict[str, str]]] = [(text, outer)]
    any_declared = bool(outer) or any(node.get("text-decoration") for node in text.iter() if isinstance(node.tag, str))
    while stack:
        node, above = stack.pop()
        painted = _merged(above, _decoration(node))
        drop_attribute(node, "text-decoration")
        for name in (DECORATION_STYLE, DECORATION_COLOUR):
            drop_attribute(node, name)
        if any_declared:
            node.set(DECORATION, ";".join(f"{key}={value}" for key, value in sorted(painted.items())) or "none")
            written += 1
        stack.extend((child, painted) for child in node if isinstance(child.tag, str))
    return written


def _merged(above: Dict[str, str], own: Dict[str, str]) -> Dict[str, str]:
    if not own:
        return above
    lines = sorted(set(above.get("lines", "").split()) | set(own["lines"].split()))
    # every line an element is crossed by is painted with the fill of the nearest element that declares a decoration
    return {**above, **own, "lines": " ".join(lines)}


def _normalise(text: etree._Element) -> int:
    """Rewrite the properties of one displayed text and its inline elements. Returns attributes written."""
    written = 0
    for node in text.iter():
        if not isinstance(node.tag, str):
            continue
        if node is text or node.get("font-size") is not None:
            size = fmt_number(round(font_size_px(node), 4))
            written += node.get("font-size") != size
            node.set("font-size", size)
        style = (node.get("font-style") or "").strip().lower()
        if style.startswith("oblique") and style != "oblique":
            angle = style[len("oblique"):].strip()
            node.set("font-style", "normal" if angle.lstrip("-+").startswith("0") and not angle.strip("-+0.degra ") else "italic")
            written += 1
        if node is text or node.get("font-variant") is not None or node.get(TEXT_TRANSFORM) is not None:
            # svg2ooxml spaces out a text with font-variant: the capitals travel in the run plans instead
            small = any(value in _SMALL_CAPS for value in (inherited(node, "font-variant") or "").strip().lower().split())
            upper = (inherited(node, TEXT_TRANSFORM) or "").strip().lower() == "uppercase"
            if node.get("font-variant") is not None or node.get(TEXT_TRANSFORM) is not None or small or upper:
                node.set(CAPS, "small" if _all_small(node) else "all" if upper else "small" if small else "none")
                if node.get("font-variant") is not None or small:
                    node.set("font-variant", "normal")
                written += 1
        written += _paint(node, "fill", node is text) + _paint(node, "stroke", node is text)
        if node.get("visibility") is not None or node is text:
            hidden = not _visible(node)
            if hidden or node is not text:
                node.set(HIDDEN, "1" if hidden else "0")
    return written


def normalise_text_styles(root: etree._Element) -> StyleStats:
    """Resolve the styling of every text to the form the converter reads (see the module description)."""
    removed = rewritten = transformed = 0
    inline = {tag(name) for name in _INLINE}
    for text in list(texts(root)):
        if not _displayed(text) or any(not _displayed(ancestor) for ancestor in text.iterancestors()):
            _drop(text)
            removed += 1
            continue
        for node in [node for node in text.iter() if node is not text and isinstance(node.tag, str)]:
            gone = not _displayed(node) or (node.tag in inline and node.get("font-size") is not None and font_size_px(node) <= 0)
            if gone and node.getparent() is not None:
                _drop(node)
                removed += 1
        unseen = font_size_px(text) <= 0 or not any(_visible(slot.styled) for slot in slots(text) if slot.characters.strip())
        if unseen and any(slot.characters.strip() for slot in slots(text)):
            _drop(text)  # nothing of it is painted
            removed += 1
            continue
        transformed += _transform_characters(text)
        rewritten += _normalise(text) + _decorate(text)
    logger.debug("text styles: %d removed, %d attributes rewritten, %d stretches transformed", removed, rewritten, transformed)
    return StyleStats(removed, rewritten, transformed)
