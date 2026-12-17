"""The model's SVG as a list of drawn elements in paint order, and renders of any subset of them."""
from __future__ import annotations

import base64
import io
import os
from copy import deepcopy
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Mapping, Optional, Sequence, Tuple

os.environ["FONTCONFIG_FILE"] = str(Path(__file__).with_name("fonts.conf"))   # read when cairo first loads a font
import cairosvg  # noqa: E402
import numpy as np  # noqa: E402
from lxml import etree  # noqa: E402
from PIL import Image  # noqa: E402

from .cairotext import for_cairo_text  # noqa: E402
from .fonts import css_value, own_value  # noqa: E402

SVG = "http://www.w3.org/2000/svg"
NS = {"s": SVG}
DRAWN = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "image", "use"}
NOT_DRAWN_HERE = {"defs", "clipPath", "mask", "pattern", "symbol", "marker", "linearGradient", "radialGradient",
                  "filter", "style", "title", "desc", "metadata"}


def local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


@dataclass(frozen=True)
class Canvas:
    x: float
    y: float
    width: float
    height: float
    pixel_width: int      # the padded original this SVG describes
    pixel_height: int

    @property
    def sx(self) -> float:
        return self.pixel_width / self.width

    @property
    def sy(self) -> float:
        return self.pixel_height / self.height

    def to_pixels(self, x: float, y: float) -> Tuple[float, float]:
        return (x - self.x) * self.sx, (y - self.y) * self.sy

    def to_units(self, px: float, py: float) -> Tuple[float, float]:
        return px / self.sx + self.x, py / self.sy + self.y


PARSER = etree.XMLParser(huge_tree=True, remove_comments=True)   # embedded rasters exceed libxml2's 10 MB text limit


XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


def load(path: Path) -> etree._Element:
    """The model's SVG in the form every renderer here draws alike."""
    from .baselines import explicit_shifts   # baselines builds on fonts, which builds on nothing here
    root = etree.parse(str(path), PARSER).getroot()
    expand_uses(root)
    drop_filters(root, css_text(root))
    prune_definitions(root)
    explicit_shifts(root, css_text(root))
    return root


def over_one_raster(root, pixel_size: Tuple[int, int], colour: Sequence[int]) -> None:
    """Put a raster the size of the canvas beneath everything the model drew: the whole original is then content
    to rebuild as parts, wherever no element the model drew is kept for it, and not only where the model left a
    raster of its own. It is a stand-in the original's pixels replace (the paper's colour, so that the model's
    drawing, rendered, looks as it did; at the canvas's own size: a renderer fades the rim of one it scales up)."""
    canvas = canvas_of(root, pixel_size)
    data = io.BytesIO()
    Image.new("RGBA", pixel_size, tuple(colour) + (255,)).save(data, "PNG")
    el = etree.Element(f"{{{SVG}}}image", id="whole-original", x=f"{canvas.x:g}", y=f"{canvas.y:g}",
                       width=f"{canvas.width:g}", height=f"{canvas.height:g}", preserveAspectRatio="none")
    el.set("href", "data:image/png;base64," + base64.b64encode(data.getvalue()).decode())
    first = next((n for n, child in enumerate(root) if local(child) not in NOT_DRAWN_HERE and local(child)), len(root))
    root.insert(first, el)


def drop_filters(root, css: str) -> int:
    """Take every filter off: cairosvg draws the element as if it had none, svgpptx turns a drop shadow into a
    DrawingML effect, so a judged slide would differ from the deck. The original's shadows are then pixels the
    model does not explain, rebuilt like any other. Returns the elements changed."""
    changed = 0
    for el in root.iter():
        if not isinstance(el.tag, str) or local(el) == "filter" or (own_value(el, css, "filter") or "none") == "none":
            continue
        el.attrib.pop("filter", None)
        style = re.sub(r"(?:^|;)\s*filter\s*:[^;]*", "", el.get("style") or "").strip("; ")
        el.set("style", style)
        if (own_value(el, css, "filter") or "none") != "none":   # a class rule still sets one
            el.set("style", "; ".join(p for p in (style, "filter:none") if p))
        if not el.get("style"):
            el.attrib.pop("style")
        changed += 1
    return changed


def explicit_strokes(root, css: str) -> int:
    """Write the inherited stroke on every element that sets its own stroke width: svgpptx (svg2ooxml 0.8.2) then
    loses the stroke a group gives it and draws the line invisible. Returns the elements changed."""
    changed = 0
    for el in drawn_elements(root):
        if own_value(el, css, "stroke-width") is None or own_value(el, css, "stroke") is not None:
            continue
        stroke = css_value(el, css, "stroke") or "none"
        if stroke != "none":
            el.set("stroke", stroke)
            changed += 1
    return changed


def prune_definitions(root) -> None:
    """Drop definitions nothing refers to (after expand_uses, the rasters <use> showed): they paint nothing,
    and the converter would still count them."""
    while True:
        text = " ".join(v for el in root.iter() if isinstance(el.tag, str) for v in el.attrib.values())
        text += " ".join(el.text or "" for el in root.iter(f"{{{SVG}}}style"))
        referenced = set(re.findall(r"#([^\s\"')]+)", text))
        unused = [child for defs in root.iter(f"{{{SVG}}}defs") for child in defs
                  if isinstance(child.tag, str) and child.get("id") and child.get("id") not in referenced]
        if not unused:
            return
        for child in unused:
            child.getparent().remove(child)


