"""Lengths, boxes and affine transforms of SVG elements."""
from __future__ import annotations

import math
import re
from typing import Optional, Tuple

from lxml import etree

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
NUMBER = re.compile(r"^\s*(-?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?)\s*(px)?\s*$")
TRANSFORM = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)")

Box = Tuple[float, float, float, float]  # x, y, width, height
# (a, b, c, d, e, f) maps (x, y) to (a*x + c*y + e, b*x + d*y + f), as in SVG's matrix().
Matrix = Tuple[float, float, float, float, float, float]
IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def tag(name: str) -> str:
    """Qualified name of an SVG element."""
    return f"{{{SVG_NS}}}{name}"


def remove_element(node: etree._Element) -> None:
    """Take an element out of the tree, keeping the characters that followed it."""
    parent, previous = node.getparent(), node.getprevious()
    if parent is None:
        return
    if node.tail and previous is not None:
        previous.tail = (previous.tail or "") + node.tail
    elif node.tail:
        parent.text = (parent.text or "") + node.tail
    parent.remove(node)


def finite_float(text: str) -> float:
    """``float(text)``, but ``ValueError`` for ``nan``, ``inf`` and numbers too large for a float (``1e309``)."""
    value = float(text)
    if not math.isfinite(value):
        raise ValueError(f"not a finite number: {text!r}")
    return value


def length(value: Optional[str], default: Optional[float] = None) -> Optional[float]:
    """Parse a plain or ``px`` SVG length; a missing attribute gives the default, other units None."""
    if value is None:
        return default
    match = NUMBER.match(value)
    if not match:
        return None
    try:
        return finite_float(match.group(1))
    except ValueError:
        return None


def box(node: etree._Element) -> Optional[Box]:
    """The x/y/width/height of an element, or None when it is missing, empty or not in plain units."""
    values = [length(node.get(key), default) for key, default in (("x", 0.0), ("y", 0.0), ("width", None), ("height", None))]
    if any(value is None for value in values) or values[2] <= 0 or values[3] <= 0:
        return None
    return (values[0], values[1], values[2], values[3])


def view_box(root: etree._Element) -> Optional[Box]:
    """The user-space rectangle shown by the document: its viewBox, else its width and height."""
    try:
        values = [finite_float(v) for v in re.split(r"[\s,]+", (root.get("viewBox") or "").strip()) if v]
    except ValueError:
        values = []
    if len(values) == 4 and values[2] > 0 and values[3] > 0:
        return (values[0], values[1], values[2], values[3])
    width, height = length(root.get("width")), length(root.get("height"))
    return (0.0, 0.0, width, height) if width and height else None


def multiply(outer: Matrix, inner: Matrix) -> Matrix:
    """The transform that applies ``inner`` first and ``outer`` second."""
    return (
        outer[0] * inner[0] + outer[2] * inner[1],
        outer[1] * inner[0] + outer[3] * inner[1],
        outer[0] * inner[2] + outer[2] * inner[3],
        outer[1] * inner[2] + outer[3] * inner[3],
        outer[0] * inner[4] + outer[2] * inner[5] + outer[4],
        outer[1] * inner[4] + outer[3] * inner[5] + outer[5],
    )


def invert(matrix: Matrix) -> Optional[Matrix]:
    """The inverse transform, or None for a degenerate one."""
    a, b, c, d, e, f = matrix
    det = a * d - b * c
    if abs(det) < 1e-12:
        return None
    return (d / det, -b / det, -c / det, a / det, (c * f - d * e) / det, (b * e - a * f) / det)


def apply(matrix: Matrix, x: float, y: float) -> Tuple[float, float]:
    """Transform one point."""
    return (matrix[0] * x + matrix[2] * y + matrix[4], matrix[1] * x + matrix[3] * y + matrix[5])


def _one(name: str, v: list) -> Optional[Matrix]:
    """Matrix of one transform function; None when its arguments are malformed."""
    if name == "matrix" and len(v) == 6:
        return (v[0], v[1], v[2], v[3], v[4], v[5])
    if name == "translate" and len(v) in (1, 2):
        return (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) == 2 else 0.0)
    if name == "scale" and len(v) in (1, 2):
        return (v[0], 0.0, 0.0, v[1] if len(v) == 2 else v[0], 0.0, 0.0)
    if name == "rotate" and len(v) in (1, 3):
        cos, sin = math.cos(math.radians(v[0])), math.sin(math.radians(v[0]))
        turn: Matrix = (cos, sin, -sin, cos, 0.0, 0.0)
        if len(v) == 1:
            return turn
        return multiply(multiply((1.0, 0.0, 0.0, 1.0, v[1], v[2]), turn), (1.0, 0.0, 0.0, 1.0, -v[1], -v[2]))
    if name == "skewX" and len(v) == 1:
        return (1.0, 0.0, math.tan(math.radians(v[0])), 1.0, 0.0, 0.0)
    if name == "skewY" and len(v) == 1:
        return (1.0, math.tan(math.radians(v[0])), 0.0, 1.0, 0.0, 0.0)
    return None


def parse_transform(value: Optional[str]) -> Matrix:
    """Matrix of a ``transform`` attribute; malformed functions are skipped."""
    matrix = IDENTITY
    for name, body in TRANSFORM.findall(value or ""):
        try:
            values = [finite_float(v) for v in re.split(r"[\s,]+", body.strip()) if v]
        except ValueError:
            continue
        step = _one(name, values)
        if step is not None:
            matrix = multiply(matrix, step)
    return matrix


def ancestors_matrix(node: etree._Element) -> Matrix:
    """Transform from the user space of a node's parent to the document's user space."""
    matrix = IDENTITY
    for ancestor in node.iterancestors():
        matrix = multiply(parse_transform(ancestor.get("transform")), matrix)
    return matrix


def element_matrix(node: etree._Element) -> Matrix:
    """Transform from a node's own user space (its ``transform`` included) to the document's."""
    return multiply(ancestors_matrix(node), parse_transform(node.get("transform")))


def linear_scale(matrix: Matrix) -> float:
    """Length scale factor of a transform (square root of its area scale)."""
    return abs(matrix[0] * matrix[3] - matrix[1] * matrix[2]) ** 0.5


def rotation_degrees(matrix: Matrix) -> float:
    """Clockwise angle (SVG's y axis points down) by which the transform turns the x axis."""
    return math.degrees(math.atan2(matrix[1], matrix[0]))


def is_axis_aligned(matrix: Matrix) -> bool:
    """True when the transform only translates, scales or mirrors along the axes."""
    size = max(abs(matrix[0]), abs(matrix[3]), 1e-12)
    return abs(matrix[1]) < 1e-6 * size and abs(matrix[2]) < 1e-6 * size


def format_matrix(matrix: Matrix) -> str:
    """A ``transform`` attribute value for a matrix."""
    return "matrix(" + ",".join(f"{value:.10g}" for value in matrix) + ")"
