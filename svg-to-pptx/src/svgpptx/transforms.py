"""Resolve the transform of every element the way Chromium does, and write it as one ``transform`` attribute.

What is resolved: the CSS ``transform`` property (``style`` attribute or style sheet; it outranks the ``transform``
attribute), the individual ``translate``, ``rotate`` and ``scale`` properties, ``transform-origin`` (attribute or CSS)
and ``transform-box`` (CSS only; Chromium ignores it as an attribute). The result is ``matrix(...)`` about the origin.

The ``transform`` attribute keeps the SVG 1.1 grammar: no units at all. Chromium rejects the whole attribute for one
(``rotate(30deg)``, ``translate(10px)``, an angle in ``rad``/``turn``) and draws the element untransformed; svg2ooxml
reads such angles as degrees. An attribute that does not match the grammar is therefore removed.

Left alone for ``transforms_unresolved`` to report: 3D functions and ``perspective``, ``calc()``/``var()``, units
that depend on the font or the viewport size beyond em/rem/%, and a ``fill-box``/``stroke-box`` of an element whose
box is not known here (groups, text, images, ``use``).
"""
from __future__ import annotations

import contextlib
import logging
import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import tinycss2
from lxml import etree

from .geometry import IDENTITY, Matrix, multiply
from .lengths import fmt_number, to_user_units, viewport_box
from .path_bbox import path_box
from .path_data import NUMBER, points_list
from .transform_3d import lift, mul4, project, translation
from .transform_css import Box, Invalid, Unresolved, css_transform, individual, length_token, rotation, tokens

logger = logging.getLogger(__name__)

PROPERTIES = ("transform", "translate", "rotate", "scale", "transform-origin", "transform-box")
SKIPPED = ("linearGradient", "radialGradient", "pattern", "style", "title", "desc", "metadata")
ATTRIBUTE_FUNCTIONS = {"matrix": (6,), "translate": (1, 2), "scale": (1, 2), "rotate": (1, 3), "skewX": (1,), "skewY": (1,)}
BARE_NUMBER = re.compile(r"(?<![\w.%+-])[-+]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?![\w.%])")
FUNCTION = re.compile(r"\s*([A-Za-z]+)\s*\(")


@dataclass(frozen=True)
class Plan:
    """The matrix an element ends up with, and the properties the plan consumes."""

    matrix: Matrix
    consumed: Tuple[str, ...]


def parse_attribute(text: str) -> Optional[Matrix]:
    """The matrix of a ``transform`` attribute under the SVG 1.1 grammar; None when the attribute is invalid."""
    matrix, pos, end = IDENTITY, 0, len(text)
    while True:
        while pos < end and text[pos] in " \t\r\n\f,":
            pos += 1
        if pos >= end:
            return matrix
        match = FUNCTION.match(text, pos)
        if not match or match.group(1) not in ATTRIBUTE_FUNCTIONS:
            return None
        pos, values = match.end(), []
        while True:
            while pos < end and text[pos] in " \t\r\n\f,":
                pos += 1
            number = NUMBER.match(text, pos)
            if not number:
                break
            value = float(number.group())
            if not math.isfinite(value):
                return None  # 1e309 overflows: the attribute is invalid and ignored, as in Chromium
            values.append(value)
            pos = number.end()
        if pos >= end or text[pos] != ")" or len(values) not in ATTRIBUTE_FUNCTIONS[match.group(1)]:
            return None
        pos += 1
        matrix = multiply(matrix, _attribute_function(match.group(1), values))


def _attribute_function(name: str, v: List[float]) -> Matrix:
    if name == "matrix":
        return (v[0], v[1], v[2], v[3], v[4], v[5])
    if name == "translate":
        return (1.0, 0.0, 0.0, 1.0, v[0], v[1] if len(v) > 1 else 0.0)
    if name == "scale":
        return (v[0], 0.0, 0.0, v[1] if len(v) > 1 else v[0], 0.0, 0.0)
    if name == "rotate":
        turn = rotation(v[0])
        return turn if len(v) == 1 else multiply(multiply((1.0, 0.0, 0.0, 1.0, v[1], v[2]), turn), (1.0, 0.0, 0.0, 1.0, -v[1], -v[2]))
    return (1.0, 0.0, math.tan(math.radians(v[0])), 1.0, 0.0, 0.0) if name == "skewX" else (1.0, math.tan(math.radians(v[0])), 0.0, 1.0, 0.0, 0.0)


