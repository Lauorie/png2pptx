"""The root ``svg``'s canvas: a size that is invalid is ignored, a zero one draws nothing, a huge one is scaled to fit a slide.

* ``width``/``height`` below zero, and a ``viewBox`` that is not four numbers or has a negative size, are errors a browser
  ignores (the canvas then comes from the other attribute, or the default); svg2ooxml raises on them.
* a zero ``width``/``height`` or a ``viewBox`` with zero width or height disables rendering (SVG 1.1 section 7.7,
  Chromium draws nothing): ``NothingToDrawError``, reported as ``empty_svg``.
* a ``viewBox`` size below the smallest single-precision number (``1e-320``) is zero to a browser, which keeps
  numbers in single precision; taken literally it scales the content by infinity and svg2ooxml ends in NaN. The same
  holds for a nested ``<svg>`` (removed: it draws nothing) and for a ``symbol``, ``marker`` or ``pattern`` (emptied).
* a root with only one of ``width``/``height`` gets the other from the ``viewBox`` (or 800 x 600 without one), as
  svg2ooxml sizes the slide.
* PowerPoint holds slides of 1 to 56 inches (``ST_SlideSizeCoordinate`` 914400 to 51206400 EMU); a canvas over 5376 px is
  shrunk to that by setting ``width``/``height`` and keeping the ``viewBox``, which scales the whole drawing with it.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import List, Optional

from lxml import etree

from .geometry import finite_float, remove_element, tag
from .lengths import ABSOLUTE, fmt_number, parse_length

logger = logging.getLogger(__name__)
MAX_CANVAS_PX = 5376.0  # 56 inches, the largest slide PowerPoint accepts
SMALLEST_FLOAT32 = 1.17549435e-38  # a browser reads numbers in single precision: anything smaller is zero
DEFAULT_SIZE = (800.0, 600.0)  # svg2ooxml's canvas for a root without width, height and viewBox (``core/traversal/viewbox.py``)
VIEWPORT_CONTENT = frozenset(tag(name) for name in ("symbol", "marker", "pattern"))


class NothingToDrawError(ValueError):
    """The canvas has zero width or height: nothing is drawn."""


@dataclass(frozen=True)
class CanvasStats:
    """What ``normalise_canvas`` did."""

    invalid: int = 0     # canvas attributes removed because a browser ignores them
    scaled: bool = False  # the canvas was larger than a slide and was shrunk


def _view_box(text: str) -> Optional[List[float]]:
    """The four numbers of a viewBox; None when it is not four finite numbers."""
    try:
        values = [finite_float(v) for v in re.split(r"[\s,]+", text.strip()) if v]
    except ValueError:
        return None
    return values if len(values) == 4 else None


def _size_px(root: etree._Element, name: str) -> Optional[float]:
    """The root's width or height in px when it is given in an absolute unit."""
    parsed = parse_length(root.get(name))
    return parsed[0] * ABSOLUTE[parsed[1]] if parsed and parsed[1] in ABSOLUTE else None


def normalise_canvas(root: etree._Element) -> CanvasStats:
    """Apply the rules of this module to the root element.

    Raises:
        NothingToDrawError: When the canvas has zero width or height.
    """
    invalid = 0
    for name in ("width", "height"):
        parsed = parse_length(root.get(name))
        if parsed is not None and parsed[0] < 0:
            del root.attrib[name]
            invalid += 1
        elif parsed is not None and parsed[0] == 0:
            raise NothingToDrawError(f"the SVG's {name} is zero")
    box = None
    if root.get("viewBox") is not None:
        box = _view_box(root.get("viewBox", ""))
        if box is None or box[2] < 0 or box[3] < 0:
            del root.attrib["viewBox"]
            invalid += 1
            box = None
        elif box[2] < SMALLEST_FLOAT32 or box[3] < SMALLEST_FLOAT32:
            raise NothingToDrawError("the SVG's viewBox has no area")
    scaled = _fit(root, box)
    return CanvasStats(invalid, scaled)


def disable_empty_viewports(root: etree._Element) -> int:
    """Take out what a ``viewBox`` without area keeps from being drawn, below the root. Returns how many elements were emptied.

    A nested ``<svg>`` goes; a ``symbol``, ``marker`` or ``pattern`` loses its content (references to it draw nothing).
    """
    emptied = 0
    for node in [node for node in root.iter() if isinstance(node.tag, str) and node is not root and node.get("viewBox") is not None]:
        box = _view_box(node.get("viewBox", ""))
        if box is None or box[2] < 0 or box[3] < 0 or (box[2] >= SMALLEST_FLOAT32 and box[3] >= SMALLEST_FLOAT32):
            continue  # an invalid viewBox is ignored by ``numbers`` and by svg2ooxml; a real one is fine
        if node.tag == tag("svg"):
            remove_element(node)
        elif node.tag in VIEWPORT_CONTENT:
            for child in list(node):
                node.remove(child)
            del node.attrib["viewBox"]
        else:
            continue
        emptied += 1
    if emptied:
        logger.warning("%d elements with a viewBox without area draw nothing", emptied)
    return emptied


def _fit(root: etree._Element, box: Optional[List[float]]) -> bool:
    """Shrink a canvas larger than a slide by giving the root a smaller ``width``/``height``. Returns whether it did."""
    width, height = _size_px(root, "width"), _size_px(root, "height")
    if width is None:  # as svg2ooxml sizes the slide: the attribute, else the viewBox, else its default
        width = box[2] if box is not None else DEFAULT_SIZE[0]
    if height is None:
        height = box[3] if box is not None else DEFAULT_SIZE[1]
    if max(width, height) <= MAX_CANVAS_PX:
        return False
    factor = MAX_CANVAS_PX / max(width, height)
    if box is None:
        root.set("viewBox", f"0 0 {fmt_number(width)} {fmt_number(height)}")
    root.set("width", f"{fmt_number(width * factor)}px")
    root.set("height", f"{fmt_number(height * factor)}px")
    logger.warning("canvas %.0f x %.0f px is larger than a slide; scaled by %.4f", width, height, factor)
    return True
