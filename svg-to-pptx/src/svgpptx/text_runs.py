"""Read the marks of ``text_marks`` back out of a slide and write what they ask for (the first text step of the postprocessing).

Every ``a:r`` whose characters hold a mark is split at the marks; each piece becomes a run with a copy of the
run properties svg2ooxml wrote, corrected by its ``RunPlan``. A ``ParagraphPlan`` corrects the paragraph. The
frame width, which the converter estimated from the number of characters including the marks, is scaled back
about the paragraph's alignment point.
"""
from __future__ import annotations

import logging
from copy import deepcopy
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from lxml import etree

from .text_marks import BIDI_CONTROLS, EMPTY, EMPTY_RUN, ESC, ParagraphPlan, Piece, Plan, RunPlan, decode, has_marks
from .text_spacing import spacing_attribute
from .text_xml import drop_attribute, number, parent_of

logger = logging.getLogger(__name__)
# PowerPoint and LibreOffice draw a run with a baseline shift at roughly this share of its nominal size.
SCRIPT_AUTO_SHRINK = 0.62
LINE_ASCENT, LINE_HEIGHT = 0.8, 1.5  # svg2ooxml's frame of a line: top 0.8 em above the baseline, 1.5 em high
DEFAULT_SIZE = 1800
FULL_ALPHA = 100_000
MAX_SIZE = 400_000  # ST_TextFontSize  # what PowerPoint uses for a run without sz, in hundredths of a point

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
A, P = f"{{{A_NS}}}", f"{{{P_NS}}}"
# The children of a:rPr in schema order (CT_TextCharacterProperties).
_RUN_CHILDREN = ("ln", "noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill", "effectLst", "effectDag", "highlight",
                 "uLnTx", "uLn", "uFillTx", "uFill", "latin", "ea", "cs", "sym", "hlinkClick", "hlinkMouseOver", "rtl", "extLst")
_FILLS = ("noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill")


@dataclass(frozen=True)
class MarkFixes:
    """What ``apply_text_marks`` changed in one slide."""

    runs_decoded: int = 0      # runs whose characters held a mark or a protected character
    runs_planned: int = 0      # runs whose properties were corrected from a mark
    east_asian_runs: int = 0   # runs given an a:ea typeface
    script_runs: int = 0       # runs raised or lowered from the baseline (sub- and superscripts)


def _put(properties: etree._Element, name: str) -> etree._Element:
    """The child ``a:<name>`` of run properties, created at its place in the schema's order."""
    found = properties.find(f"{A}{name}")
    if found is not None:
        return found
    order = _RUN_CHILDREN.index(name)
    position = 0
    for index, child in enumerate(properties):
        local = etree.QName(child).localname
        if local in _RUN_CHILDREN and _RUN_CHILDREN.index(local) < order:
            position = index + 1
    created = etree.Element(f"{A}{name}")
    properties.insert(position, created)
    return created


def _flag(properties: etree._Element, name: str, value: str, default: str) -> None:
    """Set an attribute of ``a:rPr``, or remove it when the value is the schema's default."""
    if value == default:
        drop_attribute(properties, name)
    else:
        properties.set(name, value)


def _set_alpha(holder: etree._Element, alpha: int) -> None:
    """Write the opacity of the fill directly inside ``holder`` (``a:rPr`` or ``a:ln``).

    A solid colour gets exactly ``alpha``, replacing what svg2ooxml wrote (it knows the text's own ``opacity`` only).
    The stops of a gradient carry their ``stop-opacity`` alone, so each is multiplied by ``alpha``.
    """
    for colour in holder.findall(f"{A}solidFill/*"):
        for old in colour.findall(f"{A}alpha"):
            colour.remove(old)
        etree.SubElement(colour, f"{A}alpha").set("val", str(alpha))
    for colour in holder.findall(f"{A}gradFill/{A}gsLst/{A}gs/*"):
        stops = colour.findall(f"{A}alpha")
        own = int(stops[0].get("val") or FULL_ALPHA) if stops else FULL_ALPHA
        for old in stops:
            colour.remove(old)
        etree.SubElement(colour, f"{A}alpha").set("val", str(round(own * alpha / FULL_ALPHA)))


