"""Rewrite the embedded bitmaps of an SVG into the form svg2ooxml converts correctly.

The SVGs produced upstream embed the whole source picture (often tens of
megabytes of base64) once per pictorial region, sized to the canvas, and show
one region of it through a rectangular ``clip-path``, usually inside a scaled
group; some are defined once and placed with ``<use>``, some sit under a skew.
svg2ooxml refuses any SVG above 20 MiB, misplaces a clipped bitmap under a
transform, drops a bitmap placed with ``<use>``, and stretches a rotated or
skewed bitmap into its bounding box (a PowerPoint picture cannot be skewed at
all). So, in this order, each bitmap is

1. cropped to its rectangular clip (the ``clip-path`` is then dropped),
2. resampled to a fixed number of pixels per user unit of its displayed size,
3. copied to wherever a ``<use>`` places it, and
4. when it ends up rotated or skewed, redrawn upright with the transform painted
   into its pixels (transparent outside), so the converter sees a plain picture.
"""
from __future__ import annotations

import base64
import binascii
import copy
import io
import logging
import math
import re
import warnings
from dataclasses import dataclass
from typing import Dict, Optional, Tuple
from urllib.parse import unquote, unquote_to_bytes

from lxml import etree
from PIL import Image, UnidentifiedImageError
from PIL.Image import DecompressionBombError, DecompressionBombWarning

from .geometry import (
    XLINK_HREF,
    Box,
    ancestors_matrix,
    apply,
    box,
    element_matrix,
    format_matrix,
    invert,
    is_axis_aligned,
    length,
    linear_scale,
    multiply,
    remove_element,
    tag,
)
from .bitmap_uses import inline_image_uses

logger = logging.getLogger(__name__)

# Pillow warns (and still decodes) between MAX_IMAGE_PIXELS and twice that; only above that it refuses. Set once at
# import: no per-call change of the process-global filters, so conversions in threads cannot interfere.
warnings.filterwarnings("ignore", category=DecompressionBombWarning)

DATA_URI = re.compile(r"^data:(?P<mime>image/[a-zA-Z0-9.+-]+);base64,(?P<payload>.*)$", re.DOTALL)
CLIP_REFERENCE = re.compile(r"^\s*url\(\s*['\"]?#([^)'\"]+)['\"]?\s*\)\s*$")


@dataclass(frozen=True)
class BitmapConfig:
    """Settings for bitmap rewriting.

    Attributes:
        pixels_per_unit: Target bitmap pixels per SVG user unit of display size.
        jpeg_quality: Quality used when a JPEG is re-encoded.
        stand_in_bytes: The length of a ``data:`` URI above which svg2ooxml is given a stand-in for the bitmap.
    """

    pixels_per_unit: float = 3.0
    jpeg_quality: int = 90
    stand_in_bytes: int = 65536   # an embedded bitmap whose data: URI is longer is kept out of the document svg2ooxml parses (``bitmap_swap``)


@dataclass(frozen=True)
class BitmapStats:
    """What ``rewrite_bitmaps`` did."""

    images: int
    cropped: int
    shrunk: int
    uses_inlined: int
    baked: int
    external_dropped: int = 0
    unreadable: int = 0
    respelled: int = 0

    @property
    def changed(self) -> bool:
        """True when the document was modified."""
        return bool(self.cropped or self.shrunk or self.uses_inlined or self.baked or self.external_dropped or self.unreadable
                    or self.respelled)


@dataclass(frozen=True)
class _Embedded:
    """One decoded embedded bitmap."""

    attribute: str
    mime: str
    raw: bytes
    image: Image.Image


def _is_embedded(reference: str) -> bool:
    """True for any ``data:`` reference, however spelled."""
    return reference.strip()[:5].lower() == "data:"


def _decode_data_uri(reference: str) -> Tuple[str, bytes]:
    """Split a ``data:`` URI into its declared MIME type (lower case, may be empty) and its decoded bytes.

    Raises:
        binascii.Error: The base64 payload is invalid.
    """
    head, _comma, payload = reference.strip()[5:].partition(",")
    parts = [part.strip().lower() for part in head.split(";")]
    if parts[-1] == "base64":
        text = re.sub(r"\s+", "", payload)
        return parts[0], base64.b64decode(unquote(text) if "%" in text else text, validate=True)  # "%3D" is a legal "="
    return parts[0], unquote_to_bytes(payload)


