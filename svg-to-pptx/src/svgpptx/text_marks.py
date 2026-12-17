"""The marks that carry text properties through svg2ooxml, inside the characters themselves.

svg2ooxml 0.8.2 drops or garbles several text properties (a tspan's own letter spacing, the East Asian typeface,
an unfilled outline, the size of a baseline shift) and collapses white space by its own rules (no-break spaces
and runs of preserved spaces become one space). It does copy the characters of every run to ``a:t`` untouched, so
the preprocessing (``text_encode``) writes what must survive into the characters and the postprocessing
(``text_runs``) reads it back out of the slide:

* ``SPACE`` and ``NO_BREAK`` stand for U+0020 and U+00A0, which the converter can then no longer collapse;
* ``ESC c=<hex> ESC`` stands for one character (any other space character, or one of the reserved characters);
* ``ESC <number> ESC`` starts a new run whose properties are entry ``<number>`` of the document's plan table: a
  ``RunPlan`` for the run and a ``ParagraphPlan`` for its paragraph. The table travels beside the prepared SVG
  (``PrepareStats.text_plans``); the marks are kept this short because svg2ooxml sizes a frame by its number of
  characters.

The three reserved characters are Unicode noncharacters (U+FDD0..U+FDD2): they are valid in XML, can never be
assigned to a real character, and a browser draws nothing useful for them, so real text is not at risk; where
they do occur in a source they are written as ``c=`` marks and come out unchanged.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

ESC, SPACE, NO_BREAK = "\ufdd0", "\ufdd1", "\ufdd2"
RESERVED = (ESC, SPACE, NO_BREAK)
_RESTORED = {SPACE: " ", NO_BREAK: "\u00a0"}
# Space characters svg2ooxml collapses or trims (Python's str.split() set), besides the two with a stand-in of their own.
# ... and the bidirectional formatting characters (``text_bidi``), which it would count as glyphs when it sizes the frame.
BIDI_CONTROLS = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_FRAGILE = re.compile("[\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\t\n\r\x0b\x0c\x1c-\x1f\x85" + BIDI_CONTROLS + "".join(RESERVED) + "]")
_TOKEN = re.compile(f"{ESC}([^{ESC}]*){ESC}|{ESC}")


@dataclass(frozen=True)
class RunPlan:
    """What the postprocessing must write on one run; None / False leaves what svg2ooxml wrote."""

    spacing: Optional[float] = None    # space after each character as a share of the font size (a:rPr spc; 0 removes it)
    east_asian: Optional[str] = None   # a:ea typeface
    no_fill: bool = False              # the glyphs are not filled (a:noFill)
    baseline: Optional[int] = None     # a:rPr baseline in thousandths of a percent of the font size
    hidden: bool = False               # laid out but not painted: no fill and no outline
    cap: Optional[str] = None          # a:rPr cap: "all", "small" or "none"
    underline: Optional[str] = None    # a:rPr u: sng, dbl, dotted, dash, wavy or none
    strike: Optional[bool] = None      # a:rPr strike: sngStrike or noStrike
    underline_colour: Optional[str] = None  # a:uFill colour (RRGGBB) when the line is not in the text's colour
    underline_alpha: Optional[int] = None   # a:alpha of that colour
    alpha: Optional[int] = None        # a:alpha of the fill (thousandths of a per cent): opacity of the run and its ancestors times fill-opacity
    outline_alpha: Optional[int] = None  # the same for the outline (stroke-opacity)
    complex_script: Optional[str] = None  # a:cs typeface
    language: Optional[str] = None     # a:rPr lang, for a run drawn in capitals (the language decides how letters are capitalised)


@dataclass(frozen=True)
class ParagraphPlan:
    """What the postprocessing must write on the paragraph and frame of a text; None leaves what svg2ooxml wrote."""

    align: Optional[str] = None        # a:pPr algn: l, ctr or r
    right_to_left: Optional[bool] = None  # a:pPr rtl
    vertical: Optional[str] = None     # a:bodyPr vert for a text that runs top to bottom: eaVert, vert or wordArtVert


Plan = Tuple[RunPlan, ParagraphPlan]
EMPTY_RUN, EMPTY_PARAGRAPH = RunPlan(), ParagraphPlan()
EMPTY: Plan = (EMPTY_RUN, EMPTY_PARAGRAPH)


class PlanTable:
    """Collects the distinct plans of one document; entry 0 is always the empty plan."""

    def __init__(self) -> None:
        self._index: Dict[Plan, int] = {EMPTY: 0}

    def mark(self, run: RunPlan = EMPTY_RUN, paragraph: ParagraphPlan = EMPTY_PARAGRAPH) -> str:
        """The mark that starts a run with these plans."""
        return plan_mark(self._index.setdefault((run, paragraph), len(self._index)))

    @property
    def plans(self) -> Tuple[Plan, ...]:
        """The table, in index order."""
        return tuple(self._index)


@dataclass(frozen=True)
class Piece:
    """A stretch of characters decoded from one ``a:t``; ``plan`` is the table index in front of it (None: it continues the run as written)."""

    text: str
    plan: Optional[int] = None


def character_mark(character: str) -> str:
    """The mark standing for one character the converter must not see."""
    return f"{ESC}c={ord(character):x}{ESC}"


def plan_mark(index: int) -> str:
    """The mark that starts a run with the plans of one table entry."""
    return f"{ESC}{index}{ESC}"


def protect(text: str) -> str:
    """Characters as they are handed to svg2ooxml: every space it would collapse, trim or misread is replaced."""
    text = _FRAGILE.sub(lambda match: character_mark(match.group()), text)
    return text.replace(" ", SPACE).replace("\u00a0", NO_BREAK)


def has_marks(text: str) -> bool:
    """True when a string holds any reserved character."""
    return any(character in text for character in RESERVED)


def decode(text: str) -> List[Piece]:
    """Split the characters of one ``a:t`` at its marks and put the real characters back.

    The first piece has no plan when the string does not begin with a run mark. An ``ESC`` without its closing
    partner and a mark that is neither a number nor a character are dropped (logged).
    """
    pieces: List[Piece] = [Piece("")]
    position = 0

    def add(characters: str) -> None:
        pieces[-1] = Piece(pieces[-1].text + characters, pieces[-1].plan)

    for match in _TOKEN.finditer(text):
        add("".join(_RESTORED.get(character, character) for character in text[position:match.start()]))
        position = match.end()
        payload = match.group(1)
        if payload is None:
            continue
        try:
            if payload.startswith("c="):
                add(chr(int(payload[2:], 16)))
                continue
            index = int(payload)
        except (ValueError, OverflowError):
            logger.warning("malformed text mark: %r", payload)
            continue
        if pieces[-1] == Piece(""):
            pieces.pop()
        pieces.append(Piece("", index))
    add("".join(_RESTORED.get(character, character) for character in text[position:]))
    return pieces
