"""Unsupported-feature reporting: detectors run on the parsed SVG, results reach the warnings and the stats."""
from __future__ import annotations

from collections.abc import Callable

import pytest
from lxml import etree

from conftest import EMU, A, frame, shapes, slide_root, svg_document
from svgpptx import ConversionWarning, unsupported

SVG = "{http://www.w3.org/2000/svg}"
RECT = '<rect x="10" y="20" width="50" height="30" fill="#336699"/>'
TURBULENCE = '<filter id="t"><feTurbulence baseFrequency="0.05"/></filter>'


def has(name: str) -> Callable[[etree._Element], bool]:
    return lambda root: root.find(f".//{SVG}{name}") is not None


def test_registry_holds_exactly_the_rows_proven_unsupported() -> None:
    """A detector is registered only with its row in features.toml (test_feature_matrix checks the pairing)."""
    assert sorted(unsupported.DETECTORS) == [
        "fill.mesh-gradient", "fill.pattern", "shapes.geometry-expression", "stroke.paint-order", "text.bidi-override", "text.decoration-overline", "text.font-size-adjust", "text.font-size-expression", "text.font-stretch", "text.kerning", "text.rotate-attribute", "text.svg-fonts",
        "text.tref", "text.word-spacing", "transform.css-unresolved"]
    root = etree.fromstring(svg_document(RECT, defs=TURBULENCE).encode())
    assert unsupported.find_unsupported(root) == ()


def test_ids_are_sorted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unsupported, "DETECTORS", {"z.last": has("rect"), "a.first": has("rect"), "m.absent": has("mask")})
    root = etree.fromstring(svg_document(RECT).encode())
    assert unsupported.find_unsupported(root) == ("a.first", "z.last")


def test_conversion_without_unsupported_features_reports_none(converter, tmp_path) -> None:
    result = converter.convert_text(svg_document(RECT), tmp_path / "o.pptx")
    assert result.ok
    assert result.stats["unsupported"] == []
    assert ConversionWarning.UNSUPPORTED_FEATURE not in result.warnings
    assert result.to_record()["unsupported"] == []


def test_detected_feature_is_reported_and_the_rest_is_converted(inprocess_converter, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unsupported, "DETECTORS", {"filters.feTurbulence": has("feTurbulence")})
    target = tmp_path / "o.pptx"
    result = inprocess_converter.convert_text(svg_document(RECT, defs=TURBULENCE), target)
    assert result.ok
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings
    assert result.stats["unsupported"] == ["filters.feTurbulence"]
    assert result.to_record()["warnings"] == ["unsupported_feature"]
    (rect,) = shapes(slide_root(target))
    assert frame(rect) == (10 * EMU, 20 * EMU, 50 * EMU, 30 * EMU)
    assert rect.find(f".//{A}solidFill/{A}srgbClr").get("val") == "336699"


def test_detectors_see_the_document_before_any_rewrite(inprocess_converter, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The CSS step removes style attributes; the raw pass still reports a detector that looks for one."""
    monkeypatch.setattr(unsupported, "DETECTORS", {"css.style-attribute": lambda root: any(e.get("style") for e in root.iter())})
    result = inprocess_converter.convert_text(svg_document('<rect width="5" height="5" style="fill:#ff0000"/>'), tmp_path / "o.pptx")
    assert result.ok and result.stats["unsupported"] == ["css.style-attribute"]


def test_property_set_only_by_a_style_sheet_class_rule_is_reported(inprocess_converter, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A detector reading a plain attribute sees a property a <style> rule sets: the second pass runs after CSS resolution."""
    monkeypatch.setattr(unsupported, "DETECTORS", {"stroke.paint-order": lambda root: any(e.get("paint-order") for e in root.iter())})
    body = '<rect class="p" x="10" y="20" width="50" height="30" fill="#336699" stroke="#000000"/>'
    result = inprocess_converter.convert_text(svg_document(body, defs="<style>.p { paint-order: stroke }</style>"), tmp_path / "o.pptx")
    assert result.ok
    assert result.stats["unsupported"] == ["stroke.paint-order"]
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings


def test_property_css_keeps_in_style_is_seen_through_property_value(inprocess_converter, tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    """mix-blend-mode is not a presentation attribute: CSS resolution leaves it in the element's style attribute."""
    def blends(root: etree._Element) -> bool:
        return any(unsupported.property_value(e, "mix-blend-mode") not in (None, "normal") for e in root.iter())
    monkeypatch.setattr(unsupported, "DETECTORS", {"filters.blend-modes": blends})
    body = '<rect class="m" x="10" y="20" width="50" height="30" fill="#336699"/>'
    result = inprocess_converter.convert_text(svg_document(body, defs="<style>.m { mix-blend-mode: multiply }</style>"), tmp_path / "o.pptx")
    assert result.ok and result.stats["unsupported"] == ["filters.blend-modes"]


def test_property_value_reads_the_attribute_then_the_style_declaration() -> None:
    root = etree.fromstring(svg_document('<rect paint-order="stroke" style="paint-order: fill"/><rect style="a: b; mix-blend-mode: screen"/>'
                                         '<rect/>').encode())
    first, second, third = root.iter(f"{SVG}rect")
    assert unsupported.property_value(first, "paint-order") == "stroke"
    assert unsupported.property_value(second, "mix-blend-mode") == "screen"
    assert unsupported.property_value(third, "mix-blend-mode") is None
