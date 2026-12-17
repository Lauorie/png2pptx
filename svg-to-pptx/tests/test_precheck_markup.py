"""The markup budget counts every byte but the payload of a genuine ``data:`` URI, told by structure (N4)."""
from __future__ import annotations

import random
import time
import tracemalloc
from pathlib import Path
from typing import List, Tuple

import pytest

from svgpptx import Converter, ConverterConfig, ErrorCode, Limits
from svgpptx.precheck import MarkupCounter, markup_bytes

ROOT = Path(__file__).resolve().parents[1]
HEAD = b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 10 10">'
BASE64 = b"QUJD" * 4000
PAYLOAD = b"image/png;base64," + BASE64   # of a URI: the media type is counted, the data is not
Piece = Tuple[bytes, int]   # a fragment of a document and how many of its bytes are payload (not counted)

EXEMPT: List[Piece] = [
    (b'<image href="data:' + PAYLOAD + b'" width="5"/>', len(BASE64)),
    (b"<image xlink:href='data:" + PAYLOAD + b"'/>", len(BASE64)),
    (b'<image href = "  data:' + PAYLOAD + b'"/>', len(BASE64)),
    (b'<img src="data:' + PAYLOAD + b'"/>', len(BASE64)),
    (b'<rect style="fill:url(data:' + PAYLOAD + b');stroke:red"/>', len(BASE64)),
    (b"<rect style=\"fill:url( 'data:" + PAYLOAD + b"' )\"/>", len(BASE64)),
    (b'<rect fill="url(data:' + PAYLOAD + b') red" filter="url(#f)"/>', len(BASE64)),
    (b"<style>@font-face{font-family:f;src:url(data:" + PAYLOAD + b') format("woff2")}</style>', len(BASE64)),
    (b'<style type="text/css"><![CDATA[a{b:url("data:' + PAYLOAD + b'")} c > d {e:f}]]></style>', len(BASE64)),
    (b'<image href="data:image/png;base64,' + b"QUJD\n" * 500 + b'"/>', 2500),            # base64 in lines
    (b'<image href="data:application/octet-stream,' + b"%41%42-_.~" * 300 + b'"/>', 3000),   # percent-encoded
]
DECLARATIONS = b"fill:red;stroke:blue;" * 1000
COUNTED: List[bytes] = [
    b'<rect style="data:;' + DECLARATIONS + b'"/>',                         # the reviewer's disguise: a style is no URI
    b'<rect style="' + DECLARATIONS + b'"/>',
    b'<rect style="data:,' + DECLARATIONS + b'"/>',                         # nor is it one with a comma
    b'<image href="data:;' + DECLARATIONS + b'"/>',                         # no comma: not the form of a data: URI
    b'<path d="data:' + PAYLOAD + b'"/>',                                   # not where a URI stands
    b'<g id="data:' + PAYLOAD + b'" class="data:x"/>',
    b"<text>data:" + PAYLOAD + b"</text>",
    b"<image href=data:" + PAYLOAD + b"/>",                                 # not quoted: not an attribute value
    b'<image href="x data:' + PAYLOAD + b'"/>',                             # does not begin the value
    b'<a hreflang="data:' + PAYLOAD + b'"/>',
    b'<image href="DATA:' + PAYLOAD + b'"/>',                               # spelled as no writer spells it: counted, not guessed
    b'<image href="data:' + b"x" * 300 + b"," + BASE64 + b'"/>',            # a "media type" of 300 bytes
]


def test_the_payload_of_a_data_uri_where_one_can_stand_is_not_counted() -> None:
    for piece, payload in EXEMPT:
        document = HEAD + piece + b"</svg>"
        assert markup_bytes([document]) == len(document) - payload, piece[:60]


def test_everything_else_is_counted_whatever_it_looks_like() -> None:
    for piece in COUNTED:
        document = HEAD + piece + b"</svg>"
        assert markup_bytes([document]) == len(document), piece[:60]


def test_what_is_not_counted_can_hold_neither_markup_nor_declarations() -> None:
    elements = b"<g><rect/></g>" * 500
    cases = [
        (b'<image href="data:,AAAA"/>' + elements, 4),
        (b'<image href="data:,AAAA' + elements + b'"/>', 4),                          # ends at the first "<"
        (b'<image href="data:,AAAA;' + DECLARATIONS + b'"/>', 4),                    # at the first ";"
        (b'<rect style="fill:url(data:,fill:red;' + DECLARATIONS + b')"/>', 4),      # at the first ":" (after "fill")
        (b"<rect style='a:b;x: href=\"data:," + DECLARATIONS + b"\"'/>", 4),         # a URI spelled inside another value
        (b"<style>a{b:url(data:,AAAA)}" + b"c{d:e}" * 500 + b"</style>", 4),
        (b"<text>href=\"data:,AAAA" + elements + b'"</text>', 4),
        (b'<image href="data:,AAAA&#10;' + DECLARATIONS + b'"/>', 4),                # at a character reference
    ]
    for piece, payload in cases:
        document = HEAD + piece + b"</svg>"
        assert markup_bytes([document]) == len(document) - payload, piece[:50]


