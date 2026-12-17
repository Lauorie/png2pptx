"""Measured bounds of the two approximate text rows (review round 1, T12): ``text.text-length`` and ``text.text-path-curved``.

Both rows place characters by the tabulated advances of Arial / Times New Roman / Courier New (``svgpptx.text_metrics``).
A real layout engine also kerns ("Te", "AV", "To", "Wa") and other faces have other advances, so the two rows are
off by the difference. This module measures that difference against Chromium over a probe set that is meant to
hurt: kerned pairs, faces without a table, three sizes. ``python -m`` is not needed: ``test_text_bounds`` runs it.

On the measuring machine Verdana and Georgia are not installed: Chromium draws both in its default serif face (the
widths of Times New Roman), so those two columns measure "a face the converter has no table for", not the real
Verdana and Georgia.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Dict, List, Sequence, Tuple

from lxml import etree

from features.chromium_text_probes import measure
from features.textkit import Box, boxes

Convert = Callable[[str], etree._Element]

KERNED = ("Te", "AV", "To", "Wa", "Tea Table", "AVATAR WAVE", "Year To Date Total", "Hello world", "illicit fjord")
CJK = ("中文标题文字", "数据 2024 年")
TABULATED = ("Arial", "Times New Roman", "Courier New")
UNTABULATED = ("Verdana", "Georgia", "DejaVu Sans", "Noto Sans CJK SC")
SIZES = (12, 20, 36)
CURVED_LABELS = ("Tea Table To Wave", "AVATAR WAVE", "Year To Date Total", "illicit fjord")   # at least two words or a long word: several pieces


@dataclass(frozen=True)
class Deviation:
    """One measurement: how far the converter's layout is from Chromium's, in px and in em of the font size."""

    label: str
    face: str
    size: int
    px: float

    @property
    def em(self) -> float:
        return self.px / self.size


def _labels(face: str, labels: Sequence[str]) -> Sequence[str]:
    return tuple(labels) + CJK if "CJK" in face else tuple(labels)


def text_length_deviations(convert: Convert, faces: Sequence[str]) -> List[Deviation]:
    """For every probe: |Chromium's natural advance - the advance the converter assumed| = how far the end of a ``textLength`` text is off.

    The converter writes ``spc = (textLength - assumed advance) / gaps``; drawn with the real face the text is
    ``real advance + gaps * spc`` long, so its last character is off by exactly the difference of the two advances.
    """
    cases = [(label, face, size) for face in faces for size in SIZES for label in _labels(face, KERNED)]
    natural = measure([f'<text x="10" y="100" font-size="{size}" font-family="{face}">{label}</text>' for label, face, size in cases])
    found: List[Deviation] = []
    for (label, face, size), chromium in zip(cases, natural, strict=True):
        stated = round(len(label) * size * 1.2, 2)
        box = boxes(convert(f'<text x="10" y="100" font-size="{size}" font-family="{face}" textLength="{stated}">{label}</text>'))[0]
        gaps = sum((run.spacing or 0) / 100 / 0.75 * len(run.text) for run in box.runs)   # spc is in hundredths of a point, after every character of the run
        real = float(chromium["end"][-1]) - float(chromium["x"][0])   # type: ignore[index]
        found.append(Deviation(label, face, size, abs(real - (stated - gaps))))
    return found


def _arc(size: int) -> str:
    radius = 7 * size   # the same curvature in em at every size: a half circle 22 em long
    return f'<path id="p" d="M{200 - radius} 280 A{radius} {radius} 0 0 1 {200 + radius} 280" fill="none"/>'


def curved_deviations(convert: Convert, faces: Sequence[str]) -> List[Deviation]:
    """For every probe: the largest distance between where a piece starts and where Chromium starts that character on the arc."""
    cases = [(label, face, size) for face in faces for size in SIZES for label in _labels(face, CURVED_LABELS)]
    bodies = [f'{_arc(size)}<text font-size="{size}" font-family="{face}"><textPath href="#p">{label}</textPath></text>' for label, face, size in cases]
    found: List[Deviation] = []
    for (label, face, size), body, chromium in zip(cases, bodies, measure(bodies), strict=True):
        pieces: Dict[int, Box] = {}
        for piece in boxes(convert(body)):
            pieces[_index(label, piece.text, pieces)] = piece
        assert "".join(pieces[index].text for index in sorted(pieces)) == label, (label, face, size)
        worst = 0.0
        for index, piece in pieces.items():
            x, y = piece.anchor_point("start", size)
            worst = max(worst, math.hypot(x - float(chromium["x"][index]), y - float(chromium["y"][index])))   # type: ignore[index]
        found.append(Deviation(label, face, size, worst))
    return found


def _index(label: str, piece: str, taken: Dict[int, Box]) -> int:
    """The index in the label of the first character of a piece (pieces of equal text are told apart by order of appearance)."""
    start = -1
    while True:
        start = label.index(piece, start + 1)
        if start not in taken:
            return start


def worst(found: Sequence[Deviation]) -> Tuple[float, float, Deviation]:
    """(largest px, largest em, the measurement with the largest em)."""
    top = max(found, key=lambda item: item.em)
    return max(item.px for item in found), top.em, top
