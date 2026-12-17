"""Rows text.symbols, text.emoji, text.combining: every code point of the source reaches an ``a:t`` unchanged.

Checked at the XML level (code points in ``a:t``, one run, one line); which font PowerPoint draws a symbol or an emoji
with is not verified here (no typeface is named for them, so PowerPoint's own fallback applies).
"""
from __future__ import annotations

import unicodedata
from typing import Callable
from xml.sax.saxutils import escape

import pytest

from conftest import Converted
from features.textkit import boxes, only_box

Convert = Callable[..., Converted]


def code_points(text: str) -> str:
    return " ".join(f"U+{ord(char):04X}" for char in text)


def drawn(convert: Convert, text: str, attributes: str = "") -> str:
    """The characters the slide shows for ``text`` placed as the only text of a drawing, as code points."""
    box = only_box(convert(f'<text x="10" y="50" font-size="20" {attributes}>{escape(text)}</text>')[1])
    assert (box.lines, len(box.runs)) == (1, 1)
    return box.text


SYMBOLS = [
    "→ ← ↑ ↓ ↔ ⇒ ⇐ ⇔ ↦",                         # arrows
    "∑ ∏ ∫ √ ∂ ∇ ∞ ± × ÷ ≤ ≥ ≠ ≈ ∈ ∉ ⊂ ∪ ∩ ∀ ∃", # mathematical operators
    "² ³ ¹ ⁰ ⁿ ₁ ₂ ₙ ᵢ",                          # super- and subscripts
    "① ② ③ ⑩ ⓐ Ⓐ ⒈",                              # enclosed alphanumerics
    "─ │ ┌ ┐ └ ┘ ├ ┤ ┬ ┴ ┼ █ ░",                  # box drawing and blocks
    "✓ ✗ ✔ ✘ ★ ☆ ✈ ❤ ☎ ✂",                        # dingbats and miscellaneous symbols
    "𝒜 𝓑 𝔸 𝕏 𝟙 𝐀 𝐱 𝔖",                            # mathematical alphanumerics (outside the BMP)
    "© ® ™ § ¶ † ‡ • … ‰ ′ ″",                    # general punctuation and Latin-1 signs
]


@pytest.mark.parametrize("text", SYMBOLS, ids=["arrows", "math-operators", "scripts", "enclosed", "box-drawing", "dingbats", "math-alphanumerics", "punctuation"])
def test_symbols_reach_the_slide_unchanged(convert: Convert, text: str) -> None:
    assert drawn(convert, text) == text


def test_astral_plane_symbols_are_single_code_points_not_surrogate_halves(convert: Convert) -> None:
    text = "𝒜𝓑𝔸𝟙"
    shown = drawn(convert, text)
    assert shown == text
    assert [ord(char) for char in shown] == [0x1D49C, 0x1D4D1, 0x1D538, 0x1D7D9]


def test_symbols_keep_their_place_between_ordinary_words_and_tspans(convert: Convert) -> None:
    body = '<text x="10" y="50" font-size="20">x ≤ y <tspan font-style="italic">→ 𝒜</tspan> ✓</text>'
    box = only_box(convert(body)[1])
    assert box.text == "x ≤ y → 𝒜 ✓"
    assert [r.italic for r in box.runs] == [False, True, False]


def test_symbols_in_a_centred_text_keep_the_anchor(convert: Convert) -> None:
    box = only_box(convert('<text x="100" y="50" font-size="20" text-anchor="middle">∑ ≤ ∞</text>')[1])
    assert box.algn == "ctr"
    assert box.x + box.w / 2 == pytest.approx(100, abs=0.06)


EMOJI = ["😀", "🎉 party 🎉", "👍🏽", "👨‍👩‍👧", "🇨🇳 🇺🇸", "❤️", "☀️ ⭐", "1️⃣"]


@pytest.mark.parametrize("text", EMOJI, ids=["face", "pair", "skin-tone", "zwj-family", "flags", "variation-selector", "text-vs-emoji", "keycap"])
def test_emoji_reach_the_slide_with_their_joiners_and_selectors(convert: Convert, text: str) -> None:
    assert drawn(convert, text) == text, code_points(text)


def test_emoji_between_ascii_words_stay_in_order(convert: Convert) -> None:
    assert drawn(convert, "Done 😀 ok") == "Done 😀 ok"


COMBINING = [
    "áëô",              # acute, diaeresis, circumflex on Latin letters
    "ẹ́",                      # two marks on one base
    "é vs é",                  # precomposed and decomposed side by side
    "क्ष",                 # Devanagari conjunct with virama
    "x̂ ȳ ά",       # marks on x, y and Greek
]


@pytest.mark.parametrize("text", COMBINING, ids=["latin", "stacked", "nfc-and-nfd", "devanagari", "math-and-greek"])
def test_combining_marks_stay_directly_behind_their_base_character(convert: Convert, text: str) -> None:
    shown = drawn(convert, text)
    assert shown == text, code_points(text)
    assert [unicodedata.combining(char) for char in shown] == [unicodedata.combining(char) for char in text]


def test_no_unicode_normalisation_is_applied(convert: Convert) -> None:
    nfd, nfc = "é", "é"
    assert drawn(convert, nfd) == nfd
    assert drawn(convert, nfc) == nfc


def test_a_combining_mark_in_the_next_tspan_follows_its_base_in_order(convert: Convert) -> None:
    box = only_box(convert('<text x="10" y="50" font-size="20">e<tspan fill="#ff0000">́</tspan>x</text>')[1])
    assert box.text == "éx"


def test_each_text_keeps_its_own_characters_when_several_are_drawn(convert: Convert) -> None:
    body = '<text x="10" y="40" font-size="20">😀</text><text x="10" y="80" font-size="20">á</text><text x="10" y="120" font-size="20">→</text>'
    assert [box.text for box in boxes(convert(body)[1])] == ["😀", "á", "→"]
