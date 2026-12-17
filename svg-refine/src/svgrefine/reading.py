"""Where the original writes its text: lines read off it by a text detector, and which of them each label of the
model's is. The model says what a label reads and roughly where; the detector says exactly where a line of text
stands. A label's glyphs are then looked for in its line's box instead of around the model's guess."""
from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, List, Mapping, Tuple

import numpy as np

from .config import Reader

logger = logging.getLogger(__name__)
Box = Tuple[int, int, int, int]


@dataclass(frozen=True)
class Line:
    box: Box
    text: str
    confidence: float


Read = Callable[[Mapping[str, Any], np.ndarray], List[Line]]
READERS: Dict[str, Read] = {}


def register(name: str) -> Callable[[Read], Read]:
    def add(fn: Read) -> Read:
        READERS[name] = fn
        return fn
    return add


def reader(name: str) -> Read:
    if name not in READERS:
        raise KeyError(f"unknown reader {name!r}; registered: {sorted(READERS)}")
    return READERS[name]


@register("none")
def _none(params: Mapping[str, Any], rgb: np.ndarray) -> List[Line]:
    return []


@register("rapidocr")
def _rapidocr(params: Mapping[str, Any], rgb: np.ndarray) -> List[Line]:
    from rapidocr_onnxruntime import RapidOCR

    found, _ = RapidOCR(**params)(np.ascontiguousarray(rgb[:, :, ::-1]))
    lines = []
    for quad, text, confidence in found or []:
        points = np.array(quad, np.float32)
        x0, y0 = np.floor(points.min(axis=0)).astype(int)
        x1, y1 = np.ceil(points.max(axis=0)).astype(int)
        lines.append(Line((int(x0), int(y0), int(x1), int(y1)), text, float(confidence)))
    return lines


_DASHES = str.maketrans({c: "-" for c in "\u2010\u2011\u2012\u2013\u2014\u2212"})


def _plain(text: str) -> str:
    """Text as a detector may read it: no spaces, no accents, one kind of dash, one case."""
    bare = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return "".join(bare.translate(_DASHES).split()).casefold()


def _centre(box: Box) -> Tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def _part(box: Box, start: int, stop: int, length: int) -> Box:
    """The part of a line's box its characters start..stop take, all characters taken as wide as one another,
    along the box's longer side."""
    x0, y0, x1, y1 = box
    if length <= 1 or (start == 0 and stop == length):
        return box
    if y1 - y0 > x1 - x0:
        return x0, int(round(y0 + (y1 - y0) * start / length)), x1, int(round(y0 + (y1 - y0) * stop / length))
    return int(round(x0 + (x1 - x0) * start / length)), y0, int(round(x0 + (x1 - x0) * stop / length)), y1


def _joined(lines: List[Line], plain: List[str], rules: Reader) -> List[Tuple[List[int], str, Box]]:
    """Lines that stand as one label read in pieces: two or three in a row, one above another or side by side, no
    further apart than rules.piece_gap (along a line) or rules.piece_reach (lines) of their height, overlapping
    across by half. Their indices in reading
    order, what they read together, and the box about them."""
    def after(a: Box, b: Box, axis: int) -> bool:
        other = 1 - axis
        height = min(a[3] - a[1], b[3] - b[1])
        gap = b[axis] - a[axis + 2]
        across = min(a[other + 2], b[other + 2]) - max(a[other], b[other])
        # Words of one label stand apart along the line (a number, then what is said of it); lines of one label
        # stand close one above another.
        far = (rules.piece_gap if axis == 0 else rules.piece_reach) * height
        return -rules.piece_reach * height <= gap <= far and across >= 0.5 * min(
            a[other + 2] - a[other], b[other + 2] - b[other])

    good = [j for j, line in enumerate(lines) if line.confidence >= rules.min_confidence and plain[j]]
    out = []
    for axis in (0, 1):
        pairs = [(i, j) for i in good for j in good if i != j and after(lines[i].box, lines[j].box, axis)]
        rows = [[i, j] for i, j in pairs] + [[i, j, k] for i, j in pairs for j2, k in pairs if j2 == j and k != i]
        for row in rows:
            boxes = [lines[j].box for j in row]
            out.append((row, "".join(plain[j] for j in row), (min(b[0] for b in boxes), min(b[1] for b in boxes),
                                                               max(b[2] for b in boxes), max(b[3] for b in boxes))))
    return out


