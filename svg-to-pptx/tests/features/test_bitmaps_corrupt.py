"""A bitmap that cannot be decoded is dropped and reported; nothing is drawn for it (feature bitmaps.corrupt-data)."""
from __future__ import annotations

import base64
import io
import random
import struct
import urllib.parse
import zlib
from pathlib import Path
from typing import Callable, Tuple

import pytest
from PIL import Image

from conftest import EMU, Converted, data_uri, frame, media, pictures, shapes, svg_document
from svgpptx import ConversionWarning

VALID_FRAME = (20 * EMU, 30 * EMU, 80 * EMU, 60 * EMU)    # the valid picture: x=20 y=30 80x60
RECT_FRAME = (200 * EMU, 150 * EMU, 100 * EMU, 50 * EMU)  # the vector shape: x=200 y=150 100x50


def _noise_png(width: int = 60, height: int = 40) -> bytes:
    """A PNG whose data does not compress away, so cutting it really loses pixels."""
    rng = random.Random(7)
    image = Image.new("RGB", (width, height))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(width * height)])
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()


def _uri(raw: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _truncated_png() -> bytes:
    """Valid signature, header and the start of the data; the rest is missing."""
    raw = _noise_png()
    return raw[: len(raw) // 2]


CORRUPT = {
    "truncated-png": _uri(_truncated_png()),
    "not-an-image": _uri(b"this is plain text, not a picture at all", "image/png"),
    "png-labelled-jpeg-truncated": _uri(_truncated_png(), "image/jpeg"),
    "invalid-base64": "data:image/jpeg;base64," + base64.b64encode(_noise_png()).decode("ascii")[:-3] + "!!",
    "bad-padding": "data:image/png;base64," + base64.b64encode(_noise_png()).decode("ascii")[:-5],
}


def _good_and_shape() -> str:
    valid = data_uri(Image.new("RGB", (80, 60), (200, 30, 30)))
    return (f'<image href="{valid}" x="20" y="30" width="80" height="60"/>'
            f'<rect x="200" y="150" width="100" height="50" fill="#0000ff"/>')


def _assert_dropped(result, target: Path, root, corrupt: int) -> None:
    """Nothing is drawn for the corrupt bitmaps; the valid picture and the rectangle keep their frames."""
    assert ConversionWarning.UNREADABLE_BITMAPS in result.warnings
    assert result.stats["images_unreadable"] == corrupt
    drawn = pictures(root)
    assert [frame(picture) for picture in drawn] == [VALID_FRAME]
    assert [medium.size for medium in media(target)] == [(80, 60)]
    assert [frame(shape) for shape in shapes(root)] == [RECT_FRAME]


@pytest.fixture()
def run(request: pytest.FixtureRequest, converter, tmp_path: Path) -> Callable[[str, str], Tuple[Converted, Path]]:
    """Convert a body (with the valid picture and the rectangle appended) and return result, slide and package."""
    from conftest import slide_root, svg_document
    if "monkeypatch" in request.fixturenames:  # a test that patches a library needs the conversion in this process
        converter = request.getfixturevalue("inprocess_converter")

    def go(body: str, defs: str = "") -> Tuple:
        target = tmp_path / "out.pptx"
        result = converter.convert_text(svg_document(body + _good_and_shape(), defs=defs), target)
        assert result.ok, result.error_message
        return result, target, slide_root(target)
    return go


@pytest.mark.parametrize("kind", sorted(CORRUPT))
def test_corrupt_bitmap_at_natural_size_is_dropped(run, kind: str) -> None:
    """No crop and no resize is needed (60x40 shown as 60x40), yet nothing may be drawn."""
    result, target, root = run(f'<image href="{CORRUPT[kind]}" x="120" y="30" width="60" height="40"/>')
    _assert_dropped(result, target, root, 1)


@pytest.mark.parametrize("kind", ["truncated-png", "png-labelled-jpeg-truncated"])
def test_corrupt_bitmap_that_needs_a_crop_is_dropped(run, kind: str) -> None:
    """A rectangular clip-path would crop it, an oversized display would shrink it."""
    clip = '<clipPath id="c"><rect x="130" y="40" width="30" height="20"/></clipPath>'
    body = (f'<g clip-path="url(#c)"><image href="{CORRUPT[kind]}" x="100" y="20" width="120" height="80"/></g>'
            f'<image href="{CORRUPT[kind]}" x="0" y="120" width="1800" height="1200"/>')
    result, target, root = run(body, defs=clip)
    _assert_dropped(result, target, root, 2)


def test_corrupt_bitmap_in_a_scaled_group_is_dropped(run) -> None:
    result, target, root = run(f'<g transform="scale(0.5)"><image href="{CORRUPT["truncated-png"]}" x="240" y="60" width="120" height="80"/></g>')
    _assert_dropped(result, target, root, 1)


def test_corrupt_bitmap_placed_through_use_is_dropped(run) -> None:
    """One corrupt bitmap defined once and placed twice is one corrupt bitmap and no picture."""
    defs = f'<image id="bad" href="{CORRUPT["truncated-png"]}" width="60" height="40"/>'
    result, target, root = run('<use href="#bad" x="120" y="30"/><use href="#bad" x="120" y="100"/>', defs=defs)
    _assert_dropped(result, target, root, 1)


def test_every_corrupt_bitmap_of_a_document_is_counted_and_dropped(run) -> None:
    """The 18-bitmaps-all-corrupt class: many corrupt bitmaps, one warning, the rest intact."""
    body = "".join(f'<image href="{CORRUPT[kind]}" x="{120 + 10 * index}" y="30" width="60" height="40"/>'
                   for index, kind in enumerate(sorted(CORRUPT)))
    result, target, root = run(body)
    _assert_dropped(result, target, root, len(CORRUPT))
    assert result.warnings.count(ConversionWarning.UNREADABLE_BITMAPS) == 1


def test_readable_bitmap_with_a_wrong_mime_type_is_still_drawn(run) -> None:
    """Only the content decides: a good PNG labelled image/jpeg is drawn at its place."""
    png = io.BytesIO()
    Image.new("RGB", (60, 40), (10, 200, 10)).save(png, "PNG")
    result, target, root = run(f'<image href="{_uri(png.getvalue(), "image/jpeg")}" x="120" y="30" width="60" height="40"/>')
    assert ConversionWarning.UNREADABLE_BITMAPS not in result.warnings
    assert result.stats["images_unreadable"] == 0
    assert sorted(frame(picture) for picture in pictures(root)) == sorted([VALID_FRAME, (120 * EMU, 30 * EMU, 60 * EMU, 40 * EMU)])
    assert sorted(medium.size for medium in media(target)) == [(60, 40), (80, 60)]


def _form(kind: str, raw: bytes) -> str:
    """The same bytes written as an embedded ``data:`` reference in one of the forms an SVG may use."""
    text = base64.b64encode(raw).decode("ascii")
    return {
        "leading-whitespace": f"  \n data:image/png;base64,{text}",
        "mime-parameter": f"data:image/png;charset=utf-8;base64,{text}",
        "upper-case-base64": f"data:image/png;BASE64,{text}",
        "upper-case-scheme": f"DATA:image/png;base64,{text}",
        "non-image-mime": f"data:application/octet-stream;base64,{text}",
        "no-mime": f"data:;base64,{text}",
        "percent-encoded": "data:image/png," + urllib.parse.quote_from_bytes(raw),
        "whitespace-in-payload": f"data:image/png;base64,{text[:40]}\n  {text[40:]}",
    }[kind]


FORMS = ["leading-whitespace", "mime-parameter", "upper-case-base64", "upper-case-scheme", "non-image-mime", "no-mime",
         "percent-encoded", "whitespace-in-payload"]
SHOWN = (120 * EMU, 30 * EMU, 60 * EMU, 40 * EMU)


@pytest.mark.parametrize("kind", FORMS)
def test_valid_bitmap_in_any_data_uri_form_is_drawn(run, kind: str) -> None:
    """Whatever the spelling of the ``data:`` reference, a decodable bitmap is drawn at its place."""
    png = io.BytesIO()
    Image.new("RGB", (60, 40), (10, 200, 10)).save(png, "PNG")
    result, target, root = run(f'<image href="{_form(kind, png.getvalue())}" x="120" y="30" width="60" height="40"/>')
    assert ConversionWarning.UNREADABLE_BITMAPS not in result.warnings
    assert result.stats["images_unreadable"] == 0
    assert sorted(frame(picture) for picture in pictures(root)) == sorted([VALID_FRAME, SHOWN])
    assert sorted(medium.size for medium in media(target)) == [(60, 40), (80, 60)]


@pytest.mark.parametrize("kind", FORMS)
def test_corrupt_bitmap_in_any_data_uri_form_is_dropped(run, kind: str) -> None:
    """The same corrupt bitmap is dropped, counted and reported however the ``data:`` reference is spelled."""
    result, target, root = run(f'<image href="{_form(kind, _truncated_png())}" x="120" y="30" width="60" height="40"/>')
    _assert_dropped(result, target, root, 1)


def _bomb_png() -> bytes:
    """A tiny PNG whose header declares 20000x20000 pixels, far over Pillow's decompression-bomb limit."""
    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    header = struct.pack(">IIBBBBB", 20000, 20000, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\0")) + chunk(b"IEND", b"")


def test_bitmap_over_pillows_pixel_limit_is_dropped_not_a_failure(run) -> None:
    result, target, root = run(f'<image href="{_uri(_bomb_png())}" x="120" y="30" width="60" height="40"/>')
    _assert_dropped(result, target, root, 1)


# pytest discards filters set at import while collecting, so the library's own filter is not what hides the warning here.
@pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")
def test_bitmap_in_pillows_warning_band_is_drawn(run, monkeypatch) -> None:
    """Pillow only warns between MAX_IMAGE_PIXELS and twice that; such a bitmap decodes and is drawn as usual."""
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 2500)  # the fixture's 80x60 picture has 4800 pixels: in the band
    result, target, root = run("")
    assert ConversionWarning.UNREADABLE_BITMAPS not in result.warnings
    assert result.stats["images_unreadable"] == 0
    assert [frame(picture) for picture in pictures(root)] == [VALID_FRAME]
    assert [medium.size for medium in media(target)] == [(80, 60)]


LEAK_PROBE = """
import warnings
from pathlib import Path
with warnings.catch_warnings(record=True) as caught:
    warnings.simplefilter("always")
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 2500
    from svgpptx import Converter
    result = Converter().convert_text(open({svg!r}).read(), Path({out!r}))
print(result.ok, sum(issubclass(w.category, Image.DecompressionBombWarning) for w in caught))
"""


def test_no_decompression_bomb_warning_escapes_in_the_warning_band(tmp_path: Path) -> None:
    """Checked in a fresh interpreter, so the import-time filter counts (pytest drops filters set while collecting)."""
    import subprocess
    import sys

    svg = tmp_path / "in.svg"
    svg.write_text(svg_document(f'<image href="{data_uri(Image.new("RGB", (80, 60), "red"))}" x="20" y="30" width="80" height="60"/>'))
    probe = LEAK_PROBE.format(svg=str(svg), out=str(tmp_path / "out.pptx"))
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True)
    assert done.stdout.split() == ["True", "0"], done.stderr[-600:]


def _small_png() -> bytes:
    png = io.BytesIO()
    Image.new("RGB", (5, 5), (10, 20, 30)).save(png, "PNG")
    return png.getvalue()


def test_valid_bitmap_with_percent_encoded_base64_is_drawn(run) -> None:
    """``=`` written as ``%3D`` is legal (percent-decode, then base64); a literal ``+`` stays a plus."""
    raw = _small_png()
    raw += b"\0" * (-len(raw) % 3) + b"\xfb\xef\xbe" + b"\0"  # trailing bytes after IEND: the text has "++++" and "=="
    text = base64.b64encode(raw).decode("ascii")
    assert "+" in text
    href = "data:image/png;base64," + urllib.parse.quote(text, safe="+/")
    assert "%3D" in href
    result, target, root = run(f'<image href="{href}" x="120" y="30" width="60" height="40"/>')
    assert result.stats["images_unreadable"] == 0
    assert sorted(frame(picture) for picture in pictures(root)) == sorted([VALID_FRAME, (130 * EMU, 30 * EMU, 40 * EMU, 40 * EMU)])  # 5x5 fitted into 60x40
    assert sorted(medium.size for medium in media(target)) == [(5, 5), (80, 60)]


def test_corrupt_bitmap_with_percent_encoded_base64_is_dropped(run) -> None:
    href = "data:image/png;base64," + urllib.parse.quote(base64.b64encode(_truncated_png()).decode("ascii"), safe="")
    assert "%2B" in href or "%2F" in href or "%3D" in href
    result, target, root = run(f'<image href="{href}" x="120" y="30" width="60" height="40"/>')
    _assert_dropped(result, target, root, 1)


@pytest.mark.parametrize("canonical", [True, False])
def test_svg_picture_in_a_data_uri_is_left_alone(run, canonical: bool) -> None:
    """An image/svg+xml data URI is no bitmap: it is kept and drawn as before, not dropped by the readable check."""
    inner = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="red"/></svg>'
    href = _uri(inner, "image/svg+xml") if canonical else "data:image/svg+xml," + urllib.parse.quote_from_bytes(inner)
    _, _, root = run(f'<image href="{href}" x="120" y="30" width="60" height="40"/>')
    assert len(pictures(root)) == 2
