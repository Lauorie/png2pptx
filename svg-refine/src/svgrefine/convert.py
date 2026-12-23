"""Convert refined SVGs with svgpptx, changing these svg2ooxml 0.8.2 behaviours (runs in svg-to-pptx's venv):

* a group the refiner named stays a group; a layer wrapper (covering >= WRAPPER_SHARE of the canvas) is dissolved,
  because with it the first click in PowerPoint/WPS selects the whole picture, which reads as one embedded image;
  any other group is handled as svg2ooxml does (leaf groups flattened);
* groups carry the names from NAME.names.json, else their SVG id;
* no path falls back to an EMF or bitmap picture;
* a plain full-canvas rectangle painted first, else the colour named in NAME.names.json, becomes the slide
  background, so clicking the paper selects nothing;
* text frames are lifted by --text-raise-em of their font size, the amount svg2ooxml sets them too low, and by
  the extra ascent of sub- and superscript runs, which svgpptx writes larger than they show;
* a radial gradient runs from its centre to its own circle, as in SVG (see radial_fill);
* paint properties are written as the values they stand for: currentColor as the colour, and on a shape that sets
  a stroke (or fill) property of its own the rest of that family it inherits (see resolve_paints); a <use> of
  content painted in currentColor becomes a copy, which takes the colour where it is drawn;
* a gradient in userSpaceOnUse painted on an element under a transform is placed in the document's user space,
  where svg2ooxml measures it (see user_gradients_in_document);
* the spaces of a text are laid out as cairosvg, the refiner's judge, lays them out: one it keeps at the start or
  end of a text chunk (the indentation between <tspan> lines) becomes a no-break space, which svg2ooxml keeps and
  which takes its width when the frame is aligned to its anchor (see chunk_spaces).

Usage: python convert.py OUT_DIR SVG... --max-path-cost N --text-raise-em E
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import logging
import math
import re
import sys
import zipfile
from copy import deepcopy
from pathlib import Path
from types import MappingProxyType
from typing import Optional, Tuple
from xml.sax.saxutils import quoteattr

import svg2ooxml.core.resvg.text.drawingml_text_paint as text_paint
import svg2ooxml.drawingml.paint_gradients as paint_gradients
import svg2ooxml.drawingml.paint_runtime as paint_runtime
import svgpptx.engine as engine
import svgpptx.geometry as geometry
import svgpptx.prepare as prepare
from lxml import etree
from svg2ooxml.drawingml import writer_elements
from svg2ooxml.drawingml.xml_builder import a_elem, a_sub, to_string
from svg2ooxml.ir.paint import GradientStop, RadialGradientPaint
from svgpptx import Converter, ConverterConfig, IsolationConfig
from svgpptx.limits import DEFAULT_LIMITS, Limits
from svgpptx.text_uses import symbol_instance
from svgpptx.text_runs import LINE_ASCENT

logger = logging.getLogger(__name__)
WRAPPER_SHARE = 0.5
STATE = {"names": {}, "canvas_area": 0.0}


def canvas_area(svg_text: str) -> float:
    m = re.search(r'viewBox="([^"]+)"', svg_text[:4000])
    if m:
        v = [float(t) for t in re.split(r"[\s,]+", m.group(1).strip())]
        return v[2] * v[3]
    w = re.search(r'\swidth="([\d.]+)', svg_text[:4000])
    h = re.search(r'\sheight="([\d.]+)', svg_text[:4000])
    return float(w.group(1)) * float(h.group(1)) if w and h else 0.0


PAINTS = ("fill", "stroke", "stop-color", "flood-color", "lighting-color")
SHAPES = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon"}
FAMILIES = (("stroke", "stroke-width", "stroke-dasharray", "stroke-dashoffset", "stroke-linecap", "stroke-linejoin",
             "stroke-miterlimit", "stroke-opacity"), ("fill", "fill-opacity", "fill-rule"))
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
GRADIENT_POINTS = {"linearGradient": ((("x1", "y1"), ("x2", "y2")), ()),
                   "radialGradient": ((("cx", "cy"), ("fx", "fy")), ("r", "fr"))}
GRADIENT_NEEDS = {"linearGradient": ("x1", "y1", "x2", "y2"), "radialGradient": ("cx", "cy", "r")}
GRADIENT_ATTRIBUTES = ("gradientUnits", "gradientTransform", "spreadMethod", "x1", "y1", "x2", "y2", "cx", "cy", "r",
                       "fx", "fy", "fr")
PAINT_URL = re.compile(r"""\s*url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""")
MAX_USE_ROUNDS = 8   # a use may point at a group whose own uses paint in currentColor


def _is_current(value: Optional[str]) -> bool:
    return (value or "").strip().lower() == "currentcolor"


def _own(node: etree._Element, name: str) -> Optional[str]:
    value = node.get(name)
    return None if value is None or value.strip().lower() == "inherit" else value.strip()


def _inherited(node: etree._Element, name: str) -> Optional[str]:
    return next((v for v in (_own(n, name) for n in (node, *node.iterancestors()) if isinstance(n.tag, str))
                 if v is not None), None)


def _colour_of(node: etree._Element) -> str:
    return next((v for v in (_own(n, "color") for n in (node, *node.iterancestors()) if isinstance(n.tag, str))
                 if v is not None and not _is_current(v)), "black")


def _resolved(node: etree._Element, name: str) -> Optional[str]:
    """The value node inherits for name, a currentColor as the colour where it is declared."""
    for n in (node, *node.iterancestors()):
        if isinstance(n.tag, str) and _own(n, name) is not None:
            return _colour_of(n) if _is_current(_own(n, name)) else _own(n, name)
    return None


def inline_coloured_uses(root: etree._Element, limits: Limits) -> int:
    """Replace every <use> whose target paints in currentColor by a copy of the target: a copy takes the colour
    where it is drawn, which a target shared by uses of several colours cannot. The copy keeps the use's id."""
    copied = replaced = 0
    for _ in range(MAX_USE_ROUNDS):
        by_id = {el.get("id"): el for el in root.iter() if isinstance(el.tag, str) and el.get("id")}
        changed = 0
        for use in list(root.iter(f"{{{SVG_NS}}}use")):
            target, parent = by_id.get((use.get("href") or use.get(XLINK_HREF) or "")[1:]), use.getparent()
            if target is None or parent is None or target is use or any(a is target for a in use.iterancestors()):
                continue
            if not any(_is_current(n.get(name)) for n in target.iter() if isinstance(n.tag, str) for name in PAINTS):
                continue
            copied += sum(1 for _ in target.iter())
            if copied > limits.max_inlined_elements:
                logger.warning("uses painted in currentColor need more than %d copied elements: the rest stays shared",
                               limits.max_inlined_elements)
                return replaced + changed
            group = symbol_instance(use, target)
            if group is None:
                continue
            if use.get("id"):
                group.set("id", use.get("id"))
            parent.replace(use, group)
            changed += 1
        replaced += changed
        if not changed:
            break
    return replaced


