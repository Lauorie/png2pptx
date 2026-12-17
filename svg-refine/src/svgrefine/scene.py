"""The model's SVG laid over the original: where it fell back to raster, what lies beneath, what lies on top."""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import cv2
from scipy.ndimage import binary_fill_holes
import numpy as np

from .config import Config, Fidelity
from .fidelity import flat, view_scale
from .svgdoc import Canvas, Renderer, local

logger = logging.getLogger(__name__)


@dataclass
class Scene:
    original: np.ndarray                  # RGB, the padded original the model saw
    padding: Tuple[int, int, int]
    canvas: Canvas
    renderer: Renderer
    images: List[int]                     # drawn indices of <image> elements, in paint order
    footprints: Dict[int, np.ndarray]     # visible pixels of each image
    owner: np.ndarray                     # per pixel: the topmost image painted there, -1 for none
    under: np.ndarray                     # RGB per pixel: what the model paints beneath that image
    overlays: List[int]                   # elements painted on top of a raster
    vectors: List[int]                    # every other element that paints something, rasters excepted
    boxes: Dict[int, Tuple[int, int, int, int]]   # pixel boxes of the overlays and vectors

    @property
    def raster(self) -> np.ndarray:
        return self.owner >= 0


def analyse(original: np.ndarray, padding: Sequence[int], renderer: Renderer, cfg: Config) -> Scene:
    drawn = renderer.drawn
    h, w = original.shape[:2]
    images = [i for i, e in enumerate(drawn) if local(e) == "image"]
    footprints = {i: renderer.render([i])[:, :, 3] > 127 for i in images}
    owner = np.full((h, w), -1, np.int32)
    under = np.empty((h, w, 3), np.uint8)
    under[:] = padding
    # Beneath the rebuilt parts lies the paper alone: what the model drew with an area is rebuilt with them (see
    # overlays.decide), not kept under them.
    for i in images:
        owner[footprints[i]] = i
    scene = Scene(original, tuple(padding), renderer.canvas, renderer, images, footprints, owner, under, [], [], {})
    scale = cfg.overlays.probe_scale
    size = (round(w * scale), round(h * scale))
    below = np.zeros((size[1], size[0]), bool)
    for i in range(len(drawn)):
        if i in footprints:
            below |= cv2.resize(footprints[i].astype(np.uint8), size, interpolation=cv2.INTER_AREA) > 0
            continue
        cover = renderer.render([i], scale)[:, :, 3] > 0
        if cover.shape != below.shape:
            cover = cv2.resize(cover.astype(np.uint8), size) > 0
        area = cover.sum()
        if not area:
            continue
        ys, xs = np.nonzero(cover)
        scene.boxes[i] = (int(xs.min() / scale), int(ys.min() / scale), min(w, int((xs.max() + 1) / scale) + 1),
                          min(h, int((ys.max() + 1) / scale) + 1))
        over_raster = (cover & below).sum() >= cfg.overlays.inside_share * area
        (scene.overlays if over_raster else scene.vectors).append(i)
    logger.info("images %d covering %.1f%% of the canvas, elements over them %d, elsewhere %d",
                len(images), 100 * scene.raster.mean(), len(scene.overlays), len(scene.vectors))
    return scene


