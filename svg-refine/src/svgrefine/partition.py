"""Turn overlapping SAM3 masks into disjoint regions with a containment tree.

Every content pixel ends in exactly one region: the smallest kept SAM mask covering it (masks grow a few
pixels over their own outline first), else a connected piece of the uncovered content, which is cut along its
drawn outlines when large.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List, Tuple

import cv2
import numpy as np
from PIL import Image

from .config import Partition

logger = logging.getLogger(__name__)


def load_masks(pred_dir: Path, rules: Partition) -> List[dict]:
    preds = json.loads((pred_dir / "predictions.json").read_text())["predictions"]
    out = []
    for p in preds:
        m = np.asarray(Image.open(pred_dir / Path(p["mask_path"]).name)) > 0
        n, lab, st, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
        if n < 2:
            continue
        areas = st[1:, cv2.CC_STAT_AREA]
        if areas.max() / areas.sum() < rules.min_main_fraction or areas.sum() < rules.min_area:
            continue
        keep = np.isin(lab, 1 + np.nonzero(areas >= 0.05 * areas.sum())[0])
        out.append({"sam_id": p["id"], "category": p["category"], "score": p["score"], "mask": keep})
    return out


def box_of(mask: np.ndarray) -> Tuple[int, int, int, int]:
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1) if len(xs) else (0, 0, 0, 0)


def overlap(a: dict, b: dict) -> int:
    """Pixels two masks share, counted inside the intersection of their boxes."""
    x0, y0 = max(a["box"][0], b["box"][0]), max(a["box"][1], b["box"][1])
    x1, y1 = min(a["box"][2], b["box"][2]), min(a["box"][3], b["box"][3])
    if x0 >= x1 or y0 >= y1:
        return 0
    return int((a["mask"][y0:y1, x0:x1] & b["mask"][y0:y1, x0:x1]).sum())


def dedupe(masks: List[dict], iou_limit: float) -> List[dict]:
    kept: List[dict] = []
    for m in sorted(masks, key=lambda r: -r["score"]):
        m["box"], m["area"] = box_of(m["mask"]), int(m["mask"].sum())
        duplicate = False
        for k in kept:
            inter = overlap(m, k)
            if inter and inter / (m["area"] + k["area"] - inter) >= iou_limit:
                duplicate = True
                break
        if not duplicate:
            kept.append(m)
    return kept


def split_by_outline(piece: np.ndarray, luma: np.ndarray, rules: Partition) -> List[np.ndarray]:
    ink = (luma < rules.outline_luma) & piece
    interior = piece & ~(cv2.dilate(ink.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
    n, lab, st, _ = cv2.connectedComponentsWithStats(interior.astype(np.uint8), connectivity=4)
    seeds = np.zeros(piece.shape, np.int32)
    k = 0
    for c in range(1, n):
        if st[c, cv2.CC_STAT_AREA] >= rules.min_segment:
            k += 1
            seeds[lab == c] = k
    if k <= 1:
        return [piece]
    for _ in range(200):
        todo = piece & (seeds == 0)
        if not todo.any():
            break
        grown = cv2.dilate(seeds.astype(np.float32), np.ones((3, 3), np.uint8)).astype(np.int32)
        seeds = np.where(todo, grown, seeds)
    return [(seeds == i) & piece for i in range(1, k + 1) if ((seeds == i) & piece).any()]


def partition(content: np.ndarray, clean: np.ndarray, sam_dir: Path | None, rules: Partition) -> Tuple[np.ndarray, Dict[int, dict]]:
    h, w = content.shape
    masks = dedupe(load_masks(sam_dir, rules), rules.iou_limit) if sam_dir else []
    for m in masks:
        m["mask"] &= content
        m["box"], m["area"] = box_of(m["mask"]), int(m["mask"].sum())
    masks = [m for m in masks if m["area"] >= rules.min_area]
    masks.sort(key=lambda r: -r["area"])

    labels = np.zeros((h, w), np.int32)
    regions: Dict[int, dict] = {}
    for i, m in enumerate(masks, start=1):   # largest first, so smaller masks overwrite: pixel -> smallest mask
        labels[m["mask"]] = i
        regions[i] = {"kind": "sam", "sam_id": m["sam_id"], "category": m["category"], "score": round(m["score"], 3),
                      "mask_area": int(m["mask"].sum()), "parent": 0}
    for i, m in enumerate(masks, start=1):
        best = None
        for j, other in enumerate(masks, start=1):
            if j == i or regions[j]["mask_area"] <= regions[i]["mask_area"]:
                continue
            if overlap(m, other) >= rules.contain * regions[i]["mask_area"]:
                if best is None or regions[j]["mask_area"] < regions[best]["mask_area"]:
                    best = j
        regions[i]["parent"] = best or 0

    for _ in range(rules.grow):
        grown = cv2.dilate(labels.astype(np.float32), np.ones((3, 3), np.uint8)).astype(np.int32)
        labels = np.where(content & (labels == 0), grown, labels)

    luma = clean.astype(np.float64) @ np.array([0.299, 0.587, 0.114])
    residual = content & (labels == 0)
    n, lab, st, _ = cv2.connectedComponentsWithStats(residual.astype(np.uint8), connectivity=8)
    next_id = len(masks) + 1
    for c in range(1, n):
        if st[c, cv2.CC_STAT_AREA] < rules.min_residual:
            continue
        piece = lab == c
        segments = split_by_outline(piece, luma, rules) if st[c, cv2.CC_STAT_AREA] >= rules.split_area else [piece]
        if len(segments) == 1:
            labels[piece] = next_id
            regions[next_id] = {"kind": "residual", "mask_area": int(piece.sum()), "parent": 0}
            next_id += 1
            continue
        container = next_id
        regions[container] = {"kind": "container", "mask_area": int(piece.sum()), "parent": 0}
        next_id += 1
        for seg in segments:
            labels[seg] = next_id
            regions[next_id] = {"kind": "segment", "mask_area": int(seg.sum()), "parent": container}
            next_id += 1
    specks = content & (labels == 0)   # tiny uncovered specks join the region they touch
    for _ in range(6):
        if not specks.any():
            break
        grown = cv2.dilate(labels.astype(np.float32), np.ones((3, 3), np.uint8)).astype(np.int32)
        labels = np.where(specks & (labels == 0), grown, labels)
        specks = content & (labels == 0)

    # A region is one connected thing. A mask laid over a whole panel takes in everything drawn there, however far
    # apart: each connected piece of it large enough to stand alone becomes a region of its own beside it, and the
    # small ones are left to be grouped below.
    for k in list(regions):
        if regions[k]["kind"] == "container":
            continue
        own = (labels == k).astype(np.uint8)
        n, lab, st, _ = cv2.connectedComponentsWithStats(own, connectivity=8)
        if n <= 2:
            continue
        main = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
        for c in range(1, n):
            if c == main:
                continue
            piece = lab == c
            if st[c, cv2.CC_STAT_AREA] < rules.min_residual:
                labels[piece] = 0
                continue
            labels[piece] = next_id
            regions[next_id] = {"kind": "residual", "mask_area": int(st[c, cv2.CC_STAT_AREA]), "parent": regions[k]["parent"]}
            next_id += 1

    # What is still left (pieces too small to stand alone, touching nothing) is content all the same: those near
    # one another are one part (the dashes of a line, a row of dots).
    left = (content & (labels == 0)).astype(np.uint8)
    if left.any():
        near = cv2.dilate(left, np.ones((2 * rules.piece_gap + 1,) * 2, np.uint8))
        n, groups = cv2.connectedComponents(near, connectivity=8)
        groups[left == 0] = 0
        for c in range(1, n):
            piece = groups == c
            if piece.any():
                labels[piece] = next_id
                regions[next_id] = {"kind": "residual", "mask_area": int(piece.sum()), "parent": 0}
                next_id += 1

    for k, r in regions.items():
        ys, xs = np.nonzero(labels == k)
        r["area"] = int(len(xs))
        r["bbox"] = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1] if len(xs) else None
    for k, r in regions.items():
        if r["kind"] == "container":
            kids = [c for c in regions.values() if c["parent"] == k and c["bbox"]]
            r["bbox"] = [min(c["bbox"][0] for c in kids), min(c["bbox"][1] for c in kids),
                         max(c["bbox"][2] for c in kids), max(c["bbox"][3] for c in kids)] if kids else None
            r["area"] = sum(c["area"] for c in kids)
    kept = {k: r for k, r in regions.items() if r["area"] > 0}
    for r in kept.values():
        # A mask wholly covered by smaller ones keeps no pixels: its children hang from the nearest one kept.
        while r["parent"] and r["parent"] not in kept:
            r["parent"] = regions[r["parent"]]["parent"]
    regions = kept
    kinds = [r["kind"] for r in regions.values()]
    logger.info("regions %d: sam %d, residual %d, segments %d", len(regions), kinds.count("sam"),
                kinds.count("residual"), kinds.count("segment"))
    return labels, regions
