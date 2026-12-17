"""Where the characters of a ``<textPath>`` lie along their path, as Chromium lays them out.

* The text starts at ``startOffset`` (a length, or a share of the path's length), moved along the path by the
  ``x`` and ``dx`` of the ``<text>`` (its ``y`` is ignored, and so are ``x``/``y``/``dx``/``dy`` on the ``textPath``
  itself); ``text-anchor`` then centres or ends the text there.
* ``dy`` of the ``<text>`` lifts the whole text off the path, at right angles to it; a ``dx`` on a tspan inside
  moves the pen along the path and a ``dy`` moves the characters from there on off the path.
* ``side="right"`` runs the text along the reversed path (so it is drawn on the other side, from the path's end).
* A character whose midpoint is not on the path is not drawn: neither in front of the start nor past the end.
  ``PathLayout.clipped`` counts them, so the loss is reported (``text_clipped``), never silent.

Advances come from ``text_metrics`` (exact for the tabulated faces); characters are grapheme clusters.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

from lxml import etree

from .geometry import tag
from .lengths import parse_length, to_user_units
from .text_fonts import inherited
from .text_graphemes import clusters
from .text_metrics import advance
from .text_path import Point, path_length, path_points
from .text_spacing import letter_spacing


@dataclass(frozen=True)
class PathGlyph:
    """One grapheme cluster on a path."""

    characters: str
    node: etree._Element   # the textPath or tspan that styles it
    start: float           # distance of its start along the path
    advance: float         # its advance, letter spacing included
    drop: float = 0.0      # how far below the path's baseline it sits (the dy of tspans in front of it)

    @property
    def end(self) -> float:
        """Distance of its end along the path."""
        return self.start + self.advance

    @property
    def is_space(self) -> bool:
        """True for a collapsed space."""
        return self.characters == " "


@dataclass(frozen=True)
class PathLayout:
    """The drawn glyphs of one text on a path."""

    points: Tuple[Point, ...]
    total: float                   # length of the path
    glyphs: Tuple[PathGlyph, ...]  # the glyphs a browser draws, in order
    clipped: int                   # visible characters a browser does not draw because they are off the path
    lift: float                    # how far below the path the whole text sits (dy of the text; negative: above)
    origin: float                  # distance at which the text starts (after anchoring)
    anchor: str                    # start, middle or end


def _first_number(node: etree._Element, name: str, axis: str) -> float:
    values = (node.get(name) or "").replace(",", " ").split()
    return (to_user_units(node, values[0], axis) or 0.0) if values else 0.0


def _collect(text_path: etree._Element) -> List[Tuple[str, etree._Element, float, float]]:
    """Clusters in order with their styling element and the dx / cumulative dy in front of them; white space collapsed."""
    found: List[Tuple[str, etree._Element, float, float]] = []
    state = {"dx": 0.0, "drop": 0.0}

    def emit(characters: Optional[str], node: etree._Element) -> None:
        for cluster in clusters(characters or ""):
            character = " " if cluster in ("\t", "\r", "\n") else cluster
            if character == " " and (not found or found[-1][0] == " "):
                continue
            found.append((character, node, state["dx"], state["drop"]))
            state["dx"] = 0.0

    def walk(node: etree._Element) -> None:
        emit(node.text, node)
        for child in node:
            if isinstance(child.tag, str) and child.tag == tag("tspan"):
                state["dx"] += _first_number(child, "dx", "x")
                state["drop"] += _first_number(child, "dy", "y")
                walk(child)
            emit(child.tail, node)

    walk(text_path)
    while found and found[-1][0] == " ":
        found.pop()
    return found


def layout(text: etree._Element, text_path: etree._Element, root: etree._Element) -> Optional[PathLayout]:
    """Lay the characters of a text on its path; None when the path is unusable or there is nothing to draw."""
    points = path_points(text_path, root)
    collected = _collect(text_path)
    if points is None or not collected:
        return None
    if (text_path.get("side") or "").strip().lower() == "right":
        points = points[::-1]
    total = path_length(points)
    offset = parse_length(text_path.get("startOffset") or "0")
    if offset is None:
        distance = 0.0
    else:
        distance = total * offset[0] / 100.0 if offset[1] == "%" else (to_user_units(text_path, text_path.get("startOffset")) or 0.0)
    distance += _first_number(text, "x", "x") + _first_number(text, "dx", "x")
    advances = [advance(characters, node) + letter_spacing(node) for characters, node, _, _ in collected]
    width = sum(advances) + sum(dx for _, _, dx, _ in collected) - letter_spacing(collected[-1][1])
    anchor = (inherited(text_path, "text-anchor") or "start").strip().lower()
    anchor = anchor if anchor in ("start", "middle", "end") else "start"
    origin = distance - {"middle": width / 2.0, "end": width}.get(anchor, 0.0)
    glyphs: List[PathGlyph] = []
    clipped = 0
    position = origin
    for (characters, node, dx, drop), step in zip(collected, advances, strict=True):
        position += dx
        middle = position + step / 2.0
        if -1e-6 <= middle <= total + 1e-6:
            glyphs.append(PathGlyph(characters, node, position, step, drop))
        elif characters != " ":
            clipped += 1
        position += step
    while glyphs and glyphs[-1].is_space:
        glyphs.pop()
    while glyphs and glyphs[0].is_space:
        glyphs.pop(0)
    return PathLayout(tuple(points), total, tuple(glyphs), clipped, _first_number(text, "dy", "y"), origin, anchor)
