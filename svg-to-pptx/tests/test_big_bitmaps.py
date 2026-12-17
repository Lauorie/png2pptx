"""An ordinary drawing with a large embedded picture converts, and the picture arrives untouched (N12).

svg2ooxml gives up on an attribute value over 10,000,000 bytes (an empty slide) and on a document over 20 MiB; the
pictures here are noise, which does not compress, so their ``data:`` URIs are as large as those of photographs.
"""
from __future__ import annotations

import base64
import hashlib
import io
import random
import zipfile
from pathlib import Path
from typing import Dict, List, Set

import pytest
from PIL import Image

from conftest import pictures, slide_root, text_of, text_shapes
from svgpptx import ConversionWarning, Converter, ErrorCode
from svgpptx import engine as engine_module
from svgpptx.package import SlideSummary

HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="1600" height="1100" '
        'viewBox="0 0 1600 1100">')
DIAGRAM = ('<rect x="20" y="20" width="300" height="80" fill="#def" stroke="#36c"/><circle cx="1500" cy="60" r="30" fill="#fc0"/>'
           '<text x="40" y="70" font-size="28">Method overview</text><text x="40" y="1080" font-size="20">Figure 1</text>')
TEXTS = ["Method overview", "Figure 1"]


def noise(width: int, height: int, mode: str = "RGBA", kind: str = "PNG", seed: int = 1) -> bytes:
    """A picture of random pixels: it compresses as badly as a photograph with fine detail."""
    image = Image.frombytes(mode, (width, height), random.Random(seed).randbytes(width * height * len(mode)))
    buffer = io.BytesIO()
    if kind == "PNG":
        image.save(buffer, "PNG", compress_level=1)
    else:
        image.save(buffer, "JPEG", quality=100, subsampling=0)
    return buffer.getvalue()


def uri(data: bytes, kind: str = "png") -> str:
    return f"data:image/{kind};base64,{base64.b64encode(data).decode('ascii')}"