# --- boxes and origin -------------------------------------------------------------------------

def _shape_box(node: etree._Element) -> Optional[Box]:
    """The fill bounding box of a basic shape or path in its own user space; None when it is not known here."""
    kind = etree.QName(node).localname if isinstance(node.tag, str) else ""

    def read(name: str, axis: str = "x", default: Optional[float] = 0.0) -> Optional[float]:
        text = node.get(name)
        return default if text is None else to_user_units(node, text, axis)

    if kind == "rect":
        v = [read("x"), read("y"), read("width"), read("height", "y")]
        return None if None in v else (v[0], v[1], v[2], v[3])  # type: ignore[return-value]
    if kind in ("circle", "ellipse"):
        v = [read("cx"), read("cy", "y"), read("r", "xy") if kind == "circle" else read("rx"), read("r", "xy") if kind == "circle" else read("ry", "y")]
        return None if None in v else (v[0] - v[2], v[1] - v[3], 2 * v[2], 2 * v[3])  # type: ignore[operator]
    if kind == "line":
        v = [read("x1"), read("y1", "y"), read("x2"), read("y2", "y")]
        return None if None in v else (min(v[0], v[2]), min(v[1], v[3]), abs(v[2] - v[0]), abs(v[3] - v[1]))  # type: ignore[type-var,operator]
    if kind in ("polyline", "polygon"):
        numbers = points_list(node.get("points") or "")
        if not numbers or len(numbers) < 2:
            return None
        xs, ys = numbers[0:len(numbers) // 2 * 2:2], numbers[1:len(numbers) // 2 * 2:2]
        return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    if kind == "path":
        return path_box(node.get("d") or "")
    return None


def _stroke_width(node: etree._Element) -> float:
    for element in [node, *node.iterancestors()]:
        if element.get("stroke-width") is not None:
            value = to_user_units(element, element.get("stroke-width"), "xy")
            if value is None:
                raise Unresolved
            return value
    return 1.0


def _stroked(node: etree._Element) -> bool:
    for element in [node, *node.iterancestors()]:
        if element.get("stroke") is not None:
            return element.get("stroke", "").strip() != "none"
    return False


def reference_box(node: etree._Element, box_name: str) -> Box:
    """The box ``transform-origin`` and percentages refer to."""
    name = box_name.strip().lower() or "view-box"
    if name == "view-box":
        port = viewport_box(node)  # Chromium: the box starts at the user-space origin, whatever the viewBox's min-x/min-y
        return (0.0, 0.0, 0.0, 0.0) if port is None else (0.0, 0.0, port[2], port[3])
    shape = _shape_box(node)
    if shape is None or name not in ("fill-box", "content-box", "padding-box", "stroke-box", "border-box", "margin-box"):
        raise Unresolved
    if name in ("stroke-box", "border-box", "margin-box") and _stroked(node):
        half = _stroke_width(node) / 2
        return (shape[0] - half, shape[1] - half, shape[2] + 2 * half, shape[3] + 2 * half)
    return shape


KEYWORDS = {"left": 0.0, "top": 0.0, "center": 50.0, "right": 100.0, "bottom": 100.0}


def origin(value: Optional[str], node: etree._Element, box: Box) -> Tuple[float, float]:
    """The absolute ``transform-origin`` (default: the top-left corner of the reference box); the optional third (z) value does not matter in 2D."""
    items = tokens(value) if value else []
    if not items:
        return (box[0], box[1])  # the box's top-left corner: (0, 0) of the user space for the view-box
    if any(item.type == "function" for item in items):
        raise Unresolved
    if len(items) > 3 or (len(items) == 3 and not (items[2].type == "dimension" or items[2].type == "number" and items[2].value == 0)):
        raise Invalid
    first, second = items[0], (items[1] if len(items) > 1 else None)
    words = [i.lower_value if i is not None and i.type == "ident" else None for i in (first, second)]
    if any(w is not None and w not in KEYWORDS for w in words):
        raise Invalid
    if second is None:
        second, words = first, [words[0], "center"]
        if words[0] in ("top", "bottom"):
            words = ["center", words[0]]
    elif words[0] in ("top", "bottom") or words[1] in ("left", "right"):
        if words[0] is None or words[1] is None:
            raise Invalid  # keywords may swap places only when both are keywords
        first, second, words = second, first, [words[1], words[0]]
    point = []
    for index, (item, word) in enumerate(zip((first, second), words, strict=True)):
        extent = box[2 + index]
        point.append(box[index] + (KEYWORDS[word] * extent / 100.0 if word else length_token(item, node, extent)))
    return (point[0], point[1])


def _resolved_origin(css: Dict[str, str], node: etree._Element, box: Box) -> Tuple[float, float]:
    """CSS ``transform-origin`` over the attribute; an invalid value is dropped and the next one tried."""
    attribute = node.get("transform-origin")
    if attribute is not None:  # as an attribute a bare number is a length in px
        attribute = BARE_NUMBER.sub(lambda m: m.group(0) + "px" if float(m.group(0)) else m.group(0), attribute)
    for text in (css.get("transform-origin"), attribute):
        if text is None:
            continue
        try:
            return origin(text, node, box)
        except Invalid:
            continue
    return (box[0], box[1])


# --- per element ------------------------------------------------------------------------------

def _style(node: etree._Element) -> Dict[str, str]:
    found: Dict[str, str] = {}
    for item in tinycss2.parse_declaration_list(node.get("style") or "", skip_comments=True, skip_whitespace=True):
        if item.type == "declaration" and item.lower_name in PROPERTIES:
            found[item.lower_name] = tinycss2.serialize(item.value).strip()
    return found


def plan(node: etree._Element) -> Optional[Plan]:
    """What the transform of an element should be, or None when it can stay as written.

    Raises:
        Unresolved: when a property cannot be turned into a matrix here.
    """
    if not isinstance(node.tag, str) or etree.QName(node).localname in SKIPPED:
        return None
    css, attribute = _style(node), node.get("transform")
    own = parse_attribute(attribute) if attribute is not None else IDENTITY
    if not css and node.get("transform-origin") is None:
        return None if own is not None else Plan(IDENTITY, ())  # an attribute the grammar rejects is ignored
    consumed = tuple(css)
    if attribute is None and not {"transform", "translate", "rotate", "scale"} & set(css):
        return Plan(IDENTITY, consumed)  # an origin or box with nothing to transform
    box = reference_box(node, css.get("transform-box", ""))
    matrix = lift(own if own is not None else IDENTITY)
    if "transform" in css:
        with contextlib.suppress(Invalid):  # an invalid declaration is dropped: the attribute stays in force
            matrix = css_transform(css["transform"], node, box)
    matrix = mul4(individual(css, node, box), matrix)
    ox, oy = _resolved_origin(css, node, box)
    around = mul4(mul4(translation(ox, oy, 0.0), matrix), translation(-ox, -oy, 0.0))
    return Plan(project(around), consumed)


@dataclass(frozen=True)
class TransformStats:
    """What ``normalise_transforms`` did."""

    changed: int = 0  # elements whose transform was rewritten (including the ignored attributes)
    ignored: int = 0  # ``transform`` attributes the SVG grammar rejects, removed as a browser ignores them


def normalise_transforms(root: etree._Element) -> TransformStats:
    """Rewrite the transform of every element that needs it as one ``matrix(...)`` attribute."""
    changed = ignored = 0
    for node in root.iter():
        try:
            result = plan(node)
        except Unresolved:
            continue
        if result is None:
            continue
        attribute = node.get("transform")
        ignored += attribute is not None and parse_attribute(attribute) is None
        if result.matrix == IDENTITY:
            node.attrib.pop("transform", None)
        else:
            node.set("transform", "matrix(" + ",".join(fmt_number(v) for v in result.matrix) + ")")
        node.attrib.pop("transform-origin", None)
        remaining = [f"{item.lower_name}:{tinycss2.serialize(item.value).strip()}"
                     for item in tinycss2.parse_declaration_list(node.get("style") or "", skip_comments=True, skip_whitespace=True)
                     if item.type == "declaration" and item.lower_name not in result.consumed]
        if remaining:
            node.set("style", ";".join(remaining))
        else:
            node.attrib.pop("style", None)
        changed += 1
    logger.debug("transforms rewritten: %d, attributes ignored: %d", changed, ignored)
    return TransformStats(changed, ignored)


def unresolved(root: etree._Element) -> bool:
    """True when an element's transform properties cannot be resolved here."""
    for node in root.iter():
        try:
            plan(node)
        except Unresolved:
            return True
    return False
