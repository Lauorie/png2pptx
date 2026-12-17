"""Bad input, package validity, geometry fidelity, concurrency and the API contract."""
from __future__ import annotations

import socket
import threading
import zipfile
from pathlib import Path

import pytest
from conftest import A, shapes, slide_root, svg_document, text_of, text_shapes
from pptx import Presentation

from svgpptx import ConversionResult, Converter, ConverterConfig, ErrorCode, ConversionWarning

RECT = '<rect x="10" y="10" width="50" height="30" fill="#336699"/>'


def test_html_entity_does_not_lose_the_rest_of_the_drawing(convert):
    _, root = convert('<text x="10" y="20" font-size="12">K &times; N</text><text x="10" y="60" font-size="12">after</text>')
    assert [text_of(shape) for shape in text_shapes(root)] == ["K × N", "after"]


def test_missing_attribute_quote_does_not_lose_the_rest_of_the_drawing(converter, tmp_path):
    svg = svg_document('<text x="10" y="20" class="a text-anchor="middle">broken</text><g><text x="10" y="60" font-size="12">after</text>' + RECT + "</g>")
    result = converter.convert_text(svg, tmp_path / "o.pptx")
    assert result.ok and ConversionWarning.XML_RECOVERED in result.warnings
    root = slide_root(tmp_path / "o.pptx")
    assert "after" in [text_of(shape) for shape in text_shapes(root)]
    assert root.find(f".//{A}prstGeom") is not None, "the rectangle after the error must still be drawn"


def test_mismatched_tag_does_not_lose_the_rest_of_the_drawing(converter, tmp_path):
    svg = svg_document('<g><text x="10" y="20" font-size="12">one</g></text><text x="10" y="60" font-size="12">two</text>')
    result = converter.convert_text(svg, tmp_path / "o.pptx")
    assert result.ok
    assert [text_of(shape) for shape in text_shapes(slide_root(tmp_path / "o.pptx"))] == ["one", "two"]


@pytest.mark.parametrize("content, code", [
    ("", ErrorCode.EMPTY_SVG),
    ("<svg", ErrorCode.INVALID_SVG),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g">', ErrorCode.EMPTY_SVG),
    ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"></svg>', ErrorCode.EMPTY_SVG),
    ("hello, not an svg", ErrorCode.INVALID_SVG),
    ("<html><body><p>hi</p></body></html>", ErrorCode.INVALID_SVG),
])
def test_unusable_input_fails_with_a_code_and_writes_nothing(converter, tmp_path, content, code):
    target = tmp_path / "o.pptx"
    result = converter.convert_text(content, target)
    assert (result.ok, result.error_code) == (False, code)
    assert result.error_message
    assert list(tmp_path.iterdir()) == []