def media_hashes(package: Path) -> List[str]:
    with zipfile.ZipFile(package) as archive:
        return sorted(hashlib.sha256(archive.read(name)).hexdigest() for name in archive.namelist() if name.startswith("ppt/media/"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture(scope="module")
def photo() -> bytes:
    """2496 x 1664 RGBA: 16.6 MB as a PNG, a ``data:`` URI of 22 MB."""
    data = noise(2496, 1664)
    assert len(uri(data)) > 20 * 1024 * 1024
    return data


@pytest.fixture(scope="module")
def smaller() -> bytes:
    """2336 x 1752 in grey with alpha: a ``data:`` URI just over libxml2's 10,000,000 bytes, under svg2ooxml's 20 MiB."""
    data = noise(2336, 1752, "LA", seed=2)
    assert 10_000_000 < len(uri(data)) < 12_000_000
    return data


def image(reference: str, extra: str = "") -> str:
    return f'<image x="50" y="120" width="1500" height="1000" {extra} href="{reference}"/>'


def structures(reference: str) -> Dict[str, str]:
    """The ways the model's files hold their picture; the value is the body of the document."""
    return {
        "defs_group_use": f'<defs><g id="s">{image(reference)}</g></defs>{DIAGRAM}<use href="#s"/>',
        "in_the_body": DIAGRAM + image(reference),
        "symbol_use": f'<defs><symbol id="s">{image(reference)}</symbol></defs>{DIAGRAM}<use xlink:href="#s"/>',
        "used_twice": (f'<defs><g id="s">{image(reference)}</g></defs>{DIAGRAM}<use href="#s"/>'
                       '<use href="#s" transform="translate(800 0) scale(0.4)"/>'),
        "clipped": (f'<defs><clipPath id="c"><rect x="50" y="120" width="1500" height="1000" rx="40"/></clipPath></defs>{DIAGRAM}'
                    f'<g clip-path="url(#c)">{image(reference)}</g>'),
        "half_transparent": DIAGRAM + image(reference, 'opacity="0.5"'),
    }


@pytest.mark.parametrize("structure", ["defs_group_use", "in_the_body", "symbol_use", "used_twice", "clipped", "half_transparent"])
@pytest.mark.parametrize("size", ["over_10_MB", "over_20_MiB"])
def test_a_drawing_with_one_large_picture_converts_with_the_picture_untouched(converter: Converter, tmp_path: Path, photo: bytes,
                                                                                smaller: bytes, structure: str, size: str) -> None:
    data = smaller if size == "over_10_MB" else photo
    result = converter.convert_text(HEAD + structures(uri(data))[structure] + "</svg>", tmp_path / "a.pptx")
    assert result.ok, (result.error_code, result.error_message)
    slide = slide_root(tmp_path / "a.pptx")
    copies = 2 if structure == "used_twice" else 1
    assert len(pictures(slide)) == copies and result.stats["pictures"] == copies
    assert [text_of(shape) for shape in text_shapes(slide)] == TEXTS and result.stats["shapes"] >= 4 + copies
    assert set(media_hashes(tmp_path / "a.pptx")) == {sha(data)}, "the bytes of the picture as they were embedded: nothing re-encoded"
    assert ConversionWarning.UNREADABLE_BITMAPS not in result.warnings


def test_a_large_jpeg_and_three_large_pictures_convert(converter: Converter, tmp_path: Path, photo: bytes, smaller: bytes) -> None:
    jpeg = noise(3061, 2100, "RGB", "JPEG", seed=3)
    assert len(uri(jpeg, "jpeg")) > 10_000_000
    body = DIAGRAM + "".join(f'<image x="{40 + 520 * n}" y="150" width="500" height="340" href="{reference}"/>'
                              for n, reference in enumerate((uri(photo), uri(jpeg, "jpeg"), uri(smaller))))
    result = converter.convert_text(HEAD + body + "</svg>", tmp_path / "a.pptx")
    assert result.ok, (result.error_code, result.error_message)
    assert result.stats["pictures"] == 3 and [text_of(shape) for shape in text_shapes(slide_root(tmp_path / "a.pptx"))] == TEXTS
    stored = media_hashes(tmp_path / "a.pptx")
    assert len(stored) == 3 and len(set(stored)) == 3


def test_a_large_picture_that_is_shown_small_is_still_resampled_as_before(converter: Converter, tmp_path: Path, photo: bytes) -> None:
    body = DIAGRAM + f'<image x="50" y="120" width="300" height="200" href="{uri(photo)}"/>'
    result = converter.convert_text(HEAD + body + "</svg>", tmp_path / "a.pptx")
    assert result.ok and result.stats["images_shrunk"] == 1 and result.stats["pictures"] == 1
    with zipfile.ZipFile(tmp_path / "a.pptx") as archive:
        (name,) = [name for name in archive.namelist() if name.startswith("ppt/media/")]
        assert Image.open(io.BytesIO(archive.read(name))).size == (900, 600)


def test_a_filter_on_a_large_picture_is_reported_and_the_picture_is_drawn(converter: Converter, tmp_path: Path, smaller: bytes) -> None:
    defs = ('<defs><filter id="edge-clean"><feMorphology operator="erode" radius="1"/><feGaussianBlur stdDeviation="0.6"/>'
            '<feComposite in="SourceGraphic" operator="in"/></filter></defs>')
    result = converter.convert_text(HEAD + defs + DIAGRAM + image(uri(smaller), 'filter="url(#edge-clean)"') + "</svg>", tmp_path / "a.pptx")
    assert result.ok, (result.error_code, result.error_message)
    slide = slide_root(tmp_path / "a.pptx")
    assert [text_of(shape) for shape in text_shapes(slide)] == TEXTS
    assert len(pictures(slide)) == 1, "the picture is on the slide"
    assert ConversionWarning.UNSUPPORTED_FEATURE in result.warnings, "that its filter is not applied is told"


def test_an_empty_slide_for_a_document_that_draws_something_is_a_failure_not_an_empty_svg(
        inprocess_converter: Converter, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module, "summarize", lambda path: SlideSummary(0, 0, 0))
    lost = inprocess_converter.convert_text(HEAD + DIAGRAM + "</svg>", tmp_path / "a.pptx")
    assert lost.error_code is ErrorCode.CONVERSION_FAILED, lost.error_message
    assert "2 pictures and texts" in (lost.error_message or "") and "nothing to draw" not in (lost.error_message or "")
    empty = inprocess_converter.convert_text(HEAD + "<defs><rect id='r' width='5' height='5'/></defs></svg>", tmp_path / "b.pptx")
    assert empty.error_code is ErrorCode.EMPTY_SVG
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name, document", [
    # a fuzzed file lost its ``</style>``: the lenient reading puts the whole drawing inside the style sheet
    ("inside a style element", HEAD + "<style>.a{fill:red}" + DIAGRAM + "</style></svg>"),
    ("inside a title", HEAD + "<title>t" + DIAGRAM + "</title></svg>"),
    ("inside a gradient", HEAD + '<linearGradient id="g">' + DIAGRAM + "</linearGradient></svg>"),
    ("inside a shape", HEAD + '<rect width="0" height="0">' + DIAGRAM + "</rect></svg>"),
    ("inside an unknown element", HEAD + "<blink>" + DIAGRAM + "</blink></svg>"),
])
def test_what_stands_where_nothing_is_rendered_is_not_counted_as_drawn(name: str, document: str, inprocess_converter: Converter,
                                                                       tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Found by the fuzzer: such a file draws nothing in a browser, so its empty slide is an empty SVG and no failure."""
    monkeypatch.setattr(engine_module, "summarize", lambda path: SlideSummary(0, 0, 0))
    result = inprocess_converter.convert_text(document, tmp_path / "a.pptx")
    assert result.error_code is ErrorCode.EMPTY_SVG, (name, result.error_message)


def test_texts_in_groups_links_and_nested_canvases_are_counted_as_drawn(inprocess_converter: Converter, tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module, "summarize", lambda path: SlideSummary(0, 0, 0))
    body = "<g><a href='#x'><svg><switch>" + DIAGRAM + "</switch></svg></a></g>"
    result = inprocess_converter.convert_text(HEAD + body + "</svg>", tmp_path / "a.pptx")
    assert result.error_code is ErrorCode.CONVERSION_FAILED, result.error_message


def _corpus() -> List[Path]:
    root = Path(__file__).resolve().parents[1] / "corpora"
    return sorted([*(root / "dev" / "svg").glob("*.svg"), *(root / "dev_unofficial" / "svg").glob("*.svg")])


def test_every_real_file_gives_a_slide_with_all_the_pictures_a_browser_draws(converter: Converter, tmp_path: Path) -> None:
    from acceptance.render_chromium import chromium, render_svg  # noqa: PLC0415 - starts a browser
    files = _corpus()
    assert len(files) == 50
    short: Set[str] = set()
    with chromium() as browser:
        for path in files:
            result = converter.convert_file(path, tmp_path / f"{path.stem}.pptx")
            assert result.ok and result.stats["shapes"] > 0, path.name
            if b"<image" in path.read_bytes():
                facts = render_svg(path, tmp_path / "render.png", 400, browser)
                if result.stats["pictures"] < facts.images_rendered:
                    short.add(f"{path.name}: {result.stats['pictures']} pictures, the browser draws {facts.images_rendered}")
    assert short == set()
