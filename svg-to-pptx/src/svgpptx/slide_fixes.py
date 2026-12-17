"""Correct what svg2ooxml 0.8.2 gets wrong inside a slide.

Every correction is applied only when a probe conversion (``PROBE_SVG``) shows the
installed converter has the defect, so a fixed release switches it off by itself.

* Arrowheads. SVG ``marker-end`` is written as DrawingML ``headEnd``, which is the
  *start* of a line, so arrows point backwards; the arrowhead style is guessed
  badly (a swallow-tail becomes an open arrow, an open arrow a solid one); and
  the marker's outline is drawn a second time as a separate shape, pointing the
  wrong way at line ends. Here the separate outline is used to work out the real
  style and size, the native line end is rewritten on the correct end, and the
  outline is removed. An outline that is no standard arrowhead is kept instead,
  turned the right way, and the native line end is dropped.
* Linear gradients are written with the angle ``90deg - correct``.
* Text rotation and sub/superscripts are lost, and ``a:t`` carries a forbidden
  ``xml:space`` attribute; see ``text_fixes``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from lxml import etree

from .markers import MARKER_TAG
from .text_fixes import apply_text_rotations, strip_text_space_attributes
from .text_marks import Plan
from .text_runs import apply_text_marks

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
SHAPE, GROUP, SHAPE_PROPERTIES = f"{{{P_NS}}}sp", f"{{{P_NS}}}grpSp", f"{{{P_NS}}}spPr"
HEAD, TAIL, LINE = f"{{{A_NS}}}headEnd", f"{{{A_NS}}}tailEnd", f"{{{A_NS}}}ln"
DEFAULT_LINE_EMU = 9525
MIN_ARROW_LINE_EMU = 25400  # PowerPoint and LibreOffice size the arrowhead of a thinner line as if it were 2pt
FULL_TURN, QUARTER_TURN = 21_600_000, 5_400_000  # DrawingML angles are 60000ths of a degree
# A marker outline is a few line widths across and sits on the end of its line.
MARKER_MAX_SIZE_IN_LINE_WIDTHS = 12.0
MARKER_MAX_DISTANCE_IN_LINE_WIDTHS = 8.0
MARKER_SHAPES_PER_END = 2
CURVES = {f"{{{A_NS}}}{name}" for name in ("cubicBezTo", "quadBezTo", "arcTo")}
Point = Tuple[float, float]

PROBE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100" height="100"><defs>'
    '<linearGradient id="h" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#f00"/>'
    '<stop offset="1" stop-color="#00f"/></linearGradient>'
    '<linearGradient id="v" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f00"/>'
    '<stop offset="1" stop-color="#00f"/></linearGradient>'
    '<marker id="m" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
    '<path d="M0 1L9 5L0 9z"/></marker></defs>'
    '<rect x="10" y="10" width="30" height="10" fill="url(#h)"/><rect x="60" y="10" width="30" height="10" fill="url(#v)"/>'
    '<line x1="10" y1="50" x2="90" y2="50" stroke="#000" stroke-width="2" marker-end="url(#m)"/></svg>'
)


@dataclass(frozen=True)
class ConverterQuirks:
    """Defects of the installed converter, read off its conversion of ``PROBE_SVG``."""

    reversed_line_ends: bool
    draws_marker_shapes: bool
    reversed_end_marker_shapes: bool
    mirrored_gradient_angles: bool


@dataclass(frozen=True)
class SlideFixes:
    """What ``fix_slide`` changed."""

    line_ends_fixed: int = 0
    marker_shapes_removed: int = 0
    marker_shapes_kept: int = 0
    gradients_fixed: int = 0
    texts_rotated: int = 0
    script_runs: int = 0
    text_space_attributes_removed: int = 0
    text_runs_decoded: int = 0   # runs that carried a mark of ``text_marks`` (properties or protected spaces)
    text_runs_planned: int = 0   # runs whose properties were corrected from a mark
    east_asian_runs: int = 0     # runs with Chinese, Japanese or Korean characters given an a:ea typeface


def _frame(shape: etree._Element) -> Optional[Tuple[float, float, float, float]]:
    """Offset and extent of a shape in its parent's coordinates."""
    off, ext = shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm/{{{A_NS}}}off"), shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm/{{{A_NS}}}ext")
    if off is None or ext is None:
        return None
    return float(off.get("x")), float(off.get("y")), float(ext.get("cx")), float(ext.get("cy"))


