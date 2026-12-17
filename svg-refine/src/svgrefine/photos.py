"""The photographs in a figure: areas a segmenter asked for photographs returns, each kept as a picture of its own.

A photograph has no drawing to rebuild: traced, it comes out as blotches. It stays pixels, one picture per
photograph, never the slide or a large part of it.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import List, Optional

import numpy as np
from PIL import Image

from .config import Photos
from .regions import Picture

logger = logging.getLogger(__name__)


def photographs(pred_dir: Optional[Path], raster: np.ndarray, rules: Photos) -> np.ndarray:
    """The photographs found (masks in pred_dir, as a segmenter leaves them) labelled 1.., 0 elsewhere. One that
    nearly fills its box is the box: a photograph is set in a rectangle. One over rules.max_share of the canvas is
    left out, to be rebuilt like the rest: no slide is one picture."""
    out = np.zeros(raster.shape, np.int32)
    if pred_dir is None:
        return out
    found = json.loads((pred_dir / "predictions.json").read_text())["predictions"]
    count = 0
    for p in sorted(found, key=lambda p: -p["score"]):
        mask = (np.asarray(Image.open(pred_dir / Path(p["mask_path"]).name)) > 0) & raster
        area = int(mask.sum())
        if area < rules.min_area or area > rules.max_share * mask.size:
            continue
        ys, xs = np.nonzero(mask)
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        if area >= rules.min_fill * (x1 - x0) * (y1 - y0):
            mask = np.zeros_like(mask)
            mask[y0:y1, x0:x1] = raster[y0:y1, x0:x1]
        if (out[mask] > 0).mean() > 0.5:          # found twice
            continue
        count += 1
        out[mask & (out == 0)] = count
    logger.info("photographs %d of %d found", count, len(found))
    return out


def pictures_of(shots: np.ndarray, clean: np.ndarray, image: int) -> List[Picture]:
    """Each photograph as a picture of the clean plate's pixels (labels written over it are text on top)."""
    out = []
    for k in range(1, int(shots.max()) + 1):
        ys, xs = np.nonzero(shots == k)
        if not len(xs):
            continue
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        alpha = (shots[y0:y1, x0:x1] == k).astype(np.uint8) * 255
        out.append(Picture((x0, y0), np.dstack([clean[y0:y1, x0:x1], alpha]), image, []))
    return out
