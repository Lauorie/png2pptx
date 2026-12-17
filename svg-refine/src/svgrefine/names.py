"""Names for rebuilt parts, taken from the figure's own labels and the leader lines the model drew to them."""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

import numpy as np

from . import transforms
from .config import Naming
from .overlays import OverlayPlan
from .scene import Scene
from .svgdoc import local

Point = Tuple[float, float]


def named_unit(k: int, regions: Dict[int, dict]) -> int:
    """The part a label names: a SAM region's outermost SAM ancestor; an outline-cut segment itself."""
    while regions[k]["kind"] == "sam" and regions[k]["parent"] and regions[regions[k]["parent"]]["kind"] == "sam":
        k = regions[k]["parent"]
    return k


def region_at(labels: np.ndarray, x: float, y: float, radius: int) -> int:
    """The region under a point; if the point lies on background, the region most present around it."""
    h, w = labels.shape
    xi, yi = min(w - 1, max(0, int(round(x)))), min(h - 1, max(0, int(round(y))))
    if labels[yi, xi]:
        return int(labels[yi, xi])
    win = labels[max(0, yi - radius):min(h, yi + radius + 1), max(0, xi - radius):min(w, xi + radius + 1)]
    vals, counts = np.unique(win[win > 0], return_counts=True)
    return int(vals[np.argmax(counts)]) if len(vals) else 0


def nearest_region(labels: np.ndarray, box, radius: float, allowed) -> int:
    h, w = labels.shape
    x0, y0 = max(0, int(box[0] - radius)), max(0, int(box[1] - radius))
    x1, y1 = min(w, int(box[2] + radius)), min(h, int(box[3] + radius))
    win = labels[y0:y1, x0:x1]
    ys, xs = np.nonzero(np.isin(win, list(allowed)))
    if not len(xs):
        return 0
    d = np.hypot(np.maximum.reduce([box[0] - (xs + x0), np.zeros(len(xs)), (xs + x0) - box[2]]),
                 np.maximum.reduce([box[1] - (ys + y0), np.zeros(len(ys)), (ys + y0) - box[3]]))
    i = int(np.argmin(d))
    return int(win[ys[i], xs[i]]) if d[i] <= radius else 0


def ends(el, root, scene: Scene) -> Optional[Tuple[Point, Point]]:
    """First and last point of a line, polyline or straight-segment path, in pixels."""
    name = local(el)
    if name == "line":
        pts = [(float(el.get("x1", 0)), float(el.get("y1", 0))), (float(el.get("x2", 0)), float(el.get("y2", 0)))]
    elif name == "polyline":
        v = [float(t) for t in re.split(r"[\s,]+", (el.get("points") or "").strip()) if t]
        pts = list(zip(v[0::2], v[1::2], strict=False))
    elif name == "path" and re.fullmatch(r"[MLml\d\s,.\-eE]+", el.get("d") or "x"):
        tokens = re.findall(r"[MLml]|-?[\d.]+(?:e-?\d+)?", el.get("d"))
        pts, cmd, nums, cur = [], "M", [], (0.0, 0.0)
        for t in tokens + ["M"]:
            if t in "MLml":
                for x, y in zip(nums[0::2], nums[1::2], strict=False):
                    cur = (cur[0] + x, cur[1] + y) if cmd.islower() else (x, y)
                    pts.append(cur)
                cmd, nums = t, []
            else:
                nums.append(float(t))
    else:
        return None
    if len(pts) < 2:
        return None
    m = transforms.ctm(el.getparent(), root) @ transforms.parse(el.get("transform"))
    out = []
    for x, y in (pts[0], pts[-1]):
        ux, uy, _ = m @ np.array([x, y, 1.0])
        out.append(scene.canvas.to_pixels(ux, uy))
    return out[0], out[1]


def box_distance(px: float, py: float, box) -> float:
    return float(np.hypot(max(box[0] - px, 0, px - box[2]), max(box[1] - py, 0, py - box[3])))


def name_regions(labels: np.ndarray, regions: Dict[int, dict], scene: Scene, plan: OverlayPlan,
                 rules: Naming) -> Dict[int, List[str]]:
    names: Dict[int, List[str]] = {}
    if not regions:
        return names
    root = scene.renderer.root
    kept = plan.kept()
    texts = [d for d in kept if d.is_text and d.box and d.label]
    lines = [e for e in (ends(scene.renderer.drawn[d.index], root, scene) for d in kept if not d.is_text) if e]
    sam = {k for k, r in regions.items() if r["kind"] == "sam"}
    for d in texts:
        em = d.font_size
        led = False
        for a, b in lines:
            da, db = box_distance(*a, d.box), box_distance(*b, d.box)
            if min(da, db) > rules.leader_reach_em * em:
                continue
            far = b if da <= db else a
            k = region_at(labels, *far, rules.region_radius)
            if k in regions:
                names.setdefault(named_unit(k, regions), []).append(d.label)
                led = True
        if led:
            continue
        # A label without a leader names a detected object before any leftover piece.
        reach = rules.label_reach_em * em
        k = nearest_region(labels, d.box, reach, sam) or nearest_region(labels, d.box, reach, set(regions))
        if k:
            names.setdefault(named_unit(k, regions), []).append(d.label)
    return names
