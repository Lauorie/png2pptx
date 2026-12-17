"""Find the SVG features the converter cannot draw, so a conversion reports them instead of dropping them silently.

Each detector answers whether a document uses one unsupported feature. ``prepare_svg`` runs every
detector twice: on the document as written (so a construct a later rewrite removes is still seen)
and again right after the CSS has been resolved into attributes (so a property set only by a style
sheet is seen without re-implementing the cascade). The ids found by either pass are reported.
Properties that are not presentation attributes stay in the element's ``style`` attribute after
resolution; detectors read properties through :func:`property_value` to see both forms.

The registry is keyed by the feature's id in the acceptance feature matrix
(``acceptance/features.toml``); a feature is registered here only once a test has shown that it
cannot be expressed in DrawingML.
"""
from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from types import MappingProxyType
from typing import Optional, Tuple

import tinycss2
from lxml import etree

from . import css_geometry, text_bidi, text_calc, transforms

logger = logging.getLogger(__name__)

Detector = Callable[[etree._Element], bool]


# --- text features DrawingML cannot express (rows text.*) -------------------------------------------

_SVG_NS = "http://www.w3.org/2000/svg"
_NUMBER = re.compile(r"^\s*[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?\s*([a-z%]*)\s*$", re.IGNORECASE)
_SVG_FONT_ELEMENTS = frozenset({"font", "font-face", "glyph", "missing-glyph", "hkern", "vkern"})
_NEUTRAL = frozenset({"", "normal", "none", "inherit", "initial", "unset", "revert"})


def _named(node: etree._Element, *names: str) -> bool:
    return isinstance(node.tag, str) and node.tag in {f"{{{_SVG_NS}}}{name}" for name in names}


def _has_text(root: etree._Element) -> bool:
    return any(_named(node, "text") for node in root.iter())


def _zero_or_unparsable(value: str) -> bool:
    """True for a length that is zero or not a length at all (``normal``, ``inherit``, garbage)."""
    match = _NUMBER.match(value)
    return match is None or float(value.strip().rstrip("abcdefghijklmnopqrstuvwxyz%") or 0) == 0.0


def _rotates_glyphs(root: etree._Element) -> bool:
    """A text or tspan with a ``rotate`` list that turns at least one glyph."""
    for node in root.iter():
        rotate = node.get("rotate")
        if _named(node, "text", "tspan") and rotate and any(not _zero_or_unparsable(part) for part in re.split(r"[\s,]+", rotate.strip())):
            return True
    return False


def _property_other_than(name: str, *neutral: str) -> Detector:
    """A detector for a text property any element sets to something other than a neutral value (needs a text in the document)."""
    allowed = _NEUTRAL | set(neutral)

    def detect(root: etree._Element) -> bool:
        if not _has_text(root):
            return False
        return any(isinstance(node.tag, str) and (value := property_value(node, name)) is not None and value.strip().lower() not in allowed
                   for node in root.iter())
    return detect


def _word_spacing(root: etree._Element) -> bool:
    if not _has_text(root):
        return False
    return any(isinstance(node.tag, str) and (value := property_value(node, "word-spacing")) is not None
               and value.strip().lower() not in _NEUTRAL and not _zero_or_unparsable(value) for node in root.iter())


def _kerning_off(root: etree._Element) -> bool:
    if not _has_text(root):
        return False
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        spacing, font_kerning = property_value(node, "kerning"), property_value(node, "font-kerning")
        if (spacing is not None and _NUMBER.match(spacing) and _zero_or_unparsable(spacing)) or (font_kerning or "").strip().lower() == "none":
            return True
    return False


def _tref(root: etree._Element) -> bool:
    return any(_named(node, "tref") for node in root.iter())


def _svg_fonts(root: etree._Element) -> bool:
    return any(_named(node, *_SVG_FONT_ELEMENTS) for node in root.iter())


def _overline(root: etree._Element) -> bool:
    """A text painted with an overline: DrawingML runs have underline and strike-through only."""
    for node in root.iter():
        if not isinstance(node.tag, str) or "overline" not in (node.get("text-decoration") or "").lower().split():
            continue
        if _named(node, "text", "tspan", "textPath") or any(_named(inner, "text") for inner in node.iter()):
            return True
    return False


def _font_size_expression(root: etree._Element) -> bool:
    """A font size given as an expression whose value only a browser knows (viewport units, ``var()``): the inherited size is used."""
    pairs = [(node, value) for node in root.iter() if isinstance(node.tag, str) and (value := property_value(node, "font-size")) is not None]
    return _has_text(root) and text_calc.unresolvable(root, pairs)


def _bidi_override(root: etree._Element) -> bool:
    """A forced character order inside a text whose glyphs are placed one by one: the frames are cut in logical order."""
    return text_bidi.overrides_placed_glyphs(root, lambda node: property_value(node, "unicode-bidi"))


