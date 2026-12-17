"""Keep the numbers of a slide inside what DrawingML allows.

A shape that is huge (``width="1e30"``, a ``scale(1e30)``) or far away comes out of svg2ooxml as an integer the
schema rejects (``a:off`` is a signed 64-bit-ish ``ST_Coordinate``, ``a:ext`` an ``ST_PositiveCoordinate``, a line
width at most 1584 pt, a font size 1 to 4000 pt ...) - PowerPoint then repairs or refuses the file. Every such
attribute is clamped to its range; the shape keeps its place as far as the range allows, and a shape that far outside
the slide is not visible either way.
"""
from __future__ import annotations

import re
from typing import Dict, Tuple

from lxml import etree

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
COORDINATE = (-27273042329600, 27273042316900)
POSITIVE = (0, 27273042316900)
INT32 = (-2147483648, 2147483647)
FONT = (100, 400000)
SPACING = (-400000, 400000)
RANGES: Dict[str, Dict[str, Tuple[int, int]]] = {
    f"{{{A_NS}}}off": {"x": COORDINATE, "y": COORDINATE},
    f"{{{A_NS}}}chOff": {"x": COORDINATE, "y": COORDINATE},
    f"{{{A_NS}}}pt": {"x": COORDINATE, "y": COORDINATE},
    f"{{{A_NS}}}ext": {"cx": POSITIVE, "cy": POSITIVE},
    f"{{{A_NS}}}chExt": {"cx": POSITIVE, "cy": POSITIVE},
    f"{{{A_NS}}}path": {"w": POSITIVE, "h": POSITIVE},
    f"{{{A_NS}}}arcTo": {"wR": COORDINATE, "hR": COORDINATE, "stAng": INT32, "swAng": INT32},
    f"{{{A_NS}}}ln": {"w": (0, 20116800)},
    f"{{{A_NS}}}rPr": {"sz": FONT, "spc": SPACING},
    f"{{{A_NS}}}defRPr": {"sz": FONT, "spc": SPACING},
    f"{{{A_NS}}}endParaRPr": {"sz": FONT, "spc": SPACING},
    f"{{{A_NS}}}ds": {"d": (0, INT32[1]), "sp": (0, INT32[1])},
    f"{{{P_NS}}}sldSz": {"cx": (914400, 51206400), "cy": (914400, 51206400)},
}
INTEGER = re.compile(r"^-?[0-9]+$")


def clamp_numbers(xml: bytes) -> Tuple[bytes, int]:
    """The part with every out-of-range attribute of ``RANGES`` clamped, and how many were. Unchanged bytes when none."""
    root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    clamped = 0
    for node in root.iter(*RANGES):
        for name, (low, high) in RANGES[node.tag].items():
            value = node.get(name)
            if value is None or not INTEGER.match(value):
                continue
            number = int(value)
            if not low <= number <= high:
                node.set(name, str(min(max(number, low), high)))
                clamped += 1
    if not clamped:
        return xml, 0
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True), clamped
