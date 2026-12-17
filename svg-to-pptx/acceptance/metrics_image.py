"""Structural similarity of two renderings, with a per-tile minimum and a difference heat map."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw
from skimage.filters import gaussian, sobel
from skimage.metrics import structural_similarity
from skimage.morphology import dilation, disk

from .thresholds import Thresholds


@dataclass(frozen=True)
class SsimReport:
    """How alike a candidate picture is to its reference."""

    score: float                     # mean SSIM over the picture
    tile_min: float                  # lowest mean SSIM of any tile of the grid
    worst_tile: Tuple[int, int]      # (column, row) of that tile
    edge_recall: float               # share of the reference's edges that the candidate has nearby (1.0 if none)
    edge_precision: float            # share of the candidate's edges that the reference has nearby (1.0 if none)
    heatmap: Optional[Path]


EDGE_LEVEL = 0.08   # Sobel magnitude (0-1 scale) that counts as an edge
EDGE_REACH = 4      # pixels, at the comparison size, within which an edge counts as present


def _edge_overlap(a: np.ndarray, b: np.ndarray) -> Tuple[float, float]:
    """How much of each picture's edges the other one has within ``EDGE_REACH`` pixels.

    SSIM barely drops when thin line art disappears from a mostly blank area, because the
    blank pixels still agree; edges are what line art is made of, so they are compared directly.
    """
    first, second = sobel(a / 255.0) > EDGE_LEVEL, sobel(b / 255.0) > EDGE_LEVEL
    reach = disk(EDGE_REACH)
    recall = (first & dilation(second, reach)).sum() / first.sum() if first.any() else 1.0
    precision = (second & dilation(first, reach)).sum() / second.sum() if second.any() else 1.0
    return float(recall), float(precision)


def _grey(path: Path, size: Optional[Tuple[int, int]], long_edge: int) -> Image.Image:
    """Load a picture flattened on white, in grey, at the comparison size."""
    image = Image.open(path).convert("RGBA")
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.split()[3])
    if size is None:
        scale = long_edge / max(flat.size)
        size = (max(1, round(flat.width * scale)), max(1, round(flat.height * scale)))
    return flat.convert("L").resize(size, Image.LANCZOS)


def ssim_report(reference: Path, candidate: Path, thresholds: Thresholds, heatmap: Optional[Path] = None) -> SsimReport:
    """Compare two pictures the way ``thresholds.ssim`` prescribes.

    Both are flattened on white, converted to grey and scaled so the reference's
    longer edge is ``long_edge_px``; the candidate is scaled to the same size.
    """
    ssim = thresholds.ssim
    first = _grey(reference, None, ssim.long_edge_px)
    second = _grey(candidate, first.size, ssim.long_edge_px)
    a, b = np.asarray(first, dtype=np.float64), np.asarray(second, dtype=np.float64)
    score, local = structural_similarity(a, b, gaussian_weights=True, sigma=1.5, use_sample_covariance=False,
                                         data_range=255, full=True)
    grid = ssim.tile_grid
    rows = np.array_split(np.arange(local.shape[0]), grid)
    columns = np.array_split(np.arange(local.shape[1]), grid)
    tile_min, worst = 1.0, (0, 0)
    for row_index, row in enumerate(rows):
        for column_index, column in enumerate(columns):
            if not len(row) or not len(column):
                continue
            value = float(local[np.ix_(row, column)].mean())
            if value < tile_min:
                tile_min, worst = value, (column_index, row_index)
    if heatmap is not None:
        _write_heatmap(first, local, rows[worst[1]], columns[worst[0]], heatmap)
    recall, precision = _edge_overlap(a, b)
    return SsimReport(score=float(score), tile_min=tile_min, worst_tile=worst, edge_recall=recall,
                      edge_precision=precision, heatmap=heatmap)


HEAT_SMOOTHING = 6.0   # pixels: differences narrower than this (anti-aliasing, hinting) fade out
HEAT_FLOOR = 0.25      # smoothed dissimilarity below this is not tinted


def _write_heatmap(reference: Image.Image, local: np.ndarray, row: np.ndarray, column: np.ndarray, target: Path) -> None:
    """The reference with areas that differ over a region tinted red and the worst tile outlined.

    The raw SSIM map lights up along every edge when two renderers anti-alias differently, so it is
    smoothed first: only differences that persist over an area stay visible.
    """
    difference = gaussian(np.clip(1.0 - local, 0.0, 1.0), sigma=HEAT_SMOOTHING)
    strength = np.clip((difference - HEAT_FLOOR) / (1.0 - HEAT_FLOOR), 0.0, 1.0)
    base = np.asarray(reference.convert("RGB"), dtype=np.float64)
    tint = np.zeros_like(base)
    tint[..., 0] = 255.0
    alpha = (strength ** 0.5)[..., None] * 0.85
    mixed = Image.fromarray((base * (1 - alpha) + tint * alpha).astype(np.uint8))
    if len(row) and len(column):
        ImageDraw.Draw(mixed).rectangle([int(column[0]), int(row[0]), int(column[-1]), int(row[-1])], outline=(0, 90, 255), width=3)
    mixed.save(target)
