"""Text recall and text-box overlap between an SVG and its PPTX."""
from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from .facts import Box, TextFact


# Invisible directional controls: the converter stores a bidi override as such characters around the logical text.
BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def _visible(text: str) -> str:
    """NFKC without the invisible directional controls."""
    return "".join(ch for ch in unicodedata.normalize("NFKC", text) if ch not in BIDI_CONTROLS)


def normalise(text: str) -> str:
    """NFKC with every white-space character and every invisible directional control removed."""
    return "".join(ch for ch in _visible(text) if not ch.isspace())


@dataclass(frozen=True)
class RecallReport:
    """How much of the SVG's text is found in the PPTX's native text."""

    recall: float                  # matched characters / SVG characters (1.0 when the SVG has none)
    svg_chars: int
    missing: Tuple[str, ...]       # SVG texts that were not found whole


def _cover(target: str, pool: List[str], used: List[bool]) -> Optional[List[int]]:
    """Indexes of unused pool strings that concatenate to ``target`` (depth-first, longest piece first)."""
    if not target:
        return []
    candidates = sorted((index for index, piece in enumerate(pool) if not used[index] and piece and target.startswith(piece)),
                        key=lambda index: -len(pool[index]))
    for index in candidates:
        used[index] = True
        rest = _cover(target[len(pool[index]):], pool, used)
        if rest is not None:
            return [index, *rest]
        used[index] = False
    return None


def text_recall(svg_texts: Sequence[str], pptx_texts: Sequence[str]) -> RecallReport:
    """Match every SVG text against the PPTX text boxes.

    A text counts as found when it equals one unused PPTX text or the concatenation
    of several unused ones (a text split into lines or runs); a PPTX text is used
    once. Texts not found whole get credit only for characters still unused anywhere.
    """
    wanted = [normalise(text) for text in svg_texts]
    wanted = [text for text in wanted if text]
    pool = [normalise(text) for text in pptx_texts]
    used = [False] * len(pool)
    total = sum(len(text) for text in wanted)
    matched, missing = 0, []
    for text in sorted(wanted, key=len, reverse=True):
        if _cover(text, pool, used) is not None:
            matched += len(text)
        else:
            missing.append(text)
    if missing:
        spare = Counter("".join(piece for piece, taken in zip(pool, used) if not taken))
        for text in missing:
            need = Counter(text)
            credit = sum(min(count, spare[ch]) for ch, count in need.items())
            for ch, count in need.items():
                spare[ch] -= min(count, spare[ch])
            matched += credit
    return RecallReport(recall=matched / total if total else 1.0, svg_chars=total, missing=tuple(missing))


def _spaced(text: str) -> str:
    """NFKC with every run of white space (including no-break spaces) collapsed to one space."""
    return " ".join(_visible(text).split())


@dataclass(frozen=True)
class SpacingReport:
    """Whether the spaces between words survived (text recall ignores white space and cannot see this)."""

    boundaries: int                # word boundaries inside single SVG lines
    kept: int                      # ... found with their space in one PPTX paragraph line
    glued: Tuple[str, ...]         # "left|right" pairs found only with the space missing
    unknown: int                   # neither form found in one line (the line was split, or the text is missing)


def spacing_report(svg_lines: Sequence[str], pptx_lines: Sequence[str]) -> SpacingReport:
    """Check every space between two words of an SVG line against the PPTX paragraph lines."""
    haystack = [_spaced(line) for line in pptx_lines]
    boundaries = kept = unknown = 0
    glued: List[str] = []
    for line in svg_lines:
        words = _spaced(line).split(" ")
        for left, right in zip(words, words[1:]):
            boundaries += 1
            if any(f"{left} {right}" in candidate for candidate in haystack):
                kept += 1
            elif any(f"{left}{right}" in candidate for candidate in haystack):
                glued.append(f"{left}|{right}")
            else:
                unknown += 1
    return SpacingReport(boundaries, kept, tuple(glued), unknown)


def box_iou(a: Box, b: Box) -> float:
    """Intersection over union of two boxes (0 when either is empty)."""
    width = min(a[2], b[2]) - max(a[0], b[0])
    height = min(a[3], b[3]) - max(a[1], b[1])
    if width <= 0 or height <= 0:
        return 0.0
    intersection = width * height
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    return intersection / union if union > 0 else 0.0


def _union(boxes: Sequence[Box]) -> Box:
    return (min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes))


def match_boxes(svg: Sequence[TextFact], pptx: Sequence[TextFact]) -> List[float]:
    """IoU for every SVG text against the PPTX box(es) carrying the same characters.

    A text split over several PPTX boxes is compared with the union of their
    boxes; a text with no counterpart scores 0. When several unused PPTX boxes
    hold the same characters the one overlapping best is taken.
    """
    pool = [normalise(fact.text) for fact in pptx]
    used = [False] * len(pool)
    scores: List[float] = []
    for fact in sorted(svg, key=lambda item: -len(normalise(item.text))):
        target = normalise(fact.text)
        if not target:
            continue
        same = [index for index, piece in enumerate(pool) if not used[index] and piece == target]
        if same:
            best = max(same, key=lambda index: box_iou(fact.bbox, pptx[index].bbox))
            used[best] = True
            scores.append(box_iou(fact.bbox, pptx[best].bbox))
            continue
        cover = _cover(target, pool, used)
        scores.append(box_iou(fact.bbox, _union([pptx[index].bbox for index in cover])) if cover else 0.0)
    return scores
