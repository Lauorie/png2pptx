"""Font properties of SVG text as inherited, and the face PowerPoint and WPS will actually draw it with."""
from __future__ import annotations

import os
import re
from functools import lru_cache
from typing import List, Optional

from PIL import ImageFont

from .config import Face, Text

SVG = "http://www.w3.org/2000/svg"
CJK = re.compile(r"[⺀-鿿가-힯豈-﫿＀-￯]")
# The same split svgpptx's text_fonts.family_kind makes, so a text is measured in the face it will get.
SERIF = re.compile(r"(?<!sans-)serif|times|georgia|garamond|cambria|palatino|antiqua|minion|charter|baskerville|"
                   r"merriweather|playfair|computer modern|latin modern|stix", re.I)
MONO = re.compile(r"mono|courier|consolas|menlo|code", re.I)
# A face drawn like handwriting: neither of svgpptx's kinds, and written as the one such face every Office has.
HAND = re.compile(r"comic|hand|cursive|script|kalam|caveat|marker|chalk|segoe print|ink free|patrick|pacifico", re.I)
# The kinds a label is tried in beside the one the model names. A hand-drawn face is written only where the model
# names one: fitted to the glyphs of a plain label it scores as well as the plain faces by chance, and a figure
# came out with a few labels in it among the rest.
GUESSED_KINDS = ("sans-serif", "serif", "monospace")
# The characters PowerPoint draws with a run's a:ea face, and the face svgpptx writes there for a label whose
# family list names no East Asian face (svgpptx's text_fonts.EAST_ASIAN and DEFAULT_FACES["han"]).
EAST_ASIAN = re.compile("[\u1100-\u11ff\u2e80-\u2fdf\u3000-\u30ff\u3100-\u318f\u31a0-\u31ff\u3200-\u33ff\u3400-\u4dbf"
                        "\u4e00-\u9fff\ua960-\ua97f\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef"
                        "\U00020000-\U0003ffff]")
EAST_ASIAN_FACES = {"serif": "SimSun", "sans-serif": "Microsoft YaHei", "monospace": "SimHei"}


def _type_rules(css: str, tag: str) -> List[str]:
    """Declaration blocks of the rules whose selector names this element type (or any), in document order."""
    out = []
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        names = [part.split()[-1] for part in selectors.split(";")[-1].split(",") if part.split()]
        if tag in names or "*" in names:
            out.append(body)
    return out


def own_value(el, css: str, prop: str) -> Optional[str]:
    """A property the element sets itself: inline style, class rules, rules for its type, then attribute, in CSS's
    order of precedence (of equal rules the last)."""
    declared = r"(?:^|[;{\s])" + prop + r"\s*:\s*([^;}]+)"
    v = (re.search(r"(?:^|;)\s*" + prop + r"\s*:\s*([^;]+)", el.get("style") or "") or [None, None])[1]
    if v:
        return str(v).strip()
    for cls in (el.get("class") or "").split():
        m = re.search(r"\." + re.escape(cls) + r"\b[^{]*\{[^}]*?(?<![-\w])" + prop + r"\s*:\s*([^;}]+)", css)
        if m:
            return m.group(1).strip()
    tag = el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""
    for body in reversed(_type_rules(css, tag)):
        m = re.search(declared, body)
        if m:
            return m.group(1).strip()
    v = el.get(prop)
    return str(v).strip() if v else None


def css_value(el, css: str, prop: str) -> Optional[str]:
    """A property as the element inherits it: its own value, else the nearest ancestor's."""
    for node in [el, *el.iterancestors()]:
        v = own_value(node, css, prop)
        if v:
            return v
    return None


def font_size_of(el, css: str) -> float:
    """The element's font size in user units, em and % taken of its parent's."""
    parent = el.getparent()
    base = font_size_of(parent, css) if parent is not None and isinstance(parent.tag, str) else 16.0
    v = own_value(el, css, "font-size")
    number = float((re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)", v or "") or [0])[0])
    if not v or number <= 0:
        return base
    unit = v.strip().lower()
    if unit.endswith("em"):
        return base * number
    if unit.endswith("%"):
        return base * number / 100
    return number * (4 / 3 if unit.endswith("pt") else 1)


def weight_of(el, css: str) -> str:
    return css_value(el, css, "font-weight") or "400"


def is_bold(weight: str) -> bool:
    return weight in {"bold", "bolder"} or (weight.isdigit() and int(weight) >= 600)


def is_italic(style: str) -> bool:
    return style in {"italic", "oblique"}


def face_file(face: Face, weight: str, style: str) -> str:
    bold, italic = is_bold(weight), is_italic(style)
    return face.bold_italic if bold and italic else face.bold if bold else face.italic if italic else face.regular


def kind_of(families: str) -> str:
    if HAND.search(families):
        return "handwriting"
    return "monospace" if MONO.search(families) else "serif" if SERIF.search(families) else "sans-serif"


def face_for(families: str, text: Text) -> Face:
    return {"monospace": text.monospace, "serif": text.serif, "handwriting": text.handwriting}.get(kind_of(families), text.sans)


def east_asian_for(families: str, text: Text) -> Face:
    return text.east_asian_serif if kind_of(families) == "serif" else text.east_asian_sans


@lru_cache(maxsize=16)
def measuring_font(path: str):
    """A font file at size 1000; FILE.ttc#N is the Nth face of a collection, ~ the home of the running user."""
    file, _, index = path.partition("#")
    return ImageFont.truetype(os.path.expanduser(file), 1000, index=int(index or 0))


def content_of(el) -> str:
    return " ".join(" ".join(el.itertext()).split())


def with_style(el, **props: str) -> None:
    """Set properties in the inline style, which outranks the model's class rules and attributes."""
    names = "|".join(re.escape(k.replace("_", "-")) for k in props)
    kept = [d.strip() for d in re.sub(rf"({names})\s*:[^;]*;?", "", el.get("style") or "").split(";") if d.strip()]
    el.set("style", "; ".join(kept + [f"{k.replace('_', '-')}: {v}" for k, v in props.items()]))