def resolve_paints(root: etree._Element) -> int:
    """Write the paint properties svg2ooxml misreads as the values they stand for. svg2ooxml inherits a shape's
    stroke (or fill) properties only when the shape sets none of them itself: a shape that sets one gets the rest of
    the family it inherits as its own. svg2ooxml draws no stroke in currentColor: one is written as the colour in
    effect where it is declared, which its descendants inherit (as cairo, the refiner's judge, draws it). What a
    <use> draws inherits from where it is used, so content reached through one is left as written (one that
    paints in currentColor is copied in place first). Runs on plain attributes, after the style sheets are inlined."""
    inlined = inline_coloured_uses(root, DEFAULT_LIMITS)
    by_id = {el.get("id"): el for el in root.iter() if isinstance(el.tag, str) and el.get("id")}
    used = {(u.get("href") or u.get(XLINK_HREF) or "")[1:] for u in root.iter(f"{{{SVG_NS}}}use")}
    shared = {n for i in used if i in by_id for n in by_id[i].iter()}
    writes = []
    for node in root.iter():
        if not isinstance(node.tag, str) or node in shared:
            continue
        parent = node.getparent()
        shape = etree.QName(node).localname in SHAPES and parent is not None
        for family in FAMILIES:
            if not shape or all(_own(node, name) is None for name in family):
                continue
            writes += [(node, name, _resolved(parent, name)) for name in family
                       if _own(node, name) is None and _resolved(parent, name) is not None]
        writes += [(node, name, _colour_of(node)) for name in PAINTS if _is_current(_own(node, name))]
    for node, name, value in writes:
        node.set(name, value)
    return inlined + len(writes)


