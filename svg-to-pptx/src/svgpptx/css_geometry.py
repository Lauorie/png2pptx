"""SVG 2 geometry properties given through CSS (``style`` attribute or style sheet) become plain attributes.

``x``, ``y``, ``width``, ``height``, ``cx``, ``cy``, ``r``, ``rx``, ``ry`` and ``d`` are CSS properties in SVG 2, and
CSS outranks the presentation attribute of the same name. ``inline_css`` leaves them in ``style`` (they are not
presentation attributes) and svg2ooxml ignores them; here the winning value is written as the attribute.

What Chromium does, which this follows: a declaration the element's type does not have is ignored; an invalid one
(negative ``width``/``r``/``rx``/``ry``, garbage, a ``path()`` whose data has an error) is dropped and the attribute
stays; a bare number is a length (px); ``auto`` for ``rx``/``ry`` means "like the other radius" and for
``width``/``height`` a zero size. Values svg2ooxml cannot be given (``calc()``, ``var()``, ``ex``, viewport units,
CSS-wide keywords) stay in ``style``; ``unresolved`` finds them so the document is reported as using an unsupported feature.
"""
from __future__ import annotations

import logging
import re
from typing import List, Mapping, Optional, Tuple

import tinycss2
from lxml import etree

from .geometry import SVG_NS
from .lengths import ABSOLUTE, FONT_RELATIVE, parse_length
from .path_data import parse_path

logger = logging.getLogger(__name__)

PROPERTIES: Mapping[str, Tuple[str, ...]] = {
    "rect": ("x", "y", "width", "height", "rx", "ry"),
    "circle": ("cx", "cy", "r"),
    "ellipse": ("cx", "cy", "rx", "ry"),
    "path": ("d",),
    "image": ("x", "y", "width", "height"),
    "use": ("x", "y"),
}
NON_NEGATIVE = frozenset({"width", "height", "r", "rx", "ry"})
CSS_WIDE = frozenset({"inherit", "initial", "unset", "revert", "revert-layer"})
Verdict = Tuple[str, str]  # ("set", attribute text) | ("drop", "") | ("unresolved", "")


def _local(node: etree._Element) -> Optional[str]:
    if not isinstance(node.tag, str) or not node.tag.startswith(f"{{{SVG_NS}}}"):
        return None
    return etree.QName(node).localname


def _judge_path(value: str) -> Verdict:
    """The ``d`` property: ``none``, or ``path("...")`` whose data is entirely valid."""
    items = tinycss2.parse_component_value_list(value)
    items = [item for item in items if item.type != "whitespace"]
    if len(items) == 1 and items[0].type == "ident" and items[0].lower_value == "none":
        return ("set", "")
    if len(items) == 1 and items[0].type == "function" and items[0].lower_name == "path":
        args = [arg for arg in items[0].arguments if arg.type != "whitespace"]
        if len(args) == 1 and args[0].type == "string":
            data = args[0].value
            return ("drop", "") if parse_path(data).error else ("set", data)
    return ("unresolved", "") if any(item.type == "function" and item.lower_name in ("var", "calc") for item in items) else ("drop", "")


def judge(name: str, value: str, element: str = "") -> Verdict:
    """What to do with one declaration of a geometry property."""
    text = value.strip()
    if name == "d":
        return _judge_path(text)
    lowered = text.lower()
    if lowered in CSS_WIDE:
        return ("unresolved", "")
    if lowered == "auto":
        if name in ("rx", "ry"):
            return ("set", "")  # no attribute: the radius is auto
        if name in ("width", "height"):
            # an image's auto size comes from the bitmap (its ratio): not known here, so not applied and reported
            return ("unresolved", "") if element == "image" else ("set", "0")
        return ("drop", "")
    parsed = parse_length(text)
    if parsed is None:
        functions = ("calc(", "var(", "min(", "max(", "clamp(", "env(")
        return ("unresolved", "") if any(f in lowered for f in functions) else ("drop", "")
    number, unit = parsed
    if unit not in ABSOLUTE and unit not in FONT_RELATIVE and unit != "%":
        return ("unresolved", "")  # ex, ch, vw, ...: a real length svg2ooxml cannot be given
    if number < 0 and name in NON_NEGATIVE:
        return ("drop", "")
    return ("set", text)


def _declarations(node: etree._Element, names: Tuple[str, ...]) -> Tuple[List[Tuple[str, str]], List[str]]:
    """The geometry declarations of an element's ``style`` in order, and the other declarations' text."""
    wanted: List[Tuple[str, str]] = []
    rest: List[str] = []
    for item in tinycss2.parse_declaration_list(node.get("style") or "", skip_comments=True, skip_whitespace=True):
        if item.type != "declaration":
            continue
        text = tinycss2.serialize(item.value).strip()
        if item.lower_name in names:
            wanted.append((item.lower_name, text))
        else:
            rest.append(f"{item.lower_name}:{text}")
    return wanted, rest


def apply_css_geometry(root: etree._Element) -> int:
    """Write geometry declared in ``style`` onto the elements as attributes. Returns the attributes written."""
    written = 0
    for node in root.iter():
        names = PROPERTIES.get(_local(node) or "")
        if not names or not node.get("style"):
            continue
        found, rest = _declarations(node, names)
        keep: List[str] = []
        for name, value in found:  # a dropped declaration leaves an earlier valid one of the same name in force
            verdict, text = judge(name, value, _local(node) or "")
            if verdict == "unresolved":
                keep.append(f"{name}:{value}")
            elif verdict == "set":
                if text == "" and name != "d":
                    node.attrib.pop(name, None)
                else:
                    node.set(name, text)
                written += 1
        rest.extend(keep)
        if rest:
            node.set("style", ";".join(rest))
        else:
            node.attrib.pop("style", None)
    if written:
        logger.debug("css geometry properties written as attributes: %d", written)
    return written


FUNCTION_VALUE = re.compile(r"\b(?:calc|var|min|max|clamp)\(", re.IGNORECASE)


def unresolved(root: etree._Element) -> bool:
    """True when a geometry property in CSS has a value that cannot be written as an attribute."""
    for node in root.iter():
        names = PROPERTIES.get(_local(node) or "")
        if not names:
            continue
        # Chromium evaluates calc()/var() in presentation attributes too (``width="calc(10px + 20px)"`` is 30 wide)
        if any(FUNCTION_VALUE.search(node.get(name) or "") for name in names):
            return True
        if not node.get("style"):
            continue
        found, _ = _declarations(node, names)
        if any(judge(name, value, _local(node) or "")[0] == "unresolved" for name, value in found):
            return True
    return False
