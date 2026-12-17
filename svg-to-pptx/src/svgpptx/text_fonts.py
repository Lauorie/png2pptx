"""Typefaces of text runs: which East Asian face a run with Chinese, Japanese or Korean characters names.

DrawingML keeps one typeface per script class in a run: ``a:latin`` for Latin text, ``a:ea`` for East Asian
characters, ``a:cs`` for complex scripts. svg2ooxml writes the first family of the SVG ``font-family`` as
``a:latin`` only (and the package theme names no East Asian face), so PowerPoint chooses the face of every
Chinese character on its own. The face is chosen here by the rule below and written as ``a:ea``:

1. the first family of the ``font-family`` list that is an East Asian face (a known name, or a name written in
   East Asian characters);
2. else a default for the script of the characters and the kind of the list (its generic family, else the kind of
   its first known Latin face, else serif, which is what a browser uses when nothing is named): ``DEFAULT_FACES``.
"""
from __future__ import annotations

import re
from types import MappingProxyType
from typing import List, Mapping, Optional

from lxml import etree

# Han, kana, Hangul, bopomofo, CJK punctuation and symbols, full-width forms (the characters PowerPoint draws with a:ea).
EAST_ASIAN = re.compile("[ᄀ-ᇿ⺀-⿟　-ヿ㄀-㆏ㆠ-ㇿ㈀-㏿㐀-䶿一-鿿"
                        "ꥠ-꥿가-퟿豈-﫿︰-﹏＀-￯\U00020000-\U0003ffff]")
_KANA = re.compile("[぀-ヿㇰ-ㇿｦ-ﾟ]")
_HANGUL = re.compile("[ᄀ-ᇿ㄰-㆏ꥠ-꥿가-퟿]")
# Lower-case names (or their beginnings) of East Asian faces.
_EAST_ASIAN_FACES = (
    "simsun", "nsimsun", "simhei", "microsoft yahei", "microsoft jhenghei", "dengxian", "kaiti", "fangsong", "youyuan", "lisu",
    "stsong", "stheiti", "stkaiti", "stfangsong", "stxihei", "stzhongsong", "pingfang", "hiragino", "heiti", "songti", "kaiti sc",
    "noto sans cjk", "noto serif cjk", "noto sans sc", "noto sans tc", "noto sans hk", "noto sans jp", "noto sans kr",
    "noto serif sc", "noto serif tc", "noto serif hk", "noto serif jp", "noto serif kr", "noto sans mono cjk",
    "source han", "wenquanyi", "ar pl", "droid sans fallback", "mingliu", "pmingliu", "ms gothic", "ms pgothic", "ms mincho",
    "ms pmincho", "meiryo", "yu gothic", "yu mincho", "ipa", "takao", "malgun gothic", "batang", "gulim", "dotum", "gungsuh",
    "nanum", "apple sd gothic", "applegothic", "arial unicode ms", "sarasa", "lxgw", "alibaba puhuiti", "harmonyos sans sc",
    "misans", "oppo sans", "zcool", "ma shan zheng", "zhi mang xing", "long cang", "liu jian mao cao",
)
_SERIF_FACES = ("times", "georgia", "cambria", "garamond", "palatino", "book antiqua", "liberation serif", "dejavu serif",
                "noto serif", "source serif", "merriweather", "playfair", "computer modern", "latin modern", "stix", "charter",
                "baskerville", "didot", "bodoni", "century", "constantia", "libertine", "crimson", "lora", "pt serif")
_MONO_FACES = ("courier", "consolas", "menlo", "monaco", "mono", "source code", "fira code", "lucida console", "cascadia")
GENERIC = ("serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif", "ui-monospace",
           "ui-rounded", "math", "emoji", "fangsong")
# (script, kind) -> typeface; faces installed with Windows and Office, the readers' platform.
DEFAULT_FACES: Mapping[str, Mapping[str, str]] = MappingProxyType({
    "han": MappingProxyType({"serif": "SimSun", "sans-serif": "Microsoft YaHei", "monospace": "SimHei", "cursive": "KaiTi",
                             "fangsong": "FangSong"}),
    "kana": MappingProxyType({"serif": "Yu Mincho", "sans-serif": "Yu Gothic", "monospace": "MS Gothic"}),
    "hangul": MappingProxyType({"serif": "Batang", "sans-serif": "Malgun Gothic", "monospace": "GulimChe"}),
})


