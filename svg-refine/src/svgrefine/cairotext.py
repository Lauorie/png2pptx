"""Text as cairosvg has to be given it to draw what PowerPoint shows.

cairosvg draws a run with one font, places every letter on its own advance and anchors every run on its own, by its
ink: Chinese, Japanese or Korean characters in a Latin face come out as boxes, kerning pairs come out loose, and a
label of several runs centred on x comes out scattered. On the copy a render is made from, each run of those
characters is put in a tspan of the a:ea face svgpptx gives it, every pair is moved by the kerning HarfBuzz gives it
(as LibreOffice and PowerPoint set it), and each centred or end-anchored line is set from its start, moved by its
advance as cairo lays it out, the way PowerPoint and browsers anchor a whole line.
"""
from __future__ import annotations

import os
import re
import subprocess
from copy import deepcopy
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from typing import List, Optional, Tuple

os.environ["FONTCONFIG_FILE"] = str(Path(__file__).with_name("fonts.conf"))   # read when cairo first loads a font
import cairocffi as cairo  # noqa: E402
import cairosvg.surface  # noqa: E402
from lxml import etree  # noqa: E402
from PIL import ImageFont  # noqa: E402

from .fonts import EAST_ASIAN, EAST_ASIAN_FACES, SVG, css_value, font_size_of, is_bold, is_italic, kind_of  # noqa: E402

EAST_ASIAN_RUN = "data-east-asian"
TSPAN = f"{{{SVG}}}tspan"
_CONTEXT = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 1, 1))
# Glyph advances as PowerPoint and LibreOffice lay them out. cairo's defaults round each advance to whole device
# pixels, which makes a label up to 4 % wider or narrower depending on the scale it is drawn at.
# text-rendering:geometricPrecision would turn hinting off too, but it also sets ANTIALIAS_BEST, which this cairo
# draws as boxes.
cairosvg.surface.TEXT_HINT_STYLE[None] = cairo.HINT_STYLE_NONE
cairosvg.surface.TEXT_HINT_METRICS[None] = cairo.HINT_METRICS_OFF
_UNHINTED = cairo.FontOptions()
_UNHINTED.set_hint_style(cairo.HINT_STYLE_NONE)
_UNHINTED.set_hint_metrics(cairo.HINT_METRICS_OFF)
_CONTEXT.set_font_options(_UNHINTED)


