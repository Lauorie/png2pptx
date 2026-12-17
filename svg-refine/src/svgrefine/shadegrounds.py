"""Grounds shaded from one colour to another: a panel, a band filled with a gradient.

scene.grounds takes an area of one colour for a ground, and of a shaded area only the strip nearest one colour;
the rest of it, with every line and label on it, is then traced as one drawing. An area that follows one ramp of colours
(shading.ramps), where the model itself draws a gradient or wherever it is large and smooth, is a ground like the
flat ones: one shape filled with the gradient, running
on beneath what lies on it, which is told from the shading there and not from the paper.
"""
from __future__ import annotations

import logging
from typing import List, Optional, Tuple, Union

import cv2
import numpy as np
from scipy.ndimage import binary_fill_holes

from .config import Fidelity, Shading
from .fidelity import flat, view_scale
from .fonts import css_value
from .scene import Scene
from .shading import Ramp, lab_of, ramps
from .svgdoc import local

logger = logging.getLogger(__name__)

Tone = Union[Tuple[int, int, int], Ramp]


def gradient_footprints(scene: Scene, min_area: int) -> List[np.ndarray]:
    """Where the model itself fills an element with a gradient: its guess at a shaded area, to be checked against
    the pixels."""
    renderer = scene.renderer
    found = []
    for i in scene.overlays + scene.vectors:
        fill = (css_value(renderer.drawn[i], renderer.css, "fill") or "").strip()
        if not fill.startswith("url(#"):
            continue
        targets = renderer.root.xpath("//*[@id=$name]", name=fill[5:].split(")")[0].strip("'\""))
        if not targets or local(targets[0]) not in ("linearGradient", "radialGradient"):
            continue
        footprint = renderer.render([i])[:, :, 3] > 127
        if footprint.sum() >= min_area:
            found.append(footprint)
    return found


