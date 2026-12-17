"""Refuse a document whose embedded bitmaps would decode to more pixels than can be held, before any is decoded.

A bitmap of a megabyte can decode to gigabytes: a 13,300 x 13,300 PNG of 0.9 MB took 4.2 s and 1.5 GB, eight of
them ran into the time limit. Pillow cannot decode a PNG at reduced size, so there is nothing cheaper to do with
such a picture than not to open it. The width and height are read from the header of every embedded bitmap
(nothing is decompressed for that) and the document is refused when one bitmap, or all of them together, exceed
``Limits.max_image_pixels`` / ``Limits.max_document_pixels``.
"""
from __future__ import annotations

import binascii
import io
import logging
from typing import List, Tuple

from lxml import etree
from PIL import Image, UnidentifiedImageError
from PIL.Image import DecompressionBombError

from .bitmaps import _decode_data_uri, _is_embedded
from .complexity import TooComplexError
from .geometry import XLINK_HREF, tag
from .limits import DEFAULT_LIMITS, Limits

logger = logging.getLogger(__name__)


def header_pixels(reference: str) -> int:
    """Width times height of an embedded bitmap as its header states them; 0 when it will not be decoded at all."""
    try:
        _, raw = _decode_data_uri(reference)
        with Image.open(io.BytesIO(raw)) as image:  # reads the header only
            width, height = image.size
    except (binascii.Error, ValueError, UnidentifiedImageError, OSError, SyntaxError, EOFError, DecompressionBombError):
        return 0  # not decodable, or so large that Pillow refuses it by its header: the bitmap pass drops it without decoding
    return int(width) * int(height)


def measure_pixels(root: etree._Element) -> Tuple[int, int]:
    """(pixels of the largest embedded bitmap, pixels of all of them) of a parsed document."""
    sizes: List[int] = []
    for node in root.iter(tag("image")):
        reference = node.get("href") or node.get(XLINK_HREF) or ""
        if _is_embedded(reference):
            sizes.append(header_pixels(reference))
    return max(sizes, default=0), sum(sizes)


def check_pixels(root: etree._Element, limits: Limits = DEFAULT_LIMITS) -> Tuple[int, int]:
    """Raise ``TooComplexError`` for a document over the bitmap budgets of ``limits``; return what was measured."""
    largest, total = measure_pixels(root)
    if largest > limits.max_image_pixels:
        raise TooComplexError(f"the SVG embeds a bitmap of {largest} pixels, over the limit of {limits.max_image_pixels} "
                              "(max_image_pixels); it cannot be decoded in the memory a conversion may use")
    if total > limits.max_document_pixels:
        raise TooComplexError(f"the SVG embeds bitmaps of {total} pixels in all, over the limit of {limits.max_document_pixels} "
                              "(max_document_pixels); they cannot be decoded in the time a conversion may take")
    return largest, total