def _apply_run(properties: etree._Element, plan: RunPlan) -> None:
    """Write one run's plan on its ``a:rPr``."""
    if plan.spacing is not None:
        size = float(properties.get("sz") or DEFAULT_SIZE)
        spacing = spacing_attribute(plan.spacing, size)
        if spacing:
            properties.set("spc", str(spacing))
        else:
            drop_attribute(properties, "spc")
    if plan.baseline:
        properties.set("baseline", str(plan.baseline))
        if properties.get("sz"):
            # A renderer draws a shifted run smaller; the run carries its real size, so it is written larger by the same share.
            properties.set("sz", str(min(MAX_SIZE, round(number(properties, "sz") / SCRIPT_AUTO_SHRINK))))
    if plan.cap is not None:
        _flag(properties, "cap", plan.cap, "none")
    if plan.underline is not None:
        _flag(properties, "u", plan.underline, "none")
    if plan.strike is not None:
        _flag(properties, "strike", "sngStrike" if plan.strike else "noStrike", "noStrike")
    if plan.underline_colour and plan.underline not in (None, "none"):
        holder = _put(properties, "uFill")
        for old in list(holder):
            holder.remove(old)
        colour = etree.SubElement(etree.SubElement(holder, f"{A}solidFill"), f"{A}srgbClr")
        colour.set("val", plan.underline_colour)
        if plan.underline_alpha is not None:
            etree.SubElement(colour, f"{A}alpha").set("val", str(plan.underline_alpha))
    if plan.language:
        properties.set("lang", plan.language)
    if plan.alpha is not None:
        _set_alpha(properties, plan.alpha)
    if plan.outline_alpha is not None:
        for outline in properties.findall(f"{A}ln"):
            _set_alpha(outline, plan.outline_alpha)
    if plan.complex_script:
        _put(properties, "cs").set("typeface", plan.complex_script)
    if plan.hidden:
        for old in properties.findall(f"{A}ln"):
            properties.remove(old)
    if plan.no_fill or plan.hidden:
        for name in _FILLS:
            for old in properties.findall(f"{A}{name}"):
                properties.remove(old)
        _put(properties, "noFill")
    if plan.east_asian:
        _put(properties, "ea").set("typeface", plan.east_asian)


def _apply_paragraph(paragraph: etree._Element, plan: ParagraphPlan) -> None:
    """Write a paragraph plan on ``a:pPr`` (created first in the paragraph when missing)."""
    if plan.align is None and plan.right_to_left is None:
        return  # (a vertical plan always carries an alignment)
    properties = paragraph.find(f"{A}pPr")
    if properties is None:
        properties = etree.Element(f"{A}pPr")
        paragraph.insert(0, properties)
    if plan.align is not None:
        properties.set("algn", plan.align)
    if plan.right_to_left is True:
        properties.set("rtl", "1")
    elif plan.right_to_left is False:
        drop_attribute(properties, "rtl")


def _rescale(shape: etree._Element, before: int, after: int) -> None:
    """Scale a frame's width by the share of characters that remain, keeping the paragraph's alignment point."""
    xfrm = shape.find(f"{P}spPr/{A}xfrm")
    off, ext = (xfrm.find(f"{A}{name}") for name in ("off", "ext")) if xfrm is not None else (None, None)
    if off is None or ext is None or before <= 0 or after <= 0 or before == after:
        return
    old = number(ext, "cx")
    new = old * after / before
    properties = shape.find(f".//{A}pPr")
    alignment = (properties.get("algn") if properties is not None else None) or "l"
    shift = {"ctr": (old - new) / 2, "r": old - new}.get(alignment, 0.0)
    off.set("x", str(round(number(off, "x") + shift)))
    ext.set("cx", str(round(new)))


