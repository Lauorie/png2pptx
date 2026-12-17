"""How faithfully a candidate reproduces the original: the single test every representation must pass.

Both images are seen at view size and blurred slightly. A pixel counts as reproduced when, in both directions,
the other image has within align_px of it (1) a colour within delta_e and (2) local detail, the spread of colour
around it, within a factor of detail_ratio. Edges drawn a pixel or two off pass; a photograph flattened into
patches, or a gradient cut into bands, fails on detail even where each patch has the right mean colour.

A candidate passes when it reproduces min_share of the pixels judged and leaves no connected area larger than
max_flaw_px unreproduced, so a small part lost in a large region (a face, a label) still fails it.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Optional, Tuple

import cv2
import numpy as np
from skimage.color import rgb2lab

from .config import Fidelity

OPEN = np.ones((3, 3), np.uint8)   # failures thinner than this are a stroke drawn slightly differently, not a flaw


@dataclass(frozen=True)
class Score:
    share: float     # judged pixels reproduced
    flaw: int        # largest connected area left unreproduced, view pixels
    p90: float       # 90th percentile of the colour distance (CIELAB)
    judged: int      # view pixels judged
    flawed: int = 0  # area of all the connected areas left unreproduced that are over the limit, view pixels

    def shared(self, standard: Fidelity) -> bool:
        """Enough reproduced: a share of an area no larger than one tolerated flaw says nothing."""
        return self.share >= standard.min_share or self.judged <= standard.max_flaw_px

    def passes(self, standard: Fidelity) -> bool:
        return self.shared(standard) and self.flaw <= standard.max_flaw_px

    def mendable(self, standard: Fidelity) -> bool:
        """Faithful but for flaws a patch over a small share of it mends: a large part with one small flaw is
        worth keeping, the flaw painted over, where the whole of it shown as pixels is not."""
        return self.shared(standard) and self.flawed <= standard.mend_share * self.judged

    def as_dict(self) -> dict:
        return {"share": round(self.share, 3), "flaw": self.flaw, "p90": round(self.p90, 1), "judged": self.judged}


def _window(mask: np.ndarray, margin: int) -> Optional[Tuple[slice, slice]]:
    ys, xs = np.nonzero(mask)
    if not len(ys):
        return None
    h, w = mask.shape
    return (slice(max(0, ys.min() - margin), min(h, ys.max() + 1 + margin)),
            slice(max(0, xs.min() - margin), min(w, xs.max() + 1 + margin)))


def _lab(rgb: np.ndarray, sigma: float) -> np.ndarray:
    smooth = cv2.GaussianBlur(rgb, (0, 0), sigma) if sigma > 0 else rgb
    return rgb2lab(smooth).astype(np.float32)


def _detail(lab: np.ndarray, standard: Fidelity) -> np.ndarray:
    mean = cv2.GaussianBlur(lab, (0, 0), standard.detail_sigma)
    var = cv2.GaussianBlur(lab * lab, (0, 0), standard.detail_sigma) - mean * mean
    return np.log(np.sqrt(np.maximum(var.sum(axis=2), 0)) + standard.detail_floor)[..., None]


def _nearest(a: np.ndarray, b: np.ndarray, radius: int) -> np.ndarray:
    """Per pixel of a: the smallest distance to a pixel of b within radius."""
    best = np.full(a.shape[:2], np.inf, np.float32)
    padded = np.pad(b, ((radius, radius), (radius, radius), (0, 0)), mode="edge")
    h, w = a.shape[:2]
    for dy in range(2 * radius + 1):
        for dx in range(2 * radius + 1):
            best = np.minimum(best, np.linalg.norm(a - padded[dy:dy + h, dx:dx + w], axis=2))
    return best


def _both(a: np.ndarray, b: np.ndarray, radius: int) -> np.ndarray:
    return np.maximum(_nearest(a, b, radius), _nearest(b, a, radius))


def judge(candidate: np.ndarray, reference: np.ndarray, standard: Fidelity) -> Tuple[np.ndarray, np.ndarray]:
    """Per pixel of two same-sized RGB images already at view size: reproduced or not, and the colour distance."""
    cand, ref = _lab(candidate, standard.blur_sigma), _lab(reference, standard.blur_sigma)
    colour = _both(cand, ref, standard.align_px)
    detail = _both(_detail(cand, standard), _detail(ref, standard), standard.align_px)
    return (colour <= standard.delta_e) & (detail <= np.log(standard.detail_ratio)), colour


def seam_delta_e(standard: Fidelity) -> float:
    """The colour step the detail test takes for an edge: on a step of d the local deviation is d/2, which shows
    once d/2 + floor exceeds ratio * floor."""
    return 2 * standard.detail_floor * (standard.detail_ratio - 1)


def apart(candidate: np.ndarray, reference: np.ndarray, standard: Fidelity) -> np.ndarray:
    """Per pixel of two same-sized RGB images already at view size: whether they differ by more than a step that
    would not show, were one to meet the other there."""
    cand, ref = _lab(candidate, standard.blur_sigma), _lab(reference, standard.blur_sigma)
    return _both(cand, ref, standard.align_px) > seam_delta_e(standard)


def flat(reference: np.ndarray, standard: Fidelity, canvas_width: int) -> np.ndarray:
    """Pixels of an RGB image (a crop of a canvas canvas_width pixels wide) that show no visible detail, as seen
    under the standard."""
    scale = view_scale(standard, canvas_width)
    lab = _lab(reference, standard.blur_sigma / scale)
    sigma = standard.detail_sigma / scale
    mean = cv2.GaussianBlur(lab, (0, 0), sigma)
    var = cv2.GaussianBlur(lab * lab, (0, 0), sigma) - mean * mean
    return np.sqrt(np.maximum(var.sum(axis=2), 0)) <= standard.detail_floor


def flaws(unreproduced: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Connected areas of unreproduced pixels that are more than a stroke wide: labels and areas (index 0 unused)."""
    opened = cv2.morphologyEx(unreproduced.astype(np.uint8), cv2.MORPH_OPEN, OPEN)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(opened, connectivity=8)
    return labels, stats[:, cv2.CC_STAT_AREA]


