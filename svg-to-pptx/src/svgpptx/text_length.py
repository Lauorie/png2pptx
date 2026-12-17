"""``textLength``: a text stretched or squeezed to a stated length.

A browser adds the same amount of space after every character but the last so that the advance of the text is the
stated length (``lengthAdjust="spacing"``, the default; Chromium, ``tests/features/chromium_text_probes.py``).
That is letter spacing, and it is written as such: the stated length minus the natural advance of the characters
(``text_metrics``), divided by the gaps between them, added to the ``letter-spacing`` of every element in the
stretched part, with the last character taken out again (``text_spacing.GAP``).

``lengthAdjust="spacingAndGlyphs"`` stretches the glyphs themselves, which an editable run cannot do: it gets the
same spacing, so the text has the stated length and its glyphs keep their shape. svg2ooxml wrote a spacing in the
wrong unit (thousandths of a px where DrawingML counts hundredths of a point).
"""
from __future__ import annotations

from typing import List

from lxml import etree

from .geometry import tag
from .lengths import fmt_number, to_user_units
from .text_graphemes import clusters
from .text_metrics import advance
from .text_spacing import GAP, letter_spacing
from .text_tree import Slot, positions_glyphs, slots, texts
from .text_xml import drop_attribute

_ATTRIBUTES = ("textLength", "lengthAdjust")


def _inside(node: etree._Element, slot: Slot) -> bool:
    return slot.styled is node or any(ancestor is node for ancestor in slot.styled.iterancestors())


def _take_last_out(slot: Slot, extra: float) -> None:
    """Put the last character of a slot in a tspan of its own whose gap cancels the extra spacing after it."""
    characters = slot.characters
    final = clusters(characters)[-1]  # the whole grapheme cluster: an accent stays on its letter
    rest = characters[:-len(final)]
    last = etree.Element(tag("tspan"))
    last.text = final
    last.set(GAP, fmt_number(-extra))
    slot.write(rest)
    if slot.name == "text":
        slot.holder.insert(0, last)
    else:
        last.tail, slot.holder.tail = None, rest or None
        slot.holder.addnext(last)


def _stretch(text: etree._Element, node: etree._Element) -> bool:
    """Apply the ``textLength`` of one element (the text or a tspan). Returns True when spacing was written."""
    wanted = to_user_units(node, node.get("textLength"))
    filled: List[Slot] = [slot for slot in slots(text) if slot.characters and _inside(node, slot)]
    count = sum(len(clusters(slot.characters)) for slot in filled)  # spacing is added after every character a reader sees
    if wanted is None or wanted <= 0 or count < 2:
        return False
    natural = sum(advance(slot.characters, slot.styled) + letter_spacing(slot.styled) * len(clusters(slot.characters)) for slot in filled)
    natural -= letter_spacing(filled[-1].styled)  # the spacing after the last character is not part of the length
    extra = (wanted - natural) / (count - 1)
    holders = [holder for holder in [node, *node.iterdescendants()]
               if isinstance(holder.tag, str) and (holder is node or holder.get("letter-spacing") is not None)]
    for holder, spacing in [(holder, letter_spacing(holder)) for holder in holders]:  # all read before any is written
        holder.set("letter-spacing", fmt_number(spacing + extra))
    _take_last_out(filled[-1], extra)
    return True


def apply_text_lengths(root: etree._Element) -> int:
    """Turn every ``textLength`` into letter spacing. Returns elements stretched.

    Texts that place single glyphs keep the attribute out of reach of this step and lose it: their positions say
    where each character is.
    """
    stretched = 0
    for text in texts(root):
        holders = [node for node in text.iter() if isinstance(node.tag, str) and node.get("textLength") is not None]
        if not holders:
            continue
        if not positions_glyphs(text):
            for node in reversed(holders):  # inner elements first: an outer length sees their spacing
                stretched += _stretch(text, node)
        for node in text.iter():
            for name in _ATTRIBUTES:
                if isinstance(node.tag, str):
                    drop_attribute(node, name)
    return stretched
