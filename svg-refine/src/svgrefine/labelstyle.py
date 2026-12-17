"""Which version of a label is written: how each fits the original's glyphs of it, and the one weight and kind of
face for all the labels the model named one style for."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .config import Fidelity, Glyphs

GLYPH_RIM = 2    # glyphs.Ink.near grows the glyphs it returns by this much


def variant_of(action: str) -> str:
    return action if action.startswith(("reweighted", "face-")) else "named"


def misfit_of(drawn: np.ndarray, glyphs: np.ndarray, ink: float, sigma: float) -> Tuple[float, float, float]:
    """What the fidelity standard, blurred to a stroke, does not tell apart on a label: its weight (the original's
    ink against its own, in logs, signed), its size (height against the glyphs', in logs: fitted to their length, another kind of
    face comes out taller or shorter) and how its ink is spread along the line (1 - correlation of the two, summed
    across the line and blurred by sigma: another face with other letter widths puts the letters elsewhere)."""
    if not drawn.any():
        return (np.inf, np.inf, 1.0)
    tall = [np.nonzero(m.any(axis=1))[0] for m in (drawn, glyphs)]
    heights = (tall[0][-1] - tall[0][0] + 1, max(1, tall[1][-1] - tall[1][0] + 1 - 2 * GLYPH_RIM))
    profiles = [cv2.GaussianBlur(m.sum(axis=0, dtype=np.float32).reshape(1, -1), (0, 0), max(0.5, sigma)).ravel()
                for m in (drawn, glyphs)]
    spread = [p - p.mean() for p in profiles]
    norm = float(np.linalg.norm(spread[0]) * np.linalg.norm(spread[1]))
    alike = float(spread[0] @ spread[1]) / norm if norm > 0 else 0.0
    return (float(np.log(max(ink, 1e-3))), abs(float(np.log(heights[0] / heights[1]))), 1.0 - alike)


def cost(misfit, usual: Optional[float]) -> float:
    """Every renderer draws type a little heavier or lighter than the next, the same for all the labels of a figure:
    a label's weight is off by how far it is from the weight usual on the slide (None: not yet known, taken as
    the original's), where against the original's ink the labels would all be off, and all look too light."""
    return abs(misfit[0] - (usual or 0.0)) + misfit[1] + misfit[2]


def fits(trial, rules: Glyphs, usual: Optional[float]) -> bool:
    return (usual is None or abs(trial.misfit[0] - usual) <= rules.weight_tolerance) \
        and trial.misfit[1] <= rules.height_tolerance


def chosen_label(passing: List, standard: Fidelity, rules: Glyphs, usual: Optional[float]) -> Optional[object]:
    """Of the versions of a label that pass, the one that fits the original's glyphs best; one in another weight or
    kind of face than the model named only when it fits better by a margin, the model's word standing otherwise."""
    if not passing:
        return None

    def order(t) -> Tuple[bool, float]:
        return (t.result.passes(standard) and t.present >= standard.min_share, -cost(t.misfit, usual))

    named = [t for t in passing if variant_of(t.action) == "named"]
    best = max(passing, key=order)
    if not named or best in named:
        return best
    own = max(named, key=order)
    better = cost(best.misfit, usual) < cost(own.misfit, usual) - rules.other_face_margin
    return best if order(best)[0] > order(own)[0] or better else own


def _reproducing(d, standard: Fidelity) -> Dict[str, List]:
    """The misfits of the versions of a label that reproduce the original, by variant."""
    found: Dict[str, List] = {}
    for action, s in d.score.items():
        if "misfit" in s and s["share"] >= standard.min_share and s.get("present", 1.0) >= standard.min_share:
            found.setdefault(variant_of(action), []).append(s["misfit"])
    return found


def _faithful_weight(d, standard: Fidelity) -> Optional[float]:
    """The weight of the version of a label that passes the standard: the one the model named when one of those
    does, so that where the model's weight is visibly not the original's the label speaks for the weight that is."""
    passing: Dict[str, List[float]] = {}
    for action, s in d.score.items():
        if "misfit" in s and s["share"] >= standard.min_share and s.get("present", 1.0) >= standard.min_share \
                and s["flaw"] <= standard.text_max_flaw_px:
            passing.setdefault(variant_of(action), []).append(float(s["misfit"][0]))
    if not passing:
        return None
    return min(passing["named"] if "named" in passing else [w for ws in passing.values() for w in ws], key=abs)


def agreed_styles(decisions: Dict[int, object], standard: Fidelity, rules: Glyphs) -> Tuple[Dict[int, str], float]:
    """Labels the model named one style for are set in one in the original: which weight and kind of face that is
    is settled over all of them together, each label alone being little evidence (one comes out bold and the next
    not). The weight usual on the slide is the median, over all its labels, of that of the version that passes the
    standard, the model's first: the model is right about most labels, so that is the renderer's offset. Per label and
    variant, the cost of its best version that reproduces the original; per style, the variant with the lowest
    median, the model's own unless another is lower by the margin. Returns the variant per label and that weight."""
    labels = [d for d in decisions.values() if d.is_text]
    heard = {d.index: _reproducing(d, standard) for d in labels}
    weights = [w for w in (_faithful_weight(d, standard) for d in labels) if w is not None]
    usual = float(np.median(weights)) if weights else 0.0
    groups: Dict[tuple, List] = {}
    for d in labels:
        if d.style is not None:
            groups.setdefault(d.style, []).append(d)
    agreed: Dict[int, str] = {}
    for members in groups.values():
        # a label with nothing that reproduces it says nothing
        costs = [{v: min(cost(m, usual) for m in ms) for v, ms in heard[d.index].items()} for d in members if heard[d.index]]
        medians = {v: float(np.median([own.get(v, np.inf) for own in costs])) for v in {v for own in costs for v in own}}
        best = min(medians, key=medians.get) if medians else "named"
        chosen = best if medians and medians[best] < medians.get("named", np.inf) - rules.other_face_margin else "named"
        for d in members:
            agreed[d.index] = chosen
    return agreed, usual
