"""Whether, and where, the original draws a version's stroke. The standard for a thin or dashed stroke is coarse
enough to blur it almost away, so a box moved onto paper of its fill's colour still reproduces it: its line is
looked for directly."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import cv2
import numpy as np
from skimage.color import rgb2lab

from .config import Shapes
from .shapefit import laid

Box = Tuple[int, int, int, int]


@dataclass(frozen=True)
class Lines:
    like: np.ndarray    # the original's pixels that draw a line of the stroke's colour
    drawn: np.ndarray   # the version's stroke, where it lies on paper of another colour


def lines(rgba: np.ndarray, original: np.ndarray, stroke: Tuple[int, int, int], width_px: float,
          delta_e: float) -> Lines:
    """The paper is the original's median over a few stroke widths, which leaves out any line; a pixel draws one
    when it departs from the paper by more than delta_e, and more towards the stroke's colour than across it (a
    faint anti-aliased dash lies between the two)."""
    lab = rgb2lab(np.uint8([[stroke]]))[0, 0].astype(np.float32)
    paper = rgb2lab(cv2.medianBlur(np.ascontiguousarray(original), 2 * int(np.ceil(width_px)) + 3)).astype(np.float32)
    towards = lab - paper
    span = np.linalg.norm(towards, axis=2)
    drawn = ((rgba[:, :, 3] >= 128) & (span > delta_e)
             & (np.linalg.norm(rgb2lab(rgba[:, :, :3]).astype(np.float32) - lab, axis=2) <= delta_e))
    departs = rgb2lab(original).astype(np.float32) - paper
    along = (departs * towards).sum(axis=2) / np.maximum(span, 1e-6)
    across = np.sqrt(np.maximum((departs ** 2).sum(axis=2) - along ** 2, 0.0))
    return Lines((along > delta_e) & (along > across), drawn)


def _grown(mask: np.ndarray, reach: int) -> np.ndarray:
    return cv2.dilate(mask.astype(np.uint8), np.ones((2 * reach + 1,) * 2, np.uint8)) > 0


def present(found: Lines, reach: int, bare: np.ndarray) -> float:
    """The share of the version's stroke with the original's line within reach, where it is bare: what kept
    elements above paint over (a connector running under the nodes it joins) is not drawn. Asked over all of it
    that is drawn, not only where it is judged: what elements above claim can be wide (a dropped box claims where
    the model put it), and a stroke misplaced under such a claim would go unasked. 1 with nothing to ask."""
    asked = found.drawn & bare
    return float(_grown(found.like, reach)[asked].mean()) if asked.any() else 1.0


def _box(mask: np.ndarray) -> Optional[Box]:
    ys, xs = np.nonzero(mask)
    return (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1) if len(ys) else None


def alignment(found: Lines, align_px: int, rules: Shapes) -> Optional[Tuple[Box, Box]]:
    """The box of the version's stroke, and the box that lays it on the original's line (moved, and each side
    alone, as far as the shape search reaches). The whole stroke is laid, painted over or not: its shape is what
    places it. A pixel lands within align_px only: a tolerance as wide as the dash gaps makes every busy area
    match, and the search grows the shape over it. Searched over the whole window, for the same reason as present
    asks over all of the stroke; a version laid on another element's line fails its standard, and one the search
    cannot place is dropped and rebuilt from the original."""
    have = _box(found.drawn)
    if have is None or not found.like.any():
        return None
    look = np.ones(found.drawn.shape, bool)
    want = laid(found.drawn[:, :, None].astype(np.float32), [found.like], look, have, align_px, rules)
    return (have, want) if want is not None else None