def content(rgb: np.ndarray, under: np.ndarray, raster: np.ndarray, distance: float, min_area: int) -> np.ndarray:
    """Raster pixels that differ from what lies beneath them (the paper, or a ground): the content to rebuild.

    Specks smaller than min_area are compression noise; anything else stays, however thin."""
    differs = (np.linalg.norm(rgb.astype(np.int16) - under.astype(np.int16), axis=2) > distance) & raster
    n, labels, stats, _ = cv2.connectedComponentsWithStats(differs.astype(np.uint8), connectivity=8)
    fg = np.isin(labels, 1 + np.nonzero(stats[1:, cv2.CC_STAT_AREA] >= min_area)[0])
    return (cv2.dilate(fg.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0) & raster   # with its anti-aliased rim


def grounds(rgb: np.ndarray, beneath: np.ndarray, raster: np.ndarray, distance: float, content_distance: float, min_area: int, seed_area: int,
            depth: int, standard: Fidelity) -> Tuple[np.ndarray, List[Tuple[int, int, int]], np.ndarray]:
    """Large areas of one colour other than what lies beneath them (a panel's ground, pale or strong; a white box
    on that panel): what is drawn there lies on the ground, so each is one shape running on beneath it, and the
    things on it are told from the ground's colour, not from the paper's.

    A colour is proposed by a flat patch of seed_area pixels. Its ground is what is connected to the patch through
    pixels no further from the colour than content is (the strips left between the things lying on it, its soft
    edge), when min_area of that is within distance of the colour; of an area shaded from one colour to another
    only that much is ground. Grounds lying on grounds are found in turn, depth deep.

    Returns the areas labelled 1.. in the order they are drawn (0 elsewhere; holes filled), their colours, and what
    lies beneath every pixel once they are drawn."""
    h, w = rgb.shape[:2]
    values = rgb.astype(np.int16)
    even = flat(rgb, standard, w) & raster
    reach = int(np.ceil(3 * standard.detail_sigma / view_scale(standard, w))) + 1   # an edge's soft side, at most
    slit = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1,) * 2)
    claimed = ~raster
    out = np.zeros((h, w), np.int32)
    under = beneath.copy()
    colours: List[Tuple[int, int, int]] = []
    for _ in range(depth):
        off_under = np.linalg.norm(values - under.astype(np.int16), axis=2)
        n, labels, stats, _ = cv2.connectedComponentsWithStats((even & ~claimed & (off_under > distance)).astype(np.uint8),
                                                               connectivity=4)
        found = []
        for c in sorted((c for c in range(1, n) if stats[c, cv2.CC_STAT_AREA] >= seed_area),
                        key=lambda c: -stats[c, cv2.CC_STAT_AREA]):
            sx, sy, sw, sh = stats[c, :4]
            window = (slice(sy, sy + sh), slice(sx, sx + sw))
            seed = labels[window] == c
            if claimed[window][seed].mean() > 0.5:
                continue
            colour = np.median(values[window][seed], axis=0)
            off_colour = np.linalg.norm(values - colour, axis=2)
            loose = (off_colour <= content_distance) & (off_colour < off_under) & ~claimed
            _, pieces, sizes, _ = cv2.connectedComponentsWithStats(loose.astype(np.uint8), connectivity=4)
            inside = pieces[window][seed]
            inside = inside[inside > 0]
            if not len(inside):
                continue
            piece = int(np.bincount(inside).argmax())
            x0, y0 = sizes[piece, cv2.CC_STAT_LEFT], sizes[piece, cv2.CC_STAT_TOP]
            x1, y1 = x0 + sizes[piece, cv2.CC_STAT_WIDTH], y0 + sizes[piece, cv2.CC_STAT_HEIGHT]
            whole = pieces[y0:y1, x0:x1] == piece
            area = whole & (off_colour[y0:y1, x0:x1] <= distance)
            if area.sum() < min_area:
                continue
            # ... out to its soft edge, not into the flat of another shade beside it
            edge = whole & (area | ~even[y0:y1, x0:x1])
            for _ in range(reach):
                area = edge & (cv2.dilate(area.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
            claimed[y0:y1, x0:x1] |= area
            found.append(((x0, y0, x1, y1), area, tuple(int(v) for v in colour.round())))
        if not found:
            break
        # Lines drawn across a ground cut it into pieces: pieces of one colour are one ground again where only a slit
        # parts them, and what they then enclose (a box and its outline, between the pieces) lies on it too. A gap
        # showing what is beneath is no slit: two panels of one colour side by side stay two.
        sheets: List[Tuple[Tuple[int, int, int], np.ndarray]] = []
        for (x0, y0, x1, y1), area, colour in found:
            sheet = next((mask for tone, mask in sheets if np.linalg.norm(np.subtract(tone, colour)) <= distance), None)
            if sheet is None:
                sheet = np.zeros((h, w), bool)
                sheets.append((colour, sheet))
            sheet[y0:y1, x0:x1] |= area
        shapes = []
        for colour, sheet in sheets:
            closed = cv2.morphologyEx(sheet.astype(np.uint8), cv2.MORPH_CLOSE, slit) > 0
            closed &= sheet | (off_under > distance)
            n, pieces, sizes, _ = cv2.connectedComponentsWithStats(binary_fill_holes(closed).astype(np.uint8), connectivity=8)
            for c in range(1, n):
                x0, y0 = sizes[c, cv2.CC_STAT_LEFT], sizes[c, cv2.CC_STAT_TOP]
                x1, y1 = x0 + sizes[c, cv2.CC_STAT_WIDTH], y0 + sizes[c, cv2.CC_STAT_HEIGHT]
                shapes.append((int(sizes[c, cv2.CC_STAT_AREA]), (x0, y0, x1, y1), pieces[y0:y1, x0:x1] == c, colour))
        for _, (x0, y0, x1, y1), solid, colour in sorted(shapes, key=lambda f: -f[0]):
            colours.append(colour)
            out[y0:y1, x0:x1][solid] = len(colours)
            under[y0:y1, x0:x1][solid] = colour
    return out, colours, under
