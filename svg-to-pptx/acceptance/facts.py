"""Facts about what a document shows, shared by the SVG side and the PPTX side."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

Box = Tuple[float, float, float, float]  # left, top, right, bottom as fractions of the canvas


@dataclass(frozen=True)
class TextFact:
    """One piece of text and where it sits."""

    text: str
    bbox: Box


@dataclass(frozen=True)
class SvgFacts:
    """What Chromium rendered for an SVG."""

    width: int                       # pixels of the rendered picture
    height: int
    texts: Tuple[TextFact, ...]      # one per rendered <text> element with characters
    images_rendered: int             # <image> instances drawn (data decodes), <use> expanded
    images_broken: int               # <image> elements whose data does not decode (they draw nothing)
    fonts_requested: Tuple[str, ...]
    parsed_as_xml: bool              # False when the file is not well-formed and was parsed by HTML rules
    lines: Tuple[str, ...] = ()      # runs of characters laid out one after another on one line (see render_chromium)


@dataclass(frozen=True)
class Inventory:
    """What is on the first slide of a PPTX."""

    native_shapes: int               # p:sp and p:cxnSp, groups expanded
    pictures: int                    # p:pic
    text_boxes: Tuple[TextFact, ...]  # shapes carrying characters; bbox is the shape frame
    paragraphs: Tuple[str, ...] = ()  # the text of every paragraph line (a:p split at a:br), in document order
