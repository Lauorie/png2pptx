"""R1-R5: the common shapes of a hostile document are refused at once and with a reason; ordinary ones convert.

Every document here is generated just over (refused) or well under (converted) a bound of ``svgpptx.limits.Limits``;
before the bounds, the larger ones took minutes or gigabytes (robustness-review-1.md). The last test recomputes the
largest value of every bounded quantity over the development files and checks that each bound leaves five times that.
"""
from __future__ import annotations

import math
import time
from dataclasses import asdict
from pathlib import Path
from typing import Callable, Dict, Tuple

import pytest

from conftest import A, shapes, slide_root
from svgpptx import ConversionResult, Converter, ConverterConfig, ErrorCode
from svgpptx.complexity import measure_references, measure_structure
from svgpptx.css import inline_css
from svgpptx.external_resources import drop_external_resources
from svgpptx.lenient import parse_svg
from svgpptx.limits import Limits
from svgpptx.nesting import nesting_work
from svgpptx.numbers import sanitise_numbers
from svgpptx.precheck import markup_bytes, read_chunks

NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
LIMITS = Limits()
QUICK = 5.0  # seconds: a refusal, or an ordinary document
AT_BOUND = 20.0  # seconds: an accepted document at a bound (a bound refuses only what costs about 10 s: tools/calibrate_limits.py)
ROOT = Path(__file__).resolve().parents[1]


def doc(body: str, defs: str = "") -> str:
    return f'<svg {NS} viewBox="0 0 800 600"><defs>{defs}</defs>{body}</svg>'


def rects(count: int, extra: str = "", size: int = 5) -> str:
    return "".join(f'<rect x="{i % 100 * 7}" y="{i // 100 * 7}" width="{size}" height="{size}" {extra}/>' for i in range(count))


def timed(converter: Converter, tmp_path: Path, svg: str) -> Tuple[ConversionResult, float]:
    started = time.monotonic()
    result = converter.convert_text(svg, tmp_path / "out.pptx")
    return result, time.monotonic() - started


def over(limit: int, each: int) -> int:
    """How many items of size ``each`` put a count just over ``limit``."""
    return limit // each + 1


# --- R2: what a shape refers to is counted for every shape that refers to it --------------------------------------

CONTENT = 100
USERS = over(LIMITS.max_reference_work, CONTENT)
REFERENCES: Dict[str, Callable[[int, int], str]] = {
    "clip-path on every shape": lambda users, content: doc(rects(users, 'clip-path="url(#c)" fill="red"'), f'<clipPath id="c">{rects(content)}</clipPath>'),
    "mask on every shape": lambda users, content: doc(rects(users, 'mask="url(#c)" fill="red"'), f'<mask id="c">{rects(content, "fill=\'white\'")}</mask>'),
    "pattern fill on every shape": lambda users, content: doc(
        rects(users, 'fill="url(#c)"'), f'<pattern id="c" width="700" height="70" patternUnits="userSpaceOnUse">{rects(content)}</pattern>'),
    "pattern stroke inherited from a group": lambda users, content: doc(
        f'<g stroke="url(#c)">{rects(users, "fill=\'none\'")}</g>', f'<pattern id="c" width="700" height="70" patternUnits="userSpaceOnUse">{rects(content)}</pattern>'),
    "pattern fill inherited through use": lambda users, content: doc(
        "".join(f'<use href="#r" x="{i % 100 * 7}" y="{i // 100 * 7}" fill="url(#c)"/>' for i in range(users)),
        f'<rect id="r" width="5" height="5"/><pattern id="c" width="700" height="70" patternUnits="userSpaceOnUse">{rects(content)}</pattern>'),
    "clip-path whose content is drawn through use": lambda users, content: doc(
        rects(users, 'clip-path="url(#c)" fill="red"'), f'<g id="many">{rects(content)}</g><clipPath id="c"><use href="#many"/></clipPath>'),
    "pattern that takes its content from another": lambda users, content: doc(
        rects(users, 'fill="url(#d)"'), f'<pattern id="c" width="700" height="70" patternUnits="userSpaceOnUse">{rects(content)}</pattern>'
                                        '<pattern id="d" xlink:href="#c"/>'),
    "clip-path set by a style sheet": lambda users, content: doc(
        "<style>.k{clip-path:url(#c)}</style>" + rects(users, 'class="k" fill="red"'), f'<clipPath id="c">{rects(content)}</clipPath>'),
    "clip-path set by a style attribute": lambda users, content: doc(
        rects(users, 'style="clip-path:url(#c)" fill="red"'), f'<clipPath id="c">{rects(content)}</clipPath>'),
}


