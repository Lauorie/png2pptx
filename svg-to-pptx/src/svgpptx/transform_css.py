"""Parse the CSS values of the transform properties into matrices (the rules Chromium applies).

``Invalid`` means the declaration is not valid CSS and the browser drops it; ``Unresolved`` means it is valid but
cannot be turned into a 2D matrix here (3D functions, ``perspective``, ``calc()``, ``var()``, units beyond em/rem/%).
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

import tinycss2
from lxml import etree

from .geometry import Matrix
from .lengths import to_user_units
from .transform_3d import IDENTITY4, Mat4, axis_rotation, from_matrix3d, lift, mul4, scaling, translation

ANGLE_UNITS = {"deg": 1.0, "grad": 0.9, "rad": 180.0 / math.pi, "turn": 360.0}
Box = Tuple[float, float, float, float]


class Unresolved(Exception):
    """A transform property whose value cannot be turned into a matrix here."""


class Invalid(Exception):
    """A declaration that is not valid CSS (the browser drops it)."""


def rotation(degrees: float) -> Matrix:
    """Matrix of a rotation about the origin, clockwise on screen."""
    cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return (cos, sin, -sin, cos, 0.0, 0.0)


def tokens(value: str) -> list:
    return [t for t in tinycss2.parse_component_value_list(value) if t.type not in ("whitespace", "comment")]


def _angle(token: object) -> float:
    """Degrees of an angle token (a bare 0 is allowed); anything else is invalid, a function unresolved."""
    kind = getattr(token, "type", "")
    if kind == "function":
        raise Unresolved
    if kind == "number" and token.value == 0:  # type: ignore[attr-defined]
        return 0.0
    if kind == "dimension" and token.lower_unit in ANGLE_UNITS:  # type: ignore[attr-defined]
        return _finite(float(token.value) * ANGLE_UNITS[token.lower_unit])  # type: ignore[attr-defined]
    raise Invalid


def _finite(value: float) -> float:
    """The value, or ``Invalid`` when it overflowed to infinity (``1e309``) or is not a number."""
    if not math.isfinite(value):
        raise Invalid
    return value


def length_token(token: object, node: etree._Element, reference: float) -> float:
    """User units of a length or percentage token; ``reference`` is what 100% is."""
    kind = getattr(token, "type", "")
    if kind == "function":
        raise Unresolved
    if kind == "number" and token.value == 0:  # type: ignore[attr-defined]
        return 0.0
    if kind == "percentage":
        return _finite(float(token.value) * reference / 100.0)  # type: ignore[attr-defined]
    if kind == "dimension":
        value = to_user_units(node, f"{token.value}{token.unit}", "x")  # type: ignore[attr-defined]
        if value is None:
            raise Unresolved
        return _finite(value)
    raise Invalid


def _number(token: object) -> float:
    kind = getattr(token, "type", "")
    if kind == "function":
        raise Unresolved
    if kind != "number":
        raise Invalid
    return _finite(float(token.value))  # type: ignore[attr-defined]


def _arguments(function: object, low: int, high: int) -> list:
    groups: List[list] = [[]]
    for item in function.arguments:  # type: ignore[attr-defined]
        if item.type == "literal" and item.value == ",":
            groups.append([])
        elif item.type not in ("whitespace", "comment"):
            groups[-1].append(item)
    if any(len(group) != 1 for group in groups):
        raise Invalid
    if not low <= len(groups) <= high:
        raise Invalid
    return [group[0] for group in groups]


def _css_function(function: object, node: etree._Element, box: Box) -> Matrix:  # noqa: PLR0911
    name = function.lower_name  # type: ignore[attr-defined]
    if name == "matrix":
        v = [_number(a) for a in _arguments(function, 6, 6)]
        return (v[0], v[1], v[2], v[3], v[4], v[5])
    if name in ("translate", "translatex", "translatey"):
        args = _arguments(function, 1, 2 if name == "translate" else 1)
        if name == "translatey":
            return (1.0, 0.0, 0.0, 1.0, 0.0, length_token(args[0], node, box[3]))
        ty = length_token(args[1], node, box[3]) if len(args) > 1 else 0.0
        return (1.0, 0.0, 0.0, 1.0, length_token(args[0], node, box[2]), ty)
    if name in ("scale", "scalex", "scaley"):
        v = [_number(a) for a in _arguments(function, 1, 2 if name == "scale" else 1)]
        if name == "scaley":
            return (1.0, 0.0, 0.0, v[0], 0.0, 0.0)
        return (v[0], 0.0, 0.0, (v[1] if len(v) > 1 else v[0]) if name == "scale" else 1.0, 0.0, 0.0)
    if name in ("rotate", "rotatez"):
        return rotation(_angle(_arguments(function, 1, 1)[0]))
    if name in ("skew", "skewx", "skewy"):
        args = _arguments(function, 1, 2 if name == "skew" else 1)
        if name == "skewy":
            return (1.0, math.tan(math.radians(_angle(args[0]))), 0.0, 1.0, 0.0, 0.0)
        ay = math.tan(math.radians(_angle(args[1]))) if len(args) > 1 else 0.0
        return (1.0, ay, math.tan(math.radians(_angle(args[0]))), 1.0, 0.0, 0.0)
    raise Invalid


def _css_function_3d(function: object, node: etree._Element, box: Box) -> Optional[Mat4]:
    """The 4x4 of a 3D function, None when ``function`` is not one; ``perspective`` is not affine and stays unresolved."""
    name = function.lower_name  # type: ignore[attr-defined]
    if name == "matrix3d":
        values = [_number(a) for a in _arguments(function, 16, 16)]
        result = from_matrix3d(values)
        if result is None:
            raise Unresolved
        return result
    if name == "translate3d":
        a = _arguments(function, 3, 3)
        return translation(length_token(a[0], node, box[2]), length_token(a[1], node, box[3]), length_token(a[2], node, 0.0))
    if name == "translatez":
        return translation(0.0, 0.0, length_token(_arguments(function, 1, 1)[0], node, 0.0))
    if name == "scale3d":
        a = [_number(x) for x in _arguments(function, 3, 3)]
        return scaling(a[0], a[1], a[2])
    if name == "scalez":
        return scaling(1.0, 1.0, _number(_arguments(function, 1, 1)[0]))
    if name in ("rotatex", "rotatey"):
        return axis_rotation(1.0 if name == "rotatex" else 0.0, 1.0 if name == "rotatey" else 0.0, 0.0, _angle(_arguments(function, 1, 1)[0]))
    if name == "rotate3d":
        a = _arguments(function, 4, 4)
        return axis_rotation(_number(a[0]), _number(a[1]), _number(a[2]), _angle(a[3]))
    if name == "perspective":
        raise Unresolved
    return None


def css_transform(value: str, node: etree._Element, box: Box) -> Mat4:
    """The 4x4 matrix of a CSS ``transform`` value (``none`` is the identity)."""
    items = tokens(value)
    if len(items) == 1 and items[0].type == "ident" and items[0].lower_value == "none":
        return IDENTITY4
    if not items or any(item.type != "function" for item in items):
        if any(item.type == "function" and item.lower_name in ("var", "calc") for item in items):
            raise Unresolved
        raise Invalid
    matrix = IDENTITY4
    for item in items:
        step = _css_function_3d(item, node, box)
        matrix = mul4(matrix, step if step is not None else lift(_css_function(item, node, box)))
    return matrix


def individual(properties: Dict[str, str], node: etree._Element, box: Box) -> Mat4:
    """The 4x4 of the ``translate``, ``rotate`` and ``scale`` properties, applied in that order."""
    matrix = IDENTITY4
    for name in ("translate", "rotate", "scale"):
        value = properties.get(name)
        items = tokens(value) if value is not None else []
        if not items or (len(items) == 1 and items[0].type == "ident" and items[0].lower_value == "none"):
            continue
        try:
            step = _individual_step(name, items, node, box)
        except Invalid:
            continue  # an invalid declaration is dropped
        matrix = mul4(matrix, step)
    return matrix


def _individual_step(name: str, items: list, node: etree._Element, box: Box) -> Mat4:
    if any(item.type == "function" for item in items):
        raise Unresolved  # calc()/var()
    if name == "translate":
        if len(items) > 3:
            raise Invalid
        z = length_token(items[2], node, 0.0) if len(items) == 3 else 0.0
        return translation(length_token(items[0], node, box[2]), length_token(items[1], node, box[3]) if len(items) > 1 else 0.0, z)
    if name == "rotate":
        if len(items) == 1:
            return axis_rotation(0.0, 0.0, 1.0, _angle(items[0]))
        if len(items) == 2 and items[0].type == "ident" and items[0].lower_value in "xyz" and len(items[0].lower_value) == 1:
            axis = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}[items[0].lower_value]
            return axis_rotation(*axis, _angle(items[1]))
        if len(items) == 4:
            return axis_rotation(_number(items[0]), _number(items[1]), _number(items[2]), _angle(items[3]))
        raise Invalid
    if len(items) > 3:
        raise Invalid
    v = [item.value / 100.0 if item.type == "percentage" else _number(item) for item in items]
    return scaling(v[0], v[1] if len(v) > 1 else v[0], v[2] if len(v) > 2 else 1.0)