def _reaching(part: Box, text: str, spans: List[Tuple[int, int, int]], lines: List[Line], plain: List[str],
              shape: Tuple[int, int], rules: Reader) -> Box:
    """The place of a label whose first or last words the detector did not read (a number set in another weight,
    apart from what it numbers): the lines read, and on the side of the unread words as far as they may stand,
    their width and rules.piece_gap of the line's height, short of the next line read. Whatever of the label's
    strokes stand there are found in it; the place of a label wholly read stays. So does that of a label read
    short of letters within a word: a word's letters stand together, and those are in the line misread, not
    beside it, where something else stands (the icon a legend's entry begins with)."""
    x0, y0, x1, y1 = part
    wanted = _plain(text)
    words = set(np.cumsum([0] + [len(_plain(word)) for word in text.split()]).tolist())
    read = "".join(plain[j][start:stop] for j, start, stop in spans)
    blocks = [b for b in SequenceMatcher(None, wanted, read, autojunk=False).get_matching_blocks() if b.size]
    if not blocks or len(wanted) <= len(read) or y1 - y0 > x1 - x0:
        return part
    before = blocks[0].a - blocks[0].b if blocks[0].a in words else 0
    after = (len(wanted) - blocks[-1].a - blocks[-1].size) - (len(read) - blocks[-1].b - blocks[-1].size)
    after = after if blocks[-1].a + blocks[-1].size in words else 0
    each = (x1 - x0) / len(read)
    mine = {j for j, _, _ in spans}
    beside = [line.box for j, line in enumerate(lines) if j not in mine and line.box[1] < y1 and line.box[3] > y0]
    if before > 0:
        x0 = max([int(x0 - before * each - rules.piece_gap * (y1 - y0)), 0] + [b[2] for b in beside if b[2] <= x0])
    if after > 0:
        x1 = min([int(x1 + after * each + rules.piece_gap * (y1 - y0)) + 1, shape[1]] + [b[0] for b in beside if b[0] >= x1])
    return x0, y0, x1, y1


