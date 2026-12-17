"""Candidate versions of a label: the model's text in the face it will get, one refitted to the original's glyphs,
and one with its words where the original's are.

All are only proposals; overlays.decide keeps whichever reproduces the original. Labels are measured character
by character as SVG lays them out: each tspan in its own face and size, shifted by its dx, its dy and
baseline-shift (sub- and superscripts) kept off the line's top.
"""
from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from typing import List, Optional, Tuple

from lxml import etree

from .config import Face, Text
from .cairotext import falls_back
from .fonts import (SVG, css_value, east_asian_for, face_file, face_for, is_bold, is_italic, measuring_font, own_value,
                    weight_of, with_style)

Box = Tuple[float, float, float, float]
NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"


def in_deployed_face(el, css: str, families: str, weight: str, text: Text):
    """The text as PowerPoint will show it: the face its family list maps to, in the given weight."""
    out = deepcopy(el)
    with_style(out, font_family=face_for(families, text).family, font_weight=weight)
    _deployed_runs(out, css, text)
    return out


def _deployed_runs(out, css: str, text: Text) -> None:
    """Runs that name a family of their own in the face that family maps to, as the whole label is: a face the
    slide's reader may not have is never written."""
    for run in out.iter(f"{{{SVG}}}tspan"):
        own = own_value(run, css, "font-family")
        if own:
            with_style(run, font_family=face_for(own, text).family)


def _number(value: Optional[str]) -> float:
    found = re.findall(NUMBER, value or "")
    return float(found[0]) if found else 0.0


def _scaled(value: str, ratio: float) -> str:
    return re.sub(NUMBER, lambda m: f"{float(m.group(0)) * ratio:.2f}", value)


@dataclass(frozen=True)
class _Glyph:
    char: str
    owner: Optional[object]      # the tspan it sits in; None for the label itself
    first: bool                  # the first character of its tspan: where the tspan's dx and dy apply
    line: int                    # a tspan with its own x starts a line


def _chars(el) -> List[_Glyph]:
    """The label's characters with white space collapsed as SVG lays a line out."""
    raw = [(c, None, False, False) for c in el.text or ""]
    for t in el.findall(f"{{{SVG}}}tspan"):
        content = "".join(t.itertext())
        raw += [(c, t, k == 0, k == 0 and t.get("x") is not None) for k, c in enumerate(content)]
        raw += [(c, None, False, False) for c in t.tail or ""]
    out: List[_Glyph] = []
    line, pending = 0, None
    for c, owner, first, breaks in raw:
        line += breaks
        if first:
            pending = owner          # dx and dy go with the tspan's first character that is laid out
        if c.isspace() and (not out or out[-1].char == " " or out[-1].line != line):
            continue
        out.append(_Glyph(" " if c.isspace() else c, owner, owner is not None and pending is owner, line))
        if pending is owner:
            pending = None
    while out and out[-1].char == " ":
        out.pop()
    return out


@dataclass(frozen=True)
class _Placed:
    glyph: _Glyph
    left: float                  # ink, in the label's units at its size, from the line's start
    right: float
    top: Optional[float]         # ink top (negative is up) of a character on the line's baseline


def _font(face: Face, owner, css: str, weight: str, style: str):
    if owner is None:
        return measuring_font(face_file(face, weight, style))
    return measuring_font(face_file(face, weight_of(owner, css), css_value(owner, css, "font-style") or style))


def _size_of(owner, css: str, size: float) -> float:
    value = css_value(owner, css, "font-size") if owner is not None else None
    if not value:
        return size
    if value.strip().endswith("em"):
        return size * _number(value)
    if value.strip().endswith("%"):
        return size * _number(value) / 100
    return _number(value) or size


def _layout(chars: List[_Glyph], css: str, families: str, text: Text, weight: str, style: str,
            size: float) -> List[_Placed]:
    """Each character placed as PowerPoint sets the label: runs of a tspan in the face its family maps to and its
    size, Chinese, Japanese and Korean characters in the East Asian face."""
    def faces(owner) -> Tuple[Face, Face]:
        named = (css_value(owner, css, "font-family") if owner is not None else None) or families
        return face_for(named, text), east_asian_for(named, text)

    def east(g: _Glyph) -> bool:
        w = weight_of(g.owner, css) if g.owner is not None else weight
        st = (css_value(g.owner, css, "font-style") or style) if g.owner is not None else style
        return falls_back(g.char, faces(g.owner)[0].family, is_italic(st), is_bold(w))

    out: List[_Placed] = []
    pen, rise, line, i = 0.0, 0.0, 0, 0
    while i < len(chars):
        owner, in_east = chars[i].owner, east(chars[i])
        j = i + 1
        while (j < len(chars) and chars[j].owner is owner and not chars[j].first and chars[j].line == chars[i].line
               and east(chars[j]) == in_east):
            j += 1
        if chars[i].line != line:
            pen, line = 0.0, chars[i].line
        if chars[i].first:
            pen += _number(owner.get("dx"))
            rise += _number(owner.get("dy"))
        font, s = _font(faces(owner)[in_east], owner, css, weight, style), _size_of(owner, css, size)
        shifted = rise != 0 or (owner is not None and (css_value(owner, css, "baseline-shift") or "baseline") != "baseline")
        run = "".join(g.char for g in chars[i:j])
        for k, g in enumerate(chars[i:j]):
            at = pen + font.getlength(run[:k]) / 1000 * s
            if g.char == " ":
                out.append(_Placed(g, at, at, None))
                continue
            b = font.getbbox(g.char, anchor="ls")
            out.append(_Placed(g, at + b[0] / 1000 * s, at + b[2] / 1000 * s, None if shifted else b[1] / 1000 * s))
        pen += font.getlength(run) / 1000 * s
        i = j
    return out


