"""Text on a path, written as rotated plain texts: one for a straight path, straight pieces for a curve.

On a curve a browser gives every glyph its own position and rotation. An editable DrawingML text has one straight
baseline, so the text is cut into pieces, each an ordinary rotated text. The baseline of a piece is the chord of
the path under it, moved half way into the rise of the path over that chord, so the path leaves the baseline by
the same amount on either side; a piece is as long as that amount stays within ``TOLERANCE`` em (which is a chord
error of twice the tolerance). The piece starts level with the start of its first character on the path
(``text_path_layout``).

Where it is cut (``_cut``): **between words** wherever whole words fit, so a label on a gentle arc is a few frames
of whole words; a single word too long for one baseline is cut between grapheme clusters. The space between two
pieces is never dropped: it stays in the stored text at the end of the piece in front of it
(``xml:space="preserve"`` keeps it through the white-space step), so the pieces read "Text " + "along " + "an arc".

A text on a straight path all of whose characters are drawn stays ONE text with its own anchor. Characters off the
path are not drawn by a browser and are left out here too; ``PathStats.clipped`` reports how many.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from lxml import etree

from .geometry import XLINK_HREF, tag
from .lengths import fmt_number, font_size_px
from .text_baseline import raised
from .text_path import Point, is_straight, point_at, single_text_path
from .text_path_layout import PathGlyph, PathLayout, layout
from .text_tree import XML_SPACE
from .text_xml import attributes, drop_attribute

TOLERANCE = 0.08   # em the path may leave the baseline of a piece, to either side
MAX_PIECES = 400   # per text: more than any label needs; a longer text keeps longer pieces
_OWN = ("startOffset", "href", XLINK_HREF, "path", "method", "spacing", "side", "id", "x", "y", "dx", "dy", "rotate", "text-anchor")
Piece = Tuple[PathGlyph, ...]


@dataclass(frozen=True)
class PathStats:
    """What the text-on-a-path step did."""

    rewritten: int = 0   # texts on a path rewritten as plain rotated texts
    pieces: int = 0      # text elements written for them
    clipped: int = 0     # characters off their path, which a browser does not draw: left out


def _fit(points: Sequence[Point], start: float, end: float) -> Tuple[float, float, float]:
    """The straight baseline for the stretch of path between two distances: its direction in degrees, how far it lies
    beside the chord (towards the bulge of the path, at right angles) and how far the path leaves it at most.

    The baseline is the chord moved half way towards the highest point of the path over it, so the path leaves it
    by the same amount on both sides: half the rise of the path over its chord.
    """
    (x0, y0), _ = point_at(list(points), start)
    (x1, y1), _ = point_at(list(points), end)
    chord = math.hypot(x1 - x0, y1 - y0)
    if chord == 0:
        return 0.0, 0.0, 0.0
    angle = math.atan2(y1 - y0, x1 - x0)
    low = high = 0.0
    for step in (0.125, 0.25, 0.375, 0.5, 0.625, 0.75, 0.875):
        (x, y), _ = point_at(list(points), start + (end - start) * step)
        distance = -(x - x0) * math.sin(angle) + (y - y0) * math.cos(angle)
        low, high = min(low, distance), max(high, distance)
    return math.degrees(angle), (low + high) / 2.0, (high - low) / 2.0


def _deviation(points: Sequence[Point], start: float, end: float) -> float:
    """How far the path leaves the best straight baseline between two distances along it."""
    return _fit(points, start, end)[2]


def _ink_end(glyphs: Sequence[PathGlyph]) -> float:
    """Where the last visible character of some glyphs ends."""
    return next((glyph.end for glyph in reversed(glyphs) if not glyph.is_space), glyphs[-1].end)


def _words(glyphs: Sequence[PathGlyph]) -> List[List[PathGlyph]]:
    """Words, each with the space that follows it."""
    words: List[List[PathGlyph]] = []
    for glyph in glyphs:
        if not words or (words[-1][-1].is_space and not glyph.is_space):
            words.append([])
        words[-1].append(glyph)
    return words


def _cut(points: Sequence[Point], glyphs: Sequence[PathGlyph], limit: float) -> List[Piece]:
    """Cut the glyphs into pieces whose baseline stays within ``limit`` of the path: between words, inside a word only when it must."""
    pieces: List[Piece] = []
    current: List[PathGlyph] = []
    for word in _words(glyphs):
        if current and _deviation(points, current[0].start, _ink_end(word)) > limit:
            pieces.append(tuple(current))
            current = []
        if current or _deviation(points, word[0].start, _ink_end(word)) <= limit:
            current += word
            continue
        parts = _parts(points, word, limit)  # a word too long for one straight baseline: cut between its characters
        pieces += [tuple(part) for part in parts[:-1]]
        current = list(parts[-1])
    if current:
        pieces.append(tuple(current))
    return pieces


def _parts(points: Sequence[Point], word: Sequence[PathGlyph], limit: float) -> List[List[PathGlyph]]:
    """Cut one word into the fewest parts that fit, of about equal length (not 'WAL' + 'K')."""
    greedy: List[List[PathGlyph]] = [[]]
    for glyph in word:
        if greedy[-1] and not glyph.is_space and _deviation(points, greedy[-1][0].start, glyph.end) > limit:
            greedy.append([])
        greedy[-1].append(glyph)
    count, start, length = len(greedy), word[0].start, _ink_end(word) - word[0].start
    even: List[List[PathGlyph]] = [[] for _ in range(count)]
    for glyph in word:
        middle = (glyph.start + glyph.end) / 2.0 - start
        even[len(even) - 1 if glyph.is_space else min(count - 1, max(0, int(middle / length * count)))].append(glyph)
    fits = all(part and _deviation(points, part[0].start, _ink_end(part)) <= limit for part in even)
    return even if fits else greedy


def _styling(node: etree._Element, text_path: etree._Element) -> dict:
    """The attributes a tspan inside a textPath passes to its characters (its ancestors' inside the textPath first)."""
    found: dict = {}
    inside = [a for a in node.iterancestors() if a is not text_path and text_path in a.iterancestors()]
    for holder in reversed([node, *inside]):
        found.update({key: value for key, value in holder.attrib.items() if key not in _OWN})
    return found


def _piece(text: etree._Element, text_path: etree._Element, found: PathLayout, piece: Piece) -> etree._Element:
    """The rotated text element of one piece."""
    points = list(found.points)
    (x, y), _ = point_at(points, piece[0].start)
    angle, beside, _ = _fit(points, piece[0].start, _ink_end(piece))
    off = beside + found.lift   # at right angles to the baseline: half way into the path's rise, plus the dy of the text
    x, y = x - off * math.sin(math.radians(angle)), y + off * math.cos(math.radians(angle))
    copy = etree.Element(text.tag, {key: value for key, value in attributes(text).items() if key not in _OWN})
    for key, value in text_path.attrib.items():
        if key not in _OWN:
            copy.set(key, value)
    copy.set("x", fmt_number(round(x, 4)))
    copy.set("y", fmt_number(round(y, 4)))
    copy.set("text-anchor", "start")
    if piece[-1].is_space:
        copy.set(XML_SPACE, "preserve")  # the space between two pieces stays in the stored text
    turn = f"rotate({fmt_number(round(angle, 4))} {fmt_number(round(x, 4))} {fmt_number(round(y, 4))})"
    copy.set("transform", f"{text.get('transform')} {turn}" if text.get("transform") else turn)
    last: Optional[etree._Element] = None
    owner: Optional[Tuple[etree._Element, float]] = None
    pen = piece[0].start
    for glyph in piece:
        gap = glyph.start - pen   # a dx in front of this character
        pen = glyph.end
        if (glyph.node, glyph.drop) != owner or abs(gap) > 1e-6:
            owner = (glyph.node, glyph.drop)
            last = None
            if glyph.node is not text_path or glyph.drop or abs(gap) > 1e-6:
                last = etree.SubElement(copy, tag("tspan"), _styling(glyph.node, text_path) if glyph.node is not text_path else {})
                if glyph.drop:
                    last.set("baseline-shift", fmt_number(raised(glyph.node) - glyph.drop))
                if abs(gap) > 1e-6:
                    last.set("dx", fmt_number(round(gap, 4)))
        if last is None and len(copy):
            copy[-1].tail = (copy[-1].tail or "") + glyph.characters
        elif last is None:
            copy.text = (copy.text or "") + glyph.characters
        else:
            last.text = (last.text or "") + glyph.characters
    return copy


def _straight(text: etree._Element, text_path: etree._Element, found: PathLayout) -> None:
    """Rewrite a text on a straight path, all of it drawn, as one rotated text aligned by its own anchor."""
    points = list(found.points)
    distance = found.origin + {"middle": 0.5, "end": 1.0}.get(found.anchor, 0.0) * (_ink_end(found.glyphs) - found.origin)
    (x, y), angle = point_at(points, distance)
    x, y = x - found.lift * math.sin(math.radians(angle)), y + found.lift * math.cos(math.radians(angle))
    for key, value in text_path.attrib.items():
        if key not in _OWN:
            text.set(key, value)  # the textPath's own styling wins over the text's
    for name in ("x", "y", "dx", "dy", "rotate"):
        drop_attribute(text, name)
    text.set("x", fmt_number(round(x, 4)))
    text.set("y", fmt_number(round(y, 4)))
    text.set("text-anchor", found.anchor)
    if abs(angle) > 1e-9:
        turn = f"rotate({fmt_number(round(angle, 4))} {fmt_number(round(x, 4))} {fmt_number(round(y, 4))})"
        text.set("transform", f"{text.get('transform')} {turn}" if text.get("transform") else turn)
    text.text = text_path.text
    position = text.index(text_path)
    for child in list(text_path):
        text.insert(position, child)
        position += 1
    text.remove(text_path)


def _plain(text_path: etree._Element) -> bool:
    """True when no tspan inside moves the pen (the one-text form of a straight path cannot express that along a rotated line)."""
    return not any(node.get("dx") or node.get("dy") for node in text_path.iterdescendants() if isinstance(node.tag, str))


def rewrite_text_paths(root: etree._Element) -> PathStats:
    """Rewrite every text that is one ``textPath`` as plain rotated text: one element on a straight path, pieces along a curve.

    Returns:
        How many texts were rewritten, the elements written and the characters left out because they are off the path.
    """
    rewritten = written = clipped = 0
    for text in list(root.iter(tag("text"))):
        text_path = single_text_path(text)
        parent = text.getparent()
        found = layout(text, text_path, root) if text_path is not None else None
        if text_path is None or found is None or parent is None:
            continue
        size = font_size_px(text_path)
        clipped += found.clipped
        rewritten += 1
        if not found.glyphs or size <= 0:
            parent.remove(text) if not (text.tail or "").strip() else text.remove(text_path)
            continue
        if is_straight(list(found.points)) and not found.clipped and _plain(text_path):
            _straight(text, text_path, found)
            written += 1
            continue
        limit = TOLERANCE * size
        pieces = _cut(found.points, found.glyphs, limit)
        while len(pieces) > MAX_PIECES:
            limit *= 2
            pieces = _cut(found.points, found.glyphs, limit)
        position = parent.index(text)
        for number, piece in enumerate(pieces):
            parent.insert(position + 1 + number, _piece(text, text_path, found, piece))
        parent[position + len(pieces)].tail = text.tail
        parent.remove(text)
        written += len(pieces)
    return PathStats(rewritten, written, clipped)
