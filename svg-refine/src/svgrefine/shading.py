"""Areas shaded evenly, drawn as shapes filled with a gradient.

Traced in flat colours, a ball lit from one side or a colour bar comes out as bands with hard edges, as many as
there are colours allowed. Where an area follows one ramp of colours, along a direction or out from a centre, its
outline is filled with that ramp; what does not follow it (an outline, a highlight) is traced over it as it would
be over any ground.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np
from lxml import etree

from .config import Shading
from .fidelity import composite
from .trace import SVG, TRANSLATE, render_paths, vectorize

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Ramp:
    """Colours running along a direction (linear: where is its unit vector) or out from a centre (radial: where is
    the centre), from the distance low to high; tones are the colours at offsets between 0 and 1."""
    kind: str
    where: Tuple[float, float]
    low: float
    high: float
    offsets: Tuple[float, ...]
    tones: Tuple[Tuple[int, int, int], ...]

    def along(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        reach = (xs * self.where[0] + ys * self.where[1] if self.kind == "linear"
                 else np.hypot(xs - self.where[0], ys - self.where[1]))
        return np.clip((reach - self.low) / (self.high - self.low), 0, 1)

    def colours(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        along, tones = self.along(xs.astype(np.float64), ys.astype(np.float64)), np.array(self.tones, np.float64)
        return np.stack([np.interp(along, self.offsets, tones[:, c]) for c in range(3)], axis=-1).astype(np.float32)

    def moved(self, dx: float, dy: float) -> "Ramp":
        """The same ramp where every point has moved by (dx, dy)."""
        if self.kind == "radial":
            return Ramp(self.kind, (self.where[0] + dx, self.where[1] + dy), self.low, self.high, self.offsets, self.tones)
        shift = dx * self.where[0] + dy * self.where[1]
        return Ramp(self.kind, self.where, self.low + shift, self.high + shift, self.offsets, self.tones)

    def middle(self) -> Tuple[int, int, int]:
        return self.tones[len(self.tones) // 2]

    def element(self, name: str) -> etree._Element:
        """The SVG gradient, in the coordinates of the pixels' corners (a pixel's colour is that at its middle)."""
        if self.kind == "linear":
            (x1, y1), (x2, y2) = ((self.where[0] * d + 0.5, self.where[1] * d + 0.5) for d in (self.low, self.high))
            gradient = etree.Element(f"{{{SVG}}}linearGradient", id=name, gradientUnits="userSpaceOnUse",
                                     x1=f"{x1:.2f}", y1=f"{y1:.2f}", x2=f"{x2:.2f}", y2=f"{y2:.2f}")
        else:
            gradient = etree.Element(f"{{{SVG}}}radialGradient", id=name, gradientUnits="userSpaceOnUse",
                                     cx=f"{self.where[0] + 0.5:.2f}", cy=f"{self.where[1] + 0.5:.2f}", r=f"{self.high:.2f}")
        for offset, tone in zip(self.offsets, self.tones, strict=True):
            etree.SubElement(gradient, f"{{{SVG}}}stop", offset=f"{offset:.3f}").set("stop-color", "#%02X%02X%02X" % tone)
        return gradient


def lab_of(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(np.clip(rgb, 0, 255).reshape(1, -1, 3).astype(np.uint8), cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)


def _stops(lab: np.ndarray, along: np.ndarray, stops: int) -> Optional[Tuple[np.ndarray, np.ndarray]]:
    """The ramp the colours follow along a coordinate from 0 to 1: offsets and the median colour about each (an
    outline, a highlight are the fewer and do not move it). None where the coordinate is not covered."""
    bins = np.minimum((along * stops).astype(int), stops - 1)
    offsets, colours = [], []
    for b in range(stops):
        mine = bins == b
        if mine.sum() >= 4:
            offsets.append((b + 0.5) / stops)
            colours.append(np.median(lab[mine], axis=0))
    if len(offsets) < 3:
        return None
    return np.array([0.0] + offsets + [1.0]), np.array([colours[0]] + colours + [colours[-1]])


def ramps(rgb: np.ndarray, own: np.ndarray, rules: Shading, delta_e: float, min_share: float) -> List[Tuple[float, Ramp]]:
    """The ramps the pixels own of rgb follow, each with the share of them within delta_e of it (at least
    min_share), the most followed first. A ramp changes colour over the body of the area (its ends alone are an
    edge, a stain), and by degrees (two flat colours side by side are no shading)."""
    ys, xs = np.nonzero(own)
    points = np.stack([xs, ys], axis=1).astype(np.float64)
    lab = lab_of(rgb[own])
    # Along the page: the direction in which the colours change most, from planes fitted to them.
    planes, *_ = np.linalg.lstsq(np.column_stack([points, np.ones(len(points))]), lab.astype(np.float64), rcond=None)
    heading = np.linalg.svd(planes[:2].T)[2][0]
    ways = [("linear", (float(heading[0]), float(heading[1])), points @ heading)]
    # Out from a centre: the area's middle, or where it is lightest or darkest (a ball's highlight lies off its middle).
    light = np.full(own.shape, float(np.median(lab[:, 0])), np.float32)
    light[own] = lab[:, 0]
    smooth = cv2.GaussianBlur(light, (0, 0), max(1.0, 0.03 * max(own.shape)))
    smooth[~own] = np.nan
    centres = [points.mean(axis=0)] + [np.array(np.unravel_index(pick(smooth), own.shape)[::-1], np.float64)
                                      for pick in (np.nanargmax, np.nanargmin)]
    ways += [("radial", (float(c[0]), float(c[1])), np.linalg.norm(points - c, axis=1)) for c in centres]
    fits = []
    for kind, where, reach in ways:
        low, high = (0.0 if kind == "radial" else float(reach.min())), float(reach.max())
        if high - low < 2:
            continue
        along = (reach - low) / (high - low)
        found = _stops(lab, along, rules.stops)
        if found is None:
            continue
        offsets, colours = found
        model = np.stack([np.interp(along, offsets, colours[:, c]) for c in range(3)], axis=1)
        share = float((np.linalg.norm(lab - model, axis=1) <= delta_e).mean())
        body = np.stack([np.interp(np.quantile(along, (0.1, 0.9)), offsets, colours[:, c]) for c in range(3)], axis=1)
        span = float(np.linalg.norm(body[1] - body[0]))
        step = float(np.linalg.norm(np.diff(colours, axis=0), axis=1).max())
        if share < min_share or span < rules.min_range or step > rules.max_step * max(span, 1e-6):
            continue
        tones = cv2.cvtColor(np.clip(colours, 0, 255).reshape(1, -1, 3).astype(np.uint8), cv2.COLOR_LAB2RGB).reshape(-1, 3)
        fits.append((share, Ramp(kind, where, low, high, tuple(float(o) for o in offsets),
                                 tuple((int(t[0]), int(t[1]), int(t[2])) for t in tones))))
    return sorted(fits, key=lambda f: -f[0])


def filled_shapes(ramp: Ramp, solid: np.ndarray, name: str, speckle: int, min_area: int) -> List[etree._Element]:
    """The outlines of solid, each with the gradient that fills it with ramp (given in solid's pixels)."""
    h, w = solid.shape
    mask = np.zeros((h, w, 4), np.uint8)
    mask[solid] = (*ramp.middle(), 255)
    elements: List[etree._Element] = []
    # The tracer leaves slivers along a stepped edge beside the shape itself.
    outlines = [o for o in vectorize(mask, speckle, 1) if (render_paths([o], w, h)[:, :, 3] > 0).sum() >= min_area]
    for n, outline in enumerate(outlines):
        moved = TRANSLATE.fullmatch(outline.get("transform") or "translate(0,0)")
        gradient = ramp.moved(-float(moved.group(1)), -float(moved.group(2))).element(f"{name}_{n}")
        outline.set("fill", f"url(#{name}_{n})")
        elements += [gradient, outline]
    return elements


def shaded(crop: np.ndarray, beneath: np.ndarray, own: np.ndarray, inside: np.ndarray, key: int, rules: Shading,
           delta_e: float, speckle: int, rim_px: float, mix_distance: float,
           under_tolerance: int) -> Optional[Tuple[List[etree._Element], np.ndarray, np.ndarray]]:
    """The gradients and the outlines filled with them that draw the shading of the region own of crop, crop's
    ground beneath with them drawn on it, and where that leaves nothing to draw over them; None where the region
    follows no ramp."""
    if own.sum() < rules.min_area:
        return None
    # The ramp is read off the region's inside: its rim is mixed with what lies around it.
    core = cv2.erode(own.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    for share, ramp in ramps(crop, core if core.sum() >= own.sum() / 2 else own, rules, delta_e, rules.min_share):
        drawn = _drawn(ramp, crop, beneath, inside, key, rules, delta_e, speckle, rim_px, mix_distance, under_tolerance)
        if drawn is not None:
            logger.debug("region %d shaded %s, %.2f of it on the ramp", key, ramp.kind, share)
            return drawn
    return None


def _drawn(ramp: Ramp, crop: np.ndarray, beneath: np.ndarray, inside: np.ndarray, key: int, rules: Shading,
           delta_e: float, speckle: int, rim_px: float, mix_distance: float,
           under_tolerance: int) -> Optional[Tuple[List[etree._Element], np.ndarray, np.ndarray]]:
    # The shape filled is where the region follows its shading, with the half of its anti-aliased edge that holds
    # more of the shading than of the ground; an outline about it, a highlight on it are left to be traced.
    shape = inside.shape
    iy, ix = np.nonzero(inside)
    there = crop[inside].astype(np.float32)
    model = ramp.colours(ix, iy)
    follows = np.linalg.norm(lab_of(there) - lab_of(model), axis=1) <= delta_e
    ground = beneath[inside].astype(np.float32)
    span = model - ground
    t = np.clip(((there - ground) * span).sum(axis=1) / np.maximum((span * span).sum(axis=1), 1e-6), 0, 1)
    mixed = np.linalg.norm(there - (ground + t[:, None] * span), axis=1) <= mix_distance
    filled = np.zeros(shape, np.uint8)
    filled[iy, ix] = follows | (mixed & (t >= 0.5))
    filled = cv2.morphologyEx(filled, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    # Where the ground shows through (a line lifted off the region and drawn by itself) the shape stays open.
    shows = np.zeros(shape, bool)
    shows[iy, ix] = np.abs(there - ground).max(axis=1) <= under_tolerance
    filled[shows] = 0
    # A shape is filled with the gradient as a region is: no smaller than one (specks along an outline that happen
    # to take the shading's colour are the outline's).
    count, pieces, stats, _ = cv2.connectedComponentsWithStats(filled, connectivity=8)
    large = [c for c in range(1, count) if stats[c, cv2.CC_STAT_AREA] >= rules.min_area]
    filled = np.isin(pieces, large).astype(np.uint8)
    # PowerPoint spreads a gradient out from a centre over the shape's own frame: a centre off the shape it
    # cannot show.
    if ramp.kind == "radial" and not filled[int(ramp.where[1]), int(ramp.where[0])]:
        return None
    elements = filled_shapes(ramp, filled > 0, f"shade{key}", speckle, rules.min_area)
    if not elements:
        return None
    # What is left of the shape's anti-aliased edge the shape drawn renders again: nothing to trace over it.
    size = 2 * int(np.ceil(rim_px)) + 1
    edge = cv2.dilate(filled, np.ones((size, size), np.uint8)) > cv2.erode(filled, np.ones((size, size), np.uint8))
    rim = np.zeros(shape, bool)
    rim[iy, ix] = mixed
    rim &= edge
    h, w = shape
    return elements, composite(render_paths(elements, w, h), beneath), rim