def _through(gradient: etree._Element, name: str, by_id: dict) -> Optional[str]:
    """An attribute of a gradient, or of the gradients it refers to for what it does not set."""
    seen = set()
    while gradient is not None and id(gradient) not in seen:
        seen.add(id(gradient))
        if gradient.get(name) is not None:
            return gradient.get(name)
        gradient = by_id.get((gradient.get("href") or gradient.get(XLINK_HREF) or "")[1:])
    return None


def _number(value: Optional[str]) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _in_document(gradient: etree._Element, by_id: dict, ctm) -> etree._Element:
    """A standalone copy of gradient whose points, given in the user space ctm maps to the document's, are in the
    document's user space. Written as numbers when the mapping only scales evenly and moves (svg2ooxml maps a
    gradientTransform's points but not its radii), else as a gradientTransform."""
    copy = etree.Element(gradient.tag)
    stops = next((g for g in _chain(gradient, by_id) if g.find(f"{{{SVG_NS}}}stop") is not None), None)
    for stop in stops.iterfind(f"{{{SVG_NS}}}stop") if stops is not None else []:
        copy.append(deepcopy(stop))
    for name in GRADIENT_ATTRIBUTES:
        value = _through(gradient, name, by_id)
        if value is not None:
            copy.set(name, value)
    whole = geometry.multiply(ctm, geometry.parse_transform(copy.get("gradientTransform")))
    a, b, c, d, e, f = whole
    points, radii = GRADIENT_POINTS[etree.QName(copy).localname]
    values = {n: _number(copy.get(n)) for n in (*(n for p in points for n in p), *radii)}
    even = abs(b) < 1e-9 and abs(c) < 1e-9 and abs(a - d) < 1e-9 * max(1.0, abs(a))
    if not even or any(values[n] is None for n in GRADIENT_NEEDS[etree.QName(copy).localname]):
        copy.set("gradientTransform", geometry.format_matrix(whole))
        return copy
    for x_name, y_name in points:
        if values[x_name] is not None and values[y_name] is not None:
            x, y = geometry.apply(whole, values[x_name], values[y_name])
            copy.set(x_name, f"{x:.6g}")
            copy.set(y_name, f"{y:.6g}")
    for name in radii:
        if values[name] is not None:
            copy.set(name, f"{abs(a) * values[name]:.6g}")
    copy.attrib.pop("gradientTransform", None)
    return copy


def _chain(gradient: etree._Element, by_id: dict) -> list:
    out, seen = [], set()
    while gradient is not None and id(gradient) not in seen:
        seen.add(id(gradient))
        out.append(gradient)
        gradient = by_id.get((gradient.get("href") or gradient.get(XLINK_HREF) or "")[1:])
    return out


def user_gradients_in_document(root: etree._Element) -> int:
    """Paint every element under a transform that fills or strokes with a gradient in userSpaceOnUse with a copy
    of it in the document's user space: svg2ooxml places the gradient's points against the shape's box in the
    document, without the transforms between. Content reached through a <use> is left as written."""
    by_id = {el.get("id"): el for el in root.iter() if isinstance(el.tag, str) and el.get("id")}
    used = {(u.get("href") or u.get(XLINK_HREF) or "")[1:] for u in root.iter(f"{{{SVG_NS}}}use")}
    shared = {n for i in used if i in by_id for n in by_id[i].iter()}
    copies: dict = {}
    painted = 0
    for node in list(root.iter()):
        if not isinstance(node.tag, str) or node in shared:
            continue
        for name in ("fill", "stroke"):
            found = PAINT_URL.match(node.get(name) or "")
            gradient = by_id.get(found.group(1)) if found else None
            if gradient is None or etree.QName(gradient).localname not in GRADIENT_POINTS:
                continue
            if _through(gradient, "gradientUnits", by_id) != "userSpaceOnUse":
                continue
            ctm = geometry.element_matrix(node)
            if max(abs(u - v) for u, v in zip(ctm, geometry.IDENTITY, strict=True)) < 1e-9:
                continue
            key = (found.group(1), tuple(round(v, 9) for v in ctm))
            if key not in copies:
                copy = _in_document(gradient, by_id, ctm)
                copy.set("id", f"{found.group(1)}-in-document-{len(copies)}")
                gradient.addnext(copy)
                copies[key] = copy.get("id")
            node.set(name, PAINT_URL.sub(f"url(#{copies[key]})", node.get(name)))
            painted += 1
    return painted


