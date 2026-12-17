"""A candidate version of a shape: moved and resized onto the original's drawing of it in the same colour.

Only a proposal, made when the model's own placement fails; overlays.decide keeps whichever version reproduces
the original.
"""
from __future__ import annotations

import re
from copy import deepcopy
from typing import List, Optional, Tuple

import cv2
import numpy as np
from skimage.color import rgb2lab

from . import transforms
from .config import Shapes
from .fonts import css_value
from .svgdoc import Canvas, local

Box = Tuple[int, int, int, int]


def _layers(rgba: np.ndarray, count: int) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """The shape split by colour into at most count layers of alpha, and the layers' colours in CIELAB."""
    alpha = rgba[:, :, 3].astype(np.float32) / 255
    lab = rgb2lab(rgba[:, :, :3]).astype(np.float32)
    solid = lab[alpha > 0.5]
    if not len(solid):
        return None
    k = min(count, len(np.unique(solid.round(), axis=0)))
    cv2.setRNGSeed(0)
    _, _, centres = cv2.kmeans(solid, k, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5), 3,
                               cv2.KMEANS_PP_CENTERS)
    nearest = np.argmin(np.linalg.norm(lab[:, :, None, :] - centres[None, None], axis=3), axis=2)
    return np.dstack([alpha * (nearest == j) for j in range(k)]), centres


def colours_of(rgba: np.ndarray, count: int) -> Optional[np.ndarray]:
    """At most count colours (CIELAB) the shape is drawn in."""
    split = _layers(rgba, count)
    return split[1] if split is not None else None


TIE = 1e-5


def reach_of(box: Box, rules: Shapes) -> float:
    """How far around a shape its counterpart in the original is looked for."""
    x0, y0, x1, y1 = box
    return max(rules.min_pad_px, rules.pad_share * min(x1 - x0, y1 - y0))


def own_colour(original: np.ndarray, rgba: np.ndarray, reach: float, delta_e: float, rules: Shapes) -> np.ndarray:
    """Pixels around the shape where the original continues it: of the shape's colours, joined to it, within
    reach. The shape answers for them: if it falls short of the original's drawing, what shows there instead is
    whatever lies beneath it."""
    cover = rgba[:, :, 3] > 0
    split = _layers(rgba, rules.colours)
    if split is None:
        return np.zeros(cover.shape, bool)
    lab = rgb2lab(original).astype(np.float32)
    match = np.zeros(cover.shape, bool)
    for c in split[1]:
        match |= np.linalg.norm(lab - c, axis=2) <= delta_e
    r = int(np.ceil(reach))
    ring = (cv2.dilate(cover.astype(np.uint8), np.ones((2 * r + 1,) * 2, np.uint8)) > 0) & ~cover
    _, comp = cv2.connectedComponents(((match & ring) | cover).astype(np.uint8), connectivity=8)
    return np.isin(comp, np.unique(comp[cover])) & ring & match


