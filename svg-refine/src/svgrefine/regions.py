"""Rebuild each region of a raster as flat-colour paths when they reproduce it; keep its pixels otherwise.

Pixel regions that touch are merged into one picture, so a photograph stays one picture however it was cut.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from scipy.ndimage import binary_fill_holes

from .budget import coarser, fitted, weight
from .config import Config
from .fidelity import composite, score
from .scene import Scene
from .shading import Ramp, filled_shapes, shaded
from .trace import flat_rgba, render_paths, resolved_rgba, supersampling, vectorize

logger = logging.getLogger(__name__)


@dataclass
class Part:
    key: int
    origin: Tuple[int, int]
    paths: list
    image: int                      # the model <image> it replaces
    attempts: List[dict] = field(default_factory=list)


@dataclass
class Picture:
    origin: Tuple[int, int]
    rgba: np.ndarray
    image: int
    regions: List[int]


def _crop(shape, bbox, margin: int) -> Tuple[int, int, int, int]:
    h, w = shape
    x0, y0, x1, y1 = bbox
    return max(0, x0 - margin), max(0, y0 - margin), min(w, x1 + margin), min(h, y1 + margin)


def _owner(scene: Scene, mask: np.ndarray) -> int:
    values, counts = np.unique(scene.owner[mask], return_counts=True)
    keep = values >= 0
    return int(values[keep][np.argmax(counts[keep])]) if keep.any() else scene.images[0]


def trace_region(clean: np.ndarray, under: np.ndarray, labels: np.ndarray, k: int, bbox, owner: int, pictured: bool,
                 cfg: Config) -> Part:
    """Region k of clean as flat-colour paths drawn over under; owner is the raster it replaces. The first
    attempt that reproduces it, else the one with the least of it flawed: a part stays a drawing of paths however
    close it comes, pixels nobody can recolour or reshape. Only what takes more paths than a drawing has (a
    photograph, a texture) is left without paths, for the caller to show as its pixels."""
    rules = cfg.trace
    cx0, cy0, cx1, cy1 = _crop(labels.shape, bbox, rules.dilate + 2)
    window = labels[cy0:cy1, cx0:cx1]
    own = window == k
    inside = own.copy()
    if rules.dilate:
        grown = cv2.dilate(inside.astype(np.uint8), np.ones((2 * rules.dilate + 1,) * 2, np.uint8)) > 0
        inside |= grown & (window > 0)
    crop, beneath = clean[cy0:cy1, cx0:cx1], under[cy0:cy1, cx0:cx1]
    part = Part(k, (cx0, cy0), [], owner)
    budget = rules.max_paths_per_kpx * own.sum() / 1000
    # Anti-aliasing resolved first, traced finer than drawn; if that is not faithful, posterized as drawn. Each
    # with the fewest colours within tolerance, then the most allowed.
    scale = supersampling(crop.shape[:2], rules)
    closest = None
    for tolerance, fewest, fine in ((rules.colour_tolerance, 2, True), (0.0, rules.max_colours, True),
                                    (rules.colour_tolerance, 2, False), (0.0, rules.max_colours, False)):
        if fine:
            paths = vectorize(resolved_rgba(crop, beneath, inside, rules, tolerance, fewest, rules.max_colours, scale),
                              rules.speckle, scale)
        else:
            paths = vectorize(flat_rgba(crop, beneath, inside, rules, tolerance, fewest, rules.max_colours),
                              rules.speckle, 1)
        drawn = composite(render_paths(paths, cx1 - cx0, cy1 - cy0), beneath)
        result = score(drawn, crop, own, cfg.fidelity, labels.shape[1])
        simple = bool(len(paths) <= max(budget, rules.drawing_paths))
        part.attempts.append({**result.as_dict(), "paths": len(paths), "simple": simple, "scale": scale if fine else 1,
                              "resolved": fine})
        if result.passes(cfg.fidelity):
            part.paths = paths
            return part
        if paths and (closest is None or (result.flawed, -result.share) < closest[0]):
            closest = ((result.flawed, -result.share), paths)
        # Off for now: PowerPoint draws the gradient a little differently, and what is traced over it then shows as
        # blotches (adenine, dev, 2026-12-17).
        if len(part.attempts) > 1 or not cfg.shading.regions:
            continue
        # Flat in a few colours it is not: shaded evenly, it is one shape filled with a gradient, and what stands
        # out from the shading is traced over that as over a ground.
        shade = shaded(crop, beneath, own, inside, k, cfg.shading, cfg.fidelity.delta_e, rules.speckle, rules.rim_px,
                       rules.mix_distance, rules.under_tolerance)
        if shade is None:
            continue
        for tolerance, fewest in ((rules.colour_tolerance, 2), (0.0, rules.max_colours)):
            paths = shade[0] + vectorize(resolved_rgba(crop, shade[1], inside & ~shade[2], rules, tolerance, fewest, rules.max_colours,
                                                       scale), rules.speckle, scale)
            drawn = composite(render_paths(paths, cx1 - cx0, cy1 - cy0), beneath)
            result = score(drawn, crop, own, cfg.fidelity, labels.shape[1])
            part.attempts.append({**result.as_dict(), "paths": len(paths), "simple": True, "scale": scale, "resolved": True,
                                  "shaded": True})
            if result.passes(cfg.fidelity):
                part.paths = paths
                return part
            if closest is None or (result.flawed, -result.share) < closest[0]:
                closest = ((result.flawed, -result.share), paths)
    # Paths that leave much of the region unreproduced are no drawing of it (a photograph, an icon of a few
    # pixels): it is then shown as its own pixels, a part like the others.
    # A drawing is smooth between its edges (flat, or shaded evenly); a photograph has grain everywhere.
    grey = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY).astype(np.float32)
    grain = np.abs(grey - cv2.blur(grey, (3, 3)))
    tones = float((grain[own] <= rules.drawing_grain).mean()) if own.any() else 1.0
    part.attempts.append({"tones": round(tones, 3), "flawed": closest[0][0] if closest else None,
                          "paths": part.attempts[-1]["paths"]})
    # Pixels only where three things agree: the model itself shows a picture there, the paths leave much of it
    # unreproduced, and it has a photograph's grain. Any one alone is common in drawings.
    photograph = pictured and tones < rules.drawing_tone_share and (
        closest is None or closest[0][0] > rules.drawing_flaw * own.sum())
    if closest is not None and not photograph:
        part.paths = closest[1]
    return part


def fill_regions(fills: np.ndarray, colours: List[Tuple[int, int, int]], labels: np.ndarray,
                 regions: Dict[int, dict]) -> None:
    """The grounds (scene.grounds) as regions of their own, beneath the rest: each keeps as its label the pixels no
    other region has, and as its solid (origin and mask) all it covers, what lies on it included."""
    for f, colour in enumerate(colours, start=1):
        solid = fills == f
        ys, xs = np.nonzero(solid)
        if not len(xs):
            continue
        k = max(regions, default=0) + 1
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        labels[solid & (labels == 0)] = k
        regions[k] = {"kind": "fill", "parent": 0, "mask_area": int(len(xs)), "area": int((labels == k).sum()),
                      "bbox": [x0, y0, x1, y1], "solid": solid[y0:y1, x0:x1], "colour": colour}


def line_regions(lines: list, labels: np.ndarray, regions: Dict[int, dict]) -> None:
    """The straight lines (lines.straight_lines) as regions of their own, each a stroked path."""
    for line in lines:
        (x0, y0, x1, y1), mask = line.taken
        k = max(regions, default=0) + 1
        window = labels[y0:y1, x0:x1]
        window[mask & (window == 0)] = k
        regions[k] = {"kind": "line", "parent": 0, "mask_area": int(mask.sum()), "area": int((window == k).sum()),
                      "bbox": [x0, y0, x1, y1], "line": line}


def trace_fill(k: int, region: dict, owner: int, cfg: Config) -> Part:
    """A ground as one shape of its colour, or filled with its shading."""
    x0, y0, x1, y1 = region["bbox"]
    if isinstance(region["colour"], Ramp):
        paths = filled_shapes(region["colour"].moved(-x0, -y0), region["solid"], f"shade{k}", cfg.trace.speckle,
                              cfg.shading.min_area)
    else:
        rgba = np.zeros((y1 - y0, x1 - x0, 4), np.uint8)
        rgba[region["solid"]] = (*region["colour"], 255)
        paths = vectorize(rgba, cfg.trace.speckle, 1)
    part = Part(k, (x0, y0), paths, owner)
    part.attempts.append({"paths": len(part.paths), "fill": True, "shaded": isinstance(region["colour"], Ramp)})
    return part


def rebuild(clean: np.ndarray, under: np.ndarray, scene: Scene, labels: np.ndarray, regions: Dict[int, dict],
            others: int, cfg: Config):
    # Every part is drawn where the lowest raster stood, in one order: placed each with the raster it covers, a
    # ground would be drawn over the things lying on it whenever those belong to an earlier raster.
    home = scene.images[0]
    for r in regions.values():
        r["image"] = home
    parts: Dict[int, Part] = {}
    failed = np.zeros(labels.shape, bool)
    for k, r in regions.items():
        if r["kind"] == "container" or not r["bbox"]:
            continue
        if r["kind"] == "line":
            parts[k] = Part(k, (0, 0), r["line"].paths(), home, [{"paths": 1 + len(r["line"].heads), "line": True}])
            r["attempts"] = parts[k].attempts
            continue
        part = (trace_fill(k, r, home, cfg) if r["kind"] == "fill"
                else trace_region(clean, under, labels, k, r["bbox"], home, _owner(scene, labels == k) != home, cfg))
        r["attempts"] = part.attempts
        if part.paths or part.attempts[-1]["paths"] == 0:
            parts[k] = part
        else:
            failed |= labels == k
            r["failed"] = part.attempts
    # The slide as a whole has a budget tracing part by part knows nothing of (see budget).
    def retrace(k: int, step: int) -> Tuple[int, float]:
        part = trace_region(clean, under, labels, k, regions[k]["bbox"], home, False, coarser(cfg, step))
        if not part.paths:
            return weights[k]
        parts[k] = part
        regions[k]["attempts"] = part.attempts
        return weight(part.paths)

    traced = {k for k, r in regions.items() if k in parts and r["kind"] not in ("line", "fill")}
    weights = {k: weight(parts[k].paths) for k in traced}
    fixed = sum(len(parts[k].paths) for k in parts if k not in traced)
    steps, dropped = fitted(weights, others + fixed, retrace, cfg.converter)
    for k, step in steps.items():
        regions[k]["coarser"] = step
    for k in dropped:
        del parts[k]
        failed |= labels == k
        regions[k]["failed"] = regions[k]["attempts"]
    pictures = pictures_for(failed, clean, scene, labels, regions, scene.raster, home)
    logger.info("regions traced %d, kept as pixels %d (in %d pictures)", len(parts),
                sum(len(p.regions) for p in pictures), len(pictures))
    return parts, pictures


def pictures_for(failed: np.ndarray, clean: np.ndarray, scene: Scene, labels: np.ndarray, regions: Dict[int, dict],
                 within: np.ndarray, owner: Optional[int]) -> List[Picture]:
    """The pixels of failed areas, touching ones merged into one picture with its holes filled (inside within);
    each placed with the raster it covers most, or with owner when given."""
    pictures = []
    joined = cv2.dilate(failed.astype(np.uint8), np.ones((3, 3), np.uint8))
    n, comp = cv2.connectedComponents(joined, connectivity=8)
    for c in range(1, n):
        mask = binary_fill_holes((comp == c) & failed) & within
        if not mask.any():
            continue
        ys, xs = np.nonzero(mask)
        x0, y0, x1, y1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        rgba = np.dstack([clean[y0:y1, x0:x1], mask[y0:y1, x0:x1].astype(np.uint8) * 255])
        keys = sorted({int(v) for v in np.unique(labels[mask]) if v in regions})
        pictures.append(Picture((int(x0), int(y0)), rgba, _owner(scene, mask) if owner is None else owner, keys))
    return pictures
