"""Write the refined SVG: the model's document with its rasters replaced by rebuilt parts and pictures."""
from __future__ import annotations

import copy as copying
from typing import Dict, List, Optional

import numpy as np
from lxml import etree

from . import transforms
from .overlays import OverlayPlan
from .regions import Part, Picture
from .scene import Scene
from .svgdoc import SVG, Canvas, css_text, explicit_strokes
from .trace import png_data_uri


def _pixel_matrix(canvas: Canvas, origin) -> np.ndarray:
    ox, oy = origin
    return np.array([[1 / canvas.sx, 0, canvas.x + ox / canvas.sx], [0, 1 / canvas.sy, canvas.y + oy / canvas.sy], [0, 0, 1]])


def _place(el, parent, root, canvas: Canvas, origin) -> None:
    m = np.linalg.inv(transforms.ctm(parent, root)) @ _pixel_matrix(canvas, origin)
    el.set("transform", transforms.attribute(m))


def _image(rgba: np.ndarray, ident: str) -> etree._Element:
    h, w = rgba.shape[:2]
    el = etree.Element(f"{{{SVG}}}image", id=ident, x="0", y="0", width=str(w), height=str(h))
    el.set("href", png_data_uri(rgba))
    return el


class _Writer:
    def __init__(self, root, scene: Scene, regions: Dict[int, dict], parts: Dict[int, Part],
                 region_names: Dict[int, List[str]], names: Dict[str, str]):
        self.root, self.scene, self.regions, self.parts = root, scene, regions, parts
        self.region_names, self.names = region_names, names
        self.children: Dict[int, List[int]] = {k: [] for k in regions}
        for k, r in regions.items():
            if r["parent"] in self.children:
                self.children[r["parent"]].append(k)
        self.counter = 0

    def order(self, keys: List[int]) -> List[int]:
        # Pale grounds first, then leftover pieces (they are the backdrop), then detected objects; larger beneath
        # smaller.
        return sorted(keys, key=lambda k: (self.regions[k]["kind"] != "fill",
                                           self.regions[k]["kind"] not in {"residual", "segment"},
                                           -self.regions[k]["mask_area" if self.regions[k]["kind"] == "fill" else "area"]))

    def emit(self, k: int, into, position: int, parent) -> int:
        r = self.regions[k]
        if r["kind"] == "container" or "failed" in r:
            # A wrapper would make the first click select the whole structure; a failed region lives in a picture.
            for c in self.order(self.children[k]):
                position = self.emit(c, into, position, parent)
            return position
        self.counter += 1
        label = self.region_names.get(k)
        name = " / ".join(dict.fromkeys(label)) if label else f"部件 {self.counter}"
        g = etree.Element(f"{{{SVG}}}g", id=f"r{k}")
        part = self.parts.get(k)
        if part is not None and part.paths:
            body = etree.SubElement(g, f"{{{SVG}}}g", id=f"r{k}b")
            # Copies: a part outlives the slide it is drawn into, and appending would take its paths out of the last.
            for p in part.paths:
                body.append(copying.deepcopy(p))
            _place(body, parent, self.root, self.scene.canvas, part.origin)
            self.names[f"r{k}b"] = name + " 本体"
        for c in self.order(self.children[k]):
            self.emit(c, g, len(g), parent)
        if len(g) == 0:
            return position
        self.names[f"r{k}"] = name
        if len(g) == 1 and g[0].get("id") == f"r{k}b":
            # A leaf is one named group of paths, not a group holding a group.
            body = g[0]
            g.set("transform", body.get("transform"))
            for el in list(body):
                g.append(el)
            g.remove(body)
            self.names.pop(f"r{k}b")
        into.insert(position, g)
        return position + 1


def _lifted(el, root):
    """el taken out of where it stands, within copies of its ancestors (theirs alone: transforms, inherited
    properties and classes stay as they were), to be drawn where the caller puts it."""
    chain, node = [], el.getparent()
    while node is not None and node is not root:
        chain.append(node)
        node = node.getparent()
    el.getparent().remove(el)
    el.tail = None
    top = el
    for ancestor in chain:                 # innermost first
        holder = etree.Element(ancestor.tag, {k: v for k, v in ancestor.attrib.items() if k != "id"})
        holder.append(top)
        top = holder
    return top


def assemble(scene: Scene, plan: OverlayPlan, regions: Dict[int, dict], parts: Dict[int, Part],
             pictures: List[Picture], region_names: Dict[int, List[str]], background: Optional[str]):
    root = copying.deepcopy(scene.renderer.root)
    tree = root.getroottree()
    drawn = [tree.xpath(p)[0] for p in scene.renderer.paths]
    names: Dict[str, str] = {}
    if background:
        names["__slide_background__"] = background
    for i, d in plan.decisions.items():
        el = drawn[i]
        if d.action == "drop":
            el.getparent().remove(el)
        elif d.element is not None:
            new = copying.deepcopy(d.element)
            el.getparent().replace(el, new)
            drawn[i] = new
    writer = _Writer(root, scene, regions, parts, region_names, names)
    tops = writer.order([k for k, r in regions.items() if r["parent"] not in regions])
    pic_no = 0

    def picture(pic: Picture, parent, position: int) -> int:
        nonlocal pic_no
        pic_no += 1
        # Wrapped in a group: the converter names groups, and the selection pane then shows what it is.
        holder = etree.Element(f"{{{SVG}}}g", id=f"pic{pic_no}")
        el = etree.SubElement(holder, f"{{{SVG}}}image")
        el.attrib.update(_image(pic.rgba, f"pic{pic_no}i").attrib)
        _place(el, parent, root, scene.canvas, pic.origin)
        parent.insert(position, holder)
        names[f"pic{pic_no}"] = f"图片 {pic_no}"
        return position + 1

    def put(owner: int, parent, position: int) -> None:
        # Grounds, then pictures (a photograph lies on its panel), then everything drawn.
        mine = [k for k in tops if regions[k]["image"] == owner]
        for k in (k for k in mine if regions[k]["kind"] == "fill"):
            position = writer.emit(k, parent, position, parent)
        for pic in (p for p in pictures if p.image == owner):
            position = picture(pic, parent, position)
        for k in (k for k in mine if regions[k]["kind"] != "fill"):
            position = writer.emit(k, parent, position, parent)

    def patches(parent, position: int) -> None:
        """In the order they were made (their regions' keys): a later round mends what an earlier one left, and a
        pixel patch put beneath an earlier traced one would not show."""
        items = [(min(p.regions, default=-1), 0, p) for p in pictures if p.image == -1]
        items += [(k, 1, k) for k in tops if regions[k]["image"] == -1]
        for _, kind, item in sorted(items, key=lambda t: (t[0], t[1])):
            position = picture(item, parent, position) if kind == 0 else writer.emit(item, parent, position, parent)

    for i in scene.images:
        anchor = drawn[i]
        put(i, anchor.getparent(), anchor.getparent().index(anchor))
        anchor.getparent().remove(anchor)
    patches(root, len(root))      # patches of the slide: over everything
    for i in sorted(plan.lifted):
        if plan.decisions[i].action != "drop":
            root.append(_lifted(drawn[i], root))     # ... but the labels whose ground they mend
    explicit_strokes(root, css_text(root))
    return root, names