def _path_points(shape: etree._Element) -> List[Point]:
    """Every point of a shape's first custom path, in its parent's coordinates."""
    frame, path = _frame(shape), shape.find(f".//{{{A_NS}}}custGeom//{{{A_NS}}}path")
    if frame is None or path is None:
        return []
    scale_x = frame[2] / float(path.get("w")) if float(path.get("w") or 0) else 1.0
    scale_y = frame[3] / float(path.get("h")) if float(path.get("h") or 0) else 1.0
    return [(frame[0] + float(pt.get("x")) * scale_x, frame[1] + float(pt.get("y")) * scale_y) for pt in path.iter(f"{{{A_NS}}}pt")]


def _distinct(points: List[Point], tolerance: float) -> List[Point]:
    """Points with repeats (a closing point, a doubled vertex) removed."""
    kept: List[Point] = []
    for point in points:
        if all(math.hypot(point[0] - other[0], point[1] - other[1]) > tolerance for other in kept):
            kept.append(point)
    return kept


def _is_marker_shape(candidate: etree._Element, ends: List[Point], line_width: float) -> bool:
    """True for a small text-less shape sitting on one end of the line drawn just before it."""
    frame = _frame(candidate) if candidate.tag == SHAPE else None
    if frame is None or "".join(candidate.itertext()).strip():
        return False
    if max(frame[2], frame[3]) > MARKER_MAX_SIZE_IN_LINE_WIDTHS * line_width:
        return False
    centre = (frame[0] + frame[2] / 2, frame[1] + frame[3] / 2)
    return min(math.hypot(centre[0] - x, centre[1] - y) for x, y in ends) <= MARKER_MAX_DISTANCE_IN_LINE_WIDTHS * line_width


def _description(shape: etree._Element) -> str:
    """The description (alt text) of a shape."""
    name = shape.find(f"{{{P_NS}}}nvSpPr/{{{P_NS}}}cNvPr")
    return (name.get("descr") or "") if name is not None else ""


def _marker_outlines(shape: etree._Element, ends: List[Point], line_width: float, limit: int) -> List[etree._Element]:
    """The marker outlines the converter drew for a line: the shapes right after it.

    A line tagged by ``markers`` shares its tag with exactly its outlines; an
    untagged one falls back to taking small shapes that sit on its ends.
    """
    own, found = _description(shape), []
    tagged = own.startswith(MARKER_TAG + ":")
    candidate = shape.getnext()
    while candidate is not None and candidate.tag == SHAPE:
        if tagged and _description(candidate) != own:
            break
        if not tagged and (len(found) >= limit or not _is_marker_shape(candidate, ends, line_width)):
            break
        found.append(candidate)
        candidate = candidate.getnext()
    return found


def _size_name(ratio: float) -> str:
    """PowerPoint's arrowhead size nearest to a size given in line widths (small 2x, medium 3x, large 5x)."""
    return "sm" if ratio < 2.5 else "med" if ratio < 4.0 else "lg"


def _is_convex(points: List[Point]) -> bool:
    """True when a polygon turns the same way at every vertex."""
    signs = set()
    for index, point in enumerate(points):
        following, after = points[(index + 1) % len(points)], points[(index + 2) % len(points)]
        cross = (following[0] - point[0]) * (after[1] - following[1]) - (following[1] - point[1]) * (after[0] - following[0])
        if abs(cross) > 1e-6:
            signs.add(cross > 0)
    return len(signs) <= 1


def _colour(holder: Optional[etree._Element]) -> Optional[str]:
    """The plain RGB colour of a fill or line element, upper case; None when it has none."""
    colour = holder.find(f"{{{A_NS}}}solidFill/{{{A_NS}}}srgbClr") if holder is not None else None
    return (colour.get("val") or "").upper() if colour is not None else None


