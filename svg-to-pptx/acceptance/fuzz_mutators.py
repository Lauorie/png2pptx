"""Deterministic mutations of SVG documents for the corpus fuzzer: byte level and tree level."""
from __future__ import annotations

from random import Random
from typing import Callable, List, Sequence

from lxml import etree

NASTY_VALUES: Sequence[str] = (
    "", " ", "0", "-1", "-0", "1e309", "-1e309", "NaN", "inf", "1e-320", "99999999999999999999", "0x10", "1,2", "50%", "-50%",
    "1em", "calc(1px + 2%)", "var(--x)", "none", "auto", "inherit", "url(#missing)", "url(#)", "#", "#fff", "#gggggg",
    "rgb(300,-1,0)", "currentColor", "matrix(1 0 0 1)", "rotate(1e309)", "scale(0)", "translate(NaN)", "M0 0L", "M 0 0 A 0 0 0 0 0 0 0",
    "\x00", "﻿", "퟿\U0010ffff", "<&>\"'", "javascript:alert(1)", "file:///etc/passwd", "http://127.0.0.1:9/x",
    "data:image/png;base64,AAAA", "A" * 5000, "1 " * 3000, "é" * 300,
)
NASTY_NAMES: Sequence[str] = ("x", "y", "width", "height", "d", "points", "transform", "style", "fill", "stroke", "href", "id", "class",
                              "font-size", "viewBox", "clip-path", "filter", "mask", "marker-end", "opacity", "stroke-dasharray",
                              "rx", "r", "text-anchor", "{http://www.w3.org/1999/xlink}href", "{http://www.w3.org/XML/1998/namespace}space")
SVG_TAGS: Sequence[str] = ("g", "rect", "circle", "path", "text", "tspan", "use", "image", "defs", "clipPath", "marker", "linearGradient",
                           "stop", "style", "svg", "symbol", "mask", "filter", "foreignObject", "a", "switch", "pattern", "textPath")
SVG_NS = "http://www.w3.org/2000/svg"


def flip_bytes(data: bytes, rng: Random) -> bytes:
    """Replace a few bytes with random ones."""
    out = bytearray(data)
    for _ in range(rng.randint(1, 8)):
        if out:
            out[rng.randrange(len(out))] = rng.randrange(256)
    return bytes(out)


def delete_span(data: bytes, rng: Random) -> bytes:
    """Remove a run of bytes."""
    if len(data) < 2:
        return data
    start = rng.randrange(len(data))
    return data[:start] + data[start + rng.randint(1, max(1, len(data) // 20)):]


def duplicate_span(data: bytes, rng: Random) -> bytes:
    """Repeat a run of bytes in place."""
    if len(data) < 2:
        return data
    start = rng.randrange(len(data))
    span = data[start:start + rng.randint(1, max(1, len(data) // 50))]
    return data[:start] + span * rng.randint(2, 4) + data[start:]


def truncate(data: bytes, rng: Random) -> bytes:
    """Cut the document off somewhere."""
    return data[:rng.randrange(len(data) + 1)]


def insert_junk(data: bytes, rng: Random) -> bytes:
    """Insert markup-significant junk at a random place."""
    junk = rng.choice((b"<", b">", b"&", b"&#x0;", b"&amp", b"]]>", b"<!--", b"<![CDATA[", b"<?xml?>", b"\x00", b"\xff\xfe", b'"', b"'",
                       b"<svg>", b"</g>", b"<!DOCTYPE x [<!ENTITY a 'b'>]>", b"\xed\xa0\x80"))
    at = rng.randrange(len(data) + 1)
    return data[:at] + junk + data[at:]


def _tree_mutation(change: Callable[[etree._Element, List[etree._Element], Random], None]) -> Callable[[bytes, Random], bytes]:
    def mutate(data: bytes, rng: Random) -> bytes:
        try:
            root = etree.fromstring(data, etree.XMLParser(recover=True, huge_tree=True, resolve_entities=False, no_network=True))
        except (etree.XMLSyntaxError, ValueError):
            return flip_bytes(data, rng)
        if root is None:
            return flip_bytes(data, rng)
        elements = [node for node in root.iter() if isinstance(node.tag, str)]
        for _ in range(rng.randint(1, 4)):
            change(root, elements, rng)
        try:
            return etree.tostring(root, encoding="utf-8")
        except (ValueError, etree.SerialisationError):
            return flip_bytes(data, rng)
    return mutate


def _set_attribute(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    names = list(node.attrib) or list(NASTY_NAMES)
    name = rng.choice(names) if rng.random() < 0.6 else rng.choice(NASTY_NAMES)
    try:
        node.set(name, rng.choice(NASTY_VALUES))
    except ValueError:
        node.set(name, "0")


def _drop_attribute(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    if node.attrib:
        del node.attrib[rng.choice(list(node.attrib))]


def _delete_element(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    parent = node.getparent()
    if parent is not None:
        parent.remove(node)
        elements[:] = [item for item in elements if item is not node and node not in item.iterancestors()]
        if not elements:
            elements.append(root)


def _duplicate_subtree(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    parent = node.getparent()
    if parent is not None and len(list(node.iter())) < 400:
        import copy
        parent.insert(rng.randrange(len(parent) + 1), copy.deepcopy(node))


def _move_subtree(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node, target = rng.choice(elements), rng.choice(elements)
    if node is not root and node is not target and node not in target.iterancestors():
        target.append(node)


def _rename(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    rng.choice(elements).tag = f"{{{SVG_NS}}}{rng.choice(SVG_TAGS)}"


def _nest_deeply(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    for _ in range(rng.choice((20, 200, 1200))):
        child = etree.SubElement(node, f"{{{SVG_NS}}}g")
        node = child
    etree.SubElement(node, f"{{{SVG_NS}}}rect", width="10", height="10")


def _set_text(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    try:
        node.text = rng.choice(NASTY_VALUES)
    except ValueError:
        node.text = "x"


def _self_reference(root: etree._Element, elements: List[etree._Element], rng: Random) -> None:
    node = rng.choice(elements)
    node.set("id", "loop")
    etree.SubElement(node, f"{{{SVG_NS}}}use", href="#loop")
    node.set(rng.choice(("clip-path", "mask", "filter", "fill", "marker-end")), "url(#loop)")


BYTE_MUTATORS: Sequence[Callable[[bytes, Random], bytes]] = (flip_bytes, delete_span, duplicate_span, truncate, insert_junk)
TREE_MUTATORS: Sequence[Callable[[bytes, Random], bytes]] = tuple(_tree_mutation(change) for change in (
    _set_attribute, _set_attribute, _drop_attribute, _delete_element, _duplicate_subtree, _move_subtree, _rename, _nest_deeply,
    _set_text, _self_reference))


def mutate_bytes(data: bytes, rng: Random) -> bytes:
    """Apply one to three randomly chosen mutations (tree level twice as often as byte level)."""
    for _ in range(rng.randint(1, 3)):
        pool = TREE_MUTATORS if rng.random() < 0.67 else BYTE_MUTATORS
        data = rng.choice(pool)(data, rng)
    return data
