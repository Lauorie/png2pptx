"""Keep the conversion off the network and out of the home directory.

svg2ooxml registers every ``@font-face`` rule of a document with a font loader that downloads
remote sources and caches them under ``~/.cache`` (``ir/entrypoints.py`` builds the fetcher with
``allow_network=True``; there is no option to turn that off). This module removes what could make it
do so, before the converter sees the document:

* ``@import`` rules are dropped (an imported style sheet - Google Fonts' CSS, say - is never loaded);
* ``@font-face`` sources are cut down to embedded ``data:`` URIs; a rule left without a source goes;
* SVG ``<font-face-uri>`` elements that do not point at a ``data:`` URI go.

What was cut is counted (the ``external_fonts_dropped`` statistic) but is no warning: svg2ooxml never
used such a font either way - it only tried to fetch it - so the output is the same, and the 25
official development files all import Google Fonts. The cache directory svg2ooxml insists on creating
for embedded fonts is redirected to a temporary one.
"""
from __future__ import annotations

import logging
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator, List, Optional, Tuple

import tinycss2
from lxml import etree

from .geometry import tag

logger = logging.getLogger(__name__)
FONT_CACHE_ENV = "SVG2OOXML_FONT_CACHE_DIR"  # svg2ooxml.services.fonts.fetcher.ENV_FONT_CACHE_DIR
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


@dataclass(frozen=True)
class ExternalStats:
    """What was removed from one document."""

    fonts: int = 0     # @font-face rules / font-face-uri elements that had a source other than an embedded one
    imports: int = 0   # @import rules

    @property
    def total(self) -> int:
        """Everything removed."""
        return self.fonts + self.imports


def _is_url(token: Any) -> Optional[str]:
    """The URL of a ``url()`` token or function, None for any other token."""
    if token.type == "url":
        return str(token.value)
    if token.type == "function" and token.lower_name == "url":
        for argument in token.arguments:
            if argument.type == "string":
                return str(argument.value)
        return ""
    return None


def _alternatives(tokens: List[Any]) -> List[List[Any]]:
    """Split a ``src`` value at its top-level commas."""
    parts: List[List[Any]] = [[]]
    for token in tokens:
        if token.type == "literal" and token.value == ",":
            parts.append([])
        else:
            parts[-1].append(token)
    return parts


def _is_data(url: str) -> bool:
    return url.strip().lower().startswith("data:")


def _clean_font_face(rule: Any) -> Tuple[Optional[str], bool]:
    """The ``@font-face`` rule restricted to embedded sources (None when nothing is left) and whether it lost one."""
    others: List[str] = []
    kept: List[str] = []
    lost = False
    for item in tinycss2.parse_declaration_list(rule.content, skip_comments=True, skip_whitespace=True):
        if item.type == "error":
            continue  # a malformed declaration; tinycss2 cannot write it back and a browser ignores it
        if item.type != "declaration" or item.lower_name != "src":
            others.append(item.serialize())
            continue
        for alternative in _alternatives(item.value):
            urls = [url for url in map(_is_url, alternative) if url is not None]
            if urls and all(_is_data(url) for url in urls):
                kept.append(tinycss2.serialize(alternative).strip())
            elif urls:
                lost = True  # a remote or file source; local() alone has no url() and is ignored by svg2ooxml anyway
    if not kept:
        return None, lost
    return "@font-face{" + ";".join(others + ["src:" + ",".join(kept)]) + "}", lost


def _clean_sheet(text: str) -> Tuple[str, int, int]:
    """A style sheet without @import and non-embedded font sources; also the fonts and imports removed."""
    fonts = imports = 0
    out: List[str] = []
    changed = False
    for rule in tinycss2.parse_stylesheet(text, skip_comments=True, skip_whitespace=True):
        if rule.type == "error":  # cannot be written back; a browser skips it
            changed = True
            continue
        keyword = rule.lower_at_keyword if rule.type == "at-rule" else None
        if keyword == "import":
            imports += 1
            changed = True
        elif keyword == "font-face":
            cleaned, lost = _clean_font_face(rule)
            fonts += lost
            changed = changed or lost or cleaned is None
            if cleaned is not None:
                out.append(cleaned if lost else rule.serialize())
        else:
            out.append(rule.serialize())
    return ("\n".join(out) if changed else text), fonts, imports


def drop_external_resources(root: etree._Element) -> ExternalStats:
    """Remove the font and style-sheet references that svg2ooxml would fetch or cache.

    Args:
        root: The parsed document (modified in place).

    Returns:
        How many font references and imports were removed.
    """
    fonts = imports = 0
    for sheet in root.iter(tag("style")):
        if not sheet.text:
            continue
        sheet.text, lost, imported = _clean_sheet(sheet.text)
        fonts, imports = fonts + lost, imports + imported
    for uri in list(root.iter(tag("font-face-uri"))):
        href = uri.get(XLINK_HREF) or uri.get("href") or ""
        if not _is_data(href):
            parent = uri.getparent()
            if parent is not None:
                parent.remove(uri)
                fonts += 1
    return ExternalStats(fonts, imports)


@contextmanager
def private_font_cache() -> Iterator[str]:
    """Point svg2ooxml's font cache at a temporary directory for the duration of one conversion."""
    previous = os.environ.get(FONT_CACHE_ENV)
    with tempfile.TemporaryDirectory(prefix="svgpptx_fonts_") as folder:
        os.environ[FONT_CACHE_ENV] = folder
        try:
            yield folder
        finally:
            if previous is None:
                os.environ.pop(FONT_CACHE_ENV, None)
            else:
                os.environ[FONT_CACHE_ENV] = previous
