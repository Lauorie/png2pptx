"""Count what is on the first slide of a PPTX and locate its text boxes."""
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import List, Optional, Tuple

from lxml import etree

from .facts import Inventory, TextFact

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
Affine = Tuple[float, float, float, float]  # x' = sx * x + tx, y' = sy * y + ty


def _numbers(node: Optional[etree._Element], first: str, second: str) -> Optional[Tuple[float, float]]:
    if node is None or node.get(first) is None or node.get(second) is None:
        return None
    return float(node.get(first)), float(node.get(second))


def _group_transform(group: etree._Element, outer: Affine) -> Affine:
    """The mapping from a group's child coordinates to slide coordinates."""
    xfrm = group.find(f"{P}grpSpPr/{A}xfrm")
    if xfrm is None:
        return outer
    off, ext = _numbers(xfrm.find(f"{A}off"), "x", "y"), _numbers(xfrm.find(f"{A}ext"), "cx", "cy")
    child_off, child_ext = _numbers(xfrm.find(f"{A}chOff"), "x", "y"), _numbers(xfrm.find(f"{A}chExt"), "cx", "cy")
    if not (off and ext and child_off and child_ext) or child_ext[0] == 0 or child_ext[1] == 0:
        return outer
    sx, sy = ext[0] / child_ext[0], ext[1] / child_ext[1]
    tx, ty = off[0] - child_off[0] * sx, off[1] - child_off[1] * sy
    return outer[0] * sx, outer[1] * sy, outer[0] * tx + outer[2], outer[1] * ty + outer[3]


def _frame(shape: etree._Element, transform: Affine, slide: Tuple[float, float]) -> Optional[Tuple[float, float, float, float]]:
    xfrm = shape.find(f"{P}spPr/{A}xfrm")
    off = _numbers(xfrm.find(f"{A}off") if xfrm is not None else None, "x", "y")
    ext = _numbers(xfrm.find(f"{A}ext") if xfrm is not None else None, "cx", "cy")
    if not off or not ext:
        return None
    sx, sy, tx, ty = transform
    left, top = sx * off[0] + tx, sy * off[1] + ty
    right, bottom = left + sx * ext[0], top + sy * ext[1]
    return left / slide[0], top / slide[1], right / slide[0], bottom / slide[1]


def _walk(parent: etree._Element, transform: Affine, slide: Tuple[float, float], out: dict) -> None:
    for node in parent:
        if node.tag == f"{P}grpSp":
            _walk(node, _group_transform(node, transform), slide, out)
        elif node.tag == f"{P}pic":
            out["pictures"] += 1
        elif node.tag in (f"{P}sp", f"{P}cxnSp"):
            out["shapes"] += 1
            text = "".join(run.text or "" for run in node.iter(f"{A}t"))
            for paragraph in node.iter(f"{A}p"):
                line = ""
                for piece in paragraph.iter(f"{A}t", f"{A}br"):
                    if piece.tag == f"{A}br":
                        out["paragraphs"].append(line)
                        line = ""
                    else:
                        line += piece.text or ""
                out["paragraphs"].append(line)
            if text.strip():
                frame = _frame(node, transform, slide)
                out["texts"].append(TextFact(text, frame if frame else (0.0, 0.0, 0.0, 0.0)))


def inventory(pptx: Path) -> Inventory:
    """Count shapes and pictures of the first slide and list its text boxes (frames as canvas fractions).

    Raises:
        KeyError: When the package has no first slide or presentation part.
        zipfile.BadZipFile: When the file is not a zip package.
    """
    with zipfile.ZipFile(pptx) as package:
        slide = etree.fromstring(package.read("ppt/slides/slide1.xml"))
        presentation = etree.fromstring(package.read("ppt/presentation.xml"))
    size = _numbers(presentation.find(f"{P}sldSz"), "cx", "cy")
    if not size:
        raise KeyError("ppt/presentation.xml has no sldSz")
    found: dict = {"shapes": 0, "pictures": 0, "texts": [], "paragraphs": []}
    tree = slide.find(f"{P}cSld/{P}spTree")
    if tree is not None:
        _walk(tree, (1.0, 1.0, 0.0, 0.0), size, found)
    texts: List[TextFact] = found["texts"]
    return Inventory(native_shapes=found["shapes"], pictures=found["pictures"], text_boxes=tuple(texts),
                     paragraphs=tuple(line for line in found["paragraphs"] if line.strip()))
