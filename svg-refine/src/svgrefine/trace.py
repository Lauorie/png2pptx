"""Flat-colour tracing: posterize a region's pixels, vectorize them, and render the paths back for checking."""
from __future__ import annotations

import base64
import io
import itertools
import math
import re
from typing import List, Tuple

import cairosvg
import cv2
import numpy as np
import vtracer
from lxml import etree
from PIL import Image

from .config import Trace

SVG = "http://www.w3.org/2000/svg"


def _lab(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb.reshape(1, -1, 3).astype(np.uint8), cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)


def quantise(pixels: np.ndarray, tolerance: float, min_colours: int, max_colours: int,
             sample: int) -> Tuple[np.ndarray, np.ndarray, float]:
    """Fewest k-means colours (Lab) from min_colours up keeping the mean error under tolerance, at most max_colours."""
    lab = _lab(pixels)
    rng = np.random.default_rng(0)
    picked = lab[rng.choice(len(lab), min(len(lab), sample), replace=False)]
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    centres, d = picked[:1], np.linalg.norm(lab - picked[0], axis=1)[:, None]
    for k in range(max(2, min_colours), min(max_colours, len(picked)) + 1):
        cv2.setRNGSeed(0)
        _, _, centres = cv2.kmeans(picked, k, None, criteria, 2, cv2.KMEANS_PP_CENTERS)
        d = np.linalg.norm(lab[:, None, :] - centres[None], axis=2)
        if float(d.min(axis=1).mean()) <= tolerance:
            break
    return centres, d.argmin(axis=1), float(d.min(axis=1).mean())


def flat_rgba(rgb: np.ndarray, under: np.ndarray, inside: np.ndarray, rules: Trace, tolerance: float,
              min_colours: int, max_colours: int) -> np.ndarray:
    """The region's crop in flat colours; transparent where it shows what lies beneath."""
    differs = np.abs(rgb.astype(np.int16) - under.astype(np.int16)).max(axis=2) > rules.under_tolerance
    inside = inside & differs
    out = np.zeros((*inside.shape, 4), np.uint8)
    if inside.sum() < 4:
        return out
    centres, assign_flat, _ = quantise(rgb[inside], tolerance, min_colours, max_colours, rules.sample)
    assign = np.full(inside.shape, -1, np.int32)
    assign[inside] = assign_flat
    smoothed = np.where(inside, _majority(assign, len(centres)), -1)
    rgb_centres = cv2.cvtColor(centres.reshape(1, -1, 3).astype(np.uint8), cv2.COLOR_LAB2RGB).reshape(-1, 3)
    out[inside, :3] = rgb_centres[smoothed[inside]]
    # A colour class that is really the background is left to what lies beneath; drawn, it rings the object.
    beneath = _lab(np.median(under[inside], axis=0).reshape(1, 3))[0]
    background_classes = np.nonzero(np.linalg.norm(centres - beneath, axis=1) <= rules.under_class)[0]
    out[inside & ~np.isin(smoothed, background_classes), 3] = 255
    return out


