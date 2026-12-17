"""Rows text.rotate-attribute, text.word-spacing, text.font-stretch, text.font-size-adjust, text.kerning, text.tref, text.svg-fonts.

None of these can be written as editable DrawingML text (DrawingML has no per-glyph rotation, word spacing, font width,
x-height adjustment, kerning switch, text reference or glyph-outline font), so each is reported: a
``ConversionWarning.UNSUPPORTED_FEATURE`` and the row id in ``result.stats["unsupported"]``, while the rest of the drawing converts.
"""
from __future__ import annotations

from pathlib import Path
from typing import List

import pytest

from conftest import slide_root, svg_document
from features.textkit import boxes
from svgpptx import ConversionWarning, Converter

RECT = '<rect x="300" y="200" width="30" height="30" fill="#008000"/>'


def report(converter: Converter, tmp_path: Path, body: str, defs: str = "") -> tuple:
    """Convert and return (warnings contain the unsupported warning, ids reported, boxes of the slide)."""
    target = tmp_path / "o.pptx"
    result = converter.convert_text(svg_document(RECT + body, defs=defs), target)
    assert result.ok, result.error_message
    return ConversionWarning.UNSUPPORTED_FEATURE in result.warnings, list(result.stats["unsupported"]), boxes(slide_root(target))


def assert_reported(converter: Converter, tmp_path: Path, row: str, body: str, defs: str = "") -> None:
    warned, ids, found = report(converter, tmp_path, body, defs)
    assert warned and ids == [row]
    if row != "text.rotate-attribute":  # a rotate list turns the text into a picture, see below
        assert any(box.text.startswith("Abc") for box in found)  # the text itself still reaches the slide


def assert_silent(converter: Converter, tmp_path: Path, body: str, defs: str = "") -> None:
    warned, ids, _ = report(converter, tmp_path, body, defs)
    assert not warned and ids == []


def text(attributes: str, content: str = "Abc") -> str:
    return f'<text x="10" y="50" font-size="20" {attributes}>{content}</text>'


# --- text.rotate-attribute --------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    text('rotate="10 20 30"'),
    text('rotate="45"'),
    text('', 'A<tspan rotate="45">B</tspan>'),
    text('style="font-size:20px" rotate="-30"'),
])
def test_per_glyph_rotation_is_reported(converter: Converter, tmp_path: Path, body: str) -> None:
    assert_reported(converter, tmp_path, "text.rotate-attribute", body)


@pytest.mark.parametrize("body", [
    text('rotate="0"'),
    text('rotate="0 0 0"'),
    text('', 'A<tspan rotate="0">B</tspan>'),
    text(''),
    '<path id="p" d="M0 0 L10 10"/><circle r="3" fill="red"><animateMotion dur="1s" path="M0 0 L10 10" rotate="auto"/></circle>',
])
def test_no_rotation_or_a_rotate_that_is_not_the_text_attribute_is_not_reported(converter: Converter, tmp_path: Path, body: str) -> None:
    assert_silent(converter, tmp_path, body)