def _stand_up(shape: etree._Element, vertical: str) -> None:
    """Turn the frame of a line into the frame of a column that runs top to bottom from the same anchor point.

    svg2ooxml laid the text out as a horizontal line: left edge (centre, right edge) on x, top 0.8 em above y,
    1.5 em high. A browser centres a vertical line on x and starts (centres, ends) it at y. The column is as wide
    as the line was high and as long as the line was wide, and the line is centred in it (``anchor="ctr"``).
    """
    xfrm = shape.find(f"{P}spPr/{A}xfrm")
    body = shape.find(f"{P}txBody/{A}bodyPr")
    off, ext = (xfrm.find(f"{A}{name}") for name in ("off", "ext")) if xfrm is not None else (None, None)
    if off is None or ext is None or body is None:
        return
    left, top, length, height = (number(node, name) for node, name in ((off, "x"), (off, "y"), (ext, "cx"), (ext, "cy")))
    properties = shape.find(f".//{A}pPr")
    share = {"ctr": 0.5, "r": 1.0}.get((properties.get("algn") if properties is not None else None) or "l", 0.0)
    x, y = left + share * length, top + height * LINE_ASCENT / LINE_HEIGHT
    off.set("x", str(round(x - height / 2.0)))
    off.set("y", str(round(y - share * length)))
    ext.set("cx", str(round(height)))
    ext.set("cy", str(round(length)))
    body.set("vert", vertical)
    body.set("anchor", "ctr")


Box = Tuple[float, float, float, float]  # left, top, right, bottom


def _xfrm(node: etree._Element) -> Optional[etree._Element]:
    """The ``a:xfrm`` of a shape, picture, connector or group."""
    for holder in ("spPr", "grpSpPr"):
        found = node.find(f"{P}{holder}/{A}xfrm")
        if found is not None:
            return found
    return None


def _pair(xfrm: etree._Element, name: str, first: str, second: str) -> Optional[Tuple[float, float]]:
    part = xfrm.find(f"{A}{name}")
    return None if part is None else (number(part, first), number(part, second))


def _children_box(group: etree._Element) -> Optional[Box]:
    """The union of the frames of a group's children, in the group's child coordinates."""
    boxes = []
    for child in group:
        xfrm = _xfrm(child) if isinstance(child.tag, str) else None
        off, ext = (_pair(xfrm, "off", "x", "y"), _pair(xfrm, "ext", "cx", "cy")) if xfrm is not None else (None, None)
        if off is not None and ext is not None:
            boxes.append((off[0], off[1], off[0] + ext[0], off[1] + ext[1]))
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))


def _child_space(group: etree._Element) -> Optional[Box]:
    xfrm = _xfrm(group)
    off, ext = (_pair(xfrm, "chOff", "x", "y"), _pair(xfrm, "chExt", "cx", "cy")) if xfrm is not None else (None, None)
    return None if off is None or ext is None else (off[0], off[1], off[0] + ext[0], off[1] + ext[1])


def _hugs_children(group: etree._Element) -> bool:
    """True when a group's child space is exactly the union of its children's frames (how svg2ooxml sizes its groups)."""
    space, box = _child_space(group), _children_box(group)
    return space is not None and box is not None and all(abs(a - b) <= 1 for a, b in zip(space, box, strict=True))


def _refit(group: etree._Element) -> None:
    """Shrink a group's box to its children again, without moving any child on the slide."""
    xfrm, space, box = _xfrm(group), _child_space(group), _children_box(group)
    off, ext = (_pair(xfrm, "off", "x", "y"), _pair(xfrm, "ext", "cx", "cy")) if xfrm is not None else (None, None)
    if xfrm is None or space is None or box is None or off is None or ext is None or space[2] <= space[0] or space[3] <= space[1]:
        return
    scale_x, scale_y = ext[0] / (space[2] - space[0]), ext[1] / (space[3] - space[1])
    values = {"off": (off[0] + (box[0] - space[0]) * scale_x, off[1] + (box[1] - space[1]) * scale_y),
              "ext": ((box[2] - box[0]) * scale_x, (box[3] - box[1]) * scale_y),
              "chOff": (box[0], box[1]), "chExt": (box[2] - box[0], box[3] - box[1])}
    for name, (first, second) in values.items():
        keys = ("x", "y") if name.endswith("ff") else ("cx", "cy")
        part = xfrm.find(f"{A}{name}")
        if part is None:
            continue
        part.set(keys[0], str(round(first)))
        part.set(keys[1], str(round(second)))