class _Level:
    """The search at one scale: a mapping of the shape is worth the pixels where a layer of it lands on that
    layer's matches, less those where it lands further than reach pixels from any. Within reach a pixel off its
    match is no miss; it is a hit only when exact (exact=False counts it as one: a rough search's start).
    Otherwise every shape would grow until its rim reaches the edge of the tolerance, where more of it is worth
    more. Matches are found at full size and kept when shrunk, so a hairline still counts."""

    def __init__(self, layers, matches: List[np.ndarray], seen, f: float, reach: int, exact: bool):
        size = (max(1, round(seen.shape[1] * f)), max(1, round(seen.shape[0] * f)))
        shrink = lambda a: cv2.resize(a, size, interpolation=cv2.INTER_AREA) if f < 1 else a   # noqa: E731
        self.layers = shrink(layers.astype(np.float32)).reshape(size[1], size[0], -1)
        look = shrink(seen.astype(np.float32))
        grow = np.ones((2 * reach + 1,) * 2, np.uint8)
        near = [shrink(cv2.dilate(m.astype(np.uint8), grow).astype(np.float32)) > 0 for m in matches]
        hits = [shrink(m.astype(np.float32)) > 0 for m in matches] if exact else near
        self.worth = np.dstack([look * np.where(h, 1.0, np.where(n, 0.0, -1.0))
                                for h, n in zip(hits, near, strict=True)]).astype(np.float32)
        self.f = f
        ys, xs = np.nonzero(self.layers.any(axis=2))
        self.extent = (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1) if len(xs) else None
        self.known: dict = {}

    def _mapping(self, have, want) -> np.ndarray:
        f = self.f
        sx = (want[2] - want[0]) / max(1e-6, have[2] - have[0])
        sy = (want[3] - want[1]) / max(1e-6, have[3] - have[1])
        return np.float32([[sx, 0, f * (want[0] - sx * have[0])], [0, sy, f * (want[1] - sy * have[1])]])

    def _region(self, m: np.ndarray) -> Tuple[int, int, int, int]:
        """The pixels the shape mapped by m can touch: a linearly sampled pixel reaches one scale beyond."""
        xs = [m[0, 0] * x + m[0, 2] for x in self.extent[0::2]]
        ys = [m[1, 1] * y + m[1, 2] for y in self.extent[1::2]]
        rim = int(np.ceil(max(m[0, 0], m[1, 1]))) + 1
        return (int(np.floor(min(xs))) - rim, int(np.floor(min(ys))) - rim,
                int(np.ceil(max(xs))) + rim, int(np.ceil(max(ys))) + rim)

    def _mapped(self, m: np.ndarray, region) -> np.ndarray:
        x0, y0, x1, y1 = region
        m = m.copy()
        m[:, 2] -= (x0, y0)
        moved_ = cv2.warpAffine(self.layers, m, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR)
        return moved_.reshape(y1 - y0, x1 - x0, -1)

    def _worth_over(self, region) -> np.ndarray:
        """The worth over region, nothing off the canvas."""
        x0, y0, x1, y1 = region
        h, w, k = self.worth.shape
        out = np.zeros((y1 - y0, x1 - x0, k), np.float32)
        cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        if cx1 > cx0 and cy1 > cy0:
            out[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0] = self.worth[cy0:cy1, cx0:cx1]
        return out

    def value(self, have, want) -> float:
        key = (tuple(have), tuple(want))
        if key not in self.known:
            if self.extent is None:
                self.known[key] = 0.0
            else:
                m = self._mapping(have, want)
                region = self._region(m)
                self.known[key] = float((self._mapped(m, region) * self._worth_over(region)).sum())
        return self.known[key]

    def shifts(self, have, start, n: int, step: float) -> np.ndarray:
        """The values of start shifted by (i - n, j - n) steps, as [i, j]: for shifts by whole pixels of this
        level, one correlation of the shape mapped onto start with the worth around it."""
        s = self.f * step
        if self.extent is None or abs(s - round(s)) > 1e-9:
            return np.array([[self.value(have, (start[0] + i * step, start[1] + j * step, start[2] + i * step,
                                                start[3] + j * step)) for j in range(-n, n + 1)]
                             for i in range(-n, n + 1)])
        s = int(round(s))
        m = self._mapping(have, start)
        x0, y0, x1, y1 = region = self._region(m)
        moved_ = self._mapped(m, region)
        around = self._worth_over((x0 - n * s, y0 - n * s, x1 + n * s, y1 + n * s))
        found = sum(cv2.matchTemplate(np.ascontiguousarray(around[:, :, c]), np.ascontiguousarray(moved_[:, :, c]),
                                      cv2.TM_CCORR) for c in range(moved_.shape[2]))
        return found[::s, ::s].T