@pytest.mark.parametrize("kind", sorted(REFERENCES))
def test_referenced_content_is_counted_once_per_reference(kind: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, REFERENCES[kind](USERS, CONTENT))
    assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX), (kind, result.error_message)
    assert "clip paths, masks and patterns" in (result.error_message or "") and "(max_reference_work)" in (result.error_message or "")
    assert seconds < QUICK


@pytest.mark.parametrize("kind", sorted(REFERENCES))
def test_ordinary_references_convert(kind: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, REFERENCES[kind](30, 20))
    assert result.ok and seconds < QUICK, (kind, result.error_message)


def test_the_count_of_references_is_the_product(tmp_path: Path) -> None:
    def work(svg: str) -> int:
        root, _ = parse_svg(svg)
        inline_css(root)
        return measure_references(root).reference_work
    assert work(REFERENCES["clip-path on every shape"](30, 20)) == 600
    assert work(REFERENCES["pattern fill inherited through use"](30, 20)) == 600
    assert work(REFERENCES["clip-path whose content is drawn through use"](30, 20)) == 30 * 21   # the use and its 20 rects
    assert work(REFERENCES["clip-path set by a style sheet"](30, 20)) == 600
    marked = doc('<path d="M0 0' + " L5 5" * 99 + '" marker-mid="url(#m)" marker-end="url(#m)" stroke="black"/>',
                 f'<marker id="m">{rects(3)}</marker>')
    assert work(marked) == 0   # the shapes of a marker are shapes on the slide: they count as drawn, once for every vertex
    root, _ = parse_svg(marked)
    assert measure_references(root).drawn_with_markers == pytest.approx(1 + 3 * 100 + 3, abs=6)   # a marker at every vertex and one at the end
    assert work(doc(rects(5, 'clip-path="url(#a)"'), '<clipPath id="a" clip-path="url(#b)"><rect/></clipPath>'
                                                     '<clipPath id="b" clip-path="url(#a)"><rect/></clipPath>')) == 10  # a cycle ends


def stops(count: int) -> str:
    return "".join(f'<stop offset="{i / count}" stop-color="#{i % 256:02x}0000"/>' for i in range(count))


def test_gradient_stops_are_counted_through_href_chains_and_per_use(converter: Converter, tmp_path: Path) -> None:
    per = 100
    chain = over(LIMITS.max_stop_work, per)
    inherited = doc(rects(1, 'fill="url(#g1)"'), f'<linearGradient id="g0">{stops(per)}</linearGradient>'
                    + "".join(f'<linearGradient id="g{i}" xlink:href="#g{i - 1}"/>' for i in range(1, chain)))
    used = doc(rects(chain, 'fill="url(#g0)"'), f'<linearGradient id="g0">{stops(per)}</linearGradient>')
    many = doc(rects(1, 'fill="url(#g0)"'), "".join(f'<linearGradient id="g{i}">{"<stop/>" * per}</linearGradient>' for i in range(chain)))
    crowd = doc(rects(1, 'fill="url(#g0)"'), "".join(f'<linearGradient id="g{i}">{stops(2)}</linearGradient>' for i in range(LIMITS.max_paint_servers + 1)))
    refused, seconds = timed(converter, tmp_path, crowd)
    assert (refused.ok, refused.error_code) == (False, ErrorCode.TOO_COMPLEX) and "gradients and patterns" in (refused.error_message or "") and seconds < QUICK
    one = doc(rects(1, 'fill="url(#g1)"'), f'<linearGradient id="g0">{stops(LIMITS.max_stops + 1)}</linearGradient><linearGradient id="g1" href="#g0"/>')
    for svg in (inherited, used, many, one):
        result, seconds = timed(converter, tmp_path, svg)
        assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX) and "stops" in (result.error_message or "") and seconds < QUICK
    ordinary = doc(rects(50, 'fill="url(#g1)"'), f'<linearGradient id="g0">{stops(5)}</linearGradient><linearGradient id="g1" xlink:href="#g0" x2="0" y2="1"/>')
    result, seconds = timed(converter, tmp_path, ordinary)
    assert result.ok and seconds < QUICK
    assert len(slide_root(tmp_path / "out.pptx").findall(f".//{A}gradFill")) == 50


def tspans(count: int) -> str:
    return '<text x="5" y="20" font-size="10">' + "".join(f'<tspan x="{i % 80 * 10}" y="{20 + i // 80 * 12}">w{i}</tspan>' for i in range(count)) + "</text>"


