"""Count the SVG constructs a corpus really uses.

``inventory(paths)`` parses every file the way the converter does (leniently when it
is not well-formed) and counts, per category, how often each construct occurs and in
how many files: elements, attributes, CSS properties / selector kinds / at-rules,
length units, transform functions, path command letters, colour syntaxes, selected
enumerated values, writing systems of the text, and XML syntax features.

The feature matrix uses it to make sure every construct the development corpus
uses maps to a row (``tests/test_feature_matrix.py``); ``acceptance.inventory_doc``
turns it into ``docs/feature-inventory.md``.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import tinycss2
from lxml import etree

from svgpptx.lenient import parse_svg

logger = logging.getLogger(__name__)

__all__ = ["CATEGORIES", "DEFAULT_GLOBS", "default_corpus", "inventory"]

CATEGORIES = ("elements", "attributes", "css_properties", "css_selectors", "css_at_rules", "units", "transforms",
              "path_commands", "colors", "values", "scripts", "syntax")
# The development set: 50 SVGs next to this repository (read-only; never copied into it).
DEFAULT_GLOBS = ("banana3_*/svg/*.svg", "banana3_official_images/svg-official/*.svg")

PREFIXES = {"http://www.w3.org/2000/svg": "", "http://www.w3.org/1999/xlink": "xlink:",
            "http://www.w3.org/XML/1998/namespace": "xml:", "http://www.w3.org/1999/xhtml": "xhtml:"}
LENGTHS = frozenset(("x", "y", "x1", "y1", "x2", "y2", "cx", "cy", "r", "rx", "ry", "fx", "fy", "fr", "width", "height", "dx",
                     "dy", "stroke-width", "stroke-dashoffset", "stroke-dasharray", "font-size", "letter-spacing",
                     "word-spacing", "refX", "refY", "markerWidth", "markerHeight", "offset", "startOffset", "textLength",
                     "baseline-shift", "kerning"))
TRANSFORM_ATTRIBUTES = frozenset(("transform", "gradientTransform", "patternTransform"))
COLOURS = frozenset(("fill", "stroke", "stop-color", "color", "flood-color", "lighting-color"))
ENUMERATED = frozenset(("text-anchor", "dominant-baseline", "alignment-baseline", "font-weight", "font-style", "font-variant",
                        "writing-mode", "text-decoration", "stroke-linecap", "stroke-linejoin", "fill-rule", "clip-rule",
                        "display", "visibility", "overflow", "preserveAspectRatio", "markerUnits", "orient", "gradientUnits",
                        "spreadMethod", "clipPathUnits", "maskUnits", "patternUnits", "xml:space", "white-space",
                        "lengthAdjust", "vector-effect", "paint-order", "mix-blend-mode", "direction", "unicode-bidi"))
NUMBER = re.compile(r"(?<![\w#.])[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?([a-zA-Z%]*)")
FUNCTION = re.compile(r"([A-Za-z][A-Za-z0-9]*)\s*\(")
PATH_LETTER = re.compile(r"[MmZzLlHhVvCcSsQqTtAa]")
HEX = re.compile(r"#([0-9a-f]+)")
SCRIPTS = (("cjk-han", 0x3400, 0x9FFF), ("cjk-han", 0xF900, 0xFAFF), ("kana", 0x3040, 0x30FF),
           ("hangul", 0xAC00, 0xD7AF), ("cjk-punctuation", 0x3000, 0x303F), ("fullwidth", 0xFF00, 0xFFEF),
           ("latin-extended", 0x00A0, 0x024F), ("greek", 0x0370, 0x03FF), ("cyrillic", 0x0400, 0x04FF),
           ("hebrew", 0x0590, 0x05FF), ("arabic", 0x0600, 0x06FF), ("phonetic-extensions", 0x1D00, 0x1DBF),
           ("general-punctuation", 0x2000, 0x206F), ("super-subscript", 0x2070, 0x209F), ("currency", 0x20A0, 0x20CF),
           ("letterlike", 0x2100, 0x214F), ("arrows", 0x2190, 0x21FF), ("math-symbols", 0x2200, 0x22FF),
           ("enclosed-alphanumerics", 0x2460, 0x24FF), ("box-and-shapes", 0x2500, 0x25FF), ("symbols", 0x2600, 0x27BF),
           ("private-use", 0xE000, 0xF8FF), ("math-alphanumeric", 0x1D400, 0x1D7FF), ("emoji", 0x1F000, 0x1FAFF))
TEXT_CONTENT = frozenset(("text", "tspan", "textPath", "tref", "altGlyph", "a"))
SYNTAX = (("xml-declaration", re.compile(r"<\?xml\s")), ("doctype", re.compile(r"<!DOCTYPE", re.IGNORECASE)),
          ("cdata", re.compile(r"<!\[CDATA\[")), ("comment", re.compile(r"<!--")),
          ("processing-instruction", re.compile(r"<\?(?!xml\s)[A-Za-z]")),
          ("character-reference", re.compile(r"&#(?:[0-9]+|x[0-9a-fA-F]+);")),
          ("byte-order-mark", re.compile("^﻿")))
ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9]*);")
XML_ENTITIES = frozenset(("amp", "lt", "gt", "quot", "apos"))
SELECTOR_PARTS = (("attribute", re.compile(r"\[[^\]]*\]")), ("pseudo-element", re.compile(r"::[\w-]+|:(?:before|after|first-line|first-letter)\b")),
                  ("pseudo-class", re.compile(r":[\w-]+(?:\([^)]*\))?")), ("id", re.compile(r"#[\w-]+")),
                  ("class", re.compile(r"\.[A-Za-z_-][\w-]*")))
COMBINATORS = {">": "child", "+": "adjacent-sibling", "~": "general-sibling"}

Seen = dict[str, Counter[str]]


def _name(qualified: str) -> str:
    """``{ns}local`` as ``local`` for SVG / no namespace, ``xlink:local`` etc. for the known others."""
    qname = etree.QName(qualified)
    if qname.namespace is None:
        return qname.localname
    prefix = PREFIXES.get(qname.namespace)
    return f"{prefix}{qname.localname}" if prefix is not None else f"{{{qname.namespace}}}{qname.localname}"


def _colour_kind(value: str) -> str:
    """Which colour syntax a paint value uses."""
    text = value.strip().lower()
    match = FUNCTION.match(text)
    if match:
        return f"{match.group(1)}()"
    hex_match = HEX.fullmatch(text)
    if hex_match:
        return f"hex{len(hex_match.group(1))}"
    if text in ("none", "currentcolor", "transparent", "inherit", "context-fill", "context-stroke"):
        return text
    return "named" if text.isalpha() else "other"


def _value_key(name: str, value: str, element: str) -> str | None:
    """The ``values`` key of an attribute or property, or None when it is not tracked."""
    if name == "font-family":
        first = value.split(",", maxsplit=1)[0].strip().strip("'\"").lower()
        return f"font-family={first}"
    if name in ("href", "xlink:href") and element == "image":
        stripped = value.strip()
        if stripped.startswith("data:"):
            return "image-href=data:" + stripped[5:].split(";")[0].split(",")[0].strip().lower()
        return "image-href=" + ("fragment" if stripped.startswith("#") else "external")
    if name in ENUMERATED:
        return f"{name}=" + " ".join(value.split())
    return None


def _scan_value(seen: Seen, name: str, value: str, element: str) -> None:
    """Count the units, transforms, path commands, colours and tracked values in one attribute or property."""
    if name in LENGTHS:
        for match in NUMBER.finditer(value):
            seen["units"][match.group(1).lower() or "user"] += 1
    if name in TRANSFORM_ATTRIBUTES:
        seen["transforms"].update(FUNCTION.findall(value))
    if name == "d":
        seen["path_commands"].update(PATH_LETTER.findall(value))
    if name in COLOURS:
        seen["colors"][_colour_kind(value)] += 1
    key = _value_key(name, value, element)
    if key is not None:
        seen["values"][key] += 1


def _declarations(seen: Seen, tokens: Any, element: str) -> None:
    """Count the declarations of a style attribute or a rule body."""
    for item in tinycss2.parse_blocks_contents(tokens, skip_comments=True, skip_whitespace=True):
        if item.type != "declaration":
            continue
        seen["css_properties"][item.lower_name] += 1
        if item.important:
            seen["values"]["!important"] += 1
        _scan_value(seen, item.lower_name, tinycss2.serialize(item.value).strip(), element)


def _selector_kinds(selector_list: str) -> Counter[str]:
    """The simple-selector and combinator kinds used by a selector list."""
    kinds: Counter[str] = Counter()
    for selector in selector_list.split(","):
        rest = selector.strip()
        for kind, pattern in SELECTOR_PARTS:
            kinds[kind] += len(pattern.findall(rest))
            rest = pattern.sub(" ", rest) if kind == "attribute" else pattern.sub("", rest)
        for symbol, kind in COMBINATORS.items():
            kinds[kind] += rest.count(symbol)
            rest = rest.replace(symbol, ",")
        for group in rest.split(","):
            compounds = group.split()
            kinds["descendant"] += max(len(compounds) - 1, 0)
            kinds["universal"] += sum(1 for c in compounds if c.startswith("*"))
            kinds["type"] += sum(1 for c in compounds if c[:1].isalpha())
    return +kinds


def _sheet(seen: Seen, css: str) -> None:
    """Count the rules of a style sheet (recursing into conditional at-rules)."""
    for rule in tinycss2.parse_stylesheet(css, skip_comments=True, skip_whitespace=True):
        if rule.type == "qualified-rule":
            seen["css_selectors"].update(_selector_kinds(tinycss2.serialize(rule.prelude)))
            _declarations(seen, rule.content, "")
        elif rule.type == "at-rule":
            seen["css_at_rules"]["@" + rule.lower_at_keyword] += 1
            if rule.lower_at_keyword in ("media", "supports") and rule.content is not None:
                _sheet(seen, tinycss2.serialize(rule.content))


def _script(character: str) -> str:
    """The writing-system bucket of one character."""
    point = ord(character)
    if 0x20 <= point <= 0x7E:
        return "ascii"
    if unicodedata.combining(character):
        return "combining"
    for name, low, high in SCRIPTS:
        if low <= point <= high:
            return name
    return "other"


def _scripts(seen: Seen, node: etree._Element, name: str) -> None:
    """Count the characters a text-content element contributes (its text and its children's tails)."""
    if name not in TEXT_CONTENT:
        return
    pieces = [node.text or ""] + [child.tail or "" for child in node]
    seen["scripts"].update(_script(c) for c in "".join(pieces) if not c.isspace())


def _syntax(seen: Seen, text: str, recovered: bool) -> None:
    """Count XML syntax features of the raw document."""
    for name, pattern in SYNTAX:
        seen["syntax"][name] += len(pattern.findall(text))
    seen["syntax"]["html-entity"] += sum(1 for m in ENTITY.finditer(text) if m.group(1) not in XML_ENTITIES)
    seen["syntax"]["not-well-formed"] += int(recovered)


def _scan(text: str) -> tuple[Seen, bool]:
    """Count everything in one document; also report whether it needed lenient parsing."""
    seen: Seen = {category: Counter() for category in CATEGORIES}
    root, recovered = parse_svg(text.removeprefix("﻿"))  # as Converter.convert_file decodes it
    _syntax(seen, text, recovered)
    for node in root.iter():
        if not isinstance(node.tag, str):
            continue
        element = _name(node.tag)
        seen["elements"][element] += 1
        for raw_key, raw_value in node.attrib.items():
            attribute, value = _name(str(raw_key)), str(raw_value)
            seen["attributes"][attribute] += 1
            _scan_value(seen, attribute, value, element)
            if attribute == "style":
                _declarations(seen, value, element)
        if element == "style":
            _sheet(seen, "".join(str(piece) for piece in node.itertext()))
        _scripts(seen, node, element)
    return {category: +counter for category, counter in seen.items()}, recovered


def _relative_names(paths: list[Path]) -> dict[Path, str]:
    """Names of the files relative to their common directory."""
    if not paths:
        return {}
    base = Path(os.path.commonpath([str(p.parent) for p in paths]))
    return {p: str(p.relative_to(base)) for p in paths}


def inventory(paths: Iterable[Path]) -> dict[str, Any]:
    """Count the constructs used by some SVG files.

    Args:
        paths: SVG files (UTF-8, optional BOM).

    Returns:
        ``{"files": n, "recovered": [names], <category>: {construct: {"count": c, "files": f}}}``
        with one entry per category of :data:`CATEGORIES`, constructs sorted by name.
    """
    files = sorted(Path(p) for p in paths)
    names = _relative_names(files)
    totals: Seen = {category: Counter() for category in CATEGORIES}
    spread: Seen = {category: Counter() for category in CATEGORIES}
    recovered: list[str] = []
    for path in files:
        seen, was_recovered = _scan(path.read_bytes().decode("utf-8"))
        if was_recovered:
            recovered.append(names[path])
        for category in CATEGORIES:
            totals[category].update(seen[category])
            spread[category].update(seen[category].keys())
        logger.debug("scanned %s", path)
    result: dict[str, Any] = {"files": len(files), "recovered": sorted(recovered)}
    for category in CATEGORIES:
        result[category] = {key: {"count": totals[category][key], "files": spread[category][key]}
                            for key in sorted(totals[category])}
    return result


def default_corpus(base: Path) -> list[Path]:
    """The development-set SVGs under ``base`` (the directory that holds this repository)."""
    return sorted({path for pattern in DEFAULT_GLOBS for path in base.glob(pattern)})
