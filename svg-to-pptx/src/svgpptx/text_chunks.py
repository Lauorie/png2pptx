"""Texts whose characters are positioned one by one, rewritten as plain texts.

``x``/``y``/``dx``/``dy`` may be lists: one value per character. SVG lays such a text out in chunks: every character
with an absolute ``x`` or ``y`` starts a new chunk, which ``text-anchor`` aligns on that position; ``dx``/``dy`` move
the pen inside a chunk. svg2ooxml draws one frame per glyph, always left-aligned at the glyph's ``x``.

Here the text becomes as few text elements (frames) as its geometry allows. THE RULE, for ``x``, ``y``, ``dx`` and
``dy`` alike (``FRAME_RULE``):

1. A new frame starts only where the pen jumps: at an absolute ``x`` that is not where the pen already is, at a
   ``dx`` that moves the pen back over the character before it (character spacing cannot do that), and at a
   vertical move (an absolute ``y`` or the sum of the ``dy``) of more than one em from the frame's baseline, which
   is a new line.
2. Everything else stays in the frame: a ``dx`` is character spacing on the character before it
   (``text_spacing.GAP``), a smaller vertical move the baseline shift of the characters after it
   (``text_baseline``), and an absolute ``x`` within ``MERGE_WITHIN_EM`` of the pen, as SVGs exported from PDF
   write for every glyph, is spacing too.
3. Where the pen is can only be known for a start-anchored chunk in a face with tabulated metrics; for any other
   chunk every absolute ``x`` or ``y`` starts a frame (exact positions, more frames).

Each frame takes the ``text-anchor`` of the element that holds its first character (Chromium), not the text's.
Positions are counted per code point as Chromium counts them, and a grapheme cluster (``text_graphemes``) is
placed as one: it takes the position of its first code point, the ``dx``/``dy`` of its other code points are
added to the next cluster, their ``x``/``y`` are ignored.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from lxml import etree

from .geometry import tag
from .lengths import fmt_number, font_size_px, to_user_units
from .text import stacked_lines
from .text_fonts import inherited
from .text_graphemes import clusters, starts_cluster
from .text_metrics import advance, metrics_known
from .text_spacing import GAP, letter_spacing
from .text_tree import is_drawn
from .text_xml import attributes

_ATTRIBUTES = ("x", "y", "dx", "dy")
_POSITIONING = (*_ATTRIBUTES, "rotate", "id", "textLength", "lengthAdjust")
MERGE_WITHIN_EM = 0.5  # absolute positions this close to the natural pen position continue the chunk
NEW_LINE_EM = 1.0      # a vertical move beyond this is a new line: a frame of its own
FRAME_RULE = ("a new frame starts only where the pen jumps (an absolute x away from the pen, a dx back over a character, a vertical "
              "move of more than 1 em); otherwise dx is character spacing and y / dy a baseline shift in the same frame")
_ANCHORS = ("start", "middle", "end")


@dataclass
class _Glyph:
    character: str
    styling: Optional[Dict[str, str]]  # attributes of the tspan that styles it; None for the text itself
    styled: etree._Element
    x: Optional[float] = None
    y: Optional[float] = None
    dx: float = 0.0
    dy: float = 0.0


@dataclass
class _Chunk:
    x: float
    y: float
    origin: int = 0  # the chunk of the SVG layout it was cut from (a backwards dx cuts one into several)
    anchor: str = "start"  # the text-anchor of the element that holds its first character
    placed: bool = False  # True: x is the left edge of the characters, whatever the text's anchor
    glyphs: List[_Glyph] = field(default_factory=list)
    gaps: List[float] = field(default_factory=list)   # extra space after each glyph
    drops: List[float] = field(default_factory=list)  # dy applied in front of each glyph


def _lists(node: etree._Element) -> Optional[Dict[str, List[float]]]:
    found: Dict[str, List[float]] = {}
    for name in _ATTRIBUTES:
        values = [to_user_units(node, value, "y" if name.endswith("y") else "x") for value in (node.get(name) or "").replace(",", " ").split()]
        if any(value is None for value in values):
            return None
        found[name] = [value for value in values if value is not None]
    return found


def _glyphs(text: etree._Element) -> Optional[List[_Glyph]]:
    """Every character of a text with the positioning attributes that apply to it (the innermost list wins)."""
    glyphs: List[_Glyph] = []

    def walk(node: etree._Element, styling: Optional[Dict[str, str]]) -> bool:
        lists = _lists(node)
        if lists is None:
            return False
        first = len(glyphs)

        def emit(characters: Optional[str]) -> None:
            glyphs.extend(_Glyph(character, styling, node) for character in characters or "")

        emit(node.text)
        for child in node:
            if not is_drawn(child):
                continue
            if child.tag != tag("tspan"):
                return False
            own = {key: value for key, value in attributes(child).items() if key not in _POSITIONING and key != "text-anchor"}
            if not walk(child, {**(styling or {}), **own}):
                return False
            emit(child.tail)
        for name, values in lists.items():
            for glyph, value in zip(glyphs[first:], values, strict=False):  # written after the children: an inner list has already claimed its glyphs
                if getattr(glyph, f"_{name}", False):
                    continue
                setattr(glyph, name, value)
                setattr(glyph, f"_{name}", True)
        return True

    return _clustered(glyphs) if walk(text, None) else None


def _clustered(glyphs: List[_Glyph]) -> List[_Glyph]:
    """Join the code points of every grapheme cluster: the first one's position, the others' ``dx``/``dy`` on the next cluster."""
    found: List[_Glyph] = []
    carried_dx = carried_dy = 0.0
    for glyph in glyphs:
        if found and not starts_cluster(found[-1].character, glyph.character):
            found[-1].character += glyph.character
            carried_dx, carried_dy = carried_dx + glyph.dx, carried_dy + glyph.dy
            continue
        glyph.dx, glyph.dy = glyph.dx + carried_dx, glyph.dy + carried_dy
        carried_dx = carried_dy = 0.0
        found.append(glyph)
    return found


def _anchor(node: etree._Element) -> str:
    """The computed ``text-anchor`` of an element (``start`` for anything else than the three keywords)."""
    value = (inherited(node, "text-anchor") or "start").strip().lower()
    return value if value in _ANCHORS else "start"


def _pen_advance(glyph: _Glyph) -> float:
    spacing = letter_spacing(glyph.styled)
    return advance(glyph.character, glyph.styled) + (spacing or 0.0)


def _vertical(glyph: _Glyph, current: _Chunk, pen_known: bool) -> Tuple[bool, float]:
    """Whether a glyph's vertical move starts a new line, and the move as a ``dy`` when it stays in the frame."""
    line = current.y + sum(current.drops)   # where the line is now
    target = glyph.y + glyph.dy if glyph.y is not None else line + glyph.dy
    if abs(target - current.y) > NEW_LINE_EM * font_size_px(glyph.styled) + 1e-9:
        return True, 0.0
    if glyph.y is not None and not pen_known:
        return True, 0.0
    return False, target - line


