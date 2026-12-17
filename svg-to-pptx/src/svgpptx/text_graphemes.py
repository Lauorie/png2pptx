"""Grapheme clusters: what a reader takes for one character, however many code points store it.

A base letter with its combining accents, an emoji with its variation selector, skin tone or zero-width-joined
partners, a pair of regional indicators (a flag), a Hangul syllable written as jamo: each is one cluster. A text
step that places, cuts or frames single characters works on clusters, so that no frame ever holds a lone accent
or half an emoji (Chromium keeps a cluster on the position of its first code point too,
``tests/features/chromium_text_probes.py``).

The rules follow the extended grapheme clusters of Unicode UAX #29, decided from the general category and a few
code point ranges (the standard library has no segmenter); conjuncts of Indic scripts are left as their parts.
"""
from __future__ import annotations

import unicodedata
from typing import List

ZERO_WIDTH_JOINER = "‍"
_EXTENDING = ("Mn", "Me", "Mc")
_PICTOGRAPHIC = ("So", "Sk")


def _extends(character: str) -> bool:
    """True for a code point that never starts a cluster: marks, joiners, emoji modifiers and tag characters."""
    code = ord(character)
    return (unicodedata.category(character) in _EXTENDING or character in (ZERO_WIDTH_JOINER, "‌")
            or 0x1F3FB <= code <= 0x1F3FF or 0xE0020 <= code <= 0xE007F)


def _regional(character: str) -> bool:
    return 0x1F1E6 <= ord(character) <= 0x1F1FF


def _hangul(character: str) -> str:
    """The Hangul syllable type of a code point: L, V, T, LV, LVT or an empty string."""
    code = ord(character)
    if 0x1100 <= code <= 0x115F or 0xA960 <= code <= 0xA97C:
        return "L"
    if 0x1160 <= code <= 0x11A7 or 0xD7B0 <= code <= 0xD7C6:
        return "V"
    if 0x11A8 <= code <= 0x11FF or 0xD7CB <= code <= 0xD7FB:
        return "T"
    if 0xAC00 <= code <= 0xD7A3:
        return "LV" if (code - 0xAC00) % 28 == 0 else "LVT"
    return ""


def _joins(cluster: str, character: str) -> bool:
    """True when a code point continues the cluster in front of it."""
    if _extends(character):
        return True
    last = cluster[-1]
    if last == ZERO_WIDTH_JOINER:  # an emoji sequence; a joiner between letters shapes them but joins no cluster
        return unicodedata.category(character) in _PICTOGRAPHIC and unicodedata.category(cluster[0]) in _PICTOGRAPHIC
    if _regional(character):
        return _regional(last) and sum(1 for c in cluster if _regional(c)) % 2 == 1
    before, after = _hangul(last), _hangul(character)
    if not after:
        return False
    return (before == "L" and after in ("L", "V", "LV", "LVT")) or (before in ("V", "LV") and after in ("V", "T")) or (
        before in ("T", "LVT") and after == "T")


def clusters(characters: str) -> List[str]:
    """Split a string into its grapheme clusters, in order; joined again they give the string."""
    found: List[str] = []
    for character in characters:
        if found and _joins(found[-1], character):
            found[-1] += character
        else:
            found.append(character)
    return found


def starts_cluster(before: str, character: str) -> bool:
    """True when a code point begins a new cluster after the characters in front of it (always, after none)."""
    if not before:
        return True
    return not _joins(clusters(before[-16:])[-1], character)