def _split(run: etree._Element, pieces: List[Tuple[Piece, Optional[RunPlan]]]) -> List[etree._Element]:
    """Replace one run by a run per piece that has characters; returns the new runs in order."""
    parent = parent_of(run)
    made: List[etree._Element] = []
    position = parent.index(run)
    for piece, plan in pieces:
        if not piece.text:
            continue
        copy = deepcopy(run)
        copy.tail = None
        holder = copy.find(f"{A}t")
        if holder is None:
            continue
        holder.text = piece.text
        if plan is not None and plan != EMPTY_RUN:
            properties = copy.find(f"{A}rPr")
            if properties is None:
                properties = etree.Element(f"{A}rPr")
                copy.insert(0, properties)
            _apply_run(properties, plan)
        made.append(copy)
    for offset, copy in enumerate(made):
        parent.insert(position + offset, copy)
    if made:
        made[-1].tail = run.tail
    parent.remove(run)
    return made


def _lookup(plans: Sequence[Plan], index: Optional[int]) -> Plan:
    """The plans a piece refers to; the empty plan for a piece without mark or with an index outside the table."""
    if index is None:
        return EMPTY
    if not 0 <= index < len(plans):
        logger.warning("text mark %d is not in the plan table (%d entries)", index, len(plans))
        return EMPTY
    return plans[index]


def apply_text_marks(root: etree._Element, plans: Sequence[Plan] = ()) -> MarkFixes:
    """Decode every mark of a slide: split the runs, correct their properties, restore the protected characters.

    Args:
        root: The slide.
        plans: The plan table the marks index (``PrepareStats.text_plans``).

    Returns:
        Counts of what was changed (all zero for a slide without marks).
    """
    decoded = planned = east_asian = scripts = 0
    marked = [shape for shape in root.iter(f"{P}sp") if any(has_marks(holder.text or "") for holder in shape.iter(f"{A}t"))]
    # Groups the converter sized around frames that the marks made wider; innermost first.
    groups: Dict[etree._Element, int] = {}
    for shape in marked:
        if not any(ESC in (holder.text or "") for holder in shape.iter(f"{A}t")):
            continue  # only stand-ins for spaces: the frame keeps its width
        for depth, group in enumerate(reversed(list(shape.iterancestors(f"{P}grpSp")))):
            if group not in groups and _hugs_children(group):
                groups[group] = depth
    for shape in marked:
        upright: Optional[str] = None
        before = after = -1  # svg2ooxml's width estimate: 0.6 em for every character and for every run boundary
        touched = False
        for run in list(shape.iter(f"{A}r")):
            holder = run.find(f"{A}t")
            raw = (holder.text or "") if holder is not None else ""
            before += len(raw) + 1
            if not has_marks(raw):
                after += len(raw) + 1
                continue
            touched = True
            decoded += 1
            pieces = decode(raw)
            resolved: List[Tuple[Piece, Optional[RunPlan]]] = []
            for piece in pieces:
                run_plan, paragraph_plan = _lookup(plans, piece.plan)
                _apply_paragraph(parent_of(run), paragraph_plan)
                upright = upright or paragraph_plan.vertical
                planned += run_plan != EMPTY_RUN and bool(piece.text)
                east_asian += bool(run_plan.east_asian) and bool(piece.text)
                scripts += bool(run_plan.baseline) and bool(piece.text)
                resolved.append((piece, run_plan if piece.plan is not None else None))
            after += sum(1 for piece in pieces for character in piece.text if character not in BIDI_CONTROLS) + 1  # formatting characters take no room
            _split(run, resolved)
        if touched:
            _rescale(shape, before, after)
        if upright is not None:
            _stand_up(shape, upright)
    for group in sorted(groups, key=lambda item: -groups[item]):
        _refit(group)
    return MarkFixes(decoded, planned, east_asian, scripts)
