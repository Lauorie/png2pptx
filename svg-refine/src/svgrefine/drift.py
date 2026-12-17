"""Layout drift: where the model laid a part of the figure out a little off (a column pushed down, a panel
shifted), every element there is off by about the same amount, often more than an element's own search
reaches. One dense displacement field between the model's rendering and the original gives each element the
offset of its surroundings, as one more candidate to judge."""
from __future__ import annotations

from typing import Optional, Tuple

import cv2
import numpy as np

from .config import Drift as DriftRules


def _grey(rgb: np.ndarray, size: Tuple[int, int], blur: float) -> np.ndarray:
    grey = cv2.cvtColor(cv2.resize(rgb, size, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
    return cv2.GaussianBlur(grey, (0, 0), blur) if blur > 0 else grey


class Drift:
    def __init__(self, model: np.ndarray, original: np.ndarray, rules: DriftRules):
        """model and original: RGB over the canvas."""
        h, w = original.shape[:2]
        self.f = min(1.0, rules.view_px / w)
        size = (max(8, round(w * self.f)), max(8, round(h * self.f)))
        flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        # From the model to the original: the model's pixel at p is drawn by the original at p + flow(p).
        self.flow = flow.calc(_grey(model, size, rules.blur_px), _grey(original, size, rules.blur_px), None) / self.f
        self.limit = rules.max_share * max(h, w)

    def at(self, cover: np.ndarray, window: Tuple[int, int, int, int]) -> Optional[Tuple[float, float]]:
        """The offset (canvas pixels) of the original's drawing of the pixels cover (over window) marks: the
        median over its outline, where a drawing can be followed."""
        outline = cover & ~(cv2.erode(cover.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
        ys, xs = np.nonzero(outline)
        if not len(xs):
            return None
        fh, fw = self.flow.shape[:2]
        fy = np.clip(((ys + window[1]) * self.f).astype(int), 0, fh - 1)
        fx = np.clip(((xs + window[0]) * self.f).astype(int), 0, fw - 1)
        d = np.median(self.flow[fy, fx], axis=0)
        if float(np.hypot(*d)) > self.limit:
            return None
        return float(d[0]), float(d[1])
