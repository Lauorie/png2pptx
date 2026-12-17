"""Read the text boxes of a converted slide back as plain numbers, for the text feature tests.

Everything is in SVG pixels of a 9525-EMU-per-px slide, resolved through any ``p:grpSp`` the box sits in
(group rotation is not expected for text). Font sizes are kept in DrawingML points (``sz`` / 100). The helpers
only read; expected values are always written in the tests from the SVG.
"""
from __future__ import annotations

import math
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from lxml import etree

from acceptance.validate_xsd import validate
from conftest import A, P, svg_document
from svgpptx import Converter

EMU = 9525.0
ASCENT = 0.8        # converter convention: box top = baseline y - 0.8 em (Chromium's Arial ascent is 0.9 em)
LINE_HEIGHT = 1.5   # converter convention: box height = 1.5 em
Point = Tuple[float, float]


@dataclass(frozen=True)
class Run:
    """One ``a:r``: its characters and the properties DrawingML states for it."""

    text: str
    size_pt: Optional[float]
    bold: bool
    italic: bool
    underline: Optional[str]
    strike: Optional[str]
    baseline: Optional[int]
    spacing: Optional[int]
    cap: Optional[str]
    colour: Optional[str]
    alpha: Optional[int]
    latin: Optional[str]
    east_asian: Optional[str]
    has_gradient: bool
    outline_px: Optional[float]
    outline_colour: Optional[str]
    no_fill: bool = False


@dataclass(frozen=True)
class Box:
    """One text shape: frame in slide px, body properties, alignment and runs."""

    x: float
    y: float
    w: float
    h: float
    rot: float            # clockwise degrees, 0..360
    wrap: Optional[str]
    anchor: Optional[str]
    vert: Optional[str]
    insets: Tuple[int, int, int, int]
    algn: Optional[str]
    rtl: Optional[str]
    runs: Tuple[Run, ...]
    lines: int = 1        # paragraphs plus a:br breaks
    warp: Optional[str] = None
    element: Optional[etree._Element] = field(default=None, compare=False, repr=False)

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)

    @property
    def centre(self) -> Point:
        return self.x + self.w / 2, self.y + self.h / 2

    def anchor_point(self, anchor: str = "start", size_px: float = 16.0) -> Point:
        """Where the text's (x, y) lands, in slide px, for a box of any rotation: the box's alignment edge on the baseline.

        ``anchor`` is the SVG text-anchor. The baseline sits ``ASCENT`` em below the box's top edge; the point is taken
        along the box's own (rotated) axes and mapped about the box centre.
        """
        along = {"start": -self.w / 2, "middle": 0.0, "end": self.w / 2}[anchor]
        down = ASCENT * size_px - self.h / 2
        angle = math.radians(self.rot)
        cx, cy = self.centre
        return cx + along * math.cos(angle) - down * math.sin(angle), cy + along * math.sin(angle) + down * math.cos(angle)


def _runs(shape: etree._Element) -> Tuple[Run, ...]:
    found: List[Run] = []
    for run in shape.iter(f"{A}r"):
        props = run.find(f"{A}rPr")
        holder = run.find(f"{A}t")
        props = props if props is not None else etree.Element("none")
        colour = props.find(f"{A}solidFill/{A}srgbClr")
        alpha = colour.find(f"{A}alpha") if colour is not None else None
        outline = props.find(f"{A}ln")
        outline_colour = outline.find(f"{A}solidFill/{A}srgbClr") if outline is not None else None
        latin, east = props.find(f"{A}latin"), props.find(f"{A}ea")
        size = props.get("sz")
        found.append(Run(
            holder.text or "" if holder is not None else "", int(size) / 100 if size else None, props.get("b") == "1", props.get("i") == "1",
            props.get("u"), props.get("strike"), int(props.get("baseline")) if props.get("baseline") else None,
            int(props.get("spc")) if props.get("spc") else None, props.get("cap"), colour.get("val") if colour is not None else None,
            int(alpha.get("val")) if alpha is not None else None, latin.get("typeface") if latin is not None else None,
            east.get("typeface") if east is not None else None, props.find(f"{A}gradFill") is not None,
            int(outline.get("w")) / EMU if outline is not None and outline.get("w") else None,
            outline_colour.get("val") if outline_colour is not None else None, props.find(f"{A}noFill") is not None))
    return tuple(found)


def _slide_frame(shape: etree._Element) -> Tuple[float, float, float, float]:
    xfrm = shape.find(f"{P}spPr/{A}xfrm")
    off, ext = xfrm.find(f"{A}off"), xfrm.find(f"{A}ext")
    x, y, w, h = float(off.get("x")), float(off.get("y")), float(ext.get("cx")), float(ext.get("cy"))
    for group in shape.iterancestors(f"{P}grpSp"):
        gx = group.find(f"{P}grpSpPr/{A}xfrm")
        if gx is None:
            continue
        g_off, g_ext, c_off, c_ext = (gx.find(f"{A}{name}") for name in ("off", "ext", "chOff", "chExt"))
        sx, sy = float(g_ext.get("cx")) / float(c_ext.get("cx")), float(g_ext.get("cy")) / float(c_ext.get("cy"))
        x = float(g_off.get("x")) + (x - float(c_off.get("x"))) * sx
        y = float(g_off.get("y")) + (y - float(c_off.get("y"))) * sy
        w, h = w * sx, h * sy
    return x / EMU, y / EMU, w / EMU, h / EMU


def boxes(root: etree._Element) -> List[Box]:
    """Every shape of the slide that carries characters, in document order."""
    found: List[Box] = []
    for shape in root.iter(f"{P}sp"):
        body = shape.find(f"{P}txBody")
        runs = _runs(shape)
        if body is None or not any(run.text.strip() for run in runs):
            continue
        x, y, w, h = _slide_frame(shape)
        props = body.find(f"{A}bodyPr")
        paragraph = body.find(f"{A}p/{A}pPr")
        rot = int(shape.find(f"{P}spPr/{A}xfrm").get("rot") or 0) / 60000.0
        warp = props.find(f"{A}prstTxWarp")
        found.append(Box(
            x, y, w, h, rot, props.get("wrap"), props.get("anchor"), props.get("vert"),
            tuple(int(props.get(k) or 0) for k in ("lIns", "tIns", "rIns", "bIns")),
            paragraph.get("algn") if paragraph is not None else None, paragraph.get("rtl") if paragraph is not None else None, runs,
            len(list(body.iter(f"{A}p"))) + len(list(body.iter(f"{A}br"))), warp.get("prst") if warp is not None else None, shape))
    return found


def only_box(root: etree._Element) -> Box:
    """The one text box of a slide."""
    found = boxes(root)
    assert len(found) == 1, [box.text for box in found]
    return found[0]


def px(points: float) -> float:
    """DrawingML points as SVG px (a px is 0.75 pt)."""
    return points / 0.75


def xsd_findings(converter: Converter, folder: Path, body: str) -> List[object]:
    """Convert SVG content and validate the package against the ECMA-376 schemas; the findings (none for a valid package)."""
    target = folder / "xsd.pptx"
    result = converter.convert_text(svg_document(body), target)
    assert result.ok, result.error_message
    return list(validate(target))