def _select(family: str, italic: bool, bold: bool, size: float) -> None:
    _CONTEXT.select_font_face(family, cairo.FONT_SLANT_ITALIC if italic else cairo.FONT_SLANT_NORMAL,
                              cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    _CONTEXT.set_font_size(size)


@lru_cache(maxsize=65536)
def _advance(family: str, italic: bool, bold: bool, size: float, letter: str) -> float:
    _select(family, italic, bold, size)
    return _CONTEXT.text_extents(letter)[4]


@lru_cache(maxsize=65536)
def _covered(family: str, italic: bool, bold: bool, letter: str) -> bool:
    _select(family, italic, bold, 10)
    return all(glyph[0] != 0 for glyph in _CONTEXT.get_scaled_font().text_to_glyphs(0, 0, letter, False))


def falls_back(letter: str, family: str, italic: bool, bold: bool) -> bool:
    """Whether PowerPoint draws a character in the run's East Asian face: a Chinese, Japanese or Korean one, or
    one the face of the family lacks (circled digits, symbols), which it takes from a face that has it."""
    return bool(EAST_ASIAN.match(letter)) or (not letter.isspace() and not _covered(family, italic, bold, letter))


def _font(node, css: str) -> Tuple[str, bool, bool]:
    family = (css_value(node, css, "font-family") or "sans-serif").split(",")[0].strip("\"' ")
    return (family, is_italic(css_value(node, css, "font-style") or "normal"),
            is_bold(css_value(node, css, "font-weight") or "normal"))


def _fallback_split(node, where: str, css: str) -> None:
    value = getattr(node, where)
    if not value or value.isascii():
        return
    host = node if where == "text" else node.getparent()
    font = _font(host, css)
    pieces = [(east, "".join(c for c, _ in group))
              for east, group in groupby(((c, falls_back(c, *font)) for c in value), key=lambda t: t[1])]
    if len(pieces) == 1 and not pieces[0][0]:
        return
    face = EAST_ASIAN_FACES.get(kind_of(css_value(host, css, "font-family") or ""), EAST_ASIAN_FACES["sans-serif"])
    first = 0 if pieces[0][0] else 1
    setattr(node, where, None if first == 0 else pieces[0][1])
    at = 0 if where == "text" else host.index(node) + 1
    for k in range(first, len(pieces), 2):
        run = etree.Element(TSPAN, {EAST_ASIAN_RUN: "", "style": f"font-family:'{face}'"})
        run.text, run.tail = pieces[k][1], pieces[k + 1][1] if k + 1 < len(pieces) else None
        host.insert(at, run)
        at += 1


def _numbers(value: Optional[str]) -> Optional[List[float]]:
    """A list of user-unit lengths; None if any has another unit."""
    out = []
    for part in (value or "").replace(",", " ").split():
        try:
            out.append(float(re.sub(r"px$", "", part)))
        except ValueError:
            return None
    return out


def _number(value: Optional[str]) -> Optional[float]:
    found = _numbers(value)
    return found[0] if found is not None and len(found) == 1 else None


@lru_cache(maxsize=256)
def _file(family: str, italic: bool, bold: bool) -> Tuple[str, int]:
    """The face fontconfig gives cairo's toy font API, which asks for medium weight unless bold."""
    name = re.sub(r"([-:,\\])", r"\\\1", family)
    found = subprocess.run(["fc-match", "--format=%{file}\t%{index}",
                            f"{name}:slant={100 if italic else 0}:weight={200 if bold else 100}"],
                           capture_output=True, text=True, check=True, timeout=60).stdout
    file, index = found.split("\t")
    return file, int(index)


@lru_cache(maxsize=16)
def _shaping(file: str, index: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(file, 1000, index=index, layout_engine=ImageFont.Layout.RAQM)


@lru_cache(maxsize=65536)
def _kern(family: str, italic: bool, bold: bool, pair: str) -> float:
    """A pair's kerning in em."""
    font = _shaping(*_file(family, italic, bold))
    return (font.getlength(pair) - font.getlength(pair[0]) - font.getlength(pair[1])) / 1000


def _wrap_tails(text) -> None:
    """Each tail into a tspan of its own, which can then carry per-letter dx; cairosvg draws it the same."""
    for run in list(text.iter(TSPAN)):
        if run.tail:
            wrapper = etree.Element(TSPAN)
            wrapper.text, run.tail = run.tail, None
            run.addnext(wrapper)


def _collapse(nodes: list, preserve: bool) -> None:
    """Each run's characters as cairosvg reads them, so that a list of per-letter values lines up with them."""
    trailing = True
    for node in nodes:
        chars = re.sub("[\n\r\t]", " ", node.text or "")
        if not preserve:
            chars = re.sub(" +", " ", re.sub("[\n\r]", "", (node.text or "").replace("\t", " ")))
            chars = chars.lstrip(" ") if trailing else chars
        node.text = chars or None
        trailing = chars.endswith(" ") if chars else trailing
    if not preserve and len(nodes) == 1 and nodes[0].text:
        nodes[0].text = nodes[0].text.rstrip(" ") or None


def _kerned(nodes: list, css: str) -> None:
    for node in nodes:
        chars = node.text or ""
        given = _numbers(node.get("dx"))
        if len(chars) < 2 or given is None:
            continue
        family, italic, bold = _font(node, css)
        size = font_size_of(node, css)
        shifts = [0.0] + [_kern(family, italic, bold, chars[k - 1:k + 1]) * size for k in range(1, len(chars))]
        if any(shifts):
            node.set("dx", " ".join(f"{(given[k] if k < len(given) else 0.0) + d:.4g}" for k, d in enumerate(shifts)))


def _width(chunk: list, css: str) -> float:
    total = 0.0
    for node in chunk:
        chars = node.text or ""
        total += sum((_numbers(node.get("dx")) or [])[:max(1, len(chars))])
        if chars:
            family, italic, bold = _font(node, css)
            total += sum(_advance(family, italic, bold, font_size_of(node, css), c) for c in chars)
    return total


def _anchored(text, nodes: list, css: str) -> None:
    """Every line of a centred or end-anchored label set from its start instead."""
    chunks: List[list] = []
    for node in nodes:
        if node is text or node.get("x") is not None:
            chunks.append([node])
        else:
            chunks[-1].append(node)
    for chunk in chunks:
        start = chunk[0]
        anchor = css_value(start, css, "text-anchor") or "start"
        if anchor not in ("middle", "end"):
            continue
        width = _width(chunk, css)
        x = _number(start.get("x")) or 0.0
        start.set("x", f"{x - (width / 2 if anchor == 'middle' else width):.3f}")
    for n in nodes:
        style = re.sub(r"(?:^|;)\s*text-anchor\s*:[^;]*", "", n.get("style") or "").strip("; ")
        n.set("style", "; ".join(p for p in (style, "text-anchor:start") if p))
        n.attrib.pop("text-anchor", None)


def for_cairo_text(root, css: str) -> None:
    for text in list(root.iter(f"{{{SVG}}}text")):
        for node in [text, *text.iter(TSPAN)]:
            if node.get(EAST_ASIAN_RUN) is None:
                _fallback_split(node, "text", css)
            if node is not text:
                _fallback_split(node, "tail", css)
        if any(isinstance(n.tag, str) and n.tag != TSPAN for n in text.iterdescendants()):
            continue                             # a textPath or link: left as cairosvg draws it
        _wrap_tails(text)
        nodes = [text, *text.iter(TSPAN)]
        _collapse(nodes, bool(text.xpath("boolean(ancestor-or-self::*[@xml:space='preserve'] | "
                                          ".//*[@xml:space='preserve'])")))
        if any(_number(n.get("x")) is None and n.get("x") is not None for n in nodes) or text.get("rotate"):
            continue                             # per-character positions: left as cairosvg draws them
        _kerned(nodes, css)
        _anchored(text, nodes, css)
    for text in list(root.iter(f"{{{SVG}}}text")):
        _stroke_beneath(text, css)


def stroke_first(node, css: str) -> bool:
    """Whether a text is outlined: its stroke painted first, beneath its fill (paint-order), so that the outline
    stands around the letters and takes nothing from them."""
    order = (css_value(node, css, "paint-order") or "normal").split()
    stroke = css_value(node, css, "stroke") or "none"
    return order[:1] == ["stroke"] and stroke != "none" and (_number(css_value(node, css, "stroke-width") or "1") or 0) > 0


def _stroke_beneath(text, css: str) -> None:
    """cairosvg knows no paint-order and strokes over the fill: an outlined text is drawn as two, the outline
    and then the letters over it."""
    if not stroke_first(text, css):
        return
    outline = deepcopy(text)
    outline.tail = None
    for node in [outline, *outline.iter(TSPAN)]:
        _styled(node, fill="none")
    for node in [text, *text.iter(TSPAN)]:
        _styled(node, stroke="none")
    text.addprevious(outline)


def _styled(node, **props: str) -> None:
    kept = [d.strip() for d in re.sub(r"(%s)\s*:[^;]*;?" % "|".join(props), "", node.get("style") or "").split(";") if d.strip()]
    node.set("style", "; ".join(kept + [f"{k}: {v}" for k, v in props.items()]))