def _load(node: etree._Element) -> Optional[_Embedded]:
    """Decode an ``<image>``'s bitmap (content decides, not MIME); None if not embedded or unreadable.

    A readable one is rewritten to the canonical ``data:image/x;base64,...`` spelling.
    """
    attribute = "href" if node.get("href") else XLINK_HREF
    reference = node.get(attribute) or ""
    if not _is_embedded(reference):
        return None
    try:
        mime, raw = _decode_data_uri(reference)
        image = Image.open(io.BytesIO(raw))
        image.load()
    except (binascii.Error, ValueError, UnidentifiedImageError, OSError, SyntaxError, EOFError,
            DecompressionBombError) as error:
        logger.warning("embedded bitmap not readable, dropped: %r", error)
        return None
    if not mime.startswith("image/"):
        mime = f"image/{(image.format or 'png').lower()}"
    canonical = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"
    if reference != canonical:
        node.set(attribute, canonical)
    return _Embedded(attribute, mime, raw, image)


def _store(node: etree._Element, attribute: str, image: Image.Image, mime: str, cfg: BitmapConfig) -> None:
    """Write a bitmap back, keeping JPEG as JPEG and everything else as PNG (alpha preserved)."""
    buffer = io.BytesIO()
    if mime == "image/jpeg" and image.mode in ("RGB", "L"):
        image.save(buffer, "JPEG", quality=cfg.jpeg_quality)
        out_mime = "image/jpeg"
    else:
        image.save(buffer, "PNG", optimize=True)
        out_mime = "image/png"
    node.set(attribute, f"data:{out_mime};base64,{base64.b64encode(buffer.getvalue()).decode('ascii')}")


def _set_box(node: etree._Element, new_box: Box) -> None:
    """Make an ``<image>`` fill a box exactly."""
    for key, value in zip(("x", "y", "width", "height"), new_box):
        node.set(key, f"{value:.4f}".rstrip("0").rstrip("."))
    node.set("preserveAspectRatio", "none")


def _clip_holder(node: etree._Element) -> Optional[etree._Element]:
    """The element whose ``clip-path`` clips a bitmap and nothing else, in the bitmap's own user space.

    That is the bitmap itself, or an ancestor reached through groups that hold
    only the bitmap and add no transform below the clip.
    """
    holder = node
    while not holder.get("clip-path"):
        parent = holder.getparent()
        if parent is None or holder.get("transform") or parent.tag != tag("g"):
            return None
        if [child for child in parent if isinstance(child.tag, str)] != [holder]:
            return None
        holder = parent
    return holder


def _clip_rect(holder: etree._Element, clips: Dict[str, etree._Element]) -> Optional[Box]:
    """The clip of an element when it is one plain rectangle in that element's user space."""
    match = CLIP_REFERENCE.match(holder.get("clip-path") or "")
    clip = clips.get(match.group(1)) if match else None
    if clip is None or clip.get("transform") or clip.get("clipPathUnits", "userSpaceOnUse") != "userSpaceOnUse":
        return None
    children = [child for child in clip if isinstance(child.tag, str)]
    if len(children) != 1 or children[0].tag != tag("rect"):
        return None
    rect = children[0]
    if rect.get("transform") or rect.get("rx") or rect.get("ry"):
        return None
    return box(rect)


ALIGNMENTS = {"min": 0.0, "mid": 0.5, "max": 1.0}


def _fitting(node: etree._Element) -> Optional[Tuple[float, float, bool]]:
    """An image's ``preserveAspectRatio`` as (x alignment, y alignment, slice); None for "none"."""
    words = (node.get("preserveAspectRatio") or "xMidYMid meet").split()
    match = re.fullmatch(r"x(Min|Mid|Max)Y(Min|Mid|Max)", words[0]) if words else None
    if match is None:
        return None if words and words[0] == "none" else (0.5, 0.5, False)
    return ALIGNMENTS[match.group(1).lower()], ALIGNMENTS[match.group(2).lower()], "slice" in words[1:]