def _chunks(glyphs: List[_Glyph]) -> List[_Chunk]:
    """Cut the glyphs of a text into frames by ``FRAME_RULE``."""
    chunks: List[_Chunk] = []
    pen = 0.0  # where the next glyph would start if nothing moved it, relative to the chunk's x
    for glyph in glyphs:
        current = chunks[-1] if chunks else None
        target_x = None if glyph.x is None else glyph.x + glyph.dx
        backwards = new_line = False
        if current is not None:
            natural = current.x + pen
            pen_known = current.anchor == "start" and _anchor(glyph.styled) == "start" and metrics_known(glyph.styled)
            if target_x is not None and pen_known and abs(target_x - natural) <= MERGE_WITHIN_EM * font_size_px(glyph.styled):
                glyph.dx, target_x = target_x - natural, None  # the position restates the pen: a gap
            if target_x is None:
                new_line, move = _vertical(glyph, current, pen_known or glyph.y is None)
                if not new_line:
                    glyph.y, glyph.dy = None, move
            if target_x is None and not new_line and current.glyphs and glyph.dx < -_pen_advance(current.glyphs[-1]):
                target_x, glyph.dy = natural + glyph.dx, glyph.dy + sum(current.drops)  # backwards: a chunk of its own
                backwards = True
        if current is None or target_x is not None or new_line or glyph.y is not None:
            x = target_x if target_x is not None else (current.x + pen + glyph.dx if current is not None else glyph.dx)
            if glyph.y is not None:
                y, keep_drop = glyph.y + glyph.dy, 0.0
            elif current is None:
                y, keep_drop = glyph.dy, 0.0
            elif new_line:
                y, keep_drop = current.y + sum(current.drops) + glyph.dy, 0.0
            else:
                y, keep_drop = current.y, glyph.dy
            follows = current is not None and (backwards or (new_line and target_x is None))
            anchor = current.anchor if (follows and current is not None) else _anchor(glyph.styled)
            current = _Chunk(x, y, current.origin if (backwards and current is not None) else len(chunks), anchor=anchor,
                             placed=bool(follows and not backwards and anchor == "start"))
            chunks.append(current)
            current.glyphs.append(glyph)
            current.gaps.append(0.0)
            current.drops.append(keep_drop)
            pen = _pen_advance(glyph)
            continue
        if glyph.dx:
            current.gaps[-1] += glyph.dx
        current.glyphs.append(glyph)
        current.gaps.append(0.0)
        current.drops.append(glyph.dy)
        pen += glyph.dx + _pen_advance(glyph)
    # The anchor aligns the extent of the whole SVG chunk (Chromium): its leftmost start, its middle or its rightmost end.
    for origin in {chunk.origin for chunk in chunks}:
        parts = [chunk for chunk in chunks if chunk.origin == origin]
        if len(parts) < 2:
            continue
        left = min(part.x for part in parts)
        right = max(part.x + sum(_pen_advance(glyph) for glyph in part.glyphs) + sum(part.gaps) for part in parts)
        shift = parts[0].x - {"middle": (left + right) / 2.0, "end": right}.get(parts[0].anchor, left)
        for part in parts:
            part.x, part.placed = part.x + shift, True
    return chunks