@pytest.mark.parametrize("name, svg, reason", [
    ("one text of many tspans", doc(tspans(LIMITS.max_text_runs_per_text + 1)), "a text of "),
    ("one text with a long x list", doc(f'<text y="20" x="{" ".join(str(i % 800) for i in range(LIMITS.max_text_runs_per_text + 1))}">abc</text>'),
     "a text of "),
    ("one text with a long dy list on a tspan", doc(f'<text y="20"><tspan dy="{",".join("1" for _ in range(LIMITS.max_text_runs_per_text + 1))}">abc</tspan></text>'),
     "a text of "),
    ("many texts of some tspans", doc(tspans(90) * over(LIMITS.max_text_runs, 91)), "tspans and listed positions in its texts"),
    ("one text drawn many times through use", doc("".join('<use href="#t"/>' for _ in range(over(LIMITS.max_text_runs, 91))), f'<g id="t">{tspans(90)}</g>'),
     "tspans and listed positions in its texts"),
    ("a megabyte of characters", doc(f'<text x="5" y="20">{"a" * (LIMITS.max_text_characters + 1)}</text>'), "characters of text"),
])
def test_texts_of_too_many_pieces_are_refused(name: str, svg: str, reason: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, svg)
    assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX), (name, result.error_message)
    assert reason in (result.error_message or "") and seconds < QUICK


def test_an_ordinary_text_of_many_tspans_converts(converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, doc(tspans(120)))
    assert result.ok and seconds < QUICK


# --- R5: one huge element, or more markup than any drawing needs ---------------------------------------------------