def _drawn_box(node: etree._Element, frame: Box, pixels: Tuple[int, int]) -> Tuple[Box, bool]:
    """Where the whole bitmap is painted relative to its box, and whether the box cuts it ("slice").

    With "meet" the bitmap is fitted inside the box (leaving margins), with "slice"
    it covers the box and sticks out; svg2ooxml ignores both and stretches.
    """
    fitting = _fitting(node)
    if fitting is None:
        return frame, False
    align_x, align_y, sliced = fitting
    scales = (frame[2] / pixels[0], frame[3] / pixels[1])
    scale = max(scales) if sliced else min(scales)
    width, height = pixels[0] * scale, pixels[1] * scale
    return (frame[0] + (frame[2] - width) * align_x, frame[1] + (frame[3] - height) * align_y, width, height), sliced


def _intersect(first: Optional[Box], second: Optional[Box]) -> Optional[Box]:
    """The overlap of two boxes; a missing box does not restrict. Empty overlaps give a zero-size box."""
    if first is None or second is None:
        return first or second
    left, top = max(first[0], second[0]), max(first[1], second[1])
    right, bottom = min(first[0] + first[2], second[0] + second[2]), min(first[1] + first[3], second[1] + second[3])
    return (left, top, max(0.0, right - left), max(0.0, bottom - top))


def _crop(image: Image.Image, drawn: Box, clip: Box) -> Optional[Tuple[Image.Image, Box]]:
    """Cut a bitmap down to its clip. Returns the cut bitmap and the box it now fills exactly."""
    left, top = max(drawn[0], clip[0]), max(drawn[1], clip[1])
    right, bottom = min(drawn[0] + drawn[2], clip[0] + clip[2]), min(drawn[1] + drawn[3], clip[1] + clip[3])
    if right <= left or bottom <= top:
        return None
    per_x, per_y = image.width / drawn[2], image.height / drawn[3]
    # Snap outwards to whole pixels, then derive the box from the snapped pixels so nothing shifts.
    px = (max(0, math.floor((left - drawn[0]) * per_x)), max(0, math.floor((top - drawn[1]) * per_y)),
          min(image.width, math.ceil((right - drawn[0]) * per_x)), min(image.height, math.ceil((bottom - drawn[1]) * per_y)))
    if px == (0, 0, image.width, image.height):
        return None
    cut_box = (drawn[0] + px[0] / per_x, drawn[1] + px[1] / per_y, (px[2] - px[0]) / per_x, (px[3] - px[1]) / per_y)
    return image.crop(px), cut_box


def _crop_and_shrink(node: etree._Element, clips: Dict[str, etree._Element], cfg: BitmapConfig) -> Tuple[bool, bool, bool]:
    """Crop one bitmap to its clip and resample it, in place. Returns (cropped, shrunk, unreadable)."""
    frame, embedded = box(node), _load(node)
    if embedded is None:
        reference = node.get("href") or node.get(XLINK_HREF) or ""
        if not _is_embedded(reference):
            return False, False, False
        # Embedded, yet not decodable: svg2ooxml would draw a black box or skip it, so drop it here.
        # An image/svg+xml picture is no bitmap: left to svg2ooxml as before (kept; counted in canonical form only).
        svg = re.match(r"\s*data:\s*image/svg\+xml", reference, re.IGNORECASE)
        if not svg:
            remove_element(node)
        return False, False, not svg or DATA_URI.match(reference) is not None
    if frame is None:
        return False, False, False
    image = embedded.image
    cropped = False
    holder = _clip_holder(node)
    clip = _clip_rect(holder, clips) if holder is not None else None
    drawn, sliced = _drawn_box(node, frame, image.size)
    visible = _intersect(clip, frame if sliced else None)
    cut = _crop(image, drawn, visible) if visible is not None else None
    if cut is not None:
        image, frame = cut
        _set_box(node, frame)
        if clip is not None:
            del holder.attrib["clip-path"]
        cropped = True
    elif drawn != frame and not sliced:
        frame = drawn  # "meet" margins: the bitmap fills only part of its box
        _set_box(node, frame)

    density = linear_scale(element_matrix(node)) * cfg.pixels_per_unit
    # Never go below the target in either direction, so the picture stays sharp however it is fitted.
    factor = max(frame[2] * density / image.width, frame[3] * density / image.height)
    shrunk = factor < 1.0
    if shrunk:
        image = image.resize((max(1, round(image.width * factor)), max(1, round(image.height * factor))), Image.LANCZOS)
    if not cropped and not shrunk:
        return False, False, False
    before = node.get(embedded.attribute)
    _store(node, embedded.attribute, image, embedded.mime, cfg)
    if not cropped and len(node.get(embedded.attribute)) >= len(before):
        node.set(embedded.attribute, before)
        return False, False, False
    return cropped, shrunk, False