def located(lines: List[Line], labels: Mapping[int, Tuple[str, Box]], shape: Tuple[int, int],
            rules: Reader) -> Dict[int, Box]:
    """For each label (what it reads, the box the model gives it) the box of the line, or part of a line, that
    reads the same nearest it. Each stretch of a line is one label's; the best matches take theirs first."""
    reach = rules.reach * float(np.hypot(*shape))
    plain = [_plain(line.text) for line in lines]
    joined = _joined(lines, plain, rules)
    candidates = []
    for i, (text, box) in labels.items():
        wanted = _plain(text)
        if not wanted:
            continue
        cx, cy = _centre(box)
        for j, line in enumerate(lines):
            if line.confidence < rules.min_confidence or not plain[j]:
                continue
            width = min(len(wanted), len(plain[j]))
            for start in range(len(plain[j]) - width + 1):
                part = _part(line.box, start, start + width, len(plain[j]))
                px, py = _centre(part)
                # Off the label by as much as the part is long is no distance: the model sets a label anywhere
                # along its line.
                away = float(np.hypot(max(0.0, abs(px - cx) - (part[2] - part[0]) / 2),
                                      max(0.0, abs(py - cy) - (part[3] - part[1]) / 2)))
                if away > reach:
                    continue
                matcher = SequenceMatcher(None, wanted, plain[j][start:start + width], autojunk=False)
                if matcher.quick_ratio() < rules.min_similarity:
                    continue
                same = sum(block.size for block in matcher.get_matching_blocks()) / max(len(wanted), width)
                if same < rules.min_similarity or (len(wanted) <= rules.exact_below and same < 1):
                    continue
                # What reads more of a line takes it before what reads less: a letter standing alone elsewhere is
                # no reason to take one out of a word.
                candidates.append(((same - rules.distance_weight * away / reach) * width / len(plain[j]), i,
                                   [(j, start, start + width)], part))
        for row, read, about in joined:          # a label read in pieces, wherever within reach it stands
            px, py = _centre(about)
            away = float(np.hypot(max(0.0, abs(px - cx) - (about[2] - about[0]) / 2),
                                  max(0.0, abs(py - cy) - (about[3] - about[1]) / 2)))
            if away > reach:
                continue
            matcher = SequenceMatcher(None, wanted, read, autojunk=False)
            same = sum(block.size for block in matcher.get_matching_blocks()) / max(len(wanted), len(read))
            if same < rules.min_similarity or (len(wanted) <= rules.exact_below and same < 1):
                continue
            candidates.append((same - rules.distance_weight * away / reach, i, [(j, 0, len(plain[j])) for j in row], about))
    out: Dict[int, Box] = {}
    used: Dict[int, List[Tuple[int, int]]] = {}
    taken: Dict[int, List[Tuple[int, int, int]]] = {}
    for _, i, spans, part in sorted(candidates, key=lambda c: -c[0]):
        if i in out or any(start < b and a < stop for j, start, stop in spans for a, b in used.get(j, [])):
            continue
        out[i] = part
        taken[i] = spans
        for j, start, stop in spans:
            used.setdefault(j, []).append((start, stop))
    for i, part in list(out.items()):
        out[i] = _reaching(part, labels[i][0], taken[i], lines, plain, shape, rules)
    # A label the detector read in pieces (a formula: its letters, its index, its value each a line of their own)
    # is the pieces that stand in the box the model gives it, when together they read like it.
    pieced = []
    for i, (text, box) in labels.items():
        wanted = _plain(text)
        if i in out or not wanted:
            continue
        grow = rules.piece_reach * min(box[2] - box[0], box[3] - box[1])
        inside = [j for j, line in enumerate(lines) if line.confidence >= rules.min_confidence and plain[j]
                  and j not in used and box[0] - grow <= _centre(line.box)[0] <= box[2] + grow
                  and box[1] - grow <= _centre(line.box)[1] <= box[3] + grow]
        if not inside:
            continue
        same = 0.0
        for axis in (0, 1):                 # pieces side by side, or one above another
            read = "".join(plain[j] for j in sorted(inside, key=lambda j: lines[j].box[axis]))  # noqa: B023
            matcher = SequenceMatcher(None, wanted, read, autojunk=False)
            same = max(same, sum(block.size for block in matcher.get_matching_blocks()) / max(len(wanted), len(read)))
        if same >= rules.piece_similarity:
            pieced.append((same, i, inside))
    for _, i, inside in sorted(pieced, key=lambda c: -c[0]):     # the best matches take their pieces first
        if any(j in used for j in inside):
            continue
        out[i] = (min(lines[j].box[0] for j in inside), min(lines[j].box[1] for j in inside),
                  max(lines[j].box[2] for j in inside), max(lines[j].box[3] for j in inside))
        for j in inside:
            used.setdefault(j, []).append((0, len(plain[j])))
    logger.info("reader: lines %d, labels %d, located %d", len(lines), len(labels), len(out))
    return out


def repeated(labels: Mapping[int, Tuple[str, Box]], found: Mapping[int, Box]) -> List[int]:
    """Labels the model wrote twice: one that has no place of its own, reads as a placed label does and stands
    where a placed label is. The original has nothing left there for it to be."""
    out = []
    for i, (text, box) in labels.items():
        wanted = _plain(text)
        if i in found or not wanted:
            continue
        cx, cy = _centre(box)
        twin = any(j != i and _plain(labels[j][0]) == wanted for j in found)
        if twin and any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in found.values()):
            out.append(i)
    return out