def _mixed(a: GradientStop, b: GradientStop, t: float, offset: float) -> GradientStop:
    channels = [round(int(a.rgb[i:i + 2], 16) * (1 - t) + int(b.rgb[i:i + 2], 16) * t) for i in (0, 2, 4)]
    return GradientStop(offset, "".join(f"{c:02X}" for c in channels), a.opacity * (1 - t) + b.opacity * t)


def _spread(stops: list, method: Optional[str]) -> list:
    """Stops repeated (or mirrored) out to the end of the tile; a cycle starts just past where the last ended."""
    if method not in ("repeat", "reflect") or len(stops) < 2 or stops[-1].offset - stops[0].offset < 1e-3:
        return stops
    start, extent = stops[0].offset, stops[-1].offset - stops[0].offset
    out: list = []
    for turn in range(min(100, math.ceil((1.0 - start) / extent))):
        mirrored = method == "reflect" and turn % 2 == 1
        for stop in (reversed(stops) if mirrored else stops):
            at = start + turn * extent + (stops[-1].offset - stop.offset if mirrored else stop.offset - start)
            out.append(dataclasses.replace(stop, offset=max(at, out[-1].offset + 1e-5) if out else at))
    return out


def radial_fill(paint: RadialGradientPaint):
    """A radial gradient as DrawingML draws it: from a focus point (fillToRect closed to the centre) out to the circle
    through the tile's farthest corner. svg2ooxml writes the gradient's own circle as fillToRect, which leaves the
    focus the whole tile, and keeps the SVG offsets, which put the last stop at the corners instead of on the
    gradient's circle: its stops are moved in by the ratio of the two radii, the last colour padding the rest."""
    cx, cy = paint.center
    radius = max(paint.radius, 1e-6)
    if paint.focal_point is not None:
        fx, fy = paint.focal_point
        cx, cy = cx + (fx - cx) * 0.5, cy + (fy - cy) * 0.5
    cx, cy = min(1.0, max(0.0, cx)), min(1.0, max(0.0, cy))
    reach = math.sqrt(0.5)
    stops = paint_gradients._apply_radial_focal_radius_to_stops(list(paint.stops), radius, paint.focal_radius)
    ratio = radius / max(reach, 1e-6)
    stops = [dataclasses.replace(s, offset=float(s.offset) * ratio) for s in stops]
    stops = _spread(stops, paint.spread_method)
    inside = [s for s in stops if s.offset <= 1.0]
    past = next((s for s in stops if s.offset > 1.0), None)
    if past is not None and inside:
        last = inside[-1]
        inside.append(_mixed(last, past, (1.0 - last.offset) / (past.offset - last.offset), 1.0))
    elif past is not None:
        inside = [dataclasses.replace(past, offset=0.0), dataclasses.replace(past, offset=1.0)]
    elif inside[-1].offset < 1.0:
        inside.append(dataclasses.replace(inside[-1], offset=1.0))
    fill = a_elem("gradFill", rotWithShape="1")
    listed = a_sub(fill, "gsLst")
    for stop in inside:
        listed.append(paint_gradients._gradient_stop_elem(stop))
    path = a_sub(fill, "path", path="circle")
    a_sub(path, "fillToRect", l=round(cx * 100000), t=round(cy * 100000), r=round((1 - cx) * 100000),
          b=round((1 - cy) * 100000))
    return fill


XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
NBSP = "\u00a0"


def _collapsed(value: Optional[str]) -> str:
    return re.sub(" +", " ", re.sub("\t", " ", re.sub("[\n\r]", "", value or "")))


def _pieces(text: etree._Element) -> list:
    """The character data of a text in drawing order: (node, "text" or "tail", whether it starts a chunk)."""
    out = [(text, "text", True)]

    def walk(node: etree._Element) -> None:
        for child in node:
            if not isinstance(child.tag, str):
                continue
            out.append((child, "text", child.get("x") is not None or child.get("y") is not None))
            walk(child)
            out.append((child, "tail", False))

    walk(text)
    return out


def chunk_spaces(root: etree._Element) -> int:
    """Collapse the spaces of every text as cairosvg does, and make each space it keeps at the edge of a chunk a
    no-break space. cairosvg strips a space only after another (the first counts as after one) and keeps one at
    the end; svg2ooxml strips it at a chunk's end, so an end- or middle-anchored line drawn by it stood a space
    width off where the refiner fitted it."""
    kept = 0
    for text in root.iter(f"{{{SVG_NS}}}text"):
        if any(node.get(XML_SPACE) == "preserve" for node in (text, *text.iterancestors())):
            continue
        pieces = _pieces(text)
        values, after_space = [], True
        for node, where, _ in pieces:
            value = _collapsed(node.text if where == "text" else node.tail)
            if after_space:
                value = value.lstrip(" ")
            if value:
                after_space = value.endswith(" ")
            values.append(value)
        if len(pieces) == 1:
            values[0] = values[0].rstrip(" ")
        filled = [k for k, value in enumerate(values) if value]
        for n, k in enumerate(filled):
            last = n + 1 == len(filled) or any(pieces[j][2] for j in range(k + 1, filled[n + 1] + 1))
            if pieces[k][2] and values[k].startswith(" "):
                values[k], kept = NBSP + values[k][1:], kept + 1
            if last and values[k].endswith(" "):
                values[k], kept = values[k][:-1] + NBSP, kept + 1
        for (node, where, _), value in zip(pieces, values, strict=True):
            setattr(node, where, value)
        # A space kept after a line's tspan belongs to that line: left as the tspan's tail, svg2ooxml takes it for
        # the start of the next chunk and sets the next line's first character apart from the rest.
        for node, where, _ in pieces:
            if where == "tail" and node.tail == NBSP:
                node.tail = None
                if len(node):
                    node[-1].tail = (node[-1].tail or "") + NBSP
                else:
                    node.text = (node.text or "") + NBSP
    return kept


def patch() -> None:
    for module in (paint_gradients, paint_runtime, text_paint):
        module._radial_gradient_to_fill_elem = radial_fill
    for module in (paint_gradients, paint_runtime):
        module.radial_gradient_to_fill = lambda paint: to_string(radial_fill(paint))
    inline_css = prepare.inline_css

    def inlined(root: etree._Element) -> int:
        changed = inline_css(root) + resolve_paints(root) + user_gradients_in_document(root) + chunk_spaces(root)
        STATE["outlined"] = outlined_texts(root)
        return changed

    prepare.inline_css = inlined
    mixin = writer_elements.DrawingMLElementMixin
    flatten_leaf_group = mixin._can_flatten_leaf_group

    def can_flatten(self, element, metadata) -> bool:
        ids = element.metadata.get("element_ids") or []
        if any(i in STATE["names"] for i in ids):
            return False   # a part the refiner named: one click must select exactly it
        box = element.bbox
        if STATE["canvas_area"] and box.width * box.height >= WRAPPER_SHARE * STATE["canvas_area"]:
            return True
        return flatten_leaf_group(self, element, metadata)

    mixin._can_flatten_leaf_group = can_flatten
    render_group = mixin._render_group_shape

    def named(self, element, shape_id):
        result = render_group(self, element, shape_id)
        if result is None:
            return None
        fragments, next_id = result
        ids = element.metadata.get("element_ids") or []
        name = next((STATE["names"][i] for i in ids if i in STATE["names"]), None) or next(iter(ids), None)
        if name:
            fragments = [fragments[0].replace(f'name="Group {shape_id}"', f"name={quoteattr(name)}", 1)] + fragments[1:]
        return fragments, next_id

    mixin._render_group_shape = named
    overrides = {k: dict(v) for k, v in engine.POLICY_OVERRIDES.items()}
    overrides["geometry"].update(allow_emf_fallback=False, allow_bitmap_fallback=False)
    engine.POLICY_OVERRIDES = MappingProxyType(overrides)