def view_scale(standard: Fidelity, canvas_width: int) -> float:
    return min(1.0, standard.view_width / canvas_width)


def for_text(standard: Fidelity, font_px: float, canvas_width: int) -> Fidelity:
    """The standard as it applies to text of this size (in canvas pixels)."""
    blur = standard.text_blur_em * font_px * view_scale(standard, canvas_width)
    return replace(standard, blur_sigma=max(standard.blur_sigma, blur), delta_e=standard.coarse_delta_e,
                   max_flaw_px=standard.text_max_flaw_px)


def for_stroke(standard: Fidelity, width_px: float, canvas_width: int) -> Fidelity:
    """The standard as it applies to a shape seen only through a stroke this wide (in canvas pixels)."""
    blur = standard.stroke_blur_width * width_px * view_scale(standard, canvas_width)
    return replace(standard, blur_sigma=max(standard.blur_sigma, blur), delta_e=standard.coarse_delta_e)


def for_dashes(standard: Fidelity, period_px: float, canvas_width: int) -> Fidelity:
    """The standard as it applies to a stroke dashed with this period (in canvas pixels)."""
    blur = standard.dash_blur_period * period_px * view_scale(standard, canvas_width)
    return replace(standard, blur_sigma=max(standard.blur_sigma, blur), delta_e=standard.coarse_delta_e)


def to_view(image: np.ndarray, scale: float) -> np.ndarray:
    if scale >= 1.0:
        return image
    size = (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale)))
    if image.dtype == bool:
        return cv2.resize(image.astype(np.float32), size, interpolation=cv2.INTER_AREA) >= 0.5
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


def score(candidate: np.ndarray, reference: np.ndarray, mask: np.ndarray, standard: Fidelity, canvas_width: int) -> Score:
    """Compare two RGB images (or same-sized crops of a canvas canvas_width pixels wide) over mask."""
    scale = view_scale(standard, canvas_width)
    margin = standard.align_px + 3 * np.ceil(max(standard.blur_sigma, standard.detail_sigma)) + 2
    window = _window(mask, int(margin / scale) + 1)
    if window is None:
        return Score(1.0, 0, 0.0, 0)
    cand, ref, m = (to_view(a[window], scale) for a in (candidate, reference, mask))
    if not m.any():
        return Score(1.0, 0, 0.0, 0)
    ok, colour = judge(cand, ref, standard)
    labels, areas = flaws(~ok & m)
    over = areas[1:][areas[1:] > standard.max_flaw_px]
    return Score(float(ok[m].mean()), int(areas[1:].max()) if len(areas) > 1 else 0, float(np.percentile(colour[m], 90)),
                 int(m.sum()), int(over.sum()))


def composite(rgba: np.ndarray, under: np.ndarray) -> np.ndarray:
    """rgba drawn over an RGB image of the same size."""
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    return (rgba[:, :, :3] * alpha + under * (1 - alpha)).round().astype(np.uint8)
