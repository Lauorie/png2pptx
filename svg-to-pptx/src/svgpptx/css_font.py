"""CSS text properties that are no SVG presentation attributes, mapped at cascade time.

svg2ooxml reads presentation attributes only. The ``font`` shorthand, ``font-variant-caps``,
``text-decoration-line`` and ``text-transform`` exist in CSS alone (Chromium ignores them as attributes, see
``tests/features/chromium_text_probes.py``), so ``css.inline_css`` asks this module what a declaration means in
attributes: the shorthand's longhands, the equivalent attribute, or a private attribute the text steps read.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from .lengths import FONT_KEYWORDS, parse_length

TEXT_TRANSFORM = "data-s2p-text-transform"
DECORATION_STYLE = "data-s2p-decoration-style"
DECORATION_COLOUR = "data-s2p-decoration-color"
ORIENTATION = "data-s2p-text-orientation"
_STYLES = ("italic", "oblique")
_WEIGHTS = ("bold", "bolder", "lighter")
_VARIANTS = ("small-caps",)
_STRETCHES = ("ultra-condensed", "extra-condensed", "condensed", "semi-condensed", "semi-expanded", "expanded", "extra-expanded",
              "ultra-expanded")
_SYSTEM = ("caption", "icon", "menu", "message-box", "small-caption", "status-bar")
_ANGLE = re.compile(r"^-?[0-9.]+(deg|grad|rad|turn)$")
_RESET = {"font-style": "normal", "font-variant": "normal", "font-weight": "normal", "font-stretch": "normal"}
_RENAMED = {"font-variant-caps": "font-variant", "text-decoration-line": "text-decoration", "text-transform": TEXT_TRANSFORM,
            "text-decoration-style": DECORATION_STYLE, "text-decoration-color": DECORATION_COLOUR, "text-orientation": ORIENTATION}


def _is_size(token: str) -> bool:
    if token in FONT_KEYWORDS or token in ("larger", "smaller"):
        return True
    parsed = parse_length(token)
    return parsed is not None and parsed[0] >= 0 and (parsed[1] != "" or parsed[0] == 0)


def _is_weight(token: str) -> bool:
    if token in _WEIGHTS:
        return True
    return token.replace(".", "", 1).isdigit() and 1 <= float(token) <= 1000


def expand_font(value: str) -> Optional[Dict[str, str]]:
    """The longhands a ``font`` shorthand sets (every one it leaves out is reset), or None when it is invalid.

    ``[style || variant || weight || stretch]? size[/line-height]? family``; a system font keyword gives the
    browser's default sans-serif at 16 px.
    """
    tokens: List[str] = value.strip().split()
    if len(tokens) == 1 and tokens[0].lower() in _SYSTEM:
        return {**_RESET, "font-size": "16px", "font-family": "sans-serif"}
    found = dict(_RESET)
    index = 0
    while index < len(tokens):
        token = tokens[index].lower()
        size = token.split("/", 1)[0]
        if _is_size(size):
            break
        if token == "normal":
            pass
        elif token in _STYLES:
            found["font-style"] = "italic"
            if index + 1 < len(tokens) and _ANGLE.match(tokens[index + 1].lower()):
                index += 1
        elif token in _VARIANTS:
            found["font-variant"] = token
        elif _is_weight(token):
            found["font-weight"] = token
        elif token in _STRETCHES:
            found["font-stretch"] = token
        else:
            return None
        index += 1
    if index >= len(tokens):
        return None  # no size
    found["font-size"] = tokens[index].split("/", 1)[0]
    rest = tokens[index + 1:]
    if "/" not in tokens[index] and rest and rest[0].startswith("/"):
        rest = rest[2:] if rest[0] == "/" else rest[1:]  # the line height
    elif tokens[index].endswith("/") and rest:
        rest = rest[1:]
    family = " ".join(rest).strip()
    if not family:
        return None
    found["font-family"] = family
    return found


def as_attributes(name: str, value: str) -> Optional[Dict[str, str]]:
    """What a CSS-only text declaration sets in attributes; None when the property is not one of them."""
    if name == "font":
        return expand_font(value) or {}
    if name in _RENAMED:
        return {_RENAMED[name]: value.strip()}
    return None
