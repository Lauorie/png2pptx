"""The lines of a skeleton: its chains between knots, those that run straight on through a knot joined into one.

A skeleton is cut at every pixel where more than two of its branches meet, and each chain between two cuts would be
a line of its own: an axis as many lines as it has ticks, a connector two where another crosses it, most of them
too short to be lines at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple

import cv2
import numpy as np

NEIGHBOURS = np.ones((3, 3), np.uint8)
NEAR_KNOT = 3                        # pixels: how far from a knot a skeleton leans towards what joins it
End = Tuple[int, int]                # a chain and which of its ends: 0 its first point, -1 its last


@dataclass(frozen=True)
class Track:
    points: np.ndarray               # (n, 2) x, y: the pixels along it in order, a gap of a few where it passes a knot
    closed: bool
    parts: Tuple[np.ndarray, ...]    # the chains it is joined of, each as points; one alone: none


def walk(chain: np.ndarray) -> Tuple[np.ndarray, bool]:
    """The pixels of a one-pixel-wide chain (a mask) in order along it, and whether it closes on itself."""
    ys, xs = np.nonzero(chain)
    index = {(int(x), int(y)): i for i, (x, y) in enumerate(zip(xs, ys, strict=True))}
    degree = cv2.filter2D(chain.astype(np.uint8), -1, NEIGHBOURS, borderType=cv2.BORDER_CONSTANT)[ys, xs] - 1
    ends = np.nonzero(degree == 1)[0]
    at = int(ends[0]) if len(ends) else 0
    seen = np.zeros(len(xs), bool)
    order = []
    while True:
        seen[at] = True
        order.append(at)
        x, y = int(xs[at]), int(ys[at])
        ahead = [index.get((x + dx, y + dy)) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))]
        ahead = [i for i in ahead if i is not None and not seen[i]]
        if not ahead:
            break
        at = ahead[0]                       # straight neighbours first: a diagonal step skips no pixel
    points = np.stack([xs[order], ys[order]], axis=1).astype(np.float32)
    closed = not len(ends) and len(order) > 2 and float(np.abs(points[0] - points[-1]).max()) <= 1
    return points, closed


def _heading(points: np.ndarray, end: int, back: int) -> np.ndarray:
    """The way a chain runs out of its end, over its last back pixels."""
    k = min(len(points) - 1, back)
    step = points[-1] - points[-1 - k] if end else points[0] - points[k]
    return step / max(1e-6, float(np.linalg.norm(step)))


def tracks(chains: np.ndarray, stats: np.ndarray, knots: np.ndarray, through: float, back: int) -> List[Track]:
    """The chains (labelled, with their stats) as tracks: each alone, or joined end to end with the chain that leaves
    the knot it runs into (knots: labelled) within through degrees of straight on, headings taken over back pixels.
    Where several leave so, the straightest pair is joined first. A chain with a spur is no line and no part of
    one."""
    walked: Dict[int, np.ndarray] = {}
    out: List[Track] = []
    h, w = chains.shape
    for c in range(1, len(stats)):
        x0, y0 = stats[c, cv2.CC_STAT_LEFT], stats[c, cv2.CC_STAT_TOP]
        x1, y1 = x0 + stats[c, cv2.CC_STAT_WIDTH], y0 + stats[c, cv2.CC_STAT_HEIGHT]
        points, closed = walk(chains[y0:y1, x0:x1] == c)
        if len(points) < stats[c, cv2.CC_STAT_AREA]:
            continue
        if closed:
            out.append(Track(points + np.float32((x0, y0)), True, ()))
            continue
        walked[c] = points + np.float32((x0, y0))
    at_knot: Dict[int, List[Tuple[End, np.ndarray]]] = {}
    for c, points in walked.items():
        if len(points) < 2:
            continue
        for end in (0, -1):
            x, y = int(points[end][0]), int(points[end][1])
            near = knots[max(0, y - 2):min(h, y + 3), max(0, x - 2):min(w, x + 3)]
            if near.any():
                at_knot.setdefault(int(near[near > 0][0]), []).append(((c, end), _heading(points, end, back)))
    least = -float(np.cos(np.radians(through)))
    link: Dict[End, End] = {}
    for ends in at_knot.values():
        pairs = sorted((float(a @ b), i, j) for i, (_, a) in enumerate(ends) for j, (_, b) in enumerate(ends)
                       if i < j and ends[i][0][0] != ends[j][0][0])
        for turn, i, j in pairs:
            if turn > least:
                break
            if ends[i][0] in link or ends[j][0] in link:
                continue
            link[ends[i][0]], link[ends[j][0]] = ends[j][0], ends[i][0]
    done = set()
    for c in walked:
        if c in done:
            continue
        first, entered, seen = c, 0, {c}                 # back along the links from its first point to where the track begins
        while (first, entered) in link and link[(first, entered)][0] not in seen:
            first, came = link[(first, entered)]
            entered = 0 if came == -1 else -1
            seen.add(first)
        parts, at, enter = [], first, entered
        while True:
            done.add(at)
            parts.append(walked[at] if enter == 0 else walked[at][::-1])
            leave = (at, -1 if enter == 0 else 0)
            if leave not in link or link[leave][0] in done:
                break
            at, enter = link[leave]
        if len(parts) == 1:
            out.append(Track(parts[0], False, ()))
            continue
        # Next to a knot a skeleton leans towards the branch that joins it: the last pixels before a knot passed
        # are left out, and the track runs straight across.
        lean = [min(NEAR_KNOT, (len(part) - 1) // 3) for part in parts]
        whole = [part[(lean[n] if n else 0):len(part) - (lean[n] if n + 1 < len(parts) else 0)] for n, part in enumerate(parts)]
        out.append(Track(np.concatenate(whole), False, tuple(parts)))
    return out