SVG_NS = "http://www.w3.org/2000/svg"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
SKIP = {"defs", "clipPath", "mask", "pattern", "symbol", "marker", "linearGradient", "radialGradient", "filter", "style",
        "title", "desc", "metadata"}


def take_backdrop(svg: bytes) -> Tuple[bytes, Optional[str]]:
    """Remove a plain rectangle painted first under the whole canvas; its colour becomes the slide background,
    so a click on the paper selects nothing."""
    root = etree.fromstring(svg, etree.XMLParser(huge_tree=True))
    first = next((el for el in root.iter() if isinstance(el.tag, str) and el is not root
                  and etree.QName(el).localname not in SKIP | {"g", "svg", "a", "switch"}
                  and not any(etree.QName(a).localname in SKIP for a in el.iterancestors() if isinstance(a.tag, str))), None)
    if first is None or etree.QName(first).localname != "rect" or first.get("transform") or first.get("stroke"):
        return svg, None
    box = [float(v) for v in re.split(r"[\s,]+", (root.get("viewBox") or "0 0 0 0").strip())]
    try:
        x, y, w, h = (float(first.get(a, 0)) for a in ("x", "y", "width", "height"))
    except ValueError:
        return svg, None
    fill = (first.get("fill") or "").strip()
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", fill) or not (x <= box[0] + 1 and y <= box[1] + 1 and
                                                          w >= box[2] - 2 and h >= box[3] - 2):
        return svg, None
    first.getparent().remove(first)
    return etree.tostring(root), fill[1:].upper()


def outlined_texts(root: etree._Element) -> set:
    """What the texts read whose stroke is painted beneath their fill (paint-order: stroke): an outline around the
    letters. svg2ooxml writes any stroke of a text as the run's a:ln, which PowerPoint and WPS draw over the fill,
    half its width inside the letters."""
    found = set()
    for text in root.iter(f"{{{SVG_NS}}}text"):
        order = (_resolved(text, "paint-order") or "normal").split()
        stroke = _resolved(text, "stroke") or "none"
        if order[:1] == ["stroke"] and stroke != "none":
            found.add("".join("".join(text.itertext()).split()))
    return found