def shaded_grounds(rgb: np.ndarray, beneath: np.ndarray, raster: np.ndarray, hints: List[np.ndarray], distance: float,
                   min_area: int, standard: Fidelity, rules: Shading) -> Tuple[np.ndarray, List[Ramp], np.ndarray]:
    """The shaded grounds of rgb over beneath, labelled 1.. (0 elsewhere; holes filled), their ramps in rgb's pixels,
    and what lies beneath every pixel once they are drawn.

    A ground is proposed by the model (hints: where it fills something with a gradient; its outline is a guess, and
    things may lie on the ground) and taken when rules.min_share of the smooth pixels there follow one ramp; or by
    the pixels alone, min_area of smooth pixels in one piece with rules.ground_share of them on one ramp. Smooth
    pixels are those without detail further than distance from what lies beneath."""
    h, w = rgb.shape[:2]
    values = rgb.astype(np.float32)
    even = flat(rgb, standard, w) & raster
    off = np.linalg.norm(values - beneath.astype(np.float32), axis=2)
    smooth = even & (off > distance)
    reach = int(np.ceil(3 * standard.detail_sigma / view_scale(standard, w))) + 1
    slit = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1,) * 2)
    out = np.zeros((h, w), np.int32)
    under = beneath.copy()
    found: List[Ramp] = []

    def window_of(mask: np.ndarray) -> Tuple[slice, slice]:
        ys, xs = np.nonzero(mask)
        return (slice(max(0, ys.min() - 2 * reach), min(h, ys.max() + 1 + 2 * reach)),
                slice(max(0, xs.min() - 2 * reach), min(w, xs.max() + 1 + 2 * reach)))

    def ground(window: Tuple[slice, slice], own: np.ndarray, guess: Optional[np.ndarray], share: float) -> bool:
        free = out[window] == 0
        own = own & free
        if own.sum() < rules.min_area:
            return False
        fits = [r for _, r in ramps(rgb[window], own, rules, standard.delta_e, share)]
        gy, gx = np.mgrid[0:own.shape[0], 0:own.shape[1]]
        for ramp in fits:
            model = ramp.colours(gx, gy)
            solid = own.copy()
            if guess is not None:
                # As far as the model's outline goes, whatever follows the ramp; and between those (within their
                # frame) what has detail: the things lying on the ground. Flat areas of another colour are none of it.
                near = cv2.dilate(guess.astype(np.uint8), slit) > 0
                crop = rgb[window]
                follows = near & free & raster[window] & (np.linalg.norm(
                    lab_of(crop).reshape(crop.shape) - lab_of(model).reshape(crop.shape), axis=2) <= standard.delta_e)
                ys, xs = np.nonzero(follows & own)
                if not len(xs):
                    continue
                frame = np.zeros(own.shape, bool)
                frame[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True
                solid = follows | (guess & frame & ~even[window] & raster[window] & free)
            solid = binary_fill_holes(solid) & free
            # PowerPoint spreads a gradient out from a centre over the shape's own frame: a centre off the shape
            # it cannot show.
            if ramp.kind == "radial" and not solid[int(ramp.where[1]), int(ramp.where[0])]:
                continue
            # ... out to its soft edge: the pixels with detail that hold more of the shading than of what lies beneath
            nearer = ~even[window] & raster[window] & free & (np.linalg.norm(values[window] - model, axis=2) < off[window])
            for _ in range(reach):
                solid |= nearer & (cv2.dilate(solid.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
            found.append(ramp.moved(float(window[1].start), float(window[0].start)))
            out[window][solid] = len(found)
            under[window][solid] = model[solid].round().astype(under.dtype)
            return True
        return False

    hinted = 0
    for guess in sorted(hints, key=lambda g: -g.sum()):
        window = window_of(guess)
        near = cv2.dilate(guess[window].astype(np.uint8), slit) > 0
        hinted += ground(window, smooth[window] & near, guess[window], rules.min_share)
    count, pieces, stats, _ = cv2.connectedComponentsWithStats((smooth & (out == 0)).astype(np.uint8), connectivity=4)
    large = [c for c in range(1, count) if stats[c, cv2.CC_STAT_AREA] >= min_area]
    for c in sorted(large, key=lambda c: -stats[c, cv2.CC_STAT_AREA]):
        x0, y0, bw, bh = (int(v) for v in stats[c, :4])
        piece = np.zeros((h, w), bool)
        piece[y0:y0 + bh, x0:x0 + bw] = pieces[y0:y0 + bh, x0:x0 + bw] == c
        window = window_of(piece)
        ground(window, piece[window], None, rules.ground_share)
    logger.info("shaded grounds %d: %d of %d the model fills with a gradient, %d of %d large smooth areas", len(found),
                hinted, len(hints), len(found) - hinted, len(large))
    return out, found, under


def stacked(rgb: np.ndarray, shades: np.ndarray, found: List[Ramp], shaded_under: np.ndarray, fills: np.ndarray,
            colours: List[Tuple[int, int, int]], under: np.ndarray,
            distance: float) -> Tuple[np.ndarray, List[Tone], np.ndarray]:
    """Shaded grounds and the flat grounds found after them (scene.grounds over shaded_under) as one stack, labelled
    in the order they are drawn, with their tones and what lies beneath every pixel. A flat ground that covers
    most of what shows of a shaded one lies beneath it (flat grounds are filled across their holes, the shaded
    ground being one); every other flat ground on it lies on it."""
    follows = np.linalg.norm(rgb.astype(np.float32) - shaded_under.astype(np.float32), axis=2) <= distance
    order: List[Tuple[Tuple[int, int], Tone, np.ndarray]] = [((f, 0), colour, fills == f)
                                                             for f, colour in enumerate(colours, start=1)]
    under = under.copy()
    for s, ramp in enumerate(found, start=1):
        shows = (shades == s) & follows
        over = np.bincount(fills[shows], minlength=len(colours) + 1)
        below = int(over[1:].argmax()) + 1 if len(colours) and over[1:].max() > shows.sum() / 2 else 0
        mine = (shades == s) & (fills <= below)
        under[mine] = shaded_under[mine]
        order.append(((below, s), ramp, mine))
        for _, _, mask in order[:len(colours)]:
            mask &= ~mine
    out = np.zeros(fills.shape, np.int32)
    tones: List[Tone] = []
    for _, tone, mask in sorted(order, key=lambda entry: entry[0]):
        tones.append(tone)
        out[mask] = len(tones)
    return out, tones, under