def _classify_marker(shape: etree._Element, direction: Point, line_width: float,
                     line_colour: Optional[str]) -> Optional[Dict[str, str]]:
    """The native line-end style a marker outline corresponds to, or None when it is no standard arrowhead.

    A native line end always takes the colour of its line, so an outline of another colour counts as custom.
    """
    points = _path_points(shape)
    properties = shape.find(SHAPE_PROPERTIES)
    if len(points) < 3 or properties is None:
        return None
    own_colour = _colour(properties) or _colour(properties.find(LINE))
    if own_colour is not None and line_colour is not None and own_colour != line_colour:
        return None
    along = [p[0] * direction[0] + p[1] * direction[1] for p in points]
    across = [-p[0] * direction[1] + p[1] * direction[0] for p in points]
    head_length, head_width = max(along) - min(along), max(across) - min(across)
    if head_length <= 0 or head_width <= 0:
        return None
    filled = properties.find(f"{{{A_NS}}}solidFill") is not None or properties.find(f"{{{A_NS}}}gradFill") is not None
    curved = any(element.tag in CURVES for element in shape.iter())
    corners = _distinct(points, 0.02 * max(head_length, head_width))
    kind: Optional[str] = None
    if curved:
        kind = "oval" if filled and 0.6 < head_length / head_width < 1.67 else None
    elif not filled:
        kind = "arrow" if len(corners) == 3 else None
    elif len(corners) == 3:
        kind = "triangle"
    elif len(corners) == 4 and not _is_convex(corners):
        kind = "stealth"
    elif len(corners) == 4:
        middle_along, middle_across = (max(along) + min(along)) / 2, (max(across) + min(across)) / 2
        on_axis = sum(abs(-p[0] * direction[1] + p[1] * direction[0] - middle_across) < 0.2 * head_width for p in corners)
        on_waist = sum(abs(p[0] * direction[0] + p[1] * direction[1] - middle_along) < 0.2 * head_length for p in corners)
        kind = "diamond" if on_axis == 2 and on_waist == 2 else None
    if kind is None:
        return None
    sizing_width = max(line_width, MIN_ARROW_LINE_EMU)
    return {"type": kind, "w": _size_name(head_width / sizing_width), "len": _size_name(head_length / sizing_width)}


def _drop_inherited_stroke(outline: etree._Element, line: etree._Element) -> None:
    """Remove the border a filled marker outline wrongly took over from its line.

    SVG marker content does not inherit the stroke of the line that uses it, but the
    converter strokes every outline like the line (a black head on a red line gets a
    red border). An outline without fill is left alone: its stroke is all it has.
    """
    properties = outline.find(SHAPE_PROPERTIES)
    border = properties.find(LINE) if properties is not None else None
    if border is None or _colour(properties) is None:
        return
    if _colour(border) == _colour(line) and border.get("w") == line.get("w"):
        for child in list(border):
            border.remove(child)
        etree.SubElement(border, f"{{{A_NS}}}noFill")