def test_the_text_with_a_rotate_attribute_is_the_only_thing_lost(converter: Converter, tmp_path: Path) -> None:
    """The text becomes a picture in the converter's output (not editable); the other shapes stay native."""
    target = tmp_path / "o.pptx"
    result = converter.convert_text(svg_document(RECT + text('rotate="10 20 30"')), target)
    assert result.ok and result.stats["unsupported"] == ["text.rotate-attribute"]
    root = slide_root(target)
    assert boxes(root) == []  # no editable text box was produced
    assert len(list(root.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}sp"))) == 1  # the rectangle


# --- text.word-spacing ------------------------------------------------------------------------------

@pytest.mark.parametrize("body,defs", [
    (text('word-spacing="10"'), ""),
    (text('word-spacing="1em"'), ""),
    (text('style="word-spacing:5px"'), ""),
    ('<g word-spacing="4">' + text('') + '</g>', ""),
    (text('class="w"'), "<style>.w{word-spacing:6px}</style>"),
])
def test_word_spacing_is_reported(converter: Converter, tmp_path: Path, body: str, defs: str) -> None:
    assert_reported(converter, tmp_path, "text.word-spacing", body, defs)


@pytest.mark.parametrize("value", ["normal", "0", "0px", "0em", "inherit"])
def test_neutral_word_spacing_is_not_reported(converter: Converter, tmp_path: Path, value: str) -> None:
    assert_silent(converter, tmp_path, text(f'word-spacing="{value}"'))


# --- text.font-stretch / text.font-size-adjust ------------------------------------------------------

@pytest.mark.parametrize("attributes,defs", [
    ('font-stretch="condensed"', ""), ('font-stretch="expanded"', ""), ('style="font-stretch:75%"', ""), ('class="s"', "<style>.s{font-stretch:ultra-condensed}</style>"),
])
def test_font_stretch_is_reported(converter: Converter, tmp_path: Path, attributes: str, defs: str) -> None:
    assert_reported(converter, tmp_path, "text.font-stretch", text(attributes), defs)


@pytest.mark.parametrize("value", ["normal", "100%", "inherit"])
def test_neutral_font_stretch_is_not_reported(converter: Converter, tmp_path: Path, value: str) -> None:
    assert_silent(converter, tmp_path, text(f'font-stretch="{value}"'))


@pytest.mark.parametrize("attributes,defs", [
    ('font-size-adjust="0.5"', ""), ('style="font-size-adjust:0.45"', ""), ('class="a"', "<style>.a{font-size-adjust:from-font}</style>"),
])
def test_font_size_adjust_is_reported(converter: Converter, tmp_path: Path, attributes: str, defs: str) -> None:
    assert_reported(converter, tmp_path, "text.font-size-adjust", text(attributes), defs)


def test_font_size_adjust_none_is_not_reported(converter: Converter, tmp_path: Path) -> None:
    assert_silent(converter, tmp_path, text('font-size-adjust="none"'))


# --- text.kerning -----------------------------------------------------------------------------------

@pytest.mark.parametrize("attributes", ['kerning="0"', 'style="font-kerning:none"', 'font-kerning="none"', 'kerning="0px"'])
def test_switching_kerning_off_is_reported(converter: Converter, tmp_path: Path, attributes: str) -> None:
    assert_reported(converter, tmp_path, "text.kerning", text(attributes))


@pytest.mark.parametrize("attributes", ['kerning="auto"', 'font-kerning="normal"', 'style="font-kerning:auto"', 'kerning="2"'])
def test_default_kerning_is_not_reported(converter: Converter, tmp_path: Path, attributes: str) -> None:
    assert_silent(converter, tmp_path, text(attributes))


# --- text.tref / text.svg-fonts ---------------------------------------------------------------------

def test_tref_is_reported_and_draws_nothing(converter: Converter, tmp_path: Path) -> None:
    body = text('id="t1"', "ref me") + '<text x="10" y="90" font-size="20"><tref xlink:href="#t1"/></text>'
    warned, ids, found = report(converter, tmp_path, body)
    assert warned and ids == ["text.tref"]
    assert [box.text for box in found] == ["ref me"]  # the referencing text is empty, as in Chromium


def test_a_document_without_tref_is_not_reported(converter: Converter, tmp_path: Path) -> None:
    assert_silent(converter, tmp_path, text('id="t1"', "plain"))


SVG_FONT = ('<font horiz-adv-x="1000"><font-face font-family="MyF" units-per-em="1000"/>'
            '<glyph unicode="A" d="M0 0 L500 0 L250 700 Z" horiz-adv-x="600"/><missing-glyph d="M0 0h500v700h-500z"/></font>')


def test_an_svg_font_is_reported_and_the_text_keeps_its_characters_and_family_name(converter: Converter, tmp_path: Path) -> None:
    warned, ids, found = report(converter, tmp_path, text('font-family="MyF"', "AAB"), SVG_FONT)
    assert warned and ids == ["text.svg-fonts"]
    assert [(box.text, box.runs[0].latin) for box in found] == [("AAB", "MyF")]


def test_a_font_face_without_svg_font_elements_is_not_reported(converter: Converter, tmp_path: Path) -> None:
    assert_silent(converter, tmp_path, text('font-family="Arial"'), "<style>@font-face{font-family:X;src:local(Arial)}</style>")


def test_the_unsupported_text_features_are_listed_together(converter: Converter, tmp_path: Path) -> None:
    body = text('word-spacing="3" font-stretch="condensed" kerning="0"') + text('rotate="5"')
    _, ids, _ = report(converter, tmp_path, body)
    expected: List[str] = ["text.font-stretch", "text.kerning", "text.rotate-attribute", "text.word-spacing"]
    assert ids == expected


@pytest.mark.parametrize("body,defs", [
    (text('text-decoration="overline"'), ""), (text('text-decoration="underline overline"'), ""), (text('style="text-decoration-line:overline"'), ""),
    (text('class="o"'), "<style>.o{text-decoration:overline dotted red}</style>"), ('<g text-decoration="overline">' + text('') + "</g>", ""),
    (text("", 'Abc<tspan text-decoration="overline">d</tspan>').replace("Abc<", "<tspan>Abc</tspan><"), ""),
])
def test_an_overline_is_reported(converter: Converter, tmp_path: Path, body: str, defs: str) -> None:
    assert_reported(converter, tmp_path, "text.decoration-overline", body, defs)


@pytest.mark.parametrize("body", [text('text-decoration="underline"'), text('text-decoration="none"'), '<g text-decoration="overline"><rect width="9" height="9"/></g>' + text(''),
                                  text('text-decoration-line="overline"')])
def test_no_overline_is_not_reported(converter: Converter, tmp_path: Path, body: str) -> None:
    assert_silent(converter, tmp_path, body)


def test_the_other_lines_of_an_overlined_text_are_kept(converter: Converter, tmp_path: Path) -> None:
    target = tmp_path / "o.pptx"
    converter.convert_text(svg_document(text('text-decoration="underline overline line-through"')), target)
    run = boxes(slide_root(target))[0].runs[0]
    assert (run.text, run.underline, run.strike) == ("Abc", "sng", "sngStrike")
