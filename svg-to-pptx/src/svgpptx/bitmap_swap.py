"""Keep the bytes of large embedded bitmaps out of the document svg2ooxml parses, and put them back into the package.

svg2ooxml parses with libxml2's default limits: one attribute value over 10,000,000 bytes makes it write a slide
with no shapes at all, and it refuses a document over 20 MiB. An ordinary figure with one photograph (a 2336 x 1752
PNG is 10.3 MB of base64) hits the first, the model's files with several pictures hit the second. svg2ooxml does
not look at the pixels of a bitmap it places: it stores the bytes it is given as ``ppt/media/imageN``. So, once
our own bitmap pass has cropped, resampled and straightened every bitmap (``bitmaps``), each one above a small
size is replaced by a stand-in of the same format, mode and pixel dimensions and a few kilobytes, the document is
converted, and ``restore`` (through ``package.repair_package``) writes the original bytes over every stand-in it
finds in the package. A stand-in is recognised by the hash of its bytes; bitmaps with the same content share one.

A bitmap svg2ooxml may repaint (under a ``mask``, under a filter other than a shadow on bitmaps alone, or inside a
pattern, mask, marker or clip path) is left as it is and converts as it always did (``bitmap_filters`` has removed
the filters that ruin a picture). Should a stand-in not come back out of the package all the same, the
conversion fails (``package.repair_package``): a blank picture is never delivered.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import logging
from dataclasses import dataclass
from typing import Dict, FrozenSet, Mapping, Optional, Set, Tuple

from lxml import etree
from PIL import Image, PngImagePlugin, UnidentifiedImageError
from PIL.Image import DecompressionBombError

from .bitmap_filters import placed_untouched
from .bitmaps import _decode_data_uri, _is_embedded
from .geometry import XLINK_HREF, tag

logger = logging.getLogger(__name__)
REPAINTED_INSIDE = frozenset(tag(name) for name in ("pattern", "mask", "marker", "clipPath"))
REPAINTING = ("mask", "filter")
FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg"}


@dataclass(frozen=True)
class Swaps:
    """The stand-ins written into a document: the hash of each stand-in's bytes and the bitmap it stands for."""

    originals: Mapping[str, bytes]
    passed: FrozenSet[str] = frozenset()   # hashes of the embedded bitmaps left in the document as they were

    def __bool__(self) -> bool:
        return bool(self.originals)


def digest(data: bytes) -> str:
    """The identity of a bitmap's bytes."""
    return hashlib.sha256(data).hexdigest()


def _repainted(node: etree._Element, shadowed: Set[etree._Element]) -> bool:
    """True when svg2ooxml may work on the pixels of this bitmap rather than place it."""
    current: Optional[etree._Element] = node
    names = ("mask",) if node in shadowed else REPAINTING
    while current is not None:
        if current.tag in REPAINTED_INSIDE or any((current.get(name) or "none").strip() != "none" for name in names):
            return True
        if any(name in (current.get("style") or "") for name in names):
            return True
        current = current.getparent()
    return False


def _stand_in(raw: bytes, number: int) -> Optional[Tuple[str, bytes]]:
    """A bitmap of the same format, mode and size as ``raw`` in a few kilobytes: (MIME type, bytes); None when there is none."""
    try:
        with Image.open(io.BytesIO(raw)) as image:
            kind, mode, size = image.format, image.mode, image.size
        if kind not in FORMATS:
            return None
        blank = Image.new(mode, size)
        buffer = io.BytesIO()
        if kind == "PNG":
            note = PngImagePlugin.PngInfo()
            note.add_text("svgpptx-stand-in", str(number))   # makes the bytes of every stand-in different
            blank.save(buffer, "PNG", pnginfo=note)
        else:
            blank.save(buffer, "JPEG", quality=30, comment=f"svgpptx-stand-in {number}".encode("ascii"))
    except (ValueError, UnidentifiedImageError, OSError, SyntaxError, EOFError, DecompressionBombError):
        return None
    return FORMATS[kind], buffer.getvalue()


def substitute(root: etree._Element, threshold: int) -> Swaps:
    """Replace every embedded bitmap whose ``data:`` URI is longer than ``threshold`` by a stand-in, in place."""
    originals: Dict[str, bytes] = {}
    passed = set()
    made: Dict[str, Tuple[str, bytes]] = {}   # hash of the original -> its stand-in
    shadowed = placed_untouched(root)
    for node in root.iter(tag("image")):
        attribute = "href" if node.get("href") else XLINK_HREF
        reference = node.get(attribute) or ""
        if not _is_embedded(reference):
            continue
        try:
            _, raw = _decode_data_uri(reference)
        except (binascii.Error, ValueError):
            continue
        key = digest(raw)
        if len(reference) <= threshold or _repainted(node, shadowed):
            passed.add(key)
            continue
        if key not in made:
            stand_in = _stand_in(raw, len(made))
            if stand_in is None:
                passed.add(key)
                continue
            made[key] = stand_in
            originals[digest(stand_in[1])] = raw
        mime, data = made[key]
        node.set(attribute, f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}")
    if originals:
        logger.info("kept %d large bitmaps out of the document given to svg2ooxml", len(originals))
    return Swaps(originals, frozenset(passed))


def count_certain(root: etree._Element) -> int:
    """The pictures and non-empty texts a document draws: what a slide without shapes cannot be the right answer to.

    Shapes are not counted: one without size or paint draws nothing, and telling is the converter's matter. Nor is
    anything that stands where nothing is rendered - in definitions, and equally in a style sheet, a title, a shape
    or an unknown element, where the lenient reading of a broken file can leave a whole drawing.
    """
    rendering = {tag(name) for name in ("svg", "g", "a", "switch")}
    found = 0
    for node in root.iter(tag("image"), tag("text")):
        if any(ancestor.tag not in rendering for ancestor in node.iterancestors()):
            continue
        if node.tag == tag("image"):
            found += _is_embedded(node.get("href") or node.get(XLINK_HREF) or "")
        else:
            found += bool("".join(str(piece) for piece in node.itertext()).strip())
    return found


def restore(data: bytes, swaps: Swaps) -> bytes:
    """The bytes to store for one media part: the original when ``data`` is a stand-in, else ``data``."""
    return swaps.originals.get(digest(data), data) if swaps else data