def _turn_around(shape: etree._Element, anchor: Point) -> None:
    """Rotate a shape half a turn about a point (undoes the converter's backwards end marker)."""
    frame = _frame(shape)
    xfrm = shape.find(f"{SHAPE_PROPERTIES}/{{{A_NS}}}xfrm")
    off = xfrm.find(f"{{{A_NS}}}off")
    off.set("x", str(round(2 * anchor[0] - frame[0] - frame[2])))
    off.set("y", str(round(2 * anchor[1] - frame[1] - frame[3])))
    xfrm.set("rot", str((int(xfrm.get("rot") or 0) + FULL_TURN // 2) % FULL_TURN))


def _unit(start: Point, end: Point) -> Point:
    """Unit vector from one point to another (x axis when they coincide)."""
    distance = math.hypot(end[0] - start[0], end[1] - start[1])
    return ((end[0] - start[0]) / distance, (end[1] - start[1]) / distance) if distance else (1.0, 0.0)


def _fix_line(shape: etree._Element, line: etree._Element, quirks: ConverterQuirks) -> Tuple[int, int]:
    """Rewrite the two ends of one decorated line. Returns (marker shapes removed, marker shapes kept)."""
    head, tail = line.find(HEAD), line.find(TAIL)
    at_start, at_end = (tail, head) if quirks.reversed_line_ends else (head, tail)
    styles: Dict[str, Optional[Dict[str, str]]] = {
        "start": dict(at_start.attrib) if at_start is not None else None,
        "end": dict(at_end.attrib) if at_end is not None else None,
    }
    removed = kept = 0
    points = _distinct(_path_points(shape), 1.0)
    if quirks.draws_marker_shapes and len(points) >= 2:
        line_width = float(line.get("w") or DEFAULT_LINE_EMU)
        ends = {"start": points[0], "end": points[-1]}
        directions = {"start": _unit(points[1], points[0]), "end": _unit(points[-2], points[-1])}
        outlines: Dict[str, List[etree._Element]] = {"start": [], "end": []}
        for candidate in _marker_outlines(shape, list(ends.values()), line_width, len(styles) * MARKER_SHAPES_PER_END):
            frame = _frame(candidate)
            centre = (frame[0] + frame[2] / 2, frame[1] + frame[3] / 2)
            nearest = min(range(len(points)), key=lambda i: math.hypot(centre[0] - points[i][0], centre[1] - points[i][1]))
            if nearest == 0:
                outlines["start"].append(candidate)
            elif nearest == len(points) - 1:
                outlines["end"].append(candidate)  # anything else is a mid marker and stays as drawn
        for name, shapes_here in outlines.items():
            if styles[name] is None or not shapes_here:
                continue
            style = (_classify_marker(shapes_here[0], directions[name], line_width, _colour(line))
                     if len(shapes_here) == 1 else None)
            styles[name] = style
            if style is not None:
                shapes_here[0].getparent().remove(shapes_here[0])
                removed += 1
                continue
            kept += len(shapes_here)
            for outline in shapes_here:
                _drop_inherited_stroke(outline, line)
            if name == "end" and quirks.reversed_end_marker_shapes:
                for outline in shapes_here:
                    _turn_around(outline, ends[name])
    for old in (head, tail):
        if old is not None:
            line.remove(old)
    # The schema wants headEnd (the line's start) before tailEnd (its end), both last in <a:ln>.
    for element, style in ((HEAD, styles["start"]), (TAIL, styles["end"])):
        if style is not None:
            etree.SubElement(line, element, style)
    return removed, kept


def fix_slide(slide_xml: bytes, quirks: ConverterQuirks, text_plans: Sequence[Plan] = ()) -> Tuple[bytes, SlideFixes]:
    """Apply every correction to one slide part; ``text_plans`` is the table the text marks index (``PrepareStats.text_plans``)."""
    root = etree.fromstring(slide_xml)
    lines = removed = kept = gradients = 0
    for shape in list(root.iter(SHAPE)):
        line = shape.find(f"{SHAPE_PROPERTIES}/{LINE}")
        if line is None or shape.getparent() is None or (line.find(HEAD) is None and line.find(TAIL) is None):
            continue
        if quirks.reversed_line_ends or quirks.draws_marker_shapes:
            removed_here, kept_here = _fix_line(shape, line, quirks)
            removed, kept, lines = removed + removed_here, kept + kept_here, lines + 1
    for name in root.iter(f"{{{P_NS}}}cNvPr"):
        if (name.get("descr") or "").startswith(MARKER_TAG + ":"):
            del name.attrib["descr"]
    if quirks.mirrored_gradient_angles:
        for gradient in root.iter(f"{{{A_NS}}}lin"):
            gradient.set("ang", str((QUARTER_TURN - int(gradient.get("ang") or 0)) % FULL_TURN))
            gradients += 1
    marks = apply_text_marks(root, text_plans)  # first: the frames are scaled back before a rotation turns them about their anchor
    rotated = apply_text_rotations(root)
    spaces = strip_text_space_attributes(root)  # unconditional: not a probe-detected quirk
    fixes = SlideFixes(lines, removed, kept, gradients, rotated, marks.script_runs, spaces, marks.runs_decoded, marks.runs_planned,
                       marks.east_asian_runs)
    if fixes == SlideFixes():
        return slide_xml, fixes
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), fixes


def detect_quirks(probe_slide_xml: bytes) -> ConverterQuirks:
    """Read the converter's defects off the slide it made from ``PROBE_SVG``."""
    root = etree.fromstring(probe_slide_xml)
    angles = [int(gradient.get("ang") or 0) for gradient in root.iter(f"{{{A_NS}}}lin")]
    reversed_ends = draws = backwards = False
    for shape in root.iter(SHAPE):
        line = shape.find(f"{SHAPE_PROPERTIES}/{LINE}")
        if line is None or (line.find(HEAD) is None and line.find(TAIL) is None):
            continue
        reversed_ends = line.find(HEAD) is not None and line.find(TAIL) is None
        outline = shape.getnext()
        points = _path_points(outline) if outline is not None and outline.tag == SHAPE else []
        draws = bool(points)
        if draws:
            # The probe's arrow points right: its tip is the vertex on the middle height.
            top, bottom = min(p[1] for p in points), max(p[1] for p in points)
            tips = [p[0] for p in points if top + 0.2 * (bottom - top) < p[1] < bottom - 0.2 * (bottom - top)]
            backwards = bool(tips) and min(tips) <= min(p[0] for p in points) + 1e-6
    return ConverterQuirks(reversed_ends, draws, backwards, angles[:2] == [QUARTER_TURN, 0])
