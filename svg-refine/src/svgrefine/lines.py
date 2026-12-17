"""Straight thin lines of the original (connectors, the outline of a box) as stroked paths.

Traced as flat-colour areas, a line a pixel wide comes out as a ragged band of the greys its anti-aliasing mixed.
A line is a centre line, a width and a colour: found here along the skeleton of what is drawn thin, kept when
drawn so it reproduces the original, and taken out of what is left to trace.
"""
from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Union

import cv2
import numpy as np
from lxml import etree
from skimage.morphology import skeletonize

from .config import Fidelity, Lines
from .fidelity import composite, for_stroke, score
from .trace import SVG, render_paths
from .tracks import tracks

logger = logging.getLogger(__name__)

NEIGHBOURS = np.ones((3, 3), np.uint8)


@dataclass
class Line:
    points: np.ndarray               # (n, 2) x, y in canvas pixels, pixel centres
    closed: bool
    width: float
    colour: Tuple[int, int, int]
    taken: Tuple[Tuple[int, int, int, int], np.ndarray]   # window and mask of the pixels it stands for
    heads: List[Tuple[np.ndarray, Tuple[int, int, int]]] = field(default_factory=list)   # arrowheads at its ends: a triangle (3, 2) and its colour

    dash: Tuple[float, ...] = ()                            # the lengths of its dashes and gaps in turn; none: solid

    def path(self, origin: Tuple[float, float] = (0.0, 0.0)) -> etree._Element:
        ox, oy = origin
        d = "M" + " L".join(f"{x + 0.5 - ox:.2f},{y + 0.5 - oy:.2f}" for x, y in self.points) + (" Z" if self.closed else "")
        look = {"d": d, "fill": "none", "stroke": "#%02X%02X%02X" % self.colour, "stroke-width": f"{self.width:.2f}",
                "stroke-linecap": "butt", "stroke-linejoin": "miter"}
        if self.dash:
            look["stroke-dasharray"] = " ".join(f"{v:.2f}" for v in self.dash)
        return etree.Element(f"{{{SVG}}}path", look)

    def paths(self, origin: Tuple[float, float] = (0.0, 0.0)) -> List[etree._Element]:
        ox, oy = origin
        return [self.path(origin)] + [etree.Element(f"{{{SVG}}}path", {
            "d": "M" + " L".join(f"{x + 0.5 - ox:.2f},{y + 0.5 - oy:.2f}" for x, y in head) + " Z",
            "fill": "#%02X%02X%02X" % tone}) for head, tone in self.heads]