def _top(placed: List[_Placed]) -> float:
    tops = [p.top for p in placed if p.top is not None and p.glyph.line == 0]
    return min(tops) if tops else 0.0


def _resized(t, ratio: float, keep_shifts: bool) -> None:
    """A tspan's own lengths scaled with the label."""
    t.attrib.pop("text-anchor", None)
    for name in ("dx", "dy"):
        if t.get(name) is not None:
            if keep_shifts:
                t.set(name, _scaled(t.get(name), ratio))
            else:
                t.attrib.pop(name)
    size = t.get("font-size")
    if size and not size.strip().endswith(("em", "%")):
        t.set("font-size", _scaled(size, ratio))


def refit(el, css: str, families: str, weight: str, style: str, size: float, glyph_box: Box,
          text: Text) -> Optional[Tuple[object, float]]:
    """A copy sized and placed so its ink covers glyph_box (in the element's own coordinates), with its new size;
    None when that needs a different label."""
    face = face_for(families, text)
    placed = [p for p in _layout(_chars(el), css, families, text, weight, style, size) if p.glyph.char != " "]
    if not placed:
        return None
    left, right = min(p.left for p in placed), max(p.right for p in placed)
    x0, y0, x1, y1 = glyph_box
    ratio = (x1 - x0) / max(1e-6, right - left)
    if not text.min_ratio <= ratio <= text.max_ratio:
        return None
    x, y = x0 - left * ratio, y0 - _top(placed) * ratio
    out = deepcopy(el)
    model_y = _number((el.get("y") or "0").split()[0])
    out.set("x", f"{x:.2f}")
    out.set("y", f"{y:.2f}")
    with_style(out, font_family=face.family, font_size=f"{size * ratio:.2f}px", font_weight=weight, text_anchor="start")
    for t in out.findall(f"{{{SVG}}}tspan"):
        _resized(t, ratio, keep_shifts=True)
        if t.get("x") is not None:
            t.set("x", f"{x:.2f}")
        if t.get("y") is not None:
            t.set("y", f"{y + (_number(t.get('y').split()[0]) - model_y) * ratio:.2f}")
    _deployed_runs(out, css, text)
    return out, size * ratio


def respaced(el, css: str, families: str, weight: str, style: str, size: float, glyph_box: Box,
             spans: List[Tuple[float, float]], text: Text) -> Optional[Tuple[object, float]]:
    """A one-line label set with its words where the original's are (spans: each word's ink, left to right, in the
    element's own coordinates), sized by the words' own widths: a justified or spread-out label. The gaps go in as
    dx on the tspan each word starts, which PowerPoint keeps as one text with character spacing."""
    chars = _chars(el)
    if any(g.line for g in chars):
        return None
    face = face_for(families, text)
    placed = _layout(chars, css, families, text, weight, style, size)
    words: List[List[_Placed]] = [[]]
    for p in placed:
        if p.glyph.char == " ":
            words.append([])
        else:
            words[-1].append(p)
    if len(words) < 2 or len(words) != len(spans) or not all(words):
        return None
    extents = [(min(p.left for p in w), max(p.right for p in w)) for w in words]
    natural = sum(b - a for a, b in extents)
    if natural <= 0:
        return None
    ratio = sum(b - a for a, b in spans) / natural
    if not text.min_ratio <= ratio <= text.max_ratio:
        return None
    x = spans[0][0] - extents[0][0] * ratio
    starts = [i for i, p in enumerate(placed) if p.glyph.char == " "]   # the space before each later word
    gaps, extra = {}, 0.0
    for j in range(1, len(words)):
        gaps[starts[j - 1]] = spans[j][0] - (x + extents[j][0] * ratio + extra)
        extra += gaps[starts[j - 1]]
    out = deepcopy(el)
    for child in list(out):
        out.remove(child)
    out.text = None
    run = None
    for i, g in enumerate(chars):
        if run is None or i in gaps or g.first or g.owner is not chars[i - 1].owner:
            run = etree.SubElement(out, f"{{{SVG}}}tspan")
            for name, value in (g.owner.attrib.items() if g.owner is not None else ()):
                if name not in {"x", "y", "rotate", "textLength", "lengthAdjust"}:
                    run.set(name, value)
            _resized(run, ratio, keep_shifts=g.first)
            shift = _number(run.get("dx")) + gaps.get(i, 0.0)
            if shift:
                run.set("dx", f"{shift:.2f}")
            run.text = ""
        run.text += g.char
    out.set("x", f"{x:.2f}")
    out.set("y", f"{glyph_box[1] - _top(placed) * ratio:.2f}")
    with_style(out, font_family=face.family, font_size=f"{size * ratio:.2f}px", font_weight=weight, text_anchor="start")
    _deployed_runs(out, css, text)
    return out, size * ratio


def word_count(el) -> int:
    """How many words a one-line label has; 0 for a label of several lines."""
    chars = _chars(el)
    if any(g.line for g in chars):
        return 0
    return len("".join(g.char for g in chars).split(" "))
