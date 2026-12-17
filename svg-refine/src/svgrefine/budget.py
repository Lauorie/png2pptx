"""What a slide may hold: the converter refuses a document of more shapes or outline points than its limits.

Tracing knows nothing of the slide as a whole: a figure dense with detail comes out as more paths than any slide
carries, and then there is no slide at all. The parts that weigh most are traced again more coarsely, round by
round, until the slide fits; what still does not fit after the last round is shown as its pixels.
"""
from __future__ import annotations

import dataclasses
import logging
import re
from typing import Callable, Dict, List, Tuple

from lxml import etree

from .config import Config, Converter

logger = logging.getLogger(__name__)
SEGMENT = re.compile(r"([MmLlHhVvCcSsQqTtAaZz])([^MmLlHhVvCcSsQqTtAaZz]*)")
NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
CURVED = frozenset("CcSsQqTtAa")
CURVE_WEIGHT = 2.5          # the converter counts a point of a curve or arc for this many


def weight(paths: List[etree._Element]) -> Tuple[int, float]:
    """How many shapes the paths are, and how many outline points as the converter counts them."""
    points = 0.0
    for path in paths:
        for command, numbers in SEGMENT.findall(path.get("d", "")):
            points += len(NUMBER.findall(numbers)) / 2 * (CURVE_WEIGHT if command in CURVED else 1)
    return len(paths), points


def coarser(cfg: Config, step: int) -> Config:
    """The configuration tracing step steps more coarsely: at the drawn resolution, larger specks dropped, fewer
    colours."""
    trace = dataclasses.replace(cfg.trace, supersample=1, speckle=cfg.trace.speckle * 4 ** step,
                                max_colours=max(2, cfg.trace.max_colours >> step))
    return dataclasses.replace(cfg, trace=trace)


def fitted(weights: Dict[int, Tuple[int, float]], others: int, retrace: Callable[[int, int], Tuple[int, float]],
           limits: Converter) -> Tuple[Dict[int, int], List[int]]:
    """Brings the parts (their weights by key, changed in place) within what the slide may hold beside its others
    (labels, pictures): the heaviest are traced again (retrace(key, step) returns the new weight) one step coarser
    per round. Returns the step each retraced part ended at, and the parts that must be shown as pixels because the
    slide still does not fit."""
    room_shapes = limits.budget_share * limits.max_drawn - others
    room_points = limits.budget_share * limits.max_path_cost

    def over() -> float:
        return max(sum(w[0] for w in weights.values()) / max(1.0, room_shapes),
                   sum(w[1] for w in weights.values()) / max(1.0, room_points))

    steps: Dict[int, int] = {}
    for step in range(1, limits.delivery_rounds + 1):
        if over() <= 1:
            break
        # By what binds: its share of the shapes and of the points the slide has room for.
        for k in sorted(weights, key=lambda k: -max(weights[k][0] / max(1.0, room_shapes), weights[k][1] / max(1.0, room_points))):
            if over() <= 1:
                break
            if weights[k][0] <= 1:
                continue
            weights[k] = retrace(k, step)
            steps[k] = step
    dropped: List[int] = []
    for k in sorted(weights, key=lambda k: -max(weights[k][0] / max(1.0, room_shapes), weights[k][1] / max(1.0, room_points))):
        if over() <= 1:
            break
        dropped.append(k)
        weights[k] = (0, 0.0)
    if steps or dropped:
        logger.warning("slide over its budget: %d parts traced more coarsely, %d shown as pixels", len(steps), len(dropped))
    return steps, dropped