def expand_uses(root, max_depth: int = 8) -> None:
    """Replace each <use> by a group holding a copy of what it shows, so every painted element is in the tree
    where it paints (a raster kept in <defs> and shown through <use> is then seen as a raster)."""
    ids = {el.get("id"): el for el in root.iter() if isinstance(el.tag, str) and el.get("id")}
    for _ in range(max_depth):
        uses = [u for u in root.iter(f"{{{SVG}}}use")
                if not any(local(a) in NOT_DRAWN_HERE for a in u.iterancestors())]
        if not uses:
            return
        for use in uses:
            target = ids.get((use.get("href") or use.get(XLINK_HREF) or "").lstrip("#"))
            group = etree.Element(f"{{{SVG}}}g")
            for key, value in use.attrib.items():
                if key not in {"href", XLINK_HREF, "x", "y", "width", "height"}:
                    group.set(key, value)
            shift = f"translate({use.get('x', '0')},{use.get('y', '0')})"
            group.set("transform", f"{use.get('transform', '')} {shift}".strip())
            if target is not None:
                copy = deepcopy(target)
                if local(copy) == "symbol":
                    copy.tag = f"{{{SVG}}}g"
                    copy.attrib.pop("viewBox", None)
                for el in copy.iter():
                    if isinstance(el.tag, str):
                        el.attrib.pop("id", None)
                group.append(copy)
            use.getparent().replace(use, group)


def canvas_of(root, pixel_size: Tuple[int, int]) -> Canvas:
    box = root.get("viewBox")
    if box:
        x, y, w, h = (float(v) for v in re.split(r"[\s,]+", box.strip()))
    else:
        x, y = 0.0, 0.0
        w, h = (float(re.sub(r"[^\d.]", "", root.get(a) or "0")) for a in ("width", "height"))
    return Canvas(x, y, w, h, *pixel_size)


def drawn_elements(root) -> List[etree._Element]:
    """Elements that paint on the canvas, in paint order (document order outside definitions)."""
    out = []

    def walk(el):
        for child in el:
            name = local(child)
            if not name or name in NOT_DRAWN_HERE:
                continue
            if name in DRAWN:
                out.append(child)
            elif name in {"g", "a", "switch", "svg"}:
                walk(child)
    walk(root)
    return out


def css_text(root) -> str:
    return "".join(s.text or "" for s in root.iter(f"{{{SVG}}}style"))


def for_cairo(markup: str) -> str:
    # cairosvg fetches @import URLs. Every text is drawn with the unhinted glyphs cairotext sets for text that
    # states no text-rendering: geometricPrecision garbles it, optimizeLegibility rounds its advances.
    markup = re.sub(r"@import url\([^)]*\);?", "", markup)
    return re.sub(r"text-rendering\s*[:=]\s*\"?[A-Za-z]+\"?;?", "", markup)


class Renderer:
    """Renders subsets of one document's drawn elements, at a fraction of the original's pixel size."""

    def __init__(self, root, canvas: Canvas):
        self.root = root
        self.canvas = canvas
        self.css = css_text(root)
        self.drawn = drawn_elements(root)
        tree = root.getroottree()
        self.paths = [tree.getpath(e) for e in self.drawn]
        self.rasters = {i for i, e in enumerate(self.drawn) if local(e) == "image"}
        # Most renders leave the rasters out: they start from a copy without their (often huge) pixel data.
        self._light = etree.fromstring(etree.tostring(root), PARSER)
        for el in drawn_elements(self._light):
            if local(el) == "image":
                for key in ("href", XLINK_HREF):
                    if key in el.attrib:
                        el.set(key, "")
        self._light_bytes = etree.tostring(self._light)
        self._full_bytes = etree.tostring(root)

    def render(self, indices: Iterable[int], scale: float = 1.0, background: Optional[Sequence[int]] = None,
               replace: Optional[Mapping[int, etree._Element]] = None,
               window: Optional[Tuple[int, int, int, int]] = None) -> np.ndarray:
        """RGBA render of the drawn elements with these indices only; replace swaps elements for candidates;
        window (x0, y0, x1, y1 in canvas pixels) renders only that part of the canvas."""
        indices = list(indices)
        wanted = {self.paths[i]: i for i in indices}
        copy = etree.fromstring(self._full_bytes if self.rasters & set(indices) else self._light_bytes, PARSER)
        tree = copy.getroottree()
        located = [(el, tree.getpath(el)) for el in drawn_elements(copy)]   # before any removal shifts positions
        for el, path in located:
            if path not in wanted:
                el.getparent().remove(el)
            elif replace and wanted[path] in replace:
                el.getparent().replace(el, deepcopy(replace[wanted[path]]))
        for_cairo_text(copy, self.css)
        w = max(1, round(self.canvas.pixel_width * scale))
        h = max(1, round(self.canvas.pixel_height * scale))
        if window is not None:
            x0, y0, x1, y1 = window
            (ux0, uy0), (ux1, uy1) = self.canvas.to_units(x0, y0), self.canvas.to_units(x1, y1)
            copy.set("viewBox", f"{ux0:.6f} {uy0:.6f} {ux1 - ux0:.6f} {uy1 - uy0:.6f}")
            copy.set("preserveAspectRatio", "none")
            w, h = max(1, round((x1 - x0) * scale)), max(1, round((y1 - y0) * scale))
        # Always drawn on a transparent surface: on an opaque one cairo anti-aliases text with colour fringes,
        # and renders of the same text would then differ with the background.
        png = cairosvg.svg2png(bytestring=for_cairo(etree.tostring(copy).decode()).encode(), output_width=w, output_height=h)
        rgba = np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))
        if background is None:
            return rgba
        alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
        rgb = rgba[:, :, :3] * alpha + np.asarray(background, np.float32) * (1 - alpha)
        return np.dstack([rgb.round().astype(np.uint8), np.full((h, w), 255, np.uint8)])

