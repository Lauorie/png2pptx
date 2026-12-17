"""Write what svg2ooxml would lose of a text into its characters (the last text step of the preprocessing).

For every stretch of characters the properties the converter drops are worked out from the SVG (``RunPlan``,
``ParagraphPlan``) and written in front of it as a mark; ``text_runs`` reads them back out of the slide. See
``text_marks`` for the marks themselves.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from lxml import etree

from .css_font import ORIENTATION, TEXT_TRANSFORM
from .geometry import tag
from .lengths import font_size_px
from .text_baseline import SHIFT, rise_percent
from .text_bidi import UNICODE_BIDI, bidi_mode, first_strong_is_rtl
from .text_fonts import complex_script_face, east_asian_face, inherited
from .text_marks import EMPTY_PARAGRAPH, EMPTY_RUN, RESERVED, ParagraphPlan, Plan, PlanTable, RunPlan, protect
from .text_paint import FULL, fill_colour, group_opacity, paint_alpha
from .text_runs import SCRIPT_AUTO_SHRINK
from .text_spacing import GAP, spacing_ratio
from .text_style import CAPS, DECORATION, HIDDEN
from .text_tree import XML_SPACE, Slot, positions_glyphs, slots, texts
from .text_xml import drop_attribute

logger = logging.getLogger(__name__)
CONSUMED = ("letter-spacing", GAP, SHIFT, HIDDEN, DECORATION, TEXT_TRANSFORM, CAPS, ORIENTATION)  # read into the plans here; svg2ooxml must not apply its own idea of them


@dataclass(frozen=True)
class EncodeStats:
    """What ``encode_texts`` wrote."""

    texts_marked: int = 0     # texts that carry at least one mark
    runs_planned: int = 0     # stretches of characters with a plan of their own
    plans: Tuple[Plan, ...] = ()  # the plan table the marks index (``text_runs`` needs it to read them)


XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
_LANGUAGE_TAG = re.compile(r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$")
_UNDERLINES = {"double": "dbl", "dotted": "dotted", "dashed": "dash", "wavy": "wavy"}


def _nearest(node: etree._Element, name: str) -> Optional[str]:
    """The value of a private attribute on the element or the nearest inline ancestor inside the same text."""
    for holder in (node, *node.iterancestors()):
        if holder.get(name) is not None:
            return holder.get(name)
        if holder.tag == tag("text"):
            break
    return None


def run_plan(slot: Slot) -> RunPlan:
    """The properties of one stretch of characters that svg2ooxml does not write, or writes for the whole text only."""
    styled = slot.styled
    own_text = slot.name == "text" and slot.holder is styled
    cap = _nearest(styled, CAPS)
    painted = dict(item.split("=", 1) for item in (_nearest(styled, DECORATION) or "").split(";") if "=" in item)
    declared = _nearest(styled, DECORATION) is not None
    lines = painted.get("lines", "").split()
    underline = (_UNDERLINES.get(painted.get("style", ""), "sng") if "underline" in lines else "none") if declared else None
    fill = (inherited(styled, "fill") or "").strip().lower()
    underlined = "underline" in lines
    line_colour = painted.get("colour") if underlined else None
    line_alpha = round(float(painted.get("alpha", "1")) * group_opacity(styled) * FULL) if underlined and line_colour else FULL
    same = line_colour == fill_colour(styled) and line_alpha == (paint_alpha(styled) or FULL)   # the line follows the text: nothing to say
    drawn = fill != "none" and _nearest(styled, HIDDEN) != "1"
    return RunPlan(spacing=spacing_ratio(styled, own_text), baseline=_rise(styled) if own_text else None,
                   east_asian=east_asian_face(inherited(styled, "font-family"), slot.characters),
                   no_fill=fill == "none", hidden=_nearest(styled, HIDDEN) == "1", cap=cap, underline=underline,
                   strike=("line-through" in lines) if declared else None,
                   underline_colour=None if same else line_colour,
                   underline_alpha=None if same or line_alpha >= FULL else line_alpha,
                   alpha=paint_alpha(styled) if drawn else None, outline_alpha=paint_alpha(styled, "stroke"),
                   complex_script=complex_script_face(inherited(styled, "font-family"), slot.characters),
                   language=_language(styled) if cap in ("all", "small") else None)


def _language(node: etree._Element) -> Optional[str]:
    """The language of an element (``xml:lang``, else ``lang``, of itself or the nearest ancestor), when it is a plain tag."""
    for holder in (node, *node.iterancestors()):
        value = (holder.get(XML_LANG) or holder.get("lang") or "").strip() if isinstance(holder.tag, str) else ""
        if value:
            return value if _LANGUAGE_TAG.match(value) else None
    return None


def _rise(node: etree._Element) -> Optional[int]:
    """The ``baseline`` of a tspan that ``text_baseline`` raised or lowered."""
    try:
        rise = float(node.get(SHIFT) or 0.0)
    except ValueError:
        return None
    return rise_percent(rise, font_size_px(node), SCRIPT_AUTO_SHRINK) if rise else None


_RIGHT_TO_LEFT = re.compile("[\u0590-\u08ff\ufb1d-\ufdcf\ufdf0-\ufdff\ufe70-\ufefc]")  # Hebrew, Arabic and their presentation forms
_VERTICAL_MODES = ("tb", "tb-rl", "tb-lr", "vertical-rl", "vertical-lr", "sideways-rl", "sideways-lr")
_ORIENTATIONS = {"upright": "wordArtVert", "sideways": "vert", "sideways-right": "vert"}


def paragraph_plan(text: etree._Element) -> ParagraphPlan:
    """The paragraph and frame properties of a text that svg2ooxml gets wrong.

    * Direction: SVG aligns by ``text-anchor`` and ``direction`` alone. svg2ooxml marks every text that holds Hebrew
      or Arabic as right-to-left and mirrors its alignment, although it places the frame for the SVG's direction.
    * A vertical ``writing-mode`` runs top to bottom, whatever the side its lines would stack on; the frame is
      stood up after conversion (``text_runs``). ``text-orientation`` chooses how the letters stand.
    """
    direction = (inherited(text, "direction") or "ltr").strip().lower()
    mode = (inherited(text, "writing-mode") or "").strip().lower()
    vertical = None
    if mode in _VERTICAL_MODES:
        vertical = "vert" if mode.startswith("sideways") else _ORIENTATIONS.get((inherited(text, ORIENTATION) or "").strip().lower(), "eaVert")
    if direction != "rtl" and vertical is None and bidi_mode(text) != "plaintext" and not any(_RIGHT_TO_LEFT.search(slot.characters) for slot in slots(text)):
        return EMPTY_PARAGRAPH
    backwards = direction == "rtl"
    anchor = (inherited(text, "text-anchor") or "start").strip().lower()
    align = {"middle": "ctr", "end": "l" if backwards else "r"}.get(anchor, "r" if backwards else "l")
    flagged = backwards
    if bidi_mode(text) == "plaintext":  # the paragraph runs as its first strong character does; the anchor still follows direction
        first = first_strong_is_rtl("".join(slot.characters for slot in slots(text)))
        flagged = backwards if first is None else first
    return ParagraphPlan(align=align, right_to_left=flagged, vertical=vertical)


def _strip_reserved(text: etree._Element) -> None:
    """Take the reserved characters out of a text whose glyphs are placed one by one (no mark can be written there)."""
    for slot in slots(text):
        if any(character in slot.characters for character in RESERVED):
            slot.write("".join(character for character in slot.characters if character not in RESERVED))


def encode_texts(root: etree._Element) -> EncodeStats:
    """Mark every text whose runs or paragraph need a correction after conversion.

    Args:
        root: The parsed SVG, after every other text rewrite.

    Returns:
        How many texts and runs were marked.
    """
    marked = planned = 0
    table = PlanTable()
    for text in texts(root):
        if positions_glyphs(text):
            _strip_reserved(text)
            continue
        filled: List[Tuple[Slot, RunPlan]] = [(slot, run_plan(slot)) for slot in slots(text) if slot.characters]
        paragraph = paragraph_plan(text)
        plain = paragraph == EMPTY_PARAGRAPH and all(plan == EMPTY_RUN for _, plan in filled)
        changed = False
        for index, (slot, plan) in enumerate(filled):
            mark = "" if plain else table.mark(plan, paragraph if index == 0 else EMPTY_PARAGRAPH)
            characters = mark + protect(slot.characters)  # the white space is final (``text_space``): the converter must not touch it
            changed = changed or characters != slot.characters
            slot.write(characters)
            planned += plan != EMPTY_RUN
        drop_attribute(text, UNICODE_BIDI)
        if (inherited(text, "direction") or "").strip().lower() == "rtl" and text.get("direction") is None:
            text.set("direction", "rtl")  # the converter places the frame for the direction it finds on the text itself
            changed = True
        for node in text.iter():
            drop_attribute(node, XML_SPACE)  # nothing is left for the converter to preserve or collapse
            for name in CONSUMED:
                changed = drop_attribute(node, name) or changed
        marked += changed
    logger.debug("text marks: %d texts, %d runs with a plan", marked, planned)
    return EncodeStats(marked, planned, table.plans if marked else ())
