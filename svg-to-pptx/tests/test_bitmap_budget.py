"""The pixels the embedded bitmaps decode to are budgeted from their headers, before anything is decoded (N3)."""
from __future__ import annotations

import base64
import struct
import threading
import time
import zlib
from pathlib import Path
from typing import List, Tuple

import pytest
from lxml import etree
from PIL import Image

from conftest import data_uri, svg_document
from svgpptx import ConversionResult, Converter, ConverterConfig, ErrorCode, IsolationConfig, Limits
from svgpptx.bitmap_budget import check_pixels, header_pixels, measure_pixels
from svgpptx.complexity import TooComplexError

MIB = 1024 * 1024
ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")   # the product ignores it at import


def transparent_png(width: int, height: int) -> bytes:
    """An all-transparent RGBA PNG written by hand: megabytes of pixels in a few kilobytes, never held in memory."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    packer = zlib.compressobj(1)
    row = b"\x00" * (1 + width * 4)
    body = b"".join(packer.compress(row) for _ in range(height)) + packer.flush()
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", body) + chunk(b"IEND", b""))


def uri(width: int, height: int) -> str:
    return "data:image/png;base64," + base64.b64encode(transparent_png(width, height)).decode("ascii")


def images(reference: str, copies: int) -> str:
    return svg_document("".join(f'<image x="{n}" y="{n}" width="300" height="200" href="{reference}"/>' for n in range(copies))
                        + '<rect width="10" height="10" fill="red"/>')


def measured(converter: Converter, document: str, target: Path) -> Tuple[ConversionResult, float, int]:
    """Convert and report the result, the seconds it took and the peak resident memory of the workers in MiB."""
    peak, stop = [0], threading.Event()

    def sample() -> None:
        while not stop.is_set():
            for pid in converter.worker_pids():
                try:
                    peak[0] = max(peak[0], int(Path(f"/proc/{pid}/statm").read_text(encoding="ascii").split()[1]) * 4096)
                except (OSError, IndexError):
                    pass
            time.sleep(0.005)
    thread = threading.Thread(target=sample)
    thread.start()
    started = time.monotonic()
    try:
        result = converter.convert_text(document, target)
    finally:
        stop.set()
        thread.join()
    return result, time.monotonic() - started, peak[0] // MIB


@pytest.fixture(scope="module")
def bomb() -> str:
    """The reviewer's picture: 13,300 x 13,300 transparent pixels (177 megapixels) in under a megabyte."""
    return uri(13300, 13300)


@pytest.mark.parametrize("copies", [1, 8])
def test_the_reviewers_decompression_bomb_is_refused_from_its_header(bomb: str, tmp_path: Path, private_tmp: Path, copies: int) -> None:
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1))) as fresh:
        result, seconds, peak = measured(fresh, images(bomb, copies), tmp_path / "a.pptx")
        assert result.error_code is ErrorCode.TOO_COMPLEX, (result.error_code, result.error_message)
        assert seconds < 5.0 and peak < 600, (seconds, peak)
        message = result.error_message or ""
        assert "max_image_pixels" in message and str(13300 * 13300) in message and str(Limits().max_image_pixels) in message
        assert fresh.convert_text(svg_document('<rect width="9" height="9"/>'), tmp_path / "b.pptx").ok


def test_many_bitmaps_that_are_each_allowed_are_refused_together(tmp_path: Path, private_tmp: Path) -> None:
    limits = Limits(max_image_pixels=300_000, max_document_pixels=1_000_000)
    picture = uri(500, 500)
    with Converter(ConverterConfig(isolation=IsolationConfig(workers=1), limits=limits)) as small:
        assert small.convert_text(images(picture, 4), tmp_path / "a.pptx").ok
        refused = small.convert_text(images(picture, 5), tmp_path / "b.pptx")
        assert refused.error_code is ErrorCode.TOO_COMPLEX
        message = refused.error_message or ""
        assert "max_document_pixels" in message and "1250000" in message and "1000000" in message, message
        one = small.convert_text(images(uri(600, 501), 1), tmp_path / "c.pptx")
        assert one.error_code is ErrorCode.TOO_COMPLEX and "max_image_pixels" in (one.error_message or "")


def test_the_sizes_come_from_the_headers_and_nothing_is_decoded(bomb: str) -> None:
    started = time.monotonic()
    assert header_pixels(bomb) == 13300 * 13300 and time.monotonic() - started < 0.5
    assert header_pixels(uri(20000, 20000)) == 0, "400 megapixels: Pillow refuses to open it, the bitmap pass drops it unread"
    assert header_pixels(data_uri(Image.new("RGB", (640, 480)), "JPEG")) == 640 * 480
    assert header_pixels(data_uri(Image.new("L", (30, 20)), "GIF")) == 600
    assert header_pixels("data:image/png;base64,AAAA") == 0, "not a bitmap: the bitmap pass reports it, the budget ignores it"
    assert header_pixels("data:image/svg+xml;base64,PHN2Zy8+") == 0
    assert header_pixels("data:image/png;base64,@@@") == 0
    root = etree.fromstring(svg_document(
        f'<image href="{uri(100, 50)}" width="5" height="5"/><image xlink:href="{uri(10, 10)}" width="5" height="5"/>'
        '<image href="picture.png" width="5" height="5"/>', defs=f'<image id="d" href="{uri(40, 40)}" width="5" height="5"/>'))
    assert measure_pixels(root) == (5000, 5000 + 100 + 1600), "every embedded bitmap is decoded once, wherever it stands"
    with pytest.raises(TooComplexError, match="max_document_pixels"):
        check_pixels(root, Limits(max_document_pixels=6699))
    assert check_pixels(root, Limits(max_document_pixels=6700, max_image_pixels=5000)) == (5000, 6700)


def test_a_picture_five_times_the_largest_real_one_converts(converter: Converter, tmp_path: Path) -> None:
    side_by = (5120, 4096)   # 21 megapixels; the largest bitmap of the development files has 4.2
    result, seconds, peak = measured(converter, images(uri(*side_by), 6), tmp_path / "a.pptx")
    assert result.ok and result.stats["pictures"] == 6, result.error_message
    assert side_by[0] * side_by[1] * 6 >= 5 * 24_096_192, "and six of them are five times the largest sum"
    assert seconds < 10.0 and peak < 1024, (seconds, peak)


def test_the_budgets_leave_real_documents_five_times_their_need() -> None:
    largest = total = 0
    paths: List[Path] = [*(ROOT / "corpora" / "dev" / "svg").glob("*.svg"), *(ROOT / "corpora" / "dev_unofficial" / "svg").glob("*.svg")]
    assert len(paths) == 50
    for path in paths:
        if b"<image" not in path.read_bytes():
            continue
        one, every = measure_pixels(etree.parse(str(path), etree.XMLParser(huge_tree=True)).getroot())
        largest, total = max(largest, one), max(total, every)
    assert (largest, total) == (4_194_304, 24_096_192)
    assert Limits().max_image_pixels >= 5 * largest and Limits().max_document_pixels >= 5 * total