def test_missing_input_file_fails_with_a_code(converter, tmp_path):
    result = converter.convert_file(tmp_path / "nope.svg", tmp_path / "o.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.INPUT_NOT_FOUND)


def test_input_that_is_not_utf8_fails_with_a_code(converter, tmp_path):
    source = tmp_path / "latin.svg"
    source.write_bytes(svg_document('<text x="1" y="9">café</text>').encode("latin-1"))
    result = converter.convert_file(source, tmp_path / "o.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.NOT_UTF8)


def test_input_over_the_size_limit_is_refused(tmp_path):
    small = Converter(ConverterConfig(max_svg_bytes=200))
    result = small.convert_text(svg_document(RECT * 20), tmp_path / "o.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.INPUT_TOO_LARGE)


def test_failed_conversion_leaves_an_existing_target_untouched(converter, tmp_path):
    target = tmp_path / "o.pptx"
    assert converter.convert_text(svg_document(RECT), target).ok
    before = target.read_bytes()
    assert not converter.convert_text("not an svg", target).ok
    assert target.read_bytes() == before


def test_only_the_pptx_is_left_in_the_output_directory(converter, tmp_path):
    out = tmp_path / "deep" / "er"
    assert converter.convert_text(svg_document(RECT), out / "o.pptx").ok
    assert [path.name for path in out.iterdir()] == ["o.pptx"]


def test_package_opens_and_has_the_aspect_ratio_of_the_viewbox(converter, tmp_path):
    target = tmp_path / "o.pptx"
    assert converter.convert_text(svg_document(RECT, width=1400, height=640), target).ok
    with zipfile.ZipFile(target) as package:
        assert "_rels/.rels" in package.namelist()
    presentation = Presentation(str(target))
    assert len(presentation.slides) == 1
    assert presentation.slide_width / presentation.slide_height == pytest.approx(1400 / 640, rel=0.01)


def test_percentage_sized_root_uses_the_viewbox(converter, tmp_path):
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1400 640" width="100%" height="100%">' + RECT + "</svg>"
    target = tmp_path / "o.pptx"
    assert converter.convert_text(svg, target).ok
    presentation = Presentation(str(target))
    assert presentation.slide_width / presentation.slide_height == pytest.approx(1400 / 640, rel=0.01)


def test_polygon_with_many_segments_is_not_refitted_into_curves(convert):
    path = "M -6 13 L -6 -1 L -9 -1 L -9 -8 L -6 -13 L -3 -8 L 1 -13 L 3 -8 L 5 -6 L 5 -2 L 1 0 L 1 4 L 7 4 L 9 6 L 9 13 L 6 13 L 6 9 L -3 9 L -3 13 Z"
    _, root = convert(f'<path transform="translate(100,100)" d="{path}" fill="#e8e8e8" stroke="#222"/>')
    shape = shapes(root)[0]
    assert len(shape.findall(f".//{A}lnTo")) == 19 and not shape.findall(f".//{A}cubicBezTo")


@pytest.mark.parametrize("vector, angle", [('x1="0" y1="0" x2="1" y2="0"', 0), ('x1="0" y1="0" x2="0" y2="1"', 5_400_000)])
def test_linear_gradient_direction(convert, vector, angle):
    defs = f'<linearGradient id="g" {vector}><stop offset="0" stop-color="#f00"/><stop offset="1" stop-color="#00f"/></linearGradient>'
    _, root = convert('<rect x="10" y="10" width="200" height="40" fill="url(#g)"/>', defs=defs)
    assert int(root.find(f".//{A}lin").get("ang")) == angle


def test_external_entity_is_not_resolved(converter, tmp_path):
    svg = ('<?xml version="1.0"?><!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/hostname">]>'
           '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50" width="100" height="50"><text x="1" y="20" font-size="10">a&xxe;b</text></svg>')
    target = tmp_path / "o.pptx"
    assert converter.convert_text(svg, target).ok
    with zipfile.ZipFile(target) as package:
        assert socket.gethostname().encode() not in package.read("ppt/slides/slide1.xml")


def test_one_converter_is_safe_to_share_between_threads(converter, tmp_path):
    results = {}

    def work(index: int) -> None:
        body = f'<text x="10" y="30" font-size="14">thread {index}</text>' + RECT
        results[index] = converter.convert_text(svg_document(body), tmp_path / f"{index}.pptx")

    threads = [threading.Thread(target=work, args=(index,)) for index in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert all(results[index].ok for index in range(8))
    for index in range(8):
        assert [text_of(shape) for shape in text_shapes(slide_root(tmp_path / f"{index}.pptx"))] == [f"thread {index}"]


def test_same_input_gives_the_same_slide(converter, tmp_path):
    svg = svg_document(RECT + '<text x="10" y="80" font-size="14">same</text>')
    for name in ("a", "b"):
        assert converter.convert_text(svg, tmp_path / f"{name}.pptx").ok
    read = lambda name: zipfile.ZipFile(tmp_path / f"{name}.pptx").read("ppt/slides/slide1.xml")  # noqa: E731
    assert read("a") == read("b")


def test_result_is_a_record_with_stable_fields(converter, tmp_path):
    result = converter.convert_text(svg_document(RECT), tmp_path / "o.pptx", name="figure")
    assert isinstance(result, ConversionResult)
    record = result.to_record()
    assert record["name"] == "figure" and record["ok"] is True and record["error_code"] is None
    assert record["shapes"] == 1 and record["warnings"] == []
    assert {"seconds", "pptx_bytes", "pictures", "text_shapes", "target"} <= set(record)
