"""Dashed and dotted lines: rows of short marks, evenly spaced along one straight line, rebuilt as one dashed stroke.

A tracer makes each dash a blob of its own, or drops it as a speck. A row of them is one line with a dash pattern:
found by walking from mark to mark at an even step, drawn as a stroke, and kept when its rendering reproduces the
marks.
"""
from __future__ import annotations

import logging
from collections import Counter
from typing import List, Tuple, Union

import cv2
import numpy as np

from .config import Fidelity, Lines
from .fidelity import composite, for_stroke, score
from .lines import NEIGHBOURS, Line, with_heads
from .trace import render_paths

logger = logging.getLogger(__name__)


def _marks(thin: np.ndarray, depth: np.ndarray, longest: float, widest: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The short marks in a mask of thin ink: their labels, and per mark its centre, its direction (unit vector along
    it), and its length and breadth. A mark as broad as it is long (a dot) has no direction of its own. Measured by
    the ink the pixels hold (depth: how far each is from the ground), soft edges included: a mark's length is that of
    the bar with its spread, its breadth what the ink it holds leaves across."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(thin.astype(np.uint8), connectivity=8)
    edged = cv2.dilate(labels.astype(np.float32), NEIGHBOURS).astype(np.int32)       # with the soft edge about each
    edged[labels > 0] = labels[labels > 0]
    h, w = thin.shape
    keep, middle, heading, sizes = [], [], [], []
    for c in range(1, count):
        if max(stats[c, cv2.CC_STAT_WIDTH], stats[c, cv2.CC_STAT_HEIGHT]) > longest or stats[c, cv2.CC_STAT_AREA] < 2:
            continue
        x0, y0 = max(0, stats[c, cv2.CC_STAT_LEFT] - 1), max(0, stats[c, cv2.CC_STAT_TOP] - 1)
        x1 = min(w, stats[c, cv2.CC_STAT_LEFT] + stats[c, cv2.CC_STAT_WIDTH] + 1)
        y1 = min(h, stats[c, cv2.CC_STAT_TOP] + stats[c, cv2.CC_STAT_HEIGHT] + 1)
        ys, xs = np.nonzero(edged[y0:y1, x0:x1] == c)
        ink = depth[y0:y1, x0:x1][ys, xs].astype(np.float64)
        ink = ink / ink.max()
        points = np.stack([xs + x0, ys + y0], axis=1).astype(np.float64)
        centre = (points * ink[:, None]).sum(axis=0) / ink.sum()
        offset = points - centre
        spread = (offset[:, :, None] * offset[:, None, :] * ink[:, None, None]).sum(axis=0) / ink.sum()
        values, vectors = np.linalg.eigh(spread + 1e-9 * np.eye(2))
        long_side = max(1.0, float(np.sqrt(12 * values[1])))
        short_side = float(ink.sum()) / long_side
        if short_side > widest:
            continue
        keep.append(c)
        middle.append(centre)
        heading.append(vectors[:, 1])
        sizes.append((long_side, short_side))
    return labels, np.array(keep, int), np.array(middle).reshape(-1, 2), np.array(heading).reshape(-1, 2), np.array(
        sizes).reshape(-1, 2)


def _row(start: int, second: int, middle: np.ndarray, free: np.ndarray, slack: float) -> List[int]:
    """The marks met walking on from start through second at their step, both ways."""
    row = [start, second]
    for forward in (True, False):
        while True:
            last, before = (row[-1], row[-2]) if forward else (row[0], row[1])
            step = (middle[row[-1]] - middle[row[0]]) / (len(row) - 1) * (1 if forward else -1)
            ahead = middle[last] + step
            near = np.linalg.norm(middle - ahead, axis=1)
            near[~free] = np.inf
            near[row] = np.inf
            nxt = int(np.argmin(near))
            pace = float(np.linalg.norm(step))
            # On the line the row runs along, at about its step: the mark round a frame's corner is none of it.
            aside = abs(float((middle[nxt] - ahead) @ np.array([-step[1], step[0]]))) / max(1e-6, pace)
            if not np.isfinite(near[nxt]) or near[nxt] > max(slack, 0.3 * pace) or aside > slack or nxt == before:
                break
            row = row + [nxt] if forward else [nxt] + row
    return row


def dashed_lines(rgb: np.ndarray, under: np.ndarray, raster: np.ndarray, taken: np.ndarray, content_distance: float,
                 rules: Lines, standard: Fidelity) -> Tuple[List[Line], np.ndarray]:
    """The dashed and dotted straight lines drawn in rgb over under (what is taken already aside), and the pixels
    they stand for."""
    h, w = rgb.shape[:2]
    unit = max(1.0, w / standard.view_width)
    widest = int(np.ceil(rules.max_width * unit))
    values, beneath = rgb.astype(np.float32), under.astype(np.float32)
    ink = (np.linalg.norm(values - beneath, axis=2) > content_distance) & raster & ~taken
    body = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * widest + 1,) * 2)
    thick = cv2.dilate(cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_OPEN, body), NEIGHBOURS) > 0
    labels, ids, middle, heading, size = _marks(ink & ~thick, np.linalg.norm(values - beneath, axis=2),
                                                rules.min_length * unit, widest + 1)
    found: List[Line] = []
    gone = np.zeros((h, w), bool)
    free = np.ones(len(ids), bool)
    refused: Counter = Counter()
    slack = rules.tolerance * unit
    order = np.lexsort((middle[:, 0], middle[:, 1])) if len(ids) else []
    for i in order:
        if not free[i]:
            continue
        apart = np.linalg.norm(middle - middle[i], axis=1)
        apart[~free] = np.inf
        apart[i] = np.inf
        best: List[int] = []
        for j in np.argsort(apart)[:4]:
            if not np.isfinite(apart[j]) or apart[j] - (size[i, 0] + size[j, 0]) / 2 > rules.max_dash_gap * max(size[i, 0], size[i, 1]):
                continue
            row = _row(int(i), int(j), middle, free, slack)
            if len(row) > len(best):
                best = row
        if len(best) < rules.min_dashes:
            continue
        line = _dashed(best, labels, ids, middle, heading, size, values, beneath, slack, rules, unit)
        if isinstance(line, str):
            refused[line] += 1
            continue
        x0, y0, x1, y1 = line.taken[0]
        drawn = composite(render_paths([line.path((x0, y0))], x1 - x0, y1 - y0), under[y0:y1, x0:x1])
        own = cv2.dilate(line.taken[1].astype(np.uint8), NEIGHBOURS) > 0     # the marks, and the gaps beside them
        as_stroke = for_stroke(standard, line.width, w)
        if not score(drawn, rgb[y0:y1, x0:x1], own, as_stroke, w).passes(as_stroke):
            refused["not reproduced"] += 1
            continue
        found.append(line)
        free[best] = False
        gone[y0:y1, x0:x1] |= np.isin(labels[y0:y1, x0:x1], ids[best]) | (line.taken[1] & ~thick[y0:y1, x0:x1])
        with_heads(line, rgb, under, values, beneath, gone, rules, standard, False)
    logger.info("dashed lines %d of %d short marks; rows refused %s", len(found), len(ids), dict(refused))
    return found, gone