def split_families(value: Optional[str]) -> List[str]:
    """The names of a ``font-family`` list, unquoted, in order."""
    names = []
    for part in re.findall(r"""\s*("[^"]*"|'[^']*'|[^,]+)\s*(?:,|$)""", value or ""):
        name = " ".join(part.strip().strip("\"'").split())
        if name:
            names.append(name)
    return names


def is_east_asian_face(name: str) -> bool:
    """True for the name of a Chinese, Japanese or Korean typeface."""
    lowered = name.lower()
    return bool(EAST_ASIAN.search(name)) or any(lowered.startswith(face) for face in _EAST_ASIAN_FACES)


def family_kind(families: Optional[str]) -> str:
    """serif, sans-serif, monospace, cursive or fangsong: what a ``font-family`` value asks for (serif when there is none)."""
    return _kind(split_families(families))


def _kind(names: List[str]) -> str:
    """The kind of a list of family names."""
    for name in names:
        lowered = name.lower()
        if lowered in GENERIC:
            return {"ui-serif": "serif", "ui-monospace": "monospace", "math": "serif"}.get(lowered, lowered if lowered in (
                "serif", "monospace", "cursive", "fangsong") else "sans-serif")
    for name in names:
        lowered = name.lower()
        if any(face in lowered for face in _MONO_FACES):
            return "monospace"
        if any(lowered.startswith(face) for face in _SERIF_FACES):
            return "serif"
    return "sans-serif" if names else "serif"


def east_asian_face(families: Optional[str], characters: str) -> Optional[str]:
    """The ``a:ea`` typeface of a run, or None when the run has no East Asian character.

    Args:
        families: The computed ``font-family`` of the run (None when nothing is set).
        characters: The characters of the run.
    """
    if not EAST_ASIAN.search(characters):
        return None
    names = split_families(families)
    for name in names:
        if is_east_asian_face(name):
            return name
    script = "hangul" if _HANGUL.search(characters) else "kana" if _KANA.search(characters) else "han"
    faces = DEFAULT_FACES[script]
    return faces.get(_kind(names), faces["sans-serif"])


# Scripts PowerPoint draws with the complex-script typeface (a:cs): right-to-left scripts, Indic scripts, Thai and its neighbours.
COMPLEX = re.compile("[\u0590-\u08ff\u0900-\u109f\u1780-\u17ff\ufb1d-\ufdcf\ufdf0-\ufdff\ufe70-\ufefc]")
_COMPLEX_RANGES = ((0x0590, 0x08FF, "semitic"), (0xFB1D, 0xFDFF, "semitic"), (0xFE70, 0xFEFC, "semitic"), (0x0900, 0x0DFF, "indic"),
                   (0x0E00, 0x0EFF, "thai"), (0x1780, 0x17FF, "thai"))
# (script, kind) -> typeface when the list names no usable family; faces that ship with Windows.
DEFAULT_COMPLEX_FACES: Mapping[str, Mapping[str, str]] = MappingProxyType({
    "semitic": MappingProxyType({"serif": "Times New Roman", "sans-serif": "Arial", "monospace": "Courier New"}),
    "indic": MappingProxyType({"sans-serif": "Nirmala UI"}),
    "thai": MappingProxyType({"sans-serif": "Leelawadee UI"}),
    "other": MappingProxyType({"sans-serif": "Arial"}),
})


def complex_script_face(families: Optional[str], characters: str) -> Optional[str]:
    """The ``a:cs`` typeface of a run, or None when the run has no complex-script character.

    The first family of the list that is a real face (not a generic keyword, not an East Asian face) is the face a
    browser tries first, and svg2ooxml writes it as ``a:latin`` only; else a default for the script and the kind of
    the list (``DEFAULT_COMPLEX_FACES``).
    """
    found = COMPLEX.search(characters)
    if found is None:
        return None
    names = split_families(families)
    if not names:
        return None  # no family at all: the theme's faces apply to every script
    for name in names:
        if name.lower() not in GENERIC and not is_east_asian_face(name):
            return name
    code = ord(found.group())
    script = next((kind for low, high, kind in _COMPLEX_RANGES if low <= code <= high), "other")
    faces = DEFAULT_COMPLEX_FACES[script]
    return faces.get(_kind(names), faces["sans-serif"])


def inherited(node: etree._Element, name: str) -> Optional[str]:
    """The value of an inherited property for an element: its own attribute, else the nearest ancestor's (``inherit`` skipped)."""
    for holder in (node, *node.iterancestors()):
        value = holder.get(name) if isinstance(holder.tag, str) else None
        if value is not None and value.strip().lower() != "inherit":
            return value.strip()
    return None