def test_the_count_does_not_depend_on_how_the_document_is_cut_into_pieces() -> None:
    rng = random.Random(20261212)
    for round_ in range(60):
        chosen = [rng.choice(EXEMPT) if rng.random() < 0.6 else (rng.choice(COUNTED), 0) for _ in range(rng.randint(1, 6))]
        document = HEAD + b"".join(piece for piece, _ in chosen) + b"</svg>"
        expected = len(document) - sum(payload for _, payload in chosen)
        assert markup_bytes([document]) == expected, round_
        for size in (1, 2, 3, 5, 7, 63, 64, 65, 1000, rng.randint(8, 5000)):
            pieces = [document[start:start + size] for start in range(0, len(document), size)]
            assert markup_bytes(pieces) == expected, (round_, size)
        cuts = sorted(rng.sample(range(len(document)), 5))
        ragged = [document[a:b] for a, b in zip([0, *cuts], [*cuts, len(document)], strict=True)]
        assert markup_bytes(ragged) == expected, (round_, cuts)


def test_counting_stops_early_only_when_a_limit_is_given() -> None:
    pieces = [b"<g/>" * 1000] * 1000
    assert 5000 < markup_bytes(pieces, 5000) < 20_000
    assert markup_bytes(pieces) == 4_000_000
    counter = MarkupCounter()
    counter.feed(b"<svg><image href='da")
    counter.feed(b"ta:,AAAA'/></svg>", final=True)
    assert counter.count == len(b"<svg><image href='data:,'/></svg>")


def test_the_reviewers_documents_are_refused_at_once(converter: Converter, tmp_path: Path) -> None:
    declarations = "fill:red;" * (4_300_000 // 9)   # 4.3 MB: the old count saw 110 bytes in it
    for name, style in (("plain", declarations), ("disguised", "data:;" + declarations)):
        document = (HEAD + b'<rect width="5" height="5" style="' + style.encode("ascii") + b'"/></svg>').decode("ascii")
        started = time.monotonic()
        result = converter.convert_text(document, tmp_path / "a.pptx")
        assert result.error_code is ErrorCode.INPUT_TOO_LARGE and time.monotonic() - started < 1.0, name
        message = result.error_message or ""
        assert "max_markup_bytes" in message and str(Limits().max_markup_bytes) in message and str(len(document))[:2] in message, message


def test_embedded_data_is_still_not_markup(tmp_path: Path) -> None:
    font = "data:font/woff2;base64," + "QUJD" * 20_000
    picture = "data:image/png;base64," + "QUJD" * 20_000
    document = (HEAD.decode("ascii") + f"<style>@font-face{{font-family:f;src:url({font})}}</style>"
                f'<image href="{picture}" width="5" height="5"/><rect width="5" height="5" fill="red"/></svg>')
    assert len(document) > 150_000
    with Converter(ConverterConfig(limits=Limits(max_markup_bytes=1000))) as small:
        result = small.convert_text(document, tmp_path / "a.pptx")
        assert result.ok, result.error_message
        refused = small.convert_text(document.replace("<rect", "<rect " + 'data-x="1" ' * 100), tmp_path / "b.pptx")
        assert refused.error_code is ErrorCode.INPUT_TOO_LARGE


def test_the_largest_real_file_is_checked_quickly_and_in_little_memory() -> None:
    largest = max((ROOT / "corpora" / "dev" / "svg").glob("*.svg"), key=lambda path: path.stat().st_size)
    assert largest.stat().st_size > 40_000_000
    tracemalloc.start()
    started = time.monotonic()
    with largest.open("rb") as stream:
        count = markup_bytes(iter(lambda: stream.read(1024 * 1024), b""))
    seconds = time.monotonic() - started
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert 20_000 < count < 30_000, "44.9 MB of bitmaps, 26.8 KB of markup"
    assert seconds < 1.0 and peak < 8 * 1024 * 1024, (seconds, peak)


@pytest.mark.parametrize("folder", ["dev", "dev_unofficial"])
def test_no_real_file_counts_more_than_it_did_when_only_the_letters_were_looked_at(folder: str) -> None:
    for path in sorted((ROOT / "corpora" / folder / "svg").glob("*.svg")):
        data = path.read_bytes()
        assert markup_bytes([data]) <= 80_000, path.name   # the largest was 70,643 bytes and must stay 50 times under the limit
