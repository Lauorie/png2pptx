"""Decide, for every element the model drew, whether it stays: the original is the reference everywhere.

Elements are taken from the top down, and each is judged only where it is seen (not under the elements
painted above it), drawn over the original with the original's own drawing of it removed when it is thin.
Keeping it (for a label also a version refitted to the original's glyphs) wins when that passes the standard;
otherwise it is dropped, and the slide check rebuilds what it should have shown from the original's pixels.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from skimage.color import rgb2lab

from .config import Config, Fidelity
from .drift import Drift
from .fidelity import Score, composite, flat, for_dashes, for_stroke, for_text, score
from .fonts import GUESSED_KINDS, content_of, css_value, font_size_of, is_bold, kind_of, weight_of, with_style
from .glyphs import Ink, colour_of, to_local
from .scene import Scene
from . import strokes, transforms
from .shapefit import colours_of, is_outline, moved, own_colour, placement, reach_of, restroked, translated
from .strokes import alignment, lines
from .svgdoc import css_text, local
from .transforms import ctm
from .labelstyle import chosen_label, fits, misfit_of, variant_of
from .textfit import in_deployed_face, refit, respaced, word_count

logger = logging.getLogger(__name__)


@dataclass
class Decision:
    index: int
    action: str                    # "keep", "refit" (any changed version) or "drop"
    element: Optional[object]      # the version to write when kept or refitted
    score: dict
    is_text: bool
    label: str = ""
    font_size: float = 0.0         # canvas pixels, of the version written
    box: Optional[tuple] = None    # pixel box of the version written
    territory: Optional[tuple] = None   # (x0, y0, mask): what the version written draws and takes over from the
                                        # original, over its window
    ink: Optional[np.ndarray] = None    # over the same window: its drawing, and the original's of it
    style: Optional[tuple] = None  # a label: the face, weight, slant and size the model named for it
    thin: bool = False             # seen through strokes only (a label, a line, an outline)
    glyphs: Optional[np.ndarray] = None   # a label, over the same window: the original's glyphs of it, where found
    variant: str = ""              # ... and whether the version written is in it ("named") or which other it is in


@dataclass
class OverlayPlan:
    decisions: Dict[int, Decision]
    rebuild: np.ndarray            # pixels beneath kept thin elements: reconstructed from their surroundings
    hidden: np.ndarray             # pixels beneath kept wide elements: left out of what gets rebuilt
    coarse: Dict[float, np.ndarray]   # blur: where kept elements are judged by the standard blurred this much
    lifted: set = field(default_factory=set)   # kept labels drawn over the patches: what lies beneath them was mended

    def kept(self) -> List[Decision]:
        return [d for d in self.decisions.values() if d.action != "drop"]


def inpainted(rgb: np.ndarray, mask: np.ndarray, radius: int, paper_distance: float) -> np.ndarray:
    """rgb with mask reconstructed from its surroundings, each connected piece of it from its own. Where most of
    what surrounds a piece is one ground (within paper_distance of the surroundings' median: a label on a box, on
    the page), every pixel takes the nearest pixel of that ground: diffused in from all sides instead, a frame
    or an arrow beside the label smears across what the label covered. Elsewhere (a label on a photograph) the
    surroundings are diffused in."""
    out = rgb.copy()
    if not mask.any():
        return out
    h, w = mask.shape
    m = 3 * radius
    around = np.ones((2 * radius + 1,) * 2, np.uint8)
    n, pieces, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    for c in range(1, n):
        bx, by, bw, bh = stats[c, :4]
        x0, y0, x1, y1 = max(0, bx - m), max(0, by - m), min(w, bx + bw + m), min(h, by + bh + m)
        piece = pieces[y0:y1, x0:x1] == c
        masked = mask[y0:y1, x0:x1]
        window = rgb[y0:y1, x0:x1]
        ring = (cv2.dilate(piece.astype(np.uint8), around) > 0) & ~masked
        ground = np.zeros(piece.shape, bool)
        if ring.any():
            paper = np.median(window[ring], axis=0)
            ground = ring & (np.linalg.norm(window.astype(np.float32) - paper, axis=2) <= paper_distance)
        if ground.sum() > 0.5 * max(1, int(ring.sum())):
            _, nearest = cv2.distanceTransformWithLabels((~ground).astype(np.uint8), cv2.DIST_L2, 3,
                                                         labelType=cv2.DIST_LABEL_PIXEL)
            table = np.zeros((int(nearest.max()) + 1, 3), np.uint8)
            table[nearest[ground]] = window[ground]
            filled = window.copy()
            filled[piece] = table[nearest][piece]
            smooth = cv2.GaussianBlur(filled, (0, 0), max(0.5, radius / 2))
            out[y0:y1, x0:x1][piece] = smooth[piece]
        else:
            bgr = cv2.inpaint(window[:, :, ::-1].copy(), piece.astype(np.uint8) * 255, radius, cv2.INPAINT_TELEA)
            out[y0:y1, x0:x1][piece] = bgr[:, :, ::-1][piece]
    return out


@dataclass(frozen=True)
class _Trial:
    result: Score
    action: str
    element: Optional[object]
    font_px: float
    cover: np.ndarray        # over the window
    taken: np.ndarray        # over the window: what this version takes over from the original
    thin: bool
    ink: float               # thin only: how much the original's drawing departs from what lies beneath it,
                             # over how much this version's does (sRGB, summed): 1 when they are as heavy
    own: np.ndarray          # over the window: where the original continues a shape past this version
    removed: np.ndarray      # thin only, over the window: the original's drawing of it, rebuilt beneath it
    present: float           # share of its stroke with a stroke of the original within reach (1 when not asked)
    misfit: Tuple[float, float, float] = (0.0, 0.0, 0.0)   # a label against the original's glyphs of it: how far
                             # (in logs) its ink and its height are from theirs, and how unlike theirs its ink is
                             # spread along the line (1 - correlation)


class _Beneath:
    """What the model paints beneath an element, over its window: rendered once, when first needed."""

    def __init__(self, scene: Scene, i: int, window):
        self.scene, self.i, self.window, self.image = scene, i, window, None

    def get(self) -> np.ndarray:
        """The model's elements below, with its rasters as the original shows them (that is what replaces
        them): drawn without decoding a raster."""
        if self.image is not None:
            return self.image
        scene, window = self.scene, self.window
        x0, y0, x1, y1 = window
        out = np.empty((y1 - y0, x1 - x0, 3), np.uint8)
        out[:] = scene.padding
        rasters = [j for j in scene.images if j < self.i]
        vectors = [j for j in range(self.i) if j not in scene.footprints]
        top = max(rasters, default=-1)
        beneath, over = [j for j in vectors if j < top], [j for j in vectors if j > top]
        if beneath:
            out = composite(scene.renderer.render(beneath, window=window), out)
        for j in rasters:
            shown = scene.footprints[j][y0:y1, x0:x1]
            out[shown] = scene.original[y0:y1, x0:x1][shown]
        if over:
            out = composite(scene.renderer.render(over, window=window), out)
        self.image = out
        return out


def _simulate(scene: Scene, i: int, action: str, candidate, font_px: float, glyphs: Optional[np.ndarray],
              window: Tuple[int, int, int, int], seen: np.ndarray, bare: np.ndarray, standard: Fidelity, cfg: Config,
              lower: _Beneath) -> Optional[_Trial]:
    """The original with this version of element i drawn in, judged where the element is seen: a thin element
    with the original's own drawing of it removed first. A shape is also judged where the original continues it
    past this version (the model's lower elements show there)."""
    x0, y0, x1, y1 = window
    rgba = scene.renderer.render([i], replace={i: candidate} if candidate is not None else None, window=window)
    cover = rgba[:, :, 3] > 0
    if not cover.any():
        return None
    original = scene.original[y0:y1, x0:x1]
    dt = cv2.distanceTransform(np.pad(cover, 1).astype(np.uint8), cv2.DIST_L2, 3)
    thin = glyphs is not None or float(dt.max()) <= cfg.overlays.thin_px
    if thin:
        # The original's own drawing of a thin element is removed first, or a misplaced copy would hide in it.
        grow = np.ones((2 * cfg.fidelity.align_px + 3,) * 2, np.uint8)
        taken = cv2.dilate(cover.astype(np.uint8), grow) > 0
        removed = taken & _inked(original, rgba, taken, cfg)
        if glyphs is not None:
            # A label's drawing in the original is its glyphs: only those (and what lies under the label, as far
            # as the standard tolerates misplacement) are removed, so that nothing near it bleeds in.
            near = np.ones((2 * standard.align_px + 1,) * 2, np.uint8)
            removed = glyphs | (cv2.dilate(cover.astype(np.uint8), near) > 0)
            taken |= glyphs
        beneath = inpainted(original, removed, cfg.overlays.inpaint_radius, cfg.content_distance)
        drawn = composite(rgba, beneath)
        ink = _coverage(original, rgba, beneath, taken) / max(1.0, _coverage(drawn, rgba, beneath, taken))
    else:
        removed = np.zeros(cover.shape, bool)
        beneath = original
        drawn = composite(rgba, original)
        ink = 1.0
        # The original's edge of this shape may lie up to align_px outside the model's: that rim is taken too.
        taken = cv2.dilate(cover.astype(np.uint8), np.ones((2 * cfg.fidelity.align_px + 1,) * 2, np.uint8)) > 0
    own = np.zeros(cover.shape, bool)
    if glyphs is None:
        own = own_colour(original, rgba, reach_of(_box(cover, (0, 0)), cfg.shapes), standard.delta_e, cfg.shapes)
        own &= ~taken
        if own.any():
            # Only what the model's lower elements do not show already: a white box on white paper owns nothing
            # of the paper around it.
            apart = np.linalg.norm(rgb2lab(original).astype(np.float32) - rgb2lab(lower.get()).astype(np.float32), axis=2)
            own &= apart > standard.delta_e
        if own.any():
            under = np.array(beneath, np.uint8)
            under[own] = lower.get()[own]
            drawn = composite(rgba, under)
    judged = taken | cover
    if glyphs is not None:
        # A label answers for its own pixels and the original's glyphs of it, as far as the standard tolerates
        # misplacement: what else lies near it (a photo's edge, an arrow) is other elements' to reproduce.
        reach = np.ones((2 * standard.align_px + 1,) * 2, np.uint8)
        judged = cv2.dilate((cover | glyphs).astype(np.uint8), reach) > 0
    elif not thin:
        # A filled shape answers for the flat colour it covers: lines, labels and pictures in front of it are
        # other elements' (or the slide check's) to reproduce. What the model draws beneath it, it hides, and
        # answers for.
        width = scene.original.shape[1]
        judged &= flat(original, standard, width) | ~flat(lower.get(), standard, width)
    result = score(drawn, original, (judged | own) & seen, standard, scene.original.shape[1])
    present = 1.0
    stroke = _stroke(scene, i, candidate if candidate is not None else scene.renderer.drawn[i], standard)
    if glyphs is None and standard.blur_sigma > cfg.fidelity.blur_sigma and stroke is not None:
        present = strokes.present(lines(rgba, original, stroke[0], stroke[1], standard.delta_e), stroke[2], bare)
    misfit = (0.0, 0.0, 0.0)
    if glyphs is not None and glyphs.any():
        present = _laid_over(rgba[:, :, 3] > 127, glyphs, max(standard.align_px, round(cfg.glyphs.extent_em * font_px)))
        misfit = misfit_of(rgba[:, :, 3] > 127, glyphs, ink, cfg.glyphs.profile_em * font_px)
    return _Trial(result, action, candidate, font_px, cover, taken, thin, ink, own, removed, present, misfit)


def _coverage(image: np.ndarray, rgba: np.ndarray, beneath: np.ndarray, where: np.ndarray) -> float:
    """How much of where is covered in image by the paint of rgba (its median colour where it is opaque) over
    beneath: per pixel the share of the way from beneath to the paint, summed. Signed, so that the texture and
    noise of the original, which the reconstruction beneath lacks, cancel instead of counting as drawing."""
    opaque = rgba[:, :, 3] > 200
    if not opaque.any():
        opaque = rgba[:, :, 3] > 0
    paint = np.median(rgba[:, :, :3][opaque], axis=0).astype(np.float32)
    way = paint - beneath.astype(np.float32)
    length = (way * way).sum(axis=2)
    told = where & (length > 30.0 ** 2)          # where beneath is the paint's colour nothing can be told
    along = ((image.astype(np.float32) - beneath) * way).sum(axis=2)
    return float((along[told] / length[told]).sum())


def _laid_over(ink: np.ndarray, glyphs: np.ndarray, reach: int) -> float:
    """How much of the original's glyphs of a label lie near the label. The text standard blurs by about the size,
    so a label in another face or size passes it while the glyphs it misses stay on the slide beside it (or are
    patched back from the original); within a fraction of the size, a face that sets the same text to the same
    length lies over them letter by letter. Only this way round: the glyphs are found for the model's text and may
    fall short of a label set wider, while drawing where the original does not is the standard's to judge."""
    if not ink.any():
        return 0.0
    near_ink = cv2.dilate(ink.astype(np.uint8), np.ones((2 * reach + 1,) * 2, np.uint8)) > 0
    return float((glyphs & near_ink).sum() / glyphs.sum())


def _stroke(scene: Scene, i: int, version, standard: Fidelity) -> Optional[Tuple[Tuple[int, int, int], float, int]]:
    """The colour and width (canvas pixels) of element i's stroke as this version draws it, and how far from it the
    original's line may lie: the alignment tolerated plus the longest dash gap (a dash may fall on a gap)."""
    el = scene.renderer.drawn[i]
    css = scene.renderer.css
    colour = colour_of(css_value(el, css, "stroke") or "none")
    if colour is None:
        return None
    matrix = ctm(el.getparent(), scene.renderer.root) @ transforms.parse(version.get("transform"))
    px = float(np.sqrt(abs(np.linalg.det(matrix[:2, :2])))) * scene.canvas.sy
    dashes = _numbers(css_value(el, css, "stroke-dasharray"))
    gaps = dashes if len(dashes) % 2 else dashes[1::2]
    width = (_numbers(css_value(version, css, "stroke-width")) or [1.0])[0] * px
    return colour, width, standard.align_px + int(np.ceil(max(gaps, default=0.0) * px))


def _stroke_aligned(scene: Scene, i: int, start: _Trial, window, seen: np.ndarray, bare: np.ndarray,
                    standard: Fidelity, cfg: Config, lower: _Beneath) -> List[_Trial]:
    """The version in start moved and resized onto the original's line of its stroke's colour."""
    el = scene.renderer.drawn[i]
    element = start.element if start.element is not None else el
    stroke = _stroke(scene, i, element, standard)
    if stroke is None:
        return []
    x0, y0, x1, y1 = window
    rgba = scene.renderer.render([i], replace={i: element} if start.element is not None else None, window=window)
    found = alignment(lines(rgba, scene.original[y0:y1, x0:x1], stroke[0], stroke[1], standard.delta_e),
                      standard.align_px, cfg.shapes)
    if found is None:
        return []
    have, want = found
    shift = lambda b: (b[0] + x0, b[1] + y0, b[2] + x0, b[3] + y0)   # noqa: E731
    version = moved(element, el.getparent(), scene.renderer.root, scene.canvas, shift(have), shift(want), cfg.shapes)
    trial = _simulate(scene, i, "lined", version, 0.0, None, window, seen, bare, standard, cfg, lower)
    return [trial] if trial else []


def _inked(original: np.ndarray, rgba: np.ndarray, taken: np.ndarray, cfg: Config) -> np.ndarray:
    """The original's pixels in taken drawn in this element's colours, with their anti-aliased rim: its drawing
    there, and not what others drew near it."""
    colours = colours_of(rgba, cfg.shapes.colours)
    if colours is None:
        return taken
    lab = rgb2lab(original).astype(np.float32)
    near = np.linalg.norm(lab[:, :, None, :] - colours[None, None], axis=3).min(axis=2) <= cfg.glyphs.ink_delta_e
    return cv2.dilate((near & taken).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0


def _shape_refit(scene: Scene, i: int, start: _Trial, window, seen: np.ndarray, bare: np.ndarray, standard: Fidelity,
                 cfg: Config, lower: _Beneath) -> List[_Trial]:
    """The shape moved and resized onto the original's drawing of it, when there is one in its colours, searched
    from the version in start."""
    root = scene.renderer.root
    el = scene.renderer.drawn[i]
    element = start.element if start.element is not None else el
    have = _box(start.cover, (0, 0))
    if have is None:
        return []
    x0, y0, x1, y1 = window
    rgba = scene.renderer.render([i], replace={i: element} if start.element is not None else None, window=window)
    want = placement(rgba, scene.original[y0:y1, x0:x1], seen, have, standard.delta_e, standard.align_px, cfg.shapes)
    if want is None:
        return []
    shift = lambda b: (b[0] + x0, b[1] + y0, b[2] + x0, b[3] + y0)   # noqa: E731
    trial = _simulate(scene, i, "refit", moved(element, el.getparent(), root, scene.canvas, shift(have), shift(want),
                                               cfg.shapes), 0.0, None, window, seen, bare, standard, cfg, lower)
    return [trial] if trial else []


def _window(box, margin: int, shape) -> Tuple[int, int, int, int]:
    h, w = shape
    x0, y0, x1, y1 = box
    return max(0, x0 - margin), max(0, y0 - margin), min(w, x1 + margin), min(h, y1 + margin)


def _offset(scene: Scene, i: int, element, base, drift: Drift, align_px: int) -> Optional[Tuple[float, float]]:
    """The drift around element i (or the version element of it), when it is more than the standard tolerates."""
    rgba = scene.renderer.render([i], replace={i: element} if element is not None else None, window=base)
    offset = drift.at(rgba[:, :, 3] > 0, base)
    return offset if offset is not None and float(np.hypot(*offset)) > align_px else None


def _spanning(base, offset: Optional[Tuple[float, float]], shape) -> Tuple[int, int, int, int]:
    """base, widened to hold itself moved by offset."""
    if offset is None:
        return base
    h, w = shape
    x0, y0, x1, y1 = base
    dx, dy = offset
    return (max(0, int(np.floor(min(x0, x0 + dx)))), max(0, int(np.floor(min(y0, y0 + dy)))),
            min(w, int(np.ceil(max(x1, x1 + dx)))), min(h, int(np.ceil(max(y1, y1 + dy)))))


def _box(cover: np.ndarray, window) -> Optional[tuple]:
    ys, xs = np.nonzero(cover)
    if not len(xs):
        return None
    return int(xs.min()) + window[0], int(ys.min()) + window[1], int(xs.max()) + 1 + window[0], int(ys.max()) + 1 + window[1]


def _style_of(el, css: str) -> tuple:
    return ((css_value(el, css, "font-family") or "").strip().lower(), is_bold(weight_of(el, css)),
            css_value(el, css, "font-style") or "normal", round(font_size_of(el, css), 1))


def _text_setup(scene: Scene, i: int, css: str, ink: Ink, margin: int, cfg: Config, drift: Drift,
                hint: Optional[Tuple[int, int, int, int]]):
    """Window, original glyphs, candidates and standard for a label. Its glyphs are looked for around where the
    drift puts it, against what the model paints beneath moved the same way."""
    el = scene.renderer.drawn[i]
    families = css_value(el, css, "font-family") or ""
    size, weight = font_size_of(el, css), weight_of(el, css)
    matrix = ctm(el, scene.renderer.root)          # the label's own coordinates to the canvas
    font_px = size * float(np.sqrt(abs(np.linalg.det(matrix[:2, :2])))) * scene.canvas.sy
    bx0, _, bx1, _ = scene.boxes[i]
    reach = margin + int((cfg.glyphs.search_em + cfg.glyphs.pad_em) * font_px + cfg.glyphs.width_share * (bx1 - bx0))
    bx0, by0, bx1, by1 = scene.boxes[i]
    reached = scene.boxes[i] if hint is None else (min(bx0, hint[0]), min(by0, hint[1]), max(bx1, hint[2]), max(by1, hint[3]))
    base = _window(reached, reach, scene.raster.shape)
    fill = colour_of(css_value(el, css, "fill") or "black")
    deployed = in_deployed_face(el, css, families, weight, cfg.text)
    offset = _offset(scene, i, deployed, base, drift, cfg.fidelity.align_px)
    window = _spanning(base, offset, scene.raster.shape)
    lower = _Beneath(scene, i, window)
    beneath = lower.get()
    shown = deployed
    if offset is not None:
        shown = translated(deployed, el.getparent(), scene.renderer.root, scene.canvas, offset)
        beneath = cv2.warpAffine(beneath, np.float32([[1, 0, offset[0]], [0, 1, offset[1]]]),
                                 (beneath.shape[1], beneath.shape[0]), borderMode=cv2.BORDER_REPLICATE)
    label = scene.renderer.render([i], replace={i: shown}, window=window)
    template = composite(label, beneath)
    upright = abs(matrix[0, 1]) < 1e-9 and abs(matrix[1, 0]) < 1e-9 and matrix[0, 0] > 0
    count = word_count(el) if upright else 0
    quarter = max(abs(matrix[0, 0]), abs(matrix[1, 1])) < 1e-6 * min(abs(matrix[0, 1]), abs(matrix[1, 0]))
    found = ink.near(template, label[:, :, 3], window, font_px, fill, count, cfg.text.max_ratio, hint, quarter) if fill else None
    glyphs = found[1] if found else np.zeros((window[3] - window[1], window[2] - window[0]), bool)
    candidates = [("keep", deployed, font_px)] + ([("drift", shown, font_px)] if offset is not None else [])
    style = css_value(el, css, "font-style") or "normal"
    fitted = refit(el, css, families, weight, style, size, to_local(found[0], scene.canvas, matrix), cfg.text) if found else None
    if fitted is not None:
        candidates.append(("refit", fitted[0], fitted[1] / size * font_px))
    # The model's weight is a guess like its size: the other one is tried on the same glyphs.
    other = "400" if is_bold(weight) else "700"
    reweighted = refit(el, css, families, other, style, size, to_local(found[0], scene.canvas, matrix), cfg.text) if found else None
    if reweighted is not None:
        candidates.append(("reweighted", reweighted[0], reweighted[1] / size * font_px))
    _, gy0, _, gy1 = found[0] if found else (0, 0, 0, 0)
    for spans in found[2] if found else []:
        local_spans = [to_local((a, gy0, b, gy1), scene.canvas, matrix)[0::2] for a, b in spans]
        spaced = respaced(el, css, families, weight, style, size, to_local(found[0], scene.canvas, matrix), local_spans,
                          cfg.text)
        if spaced is not None:
            candidates.append((f"spaced{len(candidates)}", spaced[0], spaced[1] / size * font_px))
    # The model's face is a guess like its weight: the other kinds of face are fitted to the same glyphs.
    for kind in GUESSED_KINDS:
        if found and kind != kind_of(families):
            other = refit(el, css, kind, weight, style, size, to_local(found[0], scene.canvas, matrix), cfg.text)
            if other is not None:
                candidates.append((f"face-{kind}", other[0], other[1] / size * font_px))
    # So is its colour: the fitted versions take the glyphs' own where it is told apart from the model's.
    if found and fill and _lab_distance(found[3], fill) > cfg.fidelity.delta_e:
        for _, version, _ in candidates[2 if offset is not None else 1:]:
            with_style(version, fill="#%02x%02x%02x" % found[3])
    return window, glyphs, candidates, for_text(cfg.fidelity, font_px, scene.raster.shape[1]), lower


def _lab_distance(a: Tuple[int, int, int], b: Tuple[int, int, int]) -> float:
    lab = rgb2lab(np.array([[a, b]], np.uint8))[0]
    return float(np.linalg.norm(lab[0] - lab[1]))


def _numbers(text: Optional[str]) -> List[float]:
    return [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", text or "")]


def _shape_standard(el, css: str, root, canvas, standard: Fidelity, width: int) -> Fidelity:
    """The standard for a shape: a stroke-only one is seen at the scale of its stroke, a dashed one at the
    scale of its dash period."""
    matrix = ctm(el, root)
    px = float(np.sqrt(abs(np.linalg.det(matrix[:2, :2])))) * canvas.sy
    dashes = _numbers(css_value(el, css, "stroke-dasharray"))
    period = sum(abs(v) for v in dashes) * (2 if len(dashes) % 2 else 1) * px
    out = for_dashes(standard, period, width) if period > 0 else standard
    if is_outline(el, css):
        stroke = (_numbers(css_value(el, css, "stroke-width")) or [1.0])[0] * px
        seen_as = for_stroke(standard, stroke, width)
        out = seen_as if seen_as.blur_sigma > out.blur_sigma else out
    return out


def _passes(trial: _Trial, standard: Fidelity) -> bool:
    return trial.result.passes(standard) and trial.present >= standard.min_share


def _accepts(result: Score, standard: Fidelity, strict: bool) -> bool:
    return result.passes(standard) if strict else result.shared(standard)


def _written_anyway(trials: List[_Trial]) -> Optional[_Trial]:
    """The version of a label written when none both passes and fits: a label is text on the slide whatever it
    looks like (as pixels nobody can edit it), so the one that reproduces the original best is taken. By the
    standard alone: how a version fits the glyphs found says little here, where often it is the glyphs that were
    found wrong (a version fitted to them comes out a fraction of the size, and the model's own, where it stood,
    was right). One in another weight or kind of face than the model named only when it is the better on both
    counts of the standard, the share reproduced and the largest flaw left: where they disagree the standard
    does not tell the faces apart, and the model's word stands."""
    def order(t: _Trial) -> Tuple[float, int]:
        return (t.result.share, -t.result.flaw)

    best = max(trials, key=order, default=None)
    named = [t for t in trials if variant_of(t.action) == "named"]
    if best is None or not named or best in named:
        return best
    own = max(named, key=order)
    return best if best.result.share >= own.result.share and best.result.flaw <= own.result.flaw else own


def decide(scene: Scene, cfg: Config, hints: Dict[int, Tuple[int, int, int, int]],
           styles: Optional[Dict[int, str]] = None, usual_weight: Optional[float] = None) -> OverlayPlan:
    """Every label is written (see _written_anyway): the version that passes its standard and fits the glyphs
    best, else the closest. Shapes stay when they reproduce most of what they cover, the slide check patching what
    they leave. With styles (a variant per label, see agreed_styles) a label is written in that variant when a
    version in it passes."""
    root = scene.renderer.root
    css = css_text(root)
    ink = Ink(scene.original, cfg.glyphs)
    shape = scene.raster.shape
    rebuild, hidden, above = (np.zeros(shape, bool) for _ in range(3))
    # What kept elements above actually paint over: a stroke running under them is not drawn there.
    covered = np.zeros(shape, bool)
    coarse: Dict[float, np.ndarray] = {}
    margin = 2 * cfg.fidelity.align_px + 3 * cfg.overlays.inpaint_radius + 8
    decisions: Dict[int, Decision] = {}
    everything = scene.renderer.render(range(len(scene.renderer.drawn)))
    paper = np.empty(shape + (3,), np.uint8)
    paper[:] = scene.padding
    drift = Drift(composite(everything, paper), scene.original, cfg.drift)
    for i in sorted(scene.overlays + scene.vectors + scene.images, reverse=True):
        if i in scene.footprints:
            above |= scene.footprints[i]        # rebuilt from the original: what lies beneath is not seen
            continue
        el = scene.renderer.drawn[i]
        is_text = local(el) == "text"
        decision = Decision(i, "drop", None, {}, is_text, content_of(el) if is_text else "")
        if not is_text:
            # Whatever the model drew that is not a label is rebuilt from the original with the rest of it (see
            # pipeline). Keeping the model's thin shapes that pass their check was tried on the 21 development
            # figures (run K2, 2026-12-16): frames went missing on some and the review mean fell from 37.6 to 29.6.
            decisions[i] = decision
            continue
        if is_text:
            window, glyphs, candidates, standard, lower = _text_setup(scene, i, css, ink, margin, cfg, drift, hints.get(i))
            decision.style = _style_of(el, css)
        else:
            bx0, by0, bx1, by1 = scene.boxes[i]
            reach = int(max(cfg.shapes.min_pad_px, cfg.shapes.pad_share * min(bx1 - bx0, by1 - by0)))
            base = _window(scene.boxes[i], margin + 2 * reach, shape)
            offset = _offset(scene, i, None, base, drift, cfg.fidelity.align_px)
            window = _spanning(base, offset, shape)
            standard = _shape_standard(el, css, root, scene.canvas, cfg.fidelity, shape[1])
            glyphs, candidates = None, [("keep", None, 0.0)]
            if offset is not None:
                candidates.append(("drift", translated(el, el.getparent(), root, scene.canvas, offset), 0.0))
            lower = _Beneath(scene, i, window)
        x0, y0, x1, y1 = window
        seen = ~above[y0:y1, x0:x1]
        bare = ~covered[y0:y1, x0:x1]

        trials = [t for t in (_simulate(scene, i, a, c, f, glyphs, window, seen, bare, standard, cfg, lower)
                              for a, c, f in candidates) if t]
        # A filled shape is rebuilt from the original like everything else that has an area (see pipeline): kept
        # as the model drew it, what lies on it in the original would have to be painted over it piece by piece.
        filled = not is_text and bool(trials) and not trials[0].thin
        if trials and not is_text and not filled and not any(_passes(t, standard) for t in trials):
            trials += _shape_refit(scene, i, max(trials, key=lambda t: t.result.share), window, seen, bare, standard, cfg,
                                   lower)
            closest = max(trials, key=lambda t: t.result.share)
            if not _passes(closest, standard) and closest.present < standard.min_share:
                trials += _stroke_aligned(scene, i, max(trials, key=lambda t: t.present), window, seen, bare, standard,
                                          cfg,
                                          lower)
                closest = max(trials, key=lambda t: t.result.share)
            if closest.thin and is_outline(el, css) and not _passes(closest, standard):
                heavier = restroked(closest.element if closest.element is not None else el, css, closest.ink, cfg.shapes)
                trials += [t for t in [_simulate(scene, i, "refit", heavier, 0.0, None, window, seen, bare, standard, cfg,
                                                 lower)] if t]
        for t in trials:
            decision.score[t.action] = {**t.result.as_dict(), **({"present": round(t.present, 3)} if t.present < 1 else {}),
                                        **({"misfit": [round(float(min(v, 99.0)), 3) for v in t.misfit]} if is_text else {})}
        passing = [t for t in trials if _accepts(t.result, standard, True) and t.present >= standard.min_share
                   and (not is_text or fits(t, cfg.glyphs, usual_weight)) and (styles is None or i not in styles or variant_of(t.action) == styles[i])
                   and not filled]
        best = max(passing, key=lambda t: (_passes(t, standard), t.result.share, t.present)) if passing else None
        if is_text:
            best = chosen_label(passing, standard, cfg.glyphs, usual_weight) or _written_anyway(trials)
        # What this element draws, with its rim and the original's drawing of it, is its own to answer for: the
        # elements beneath are not judged on it. A dropped element's drawing may lie where the model put it, or
        # (a label) on the original's glyphs of it. A searched placement that failed is no evidence of where the
        # original draws it: grown over a large area of its colours, it would hide whole labels from their check.
        for t in [best] if best else [t for t in trials if t.action in ("keep", "drift")]:
            above[y0:y1, x0:x1] |= t.cover | t.taken | t.own
        if best is None and glyphs is not None:
            above[y0:y1, x0:x1] |= glyphs
        if best:
            covered[y0:y1, x0:x1] |= best.cover
            decision.action = "keep" if best.action == "keep" else "refit"
            decision.variant = variant_of(best.action)
            decision.thin = best.thin
            decision.glyphs = glyphs if glyphs is not None and glyphs.any() else None
            decision.element, decision.font_size = best.element, best.font_px
            decision.box = _box(best.cover, window)
            decision.territory = (x0, y0, best.cover | best.taken)
            decision.ink = best.cover | best.removed
            # Only where it is seen: beneath a raster an element hides nothing of it.
            raster = scene.raster[y0:y1, x0:x1] & seen
            if best.thin:
                rebuild[y0:y1, x0:x1] |= best.removed & raster
            else:
                hidden[y0:y1, x0:x1] |= best.taken & raster
            if standard.blur_sigma > cfg.fidelity.blur_sigma:
                blur = round(standard.blur_sigma * 4) / 4      # few distinct standards for the slide check
                coarse.setdefault(blur, np.zeros(shape, bool))[y0:y1, x0:x1] |= (best.taken | best.cover) & seen
        decisions[i] = decision
    for group, members in (("over rasters", scene.overlays), ("elsewhere", scene.vectors)):
        actions = [decisions[i].action for i in members]
        logger.info("elements %s: kept %d, refitted %d, dropped %d (texts %d)", group, actions.count("keep"),
                    actions.count("refit"), actions.count("drop"), sum(decisions[i].is_text for i in members))
    return OverlayPlan(decisions, rebuild, hidden, coarse)


def clean_plate(scene: Scene, plan: OverlayPlan, cfg: Config) -> np.ndarray:
    """The original with the pixels beneath kept thin elements reconstructed from their surroundings."""
    return inpainted(scene.original, plan.rebuild, cfg.overlays.inpaint_radius, cfg.content_distance)
