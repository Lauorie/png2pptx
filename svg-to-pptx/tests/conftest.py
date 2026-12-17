"""Shared fixtures: one converter per session and helpers to look inside a PPTX."""
from __future__ import annotations

import base64
import io
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, Iterator, List, Tuple

import pytest
from lxml import etree
from PIL import Image

from svgpptx import ConversionResult, Converter, ConverterConfig, IsolationConfig

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
EMU = 9525  # EMU per SVG user unit when the SVG is sized in px
Converted = Tuple[ConversionResult, etree._Element]


def svg_document(body: str, width: int = 400, height: int = 300, defs: str = "") -> str:
    """A minimal SVG around some content."""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {width} {height}" width="{width}" height="{height}"><defs>{defs}</defs>{body}</svg>')


def slide_root(pptx: Path) -> etree._Element:
    """The parsed first slide of a package."""
    with zipfile.ZipFile(pptx) as package:
        return etree.fromstring(package.read("ppt/slides/slide1.xml"))


def media(pptx: Path) -> List[Image.Image]:
    """Every bitmap stored in a package."""
    with zipfile.ZipFile(pptx) as package:
        names = sorted(name for name in package.namelist() if name.startswith("ppt/media/"))
        return [Image.open(io.BytesIO(package.read(name))) for name in names]


def data_uri(image: Image.Image, kind: str = "PNG") -> str:
    """A bitmap as a ``data:`` URI."""
    buffer = io.BytesIO()
    image.save(buffer, kind)
    return f"data:image/{kind.lower()};base64,{base64.b64encode(buffer.getvalue()).decode('ascii')}"


def shapes(root: etree._Element) -> List[etree._Element]:
    """All plain shapes of a slide, groups expanded."""
    return list(root.iter(f"{P}sp"))


def pictures(root: etree._Element) -> List[etree._Element]:
    """All pictures of a slide."""
    return list(root.iter(f"{P}pic"))


def text_of(shape: etree._Element) -> str:
    """The characters of a shape."""
    return "".join(node.text or "" for node in shape.iter(f"{A}t"))


def text_shapes(root: etree._Element) -> List[etree._Element]:
    """Shapes that carry characters, in document order."""
    return [shape for shape in shapes(root) if text_of(shape).strip()]


def line_of(shape: etree._Element) -> etree._Element:
    """The outline properties of a shape."""
    return shape.find(f"{P}spPr/{A}ln")


def frame(shape: etree._Element) -> Tuple[int, int, int, int]:
    """Offset and extent of a shape in EMU."""
    off, ext = shape.find(f".//{A}xfrm/{A}off"), shape.find(f".//{A}xfrm/{A}ext")
    return int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))


@pytest.fixture(scope="session")
def converter() -> Iterator[Converter]:
    """The converter as deployed: conversions run in worker processes."""
    with Converter() as shared:
        yield shared


@pytest.fixture(scope="session")
def inprocess_converter() -> Converter:
    """A converter that works inside the test process: for tests that patch the converter's own modules."""
    return Converter(ConverterConfig(isolation=IsolationConfig(enabled=False)))


@pytest.fixture()
def convert(converter: Converter, tmp_path: Path) -> Callable[..., Converted]:
    """Convert SVG content and return the result with the parsed slide."""
    def run(body: str, width: int = 400, height: int = 300, defs: str = "") -> Converted:
        target = tmp_path / "out.pptx"
        result = converter.convert_text(svg_document(body, width, height, defs), target)
        assert result.ok, result.error_message
        return result, slide_root(target)
    return run


@pytest.fixture()
def private_tmp(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A temporary directory of the test's own: whatever a converter made in this test leaves behind is found here."""
    folder = tmp_path_factory.mktemp("private_tmp")
    monkeypatch.setenv("TMPDIR", str(folder))
    monkeypatch.setattr(tempfile, "tempdir", None)
    return folder


@pytest.fixture(scope="session")
def faulty_python(tmp_path_factory: pytest.TempPathFactory) -> str:
    """An 'interpreter' that starts the fault-injecting worker (``isolation_faults``) whatever it is asked to run."""
    from isolation_helpers import write_wrapper  # noqa: PLC0415 - imports this module
    return write_wrapper(tmp_path_factory.mktemp("faulty") / "python")
