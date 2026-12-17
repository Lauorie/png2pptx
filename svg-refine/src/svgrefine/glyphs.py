"""Where a label's glyphs probably are in the original. Used only to propose a refitted label."""
from __future__ import annotations

from typing import List, Optional, Tuple

import cv2
import numpy as np
from PIL import ImageColor
from skimage.color import lab2rgb, rgb2lab

from .config import Glyphs
from .svgdoc import Canvas

Box = Tuple[float, float, float, float]


def colour_of(value: Optional[str]) -> Optional[Tuple[int, int, int]]:
    """An SVG paint as RGB; None for none, gradients and patterns."""
    if not value or value.strip().startswith("url(") or value.strip() in {"none", "transparent"}:
        return None
    try:
        return ImageColor.getrgb(value.strip())[:3]
    except ValueError:
        return None


class Ink:
    """The original in CIELAB, searched for what is drawn in a given colour near an element."""

    def __init__(self, original: np.ndarray, rules: Glyphs):
        self.lab = rgb2lab(original).astype(np.float32)
        self.rules = rules
        self._turned: Optional[Ink] = None

    def _on_its_side(self) -> "Ink":
        """This original with rows and columns exchanged: a line that runs up the page runs along it there."""
        if self._turned is None:
            turned = Ink.__new__(Ink)
            turned.lab, turned.rules, turned._turned = np.ascontiguousarray(self.lab.transpose(1, 0, 2)), self.rules, self
            self._turned = turned
        return self._turned

    def _locate(self, template: np.ndarray, alpha: np.ndarray, at: Tuple[int, int],
                size_px: float) -> Optional[Tuple[int, int, int, int]]:
        """Where the original draws this label: the box, near where the model drew it, that best matches the label
        as the model shows it (template: RGB over the canvas from at, the label in the deployed face on what the
        model paints beneath it; alpha: the label's own), both blurred to the scale of a stroke so that the face
        does not matter, at a few widths."""
        rules = self.rules
        ys, xs = np.nonzero(alpha > 0)
        if not len(xs):
            return None
        tx0, ty0, tx1, ty1 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        shape = rgb2lab(template[ty0:ty1, tx0:tx1]).astype(np.float32)
        bx0, by0 = at[0] + tx0, at[1] + ty0
        h, w = self.lab.shape[:2]
        dx = rules.width_share * (tx1 - tx0) + rules.search_em * size_px
        dy = rules.search_em * size_px
        sx0, sy0 = max(0, int(bx0 - dx)), max(0, int(by0 - dy))
        sx1, sy1 = min(w, int(bx0 + (tx1 - tx0) + dx) + 1), min(h, int(by0 + (ty1 - ty0) + dy) + 1)
        sigma = max(0.5, rules.blur_em * size_px)
        area = cv2.GaussianBlur(self.lab[sy0:sy1, sx0:sx1], (0, 0), sigma)
        best = None
        for scale in np.linspace(1 - rules.width_share, 1 + rules.width_share, 5):
            sized = cv2.resize(shape, (max(1, round(shape.shape[1] * scale)), max(1, round(shape.shape[0] * scale))),
                               interpolation=cv2.INTER_AREA)
            if sized.shape[0] > area.shape[0] or sized.shape[1] > area.shape[1]:
                continue
            blurred = cv2.GaussianBlur(sized, (0, 0), sigma)
            fit = cv2.matchTemplate(area, blurred, cv2.TM_CCOEFF_NORMED)
            # Over flat colour the normalised correlation is 0/0: a place must vary like the label does.
            ones = np.ones(blurred.shape[:2], np.float32)
            energy = sum(cv2.matchTemplate(area[:, :, k] ** 2, ones, cv2.TM_CCORR)
                         - cv2.matchTemplate(area[:, :, k], ones, cv2.TM_CCORR) ** 2 / ones.size for k in range(3))
            fit[energy < rules.min_ink * float(((blurred - blurred.mean(axis=(0, 1))) ** 2).sum())] = -1
            _, value, _, (mx, my) = cv2.minMaxLoc(fit)
            if best is None or value > best[0]:
                best = (value, (sx0 + mx, sy0 + my, sx0 + mx + sized.shape[1], sy0 + my + sized.shape[0]))
        return best[1] if best is not None and best[0] >= rules.min_match else None

    def near(self, template: np.ndarray, alpha: np.ndarray, frame: Tuple[int, int, int, int], size_px: float,
             colour: Tuple[int, int, int], count: int, stretch: float,
             hint: Optional[Tuple[int, int, int, int]], turned: bool) -> Optional[Tuple[Tuple[int, int, int, int], np.ndarray, List[List[Tuple[int, int]]],
                                               Tuple[int, int, int]]]:
        """Box (canvas pixels) and mask (over frame, anti-aliased rim included) of a label's glyphs in the
        original: strokes of its colour where the label as the model shows it (template and alpha over frame)
        matches best, none taller than a line of it nor shaped like a rule. Searched in the whole original: a
        label may reach past the raster it sits on. With count > 1, also ways the label's count words may lie
        (their spans in canvas pixels): its glyphs, or everything along the line from where it matched up to
        stretch times the matched width (a label spread out further), each split at its count - 1 widest gaps. Last,
        the colour its glyphs are drawn in. A label turned a quarter is looked for as one along the page, in the
        original laid on its side: its line, and what lies further along it, run the way the search does."""
        if turned:
            found = self._on_its_side().near(np.ascontiguousarray(template.transpose(1, 0, 2)), np.ascontiguousarray(alpha.T),
                                             (frame[1], frame[0], frame[3], frame[2]), size_px, colour, count, stretch,
                                             None if hint is None else (hint[1], hint[0], hint[3], hint[2]), False)
            if found is None:
                return None
            (x0, y0, x1, y1), mask, spread, drawn = found
            return (y0, x0, y1, x1), np.ascontiguousarray(mask.T), spread, drawn
        where = hint or self._locate(template, alpha, frame[:2], size_px)
        if where is None:
            # No place matches the label as the model shows it (another face, a ground the model paints otherwise):
            # where the model wrote it is the one guess left, and strokes of its colour on that line are its glyphs.
            ys, xs = np.nonzero(alpha > 0)
            if not len(xs):
                return None
            where = (frame[0] + int(xs.min()), frame[1] + int(ys.min()), frame[0] + int(xs.max()) + 1,
                     frame[1] + int(ys.max()) + 1)
        h, w = self.lab.shape[:2]
        pad = self.rules.pad_em * size_px
        x0, y0, x1, y1 = where
        across = pad + self.rules.width_share * (x1 - x0)
        ahead = max(across, (stretch - 1) * (x1 - x0)) if count > 1 else across
        wx0, wy0 = max(0, int(x0 - across)), max(0, int(y0 - pad))
        wx1, wy1 = min(w, int(x1 + ahead) + 1), min(h, int(y1 + pad) + 1)
        area = self.lab[wy0:wy1, wx0:wx1]
        ring = np.concatenate([area[0], area[-1], area[:, 0], area[:, -1]])
        paper = np.median(ring, axis=0)
        target = rgb2lab(np.array([[colour]], np.uint8))[0, 0].astype(np.float32)
        # The model's colour is a guess like its face: one the paper hides is replaced by what the original draws
        # where the label matched, the colour farthest from the paper there.
        inside = self.lab[y0:y1, x0:x1].reshape(-1, 3)
        if len(inside):
            # The place of a label holds the label and the ground it is written on, most of it ground: that, not
            # what surrounds the window, is its paper (a label on a filled box has the box for paper, and around
            # the box lies something else again).
            paper = np.median(inside, axis=0)
        apart = np.linalg.norm(inside - paper, axis=1)
        if hint is not None and len(apart):
            # In a line read off the original the strokes' own colour is what stands furthest from the paper (the
            # rest of them is rim, mixed with it). The model's colour stays when that is it; else the model
            # guessed wrong and the strokes say.
            core = np.median(inside[apart >= np.quantile(apart, 1 - self.rules.ink_share ** 2)], axis=0)
            if np.linalg.norm(target - core) > self.rules.ink_delta_e / 2:
                target = core
        elif np.linalg.norm(target - paper) <= self.rules.ink_delta_e:
            target = np.median(inside[apart >= np.quantile(apart, 1 - self.rules.ink_share)], axis=0)
        to_target = np.linalg.norm(area - target, axis=2)
        # A stroke is nearer the label's colour than the paper's: on dark paper a dark label is otherwise paper.
        ink = (to_target <= self.rules.ink_delta_e) & (to_target < np.linalg.norm(area - paper, axis=2))
        _, labels, stats, _ = cv2.connectedComponentsWithStats(ink.astype(np.uint8), connectivity=8)
        boxes = [(x + wx0, y + wy0, x + wx0 + cw, y + wy0 + ch) for x, y, cw, ch, _ in stats]
        # Glyphs sit on the line (their middles within it), are no taller than a line, and are not rules. The match
        # fixes the line roughly (it is of the label as the model wrote it, in another face and size); the glyphs
        # found on it fix it exactly, its height as well as its ends: a match a little short or high leaves out the
        # glyphs whose middles lie outside it, and with them every word past the gap they leave.
        def on(top: float, bottom: float) -> List[int]:
            return [c for c in range(1, len(stats)) if top <= (boxes[c][1] + boxes[c][3]) / 2 <= bottom
                    and boxes[c][1] >= top - pad and boxes[c][3] <= bottom + pad
                    and stats[c, 3] <= self.rules.max_height_em * size_px
                    and not (stats[c, 3] < self.rules.rule_em * size_px and stats[c, 2] > size_px)]

        if hint is not None:
            # A line read off the original is the label's place itself: the strokes whose middles lie in it are
            # its glyphs, whatever size the model wrote it in.
            # ... and that reach no further out of it than a tail or an accent does: a frame around the label, in
            # the label's colour, has its middle there too.
            # A place made of several lines read is as high as all of them: the size the label is written in
            # bounds the reach too. And what passes the place on two opposite sides goes around it, or under it.
            out = self.rules.pad_em * min(x1 - x0, y1 - y0, size_px)
            chosen = [c for c in range(1, len(stats)) if x0 <= (boxes[c][0] + boxes[c][2]) / 2 <= x1
                      and y0 <= (boxes[c][1] + boxes[c][3]) / 2 <= y1
                      and boxes[c][0] >= x0 - out and boxes[c][1] >= y0 - out
                      and boxes[c][2] <= x1 + out and boxes[c][3] <= y1 + out
                      and not (boxes[c][0] < x0 - 2 and boxes[c][2] > x1 + 2)
                      and not (boxes[c][1] < y0 - 2 and boxes[c][3] > y1 + 2)]
            if not chosen:
                return None
            return self._found(chosen, [c for c in chosen], boxes, labels, area, (wx0, wy0, wx1, wy1), frame, count,
                               x0, x0 + stretch * (x1 - x0), 0.0, target)
        on_line = on(y0, y1)
        chosen = [c for c in on_line if boxes[c][0] >= x0 - pad and boxes[c][2] <= x1 + pad]
        if not chosen:
            return None
        top, bottom = min(boxes[c][1] for c in chosen), max(boxes[c][3] for c in chosen)
        on_line = on(top, bottom)
        chosen = [c for c in on_line if boxes[c][0] >= x0 - pad and boxes[c][2] <= x1 + pad]
        # As tall as its glyphs stand, the label as the model shows it is this long: what lies further along the
        # line than that (a legend's swatch, the end of a leader, the next label) is not of it, however near.
        ys, xs = np.nonzero(alpha > 0)
        shown_height = max(1, int(ys.max() - ys.min() + 1))
        longest = (1 + self.rules.width_share) * (xs.max() - xs.min() + 1) * max(1, bottom - top) / shown_height
        while True:
            ux0, ux1 = min(boxes[c][0] for c in chosen), max(boxes[c][2] for c in chosen)
            near = [(max(boxes[c][0] - ux1, ux0 - boxes[c][2]), c) for c in on_line if c not in chosen]
            near = [(gap, c) for gap, c in near
                    if gap <= pad and max(ux1, boxes[c][2]) - min(ux0, boxes[c][0]) <= max(longest, x1 - x0)]
            if not near:
                break
            chosen.append(min(near)[1])
        return self._found(chosen, on_line, boxes, labels, area, (wx0, wy0, wx1, wy1), frame, count, x0,
                           x0 + stretch * (x1 - x0), pad, target)

    def _found(self, chosen: List[int], on_line: List[int], boxes: List[Tuple[int, int, int, int]], labels: np.ndarray,
               area: np.ndarray, window: Tuple[int, int, int, int], frame: Tuple[int, int, int, int], count: int,
               start: float, limit: float, pad: float, target: np.ndarray):
        wx0, wy0, wx1, wy1 = window
        h, w = self.lab.shape[:2]
        spread = []
        if count > 1:
            ahead_pieces = [c for c in on_line if boxes[c][0] >= start - pad and boxes[c][2] <= limit]
            for pieces in (chosen, ahead_pieces):
                spans = _split([(boxes[c][0], boxes[c][2]) for c in pieces], count)
                if spans and spans not in spread:
                    spread.append(spans)
        box = (min(boxes[c][0] for c in chosen), min(boxes[c][1] for c in chosen),
               max(boxes[c][2] for c in chosen), max(boxes[c][3] for c in chosen))
        full = np.zeros((h, w), bool)
        full[wy0:wy1, wx0:wx1] = cv2.dilate(np.isin(labels, chosen).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        fx0, fy0, fx1, fy1 = frame
        # The colour the strokes are drawn in is their core's: their rim is mixed with the paper.
        strokes = area[np.isin(labels, chosen)]
        core = strokes[np.linalg.norm(strokes - target, axis=1) <= self.rules.ink_delta_e / 2]
        drawn = lab2rgb(np.median(core if len(core) else strokes, axis=0).reshape(1, 1, 3))[0, 0]
        return box, full[fy0:fy1, fx0:fx1], spread, tuple(int(round(v * 255)) for v in drawn)


def to_local(box_px, canvas: Canvas, matrix: np.ndarray) -> Box:
    """A pixel box in the coordinates of an element whose user space maps to the canvas by matrix: the box
    around its corners there (exact for turns by right angles)."""
    inverse = np.linalg.inv(matrix)
    corners = [(box_px[0], box_px[1]), (box_px[2], box_px[1]), (box_px[0], box_px[3]), (box_px[2], box_px[3])]
    points = np.array([inverse @ np.array([*canvas.to_units(x, y), 1.0]) for x, y in corners])
    return float(points[:, 0].min()), float(points[:, 1].min()), float(points[:, 0].max()), float(points[:, 1].max())


def _split(pieces: List[Tuple[int, int]], count: int) -> Optional[List[Tuple[int, int]]]:
    """Horizontal extents of pieces (overlapping ones joined) split into count words at the count - 1 widest gaps."""
    runs: List[List[int]] = []
    for a, b in sorted(pieces):
        if runs and a <= runs[-1][1]:
            runs[-1][1] = max(runs[-1][1], b)
        else:
            runs.append([a, b])
    if len(runs) < count:
        return None
    widest = sorted(range(len(runs) - 1), key=lambda i: runs[i + 1][0] - runs[i][1], reverse=True)[:count - 1]
    cuts = [0] + sorted(i + 1 for i in widest) + [len(runs)]
    return [(int(runs[a][0]), int(runs[b - 1][1])) for a, b in zip(cuts, cuts[1:], strict=False)]