def supersampling(shape: Tuple[int, int], rules: Trace) -> int:
    """How many times finer a crop of this shape is traced: as fine as rules allow within their pixel budget."""
    return max(1, min(rules.supersample, math.isqrt(rules.supersample_pixels // max(1, shape[0] * shape[1]))))


def _majority(assign: np.ndarray, n: int) -> np.ndarray:
    """Each pixel's most frequent class over its 3x3 neighbourhood (the first on a tie), one class at a time."""
    best = np.full(assign.shape, -1, np.int32)
    count = np.zeros(assign.shape, np.float32)
    for c in range(n):
        votes = cv2.boxFilter((assign == c).astype(np.float32), -1, (3, 3), normalize=False)
        more = votes > count
        best[more], count[more] = c, votes[more]
    return best


def _near(mask: np.ndarray, radius: float) -> np.ndarray:
    if not mask.any():
        return mask.copy()
    return cv2.distanceTransform((~mask).astype(np.uint8), cv2.DIST_L2, 3) <= radius


def _mixed_ends(pixels: np.ndarray, colours: np.ndarray, ends: List[int], paper: int, margin: float,
                distance: float) -> bool:
    """Whether most pixels lie on the sRGB segment between two of ends, within margin of neither unless that end
    is the paper: a fringe fades into the paper, while a colour this close to another drawn colour is that colour."""
    best = np.full(len(pixels), np.inf)
    for a, b in itertools.combinations(ends, 2):
        seg = colours[b] - colours[a]
        length = float(seg @ seg)
        if length < 1:
            continue
        t = (pixels - colours[a]) @ seg / length
        d = np.linalg.norm(pixels - colours[a] - np.clip(t, 0, 1)[:, None] * seg, axis=1)
        low = 0.0 if a == paper else margin
        best = np.minimum(best, np.where((t > low) & (t < 1 - margin), d, np.inf))
    return bool(np.median(best) <= distance)


def _solids(rgb: np.ndarray, masks: List[np.ndarray], colours: np.ndarray, scale: int, rules: Trace) -> List[int]:
    """The classes that are colours drawn, not the anti-aliased rims between them. A class with an interior a pixel
    wide is drawn; one without is a rim when its pixels are mixes of what is drawn and the paper (colours[-1]),
    taken from the colour farthest from the paper inwards."""
    n = len(masks)
    body = np.ones((2 * scale + 1,) * 2, np.uint8)
    hollow = [bool(m.any()) and not (cv2.erode(m.astype(np.uint8), body) > 0).any() for m in masks]
    solid = [c for c in range(n) if masks[c].any() and not hollow[c]]
    rng = np.random.default_rng(0)
    for c in sorted((c for c in range(n) if hollow[c]), key=lambda c: -np.linalg.norm(colours[c] - colours[n])):
        ys, xs = np.nonzero(masks[c])
        pick = rng.choice(len(ys), min(len(ys), rules.mix_sample), replace=False)
        pixels = rgb[ys[pick], xs[pick]].astype(float)
        if not _mixed_ends(pixels, colours, [n] + solid, n, rules.mix_margin, rules.mix_distance):
            solid.append(c)
    return solid


def _resolve_rims(rgb, under, assign, solid, colours, paper_near, scale: int, rules: Trace) -> np.ndarray:
    """Each rim pixel given to the end of the mix it lies on that it is nearer to (by coverage, as anti-aliasing
    drew it: past half, the drawn colour); -2 is the paper. A rim pixel no two ends near it explain goes to the
    nearest end."""
    out = assign.copy()
    rim = (assign >= 0) & ~np.isin(assign, solid)
    ys, xs = np.nonzero(rim)
    if not len(ys):
        return out
    radius = rules.rim_px * scale
    near = {c: _near(assign == c, radius)[ys, xs] for c in solid}
    near[-2] = paper_near[ys, xs]
    pixels = rgb[ys, xs].astype(float)
    paper = under[ys, xs].astype(float)

    def colour(c):
        return paper if c == -2 else np.broadcast_to(colours[c], pixels.shape)

    ends = solid + [-2]
    best_d, best_to = np.full(len(ys), np.inf), np.full(len(ys), -2, np.int32)
    for a, b in itertools.combinations(ends, 2):
        both = near[a] & near[b]
        if not both.any():
            continue
        ca, cb = colour(a)[both], colour(b)[both]
        seg = cb - ca
        t = np.clip(((pixels[both] - ca) * seg).sum(axis=1) / np.maximum((seg * seg).sum(axis=1), 1e-6), 0, 1)
        d = np.linalg.norm(pixels[both] - ca - t[:, None] * seg, axis=1)
        take = (d <= rules.mix_distance) & (d < best_d[both])
        idx = np.nonzero(both)[0][take]
        best_d[idx], best_to[idx] = d[take], np.where(t[take] >= 0.5, b, a)
    lost = ~np.isfinite(best_d)
    if lost.any():
        options = np.stack([np.linalg.norm(pixels[lost] - colour(c)[lost], axis=1) for c in ends])
        best_to[lost] = np.asarray(ends)[options.argmin(axis=0)]
    out[ys, xs] = best_to
    return out


def resolved_rgba(rgb: np.ndarray, under: np.ndarray, inside: np.ndarray, rules: Trace, tolerance: float,
                  min_colours: int, max_colours: int, scale: int) -> np.ndarray:
    """The region's crop in flat colours at scale times its resolution, with anti-aliasing resolved as it was drawn:
    a rim pixel is a mix of two colours (one may be what lies beneath) and takes the one it holds more of. Traced,
    the edges then lie where the original's are, to a fraction of a pixel; posterized as they are, rims become
    flat bands that thicken every stroke (by half again on small text)."""
    region = cv2.resize(inside.astype(np.uint8), None, fx=scale, fy=scale, interpolation=cv2.INTER_NEAREST) > 0
    rgb = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    under = cv2.resize(under, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    differs = np.abs(rgb.astype(np.int16) - under.astype(np.int16)).max(axis=2) > rules.under_tolerance
    inside = region & differs
    out = np.zeros((*inside.shape, 4), np.uint8)
    if inside.sum() < 4 * scale * scale:
        return out
    centres, assign_flat, _ = quantise(rgb[inside], tolerance, min_colours, max_colours, rules.sample)
    n = len(centres)
    assign = np.full(inside.shape, -1, np.int32)
    assign[inside] = assign_flat
    rgb_centres = cv2.cvtColor(centres.reshape(1, -1, 3).astype(np.uint8), cv2.COLOR_LAB2RGB).reshape(-1, 3)
    paper = np.median(under[region], axis=0)
    colours = np.vstack([rgb_centres, paper[None]]).astype(float)
    solid = _solids(rgb, [assign == c for c in range(n)], colours, scale, rules)
    paper_near = _near(~inside, rules.rim_px * scale)
    assign = _resolve_rims(rgb, under, assign, solid, colours[:n], paper_near, scale, rules)
    inside &= assign >= 0
    smoothed = np.where(inside, _majority(np.where(inside, assign, -1), n), -1)
    out[inside, :3] = rgb_centres[smoothed[inside]]
    background_classes = np.nonzero(np.linalg.norm(centres - _lab(paper.astype(np.uint8).reshape(1, 3))[0],
                                                    axis=1) <= rules.under_class)[0]
    out[inside & ~np.isin(smoothed, background_classes), 3] = 255
    return out


NUMBER = re.compile(r"-?(?:\d+\.?\d*|\.\d+)")
TRANSLATE = re.compile(r"translate\(\s*(-?[\d.]+)[ ,]+(-?[\d.]+)\s*\)")


def _scaled(text: str, factor: float) -> str:
    return NUMBER.sub(lambda m: f"{float(m.group()) * factor:.2f}".rstrip("0").rstrip("."), text)


def vectorize(rgba: np.ndarray, speckle: int, scale: int) -> List[etree._Element]:
    """Paths of rgba, traced at scale times the resolution they are drawn at."""
    if not rgba[:, :, 3].any():
        return []   # vtracer divides by zero on an all-transparent image
    # vtracer leaves transparent pixels out only when it meets enough of them on a few rows it samples; otherwise
    # it draws them, black. A transparent border makes it meet them whatever the image.
    rgba = np.pad(rgba, ((1, 1), (1, 1), (0, 0)))
    h, w = rgba.shape[:2]
    # Speckle is a side and the segment length a distance, in the pixels traced: both kept as drawn.
    cfg = vtracer.Config(hierarchical="stacked", mode="spline", filter_speckle=speckle * scale, color_precision=8,
                         layer_difference=1, corner_threshold=60, length_threshold=4.0 * scale, max_iterations=10,
                         splice_threshold=45, path_precision=2)
    svg = vtracer.convert_pixels(rgba.tobytes(), w, h, cfg)
    paths = path_elements(etree.fromstring(svg.encode()).findall(f".//{{{SVG}}}path"))
    for p in paths:
        moved = TRANSLATE.fullmatch(p.get("transform") or "translate(0,0)")
        p.set("transform", f"translate({float(moved.group(1)) - 1:g},{float(moved.group(2)) - 1:g})")
    if scale > 1:
        for p in paths:
            for name in ("d", "transform"):
                if p.get(name):
                    p.set(name, _scaled(p.get(name), 1 / scale))
    return paths


def render_paths(paths: List[etree._Element], width: int, height: int) -> np.ndarray:
    root = etree.Element(f"{{{SVG}}}svg", nsmap={None: SVG}, width=str(width), height=str(height),
                         viewBox=f"0 0 {width} {height}")
    for p in paths:
        root.append(p.__copy__())
    png = cairosvg.svg2png(bytestring=etree.tostring(root), output_width=width, output_height=height)
    return np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))


def path_elements(paths: List[etree._Element]) -> List[etree._Element]:
    out = []
    for p in paths:
        q = etree.Element(f"{{{SVG}}}path", d=p.get("d"), fill=p.get("fill"))
        if p.get("transform"):
            q.set("transform", p.get("transform"))
        out.append(q)
    return out


def png_data_uri(rgba: np.ndarray) -> str:
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