def _head(values: np.ndarray, beneath: np.ndarray, end: np.ndarray, back: np.ndarray, width: float,
          colour: np.ndarray, reach: int, start: float) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """The arrowhead at the end of a line that runs from back to end: where, going on no further than start past
    the end, the ink of the line's colour widens to twice the line and then, within reach, narrows to a point. Its
    triangle, and the pixels (ys, xs) it stands for. What widens without narrowing (the outline of the box the
    line runs into) is none."""
    h, w = values.shape[:2]
    along = (end - back) / max(1e-6, float(np.linalg.norm(end - back)))
    across = np.array([-along[1], along[0]])
    steps = np.arange(-reach, reach + 1)
    xs = np.rint(end[0] + steps[:, None] * along[0] + steps[None, :] * across[0]).astype(int)
    ys = np.rint(end[1] + steps[:, None] * along[1] + steps[None, :] * across[1]).astype(int)
    inside = (xs >= 0) & (xs < w) & (ys >= 0) & (ys < h)
    xs, ys = np.clip(xs, 0, w - 1), np.clip(ys, 0, h - 1)
    ground = beneath[ys, xs]
    towards = colour - ground
    held = ((values[ys, xs] - ground) * towards).sum(axis=2) / np.maximum((towards * towards).sum(axis=2), 1.0)
    held = np.clip(held, 0, 1) * inside
    on = held >= 0.15                             # a soft edge holds part of a pixel's ink: counted as that part
    spans = np.zeros((len(steps), 2), int)        # per step along: the run of ink through the axis
    wide = np.zeros(len(steps))
    for i in range(len(steps)):
        if not on[i, reach]:
            continue
        low = high = reach
        while low > 0 and on[i, low - 1]:
            low -= 1
        while high < 2 * reach and on[i, high + 1]:
            high += 1
        if low == 0 or high == 2 * reach:          # runs out of sight: something lying across the line
            continue
        spans[i], wide[i] = (low, high), held[i, low:high + 1].sum()
    broad = wide >= max(2 * width, width + 2)
    if not broad.any():
        return None
    base = int(np.argmin(np.where(broad, np.abs(steps), np.inf)))      # the broad step nearest the end
    if abs(steps[base]) > start:                                       # something else further along the line
        return None
    while base > 0 and wide[base - 1] >= width + 1.5:                  # back to where the line starts to widen
        base -= 1
    last = base
    while last + 1 < len(steps) and wide[last + 1] >= 0.5:             # as far as the ink goes on along the line
        last += 1
    top = base + int(np.argmax(wide[base:min(last, base + reach // 2) + 1]))   # a barbed head is broadest a little in
    tip = top
    while tip < last and wide[tip + 1] <= min(wide[tip] + 1, wide[top]):        # narrowing, a pixel's jitter aside
        tip += 1
    # A head ends in a point: the ink does not widen again past it (a line crossing, the line going on), nor run
    # out of the window. And it narrows as a triangle does, evenly from its broadest to its point: a dot stays
    # broad and then ends, a dot or a crossing the line runs through is narrow at once and stays so.
    if tip < last or last + 1 >= len(steps) or tip - base < 2 or wide[tip] > max(width + 1, 0.5 * wide[top]):
        return None
    fall = top
    while fall < tip and wide[fall + 1] > width + 1:
        fall += 1
    if fall - top < 2 * (top - base):               # broadens as slowly as it narrows: a dot, a diamond
        return None
    for share in (0.25, 0.5, 0.75):
        if abs(float(np.interp(top + share * (tip + 1 - top), np.arange(len(wide)), wide)) / wide[top] - (1 - share)) > 0.15:
            return None
    middle = spans[top].mean() - reach
    if abs(middle) > max(1.0, 0.2 * wide[top]):       # a head lies evenly about its line; the corner of a frame, to one side
        return None
    # ... and is all the ink there is beside the line there: what holds much more than the runs through the line
    # do (a dot the line passes at its rim, a shape it touches) is something else.
    _, parts = cv2.connectedComponents(on[base:tip + 1].astype(np.uint8), connectivity=8)
    whole = parts == parts[top - base, int(round(float(spans[top].mean())))]
    if held[base:tip + 1][whole].sum() > 1.3 * wide[base:tip + 1].sum():
        return None

    logger.debug("head at %s: widths %s from step %d, broadest at %d, point at %d", np.round(end, 1).tolist(),
                 np.round(wide[base:tip + 2], 1).tolist(), steps[base], steps[top], steps[tip])

    def at(step: float, offset: float) -> np.ndarray:
        return end + step * along + offset * across

    # Steps are pixel centres: the head runs from half a pixel before its first to half a pixel past its last.
    triangle = np.array([at(steps[base] - 0.5, middle - wide[top] / 2), at(steps[base] - 0.5, middle + wide[top] / 2),
                         at(steps[tip] + 0.5, spans[tip].mean() - reach)])
    rows = np.concatenate([np.full(spans[i, 1] - spans[i, 0] + 1, i) for i in range(base, tip + 1)])
    cols = np.concatenate([np.arange(spans[i, 0], spans[i, 1] + 1) for i in range(base, tip + 1)])
    return triangle, ys[rows, cols], xs[rows, cols]


def _squared(corners: np.ndarray, closed: bool, ink: np.ndarray, slack: float, shortest: float, rim: int) -> np.ndarray:
    """Corners (x, y; pixels of the skeleton) with each run that lies along the page or up it, slack aside, set
    level where its ink (how much of the line each pixel holds) lies across it, its ends' rim aside. A skeleton
    runs a pixel off at one end of a line two pixels wide, and the line drawn through its ends slants."""
    out = corners.astype(np.float32)
    ys, xs = np.nonzero(ink > 0)
    at, held = (xs, ys), ink[ys, xs]
    count = len(corners)
    for a in range(count if closed else count - 1):
        b = (a + 1) % count
        run = corners[b].astype(np.float32) - corners[a]
        for across in (0, 1):
            along = 1 - across
            if abs(run[across]) > slack or abs(run[along]) < shortest:
                continue
            low, high = sorted((float(corners[a][along]), float(corners[b][along])))
            middle = (corners[a][across] + corners[b][across]) / 2
            own = (at[along] >= low + rim) & (at[along] <= high - rim) & (np.abs(at[across] - middle) <= rim)
            if held[own].sum() > 0:
                out[a, across] = out[b, across] = float((held[own] * at[across][own]).sum() / held[own].sum())
    return out


def _to_knots(points: np.ndarray, closed: bool, knots: np.ndarray, middles: np.ndarray) -> np.ndarray:
    """An open line's points with each end that stops at a knot of the skeleton (where lines meet: the knot is cut
    out of every line that runs into it) drawn on, straight, as far as the knot's middle lies along it. Lines that
    meet are drawn meeting, an axis is not broken at each of its ticks."""
    out = points.copy()
    if closed:
        return out
    h, w = knots.shape
    for at, before in ((-1, -2), (0, 1)):
        end, back = points[at], points[before]
        along = (end - back) / max(1e-6, float(np.linalg.norm(end - back)))
        x, y = int(round(float(end[0]))), int(round(float(end[1])))
        near = knots[max(0, y - 2):min(h, y + 3), max(0, x - 2):min(w, x + 3)]
        if not near.any():
            continue
        further = float((middles[int(near[near > 0][0])] - end) @ along)
        if further > 0:
            out[at] = end + further * along
    return out


def with_heads(line: Line, rgb: np.ndarray, under: np.ndarray, values: np.ndarray, beneath: np.ndarray, taken: np.ndarray,
               rules: Lines, standard: Fidelity, joined: bool) -> None:
    """Give an open line the arrowheads found past its ends, each kept when the line drawn with it shows what the
    original does there, and mark in taken the pixels the heads stand for (values, beneath: rgb and under as
    floats). A joined line is drawn on to where its head begins: the head is cut off the thin lines with a rim
    around it, and the line would stop short of it."""
    h, w = rgb.shape[:2]
    if line.closed:
        return
    as_stroke = for_stroke(standard, line.width, w)
    colour = np.array(line.colour, np.float32)
    widest = rules.max_width * max(1.0, w / standard.view_width)
    # A thin line may bear a head many times its width: what a head may measure goes by the widest line there is.
    reach = int(np.ceil(rules.head_size * max(line.width, widest)))
    # The head of a solid line begins where the line ends, the rim it was cut off with aside; that of a dashed
    # one, no further on than its dashes stand apart.
    start = widest + 3 + (max(line.dash[1::2]) if line.dash else 0.0)
    for at, before in ((-1, -2), (0, 1)):
        end, back = line.points[at].copy(), line.points[before].copy()
        head = _head(values, beneath, end, back, line.width, colour, reach, start)
        if head is None:
            continue
        triangle, hy, hx = head
        hx0, hy0, hx1, hy1 = max(0, hx.min() - 4), max(0, hy.min() - 4), min(w, hx.max() + 5), min(h, hy.max() + 5)
        # A head may be drawn in another colour than its line (a black head on a coloured pipe): its own.
        inked = values[hy, hx]
        off = np.linalg.norm(inked - beneath[hy, hx], axis=1)
        tone = tuple(int(v) for v in np.median(inked[off >= np.median(off)], axis=0).round())
        shape = Line(line.points, False, line.width, line.colour, line.taken, [(triangle, tone)], line.dash)
        shown = composite(render_paths(shape.paths((hx0, hy0)), hx1 - hx0, hy1 - hy0), under[hy0:hy1, hx0:hx1])
        own = np.zeros((hy1 - hy0, hx1 - hx0), bool)
        own[hy - hy0, hx - hx0] = True
        if not score(shown, rgb[hy0:hy1, hx0:hx1], own, as_stroke, w).passes(as_stroke):    # seen as its line is
            continue
        line.heads.append((triangle, tone))
        taken[hy0:hy1, hx0:hx1] |= cv2.dilate(own.astype(np.uint8), NEIGHBOURS) > 0
        along = (end - back) / max(1e-6, float(np.linalg.norm(end - back)))
        gap = float(((triangle[0] + triangle[1]) / 2 - end) @ along)
        if joined and gap > 0:
            lane = np.zeros((h, w), np.uint8)
            cv2.line(lane, tuple(int(v) for v in np.rint(end)), tuple(int(v) for v in np.rint(end + (gap + 1) * along)), 1,
                     max(1, int(round(line.width))))
            taken |= lane > 0
            line.points[at] = end + (gap + 1) * along


@dataclass(frozen=True)
class _Plate:
    """What the lines are read off: the original over its ground, its thin ink and the skeleton's chains and knots."""
    rgb: np.ndarray
    under: np.ndarray
    values: np.ndarray               # rgb and under as floats
    beneath: np.ndarray
    thin: np.ndarray
    thick: np.ndarray
    chains: np.ndarray               # labelled
    knots: np.ndarray                # labelled
    knot_middles: np.ndarray
    unit: float                      # canvas pixels per view pixel
    reach: int                       # how far from its skeleton a line's ink may lie


def _stroke(track: np.ndarray, closed: bool, plate: _Plate, rules: Lines, standard: Fidelity) -> Union[Line, str]:
    """The stroke that draws a track of the skeleton (its pixels in order), or why it is none: short, bent (a run of
    it shorter than a line's straight run: a curve), of no line's width, or not reproduced by the stroke."""
    h, w = plate.rgb.shape[:2]
    unit, reach = plate.unit, plate.reach
    if len(track) < rules.min_length * unit:
        return "short"
    low, high = track.min(axis=0).astype(int), track.max(axis=0).astype(int)
    x0, y0 = max(0, low[0] - reach), max(0, low[1] - reach)
    x1, y1 = min(w, high[0] + 1 + reach), min(h, high[1] + 1 + reach)
    points = track - np.float32((x0, y0))
    trail = np.zeros((y1 - y0, x1 - x0), np.uint8)     # its pixels, and where it passes a knot the way across
    cv2.polylines(trail, [points.astype(np.int32).reshape(-1, 1, 2)], closed, 1)
    chain = trail > 0
    corners = cv2.approxPolyDP(points.reshape(-1, 1, 2), rules.tolerance * unit, closed).reshape(-1, 2)
    ring = np.vstack([corners, corners[:1]]) if closed else corners
    runs = np.linalg.norm(np.diff(ring, axis=0), axis=1)
    if len(runs) < 1 or runs.sum() < rules.min_length * unit:
        return "short"
    if runs.min() < rules.min_segment * unit:
        return "bent"
    # A curve long and gentle enough is followed by straight runs within tolerance: it turns the same way by a
    # little at every corner, as a line drawn with corners does not.
    ways = np.diff(ring, axis=0)
    ways = np.vstack([ways, ways[:1]]) if closed else ways
    turns = np.degrees(np.arctan2(ways[:-1, 0] * ways[1:, 1] - ways[:-1, 1] * ways[1:, 0], (ways[:-1] * ways[1:]).sum(axis=1)))
    gentle = (np.abs(turns) < rules.curve_turn) & (np.abs(turns) > 1e-3)
    if (gentle[:-1] & gentle[1:] & (np.sign(turns[:-1]) == np.sign(turns[1:]))).any():
        return "bent"
    # Its colour is what it shows furthest from the ground, across it as well as along: of a line that lies
    # over two rows of pixels, one may hold half of it, and the skeleton runs in either. Its width, the ink it
    # holds per unit length (a pixel half-way to the colour holds half a pixel of it).
    crop, ground = plate.values[y0:y1, x0:x1], plate.beneath[y0:y1, x0:x1]
    depth = np.linalg.norm(crop - ground, axis=2)
    core = (cv2.dilate(chain.astype(np.uint8), NEIGHBOURS) > 0) & (depth >= cv2.dilate(depth, NEIGHBOURS) - 1e-3)
    core &= plate.thin[y0:y1, x0:x1]
    if not core.any():
        core = chain
    off = depth[core]
    colour = np.median(crop[core][off >= np.median(off)], axis=0)
    band = cv2.dilate(chain.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1,) * 2)) > 0
    band &= ~(cv2.dilate(plate.thick[y0:y1, x0:x1], NEIGHBOURS) > 0)
    others = (plate.chains[y0:y1, x0:x1] > 0) & ~(cv2.dilate(chain.astype(np.uint8), NEIGHBOURS) > 0)
    if others.any():                                   # a line running beside it has its own ink
        band &= cv2.distanceTransform((~chain).astype(np.uint8), cv2.DIST_L2, 3) <= cv2.distanceTransform(
            (~others).astype(np.uint8), cv2.DIST_L2, 3)
    towards = colour - ground
    span = np.maximum((towards * towards).sum(axis=2), 1.0)
    held = np.clip(((crop - ground) * towards).sum(axis=2) / span, 0, 1)
    width = float(held[band].sum() / max(1.0, float(runs.sum())))     # by its length, not its pixels: a slanting line has fewer
    if not rules.min_width <= width <= rules.max_width * unit:
        return "width"
    level = _squared(corners, closed, held * band, rules.tolerance * unit, rules.min_segment * unit, reach)
    level = _to_knots(level, closed, plate.knots[y0:y1, x0:x1], plate.knot_middles - (x0, y0))
    line = Line(level + np.float32((x0, y0)), closed, width, tuple(int(v) for v in colour.round()),
                ((x0, y0, x1, y1), band & (held > 0)))
    drawn = composite(render_paths([line.path((x0, y0))], x1 - x0, y1 - y0), plate.under[y0:y1, x0:x1])
    own = cv2.dilate(chain.astype(np.uint8), NEIGHBOURS) > 0
    as_stroke = for_stroke(standard, width, w)
    if not score(drawn, plate.rgb[y0:y1, x0:x1], own, as_stroke, w).passes(as_stroke):
        return "not reproduced"
    return line


def straight_lines(rgb: np.ndarray, under: np.ndarray, raster: np.ndarray, content_distance: float, rules: Lines,
                   standard: Fidelity) -> Tuple[List[Line], np.ndarray]:
    """The straight thin lines drawn in rgb over under, and the pixels they stand for. A line that runs on through
    where others meet it is one line; where the whole makes none, each stretch of it between two meetings may."""
    h, w = rgb.shape[:2]
    unit = max(1.0, w / standard.view_width)
    widest = int(np.ceil(rules.max_width * unit))
    values, beneath = rgb.astype(np.float32), under.astype(np.float32)
    ink = (np.linalg.norm(values - beneath, axis=2) > content_distance) & raster
    body = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * widest + 1,) * 2)
    thick = cv2.morphologyEx(ink.astype(np.uint8), cv2.MORPH_OPEN, body)
    thin = ink & ~(cv2.dilate(thick, NEIGHBOURS) > 0)
    skeleton = skeletonize(thin)
    degree = cv2.filter2D(skeleton.astype(np.uint8), -1, NEIGHBOURS, borderType=cv2.BORDER_CONSTANT) - 1
    nodes = cv2.dilate((skeleton & (degree > 2)).astype(np.uint8), NEIGHBOURS) > 0
    count, chains, stats, _ = cv2.connectedComponentsWithStats((skeleton & ~nodes).astype(np.uint8), connectivity=8)
    _, knots, _, knot_middles = cv2.connectedComponentsWithStats(nodes.astype(np.uint8), connectivity=8)
    plate = _Plate(rgb, under, values, beneath, thin, thick, chains, knots, knot_middles, unit, widest + 2)
    found: List[Line] = []
    refused: Counter = Counter()
    joined = 0
    taken = np.zeros((h, w), bool)
    for track in tracks(chains, stats, knots, rules.through, int(np.ceil(rules.min_segment * unit))):
        whole = _stroke(track.points, track.closed, plate, rules, standard)
        lines = [whole] if isinstance(whole, Line) else [
            line for line in (_stroke(part, False, plate, rules, standard) for part in track.parts) if isinstance(line, Line)]
        if isinstance(whole, str) and whole != "short" and not lines:
            refused[whole] += 1
        joined += isinstance(whole, Line) and len(track.parts) > 1
        for line in lines:
            x0, y0, x1, y1 = line.taken[0]
            found.append(line)
            taken[y0:y1, x0:x1] |= line.taken[1]
            with_heads(line, rgb, under, values, beneath, taken, rules, standard, True)
    logger.info("straight lines %d of %d thin chains (%d run through a meeting), arrowheads %d; long enough but refused %s",
                len(found), count - 1, joined, sum(len(f.heads) for f in found), dict(refused))
    return found, taken