def _dashed(row: List[int], labels: np.ndarray, ids: np.ndarray, middle: np.ndarray, heading: np.ndarray,
            size: np.ndarray, values: np.ndarray, beneath: np.ndarray, slack: float, rules: Lines, unit: float) -> Union[Line, str]:
    """The dashed stroke a row of marks makes, or why they make none: off a straight line, turned across it, uneven
    in step or length, or of different colours."""
    h, w = labels.shape
    centres = middle[row]
    along = centres[-1] - centres[0]
    reach = float(np.linalg.norm(along))
    along = along / max(1e-6, reach)
    across = np.array([-along[1], along[0]])
    aside = (centres - centres.mean(axis=0)) @ across
    if np.abs(aside - np.median(aside)).max() > slack:
        return "bent"
    steps = np.diff((centres - centres[0]) @ along)
    step = float(np.median(steps))
    if step <= 0 or np.abs(steps - step).max() > max(slack, 0.3 * step):
        return "uneven step"
    lengths = np.empty(len(row))
    for n, m in enumerate(row):                  # a mark's length along the row; a dash lying across it is no dash of it
        turned = abs(float(heading[m] @ along))
        long = size[m, 0] > 2 * size[m, 1] and size[m, 0] - size[m, 1] > 2 * slack     # less is a dot: no direction
        if long and turned < 0.9:
            return "turned"
        lengths[n] = size[m, 0] if long or turned >= 0.7 else float(np.sqrt(size[m, 0] * size[m, 1]))
    even, odd = float(np.median(lengths[0::2])), float(np.median(lengths[1::2]))
    two = max(even, odd) > 1.5 * min(even, odd)                         # dash-dot: long and short in turn
    for part, usual in ((lengths[0::2], even), (lengths[1::2], odd)) if two else ((lengths, float(np.median(lengths))),):
        if np.abs(part - usual).max() > max(2 * slack, 0.5 * usual):
            return "uneven length"
    first, second = (even, odd) if two else (float(np.median(lengths)),) * 2
    if min(step - (first + second) / 2, step) < 1:
        return "no gap"
    start = centres[0] - along * lengths[0] / 2
    end = centres[-1] + along * lengths[-1] / 2
    pad = int(np.ceil(rules.max_width * unit)) + 2
    x0, y0 = max(0, int(min(start[0], end[0])) - pad), max(0, int(min(start[1], end[1])) - pad)
    x1, y1 = min(w, int(max(start[0], end[0])) + pad + 1), min(h, int(max(start[1], end[1])) + pad + 1)
    mine = np.isin(labels[y0:y1, x0:x1], ids[row])
    crop, ground = values[y0:y1, x0:x1], beneath[y0:y1, x0:x1]
    # Each mark's colour is what its deepest pixel shows; marks of one line differ from the ground in one direction
    # (how far is a matter of where a thin mark falls on the pixels), and the line's colour is that of the deepest.
    marked = labels[y0:y1, x0:x1]
    depth = np.linalg.norm(crop - ground, axis=2)
    peaks = np.empty((len(row), 3))
    for n, m in enumerate(row):
        ys, xs = np.nonzero(marked == ids[m])
        top = int(np.argmax(depth[ys, xs]))
        peaks[n] = crop[ys[top], xs[top]] - ground[ys[top], xs[top]]
    reach_of = np.linalg.norm(peaks, axis=1)
    usual = np.median(peaks[reach_of >= np.median(reach_of)], axis=0)
    if ((peaks @ usual) / np.maximum(reach_of * np.linalg.norm(usual), 1e-6)).min() < 0.95:
        return "colours"
    off = depth[mine]
    colour = np.median(crop[mine][off >= np.median(off)], axis=0)
    band = cv2.dilate(mine.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))) > 0
    towards = colour - ground
    held = np.clip(((crop - ground) * towards).sum(axis=2) / np.maximum((towards * towards).sum(axis=2), 1.0), 0, 1)
    width = float(held[band].sum() / max(1.0, lengths.sum()))
    if not rules.min_width <= width <= rules.max_width * unit:
        return "width"
    gap = step - (first + second) / 2
    dash = (first, gap, second, gap) if two else (first, gap)
    lane = np.zeros(mine.shape, np.uint8)        # the stroke's own lane: its marks and the gaps between them
    cv2.line(lane, (int(round(start[0] - x0)), int(round(start[1] - y0))), (int(round(end[0] - x0)), int(round(end[1] - y0))),
             1, max(1, int(round(width)) + 2))
    return Line(np.array([start, end], np.float32), False, width, tuple(int(v) for v in colour.round()),
                ((x0, y0, x1, y1), (lane > 0) | band), [], dash)
