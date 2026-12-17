"""Correct the text boxes svg2ooxml 0.8.2 writes.

* A rotated text keeps its anchor but loses its rotation. ``text`` passes the
  rotation along in the shape description; here the box is turned about its
  anchor and the tag removed.
* svg2ooxml writes ``xml:space="preserve"`` on the ``a:t`` of a run with leading or
  trailing white space. ECMA-376 gives ``a:t`` no attributes, so it is removed; the
  white space stays in the element text.
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

from lxml import etree

from .text import ROTATION_TAG
from .text_xml import child, number, parent_of

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
GROUP, SHAPE_PROPERTIES = f"{{{P_NS}}}grpSp", f"{{{P_NS}}}spPr"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
FULL_TURN = 21_600_000  # DrawingML angles are 60000ths of a degree


def _frame(shape: etree._Element) -> Optional[Tuple[float, float, float, float]]:
    """Offset and extent of a shape in its parent's coordinates."""
    off, ext = shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm/{{{A_NS}}}off"), shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm/{{{A_NS}}}ext")
    if off is None or ext is None:
        return None
    return number(off, "x"), number(off, "y"), number(ext, "cx"), number(ext, "cy")


def strip_text_space_attributes(root: etree._Element) -> int:
    """Remove ``xml:space`` from every ``a:t``, which the schema forbids. Returns elements changed."""
    changed = 0
    for holder in root.iter(f"{{{A_NS}}}t"):
        if XML_SPACE in holder.attrib:
            del holder.attrib[XML_SPACE]
            changed += 1
    return changed


def _strip_leaked_tag(shape: etree._Element, description: str) -> None:
    """Remove the rotation tag from a text box's own text and take its width back out of the box.

    The converter copies a ``<title>`` into the shape description and also into the
    text (as a run of its own or glued in front of the real text); it sizes the box by character count, so the width
    is scaled back by the share of characters that remain, about the paragraph's
    alignment point.
    """
    total = remaining = 0
    leaked = False
    for run in list(shape.iter(f"{{{A_NS}}}r")):
        holder = run.find(f"{{{A_NS}}}t")
        text = (holder.text or "") if holder is not None else ""
        total += len(text)
        if description in text:
            # The tag arrives as a run of its own or glued in front of the real text.
            leaked = True
            before, _, after = text.partition(description)
            text = before + after.lstrip()
            if text.strip() and holder is not None:
                holder.text = text
            else:
                parent_of(run).remove(run)
                text = ""
        remaining += len(text)
    xfrm = shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm")
    if not leaked or not total or not remaining or xfrm is None:
        return
    off, ext = xfrm.find(f"{{{A_NS}}}off"), xfrm.find(f"{{{A_NS}}}ext")
    if off is None or ext is None:
        return
    old_width = number(ext, "cx")
    new_width = old_width * remaining / total
    paragraph = shape.find(f".//{{{A_NS}}}pPr")
    alignment = (paragraph.get("algn") if paragraph is not None else None) or "l"
    shift = {"ctr": (old_width - new_width) / 2, "r": old_width - new_width}.get(alignment, 0.0)
    off.set("x", str(round(number(off, "x") + shift)))
    ext.set("cx", str(round(new_width)))


def _to_slide(shape: etree._Element) -> Optional[Tuple[float, float, float, float]]:
    """How a shape's coordinates map to slide coordinates: (scale x, scale y, shift x, shift y).

    A shape inside groups is expressed in the innermost group's child space.
    """
    scale_x = scale_y = 1.0
    shift_x = shift_y = 0.0
    for group in shape.iterancestors(GROUP):
        xfrm = group.find(f"{{{P_NS}}}grpSpPr/{{{A_NS}}}xfrm")
        if xfrm is None:
            continue
        found = [xfrm.find(f"{{{A_NS}}}{name}") for name in ("off", "ext", "chOff", "chExt")]
        parts = [part for part in found if part is not None]
        if len(parts) != len(found) or xfrm.get("rot"):
            return None
        off, ext, child_off, child_ext = parts
        child_width, child_height = number(child_ext, "cx"), number(child_ext, "cy")
        if child_width <= 0 or child_height <= 0:
            return None
        step_x, step_y = number(ext, "cx") / child_width, number(ext, "cy") / child_height
        shift_x = number(off, "x") + (shift_x - number(child_off, "x")) * step_x
        shift_y = number(off, "y") + (shift_y - number(child_off, "y")) * step_y
        scale_x, scale_y = scale_x * step_x, scale_y * step_y
    return scale_x, scale_y, shift_x, shift_y


def apply_text_rotations(root: etree._Element) -> int:
    """Rotate every text box whose description carries a rotation written by ``text``."""
    extent = root.find(f".//{{{P_NS}}}spTree/{{{P_NS}}}grpSpPr/{{{A_NS}}}xfrm/{{{A_NS}}}ext")
    rotated = 0
    for name in root.iter(f"{{{P_NS}}}cNvPr"):
        description = name.get("descr") or ""
        if not description.startswith(ROTATION_TAG + ":"):
            continue
        del name.attrib["descr"]
        shape = parent_of(parent_of(name))
        _strip_leaked_tag(shape, description)
        frame, mapping = _frame(shape), _to_slide(shape)
        try:
            angle, anchor_x, anchor_y = (float(value) for value in description.split(":")[1:4])
        except ValueError:
            continue
        if frame is None or extent is None or mapping is None:
            continue
        scale_x, scale_y, shift_x, shift_y = mapping
        anchor = (anchor_x * number(extent, "cx"), anchor_y * number(extent, "cy"))
        # Work in slide coordinates: turn the box centre about the anchor, then go back to the shape's own space.
        centre = ((frame[0] + frame[2] / 2) * scale_x + shift_x - anchor[0], (frame[1] + frame[3] / 2) * scale_y + shift_y - anchor[1])
        cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        turned = (anchor[0] + centre[0] * cos - centre[1] * sin, anchor[1] + centre[0] * sin + centre[1] * cos)
        xfrm = shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm")
        off = child(xfrm, f"{{{A_NS}}}off")
        if xfrm is None or off is None:
            continue
        off.set("x", str(round((turned[0] - shift_x) / scale_x - frame[2] / 2)))
        off.set("y", str(round((turned[1] - shift_y) / scale_y - frame[3] / 2)))
        xfrm.set("rot", str(round(angle % 360.0 * 60000) % FULL_TURN))
        rotated += 1
    return rotated