def _glow(sp: etree._Element) -> int:
    """The outline of an outlined text as a glow of its colour as wide as the outline stood out: the one text
    effect PowerPoint and WPS draw behind the letters. Returns the runs changed."""
    changed = 0
    for run in sp.iter(f"{{{A_NS}}}rPr", f"{{{A_NS}}}endParaRPr"):
        line = run.find(f"{{{A_NS}}}ln")
        colour = line.find(f"{{{A_NS}}}solidFill") if line is not None else None
        if colour is None:
            continue
        effects = etree.Element(f"{{{A_NS}}}effectLst")
        glow = etree.SubElement(effects, f"{{{A_NS}}}glow", rad=str(max(1, int(line.get("w") or 0) // 2)))
        glow.extend(deepcopy(c) for c in colour)
        run.remove(line)
        fills = [c for c in run if etree.QName(c).localname in {"noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill"}]
        if fills:
            fills[-1].addnext(effects)
        else:
            run.insert(0, effects)
        changed += 1
    return changed


def _lift(sp: etree._Element, raise_em: float) -> int:
    """How far a text frame sits too low, in EMU: svg2ooxml puts its top LINE_ASCENT of the unshifted runs' size
    above the baseline, a renderer puts the baseline LINE_ASCENT + raise_em of the largest written size below it."""
    runs = [(int(r.get("sz")), int(r.get("baseline") or 0)) for r in sp.iter(f"{{{A_NS}}}rPr", f"{{{A_NS}}}endParaRPr")
            if r.get("sz")]
    if not runs:
        return 0
    largest = max(size for size, _ in runs)
    plain = max((size for size, shift in runs if not shift), default=largest)
    return round(((LINE_ASCENT + raise_em) * largest - LINE_ASCENT * plain) / 100 * 12700)


def finish_slide(pptx: Path, colour: Optional[str], raise_em: float, outlined: set) -> None:
    """Set the slide background, lift every text frame to where its first baseline belongs, and kern every run at
    every size: LibreOffice always kerns, the refiner judges kerned text, and PowerPoint, by the presentation's
    default text style, kerns only from 12 pt up."""
    slide = "ppt/slides/slide1.xml"
    with zipfile.ZipFile(pptx) as z:
        entries = [(i, z.read(i.filename)) for i in z.infolist()]
    tmp = pptx.with_suffix(".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for info, data in entries:
            if info.filename == slide:
                root = etree.fromstring(data)
                for sp in root.iter(f"{{{P_NS}}}sp"):
                    body, xfrm = sp.find(f"{{{P_NS}}}txBody"), sp.find(f"{{{P_NS}}}spPr/{{{A_NS}}}xfrm")
                    off = xfrm.find(f"{{{A_NS}}}off") if xfrm is not None else None
                    if body is not None and "".join("".join(body.itertext()).split()) in outlined:
                        _glow(sp)
                    if body is not None and off is not None:
                        # Up the text's own lines: a frame turned clockwise by rot lifts along (sin, -cos).
                        turn, lift = math.radians(int(xfrm.get("rot") or 0) / 60000), _lift(sp, raise_em)
                        off.set("x", str(int(off.get("x")) + round(lift * math.sin(turn))))
                        off.set("y", str(int(off.get("y")) - round(lift * math.cos(turn))))
                for run in root.iter(f"{{{A_NS}}}rPr", f"{{{A_NS}}}endParaRPr"):
                    run.set("kern", "0")
                data = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
                if colour and b"<p:bg>" not in data:
                    bg = f'<p:bg><p:bgPr><a:solidFill><a:srgbClr val="{colour}"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
                    data = data.replace(b"<p:cSld>", b"<p:cSld>" + bg.encode(), 1)
            z.writestr(info, data)
    tmp.replace(pptx)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("svgs", type=Path, nargs="+")
    ap.add_argument("--max-path-cost", type=int, required=True)
    ap.add_argument("--max-markup-bytes", type=int, required=True,
                    help="a slide rebuilt from its original is every part of it as paths: several megabytes")
    ap.add_argument("--text-raise-em", type=float, required=True,
                    help="how far svg2ooxml sets text too low, in em (0.18 measured in LibreOffice)")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    patch()
    config = ConverterConfig(isolation=IsolationConfig(enabled=False),
                             limits=dataclasses.replace(Limits(), max_path_cost=args.max_path_cost,
                                                        max_markup_bytes=args.max_markup_bytes))
    converter = Converter(config)
    args.out.mkdir(parents=True, exist_ok=True)
    failed = 0
    for svg in args.svgs:
        names_file = svg.with_suffix(".names.json")
        STATE["names"] = json.loads(names_file.read_text()) if names_file.exists() else {}
        source, backdrop = take_backdrop(svg.read_bytes())
        STATE["canvas_area"] = canvas_area(source[:4000].decode(errors="replace"))
        staged = args.out / f"{svg.stem}.staged.svg"
        staged.write_bytes(source)
        target = args.out / f"{svg.stem}.pptx"
        result = converter.convert_file(staged, target)
        staged.unlink()
        if result.ok:
            finish_slide(target, backdrop or STATE["names"].get("__slide_background__"), args.text_raise_em,
                         STATE.get("outlined", set()))
        failed += not result.ok
        print(json.dumps({"name": svg.stem, "ok": result.ok, "seconds": result.seconds, "error": result.error_message,
                          "code": str(result.error_code)}, ensure_ascii=False), flush=True)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