def _is_drawn(node: etree._Element) -> bool:
    """False for content that is only a definition (inside defs, a symbol, a clip, a marker...)."""
    hidden = {tag(name) for name in ("defs", "symbol", "clipPath", "mask", "marker", "pattern")}
    return not any(ancestor.tag in hidden for ancestor in node.iterancestors())


def _bake(node: etree._Element, cfg: BitmapConfig) -> bool:
    """Paint the rotation or skew of one bitmap into its pixels, leaving an upright picture."""
    matrix = element_matrix(node)
    if is_axis_aligned(matrix) or _clip_holder(node) is not None or not _is_drawn(node):
        return False
    frame, embedded = box(node), _load(node)
    from_root = invert(ancestors_matrix(node))
    if frame is None or embedded is None or from_root is None:
        return False
    image = embedded.image
    drawn, _sliced = _drawn_box(node, frame, image.size)  # already cut to its box by _crop_and_shrink
    # Source pixel -> document user space.
    to_root = multiply(matrix, (drawn[2] / image.width, 0.0, 0.0, drawn[3] / image.height, drawn[0], drawn[1]))
    to_source = invert(to_root)
    if to_source is None:
        return False
    corners = [apply(to_root, x, y) for x, y in ((0, 0), (image.width, 0), (0, image.height), (image.width, image.height))]
    left, top = min(c[0] for c in corners), min(c[1] for c in corners)
    right, bottom = max(c[0] for c in corners), max(c[1] for c in corners)
    density = min(cfg.pixels_per_unit, 2.0 / max(linear_scale(to_root), 1e-9))  # at most 2x the source detail
    size = (max(1, math.ceil((right - left) * density)), max(1, math.ceil((bottom - top) * density)))
    # Output pixel -> document user space -> source pixel, in Pillow's (a, b, c, d, e, f) row order.
    step = multiply(to_source, (1.0 / density, 0.0, 0.0, 1.0 / density, left, top))
    baked = image.convert("RGBA").transform(size, Image.AFFINE, (step[0], step[2], step[4], step[1], step[3], step[5]),
                                            resample=Image.BICUBIC)
    _store(node, embedded.attribute, baked, "image/png", cfg)
    _set_box(node, (left, top, size[0] / density, size[1] / density))
    # The picture is now expressed in document space; cancel the transforms above it.
    node.set("transform", format_matrix(from_root))
    return True


def _drop_external_images(root: etree._Element) -> int:
    """Remove every ``<image>`` that is not embedded as a ``data:`` URI. Returns images removed.

    svg2ooxml reads an image given as a path or ``file://`` URL from the local disk
    and embeds it in the PPTX. With SVGs from outside that would hand out any image
    file the service can read, so only embedded bitmaps are let through.
    """
    dropped = 0
    for node in list(root.iter(tag("image"))):
        reference = (node.get("href") or node.get(XLINK_HREF) or "").strip()
        if reference.lower().startswith("data:") or node.getparent() is None:
            continue
        logger.warning("removed an image that is not embedded (data: URI): %.80s", reference)
        remove_element(node)
        dropped += 1
    return dropped


def rewrite_bitmaps(root: etree._Element, cfg: BitmapConfig) -> BitmapStats:
    """Crop, resample, inline and straighten every embedded bitmap of a parsed SVG, in place."""
    dropped = _drop_external_images(root)
    clips = {clip.get("id"): clip for clip in root.iter(tag("clipPath")) if clip.get("id")}
    images = cropped = shrunk = unreadable = respelled = 0
    for node in list(root.iter(tag("image"))):  # a list: unreadable bitmaps are removed on the way
        images += 1
        before = node.get("href") or node.get(XLINK_HREF)
        did_crop, did_shrink, is_unreadable = _crop_and_shrink(node, clips, cfg)
        unreadable += is_unreadable
        respelled += (node.get("href") or node.get(XLINK_HREF)) != before
        cropped += did_crop
        shrunk += did_shrink
    inlined = inline_image_uses(root)  # after the pass above, so each shared bitmap is processed once
    baked = sum(_bake(node, cfg) for node in list(root.iter(tag("image"))))
    return BitmapStats(images, cropped, shrunk, inlined, baked, dropped, unreadable, respelled)