def _write(text: etree._Element, chunk: _Chunk) -> etree._Element:
    """The text element of one chunk."""
    element = etree.Element(text.tag, {key: value for key, value in attributes(text).items() if key not in _POSITIONING})
    element.set("x", fmt_number(round(chunk.x, 4)))
    element.set("text-anchor", "start" if chunk.placed else chunk.anchor)
    element.set("y", fmt_number(round(chunk.y, 4)))
    shared = chunk.glyphs[0].styling
    if shared is not None and all(glyph.styling == shared for glyph in chunk.glyphs):
        for key, value in shared.items():
            element.set(key, value)  # one styling for the whole chunk: it is the text's (the frame follows its font size)
    else:
        shared = None
    runs: List[Tuple[Optional[Dict[str, str]], str, float, float]] = []  # styling, characters, drop before, gap after
    for glyph, gap, drop in zip(chunk.glyphs, chunk.gaps, chunk.drops, strict=True):
        styling = None if shared is not None else glyph.styling
        if runs and runs[-1][0] == styling and not drop and not runs[-1][3]:
            runs[-1] = (styling, runs[-1][1] + glyph.character, runs[-1][2], gap)
        else:
            runs.append((styling, glyph.character, drop, gap))
    previous: Optional[etree._Element] = None
    for styling, characters, drop, gap in runs:
        if styling is None and not drop and not gap:
            if previous is None:
                element.text = (element.text or "") + characters
            else:
                previous.tail = (previous.tail or "") + characters
            continue
        last = clusters(characters)[-1]
        if gap and len(characters) > len(last):  # the gap belongs to the last character alone
            head = etree.SubElement(element, tag("tspan"), styling or {})
            head.text = characters[:-len(last)]
            if drop:
                head.set("dy", fmt_number(drop))
            written, lowered = last, 0.0
        else:
            written, lowered = characters, drop
        previous = etree.SubElement(element, tag("tspan"), styling or {})
        previous.text = written
        if lowered:
            previous.set("dy", fmt_number(lowered))
        if gap:
            previous.set(GAP, fmt_number(gap))
    return element


def _moves_back(text: etree._Element) -> bool:
    return any((value.strip().startswith("-")) for node in text.iter() if isinstance(node.tag, str)
               for value in (node.get("dx") or "").replace(",", " ").split())


def _has_lists(text: etree._Element) -> bool:
    return any(len((node.get(name) or "").replace(",", " ").split()) > 1 for node in text.iter() if isinstance(node.tag, str) for name in _ATTRIBUTES)


def _repositions(text: etree._Element) -> bool:
    """True when a tspan with an ``x`` or ``y`` of its own sits among other characters (not the plain stack of lines ``text`` splits)."""
    return any(node.get("x") or node.get("y") for node in text.iterdescendants() if isinstance(node.tag, str)) and stacked_lines(text) is None


def _wanted(text: etree._Element) -> bool:
    """True for a text with a list of positions, a repositioned tspan, or a ``dx`` that may move the pen backwards."""
    if any(node.get("rotate") for node in text.iter() if isinstance(node.tag, str)):
        return False  # per-glyph rotation: reported as unsupported, left to the converter
    return _has_lists(text) or _moves_back(text) or _repositions(text)


def split_positioned_texts(root: etree._Element) -> int:
    """Rewrite every text with per-character positions as one text element per chunk. Returns texts rewritten."""
    rewritten = 0
    for text in list(root.iter(tag("text"))):
        parent = text.getparent()
        if parent is None or not _wanted(text):
            continue
        glyphs = _glyphs(text)
        if not glyphs:
            continue
        chunks = _chunks(glyphs)
        if len(chunks) == 1 and not _has_lists(text):
            continue  # a dx that does not reach back over a character: the ordinary inline path
        position = parent.index(text)
        elements = [_write(text, chunk) for chunk in chunks]
        elements[-1].tail = text.tail
        parent.remove(text)
        for offset, element in enumerate(elements):
            parent.insert(position + offset, element)
        rewritten += 1
    logging.getLogger(__name__).debug("positioned texts rewritten: %d", rewritten)
    return rewritten
