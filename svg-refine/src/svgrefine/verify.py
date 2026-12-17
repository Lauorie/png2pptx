"""Hold the assembled slide to the standard over every raster, and send what fails back to pixels.

Each region was judged on its own; the slide is judged as a whole, so what only shows when everything is put
together (a part that covers another, content that was taken for background) is caught here.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from typing import Dict, List

import cv2
import numpy as np

from .config import Fidelity
from .fidelity import apart, flat, flaws, judge, to_view, view_scale
from .regions import Part
from .scene import Scene
from .svgdoc import Renderer, canvas_of

logger = logging.getLogger(__name__)


def render_slide(root, scene: Scene) -> np.ndarray:
    h, w = scene.original.shape[:2]
    renderer = Renderer(root, canvas_of(root, (w, h)))
    return renderer.render(range(len(renderer.drawn)), background=scene.padding)[:, :, :3]


@dataclass(frozen=True)
class Verdict:
    demote: List[int]          # traced parts that fail on the slide
    stray: np.ndarray          # failing raster pixels outside the remaining parts (full size)
    elsewhere: np.ndarray      # failing pixels outside the rasters (full size)
    wrong: np.ndarray          # every pixel the slide fails to reproduce, with the standard's tolerance (full size)
    flawed: np.ndarray         # every flaw the standard does not tolerate, with its rim (full size)
    apart: np.ndarray          # where the original is flat and the slide off it by a step that would show (full size)
    summary: dict


def reproduced(slide: np.ndarray, original: np.ndarray, standard: Fidelity,
               coarse: Dict[float, np.ndarray]) -> np.ndarray:
    """Which pixels of the view the slide reproduces, each judged by the most lenient standard that applies
    there: the plain one, or a blurred one where a kept element is seen at a coarser scale (text, strokes,
    dashes)."""
    h, w = original.shape[:2]
    scale = view_scale(standard, w)
    seen, wanted = to_view(slide, scale), to_view(original, scale)
    ok, _ = judge(seen, wanted, standard)
    vh, vw = ok.shape
    ys, xs = (np.arange(vh) * h // vh), (np.arange(vw) * w // vw)
    margin = int(4 * max(coarse, default=0)) + 2 * standard.align_px + 4
    for blur, area in coarse.items():
        where = area[np.ix_(ys, xs)]
        rows, cols = np.nonzero(where)
        if not len(rows):
            continue
        y0, y1 = max(0, rows.min() - margin), min(vh, rows.max() + 1 + margin)
        x0, x1 = max(0, cols.min() - margin), min(vw, cols.max() + 1 + margin)
        lenient, _ = judge(seen[y0:y1, x0:x1], wanted[y0:y1, x0:x1], replace(standard, blur_sigma=blur, delta_e=standard.coarse_delta_e))
        ok[y0:y1, x0:x1] |= lenient & where[y0:y1, x0:x1]
    return ok


def check(slide: np.ndarray, scene: Scene, labels: np.ndarray, parts: Dict[int, Part], standard: Fidelity,
          coarse: Dict[float, np.ndarray]) -> Verdict:
    """Judge the whole slide against the original."""
    h, w = labels.shape
    ok = reproduced(slide, scene.original, standard, coarse)
    vh, vw = ok.shape
    ys, xs = (np.arange(vh) * h // vh), (np.arange(vw) * w // vw)
    judged = np.ones(ok.shape, bool)
    view_labels, raster = labels[np.ix_(ys, xs)], scene.raster[np.ix_(ys, xs)]
    flaw_labels, areas = flaws(~ok & judged)
    flawed = (areas > standard.max_flaw_px)[flaw_labels]
    flawed[flaw_labels == 0] = False
    demote = []
    for k, part in parts.items():
        mine = view_labels == k
        # Flaws over a small share of a part are painted over; a part flawed all over is shown as pixels.
        if part.paths and mine.any() and (ok[mine].mean() < standard.min_share
                                          or flawed[mine].sum() > standard.mend_share * mine.sum()):
            demote.append(k)
    kept = np.isin(view_labels, [k for k, p in parts.items() if p.paths and k not in demote])

    def full(mask: np.ndarray) -> np.ndarray:
        return cv2.resize(mask.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST) > 0

    # A patch reaches a little past the flaw, to take in the anti-aliased rim of what it redraws.
    grow = np.ones((2 * standard.align_px + 1,) * 2, np.uint8)
    elsewhere = cv2.dilate(full(flawed & ~raster).astype(np.uint8), grow) > 0
    summary = {"raster_share": round(float(ok[raster & judged].mean()), 3) if (raster & judged).any() else None,
               "share": round(float(ok[judged].mean()), 3),
               "flaw": int(areas[1:].max()) if len(areas) > 1 else 0}
    wrong = cv2.dilate(full(~ok).astype(np.uint8), grow) > 0
    anywhere = cv2.dilate(full(flawed).astype(np.uint8), grow) > 0
    scale = view_scale(standard, w)
    off = full(apart(to_view(slide, scale), to_view(scene.original, scale), standard)) & flat(scene.original, standard, w)
    return Verdict(demote, full(flawed & raster & ~kept) & scene.raster, elsewhere & ~scene.raster, wrong, anywhere,
                   off, summary)
