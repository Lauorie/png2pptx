"""Parse an SVG that is not well-formed XML the way a browser would.

The SVGs come from a language model and now and then carry an HTML entity
(``&times;``), an unclosed quote or a mismatched tag. A strict XML parser
rejects them and libxml2's recovery mode silently drops everything after the
error (half a figure). A browser showing the same markup inline applies the
HTML5 parsing rules, which keep going; html5lib implements those rules.
"""
from __future__ import annotations

import html.entities
import logging
import re
import xml.etree.ElementTree as ElementTree
from typing import Optional, Tuple

import html5lib
from lxml import etree

from .nesting import NestingTooDeepError

logger = logging.getLogger(__name__)
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_ENTITIES = frozenset(("amp", "lt", "gt", "quot", "apos"))
ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")


def _numeric_entities(svg_text: str) -> str:
    """Replace HTML named entities, which XML does not define, by character references."""
    def replace(match: "re.Match[str]") -> str:
        name = match.group(1)
        character = html.entities.html5.get(name + ";")
        if name in XML_ENTITIES or character is None:
            return match.group(0)
        return "".join(f"&#{ord(c)};" for c in character)
    return ENTITY.sub(replace, svg_text)

NOT_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")  # outside the Char production of XML 1.0


def _to_lxml(node: ElementTree.Element) -> Optional[etree._Element]:
    """Copy an html5lib (ElementTree) subtree into lxml, dropping what lxml cannot hold (iteratively: input may nest deeply)."""
    top = _copy_element(node)
    if top is None:
        return None
    pending = [(node, top)]
    while pending:
        source, copy = pending.pop()
        for child in source:
            converted = _copy_element(child)
            if converted is not None:
                copy.append(converted)
                pending.append((child, converted))
            elif child.tail:  # keep the characters that followed a dropped node
                if len(copy):
                    copy[-1].tail = (copy[-1].tail or "") + child.tail
                else:
                    copy.text = (copy.text or "") + child.tail
    return top


def _copy_element(node: ElementTree.Element) -> Optional[etree._Element]:
    """A childless lxml copy of one html5lib element with its attributes, text and tail; None for comments and unusable tags."""
    if not isinstance(node.tag, str):
        return None  # comments
    try:
        copy = etree.Element(node.tag, nsmap={None: SVG_NS, "xlink": XLINK_NS})
    except ValueError:
        return None
    for name, value in node.attrib.items():
        if name == "xmlns" or name.startswith(("xmlns:", "{http://www.w3.org/2000/xmlns/}")):
            continue
        try:
            copy.set(name, _xml_text(value))
        except ValueError:
            logger.warning("dropped malformed attribute %r", name)
    copy.text, copy.tail = _xml_text(node.text), _xml_text(node.tail)
    return copy


def _xml_text(value: Optional[str]) -> Optional[str]:
    """The text without the characters XML cannot hold (control characters, which no browser draws either)."""
    return NOT_XML.sub("", value) if value else value


class InvalidSvgError(ValueError):
    """The input cannot be read as an SVG document at all."""


def _require_svg(root: Optional[etree._Element]) -> etree._Element:
    """Return the root if it is an ``<svg>`` element."""
    if root is None or not isinstance(root.tag, str) or etree.QName(root).localname != "svg":
        raise InvalidSvgError("the input is not an SVG document")
    return root


def parse_svg(svg_text: str) -> Tuple[etree._Element, bool]:
    """Parse an SVG document, leniently when it is not well-formed.

    Returns:
        The root element and whether lenient parsing was needed.

    Raises:
        InvalidSvgError: When no ``<svg>`` root can be recovered at all.
        NestingTooDeepError: When the elements nest more than 2000 deep.
    """
    strict = etree.XMLParser(huge_tree=True, resolve_entities=False, no_network=True)
    data = svg_text.encode("utf-8")
    try:
        return _require_svg(etree.fromstring(data, strict)), False
    except etree.XMLSyntaxError as error:
        if "Excessive depth" in str(error):  # libxml2's limit of 2048 nested elements
            raise NestingTooDeepError("the SVG nests more than 2,047 elements deep, over the limit of 2,000 (max_parse_depth)") from error
        logger.warning("SVG is not well-formed XML (%s); parsing leniently", error)
    repaired = _numeric_entities(svg_text)
    try:
        return _require_svg(etree.fromstring(repaired.encode("utf-8"), strict)), True
    except etree.XMLSyntaxError:
        pass
    body = re.sub(r"^\s*<\?xml[^>]*\?>", "", repaired)
    document = html5lib.parse(body, treebuilder="etree", namespaceHTMLElements=True)
    found = document.find(f".//{{{SVG_NS}}}svg")
    root = _require_svg(_to_lxml(found) if found is not None else None)
    root.tail = None
    return root, True
