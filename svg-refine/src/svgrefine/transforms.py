"""SVG transform lists as 3x3 matrices, and the user-space matrix in effect at an element."""
from __future__ import annotations

import logging
import math
import re

import numpy as np

logger = logging.getLogger(__name__)
_FUNC = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")


def parse(text: str | None) -> np.ndarray:
    m = np.eye(3)
    for name, args in _FUNC.findall(text or ""):
        v = [float(a) for a in re.split(r"[\s,]+", args.strip()) if a]
        if name == "matrix":
            t = np.array([[v[0], v[2], v[4]], [v[1], v[3], v[5]], [0, 0, 1]])
        elif name == "translate":
            t = np.array([[1, 0, v[0]], [0, 1, v[1] if len(v) > 1 else 0], [0, 0, 1]])
        elif name == "scale":
            t = np.diag([v[0], v[1] if len(v) > 1 else v[0], 1])
        elif name == "rotate":
            a = math.radians(v[0])
            r = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
            if len(v) == 3:
                r = np.array([[1, 0, v[1]], [0, 1, v[2]], [0, 0, 1]]) @ r @ np.array([[1, 0, -v[1]], [0, 1, -v[2]], [0, 0, 1]])
            t = r
        elif name == "skewX":
            t = np.array([[1, math.tan(math.radians(v[0])), 0], [0, 1, 0], [0, 0, 1]])
        else:
            t = np.array([[1, 0, 0], [math.tan(math.radians(v[0])), 1, 0], [0, 0, 1]])
        m = m @ t
    return m


def ctm(el, root) -> np.ndarray:
    """Matrix from the user space of el's children to the root's user space."""
    chain = []
    node = el
    while node is not None and node is not root:
        chain.append(node)
        node = node.getparent()
    m = np.eye(3)
    for node in reversed(chain):
        if node.tag.endswith("}svg"):
            logger.warning("nested <svg> viewport ignored when placing content")
        m = m @ parse(node.get("transform"))
    return m


def attribute(m: np.ndarray) -> str:
    return "matrix(%.6f %.6f %.6f %.6f %.4f %.4f)" % (m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2])
