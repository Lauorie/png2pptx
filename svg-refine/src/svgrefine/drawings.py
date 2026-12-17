"""Drawings: what the model drew out of several shapes as one thing (an icon, a diagram of a molecule), held to
the standard as one thing.

Each element is judged alone and, a thin one, at the scale of its stroke; a drawing of many small shapes can pass
shape by shape and still not be the original's drawing (lines that join other points, a part left out). A
drawing is not edited shape by shape either: where the slide's rendering of it fails the plain standard, the
whole of it is shown as the original's pixels.
"""
from __future__ import annotations

from typing import Dict, List

import numpy as np

from .scene import Scene
from .svgdoc import local


def _unit_root(el, root, wordless: Dict[int, bool]):
    """The outermost group around el that holds no text: the model's own grouping of a drawing."""
    found = None
    node = el.getparent()
    while node is not None and node is not root:
        if id(node) not in wordless:
            wordless[id(node)] = not any(local(e) == "text" for e in node.iter() if isinstance(e.tag, str))
        if local(node) == "g" and wordless[id(node)]:
            found = node
        node = node.getparent()
    return found


def drawings(scene: Scene, root, min_elements: int, gap_px: int) -> List[List[int]]:
    """The drawn indices of each drawing: shapes of one wordless group whose boxes touch (within gap_px), at least
    min_elements of them. Panels laid out apart in one group are not one drawing, nor is a frame part of one."""
    wordless: Dict[int, bool] = {}
    groups: Dict[int, List[int]] = {}
    centres: List[tuple] = []          # of every box, with the group its element is of (0: a label, or none)
    for i in scene.overlays + scene.vectors:
        el = scene.renderer.drawn[i]
        if i not in scene.boxes:
            continue
        unit = None if local(el) == "text" else _unit_root(el, root, wordless)
        x0, y0, x1, y1 = scene.boxes[i]
        centres.append(((x0 + x1) / 2, (y0 + y1) / 2, id(unit) if unit is not None else 0))
        if unit is not None:
            groups.setdefault(id(unit), []).append(i)
    # A shape that holds a label or a shape of another group is a frame around other things, not part of a drawing.
    for key, members in groups.items():
        groups[key] = [i for i in members if not any(
            other != key and scene.boxes[i][0] < x < scene.boxes[i][2] and scene.boxes[i][1] < y < scene.boxes[i][3]
            for x, y, other in centres)]
    found = []
    for members in groups.values():
        found += [c for c in _touching(members, scene.boxes, gap_px) if len(c) >= min_elements]
    return found


def _touching(members: List[int], boxes: Dict[int, tuple], gap_px: int) -> List[List[int]]:
    leader = {i: i for i in members}

    def top(i: int) -> int:
        while leader[i] != i:
            leader[i] = leader[leader[i]]
            i = leader[i]
        return i

    for n, a in enumerate(members):
        ax0, ay0, ax1, ay1 = boxes[a]
        for b in members[n + 1:]:
            bx0, by0, bx1, by1 = boxes[b]
            if ax0 - gap_px <= bx1 and bx0 - gap_px <= ax1 and ay0 - gap_px <= by1 and by0 - gap_px <= ay1:
                leader[top(a)] = top(b)
    clusters: Dict[int, List[int]] = {}
    for i in members:
        clusters.setdefault(top(i), []).append(i)
    return list(clusters.values())


def extent(scene: Scene, members: List[int]) -> np.ndarray:
    """The boxes of a drawing's shapes: what it answers for."""
    out = np.zeros(scene.raster.shape, bool)
    for i in members:
        x0, y0, x1, y1 = scene.boxes[i]
        out[max(0, y0):y1, max(0, x0):x1] = True
    return out