@pytest.mark.parametrize("name, body", [
    ("path", '<path fill="none" stroke="black" d="M0 0' + "".join(f" L{i % 9} {i % 7}" for i in range(LIMITS.max_path_cost + 1)) + '"/>'),
    ("curves", '<path fill="none" stroke="black" d="M0 0' + "".join(f" C{i % 800} {i % 599} 1 2 3 4" for i in range(LIMITS.max_path_cost // 7 + 1)) + '"/>'),
    ("a path that is only defined", '<defs><path id="p" d="M0 0' + " L1 1" * (LIMITS.max_path_cost + 1) + '"/></defs><rect width="5" height="5"/>'),
    ("the path of a textPath", '<defs><path id="p" d="M0 0' + " L1 1" * (LIMITS.max_path_cost + 1) + '"/></defs><text><textPath href="#p">abc</textPath></text>'),
    ("polyline", '<polyline fill="none" stroke="black" points="' + " ".join(f"{i % 9},{i % 7}" for i in range(LIMITS.max_path_cost + 1)) + '"/>'),
    ("implicit repeats", '<path fill="none" stroke="black" d="M0 0 l' + " 1 1" * (LIMITS.max_path_cost + 1) + '"/>'),
    ("one path through many uses", '<defs><path id="p" d="M0 0' + " L1 1" * 999 + '"/></defs>' + '<use href="#p"/>' * over(LIMITS.max_path_cost, 1000)),
])
def test_paths_of_too_many_points_are_refused(name: str, body: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, doc(body))
    assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX), (name, result.error_message)
    assert "points" in (result.error_message or "") and seconds < QUICK


def test_a_long_ordinary_path_converts(converter: Converter, tmp_path: Path) -> None:
    body = '<path fill="none" stroke="black" d="M0 0' + "".join(f" L{i % 800} {i % 599}" for i in range(5000)) + '"/>'
    result, seconds = timed(converter, tmp_path, doc(body))
    assert result.ok and seconds < QUICK
    assert result.stats["shapes"] + result.stats["pictures"] >= 1


def test_more_markup_than_any_drawing_needs_is_refused_before_it_is_parsed(converter: Converter, tmp_path: Path) -> None:
    source = tmp_path / "markup.svg"
    with source.open("wb") as out:
        out.write(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">')
        for _ in range(LIMITS.max_markup_bytes // 1300 + 1):
            out.write(b"<g><rect/></g>" * 100)
        out.write(b"</svg>")
    started = time.monotonic()
    result = converter.convert_file(source, tmp_path / "out.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.INPUT_TOO_LARGE) and "markup" in (result.error_message or "")
    assert time.monotonic() - started < 1.0, "counted on the bytes: nothing was parsed"
    as_text = converter.convert_text(source.read_text(encoding="utf-8"), tmp_path / "out.pptx")
    assert (as_text.ok, as_text.error_code) == (False, ErrorCode.INPUT_TOO_LARGE)


def test_a_file_over_the_size_limit_is_refused_unread(converter: Converter, tmp_path: Path) -> None:
    source = tmp_path / "huge.svg"
    with source.open("wb") as out:
        out.truncate(ConverterConfig().max_svg_bytes + 1)   # sparse: nothing is written, and nothing may be read
    started = time.monotonic()
    result = converter.convert_file(source, tmp_path / "out.pptx")
    assert (result.ok, result.error_code) == (False, ErrorCode.INPUT_TOO_LARGE) and time.monotonic() - started < 0.5
    assert ConverterConfig().max_svg_bytes == 256 * 1024 * 1024   # the model's files reach 100 MB (tests/test_large_files.py)


def test_a_large_embedded_picture_is_not_markup(converter: Converter, tmp_path: Path) -> None:
    import base64
    import io

    from PIL import Image
    buffer = io.BytesIO()
    Image.effect_noise((1500, 1200), 90).convert("RGB").save(buffer, "PNG")
    assert len(buffer.getvalue()) > LIMITS.max_markup_bytes
    uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    result = converter.convert_text(doc(f'<image href="{uri}" width="800" height="600"/>'), tmp_path / "out.pptx")
    assert result.ok and result.stats["pictures"] == 1


# --- R4: filters are bounded in total ------------------------------------------------------------------------------

@pytest.mark.parametrize("name, svg", [
    ("twenty chained blurs on ten shapes", doc(rects(10, 'filter="url(#f)" fill="red"', 20),
                                               '<filter id="f">' + '<feGaussianBlur stdDeviation="500"/>' * 20 + "</filter>")),
    ("one wide blur on a hundred shapes", doc(rects(100, 'filter="url(#f)" fill="red"', 20), '<filter id="f"><feGaussianBlur stdDeviation="500"/></filter>')),
    ("a wide blur set by a style sheet", doc("<style>rect{filter:url(#f)}</style>" + rects(100, 'fill="red"', 20),
                                             '<filter id="f"><feGaussianBlur stdDeviation="500"/></filter>')),
    ("a wide blur on a shape drawn many times", doc('<use href="#r"/>' * 100, '<rect id="r" width="20" height="20" filter="url(#f)"/>'
                                                    '<filter id="f"><feGaussianBlur stdDeviation="500"/></filter>')),
    ("a filter that inherits its blurs", doc(rects(100, 'filter="url(#g)" fill="red"', 20),
                                             '<filter id="f"><feGaussianBlur stdDeviation="500"/></filter><filter id="g" xlink:href="#f"/>')),
])
def test_filters_are_bounded_in_total(name: str, svg: str, converter: Converter, tmp_path: Path) -> None:
    result, seconds = timed(converter, tmp_path, svg)
    assert (result.ok, result.error_code) == (False, ErrorCode.TOO_COMPLEX), (name, result.error_message)
    assert "filter" in (result.error_message or "") and seconds < QUICK


def test_ordinary_drop_shadows_convert(converter: Converter, tmp_path: Path) -> None:
    svg = doc(rects(40, 'filter="url(#f)" fill="red"', 20), '<filter id="f"><feDropShadow dx="2" dy="2" stdDeviation="3"/></filter>')
    result, seconds = timed(converter, tmp_path, svg)
    assert result.ok and seconds < QUICK and len(shapes(slide_root(tmp_path / "out.pptx"))) >= 40


# --- R11: every bound leaves five times the largest development file -------------------------------------------------

def test_every_limit_is_five_times_the_largest_development_file() -> None:
    largest: Dict[str, int] = {}

    def note(name: str, value: int) -> None:
        largest[name] = max(largest.get(name, 0), value)

    files = sorted([*(ROOT / "corpora" / "dev" / "svg").glob("*.svg"), *(ROOT / "corpora" / "dev_unofficial" / "svg").glob("*.svg")])
    assert len(files) == 50
    for path in files:
        note("svg_bytes", path.stat().st_size)
        note("markup_bytes", markup_bytes(read_chunks(path)))
        root, _ = parse_svg(path.read_text(encoding="utf-8-sig"))
        for name, value in asdict(measure_structure(root)).items():
            note(name, value)
        drop_external_resources(root)
        inline_css(root)
        sanitise_numbers(root)
        for name, value in asdict(measure_references(root)).items():
            note(name, value)
        note("nesting_work", nesting_work(root))
    bounds = {"svg_bytes": ConverterConfig().max_svg_bytes, "markup_bytes": LIMITS.max_markup_bytes, "elements": LIMITS.max_elements,
              "characters": LIMITS.max_text_characters, "drawn": LIMITS.max_drawn, "path_cost": LIMITS.max_path_cost,
              "text_runs": LIMITS.max_text_runs, "longest_text": LIMITS.max_text_runs_per_text, "style_work": LIMITS.max_style_work,
              "most_stops": LIMITS.max_stops, "paint_servers": LIMITS.max_paint_servers, "stop_work": LIMITS.max_stop_work, "reference_work": LIMITS.max_reference_work,
              "filter_work": LIMITS.max_filter_work, "nesting_work": LIMITS.max_nesting_work, "drawn_with_markers": LIMITS.max_drawn}
    assert set(bounds) == set(largest)
    margins = {name: (bounds[name] / largest[name] if largest[name] else math.inf) for name in bounds}
    assert margins["svg_bytes"] >= 5.0   # 256 MiB for a largest file of 44.9 MB (the model's files reach 100 MB)
    assert all(margin >= 5.0 for margin in margins.values()), margins
    assert largest["drawn"] == 782 and largest["svg_bytes"] > 44_000_000   # the figures the documentation quotes