TEXT_DETECTORS: Mapping[str, Detector] = MappingProxyType({
    "text.bidi-override": _bidi_override,
    "text.font-size-expression": _font_size_expression,
    "text.decoration-overline": _overline,
    "text.rotate-attribute": _rotates_glyphs,
    "text.word-spacing": _word_spacing,
    "text.font-stretch": _property_other_than("font-stretch", "100%"),
    "text.font-size-adjust": _property_other_than("font-size-adjust"),
    "text.kerning": _kerning_off,
    "text.tref": _tref,
    "text.svg-fonts": _svg_fonts,
})

# --- paint servers and a painting order DrawingML cannot express (rows fill.pattern, fill.mesh-gradient, stroke.paint-order) ---

_PAINT_URL = re.compile(r"url\(\s*(['\"]?)#([^'\")\s]+)\1\s*\)")
_PAINT_ORDER_ITEMS = ("fill", "stroke", "markers")


def _paints_with_pattern(root: etree._Element) -> bool:
    """A fill or stroke refers to a ``<pattern>``: the converter can only put a preset hatch in its place."""
    patterns = {node.get("id") for node in root.iter() if _named(node, "pattern") and node.get("id")}
    for node in root.iter() if patterns else ():
        for name in ("fill", "stroke"):
            match = _PAINT_URL.search(property_value(node, name) or "") if isinstance(node.tag, str) else None
            if match and match.group(2) in patterns:
                return True
    return False


def _mesh_gradient(root: etree._Element) -> bool:
    """The document holds a ``meshgradient`` (SVG 2 draft), which is dropped."""
    return any(_named(node, "meshgradient", "meshGradient") for node in root.iter())


def _inherited(node: etree._Element, name: str) -> Optional[str]:
    """The value an element has for an inherited property: its own, else the nearest ancestor's."""
    for holder in (node, *node.iterancestors()):
        value = property_value(holder, name) if isinstance(holder.tag, str) else None
        if value is not None and value.strip().lower() != "inherit":
            return value.strip()
    return None


def _stroke_first(order: str) -> bool:
    """True when a ``paint-order`` value paints the stroke before the fill (an invalid value means normal order)."""
    items = order.lower().split()
    if not items or items == ["normal"] or len(set(items)) != len(items) or any(item not in _PAINT_ORDER_ITEMS for item in items):
        return False
    full = items + [item for item in _PAINT_ORDER_ITEMS if item not in items]
    return full.index("stroke") < full.index("fill")


def _text_halo(root: etree._Element) -> bool:
    """A text with both a fill and a stroke whose ``paint-order`` paints the stroke first (a halo): a text outline is drawn over the fill."""
    for node in root.iter():
        if not _named(node, "text", "tspan", "textPath"):
            continue
        order, stroke, fill = (_inherited(node, name) for name in ("paint-order", "stroke", "fill"))
        if order and _stroke_first(order) and (stroke or "none").lower() != "none" and (fill or "black").lower() != "none":
            return True
    return False


PAINT_DETECTORS: Mapping[str, Detector] = MappingProxyType({
    "fill.pattern": _paints_with_pattern,
    "fill.mesh-gradient": _mesh_gradient,
    "stroke.paint-order": _text_halo,
})

DETECTORS: Mapping[str, Detector] = MappingProxyType({
    "shapes.geometry-expression": css_geometry.unresolved,
    "transform.css-unresolved": transforms.unresolved,
    **TEXT_DETECTORS,
    **PAINT_DETECTORS,
})


def run_detectors(root: etree._Element) -> Tuple[Tuple[str, ...], int]:
    """Run every detector on one state of a document; a detector that raises is logged and counted, never fatal.

    Args:
        root: The parsed SVG root.

    Returns:
        The ids found (sorted, each once) and the number of detectors that failed.
    """
    found, failed = [], 0
    for feature, detect in DETECTORS.items():
        try:
            if detect(root):
                found.append(feature)
        except Exception:  # noqa: BLE001 - whatever a hostile document triggers must not fail the conversion
            failed += 1
            logger.exception("detector %s failed; its feature may be used undetected", feature)
    result = tuple(sorted(found))
    logger.debug("detectors found: %s (failed: %d)", result, failed)
    return result, failed


def find_unsupported(root: etree._Element) -> Tuple[str, ...]:
    """The ids of the unsupported features one state of a document uses (see :func:`run_detectors`)."""
    return run_detectors(root)[0]


def merge(*found: Iterable[str]) -> Tuple[str, ...]:
    """The union of several detection results, sorted, each id once."""
    return tuple(sorted({feature for ids in found for feature in ids}))


def property_value(node: etree._Element, name: str) -> Optional[str]:
    """A property of an element as a detector should read it: the attribute, else the last declaration in ``style``."""
    value = node.get(name)
    if value is not None:
        return str(value)
    style = node.get("style")
    if not style:
        return None
    found: Optional[str] = None
    for item in tinycss2.parse_blocks_contents(str(style), skip_comments=True, skip_whitespace=True):
        if item.type == "declaration" and item.lower_name == name:
            found = tinycss2.serialize(item.value).strip()
    return found
