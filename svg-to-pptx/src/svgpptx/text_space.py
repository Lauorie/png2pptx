"""White space of SVG text, as a browser renders it.

A ``<text>`` is one run of characters for this purpose, whatever tspans it is cut into. Each stretch has a mode:

* collapsing (``white-space: normal | nowrap | pre-line``, the default, ``xml:space="default"``): tabs and line
  breaks are spaces, a space after another collapsible space is dropped (also across element boundaries), and no
  such space is kept at the very start or end of the text;
* preserving (``white-space: pre | pre-wrap | break-spaces``, ``xml:space="preserve"``): tabs and line breaks
  become spaces (SVG text never breaks lines) and every space is kept, also at the start and the end.

The mode of an element is its own ``white-space`` declaration, else its own ``xml:space``, else its parent's mode,
up to the ``<text>``: a text that sets neither collapses, whatever its ancestors say (Chromium maps ``xml:space`` to
``white-space`` and sets ``white-space`` on every ``<text>`` in its user-agent style sheet, so a value on a group
never arrives; SVG 1.1 would let ``xml:space`` inherit. Measured with ``getNumberOfChars``, see
``tests/features/chromium_text_probes.py``). ``white-space`` is no presentation attribute: only a declaration counts.
Other space characters (U+00A0, U+2003, ...) are ordinary characters and never collapse.

svg2ooxml collapses differently (it drops the space after an inline tspan in indented source, treats a preserved
line break as a new line and merges no-break spaces), so the result of this pass is final: ``text_encode``
protects every space from the converter.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

from lxml import etree

from .geometry import remove_element, tag
from .text_tree import XML_SPACE, Slot, slots, texts

COLLAPSIBLE = " \t\r\n"
_PRESERVING = frozenset({"pre", "pre-wrap", "break-spaces"})
_COLLAPSING = frozenset({"normal", "nowrap", "pre-line"})
_DECLARATION = re.compile(r"(?:^|;)\s*white-space\s*:\s*([a-z-]+)\s*(?:!important\s*)?(?=;|$)", re.IGNORECASE)
_NOT_DRAWN = ("title", "desc", "metadata")


def _own_mode(node: etree._Element) -> Optional[bool]:
    """True (preserving) or False (collapsing) when the element itself sets the mode, None when it inherits."""
    declared = _DECLARATION.findall(node.get("style") or "")
    for value in reversed(declared):
        if value.lower() in _PRESERVING:
            return True
        if value.lower() in _COLLAPSING:
            return False
    space = node.get(XML_SPACE)
    if space == "preserve":
        return True
    if space == "default":
        return False
    return None


def preserves(node: etree._Element, cache: Optional[Dict[etree._Element, bool]] = None) -> bool:
    """True when the characters styled by an element keep their white space."""
    chain: List[etree._Element] = []
    result = False
    for holder in (node, *node.iterancestors()):
        if cache is not None and holder in cache:
            result = cache[holder]
            break
        own = _own_mode(holder) if isinstance(holder.tag, str) else None
        if own is not None:
            result = own
            if cache is not None:
                cache[holder] = own
            break
        chain.append(holder)
        if holder.tag == tag("text"):
            break  # the text element is where the mode starts
    if cache is not None:
        for holder in chain:
            cache[holder] = result
    return result


def drop_undrawn_children(root: etree._Element) -> int:
    """Remove ``title``, ``desc`` and ``metadata`` from inside texts: a browser draws none of their characters,

    but svg2ooxml adds them to the text as runs. Returns elements removed.
    """
    removed = 0
    for text in texts(root):
        for node in [n for n in text.iterdescendants() if n.tag in {tag(name) for name in _NOT_DRAWN}]:
            remove_element(node)
            removed += 1
    return removed


def normalise_whitespace(root: etree._Element) -> int:
    """Rewrite the white space of every text to what a browser lays out. Returns texts changed."""
    changed = 0
    cache: Dict[etree._Element, bool] = {}
    for text in texts(root):
        after_space = True                       # a collapsible space here would be dropped
        trailing: Optional[Tuple[Slot, int]] = None  # the last collapsible space kept, while nothing follows it
        written: List[Tuple[Slot, List[str]]] = []
        for slot in slots(text):
            original = slot.characters
            if not original:
                continue
            keep = preserves(slot.styled, cache)
            out: List[str] = []
            for character in original:
                if character not in COLLAPSIBLE:
                    out.append(character)
                    after_space, trailing = False, None
                elif keep:
                    out.append(" ")
                    after_space, trailing = False, None
                elif not after_space:
                    out.append(" ")
                    after_space, trailing = True, (slot, len(out) - 1)
            written.append((slot, out))
        if trailing is not None:
            for slot, out in written:
                if slot is trailing[0]:
                    del out[trailing[1]]
        touched = False
        for slot, out in written:
            value = "".join(out)
            if value != slot.characters:
                slot.write(value)
                touched = True
        changed += touched
    return changed