def _refine(level: _Level, have, start, reach: float, step: float, sized, rules: Shapes):
    """Shift start over a grid within reach, then move each side alone, in steps of step pixels."""
    def shifted(dx, dy):
        return (start[0] + dx, start[1] + dy, start[2] + dx, start[3] + dy)

    n = int(reach // step)
    values = level.shifts(have, start, n, step)
    # Values summed in another order differ in their last digits: equal ones are told apart by the least move.
    tie = TIE * max(1.0, float(np.abs(values).max()))
    i, j = min(np.argwhere(values >= values.max() - tie), key=lambda ij: ((ij[0] - n) ** 2 + (ij[1] - n) ** 2, *ij))
    best = shifted((i - n) * step, (j - n) * step)
    best_value = level.value(have, best)
    for _ in range(2):
        for side in (s for s in range(4) if sized[s % 2]):
            anchor = best
            for i in range(-n, n + 1):
                trial = list(anchor)
                trial[side] += i * step
                length = (trial[2] - trial[0], trial[3] - trial[1])[side % 2]
                if not rules.min_ratio <= length / (have[2 + side % 2] - have[side % 2]) <= rules.max_ratio:
                    continue
                value = level.value(have, tuple(trial))
                if value > best_value + tie:
                    best, best_value = tuple(trial), value
    return best, best_value


def placement(rgba: np.ndarray, original: np.ndarray, seen: np.ndarray, have: Box, delta_e: float, align_px: int,
              rules: Shapes) -> Optional[Box]:
    """Where the original draws this shape: the box (in the pixels of rgba, which have boxes) that best lays the
    shape over pixels of its own colours."""
    split = _layers(rgba, rules.colours)
    if split is None:
        return None
    layers, centres = split
    lab = rgb2lab(original).astype(np.float32)
    return laid(layers, [np.linalg.norm(lab - c, axis=2) <= delta_e for c in centres], seen, have, align_px, rules)


def laid(layers: np.ndarray, matches: List[np.ndarray], seen: np.ndarray, have: Box, align_px: int,
         rules: Shapes) -> Optional[Box]:
    """The box that best lays the layers of a shape (boxed at have) on their matches: searched on a shrunk view
    first, tolerating misses of a search step, then at full size, where a miss within align_px is no miss (as the
    standard has it: an anti-aliased rim) and no hit either. None when no move does better than staying."""
    x0, y0, x1, y1 = have
    reach = reach_of(have, rules)
    # A side too short to measure is not resized: the shape only moves across it.
    sized = [x1 - x0 > 2 * rules.min_pad_px, y1 - y0 > 2 * rules.min_pad_px]
    f = min(1.0, rules.search_px / max(seen.shape[:2]))
    step = max(1.0 / f, reach / rules.grid)                  # in full-size pixels, at least one shrunk pixel
    coarse = _Level(layers, matches, seen, f, max(align_px, round(step)), exact=False)
    rough, _ = _refine(coarse, have, have, reach, step, sized, rules)
    fine = _Level(layers, matches, seen, 1.0, align_px, exact=True)
    best, best_value = max((_refine(fine, have, s, step, 1.0, sized, rules) for s in (rough, have)), key=lambda r: r[1])
    want = tuple(int(round(v)) for v in best)
    stay = fine.value(have, have)
    if best_value <= stay + TIE * max(1.0, abs(stay)) or max(abs(a - b) for a, b in zip(want, have, strict=True)) < 1:
        return None
    return want


def _in_place(el, parent, root, canvas: Canvas, in_pixels: np.ndarray):
    """A copy of el (a child of parent) whose drawing is mapped by in_pixels (canvas pixels)."""
    to_units = np.array([[1 / canvas.sx, 0, canvas.x], [0, 1 / canvas.sy, canvas.y], [0, 0, 1]])
    in_units = to_units @ in_pixels @ np.linalg.inv(to_units)
    outer = transforms.ctm(parent, root)
    own = transforms.parse(el.get("transform"))
    out = deepcopy(el)
    out.set("transform", transforms.attribute(np.linalg.inv(outer) @ in_units @ outer @ own))
    return out


def moved(el, parent, root, canvas: Canvas, have: Box, want: Box, rules: Shapes):
    """A copy of el whose drawing, boxed at have (canvas pixels), is boxed at want. A side too short to measure
    keeps its length and is centred."""
    scale, shift = [], []
    for a0, a1, b0, b1 in ((have[0], have[2], want[0], want[2]), (have[1], have[3], want[1], want[3])):
        s = (b1 - b0) / (a1 - a0) if a1 - a0 > rules.min_pad_px else 1.0
        scale.append(s)
        shift.append((b0 + b1) / 2 - s * (a0 + a1) / 2)
    return _in_place(el, parent, root, canvas, np.array([[scale[0], 0, shift[0]], [0, scale[1], shift[1]], [0, 0, 1]]))


def translated(el, parent, root, canvas: Canvas, offset: Tuple[float, float]):
    """A copy of el drawn offset (canvas pixels) from where it is."""
    return _in_place(el, parent, root, canvas, np.array([[1, 0, offset[0]], [0, 1, offset[1]], [0, 0, 1]]))


def is_outline(el, css: str) -> bool:
    """Whether el is seen only through its stroke."""
    fill = (css_value(el, css, "fill") or ("none" if local(el) == "line" else "black")).strip()
    stroke = (css_value(el, css, "stroke") or "none").strip()
    return fill in {"none", "transparent"} and stroke not in {"none", "transparent"}


def restroked(el, css: str, ink: float, rules: Shapes):
    """A copy of el whose stroke is as heavy as the original's: its width scaled by the ink ratio."""
    width = float(re.match(r"\s*([-+]?(?:\d+\.?\d*|\.\d+))", css_value(el, css, "stroke-width") or "1").group(1))
    out = deepcopy(el)
    scaled = width * min(rules.max_ratio, max(rules.min_ratio, ink))
    out.set("style", f"{out.get('style') or ''};stroke-width:{scaled:.4g}".lstrip(";"))
    return out
